"""固定自产 SOL 的结构校验与原子保存，不接受通用 SharedObject。"""
import base64
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from plugins.flash import storage


PREFIX = bytes.fromhex('00bf0000002c5443534f000400000000000f67616d6571612d70726f67726573730000000000017800')


def sol(x):
    return PREFIX + struct.pack('>d', x) + b'\0'


class FlashProgressTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-flash-sol-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'gameqa-progress.sol'

    def test_only_registered_native_sol_shape_and_positions_are_accepted(self):
        for x in (40, 128, 216):
            self.assertEqual(storage.validate_sol(sol(x)), x)
        invalid = [b'', b'bad', sol(40) + b'x', sol(41), sol(float('nan')),
                   sol(float('inf')), sol(-1), sol(304), b'x' + sol(40)[1:],
                   sol(40).replace(b'gameqa-progress', b'othera-progress'), sol(40)[:-1] + b'x']
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                storage.validate_sol(raw)

    def test_missing_file_is_not_imported(self):
        self.assertIsNone(storage.import_path(self.root))

    def test_import_accepts_only_fixed_valid_regular_file(self):
        self.path.write_bytes(sol(128))
        self.assertEqual(storage.import_path(self.root), self.path)
        for body in (b'bad', sol(42), b'x' * 4096):
            self.path.write_bytes(body)
            with self.assertRaises(ValueError):
                storage.import_path(self.root)
        self.path.unlink()
        self.path.mkdir()
        with self.assertRaises((OSError, ValueError)):
            storage.import_path(self.root)

    def test_export_writes_native_bytes_and_overwrites_atomically(self):
        for x in (128, 216):
            self.assertEqual(storage.export_sol(self.root, base64.b64encode(sol(x)).decode('ascii')), x)
            self.assertEqual(self.path.read_bytes(), sol(x))
            self.assertFalse(self.path.with_suffix('.sol.next').exists())

    def test_invalid_export_preserves_existing_save(self):
        self.path.write_bytes(sol(128))
        for value in (None, 3, 'bad', 'x' * 4096, base64.b64encode(sol(42)).decode('ascii')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                storage.export_sol(self.root, value)
            self.assertEqual(self.path.read_bytes(), sol(128))

    def test_write_failure_preserves_existing_save_and_can_recover(self):
        self.path.write_bytes(sol(128))
        obstacle = self.path.with_suffix('.sol.next')
        obstacle.mkdir()
        with self.assertRaises(OSError):
            storage.export_sol(self.root, base64.b64encode(sol(216)).decode('ascii'))
        self.assertEqual(self.path.read_bytes(), sol(128))
        obstacle.rmdir()
        storage.export_sol(self.root, base64.b64encode(sol(216)).decode('ascii'))
        self.assertEqual(self.path.read_bytes(), sol(216))

    def test_replace_failure_preserves_save_and_removes_partial(self):
        self.path.write_bytes(sol(128))
        with patch.object(storage, 'replace_file', side_effect=PermissionError('blocked')):
            with self.assertRaises(PermissionError):
                storage.export_sol(self.root, base64.b64encode(sol(216)).decode('ascii'))
        self.assertEqual(self.path.read_bytes(), sol(128))
        self.assertFalse(self.path.with_suffix('.sol.next').exists())

    def test_import_refuses_extra_files_in_owned_data(self):
        self.path.write_bytes(sol(128))
        (self.root / 'other.sol').write_bytes(sol(40))
        with self.assertRaises(ValueError):
            storage.import_path(self.root)

    def test_export_position_mismatch_and_existing_partial_preserve_both_files(self):
        self.path.write_bytes(sol(128))
        with self.assertRaises(ValueError):
            storage.export_sol(self.root, base64.b64encode(sol(216)).decode('ascii'), expected=40)
        obstacle = self.path.with_suffix('.sol.next')
        obstacle.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            storage.export_sol(self.root, base64.b64encode(sol(216)).decode('ascii'))
        self.assertEqual(obstacle.read_bytes(), b'keep')
        self.assertEqual(self.path.read_bytes(), sol(128))

    def test_import_and_export_check_both_paths_for_links(self):
        with patch.object(storage, 'no_links', side_effect=ValueError('link refused')):
            with self.assertRaises(ValueError):
                storage.import_path(self.root)
            with self.assertRaises(ValueError):
                storage.export_sol(self.root, base64.b64encode(sol(128)).decode('ascii'))
