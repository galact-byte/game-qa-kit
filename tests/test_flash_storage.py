"""固定 AVM1 SharedObject 独立原生存读档探针，不扩展受管准入。"""
import hashlib
import importlib
from pathlib import Path
import tempfile
import unittest


class FlashStorageFixtureTests(unittest.TestCase):
    def test_default_fixture_bytes_remain_registered(self):
        from plugins.flash.prepare import SCRIPT_SHA
        fixture = importlib.import_module('tests.build_flash_fixture')
        with tempfile.TemporaryDirectory(prefix='flash-storage-builder-') as root:
            destination = Path(root) / 'default.swf'
            fixture.build(destination)
            self.assertEqual(hashlib.sha256(destination.read_bytes()).hexdigest(), SCRIPT_SHA)

    def test_native_storage_movie_is_deterministic_and_distinct_from_registered_fixture(self):
        try:
            fixture = importlib.import_module('tests.build_flash_storage_fixture')
        except ModuleNotFoundError:
            self.fail('缺少独立 AVM1 SharedObject 自写探针')
        from plugins.flash.prepare import SCRIPT_SHA
        with tempfile.TemporaryDirectory(prefix='flash-storage-builder-') as root:
            destination = Path(root) / 'storage.swf'
            fixture.build(destination)
            before = destination.read_bytes()
            fixture.build(destination)
            self.assertEqual(destination.read_bytes(), before)
            self.assertEqual(before[:4], b'FWS\x07')
            self.assertNotEqual(hashlib.sha256(before).hexdigest(), SCRIPT_SHA)
            for name in (b'SharedObject\0', b'getLocal\0', b'flush\0', b'gameqa-progress\0'):
                self.assertIn(name, before)


if __name__ == '__main__':
    unittest.main()
