"""固定三探针从本轮自产 checkpoint 起跑；真实 MCP 串行套件与回收验证。"""
from contextlib import contextmanager
import os
from pathlib import Path
import unittest

from PIL import Image
import psutil

from gameqakit.admission import file_digest
from gameqakit.native_checkpoint import SLOTS
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import mcp, process_exited, until
from tests.test_suite_authored import AuthoredSuiteChecks

COMPONENTS = os.environ.get('GAMEQAKIT_TEST_NATIVE_MANAGED')
EVIDENCE = os.environ.get('GAMEQAKIT_TEST_EVIDENCE')


def manifest(root):
    return {str(path.relative_to(root)): file_digest(path) for path in root.rglob('*') if path.is_file()}


class NativeCheckpointSuiteChecks(AuthoredSuiteChecks):
    def setUp(self):
        case_name = '_'.join(self._testMethodName.split('_')[:3])
        self.root = Path(EVIDENCE) / self.component / case_name
        self.root.mkdir(parents=True, exist_ok=False)
        self.source = Path(COMPONENTS) / self.component / 'source'
        self.artifacts = Path(COMPONENTS) / self.component / 'artifacts'
        self.executable = Path(os.sys.executable)
        self.original = manifest(self.source), manifest(self.artifacts)
        self.checkpoint = None
        self.identities = []
        self.addCleanup(self.check_originals)

    def check_originals(self):
        self.assertEqual((manifest(self.source), manifest(self.artifacts)), self.original)
        if self.checkpoint:
            self.assertEqual(manifest(self.checkpoint), self.checkpoint_original)

    @contextmanager
    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        frozen = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        with mcp(folder, self.executable, command=[frozen] if frozen else None) as client:
            owner = psutil.Process(client.child.pid)
            identity = dict(pid=owner.pid, created=owner.create_time(), exe=owner.exe())
            self.identities.append(identity)
            if frozen:
                self.assertEqual(Path(owner.exe()).resolve(), Path(frozen).resolve())
            try:
                yield client
            finally:
                write_json(self.root / 'mcp-identities.json', self.identities)
        until(lambda: process_exited(identity['pid']), seconds=30)

    def rpc(self, client, tool_name, **arguments):
        if self.checkpoint and tool_name in {'game_inspect', 'suite_inspect'}:
            arguments['checkpoint'] = str(self.checkpoint)
        return super().rpc(client, tool_name, **arguments)

    def wait_state(self, client, destination, expected):
        state = super().wait_state(client, destination, expected)
        if expected == 'ready_paused':
            target = psutil.Process(state['pid'])
            self.assertTrue(Path(target.exe()).resolve().is_relative_to(destination.resolve()))
            self.assertEqual(state['session_id'], read_json(destination / 'bridge/connection.json')['session_id'])
            self.assertEqual(Path(state['bridge_directory']).resolve(), (destination / 'bridge').resolve())
        return state

    def create_checkpoint(self, client):
        destination = self.root / 'origin'
        inspected, _ = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=str(self.artifacts),
                                destination=str(destination))
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id='origin-prepare', confirm=True)
        self.wait_state(client, destination, 'prepared')
        self.rpc(client, 'game_start', directory=str(destination), fingerprint=plan['fingerprint'],
                 request_id='origin-start', confirm=True)
        ready = self.wait_state(client, destination, 'ready_paused')
        self.rpc(client, 'game_bind', directory=ready['bridge_directory'], session_id=ready['session_id'], confirm=True)
        self.rpc(client, 'control_resume', command_id='origin-resume', confirm=True)
        self.rpc(client, 'control_action', command_id='origin-right', action='move', direction='right',
                 frames=6, confirm=True, include_image=True)
        result, _ = self.rpc(client, 'control_action', command_id='origin-save', confirm=True,
                             include_image=True, **self.save_action)
        self.assertIs(result['consumed'], True, result)
        self.rpc(client, 'control_pause')
        until(lambda: read_json(destination / 'bridge/status.json').get('paused') is True
              and read_json(destination / 'bridge/status.json').get('held') == [], seconds=3)
        self.verify_picture(result['screenshot'], {'x': self.saved_x, 'storage_result': 'saved'})
        self.verify_native(destination, {'x': self.saved_x, 'storage_result': 'saved'})
        self.rpc(client, 'game_stop', directory=str(destination), request_id='origin-stop', confirm=True)
        stopped = self.wait_state(client, destination, 'stopped')
        for field in ('checkpoint_available', 'target_exited', 'release_confirmed', 'source_unchanged',
                      'runtime_source_unchanged', 'artifact_unchanged'):
            self.assertIs(stopped.get(field), True, (field, stopped))
        self.rpc(client, 'game_unbind', confirm=True)
        self.checkpoint = destination
        self.slot = destination / SLOTS[self.engine]
        self.good = self.slot.read_bytes()
        self.checkpoint_original = manifest(destination)
        write_json(self.root / 'checkpoint-ledger.json', dict(origin=str(destination), save=str(self.slot),
                   session_id=ready['session_id'], sha256=file_digest(self.slot), original=self.checkpoint_original,
                   source_digests=self.original[0], artifact_digests=self.original[1], saved_x=self.saved_x))

    def make_suite(self, client, routes):
        self.create_checkpoint(client)
        return super().make_suite(client, routes)

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            y, color = {'godot': (105, (255, 128, 32)), 'hsp3': (245, (0, 100, 200)),
                        'unity_mono': (384, (0, 255, 0))}[self.engine]
            pixels = [x for x in range(image.width) if image.getpixel((x, y)) == color]
            self.assertTrue(pixels, path)
            if self.engine == 'unity_mono':
                self.assertEqual(len(pixels), 60, path)
                self.assertAlmostEqual((min(pixels) + max(pixels) + 1) / 2,
                                       512 + 60 * expected['x'], delta=1, msg=path)
            else:
                self.assertEqual(min(pixels), expected['x'], path)

    def verify_native(self, destination, expected):
        status = read_json(destination / 'bridge/status.json')
        self.assertEqual((status['paused'], status['held']), (True, []))
        if self.engine == 'unity_mono':
            position = next(row['position'] for row in status['root_transforms']
                            if row['name'] == 'InputControlledPlayer')
            self.assertAlmostEqual(position[0], expected['x'], places=5)
            self.assertAlmostEqual(position[1], 0, places=5)
            self.assertIn('STORAGE=' + expected['storage_result'], '\n'.join(status['ui_text']))
        else:
            native = read_json(destination / ('fixture-state.json' if self.engine == 'godot' else 'runtime/observed.json'))
            self.assertEqual({key: native[key] for key in expected}, expected)
            self.assertEqual(native['loads'], 0 if expected['storage_result'] == 'saved' and destination.name == 'origin' else 1)

    def assert_cleanup(self, state):
        self.assertIs(state['settled'], True)
        sessions = []
        for row in state['cases']:
            if not row.get('lifecycle'):
                continue
            self.assertIs(row['cleanup_verified'], True, row)
            session = row['lifecycle']['session']
            for field in ('target_exited', 'release_confirmed', 'source_unchanged',
                          'runtime_source_unchanged', 'artifact_unchanged'):
                self.assertIs(session.get(field), True, (field, session))
            self.assertTrue(process_exited(session['pid']))
            directory = Path(session['bridge_directory']).parent
            self.assertNotEqual(directory, self.checkpoint)
            self.assertTrue((directory / SLOTS[self.engine]).is_file())
            sessions.append(dict(directory=str(directory), session_id=session['session_id'], pid=session['pid'],
                                 save_sha256=file_digest(directory / SLOTS[self.engine])))
        self.check_originals()
        write_json(self.root / (state['run_id'] + '-cleanup-checks.json'), sessions)

    def test_checkpoint_changed_after_suite_start_blocks_before_any_case_launch(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:1])
        with self.connection('changed-client') as client:
            output = self.start_suite(client, suite, 'changed-before-first-case')
            backup = self.root / 'origin-before-change.bin'
            backup.write_bytes(self.good)
            try:
                self.slot.write_bytes(b'invalid origin save after suite start')
                state, _ = self.rpc(client, 'suite_advance', request_id='changed-origin', confirm=True)
                self.assertEqual(state['state'], 'blocked', state)
                self.assertIs(state['settled'], True, state)
                self.assertFalse((output / 'sessions').exists())
                self.assertTrue(all(not row.get('lifecycle') for row in state['cases']))
            finally:
                self.slot.write_bytes(backup.read_bytes())
            write_json(self.root / 'origin-change-check.json', dict(save=str(self.slot), backup=str(backup),
                       restored=file_digest(self.slot) == self.checkpoint_original[str(self.slot.relative_to(self.checkpoint))],
                       no_sessions=not (output / 'sessions').exists()))


