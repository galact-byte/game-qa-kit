"""固定 Ren'Py 自产 checkpoint 的正常来源确认、三路线与失败回收。"""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import unittest

from PIL import Image
import psutil

from gameqakit.admission import file_digest
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import mcp, process_exited, until
from tests.test_suite_authored import SuiteRenpyTests, RENPY


def manifest(root):
    return {p.relative_to(root).as_posix(): file_digest(p) for p in root.rglob('*') if p.is_file()}


def load_steps():
    result = [('checkpoint-ready', 'wait', {'duration_ms': 60}, {'x': 60})]
    for name, action, options, focus in [
        ('request-save', 'cancel', {}, None),
        ('focus-save', 'move', {'direction': 'right'}, None),
        ('select-save', 'move', {'direction': 'left'}, 'yes'),
        ('accept-save', 'confirm', {}, None),
        ('focus-trust', 'move', {'direction': 'left'}, None),
        ('select-no-trust', 'move', {'direction': 'right'}, 'no'),
        ('decline-trust', 'confirm', {}, None),
    ]:
        result.append((name, action, dict(duration_ms=50, **options), {'dialog': True}))
        expected = {'x': 140} if name == 'decline-trust' else {'dialog': True, 'focus': focus}
        result.append((name + '-settled', 'wait', {'duration_ms': 500}, expected))
    return result


