import os
import unittest
from pathlib import Path


@unittest.skipUnless(os.environ.get('LEDGER_TEST_INSTALLED') == '1', 'installed-artifact check')
class InstalledArtifactTests(unittest.TestCase):
    def test_import_does_not_resolve_under_checkout_src(self):
        import maskledger

        checkout_src = Path(__file__).resolve().parents[1] / 'src'
        module_path = Path(maskledger.__file__).resolve()
        self.assertFalse(
            module_path.is_relative_to(checkout_src),
            f'installed test imported checkout source instead of built artifact: {module_path}',
        )


if __name__ == '__main__':
    unittest.main()
