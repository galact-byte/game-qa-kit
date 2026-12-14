import os
from pathlib import Path
import shutil
import tempfile
import unittest

from plugins.flash import prepare

VERSION_ROOT = os.environ.get('GAMEQAKIT_TEST_FLASH_VERSION_ROOT')


@unittest.skipUnless(os.name == 'nt' and VERSION_ROOT, 'Requires registered Edge version directory')
class FlashVersionDirectoryTests(unittest.TestCase):
    def test_accepts_registered_executable_with_adjacent_matching_library(self):
        digests = prepare.artifact_digests(Path(VERSION_ROOT))
        self.assertEqual(set(digests), {'msedge.exe', 'msedge.dll', 'ruffle-0.7.1-web-selfhosted.zip'})
        self.assertEqual(digests['msedge.dll'],
                         'a2ac3aaf0d57e88a493675d1589d36f93c244b2a5dba59849dd7e4b514a0ddf3')

    def test_rejects_missing_or_changed_adjacent_library(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-flash-registration-') as temporary:
            root = Path(temporary)
            shutil.copy2(Path(VERSION_ROOT) / 'msedge.exe', root)
            with self.assertRaises(ValueError):
                prepare.artifact_digests(root)
            (root / 'msedge.dll').write_bytes(b'invalid-library')
            with self.assertRaises(ValueError):
                prepare.artifact_digests(root)

    def test_rejects_changed_executable_with_registered_library(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-flash-registration-') as temporary:
            root = Path(temporary)
            (root / 'msedge.exe').write_bytes(b'invalid-executable')
            shutil.copy2(Path(VERSION_ROOT) / 'msedge.dll', root)
            with self.assertRaises(ValueError):
                prepare.artifact_digests(root)
