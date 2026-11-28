import json
import io
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from maskledger import output
from maskledger.errors import InputError


NONCE = 'a' * 32


def record(*, pid=2_000_000_000, process_start='recorded-start', host=None, **changes):
    value = {
        'schema_version': 1,
        'pid': pid,
        'process_start': process_start,
        'host': socket.gethostname() if host is None else host,
        'created_at': 1,
        'nonce': NONCE,
    }
    value.update(changes)
    return value


class ProcessIdentityTests(unittest.TestCase):
    def linux_open(self, *, boot=True):
        stat_fields = ['S'] + ['0'] * 18 + ['12345']

        def opener(path, mode):
            if path.endswith('/stat'):
                return io.BytesIO(('1 (name with ) paren) ' + ' '.join(stat_fields)).encode('ascii'))
            if boot:
                return io.BytesIO(b'boot-identity\n')
            raise FileNotFoundError(path)
        return opener

    @patch('maskledger.output.sys.platform', 'linux')
    def test_linux_uses_boot_and_process_start_identity(self):
        with patch('builtins.open', side_effect=self.linux_open()):
            self.assertEqual(output._process_identity(123), (True, 'boot-identity:12345'))

    @patch('maskledger.output.sys.platform', 'linux')
    def test_linux_missing_boot_identity_is_unknown_not_absent(self):
        with patch('builtins.open', side_effect=self.linux_open(boot=False)):
            self.assertEqual(output._process_identity(123), (None, None))

    @patch('maskledger.output.sys.platform', 'linux')
    def test_linux_unavailable_proc_is_unknown_not_absent(self):
        with patch('builtins.open', side_effect=FileNotFoundError('/proc')):
            self.assertEqual(output._process_identity(123), (None, None))

    @unittest.skipUnless(sys.platform == 'win32', 'Win32 process identity')
    def test_windows_current_process_has_creation_identity(self):
        live, start = output._process_identity(os.getpid())
        self.assertIs(live, True)
        self.assertIsInstance(start, str)
        self.assertRegex(start, re.compile(r'^[0-9]+$'))


class StaleLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.destination = self.root / 'report'
        self.lock = self.root / '.report.lock'

    def write_lock(self, value):
        self.lock.write_text(json.dumps(value), encoding='utf-8')
        return self.lock.read_bytes()

    def transaction(self):
        with output.output_transaction(self.destination) as staging:
            (staging / 'result.txt').write_text('published', encoding='utf-8')

    def succeed(self):
        try:
            self.transaction()
        except InputError as exc:
            self.fail(f'verifiably stale lock was not reclaimed: {exc}')

    def test_verifiably_absent_owner_is_reclaimed(self):
        self.write_lock(record())
        with patch('maskledger.output._process_identity', return_value=(False, None), create=True):
            self.succeed()
        self.assertEqual((self.destination / 'result.txt').read_text(encoding='utf-8'), 'published')
        self.assertFalse(self.lock.exists())

    def current_start(self):
        return getattr(output, '_current_process_start', lambda: None)()

    def test_live_current_process_is_never_reclaimed(self):
        before = self.write_lock(record(pid=os.getpid(), process_start=self.current_start()))
        with self.assertRaises(InputError):
            self.transaction()
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertFalse(self.destination.exists())

    def test_bad_or_unverifiable_records_fail_closed(self):
        cases = [
            ('malformed', b'{'),
            ('partial', json.dumps({'schema_version': 1}).encode()),
            ('wrong-host', record(host='definitely-another-host')),
            ('wrong-schema', record(schema_version=2)),
            ('extra-field', record(unexpected=True)),
            ('boolean-pid', record(pid=True)),
            ('huge-pid', record(pid=10**400)),
            ('bad-nonce', record(nonce='not-a-nonce')),
            ('bad-time', record(created_at=float('nan'))),
            ('huge-time', record(created_at=10**400)),
        ]
        for name, raw in cases:
            with self.subTest(name=name):
                self.destination = self.root / f'report-{name}'
                self.lock = self.root / f'.report-{name}.lock'
                if isinstance(raw, bytes):
                    self.lock.write_bytes(raw)
                else:
                    self.write_lock(raw)
                before = self.lock.read_bytes()
                with self.assertRaises(InputError):
                    self.transaction()
                self.assertEqual(self.lock.read_bytes(), before)
                self.assertFalse(self.destination.exists())
        self.lock.unlink(missing_ok=True)

        for index, state in enumerate([(True, None), (None, None)]):
            with self.subTest(identity=state):
                self.destination = self.root / f'report-live-{index}'
                self.lock = self.root / f'.report-live-{index}.lock'
                before = self.write_lock(record(pid=os.getpid()))
                with patch('maskledger.output._process_identity', return_value=state, create=True):
                    with self.assertRaises(InputError):
                        self.transaction()
                self.assertEqual(self.lock.read_bytes(), before)
                self.assertFalse(self.destination.exists())

    def test_hostname_lookup_uncertainty_preserves_lock_without_exception_text(self):
        before = self.write_lock(record())
        with patch('maskledger.output.socket.gethostname', side_effect=OSError('private host detail')):
            with self.assertRaises(InputError) as caught:
                self.transaction()
        self.assertNotIn('private host detail', str(caught.exception))
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertFalse(self.destination.exists())

    def test_different_process_start_proves_pid_reuse(self):
        self.write_lock(record(pid=os.getpid(), process_start='previous-incarnation'))
        with patch('maskledger.output._process_identity', return_value=(True, 'current-incarnation'), create=True):
            self.succeed()
        self.assertTrue((self.destination / 'result.txt').is_file())
        self.assertFalse(self.lock.exists())

    def test_matching_process_start_keeps_live_owner_lock(self):
        before = self.write_lock(record(pid=os.getpid(), process_start='same-incarnation'))
        with patch('maskledger.output._process_identity', return_value=(True, 'same-incarnation'), create=True):
            with self.assertRaises(InputError):
                self.transaction()
        self.assertEqual(self.lock.read_bytes(), before)

    def test_active_transaction_records_verifiable_ownership(self):
        nonces = []
        for _ in range(2):
            destination = self.root / f'out-{len(nonces)}'
            with output.output_transaction(destination) as staging:
                path = destination.with_name('.' + destination.name + '.lock')
                raw = path.read_text(encoding='utf-8')
                self.assertTrue(raw, 'active lock metadata must not be empty')
                value = json.loads(raw)
                self.assertEqual(set(value), {
                    'schema_version', 'pid', 'process_start', 'host', 'created_at', 'nonce',
                })
                self.assertEqual(value['schema_version'], 1)
                self.assertEqual(value['pid'], os.getpid())
                self.assertEqual(value['host'], socket.gethostname())
                self.assertGreater(value['created_at'], 0)
                self.assertRegex(value['nonce'], re.compile(r'^[0-9a-f]{32}$'))
                self.assertEqual(value['process_start'], self.current_start())
                nonces.append(value['nonce'])
                self.assertTrue(staging.is_dir())
            self.assertFalse(path.exists())
        self.assertEqual(len(set(nonces)), 2)

    def test_concurrent_reclaim_cannot_displace_a_new_live_owner(self):
        self.write_lock(record())
        entered_reclaim = threading.Event()
        release_reclaim = threading.Event()
        entered_new_owner = threading.Event()
        release_new_owner = threading.Event()
        real_rename = Path.rename
        first_reclaim = [True]
        outcomes = {}
        outcomes_lock = threading.Lock()

        def paused_reclaim(path, target):
            if path == self.lock and first_reclaim[0]:
                first_reclaim[0] = False
                entered_reclaim.set()
                if not release_reclaim.wait(2.0):
                    raise RuntimeError('reclaim test was not released')
            return real_rename(path, target)

        def run_transaction(name, wait_after_acquire=False):
            try:
                with output.output_transaction(self.destination) as staging:
                    if wait_after_acquire:
                        entered_new_owner.set()
                        if not release_new_owner.wait(2.0):
                            raise RuntimeError('new owner test was not released')
                    (staging / 'result.txt').write_text(name, encoding='utf-8')
                with outcomes_lock:
                    outcomes[name] = 'complete'
            except BaseException as exc:
                with outcomes_lock:
                    outcomes[name] = exc

        with patch('maskledger.output._process_identity', return_value=(False, None), create=True), \
                patch.object(Path, 'rename', paused_reclaim):
            reclaimer = threading.Thread(target=run_transaction, args=('reclaimer',))
            reclaimer.start()
            self.assertTrue(entered_reclaim.wait(1.0))
            newcomer = threading.Thread(target=run_transaction, args=('newcomer', True))
            newcomer.start()
            displaced = entered_new_owner.wait(0.2)
            release_reclaim.set()
            reclaimer.join(2.0)
            if displaced:
                release_new_owner.set()
            newcomer.join(2.0)
        self.assertFalse(reclaimer.is_alive())
        self.assertFalse(newcomer.is_alive())
        self.assertFalse(displaced, 'a second writer acquired the destination during stale-lock reclamation')
        self.assertEqual(outcomes.get('reclaimer'), 'complete')
        self.assertIsInstance(outcomes.get('newcomer'), InputError)
        self.assertFalse(list(self.root.glob('.*.stale-*')))

    def test_guard_namespace_is_independent_of_temp_directory(self):
        first = self.root / 'first-temp'
        second = self.root / 'second-temp'
        first.mkdir()
        second.mkdir()
        with patch('maskledger.output.tempfile.gettempdir', return_value=str(first)):
            with output._acquisition_guard(self.lock):
                with patch('maskledger.output.tempfile.gettempdir', return_value=str(second)):
                    with self.assertRaises(InputError):
                        with output._acquisition_guard(self.lock):
                            self.fail('different TEMP roots acquired the same destination guard')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows case-alias control')
    def test_guard_uses_canonical_case_insensitive_destination(self):
        alternate = self.lock.with_name('.' + self.destination.name.upper() + '.lock')
        with output._acquisition_guard(self.lock):
            with self.assertRaises(InputError):
                with output._acquisition_guard(alternate):
                    self.fail('case alias acquired a different destination guard')

    def test_metadata_write_failure_cleans_only_its_own_lock(self):
        with patch('maskledger.output.os.fsync', side_effect=OSError('injected fsync failure')):
            with self.assertRaises(OSError):
                self.transaction()
        self.assertFalse(self.lock.exists())
        self.assertFalse(self.destination.exists())

    def test_replacement_during_reclaim_is_not_unlinked(self):
        self.write_lock(record())
        original_rename = os.rename
        moved = []

        def replace_after_move(source, target):
            original_rename(source, target)
            moved.append(Path(target))
            Path(target).write_text(json.dumps(record(pid=os.getpid())), encoding='utf-8')

        with patch('maskledger.output._process_identity', return_value=(False, None), create=True), \
                patch('maskledger.output.os.rename', side_effect=replace_after_move):
            with self.assertRaises(InputError):
                self.transaction()
        preserved = [path for path in moved if path.exists()]
        self.assertEqual(len(preserved), 1)
        self.assertEqual(json.loads(preserved[0].read_text(encoding='utf-8'))['pid'], os.getpid())
        self.assertFalse(self.destination.exists())


if __name__ == '__main__':
    unittest.main()