@unittest.skipUnless(os.name == 'nt' and RENPY, 'Requires registered RenPy runtime')
class SuiteRenpyCheckpointTests(SuiteRenpyTests):
    routes = [
        load_steps() + [('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 220}),
                        ('released', 'wait', {'duration_ms': 60}, {'x': 220})],
        load_steps() + [('confirm', 'confirm', {'duration_ms': 60}, {'x': 140}),
                        ('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 220}),
                        ('released', 'wait', {'duration_ms': 60}, {'x': 220})],
        load_steps() + [('right', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 220}),
                        ('right-again', 'move', {'direction': 'right', 'duration_ms': 120}, {'x': 300})],
    ]

    def setUp(self):
        super().setUp()
        self.checkpoint = None
        self.component_original = manifest(self.artifacts)
        self.identities = []
        self.tokens = {}
        self.addCleanup(self.check_originals)
        self.addCleanup(self.check_processes)
        self.addCleanup(self.retain_saves)

    def retain_saves(self):
        records = []
        for path in list(self.root.rglob('*.save')):
            target = self.root / 'retained-saves' / str(len(records)) / path.name
            target.parent.mkdir(parents=True)
            shutil.copyfile(path, target)
            records.append(dict(path=path.relative_to(self.root).as_posix(),
                                retained=target.relative_to(self.root).as_posix(), sha256=file_digest(path)))
        write_json(self.root / 'retained-saves.json', records)

    def check_originals(self):
        self.assertEqual({p.name: file_digest(p) for p in self.source.iterdir()}, self.original)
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
        frozen = os.environ.get('GAMEQAKIT_TEST_RENPY_MANAGED_MCP')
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

    def wait_state(self, client, destination, expected):
        state = super().wait_state(client, destination, expected)
        if self.checkpoint and expected == 'ready_paused':
            self.assertEqual((destination / 'saves/main/1-1-LT1.save').read_bytes(), self.good)
            self.tokens[destination] = manifest(destination / 'saves/tokens')
            self.assertTrue(self.tokens[destination])
            (destination / 'load').touch()
        return state

    def rpc(self, client, tool_name, **arguments):
        if self.checkpoint and tool_name in {'game_inspect', 'suite_inspect'}:
            arguments['checkpoint'] = str(self.checkpoint)
        result, images = super().rpc(client, tool_name, **arguments)
        if tool_name == 'suite_advance':
            for row in result.get('cases', []):
                session = row.get('lifecycle', {}).get('session', {})
                if session.get('state') == 'ready_paused':
                    destination = Path(session['bridge_directory']).parent
                    if destination not in self.tokens:
                        self.assertEqual((destination / 'saves/main/1-1-LT1.save').read_bytes(), self.good)
                        self.tokens[destination] = manifest(destination / 'saves/tokens')
                        self.assertTrue(self.tokens[destination])
                        (destination / 'load').touch()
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
        for step, action, options, x in [
            ('right', 'move', {'direction': 'right'}, 140),
            ('save', 'confirm', {}, 140),
            ('unsaved-right', 'move', {'direction': 'right'}, 220),
        ]:
            if step == 'save':
                (destination / 'save').touch()
            result, _ = self.rpc(client, 'control_action', action=action, duration_ms=50,
                                 command_id='origin-' + step, confirm=True, **options)
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
            self.verify_picture(result['screenshot'], {'x': x})
            if step == 'save':
                (destination / 'save').unlink()
        self.rpc(client, 'game_stop', directory=str(destination), request_id='origin-stop', confirm=True)
        stopped = self.wait_state(client, destination, 'stopped')
        for field in ('checkpoint_available', 'target_exited', 'release_confirmed', 'source_unchanged',
                      'runtime_source_unchanged'):
            self.assertIs(stopped.get(field), True, (field, stopped))
        self.rpc(client, 'game_unbind', confirm=True)
        self.checkpoint = destination
        self.slot = destination / 'saves/main/1-1-LT1.save'
        self.good = self.slot.read_bytes()
        self.checkpoint_original = manifest(destination)
        (self.root / 'origin-progress.save').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(origin=str(destination), save=str(self.slot),
            session_id=ready['session_id'], sha256=file_digest(self.slot), saved_x=140, before_stop_x=220,
            backup='origin-progress.save', before='absent',
            restore='仅本轮独立自写副本；不写入用户游戏或原档，不迁移来源信任密钥。'))
        return super().make_suite(client, routes)

    def verify_picture(self, path, expected):
        if 'x' in expected:
            return super().verify_picture(path, expected)
        with Image.open(path) as picture:
            image = picture.convert('RGB')
            self.assertGreaterEqual(image.width, 320)
            self.assertGreaterEqual(image.height, 240)
            self.assertGreater(len(image.getcolors(image.width * image.height)), 2, str(path))
            if expected.get('focus'):
                columns = [x for y in range(image.height) for x in range(image.width)
                           if image.getpixel((x, y)) == (255, 128, 32)]
                self.assertTrue(columns, str(path))
                if expected['focus'] == 'yes':
                    self.assertLess(max(columns), image.width // 2)
                else:
                    self.assertGreater(min(columns), image.width // 2)

    def verify_native(self, destination, expected):
        native = read_json(destination / 'fixture.json')
        self.assertFalse(native['held'], native)
        if 'x' in expected:
            self.assertEqual(native['x'], expected['x'], native)
        status = read_json(destination / 'bridge/status.json')
        self.assertEqual((status['paused'], status['held']), (True, []))
        self.assertEqual((destination / 'saves/main/1-1-LT1.save').read_bytes(), self.good)
        self.assertEqual(manifest(destination / 'saves/tokens'), self.tokens[destination])

    def assert_cleanup(self, state):
        super().assert_cleanup(state)
        self.check_originals()

    def test_checkpoint_changed_after_suite_start_blocks_before_any_case_launch(self):
        with self.connection('references-client') as client:
            suite = self.make_suite(client, self.routes[:1])
        with self.connection('changed-client') as client:
            output = self.start_suite(client, suite, 'changed-before-first-case')
            try:
                self.slot.write_bytes(self.good + b'changed origin after suite start')
                state, _ = self.rpc(client, 'suite_advance', request_id='changed-origin', confirm=True)
                self.assertEqual((state['state'], state['settled']), ('blocked', True), state)
                self.assertFalse((output / 'sessions').exists())
                self.assertTrue(all(not row.get('lifecycle') for row in state['cases']))
            finally:
                self.slot.write_bytes(self.good)
            self.check_originals()
