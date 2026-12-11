"""固定 Flash 场景的真实套件、输入消费、跨批审图与取消回收。"""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from gameqakit import admission
from gameqakit.sessions import read_json
from plugins.flash.prepare import SCRIPT
from tests import test_suite_authored as shared
from tests.native_input_mcp import mcp
from tests.test_flash_managed import EDGE, FIXTURE


@unittest.skipUnless(os.name == 'nt' and EDGE, 'Requires the registered Edge build')
class SuiteFlashTests(shared.AuthoredSuiteChecks, unittest.TestCase):
    engine = 'flash'
    executable = Path(EDGE) if EDGE else Path('msedge.exe')
    artifacts = executable.parent
    routes = [
        [('right', 'move', {'direction': 'right', 'duration_ms': 140}, {'press': True}),
         ('released', 'wait', {'duration_ms': 55}, {'press': False})],
        [('right', 'move', {'direction': 'right', 'duration_ms': 140}, {'press': True}),
         ('right-again', 'move', {'direction': 'right', 'duration_ms': 200}, {'press': True}),
         ('released', 'wait', {'duration_ms': 55}, {'press': False})],
        [('idle', 'wait', {'duration_ms': 55}, {'press': False}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 140}, {'press': True}),
         ('released', 'wait', {'duration_ms': 55}, {'press': False})],
    ]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-flash-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        shutil.copyfile(FIXTURE, self.source / SCRIPT)
        self.original = {SCRIPT: admission.file_digest(self.source / SCRIPT)}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('browser', 'ruffle', 'profile', 'tmp'))

    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        portable = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        return mcp(folder, self.executable, command=[portable] if portable else None)

    def rpc(self, client, tool_name, **arguments):
        result, images = super().rpc(client, tool_name, **arguments)
        if tool_name == 'route_step' and result.get('state') == 'done':
            self.command_id = result['command_id']
        elif tool_name == 'suite_advance' and result.get('pending_review'):
            gate = result['pending_review']
            row = next(row for row in result['cases'] if row['case_id'] == gate['case_id'])
            step = next(step for step in row['steps'] if step['step_id'] == gate['step_id'])
            self.command_id = step['command_id']
        return result, images

    def verify_picture(self, path, expected):
        # This SWF moves only while Right is held; a final release image alone
        # cannot demonstrate input consumption. verify_native also checks the press image.
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertEqual(image.size, (320, 240))
            self.assertEqual(image.getpixel((48, 110)), (80, 240, 100), str(path))
            self.assertEqual(image.getpixel((136, 110)), (35, 62, 95), str(path))

    def verify_native(self, destination, expected):
        bridge = destination / 'bridge'
        receipt = read_json(bridge / 'results' / (self.command_id + '.json'))
        self.assertIs(receipt['ok'], True, receipt)
        self.assertEqual(receipt['held'], [])
        for name in ('consumed', 'press_consumed', 'release_consumed'):
            self.assertIs(receipt[name], expected['press'], receipt)
        self.assertEqual(receipt['engine'], 'flash')
        self.assertEqual(admission.file_digest(bridge / receipt['screenshot']), receipt['screenshot_sha256'])
        if expected['press']:
            with Image.open(bridge / receipt['pressed_screenshot']) as picture:
                image = picture.convert('RGB')
                self.assertEqual(image.getpixel((136, 110)), (80, 240, 100))
                self.assertEqual(image.getpixel((48, 110)), (35, 62, 95))
        else:
            self.assertIsNone(receipt.get('pressed_screenshot'))
        state = read_json(bridge / 'status.json')
        self.assertIs(state['paused'], True)
        self.assertEqual(state['held'], [])
        self.assertIs(state['audio_muted'], True)
        self.assertEqual(state['audio_policy'], 'chromium-mute-audio')
