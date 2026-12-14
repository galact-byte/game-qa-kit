"""固定自写 Unity 场景的独立准入与副本准备行为。"""
import gc
import hashlib
import importlib.util
from importlib.machinery import ModuleSpec
import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from gameqakit.admission import inspect as inspect_source, make_plan, revalidate_plan
from plugins.unity import prepare as unity
from plugins.unity.session import UnitySession


class FakeObject:
    def __init__(self, name, values):
        from types import SimpleNamespace
        self.type = SimpleNamespace(name=name)
        self.values = values

    def read_typetree(self):
        return dict(self.values)

    def save_typetree(self, values):
        self.values = values


class AuthoredUnityFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source, self.artifacts = self.root / 'source', self.root / 'artifacts'
        self.destination = self.root / 'qa/session'
        self.destination.parent.mkdir()
        files = {
            'GameQaUnityProbe.exe': b'fixture exe', 'UnityPlayer.dll': b'fixture player',
            'GameQaUnityProbe_Data/globalgamemanagers': b'fixture settings',
            'GameQaUnityProbe_Data/app.info': b'GameQaKitAuthored\nUnityControlProbe\n',
            'GameQaUnityProbe_Data/Managed/Assembly-CSharp.dll': b'fixture game',
            'GameQaUnityProbe_Data/GameQaFixture/ProbeHarness.dll': b'fixture harness',
            'GameQaUnityProbe_Data/GameQaFixture/AudioProbe.dll': b'fixture audio',
        }
        self.catalog = {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}
        for name, body in files.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        patcher = mock.patch.object(unity, 'AUTHORED_MONO_2020', self.catalog, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(unity, 'local_low', return_value=self.root / 'LocalLow')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.artifacts.mkdir()
        for name in ('winhttp.dll', 'GameQaBridge.dll', *('BepInEx/core/' + name for name in unity.CORE_DLLS)):
            path = self.artifacts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'approved component')
        patcher = mock.patch.object(unity, 'LOADER_DIGEST', hashlib.sha256(b'approved component').hexdigest())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.objects = [FakeObject('PlayerSettings', {'companyName': 'GameQaKitAuthored', 'productName': 'UnityControlProbe'}),
                        FakeObject('AudioManager', {'m_Volume': .65, 'm_DisableAudio': False, 'm_SampleRate': 48000})]
        from types import SimpleNamespace
        env = SimpleNamespace(objects=self.objects, file=SimpleNamespace(save=lambda: json.dumps(
            {obj.type.name: obj.values for obj in self.objects}).encode()))
        patcher = mock.patch.dict('sys.modules', {'UnityPy': SimpleNamespace(
            load=lambda _: env, __spec__=ModuleSpec('UnityPy', loader=None))})
        patcher.start()
        self.addCleanup(patcher.stop)


class AuthoredUnityAdmissionTests(AuthoredUnityFixture):
    def test_exact_registered_source_has_an_independent_profile_and_disclosed_plan(self):
        result = inspect_source(self.source, artifacts=self.artifacts)
        self.assertEqual(result['launch_readiness'], 'ready', result)
        profile = unity.build_profile(self.source)
        self.assertEqual(profile['profile_id'], 'unity-mono-legacy-authored-fixed')
        self.assertEqual(profile['executable'], 'GameQaUnityProbe.exe')
        plan = make_plan(self.source, self.destination, artifacts=self.artifacts)
        self.assertEqual(plan['backend'], 'unity_mono_legacy')
        self.assertEqual(plan['engine'], 'unity_mono')
        self.assertEqual(plan['unity_profile'], profile['profile_id'])
        self.assertEqual(plan['source_digests'], self.catalog)
        self.assertTrue(any('固定自写场景' in text for text in plan['changes']))
        self.assertEqual(revalidate_plan(plan), plan)

    def test_changed_executable_runtime_settings_game_and_fixture_are_rejected(self):
        for name in self.catalog:
            with self.subTest(name=name):
                path = self.source / name
                body = path.read_bytes()
                path.write_bytes(body + b'changed')
                result = inspect_source(self.source, artifacts=self.artifacts)
                self.assertEqual(result['launch_readiness'], 'blocked')
                self.assertIn('source_not_ready', [item['code'] for item in result['blockers']])
                path.write_bytes(body)

    def test_missing_or_additional_source_file_is_not_a_registered_build(self):
        source_file = self.source / 'GameQaUnityProbe_Data/GameQaFixture/AudioProbe.dll'
        body = source_file.read_bytes()
        source_file.unlink()
        self.assertEqual(inspect_source(self.source, artifacts=self.artifacts)['launch_readiness'], 'blocked')
        source_file.write_bytes(body)
        for name in ('unexpected.dll', '.gameqakit-probe', 'BepInEx/plugins/foreign.dll'):
            with self.subTest(name=name):
                path = self.source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'not registered')
                self.assertEqual(inspect_source(self.source, artifacts=self.artifacts)['launch_readiness'], 'blocked')
                path.unlink()

    def test_authored_name_does_not_authorize_a_renamed_commercial_game(self):
        (self.source / 'GameQaUnityProbe_Data/Managed/Assembly-CSharp.dll').write_bytes(b'commercial game')
        self.assertEqual(inspect_source(self.source, artifacts=self.artifacts)['launch_readiness'], 'blocked')

    def test_changes_after_inspection_are_rejected_before_creating_a_copy(self):
        plan = make_plan(self.source, self.destination, artifacts=self.artifacts)
        (self.source / 'GameQaUnityProbe_Data/GameQaFixture/ProbeHarness.dll').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            revalidate_plan(plan)
        self.assertFalse(self.destination.exists())

    def test_commercial_profile_does_not_gain_authored_fixture_plugins(self):
        commercial = self.root / 'commercial'
        commercial.mkdir()
        (commercial / 'Taimashi.exe').write_bytes(b'unregistered commercial')
        profile = unity.build_profile(commercial)
        self.assertEqual(profile['profile_id'], 'unity-mono-legacy-taimashi-fixed')
        self.assertNotIn('fixture_plugins', profile)
        self.assertNotEqual(inspect_source(commercial, artifacts=self.artifacts)['launch_readiness'], 'ready')


