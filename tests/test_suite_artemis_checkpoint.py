"""固定 Artemis 自写场景自产进度档：新会话、多路线、失败回收与来源完整性。"""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import unittest

import psutil

from gameqakit.admission import file_digest
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import process_exited, until
from tests.test_artemis_managed import marker
from tests.test_suite_registered import ARTEMIS, RegisteredSuiteChecks


def manifest(root):
    return {p.relative_to(root).as_posix(): file_digest(p) for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt' and ARTEMIS, 'Requires registered Artemis components')
class SuiteArtemisCheckpointTests(RegisteredSuiteChecks, unittest.TestCase):
    engine = 'artemis'
    sample = 'plugins/artemis/samples/authored'
    artifacts = Path(ARTEMIS) if ARTEMIS else Path('.')
    executable = artifacts / 'HaitokunoShoudou.exe'
    slot_name = 'runtime/savedata/gameqa-progress.sav'

    def setUp(self):
        super().setUp()
        self.checkpoint = None
        self.artifact_original = manifest(self.artifacts)
        self.identities = []
        self.addCleanup(self.check_originals)
        self.addCleanup(self.check_processes)
        self.addCleanup(self.retain_progress)

    def retain_progress(self):
        records = {}
        for directory in list(self.root.rglob('savedata')):
            if directory.is_dir():
                name = directory.relative_to(self.root).as_posix()
                records[name] = manifest(directory)
                shutil.copytree(directory, self.root / 'retained-progress' / str(len(records)))
        write_json(self.root / 'retained-progress.json', records)

    def check_originals(self):
        self.assertEqual(self.source_snapshot(), self.original)
        self.assertEqual(manifest(self.artifacts), self.artifact_original)
        if self.checkpoint:
            self.assertEqual(manifest(self.checkpoint), self.checkpoint_original)

    def check_processes(self):
        for identity in self.identities:
            try:
                process = psutil.Process(identity['pid'])
                self.assertNotEqual(process.create_time(), identity['created'], identity)
            except psutil.NoSuchProcess:
                pass

    @contextmanager
    def connection(self, name):
        with super().connection(name) as client:
            process = psutil.Process(client.child.pid)
            identity = dict(pid=process.pid, created=process.create_time(), exe=process.exe())
            self.identities.append(identity)
            if frozen := os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP'):
                self.assertEqual(Path(process.exe()).resolve(), Path(frozen).resolve())
            try:
                yield client
            finally:
                write_json(self.root / 'mcp-identities.json', self.identities)
        until(lambda: process_exited(identity['pid']), seconds=30)

    def rpc(self, client, tool_name, **arguments):
        if self.checkpoint and tool_name in {'game_inspect', 'suite_inspect'}:
            arguments['checkpoint'] = str(self.checkpoint)
        return super().rpc(client, tool_name, **arguments)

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
        self.assertEqual(marker(ready['screenshot']), 80)
        self.rpc(client, 'game_bind', directory=ready['bridge_directory'], session_id=ready['session_id'], confirm=True)
        self.rpc(client, 'control_resume', command_id='origin-resume', confirm=True)
        self.rpc(client, 'control_action', action='move', direction='right', duration_ms=300,
                 command_id='origin-right', confirm=True)
        saved, _ = self.rpc(client, 'control_action', action='move', direction='up', duration_ms=500,
                            command_id='origin-save', confirm=True, include_image=True)
        self.assertTrue(saved['press_consumed'] and saved['release_consumed'], saved)
        self.saved_x = marker(destination / 'bridge' / saved['screenshot'])
        self.assertGreater(self.saved_x, 80)
        self.rpc(client, 'control_pause')
        until(lambda: read_json(destination / 'bridge/status.json').get('paused') is True
              and read_json(destination / 'bridge/status.json').get('held') == [], seconds=3)
        self.rpc(client, 'game_stop', directory=str(destination), request_id='origin-stop', confirm=True)
        stopped = self.wait_state(client, destination, 'stopped')
        for field in ('checkpoint_available', 'target_exited', 'release_confirmed', 'source_unchanged',
                      'runtime_source_unchanged'):
            self.assertIs(stopped.get(field), True, (field, stopped))
        ended = read_json(destination / 'bridge/termination.json')
        identities = ended['capture_worker_identities']
        self.assertTrue(identities)
        self.assertEqual([identity['pid'] for identity in identities], ended['capture_worker_pids'])
        for identity in identities:
            self.assertIs(type(identity['created']), float)
            self.assertTrue(identity['exe'])
        self.rpc(client, 'game_unbind', confirm=True)
        self.checkpoint = destination
        self.slot = destination / self.slot_name
        self.good = self.slot.read_bytes()
        self.assertEqual(self.good, f'GQA_SAVE1 {self.saved_x}\n'.encode('ascii'))
        self.checkpoint_original = manifest(destination)
        (self.root / 'origin-progress.bin').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(origin=str(destination), save=str(self.slot),
                   session_id=ready['session_id'], sha256=file_digest(self.slot), original=self.checkpoint_original,
                   source_digests=self.original, artifact_digests=self.artifact_original, saved_x=self.saved_x))

    def make_suite(self, client, routes):
        self.create_checkpoint(client)
        return super().make_suite(client, routes)

    routes = [
        [('load', 'move', {'direction': 'down', 'duration_ms': 500}, {'progress': 'loaded', 'position': 'saved'}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 300}, {'progress': 'loaded', 'position': 'moved'}),
         ('released', 'wait', {'duration_ms': 100}, {'progress': 'loaded', 'position': 'moved'})],
        [('load', 'move', {'direction': 'down', 'duration_ms': 500}, {'progress': 'loaded', 'position': 'saved'}),
         ('save', 'move', {'direction': 'up', 'duration_ms': 500}, {'progress': 'saved', 'position': 'saved'}),
         ('released', 'wait', {'duration_ms': 100}, {'progress': 'saved', 'position': 'saved'})],
        [('load', 'move', {'direction': 'down', 'duration_ms': 500}, {'progress': 'loaded', 'position': 'saved'}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 300}, {'progress': 'loaded', 'position': 'moved'})],
    ]

    def verify_picture(self, path, expected):
        position = marker(path)
        if expected['position'] == 'saved':
            self.assertEqual(position, self.saved_x, str(path))
        else:
            self.assertGreater(position, self.saved_x, str(path))
        self.assertLessEqual(position, 540)

    def verify_native(self, destination, expected):
        x, result, saves, loads = (destination / 'runtime/storage-state.tsv').read_text('utf-8').strip().split('\t')
        self.assertEqual(result, expected['progress'])
        self.assertEqual(int(loads), 1)
        self.assertEqual(int(saves), int(result == 'saved'))
        bridge = destination / 'bridge'
        receipt = read_json(bridge / 'results' / (self.command_id + '.json'))
        self.assertTrue(receipt['ok'], receipt)
        self.assertEqual(receipt['held'], [])
        self.assertEqual(marker(bridge / receipt['screenshot']), int(x))
        native = read_json(bridge / 'status.json')
        self.assertEqual((native['paused'], native['target_paused'], native['held']), (True, True, []))
        self.assertEqual(native['target_ack_kind'], 4)
        if self.command_id.endswith('released'):
            self.assertFalse(receipt['press_consumed'] or receipt['release_consumed'])
        self.positions[str(bridge)] = int(x)

    def assert_cleanup(self, state):
        super().assert_cleanup(state)
        for row in state['cases']:
            if row.get('lifecycle'):
                directory = Path(row['lifecycle']['session']['bridge_directory']).parent
                self.assertNotEqual(directory, self.checkpoint)
                self.assertTrue((directory / self.slot_name).is_file())
        self.check_originals()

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
                self.assertEqual((state['state'], state['settled']), ('blocked', True), state)
                self.assertFalse((output / 'sessions').exists())
                self.assertTrue(all(not row.get('lifecycle') for row in state['cases']))
            finally:
                self.slot.write_bytes(backup.read_bytes())
            self.assertEqual(manifest(self.checkpoint), self.checkpoint_original)
