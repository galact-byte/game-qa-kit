import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

import psutil

from gameqakit import admission
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from PIL import Image
from plugins.renpy.prepare import BRIDGE, SCRIPT, SOURCE_SHA256
from tests.native_input_mcp import mcp, until
from tests.test_renpy_bridge import RUNTIME


@unittest.skipUnless(os.name == "nt" and RUNTIME, "Requires the registered RenPy runtime")
class RenpyManagedTests(unittest.TestCase):
    def test_only_fixed_authored_project_can_be_prepared(self):
        script = self.source / SCRIPT
        plan = admission.make_plan(self.source, self.destination, artifacts=RUNTIME)
        self.assertEqual(plan['backend'], 'renpy_authored')
        self.assertEqual(admission.revalidate_plan(plan), plan)
        script.write_bytes(script.read_bytes() + b'# changed\n')
        self.assertEqual(admission.inspect(self.source, artifacts=RUNTIME)['launch_readiness'], 'blocked')
        self.assertFalse(self.destination.exists())

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='gameqa-renpy-managed-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'sample'
        self.source.mkdir()
        for name in SOURCE_SHA256:
            shutil.copyfile(BRIDGE.parent / 'samples' / name, self.source / name)
        self.destination = self.root / 'session'
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns('lib', 'renpy', 'appdata', 'localappdata', 'tmp'))

    def rpc(self, client, name, *, expect_error=False, **arguments):
        client.send('tools/call', {'name': name, 'arguments': arguments})
        response = client.responses.get(timeout=10)
        self.assertEqual(response['id'], client.number)
        client.records[-1]['response'] = response
        client.records[-1]['received_at'] = time.time()
        if expect_error:
            self.assertIn('error', response)
            return response['error']['message']
        self.assertNotIn('error', response)
        return json.loads(response['result']['content'][0]['text'])

    def wait_state(self, client, expected):
        def poll():
            state = self.rpc(client, 'game_status', directory=str(self.destination))
            terminal = state['state'] in {'stopped', 'failed', 'cleanup_failed'}
            if state['state'] == expected and (not terminal or not state['worker_alive']):
                return state
            if terminal and state['state'] != expected:
                self.assertEqual(state['state'], expected, state)
        return until(poll, seconds=35)

    def prepare(self, client):
        result = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=RUNTIME,
                          destination=str(self.destination))
        self.assertEqual(result['launch_readiness'], 'ready', result)
        plan = result['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id=self.destination.name + '-prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def start(self, client, plan):
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id=self.destination.name + '-start', confirm=True)

    def ready(self, client):
        self.start(client, self.prepare(client))
        state = self.wait_state(client, 'ready_paused')
        self.assertEqual((state['paused'], state['held']), (True, []))
        self.assertEqual(admission.file_digest(state['screenshot']), state['screenshot_sha256'])
        self.assertFalse((self.destination / 'bridge/request.json').exists())
        self.rpc(client, 'game_bind', directory=state['bridge_directory'], session_id=state['session_id'], confirm=True)
        self.assertIs(self.rpc(client, 'control_status')['audio_muted'], True)
        self.rpc(client, 'control_resume', command_id='resume', confirm=True)
        return state

    def connection(self):
        frozen = os.environ.get('GAMEQAKIT_TEST_RENPY_MANAGED_MCP')
        return mcp(self.root, Path(RUNTIME).resolve() / 'lib/py3-windows-x86_64/pythonw.exe',
                   command=[frozen] if frozen else None)

    def storage_action(self, client, name, action, x, **arguments):
        result = self.rpc(client, 'control_action', action=action, duration_ms=50,
                          command_id=name, confirm=True, **arguments)
        if action == 'wait':
            self.assertFalse(result['press_consumed'])
            self.assertFalse(result['release_consumed'])
        else:
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
        self.assertEqual(admission.file_digest(result['screenshot']), result['screenshot_sha256'])
        with Image.open(result['screenshot']) as image:
            row = [column for column in range(image.width)
                   if image.getpixel((column, image.height // 2))[:3] == (255, 128, 32)]
            self.assertTrue(row, result['screenshot'])
            self.assertAlmostEqual(min(row) * 320 / image.width, x, delta=1)
            self.assertAlmostEqual(len(row) * 320 / image.width, 32, delta=1)
        fixture = read_json(self.destination / 'fixture.json')
        self.assertEqual(fixture['x'], x)
        self.assertFalse(fixture['held'])
        state = self.rpc(client, 'control_status')
        self.assertEqual(state['held'], [])
        self.assertTrue(state['connected'])
        self.assertEqual(state['session_id'], read_json(self.destination / 'bridge/connection.json')['session_id'])
        return result

    def dialog_action(self, client, name, action, *, expected_focus=None, **arguments):
        result = self.rpc(client, 'control_action', action=action, duration_ms=50,
                          command_id=name, confirm=True, **arguments)
        self.assertTrue(result['press_consumed'] and result['release_consumed'])
        self.assertEqual(admission.file_digest(result['screenshot']), result['screenshot_sha256'])
        # 原生确认界面有转场；等待其正常绘制，不将转场帧当作读档结果。
        settled = self.rpc(client, 'control_action', action='wait', duration_ms=500,
                           command_id=name + '-settled', confirm=True)
        self.assertFalse(settled['press_consumed'] or settled['release_consumed'])
        self.assertEqual(admission.file_digest(settled['screenshot']), settled['screenshot_sha256'])
        if expected_focus:
            with Image.open(settled['screenshot']) as image:
                columns = [x for y in range(image.height) for x in range(image.width)
                           if image.getpixel((x, y))[:3] == (255, 128, 32)]
                self.assertTrue(columns, settled['screenshot'])
                if expected_focus == 'yes':
                    self.assertLess(max(columns), image.width // 2)
                else:
                    self.assertGreater(min(columns), image.width // 2)
        self.assertEqual(self.rpc(client, 'control_status')['held'], [])
        return settled

    def save_fixture(self, client):
        ready = self.ready(client)
        if frozen := os.environ.get('GAMEQAKIT_TEST_RENPY_MANAGED_MCP'):
            self.assertEqual(Path(psutil.Process(client.child.pid).exe()).resolve(), Path(frozen).resolve())
        target = psutil.Process(ready['pid'])
        self.assertEqual(Path(target.exe()).resolve(), (self.destination / 'runtime' / 'lib/py3-windows-x86_64/pythonw.exe').resolve())
        self.storage_action(client, 'before-save', 'move', 140, direction='right')
        (self.destination / 'save').touch()
        self.storage_action(client, 'save', 'confirm', 140)
        (self.destination / 'save').unlink()
        paths = read_json(self.destination / 'paths.json')
        for path in paths['locations'] + [paths['savedir'], paths['multipersistent'], paths['tokens']]:
            self.assertTrue(Path(path).resolve().is_relative_to(self.destination.resolve()), path)
        saves = list((self.destination / 'saves/main').glob('*.save'))
        self.assertEqual(len(saves), 1)
        self.storage_action(client, 'after-save', 'move', 220, direction='right')
        return ready, saves[0], admission.file_digest(saves[0])

    def stop_fixture(self, client):
        self.rpc(client, 'game_stop', directory=str(self.destination),
                 request_id=self.destination.name + '-stop', confirm=True)
        stopped = self.wait_state(client, 'stopped')
        for field in ('target_exited', 'release_confirmed', 'source_unchanged', 'runtime_source_unchanged'):
            self.assertTrue(stopped[field], stopped)
        return stopped

    def test_cancel_stays_in_authored_scene_and_accepts_next_move(self):
        with self.connection() as client:
            ready = self.ready(client)
            self.storage_action(client, 'cancel-in-scene', 'cancel', 60)
            self.assertEqual(read_json(self.destination / 'fixture.json')['cancels'], 1)
            self.storage_action(client, 'move-after-cancel', 'move', 140, direction='right')
            self.assertEqual(read_json(self.destination / 'fixture.json')['cancels'], 1)
            self.stop_fixture(client)
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')

    def test_managed_normal_input_restores_saved_position_and_releases(self):
        with self.connection() as client:
            ready, save, digest = self.save_fixture(client)
            (self.destination / 'load').touch()
            self.storage_action(client, 'load', 'cancel', 140)
            self.storage_action(client, 'after-load', 'move', 220, direction='right')
            self.assertEqual(admission.file_digest(save), digest)
            self.assertFalse(read_json(self.destination / 'fixture.json')['held'])
            self.stop_fixture(client)
            (self.root / 'storage-checks.json').write_text(json.dumps(dict(
                slot='1-1', save=str(save), sha256=digest, loaded_position=140,
                continued_position=220, save_unchanged=True, kind='same-session')), encoding='utf-8')
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')

    def test_new_managed_session_load_preserves_new_bridge_identity(self):
        with self.connection() as client:
            old_ready, save, digest = self.save_fixture(client)
            self.stop_fixture(client)
        self.assertFalse(_pid_path(old_ready['pid']))
        self.assertFalse(_pid_path(old_ready['worker_pid']))
        self.assertFalse(_pid_path(client.child.pid))
        old_destination = self.destination
        old_root = self.root
        self.root = old_root / 'new-connection'
        self.root.mkdir()
        self.destination = old_root / 'new-session'
        with self.connection() as client:
            ready = self.ready(client)
            self.assertNotEqual(ready['session_id'], old_ready['session_id'])
            before = {str(path.relative_to(self.destination)): admission.file_digest(path)
                      for folder in ('saves', 'multipersistent')
                      for path in (self.destination / folder).rglob('*') if path.is_file()}
            self.assertFalse(list((self.destination / 'saves/main').glob('*.save')))
            self.rpc(client, 'control_pause')
            self.assertTrue(until(lambda: self.rpc(client, 'control_status')['paused']))
            token_digests = {str(path.relative_to(self.destination)): admission.file_digest(path)
                             for path in (self.destination / 'saves/tokens').rglob('*') if path.is_file()}
            self.assertTrue(token_digests)
            copied = {}
            for folder in ('saves/main', 'multipersistent'):
                for path in (old_destination / folder).rglob('*'):
                    if path.is_file():
                        relative = path.relative_to(old_destination)
                        target = self.destination / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(path, target)
                        copied[str(relative)] = admission.file_digest(target)
                        self.assertEqual(copied[str(relative)], admission.file_digest(path))
            # 固定运行时每 5 秒刷新存档索引；等待一次导入扫描，不改变 RPC 期限。
            time.sleep(5.1)
            self.rpc(client, 'control_resume', command_id='new-resume', confirm=True)
            self.storage_action(client, 'before-load', 'wait', 60)
            (self.destination / 'load').touch()
            self.dialog_action(client, 'request-imported-save', 'cancel')
            # 仅确认本轮自产存档；拒绝记住来源设备，保留新会话的信任数据。
            self.dialog_action(client, 'focus-owned-save', 'move', direction='right')
            self.dialog_action(client, 'select-owned-save', 'move', direction='left', expected_focus='yes')
            self.dialog_action(client, 'accept-owned-save', 'confirm')
            self.dialog_action(client, 'focus-no-device-trust', 'move', direction='left')
            self.dialog_action(client, 'select-no-device-trust', 'move', direction='right', expected_focus='no')
            self.dialog_action(client, 'decline-device-trust', 'confirm')
            self.storage_action(client, 'load-in-new-session', 'wait', 140)
            self.storage_action(client, 'after-new-load', 'move', 220, direction='right')
            self.assertEqual({str(path.relative_to(self.destination)): admission.file_digest(path)
                              for path in (self.destination / 'saves/tokens').rglob('*') if path.is_file()},
                             token_digests)
            self.assertEqual(admission.file_digest(self.destination / save.relative_to(old_destination)), digest)
            self.assertEqual(admission.file_digest(save), digest)
            self.assertFalse(read_json(self.destination / 'fixture.json')['held'])
            self.stop_fixture(client)
            (old_root / 'storage-checks.json').write_text(json.dumps(dict(
                slot='1-1', sha256=digest, source_session=old_ready['session_id'],
                new_session=ready['session_id'], imported_files=copied, destination_before=before,
                import_scan_wait_seconds=5.1, destination_tokens_unchanged=True,
                loaded_position=140, continued_position=220, save_unchanged=True,
                kind='new-session')), encoding='utf-8')
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')

    def test_changed_prepared_script_is_rejected_before_launch(self):
        with self.connection() as client:
            plan = self.prepare(client)
            path = self.destination / 'runtime/game' / SCRIPT
            path.write_bytes(path.read_bytes() + b'# changed after prepare\n')
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('runtime_changed', failed['error'])
            self.assertNotIn('pid', failed)
            self.assertFalse(any((self.destination / 'bridge').iterdir()))

    def test_registered_scene_starts_paused_moves_and_stops(self):
        with self.connection() as client:
            ready = self.ready(client)
            result = self.rpc(client, 'control_action', action='move', direction='right', duration_ms=120,
                              command_id='right', confirm=True)
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
            def orange_left(path):
                with Image.open(path) as image:
                    return min(x for x in range(image.width)
                               if image.getpixel((x, image.height // 2))[:3] == (255, 128, 32))
            self.assertGreater(orange_left(result['screenshot']), orange_left(ready['screenshot']))
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['target_exited'] and stopped['release_confirmed'])
            self.assertTrue(stopped['source_unchanged'] and stopped['runtime_source_unchanged'])
            fixture = read_json(self.destination / 'fixture.json')
            self.assertEqual((fixture['x'], fixture['held']), (140, False))
            self.assertEqual([event['type'] for event in fixture['events']], ['down', 'up'])
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')

    def test_black_frame_preserves_receipt_and_stops(self):
        with self.connection() as client:
            ready = self.ready(client)
            (self.destination / 'blank-after-confirm').touch()
            error = self.rpc(client, 'control_action', action='confirm', duration_ms=50,
                             command_id='black', confirm=True, expect_error=True)
            self.assertIn('blank', error)
            receipt = read_json(self.destination / 'bridge/results/black.json')
            self.assertEqual((receipt['ok'], receipt['press_consumed'], receipt['release_consumed']), (False, True, True))
            self.assertFalse((self.destination / 'bridge/screenshots/black.png').exists())
            failed = self.wait_state(client, 'failed')
            self.assertIn('observation_failed', failed['error'])
            self.assertTrue(failed['target_exited'] and failed['release_confirmed'])
            self.rpc(client, 'control_resume', command_id='blocked', confirm=True, expect_error=True)
            self.assertEqual(read_json(self.destination / 'bridge/request.json')['id'], 'black')
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')
