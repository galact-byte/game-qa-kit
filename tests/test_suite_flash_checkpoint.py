"""固定 Flash 自产 SOL 检查点的多路线、跨批审阅与失败回收。"""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import unittest

from PIL import Image
import psutil

from gameqakit.admission import file_digest
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import process_exited, until
from tests.test_suite_flash import SuiteFlashTests, EDGE


def manifest(root):
    return {p.relative_to(root).as_posix(): file_digest(p) for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt' and EDGE, 'Requires the registered Edge build')
class SuiteFlashCheckpointTests(SuiteFlashTests):
    slot_name = 'data/gameqa-progress.sol'
    routes = [
        [('load', 'move', {'direction': 'down', 'duration_ms': 400}, {'x': 128, 'result': 64, 'press': True}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 400}, {'x': 216, 'result': 64, 'press': True}),
         ('released', 'wait', {'duration_ms': 55}, {'x': 216, 'result': 64, 'press': False})],
        [('load', 'move', {'direction': 'down', 'duration_ms': 400}, {'x': 128, 'result': 64, 'press': True}),
         ('save', 'move', {'direction': 'up', 'duration_ms': 400}, {'x': 128, 'result': 40, 'press': True}),
         ('released', 'wait', {'duration_ms': 55}, {'x': 128, 'result': 40, 'press': False})],
        [('load', 'move', {'direction': 'down', 'duration_ms': 400}, {'x': 128, 'result': 64, 'press': True}),
         ('right', 'move', {'direction': 'right', 'duration_ms': 400}, {'x': 216, 'result': 64, 'press': True})],
    ]

    def setUp(self):
        super().setUp()
        self.checkpoint = None
        self.artifact_original = manifest(self.artifacts)
        self.identities = []
        self.addCleanup(self.check_originals)
        self.addCleanup(self.check_processes)
        self.addCleanup(self.retain_progress)

    def retain_progress(self):
        records = []
        for path in list(self.root.rglob('*.sol')):
            target = self.root / 'retained-progress' / str(len(records)) / path.name
            target.parent.mkdir(parents=True)
            shutil.copyfile(path, target)
            records.append(dict(path=path.relative_to(self.root).as_posix(),
                                retained=target.relative_to(self.root).as_posix(), sha256=file_digest(path)))
        write_json(self.root / 'retained-progress.json', records)

    def check_originals(self):
        self.assertEqual(manifest(self.source), self.original)
        self.assertEqual(manifest(self.artifacts), self.artifact_original)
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
        for step, direction, x, status in [('advance', 'right', 128, 16), ('save', 'up', 128, 40),
                                           ('unsaved', 'right', 216, 40)]:
            result, _ = self.rpc(client, 'control_action', action='move', direction=direction, duration_ms=400,
                                 command_id='origin-' + step, confirm=True)
            self.assertTrue(result['press_consumed'] and result['release_consumed'], result)
            self.verify_picture(result['screenshot'], {'x': x, 'result': status})
        self.rpc(client, 'game_stop', directory=str(destination), request_id='origin-stop', confirm=True)
        stopped = self.wait_state(client, destination, 'stopped')
        for field in ('checkpoint_available', 'target_exited', 'release_confirmed', 'source_unchanged',
                      'runtime_source_unchanged'):
            self.assertIs(stopped.get(field), True, (field, stopped))
        self.rpc(client, 'game_unbind', confirm=True)
        self.checkpoint = destination
        self.slot = destination / self.slot_name
        self.good = self.slot.read_bytes()
        self.checkpoint_original = manifest(destination)
        (self.root / 'origin-progress.sol').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(origin=str(destination), save=str(self.slot),
                   sha256=file_digest(self.slot), saved_x=128, before_stop_x=216, before='absent',
                   backup='origin-progress.sol', source_digests=self.original,
                   restore='仅恢复本轮独立自写副本；不写入用户游戏、原档或浏览器配置。'))
        return super().make_suite(client, routes)

    def verify_picture(self, path, expected):
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertEqual(image.size, (320, 240))
            positions = [x for x in (40, 128, 216) if image.getpixel((x + 4, 164)) == (64, 160, 255)]
            results = [x for x in (16, 40, 64, 88, 112, 136)
                       if image.getpixel((x + 4, 204)) == (170, 100, 240)]
            self.assertEqual(positions, [expected['x']], str(path))
            self.assertEqual(results, [expected['result']], str(path))
            self.assertEqual(image.getpixel((20, 224)), (250, 220, 64))

    def verify_native(self, destination, expected):
        bridge = destination / 'bridge'
        receipt = read_json(bridge / 'results' / (self.command_id + '.json'))
        self.assertIs(receipt['ok'], True, receipt)
        self.assertEqual(receipt['held'], [])
        for field in ('consumed', 'press_consumed', 'release_consumed'):
            self.assertIs(receipt[field], expected['press'], receipt)
        if expected['press']:
            self.assertEqual((receipt['storage_x'], receipt['storage_result']), (expected['x'], expected['result']))
        else:
            self.assertEqual((receipt['storage_x'], receipt['storage_result']), (None, None))
        self.verify_picture(bridge / receipt['screenshot'], expected)
        self.assertEqual(file_digest(bridge / receipt['screenshot']), receipt['screenshot_sha256'])
        state = read_json(bridge / 'status.json')
        self.assertEqual((state['paused'], state['held']), (True, []))
        self.assertIs(state['native_save_imported'], True, state)
        self.assertTrue((destination / self.slot_name).is_file())

    def assert_cleanup(self, state):
        super().assert_cleanup(state)
        self.check_originals()

    def test_checkpoint_changed_after_suite_start_blocks_before_any_case_launch(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:1])
        with self.connection('changed-client') as client:
            output = self.start_suite(client, suite, 'changed-before-first-case')
            try:
                self.slot.write_bytes(b'invalid origin save after suite start')
                state, _ = self.rpc(client, 'suite_advance', request_id='changed-origin', confirm=True)
                self.assertEqual((state['state'], state['settled']), ('blocked', True), state)
                self.assertFalse((output / 'sessions').exists())
                self.assertTrue(all(not row.get('lifecycle') for row in state['cases']))
            finally:
                self.slot.write_bytes(self.good)
            self.check_originals()
