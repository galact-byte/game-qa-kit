"""Registered Tyrano routes reuse the suite lifecycle checks with native phase evidence."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from gameqakit import admission
from gameqakit.sessions import read_json
from plugins.tyrano.prepare import PLUGIN, SCRIPT, EXECUTABLE
from tests.test_suite_authored import AuthoredSuiteChecks
from tests.test_tyrano_bridge import COMPONENTS


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Tyrano components')
class SuiteTyranoTests(AuthoredSuiteChecks, unittest.TestCase):
    engine = 'tyranoscript'
    artifacts = Path(COMPONENTS)
    executable = artifacts / EXECUTABLE
    routes = [
        [('confirm', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('released', 'wait', {'duration_ms': 50}, {'x': 160, 'phase': 1})],
        [('wait', 'wait', {'duration_ms': 50}, {'x': 60, 'phase': 0}),
         ('confirm', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('released', 'wait', {'duration_ms': 50}, {'x': 160, 'phase': 1})],
        [('confirm', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('confirm-again', 'confirm', {'duration_ms': 70}, {'x': 260, 'phase': 2}),
         ('released', 'wait', {'duration_ms': 50}, {'x': 260, 'phase': 2})],
    ]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-tyrano-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        shutil.copyfile(PLUGIN / 'samples' / SCRIPT, self.source / SCRIPT)
        self.original = {SCRIPT: admission.file_digest(self.source / SCRIPT)}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('runtime', 'appdata', 'localappdata', 'tmp'))

    def verify_picture(self, path, expected):
        color = (64, 192, 128) if expected['phase'] % 2 else (255, 128, 32)
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertEqual(image.width * 320, image.height * 480)
            points = [index % image.width for index, pixel in enumerate(image.getdata()) if pixel == color]
        self.assertGreaterEqual(len(points), 1500, str(path))
        self.assertLessEqual(abs(min(points) * 480 / image.width - expected['x']), 1, str(path))

    def verify_native(self, destination, expected):
        state = read_json(destination / 'fixture.json')
        self.assertEqual(state['phase'], expected['phase'])
        self.assertFalse(state['keyHeld'])
        self.assertEqual([(event['type'], event['code']) for event in state['events']],
                         [('keydown', 13), ('keyup', 13)] * expected['phase'])
