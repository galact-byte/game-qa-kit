"""真实 MCP 多路线：固定 Ren'Py/Godot 场景，时间动作与帧动作分别验收。"""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from PIL import Image

from gameqakit import admission, route_suite, suite_run
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from plugins.renpy.prepare import BRIDGE, SOURCE_SHA256, EXECUTABLE
from tests.native_input_mcp import mcp, until
from tests.test_godot_bridge import fixture_pack, RUNTIME as GODOT
from tests.test_renpy_bridge import RUNTIME as RENPY


class AuthoredSuiteChecks:
    runtime_integrity_field = 'runtime_source_unchanged'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-' + self.engine + '-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        if self.engine == 'renpy':
            for name in SOURCE_SHA256:
                shutil.copyfile(BRIDGE.parent / 'samples' / name, self.source / name)
        else:
            fixture_pack(self.source / 'fixture.pck')
        self.original = {p.name: admission.file_digest(p) for p in self.source.iterdir()}
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root,
                Path(evidence) / self.engine / self._testMethodName, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('lib', 'renpy', '*.exe', 'appdata', 'localappdata', 'tmp'))

    def rpc(self, client, tool_name, **arguments):
        client.send('tools/call', {'name': tool_name, 'arguments': arguments})
        # Match the production MCP client's planning budget; action calls remain bounded at 10 seconds.
        timeout = 300 if tool_name in {'game_inspect', 'suite_inspect', 'suite_start'} else 10
        response = client.responses.get(timeout=timeout)
        client.records[-1].update(response=response, received_at=time.time())
        self.assertEqual(response['id'], client.number)
        self.assertNotIn('error', response)
        result = json.loads(response['result']['content'][0]['text'])
        images = []
        for part in response['result']['content']:
            if part.get('type') == 'image':
                raw = base64.b64decode(part.pop('data'), validate=True)
                part.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                images.append(part)
        return result, images

    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        return mcp(folder, self.executable)

    def wait_state(self, client, destination, expected):
        def poll():
            state, _ = self.rpc(client, 'game_status', directory=str(destination))
            terminal = state['state'] in {'stopped', 'failed', 'cleanup_failed'}
            if terminal and state['state'] != expected:
                self.fail(str(state))
            if state['state'] == expected and (not terminal or not state['worker_alive']):
                return state
        return until(poll, seconds=35)

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertGreaterEqual(image.width, 320)
            self.assertGreaterEqual(image.height, 240)
            row = round(105 * image.height / 240)
            color = (255, 0, 0) if expected.get('clicks') else (255, 128, 32)
            orange = [x for x in range(image.width) if image.getpixel((x, row)) == color]
            self.assertTrue(orange, path)
            self.assertAlmostEqual(min(orange) * 320 / image.width, expected['x'], delta=1, msg=str(path))

    def verify_native(self, destination, expected):
        state = read_json(destination / ('fixture.json' if self.engine == 'renpy' else 'fixture-state.json'))
        self.assertEqual({key: state[key] for key in expected}, expected)
        self.assertFalse(state['held' if self.engine == 'renpy' else 'right_pressed'])

    def make_suite(self, client, routes):
        cases = []
        self.expected = {}
        for index, steps in enumerate(routes):
            destination = self.root / ('reference-' + str(index))
            result, _ = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=str(self.artifacts),
                                 destination=str(destination))
            self.assertEqual(result['launch_readiness'], 'ready', result)
            plan = result['plan']
            self.rpc(client, 'game_prepare', plan=plan, request_id='prepare-' + str(index), confirm=True)
            self.wait_state(client, destination, 'prepared')
            self.rpc(client, 'game_start', directory=str(destination), fingerprint=plan['fingerprint'],
                     request_id='start-' + str(index), confirm=True)
            ready = self.wait_state(client, destination, 'ready_paused')
            self.assertEqual((ready['paused'], ready['held']), (True, []))
            self.rpc(client, 'game_bind', directory=ready['bridge_directory'], session_id=ready['session_id'], confirm=True)
            self.rpc(client, 'control_resume', command_id='resume-' + str(index), confirm=True)
            self.rpc(client, 'route_begin', goal='自写场景路线 ' + str(index), confirm=True)
            for step_id, action, options, expected in steps:
                result, _ = self.rpc(client, 'route_step', step_id=step_id, label=step_id,
                                     action=action, confirm=True, **options)
                self.assertEqual(result['state'], 'done', result)
                self.assertIs(result['pause_confirmed'], True)
                self.verify_picture(result['screenshot'], expected)
                self.verify_native(destination, expected)
            self.rpc(client, 'game_stop', directory=str(destination), request_id='stop-' + str(index), confirm=True)
            stopped = self.wait_state(client, destination, 'stopped')
            self.assertTrue(stopped['target_exited'] and stopped['release_confirmed'] and stopped['source_unchanged'])
            self.assertTrue(stopped[self.runtime_integrity_field])
            route, _ = self.rpc(client, 'route_finish', outcome='passed',
                note='本轮色块位置与原生动作计数分别核对通过；原图另保留', confirm=True)
            case_path = self.root / ('case-' + str(index))
            case, _ = self.rpc(client, 'suite_case_save', report=str(Path(route['report_directory']) / 'report.json'),
                directory=str(case_path), name='自写路线 ' + str(index), start='全新空白自写场景',
                engine=self.engine, confirm=True)
            self.expected[case['case_id']] = {row[0]: row[-1] for row in steps}
            cases.append(case_path)
            self.assertFalse(_pid_path(ready['pid']))
            self.rpc(client, 'game_unbind', confirm=True)
        folder = self.root / 'suite'
        self.rpc(client, 'suite_save', cases=[str(path) for path in cases], directory=str(folder),
                 name=self.engine + ' 三路线回归', confirm=True)
        return folder

    def start_suite(self, client, suite, name, baseline=None):
        destination = self.root / name
        args = dict(suite=str(suite), source=str(self.source), artifacts=str(self.artifacts), directory=str(destination))
        if baseline:
            args['baseline'] = str(baseline)
        plan, _ = self.rpc(client, 'suite_inspect', **args)
        self.assertFalse(destination.exists())
        self.rpc(client, 'suite_start', plan=plan, confirm=True)
        return destination

    def drive(self, client, *, decision='passed', cancel=False, baseline=False):
        reviews = 0
        for counter in range(1200):
            state, images = self.rpc(client, 'suite_advance', request_id='advance-' + str(counter), confirm=True)
            self.assertNotEqual(state['state'], 'blocked', state)
            if state['settled']:
                return state, reviews
            if state['state'] == 'awaiting_review':
                gate = state['pending_review']
                self.assertEqual([item['sha256'] for item in images],
                                 [gate['current']['sha256'], gate['reference']['sha256']])
                self.assertEqual(gate['reference']['source'], 'previous_run' if baseline else 'confirmed_case')
                expected = self.expected[gate['case_id']][gate['step_id']]
                self.verify_picture(gate['current']['path'], expected)
                self.verify_picture(gate['reference']['path'], expected)
                row = next(item for item in state['cases'] if item['case_id'] == gate['case_id'])
                self.verify_native(Path(row['lifecycle']['session']['bridge_directory']).parent, expected)
                before, _ = self.rpc(client, 'suite_status')
                self.assertEqual(before['pending_review']['token'], gate['token'])
                if cancel:
                    self.rpc(client, 'suite_cancel', confirm=True)
                else:
                    self.rpc(client, 'suite_review', token=gate['token'], outcome=decision,
                             note='本轮位置及事件计数已独立检查；此测试明确记录的审图结果为 ' + decision,
                             screenshot_sha256=gate['current']['sha256'], confirm=True)
                    reviews += 1
            time.sleep(.02)
        self.fail('Bounded suite did not settle')

    def assert_cleanup(self, state):
        self.assertIs(state['settled'], True)
        for row in state['cases']:
            if row.get('lifecycle'):
                self.assertIs(row['cleanup_verified'], True, row)
                session = row['lifecycle']['session']
                self.assertTrue(session['target_exited'] and session['release_confirmed'])
                self.assertTrue(session['source_unchanged'] and session[self.runtime_integrity_field])
                proof_path = Path(session['bridge_directory']).parent / 'checkpoint-origin.json'
                if proof_path.is_file():
                    from gameqakit.authored_checkpoint import _require_stopped
                    proof = read_json(proof_path)
                    self.assertEqual(proof['session_id'], session['session_id'])
                    identities = [identity for identity in proof['processes'] if identity['pid'] == session['pid']]
                    self.assertEqual(len(identities), 1)
                    _require_stopped(identities)
                else:
                    self.assertFalse(_pid_path(session['pid']))
        self.assertEqual({p.name: admission.file_digest(p) for p in self.source.iterdir()}, self.original)

    def test_three_routes_repeat_two_batches_with_distinct_sessions_and_new_reviews(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes)
        previous = None
        paths, sessions = set(), set()
        for batch in range(2):
            with self.connection('batch-client-' + str(batch)) as client:
                output = self.start_suite(client, suite, 'batch-' + str(batch), previous)
                state, reviews = self.drive(client, baseline=bool(previous))
                self.assertEqual(state['state'], 'completed', state)
                self.assertEqual(reviews, sum(len(route) for route in self.routes))
                self.assertEqual([row['outcome'] for row in state['cases']], ['passed'] * 3)
                self.assert_cleanup(state)
                current_paths = {step['current']['path'] for row in state['cases'] for step in row['steps']}
                current_sessions = {row['lifecycle']['session']['session_id'] for row in state['cases']}
                self.assertEqual((len(current_paths), len(current_sessions)),
                                 (sum(len(route) for route in self.routes), 3))
                self.assertFalse(paths & current_paths)
                self.assertFalse(sessions & current_sessions)
                paths.update(current_paths)
                sessions.update(current_sessions)
                offline = suite_run.read_report(output)
                self.assertEqual([row['outcome'] for row in offline['cases']], ['passed'] * 3)
                self.assertFalse(offline['can_control'])
                previous = output
        self.assertEqual((len(paths), len(sessions)),
                         (2 * sum(len(route) for route in self.routes), 6))

    def test_cancel_at_review_reaps_first_case_without_running_next_step_or_case(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:2])
        with self.connection('cancel-client') as client:
            self.start_suite(client, suite, 'cancelled')
            state, reviews = self.drive(client, cancel=True)
            self.assertEqual((state['state'], reviews), ('cancelled', 0))
            self.assertEqual([len(row['steps']) for row in state['cases']], [1, 0])
            self.assertEqual(state['cases'][1]['state'], 'cancelled')
            self.assertNotIn('lifecycle', state['cases'][1])
            self.assert_cleanup(state)

    def test_failed_review_is_retained_after_cleanup_and_next_case_starts_fresh(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:2])
        with self.connection('failed-client') as client:
            output = self.start_suite(client, suite, 'failed-review')
            state, reviews = self.drive(client, decision='failed')
            self.assertEqual((state['state'], reviews), ('completed', 2))
            self.assertEqual([len(row['steps']) for row in state['cases']], [1, 1])
            self.assertEqual([row['outcome'] for row in state['cases']], ['failed', 'failed'])
            self.assert_cleanup(state)
            self.assertEqual([row['outcome'] for row in suite_run.read_report(output)['cases']], ['failed', 'failed'])