class AuthoredUnityPreparationTests(AuthoredUnityFixture):
    def test_prepare_installs_only_registered_fixture_and_preserves_source_and_audio_engine(self):
        plan = make_plan(self.source, self.destination, artifacts=self.artifacts)
        record, baseline = unity.prepare(plan)
        runtime = self.destination / 'runtime'
        self.assertEqual(unity.source_digests(self.source), self.catalog)
        plugins = runtime / 'BepInEx/plugins/GameQaKit'
        self.assertEqual({path.name for path in plugins.iterdir()}, {'GameQaBridge.dll', 'ProbeHarness.dll', 'AudioProbe.dll'})
        for name in ('ProbeHarness.dll', 'AudioProbe.dll'):
            self.assertEqual((plugins / name).read_bytes(), (self.source / 'GameQaUnityProbe_Data/GameQaFixture' / name).read_bytes())
        settings = json.loads((runtime / 'GameQaUnityProbe_Data/globalgamemanagers').read_bytes())
        self.assertEqual(settings['AudioManager'], {'m_Volume': 0.0, 'm_DisableAudio': False, 'm_SampleRate': 48000})
        self.assertEqual(settings['PlayerSettings']['companyName'], record['company'])
        self.assertNotEqual(record['company'], 'GameQaKitAuthored')
        self.assertEqual(settings['PlayerSettings']['productName'], 'CompatibilityProbe')
        self.assertEqual(baseline, unity.manifest(runtime))

    def test_modified_fixture_cannot_be_copied_from_an_old_plan(self):
        plan = make_plan(self.source, self.destination, artifacts=self.artifacts)
        (self.source / 'GameQaUnityProbe_Data/GameQaFixture/AudioProbe.dll').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            UnitySession(plan).prepare()
        self.assertFalse(self.destination.exists())


@unittest.skipUnless(os.environ.get('GAMEQAKIT_TEST_UNITY_AUTHORED_SOURCE') and
                     importlib.util.find_spec('UnityPy'),
                     'Requires registered authored Unity settings and existing UnityPy')
class AuthoredUnitySettingsHandleTests(unittest.TestCase):
    def setUp(self):
        source = Path(os.environ['GAMEQAKIT_TEST_UNITY_AUTHORED_SOURCE'])
        body = (source / 'GameQaUnityProbe_Data/globalgamemanagers').read_bytes()
        self.assertEqual(hashlib.sha256(body).hexdigest(),
                         unity.AUTHORED_MONO_2020['GameQaUnityProbe_Data/globalgamemanagers'])
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / 'GameQaUnityProbe.exe').write_bytes(b'profile selection only; never executed')
        self.data = root / 'GameQaUnityProbe_Data'
        self.data.mkdir()
        self.settings = self.data / 'globalgamemanagers'
        self.settings.write_bytes(body)
        (self.data / 'app.info').write_text('GameQaKitAuthored\nUnityControlProbe\n', encoding='utf-8')

    def assert_patch_releases_file(self, patch, *, fails=False):
        # Cancellation must work before cyclic GC runs, including validation failures.
        enabled = gc.isenabled()
        gc.disable()
        try:
            if fails:
                with self.assertRaises(ValueError):
                    patch()
            else:
                patch()
            import psutil
            held = [row.path for row in psutil.Process().open_files()
                    if Path(row.path).resolve() == self.settings.resolve()]
            self.assertEqual(held, [], 'Settings handle must not outlive preparation')
            self.settings.unlink()
            self.assertFalse(self.settings.exists())
        finally:
            gc.collect()
            if enabled:
                gc.enable()

    def test_mono_settings_can_be_removed_immediately_after_preparation(self):
        self.assert_patch_releases_file(lambda: unity.patch_settings(self.data, 'PrivateCompany'))

    def test_input_settings_can_be_removed_immediately_after_preparation(self):
        self.assert_patch_releases_file(lambda: unity.patch_input_settings(
            self.data, 'Q' * len('GameQaKitAuthored'), 'Q' * len('UnityControlProbe')))

    def test_mono_identity_failure_does_not_keep_settings_open(self):
        profile = {**unity.build_profile(self.data.parent), 'company': 'UnexpectedCompany'}
        with mock.patch.object(unity, 'build_profile', return_value=profile):
            self.assert_patch_releases_file(lambda: unity.patch_settings(self.data, 'PrivateCompany'), fails=True)

    def test_input_identity_marker_failure_does_not_keep_settings_open(self):
        self.assert_patch_releases_file(lambda: unity.patch_input_settings(self.data, 'X', 'Y'), fails=True)


if __name__ == '__main__':
    unittest.main()