def routes(load, save, saved, right, left, farther):
    return [
        [('load', load['action'], {k: v for k, v in load.items() if k != 'action'}, {'x': saved, 'storage_result': 'loaded'}),
         ('right', 'move', {'direction': 'right', 'frames': 6}, {'x': right, 'storage_result': 'loaded'}),
         ('released', 'wait', {'frames': 2}, {'x': right, 'storage_result': 'loaded'})],
        [('load', load['action'], {k: v for k, v in load.items() if k != 'action'}, {'x': saved, 'storage_result': 'loaded'}),
         ('left', 'move', {'direction': 'left', 'frames': 4}, {'x': left, 'storage_result': 'loaded'}),
         ('resave', save['action'], {k: v for k, v in save.items() if k != 'action'}, {'x': left, 'storage_result': 'saved'})],
        [('load', load['action'], {k: v for k, v in load.items() if k != 'action'}, {'x': saved, 'storage_result': 'loaded'}),
         ('farther', 'move', {'direction': 'right', 'frames': 10}, {'x': farther, 'storage_result': 'loaded'})],
    ]


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需三固定组件与本轮独立证据目录')
class GodotCheckpointSuiteTests(NativeCheckpointSuiteChecks, unittest.TestCase):
    component, engine, saved_x = 'godot', 'godot', 84
    save_action = dict(action='move', direction='up', frames=2)
    routes = routes(dict(action='move', direction='down', frames=2), save_action, 84, 108, 68, 124)


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需三固定组件与本轮独立证据目录')
class HspCheckpointSuiteTests(NativeCheckpointSuiteChecks, unittest.TestCase):
    component, engine, saved_x = 'hsp', 'hsp3', 52
    save_action = dict(action='confirm', frames=2)
    routes = routes(dict(action='cancel', frames=2), save_action, 52, 64, 44, 72)


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需三固定组件与本轮独立证据目录')
class UnityCheckpointSuiteTests(NativeCheckpointSuiteChecks, unittest.TestCase):
    component, engine, saved_x = 'unity', 'unity_mono', .6
    save_action = dict(action='confirm', frames=2)
    routes = routes(dict(action='cancel', frames=2), save_action, .6, 1.2, .2, 1.6)
