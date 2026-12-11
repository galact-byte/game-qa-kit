"""登记 KiriKiri 自写场景的非音频多路线与副本存读档回归。"""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from gameqakit import admission
from gameqakit.sessions import read_json
from plugins.kirikiri.host import FIXTURE, read_struct
from tests import test_suite_authored as shared
from tests.native_input_mcp import mcp

COMPONENT = os.environ.get('GAMEQAKIT_TEST_KIRIKIRI')


@unittest.skipUnless(os.name == 'nt' and COMPONENT, 'Requires registered KiriKiri runtime')
class SuiteKiriKiriTests(shared.AuthoredSuiteChecks, unittest.TestCase):
    engine = 'kirikiri'
    routes = [
        [('save', 'confirm', {'duration_ms': 120}, {'confirms': 1, 'value': 123}),
         ('released', 'wait', {'duration_ms': 60}, {'confirms': 1, 'value': 123})],
        [('save', 'confirm', {'duration_ms': 120}, {'confirms': 1, 'value': 123}),
         ('change', 'confirm', {'duration_ms': 120}, {'confirms': 2, 'value': 999}),
         ('released', 'wait', {'duration_ms': 60}, {'confirms': 2, 'value': 999})],
        [('save', 'confirm', {'duration_ms': 120}, {'confirms': 1, 'value': 123}),
         ('change', 'confirm', {'duration_ms': 120}, {'confirms': 2, 'value': 999}),
         ('load', 'confirm', {'duration_ms': 120}, {'confirms': 3, 'value': 123})],
    ]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-kirikiri-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        shutil.copyfile(FIXTURE, self.source / FIXTURE.name)
        self.artifacts = self.root / 'components'
        self.artifacts.mkdir()
        self.executable = self.artifacts / 'runtime.exe'
        shutil.copyfile(COMPONENT, self.executable)
        self.original = {p.name: admission.file_digest(p) for p in self.source.iterdir()}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('*.exe', 'tmp', 'appdata', 'localappdata'))

    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        portable = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        return mcp(folder, self.executable, command=[portable] if portable else None)

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertEqual(image.size, (640, 360))
            color = {1: (46, 204, 113), 2: (225, 68, 68), 3: (52, 152, 237)}[expected['confirms']]
            self.assertEqual(image.getpixel((0, 0)), color, str(path))
            self.assertEqual(image.getpixel((64, 128)), (52, 73, 94), str(path))

    def verify_native(self, destination, expected):
        observer = read_json(destination / 'bridge/observer.json')
        events = observer['events']
        self.assertEqual(len(events), 2 * expected['confirms'])
        self.assertEqual([event['kind'] for event in events], ['down', 'up'] * expected['confirms'])
        for event in events:
            query = 1 if event['kind'] == 'down' else 0
            self.assertEqual((event['query'], event['handler_query']), (query, query))
            self.assertTrue(event['after_original_handler'])
            self.assertEqual(event['other_key'], event['other_native'])
        self.assertEqual(observer['value'], expected['value'])
        self.assertFalse(observer['held'])
        self.assertEqual(Path(observer['application_path']), destination / 'runtime/runtime.exe')
        self.assertEqual(Path(observer['data_path']), destination / 'runtime/savedata')
        self.assertEqual(read_struct(destination / 'runtime/savedata/slot01.tjs')['value'], 123)
        state = read_json(destination / 'bridge/status.json')
        self.assertIs(state['paused'], True, state)
        self.assertEqual(state['held'], [], state)
