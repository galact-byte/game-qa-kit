"""在创建会话前检查旧版 CLR 的配置路径上限。"""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from gameqakit import admission
from plugins.emuera import prepare


@unittest.skipUnless(os.name == 'nt', 'Windows CLR path limit')
class EmueraPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='emuera-path-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        shutil.copytree(Path(__file__).resolve().parents[1] / 'plugins/emuera/samples', self.source)
        self.artifacts = self.root / 'artifacts'
        self.artifacts.mkdir()
        data = b'unit-test runtime; never executed'
        (self.artifacts / prepare.RUNTIME).write_bytes(data)
        patch = mock.patch.object(prepare, 'RUNTIME_SHA256', hashlib.sha256(data).hexdigest())
        patch.start()
        self.addCleanup(patch.stop)

    def destination(self, launcher_units):
        base = self.root / 'runtime' / prepare.LAUNCHER
        count = launcher_units - len(str(base).encode('utf-16-le')) // 2 - 1
        self.assertGreater(count, 0)
        return self.root / ('d' * count)

    def test_last_supported_clr_config_path_plans_without_creating_destination(self):
        destination = self.destination(252)
        plan = admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertEqual(plan['destination'], str(destination))
        self.assertEqual(admission.revalidate_plan(plan), plan)
        self.assertFalse(destination.exists())

    def test_first_overlong_clr_config_path_is_rejected_before_any_copy(self):
        destination = self.destination(253)
        with self.assertRaisesRegex(ValueError, 'emuera_runtime_path_too_long'):
            admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertFalse(destination.exists())

    def test_revalidation_also_rejects_changed_destination_before_copy(self):
        plan = admission.make_plan(self.source, self.root / 'short', artifacts=self.artifacts)
        destination = self.destination(253)
        plan['destination'] = str(destination)
        with self.assertRaisesRegex(ValueError, 'emuera_runtime_path_too_long'):
            admission.revalidate_plan(plan)
        self.assertFalse(destination.exists())

    def test_non_bmp_path_counts_utf16_units_not_python_characters(self):
        destination = self.destination(252)
        destination = destination.with_name(destination.name[:-1] + chr(0x1F9EA))
        launcher = destination / 'runtime' / prepare.LAUNCHER
        self.assertEqual(len(str(launcher)), 252)
        self.assertEqual(len(str(launcher).encode('utf-16-le')) // 2, 253)
        with self.assertRaisesRegex(ValueError, 'emuera_runtime_path_too_long'):
            admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertFalse(destination.exists())
