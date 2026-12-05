"""All-or-nothing directory publication for cooperating MaskLedger writers.

A sibling ownership lock prevents two tool instances publishing the same
destination. A lock is reclaimed only when its recorded owner is verifiably
absent (or a reused PID has a different process-start identity). This is not
protection against hostile filesystem replacement or power loss.
"""
import errno
import hashlib
import json
import math
import os
import re
import socket
import stat
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import InputError

_PUBLISH_DELAYS = (0, 0.05, 0.1, 0.2, 0.4, 0.8)
_LOCK_BYTES = 4096
_MAX_CREATED_AT = 4_102_444_800
_LOCK_FIELDS = {'schema_version', 'pid', 'process_start', 'host', 'created_at', 'nonce'}
_NONCE = re.compile(r'^[0-9a-f]{32}$')
_START = re.compile(r'^[A-Za-z0-9._:+-]{1,256}$')
_BUSY = 'another output transaction holds this destination'
_UNVERIFIABLE = 'output lock ownership cannot be verified; confirm no transaction owns it before removal'


def _publish(staged, destination):
    for attempt, delay in enumerate(_PUBLISH_DELAYS, 1):
        if delay: time.sleep(delay)
        if os.path.lexists(destination): raise InputError('output appeared before publication')
        try:
            staged.rename(destination); return
        except FileExistsError as exc:
            raise InputError('output appeared before publication') from exc
        except PermissionError:
            if attempt == len(_PUBLISH_DELAYS): raise


def _same_inode(left, right):
    return (left.st_dev, left.st_ino) == (right.st_dev, right.st_ino)


def _same_file(left, right):
    return _same_inode(left, right) and (left.st_size, left.st_mtime_ns) == (
        right.st_size, right.st_mtime_ns)


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise InputError(_UNVERIFIABLE)
        value[key] = item
    return value


def _reject_constant(_):
    raise InputError(_UNVERIFIABLE)


def _validate_record(value):
    if not isinstance(value, dict) or set(value) != _LOCK_FIELDS:
        raise InputError(_UNVERIFIABLE)
    if type(value['schema_version']) is not int or value['schema_version'] != 1:
        raise InputError(_UNVERIFIABLE)
    if type(value['pid']) is not int or not 0 < value['pid'] <= 0xFFFFFFFF:
        raise InputError(_UNVERIFIABLE)
    start = value['process_start']
    if start is not None and (not isinstance(start, str) or not _START.fullmatch(start)):
        raise InputError(_UNVERIFIABLE)
    host = value['host']
    if not isinstance(host, str) or not host or len(host) > 255:
        raise InputError(_UNVERIFIABLE)
    created = value['created_at']
    if type(created) is int:
        valid_time = 0 < created <= _MAX_CREATED_AT
    elif type(created) is float:
        valid_time = math.isfinite(created) and 0 < created <= _MAX_CREATED_AT
    else:
        valid_time = False
    if not valid_time:
        raise InputError(_UNVERIFIABLE)
    if not isinstance(value['nonce'], str) or not _NONCE.fullmatch(value['nonce']):
        raise InputError(_UNVERIFIABLE)
    return value


def _read_lock(path):
    """Return bounded untrusted bytes and identity, or None if another writer moved it."""
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > _LOCK_BYTES:
            raise InputError(_UNVERIFIABLE)
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError:
        raise InputError(_UNVERIFIABLE) from None
    try:
        with os.fdopen(descriptor, 'rb') as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode) or not _same_file(before, opened):
                raise InputError(_UNVERIFIABLE)
            raw = handle.read(_LOCK_BYTES + 1)
        if len(raw) > _LOCK_BYTES or not _same_file(opened, path.stat()):
            raise InputError(_UNVERIFIABLE)
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_reject_constant)
        return _validate_record(value), opened
    except InputError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise InputError(_UNVERIFIABLE) from None


def _linux_identity(pid):
    try:
        with open(f'/proc/{pid}/stat', 'rb') as handle:
            raw = handle.read(8193)
    except FileNotFoundError:
        try:
            with open('/proc/self/stat', 'rb') as handle:
                handle.read(1)
        except OSError:
            return None, None
        return False, None
    except (OSError, UnicodeError, ValueError):
        return None, None
    try:
        if len(raw) > 8192:
            return None, None
        text = raw.decode('ascii')
        end = text.rfind(')')
        fields = text[end + 1:].split()
        if end <= 0 or len(fields) < 20 or not fields[19].isdigit():
            return None, None
        with open('/proc/sys/kernel/random/boot_id', 'rb') as handle:
            boot = handle.read(129).strip().decode('ascii')
        if not boot or len(boot) > 128:
            return None, None
        return True, f'{boot}:{fields[19]}'
    except (OSError, UnicodeError, ValueError):
        return None, None


def _windows_identity(pid):
    import ctypes
    from ctypes import wintypes

    class FileTime(ctypes.Structure):
        _fields_ = [('low', wintypes.DWORD), ('high', wintypes.DWORD)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)  # type: ignore[attr-defined, unused-ignore]
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, ctypes.POINTER(FileTime),
                                       ctypes.POINTER(FileTime), ctypes.POINTER(FileTime),
                                       ctypes.POINTER(FileTime))
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return (False, None) if kernel.GetLastError() == 87 else (None, None)  # ERROR_INVALID_PARAMETER
    try:
        created, exited, kernel_time, user_time = FileTime(), FileTime(), FileTime(), FileTime()
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                      ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return None, None
        return True, str((created.high << 32) | created.low)
    finally:
        kernel.CloseHandle(handle)


