"""真实 MCP 多路线：固定 Unity Mono 自写场景，不扩展商业构建范围。"""
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest

from PIL import Image
import psutil

from gameqakit.sessions import read_json
from plugins.unity import prepare
from tests.native_input_mcp import mcp
from tests.test_suite_authored import AuthoredSuiteChecks

SOURCE = os.environ.get('GAMEQAKIT_TEST_UNITY_SUITE_SOURCE')
ARTIFACTS = os.environ.get('GAMEQAKIT_TEST_UNITY_SUITE_ARTIFACTS')


@unittest.skipUnless(os.name == 'nt' and SOURCE and ARTIFACTS,
                     'Requires registered authored Unity suite source and artifacts')
class SuiteUnityTests(AuthoredSuiteChecks, unittest.TestCase):
    engine = 'unity_mono'
    runtime_integrity_field = 'external_unchanged'
    routes = [
        [('right', 'move', {'direction': 'right', 'frames': 4}, {'x': .4, 'menu': False, 'clicks': 0}),
         ('released', 'wait', {'frames': 4}, {'x': .4, 'menu': False, 'clicks': 0})],
        [('confirm', 'confirm', {'frames': 4}, {'x': 0, 'menu': True, 'clicks': 1}),
         ('cancel', 'cancel', {'frames': 4}, {'x': 0, 'menu': False, 'clicks': 1}),
         ('click', 'click', {'x': 104, 'y': 710, 'frames': 4}, {'x': 0, 'menu': False, 'clicks': 2})],
        [('right', 'move', {'direction': 'right', 'frames': 4}, {'x': .4, 'menu': False, 'clicks': 0}),
         ('left', 'move', {'direction': 'left', 'frames': 4}, {'x': 0, 'menu': False, 'clicks': 0}),
         ('released', 'wait', {'frames': 4}, {'x': 0, 'menu': False, 'clicks': 0})],
    ]

    def setUp(self):
        self.source, self.artifacts = Path(SOURCE), Path(ARTIFACTS)
        self.executable = self.source / 'GameQaUnityProbe.exe'
        self.original = prepare.manifest(self.source)
        self.component_original = prepare.artifact_digests(self.artifacts)
        self.assertEqual(prepare.inspect(self.source, self.artifacts), [])
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            scenario = ('repeat' if 'two_batches' in self._testMethodName else
                        'cancel' if 'cancel' in self._testMethodName else 'failed-review')
            self.root = Path(evidence) / 'unity' / scenario
            self.root.mkdir(parents=True, exist_ok=False)
        else:
            temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-unity-')
            self.addCleanup(temporary.cleanup)
            self.root = Path(temporary.name)
        self.addCleanup(self.assert_originals)

    def assert_originals(self):
        self.assertEqual(prepare.manifest(self.source), self.original)
        self.assertEqual(prepare.artifact_digests(self.artifacts), self.component_original)

    @contextmanager
    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        frozen = os.environ.get('GAMEQAKIT_TEST_UNITY_SUITE_MCP')
        command = [frozen] if frozen else None
        with mcp(folder, self.executable, command=command) as client:
            if frozen:
                self.assertEqual(Path(psutil.Process(client.child.pid).exe()).resolve(), Path(frozen).resolve())
            yield client

    def wait_state(self, client, destination, expected):
        state = super().wait_state(client, destination, expected)
        if expected == 'ready_paused':
            target = psutil.Process(state['pid'])
            self.assertEqual(Path(target.exe()).resolve(),
                             (destination / 'runtime/GameQaUnityProbe.exe').resolve())
            self.assertEqual(Path(state['bridge_directory']).resolve(), (destination / 'bridge').resolve())
            self.assertEqual(state['session_id'], read_json(destination / 'bridge/connection.json')['session_id'])
            self.assertGreater(target.create_time(), 0)
        return state

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertEqual(image.size, (1024, 768))
            green = [x for x in range(image.width) if image.getpixel((x, 384)) == (0, 255, 0)]
            self.assertEqual(len(green), 60, str(path))
            self.assertAlmostEqual((min(green) + max(green) + 1) / 2,
                                   512 + 60 * expected['x'], delta=1, msg=str(path))

    def verify_native(self, destination, expected):
        state = read_json(destination / 'bridge/status.json')
        position = next(row['position'] for row in state['root_transforms']
                        if row['name'] == 'InputControlledPlayer')
        self.assertAlmostEqual(position[0], expected['x'], places=5)
        self.assertAlmostEqual(position[1], 0, places=5)
        text = '\n'.join(state['ui_text'])
        self.assertEqual('MENU OPEN' in text, expected['menu'])
        self.assertIn('CLICKS=' + str(expected['clicks']), text)
        self.assertEqual((state['paused'], state['held']), (True, []))

    def assert_cleanup(self, state):
        self.assertIs(state['settled'], True)
        for row in state['cases']:
            if row.get('lifecycle'):
                self.assertIs(row['cleanup_verified'], True, row)
                session = row['lifecycle']['session']
                for field in ('target_exited', 'release_confirmed', 'source_unchanged',
                              'external_unchanged', 'registry_unchanged', 'private_link_removed'):
                    self.assertIs(session[field], True, (field, session))
                self.assertFalse(psutil.pid_exists(session['pid']) and
                                 psutil.Process(session['pid']).exe() == session['exe_path'])
        self.assert_originals()
