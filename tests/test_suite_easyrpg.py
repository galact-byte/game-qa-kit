"""固定 EasyRPG 场景的真实套件、移动回执、跨批审图与取消回收。"""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from gameqakit import admission
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from tests import test_suite_authored as shared
from tests.native_input_mcp import mcp
from tests.test_easyrpg_admission import COMPONENTS, ROOT
from tests.test_easyrpg_managed import character_x


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered EasyRPG runtime')
class SuiteEasyRpgTests(shared.AuthoredSuiteChecks, unittest.TestCase):
    engine = 'easyrpg'
    artifacts = Path(COMPONENTS) if COMPONENTS else Path('.')
    executable = artifacts / 'GameQaEasyRpg.exe'
    routes = [
        [('right', 'move', {'direction': 'right', 'duration_ms': 180}, {'move': True}),
         ('released', 'wait', {'duration_ms': 180}, {'move': False})],
        [('idle', 'wait', {'duration_ms': 180}, {'move': False}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 180}, {'move': True}),
         ('released', 'wait', {'duration_ms': 180}, {'move': False})],
        [('right', 'move', {'direction': 'right', 'duration_ms': 180}, {'move': True}),
         ('right-again', 'move', {'direction': 'right', 'duration_ms': 180}, {'move': True}),
         ('released', 'wait', {'duration_ms': 180}, {'move': False})],
    ]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-easyrpg-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        shutil.copytree(ROOT / 'plugins/easyrpg/samples/rm2k', self.source)
        self.original = self.source_digest()
        self.positions = {}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('*.exe', 'tmp'))

    def source_digest(self):
        return {str(path.relative_to(self.source)): admission.file_digest(path)
                for path in self.source.rglob('*') if path.is_file()}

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
        self.assertGreaterEqual(character_x(path), 0)

    def verify_native(self, destination, expected):
        bridge = destination / 'bridge'
        receipt = read_json(bridge / 'results' / (self.command_id + '.json'))
        state = read_json(bridge / 'status.json')
        self.assertIs(receipt['ok'], True, receipt)
        self.assertEqual(receipt['held'], [])
        self.assertEqual(receipt['engine'], 'easyrpg')
        for key in ('press_consumed', 'release_consumed'):
            self.assertIs(receipt[key], expected['move'], receipt)
        current = character_x(bridge / receipt['screenshot'])
        if bridge not in self.positions:
            # 每个新副本从就绪首图独立取起点，不假定某个固定像素坐标。
            first = bridge / 'screenshots' / 'startup.png'
            self.positions[bridge] = character_x(first)
        previous = self.positions[bridge]
        if expected['move']:
            self.assertGreater(receipt['target_release_frame'], receipt['target_press_frame'])
            self.assertGreater(current, previous + 10)
        else:
            # 松键时角色可能仍在完成已开始的一格；不得把这段动画误判成新按键。
            self.assertGreaterEqual(current, previous)
        self.positions[bridge] = current
        self.assertIs(state['paused'], True)
        self.assertIs(state['target_paused'], True)
        self.assertEqual(state['held'], [])
        self.assertIs(state['audio_disabled_by_launch'], True)

    def assert_cleanup(self, report):
        # 基类面向平面工程；RM2K 样本含嵌套图像文件，需逐文件递归复核。
        self.assertIs(report['settled'], True)
        for case in report['cases']:
            if not case.get('lifecycle'):
                continue
            session = case['lifecycle']['session']
            self.assertTrue(case['cleanup_verified'], case)
            self.assertTrue(session['target_exited'] and session['release_confirmed'], session)
            self.assertTrue(session['source_unchanged'] and session['runtime_source_unchanged'], session)
            self.assertFalse(_pid_path(session['pid']))
            self.assertFalse(_pid_path(session['worker_pid']))
        self.assertEqual(self.source_digest(), self.original)
