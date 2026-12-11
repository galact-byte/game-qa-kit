"""登记 Artemis／GameMaker 自写场景的真实多路线、消费与回收验证。"""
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
from tests.test_artemis_managed import marker as artemis_marker
from tests.test_gamemaker_managed import marker as gamemaker_marker

ROOT = Path(__file__).resolve().parents[1]
ARTEMIS = os.environ.get('GAMEQAKIT_TEST_ARTEMIS_COMPONENTS')
GAMEMAKER = os.environ.get('GAMEQAKIT_TEST_GAMEMAKER_COMPONENTS')


class RegisteredSuiteChecks(shared.AuthoredSuiteChecks):
    routes = [
        [('right', 'move', {'direction': 'right', 'duration_ms': 300}, {'press': True}),
         ('released', 'wait', {'duration_ms': 200}, {'press': False})],
        [('right', 'move', {'direction': 'right', 'duration_ms': 300}, {'press': True}),
         ('right-again', 'move', {'direction': 'right', 'duration_ms': 400}, {'press': True}),
         ('released', 'wait', {'duration_ms': 200}, {'press': False})],
        [('idle', 'wait', {'duration_ms': 200}, {'press': False}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 300}, {'press': True}),
         ('released', 'wait', {'duration_ms': 200}, {'press': False})],
    ]

    def source_snapshot(self):
        return {p.relative_to(self.source).as_posix(): admission.file_digest(p)
                for p in self.source.rglob('*') if p.is_file()}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-' + self.engine + '-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        shutil.copytree(ROOT / self.sample, self.source)
        self.original = self.source_snapshot()
        self.positions = {}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('*.exe', '*.dll', 'data.win', 'tmp', 'savedata'))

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
        position = self.marker(path)
        self.assertGreaterEqual(position, 80, str(path))
        self.assertLessEqual(position, self.max_x, str(path))

    def verify_native(self, destination, expected):
        bridge = destination / 'bridge'
        receipt = read_json(bridge / 'results' / (self.command_id + '.json'))
        self.assertIs(receipt['ok'], True, receipt)
        self.assertEqual(receipt['engine'], self.engine)
        self.assertEqual(receipt['held'], [])
        for field in ('consumed', 'press_consumed', 'release_consumed'):
            self.assertIs(receipt[field], expected['press'], receipt)
        picture = bridge / receipt['screenshot']
        self.assertEqual(admission.file_digest(picture), receipt['screenshot_sha256'])
        position = self.marker(picture)
        previous = self.positions.get(str(bridge), 80)
        if expected['press']:
            self.assertGreater(position, previous, receipt)
            self.assertGreater(receipt['target_release_sample'], receipt['target_press_sample'], receipt)
        else:
            self.assertEqual(position, previous, receipt)
        self.positions[str(bridge)] = position
        state = read_json(bridge / 'status.json')
        self.assertIs(state['paused'], True, state)
        self.assertIs(state['target_paused'], True, state)
        self.assertEqual(state['target_ack_kind'], 4)
        self.assertEqual(state['held'], [])

    def assert_cleanup(self, state):
        self.assertIs(state['settled'], True)
        for row in state['cases']:
            if row.get('lifecycle'):
                self.assertIs(row['cleanup_verified'], True, row)
                session = row['lifecycle']['session']
                self.assertTrue(session['target_exited'] and session['release_confirmed'])
                self.assertTrue(session['source_unchanged'] and session['runtime_source_unchanged'])
                self.assertFalse(_pid_path(session['pid']))
        self.assertEqual(self.source_snapshot(), self.original)


@unittest.skipUnless(os.name == 'nt' and ARTEMIS, 'Requires registered Artemis components')
class SuiteArtemisTests(RegisteredSuiteChecks, unittest.TestCase):
    engine = 'artemis'
    sample = 'plugins/artemis/samples/authored'
    artifacts = Path(ARTEMIS) if ARTEMIS else Path('.')
    executable = artifacts / 'HaitokunoShoudou.exe'
    marker = staticmethod(artemis_marker)
    max_x = 540


@unittest.skipUnless(os.name == 'nt' and GAMEMAKER, 'Requires registered GameMaker YYC components')
class SuiteGameMakerTests(RegisteredSuiteChecks, unittest.TestCase):
    engine = 'gamemaker'
    sample = 'plugins/gamemaker/samples'
    artifacts = Path(GAMEMAKER) if GAMEMAKER else Path('.')
    executable = artifacts / 'gameqa-gamemaker.exe'
    marker = staticmethod(gamemaker_marker)
    max_x = 580