def _process_identity(pid):
    """Return (live, start token); live is True, False (absent), or None (unknown)."""
    if sys.platform.startswith('linux'):
        return _linux_identity(pid)
    if sys.platform == 'win32':
        try:
            return _windows_identity(pid)
        except (OSError, AttributeError, ValueError):
            return None, None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, None
    except PermissionError:
        return True, None
    except OSError as exc:
        return (False, None) if exc.errno == errno.ESRCH else (None, None)
    return True, None


def _current_process_start():
    live, start = _process_identity(os.getpid())
    return start if live is True else None


def _hostname():
    try:
        return socket.gethostname()
    except OSError:
        raise InputError(_UNVERIFIABLE) from None


def _is_stale(record):
    if record['host'].casefold() != _hostname().casefold():
        return False
    live, current_start = _process_identity(record['pid'])
    if live is False:
        return True
    if live is True and current_start is not None:
        return record['process_start'] is not None and record['process_start'] != current_start
    return False


def _move_stale(path, expected):
    """Move the verified stale inode aside; never unlink an unexpected replacement."""
    try:
        if not _same_file(expected, path.stat()):
            raise InputError(_UNVERIFIABLE)
    except FileNotFoundError:
        return False
    except OSError:
        raise InputError(_UNVERIFIABLE) from None
    moved = path.with_name(f'.{path.name}.stale-{uuid.uuid4().hex}')
    try:
        path.rename(moved)
    except FileNotFoundError:
        return False
    except OSError:
        raise InputError(_UNVERIFIABLE) from None
    try:
        if not _same_file(expected, moved.stat()):
            if not os.path.lexists(path):
                try:
                    moved.rename(path)
                except OSError:
                    pass
            raise InputError(_UNVERIFIABLE)
        moved.unlink()
    except FileNotFoundError:
        raise InputError(_UNVERIFIABLE) from None
    except OSError:
        raise InputError(_UNVERIFIABLE) from None
    return True


@contextmanager
def _acquisition_guard(lock):
    """Serialize cooperating lock acquisition; the OS releases the guard on crash."""
    root = Path.home() / '.cache' / 'maskledger-lock-guards'
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise InputError(_UNVERIFIABLE)
        canonical = os.path.normcase(os.path.realpath(lock.absolute()))
        name = hashlib.sha256(os.fsencode(canonical)).hexdigest() + '.guard'
        path = root / name
        try:
            before = path.lstat()
        except FileNotFoundError:
            before = None
        if before is not None and (not stat.S_ISREG(before.st_mode) or
                                   getattr(before, 'st_file_attributes', 0) & 0x400):
            raise InputError(_UNVERIFIABLE)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    except InputError:
        raise
    except (OSError, RuntimeError):
        raise InputError(_UNVERIFIABLE) from None
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (before is not None and not _same_inode(before, opened)):
            raise InputError(_UNVERIFIABLE)
        if sys.platform.startswith('linux') or sys.platform.startswith('darwin') or sys.platform.startswith('freebsd'):
            import fcntl
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise InputError(_BUSY) from None
            except OSError:
                raise InputError(_UNVERIFIABLE) from None
        else:
            import msvcrt
            try:
                if opened.st_size == 0:
                    os.write(descriptor, b'\0')
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise InputError(_BUSY) from None
                raise InputError(_UNVERIFIABLE) from None
        try:
            yield
        finally:
            if sys.platform == 'win32':
                import msvcrt
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _acquire_lock(path):
    payload = json.dumps({
        'schema_version': 1,
        'pid': os.getpid(),
        'process_start': _current_process_start(),
        'host': _hostname(),
        'created_at': time.time(),
        'nonce': uuid.uuid4().hex,
    }, sort_keys=True, separators=(',', ':')).encode('utf-8') + b'\n'
    if len(payload) > _LOCK_BYTES:
        raise InputError(_UNVERIFIABLE)
    for _ in range(3):
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            existing = _read_lock(path)
            if existing is None:
                continue
            record, identity = existing
            if not _is_stale(record):
                raise InputError(_BUSY) from None
            _move_stale(path, identity)
            continue
        except OSError:
            raise InputError(_UNVERIFIABLE) from None
        owned = os.fstat(descriptor)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            _release_lock(path, owned)
            raise
        return owned
    raise InputError(_BUSY)


def _release_lock(path, owned):
    try:
        current = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return
    if not _same_inode(owned, current):
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


@contextmanager
def output_transaction(destination):
    destination = Path(destination).absolute()
    if os.path.lexists(destination):
        raise InputError('output already exists; choose a new directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name('.' + destination.name + '.lock')
    with _acquisition_guard(lock):
        owned = _acquire_lock(lock)
    try:
        if os.path.lexists(destination): raise InputError('output appeared during reservation')
        with tempfile.TemporaryDirectory(prefix='.' + destination.name + '.stage-', dir=destination.parent) as temporary:
            staged = Path(temporary) / 'payload'; staged.mkdir()
            yield staged
            _publish(staged, destination)
    finally:
        _release_lock(lock, owned)
