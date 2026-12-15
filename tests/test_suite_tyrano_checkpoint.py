"""固定 Tyrano 自产检查点的多路线、新控制器与失败回收。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import unittest
from urllib.parse import unquote

import psutil

from gameqakit.admission import file_digest
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import mcp, process_exited, until
from tests.test_suite_tyrano import SuiteTyranoTests
from tests.test_tyrano_bridge import COMPONENTS


def manifest(root):
    return {p.relative_to(root).as_posix(): file_digest(p) for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Tyrano components')
class SuiteTyranoCheckpointTests(SuiteTyranoTests):
    slot_name = 'runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav'
    routes = [
        [('load', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('next', 'confirm', {'duration_ms': 70}, {'x': 260, 'phase': 2}),
         ('released', 'wait', {'duration_ms': 50}, {'x': 260, 'phase': 2})],
        [('load', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('save', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('released', 'wait', {'duration_ms': 50}, {'x': 160, 'phase': 1})],
        [('load', 'confirm', {'duration_ms': 70}, {'x': 160, 'phase': 1}),
         ('next', 'confirm', {'duration_ms': 70}, {'x': 260, 'phase': 2})],
    ]

    def setUp(self):
        super().setUp()
        self.checkpoint = None
        self.component_original = manifest(self.artifacts)
        self.identities = []
        self.addCleanup(self.check_originals)
        self.addCleanup(self.check_processes)
        self.addCleanup(self.retain_saves)

    def retain_saves(self):
        records = []
        for path in list(self.root.rglob('*.sav')):
            target = self.root / 'retained-saves' / str(len(records)) / path.name
            target.parent.mkdir(parents=True)
            shutil.copyfile(path, target)
            records.append(dict(path=path.relative_to(self.root).as_posix(),
                                retained=target.relative_to(self.root).as_posix(), sha256=file_digest(path)))
        write_json(self.root / 'retained-saves.json', records)

    def check_originals(self):
        self.assertEqual(manifest(self.source), self.original)
        self.assertEqual(manifest(self.artifacts), self.component_original)
        if self.checkpoint:
            self.assertEqual(manifest(self.checkpoint), self.checkpoint_original)

    def check_processes(self):
        for identity in self.identities:
            try:
                self.assertNotEqual(psutil.Process(identity['pid']).create_time(), identity['created'], identity)
            except psutil.NoSuchProcess:
                pass

    @contextmanager
    def connection(self, name):
        folder = self.root / name
        folder.mkdir()
        frozen = os.environ.get('GAMEQAKIT_TEST_TYRANO_MANAGED_MCP')
        with mcp(folder, self.executable, command=[frozen] if frozen else None) as client:
            process = psutil.Process(client.child.pid)
            identity = dict(pid=process.pid, created=process.create_time(), exe=process.exe())
            self.identities.append(identity)
            if frozen:
                self.assertEqual(Path(process.exe()).resolve(), Path(frozen).resolve())
            try:
                yield client
            finally:
                write_json(self.root / 'mcp-identities.json', self.identities)
        until(lambda: process_exited(identity['pid']), seconds=30)

    def set_mode(self, directory, step):
        write_json(directory / 'mode.json', {'action': {'load': 'qload', 'save': 'qsave'}.get(step, 'next')})

    def rpc(self, client, tool_name, **arguments):
        if self.checkpoint and tool_name in {'game_inspect', 'suite_inspect'}:
            arguments['checkpoint'] = str(self.checkpoint)
        if tool_name == 'route_step':
            self.set_mode(self.reference, arguments['step_id'])
        elif tool_name == 'suite_advance':
            before, _ = super().rpc(client, 'suite_status')
            if not before.get('pending_review'):
                for row in before.get('cases', []):
                    session = row.get('lifecycle', {}).get('session', {})
                    if session.get('state') == 'ready_paused' and row['state'] not in {'stopping', 'completed'}:
                        steps = self.expected[row['case_id']]
                        if len(row['steps']) < len(steps):
                            self.set_mode(Path(session['bridge_directory']).parent, list(steps)[len(row['steps'])])
        result, images = super().rpc(client, tool_name, **arguments)
        if tool_name == 'game_start' and 'reference-' in Path(arguments['directory']).name:
            self.reference = Path(arguments['directory'])
        return result, images

    def make_suite(self, client, routes):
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
        for step in ('next', 'save'):
            self.set_mode(destination, step)
            result, _ = self.rpc(client, 'control_action', action='confirm', duration_ms=70,
                                 command_id='origin-' + step, confirm=True)
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
            self.verify_picture(result['screenshot'], {'x': 160, 'phase': 1})
        self.rpc(client, 'game_stop', directory=str(destination), request_id='origin-stop', confirm=True)
        stopped = self.wait_state(client, destination, 'stopped')
        for field in ('checkpoint_available', 'target_exited', 'release_confirmed',
                      'source_unchanged', 'runtime_source_unchanged'):
            self.assertIs(stopped.get(field), True, (field, stopped))
        self.rpc(client, 'game_unbind', confirm=True)
        self.checkpoint = destination
        self.slot = destination / self.slot_name
        self.good = self.slot.read_bytes()
        self.assertEqual(json.loads(unquote(self.good.decode('utf-8')))['stat']['f']['phase'], 1)
        self.checkpoint_original = manifest(destination)
        (self.root / 'origin-progress.sav').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(origin=str(destination), save=str(self.slot),
                   session_id=ready['session_id'], sha256=file_digest(self.slot),
                   original=self.checkpoint_original, source_digests=self.original,
                   artifact_digests=self.component_original, saved_phase=1))
        return super().make_suite(client, routes)

    def verify_native(self, destination, expected):
        state = read_json(destination / 'fixture.json')
        self.assertEqual(state['phase'], expected['phase'], state)
        self.assertFalse(state['keyHeld'])
        self.assertEqual(state['storage_error'], '', state)
        self.assertTrue((destination / self.slot_name).is_file())
        status = read_json(destination / 'bridge/status.json')
        self.assertEqual((status['paused'], status['held']), (True, []))

    def assert_cleanup(self, state):
        super().assert_cleanup(state)
        for row in state['cases']:
            if row.get('lifecycle'):
                destination = Path(row['lifecycle']['session']['bridge_directory']).parent
                self.assertNotEqual(destination, self.checkpoint)
                self.assertTrue((destination / self.slot_name).is_file())
        self.check_originals()

    def test_checkpoint_changed_after_suite_start_blocks_before_any_case_launch(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:1])
        with self.connection('changed-client') as client:
            output = self.start_suite(client, suite, 'changed-before-first-case')
            try:
                self.slot.write_bytes(b'invalid origin after suite start')
                state, _ = self.rpc(client, 'suite_advance', request_id='changed-origin', confirm=True)
                self.assertEqual((state['state'], state['settled']), ('blocked', True), state)
                self.assertFalse((output / 'sessions').exists())
                self.assertTrue(all(not row.get('lifecycle') for row in state['cases']))
            finally:
                self.slot.write_bytes(self.good)
            self.check_originals()
