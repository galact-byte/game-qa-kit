"""登记 HSP 自写字节码的真实 MCP 路线及原生位移回归。"""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from gameqakit import admission
from gameqakit.sessions import read_json
from tests import test_suite_authored as shared
from tests.native_input_mcp import mcp

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = os.environ.get('GAMEQAKIT_TEST_HSP')


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered HSP components')
class SuiteHspTests(shared.AuthoredSuiteChecks, unittest.TestCase):
    engine = 'hsp3'
    runtime_integrity_field = 'artifact_unchanged'
    artifacts = Path(COMPONENTS) if COMPONENTS else Path('.')
    executable = artifacts / 'hsp3.exe'
    routes = [
        [('right', 'move', {'direction': 'right', 'frames': 6}, {'x': 52, 'menu': 0}),
         ('released', 'wait', {'frames': 2}, {'x': 52, 'menu': 0})],
        [('confirm', 'confirm', {'frames': 2}, {'x': 40, 'menu': 1}),
         ('right', 'move', {'direction': 'right', 'frames': 6}, {'x': 52, 'menu': 1}),
         ('cancel', 'cancel', {'frames': 2}, {'x': 52, 'menu': 0})],
        [('right', 'move', {'direction': 'right', 'frames': 6}, {'x': 52, 'menu': 0}),
         ('right-again', 'move', {'direction': 'right', 'frames': 10}, {'x': 72, 'menu': 0}),
         ('released', 'wait', {'frames': 2}, {'x': 72, 'menu': 0})],
    ]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-hsp3-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        shutil.copytree(ROOT / 'plugins/hsp/samples', self.source)
        self.original = {p.name: admission.file_digest(p) for p in self.source.iterdir()}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('*.exe', '*.dll', 'tmp'))

    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        portable = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        return mcp(folder, self.executable, command=[portable] if portable else None)

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            points = [i for i, color in enumerate(image.getdata()) if color == (0, 100, 200)]
            self.assertTrue(points, str(path))
            left = min(i % image.width for i in points)
            top = min(i // image.width for i in points)
            self.assertAlmostEqual(left * 640 / image.width, expected['x'], delta=1.5, msg=str(path))
            self.assertAlmostEqual(top * 480 / image.height, 240, delta=1.5, msg=str(path))

    def verify_native(self, destination, expected):
        observed = read_json(destination / 'runtime/observed.json')
        self.assertEqual({key: observed[key] for key in expected}, expected)
        self.assertEqual(observed['y'], 240)
        self.assertEqual((observed['clicks'], observed['native']), (0, 0))
        state = read_json(destination / 'bridge/status.json')
        self.assertIs(state['paused'], True, state)
        self.assertEqual(state['held'], [], state)
