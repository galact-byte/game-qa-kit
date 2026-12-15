"""Unity Mono 超长运行路径在复制和启动前给出可操作的错误。"""
import os
from pathlib import Path
import unittest

from gameqakit.admission import make_plan
from plugins.unity import prepare as unity
from tests.test_unity_authored_admission import AuthoredUnityFixture


@unittest.skipUnless(os.name == 'nt', 'Windows Mono loader path limits')
class UnityRuntimePathTests(AuthoredUnityFixture):
    def setUp(self):
        super().setUp()
        self.assembly = 'GameQaUnityProbe_Data/Managed/UnityEngine.RuntimeInitializeOnLoadManagerInitializerModule.dll'
        file = self.source / self.assembly
        file.write_bytes(b'approved component')
        self.catalog[self.assembly] = unity.file_digest(file)

    def destination_for_units(self, units, *, unicode=False):
        root = self.root / ('路径😀' if unicode else 'paths')
        suffix = '/runtime/' + self.assembly
        needed = units - len((str(root) + suffix).encode('utf-16-le')) // 2 - 1
        self.assertGreater(needed, 0)
        return root / ('a' * needed)

    def test_plan_accepts_last_legacy_file_length_without_creating_destination(self):
        destination = self.destination_for_units(259)
        self.assertEqual(len(str(destination / 'runtime' / self.assembly)), 259)
        plan = make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertEqual(Path(plan['destination']), destination)
        self.assertFalse(destination.exists())

    def test_plan_rejects_first_unsupported_file_length_before_copy(self):
        destination = self.destination_for_units(260)
        with self.assertRaisesRegex(ValueError, 'unity_runtime_path_too_long') as error:
            make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertIn('较短', str(error.exception))
        self.assertIn(self.assembly, str(error.exception).replace('\\', '/'))
        self.assertFalse(destination.exists())

    def test_non_bmp_characters_count_as_two_windows_path_units(self):
        destination = self.destination_for_units(260, unicode=True)
        self.assertEqual(len(str(destination / 'runtime' / self.assembly)), 259)
        with self.assertRaisesRegex(ValueError, 'unity_runtime_path_too_long'):
            make_plan(self.source, destination, artifacts=self.artifacts)
        self.assertFalse(destination.exists())

    def test_preparation_checks_actual_session_path_before_creating_any_files(self):
        plan = make_plan(self.source, self.destination_for_units(259), artifacts=self.artifacts)
        destination = self.destination_for_units(260)
        plan['destination'] = str(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.assertRaisesRegex(ValueError, 'unity_runtime_path_too_long'):
            unity.prepare(plan)
        self.assertFalse(destination.exists())


if __name__ == '__main__':
    unittest.main()
