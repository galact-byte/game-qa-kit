"""在创建副本前拒绝 Windows 无法作为工作目录的 HSP 运行路径。"""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from gameqakit import admission
from plugins.hsp import prepare_authored as prepare


@unittest.skipUnless(os.name == 'nt', 'Windows working-directory path limit')
class HspPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='hsp-path-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'plugins/hsp/samples' / prepare.SCRIPT,
                        self.source / prepare.SCRIPT)
        self.artifacts = self.root / 'artifacts'
        self.artifacts.mkdir()
        data = b'unit-test runtime; never executed'
        (self.artifacts / prepare.RUNTIME).write_bytes(data)
        (self.artifacts / prepare.BRIDGE).write_bytes(b'unit-test bridge; never executed')
        patch = mock.patch.object(prepare, 'RUNTIME_SHA256', hashlib.sha256(data).hexdigest())
        patch.start()
        self.addCleanup(patch.stop)

    def destination(self, runtime_units):
        base = self.root / 'runtime'
        count = runtime_units - len(str(base).encode('utf-16-le')) // 2 - 1
        self.assertGreater(count, 0)
        return self.root / ('d' * count)

    def test_last_windows_cwd_length_is_not_rejected_by_this_guard(self):
        destination = self.destination(258)
        plan = admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertEqual(plan['destination'], str(destination))
        self.assertEqual(admission.revalidate_plan(plan), plan)
        self.assertFalse(destination.exists())

    def test_first_invalid_windows_cwd_is_rejected_before_any_copy(self):
        destination = self.destination(259)
        with self.assertRaisesRegex(ValueError, 'hsp_runtime_path_too_long'):
            admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertFalse(destination.exists())

    def test_revalidation_also_rejects_changed_destination_before_copy(self):
        plan = admission.make_plan(self.source, self.root / 'short', artifacts=self.artifacts)
        destination = self.destination(259)
        plan['destination'] = str(destination)
        with self.assertRaisesRegex(ValueError, 'hsp_runtime_path_too_long'):
            admission.revalidate_plan(plan)
        self.assertFalse(destination.exists())

    def test_non_bmp_path_counts_utf16_units_not_python_characters(self):
        destination = self.destination(258)
        destination = destination.with_name(destination.name[:-1] + chr(0x1F9EA))
        runtime = destination / 'runtime'
        self.assertEqual(len(str(runtime)), 258)
        self.assertEqual(len(str(runtime).encode('utf-16-le')) // 2, 259)
        with self.assertRaisesRegex(ValueError, 'hsp_runtime_path_too_long'):
            admission.make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertFalse(destination.exists())