@unittest.skipUnless(os.name == 'nt' and RENPY, 'Requires registered RenPy runtime')
class SuiteRenpyTests(AuthoredSuiteChecks, unittest.TestCase):
    engine = 'renpy'
    artifacts = Path(RENPY)
    executable = artifacts / EXECUTABLE
    routes = [
        [('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 140, 'confirms': 0}),
         ('released', 'wait', {'duration_ms': 60}, {'x': 140, 'confirms': 0})],
        [('confirm', 'confirm', {'duration_ms': 60}, {'x': 60, 'confirms': 1}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 140, 'confirms': 1}),
         ('cancel', 'cancel', {'duration_ms': 60}, {'x': 140, 'confirms': 1, 'cancels': 1})],
        [('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 140}),
         ('right-again', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 220}),
         ('released', 'wait', {'duration_ms': 60}, {'x': 220})],
    ]


@unittest.skipUnless(os.name == 'nt' and GODOT, 'Requires registered Godot runtime')
class SuiteGodotTests(AuthoredSuiteChecks, unittest.TestCase):
    engine = 'godot'
    executable = Path(GODOT)
    artifacts = executable.parent
    routes = [
        [('right', 'move', {'direction': 'right', 'frames': 5}, {'x': 80, 'confirms': 0}),
         ('released', 'wait', {'frames': 2}, {'x': 80, 'confirms': 0})],
        [('confirm', 'confirm', {'frames': 2}, {'x': 60, 'confirms': 1}),
         ('right', 'move', {'direction': 'right', 'frames': 10}, {'x': 100, 'confirms': 1}),
         ('click', 'click', {'x': 230, 'y': 170, 'frames': 2}, {'x': 100, 'confirms': 1, 'clicks': 1})],
        [('right', 'move', {'direction': 'right', 'frames': 10}, {'x': 100}),
         ('right-again', 'move', {'direction': 'right', 'frames': 10}, {'x': 140}),
         ('released', 'wait', {'frames': 2}, {'x': 140})],
    ]
