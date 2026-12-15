from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

from gameqakit import admission
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from plugins.emuera.session import EmueraSession
from tests.native_input_mcp import mcp, until
from tests.test_emuera_bridge import COMPONENTS


class EmueraCleanupTests(unittest.TestCase):
    def test_already_paused_capture_fault_reuses_supervisor_release_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            session = EmueraSession({'destination': temp, 'source': None, 'source_digests': {},
                                     'artifacts': None, 'artifact_digests': {}})
            session.directory.mkdir()
            session.host = Mock()
            session.host.alive.side_effect = [True, False]
            session.bridge = Mock()
            session.bridge.status.return_value = {
                'connected': True, 'paused': True, 'held': [],
                'observation_error': 'capture_failed', 'error': 'capture_failed',
            }
            with patch('plugins.emuera.session.recipe.source_digests', return_value={}), \
                    patch('plugins.emuera.session.recipe.artifact_digests', return_value={}), \
                    patch('gameqakit.duration_session._pid_path', return_value=None):
                cleanup = session.stop()
            self.assertTrue(cleanup['release_confirmed'])
            self.assertEqual(cleanup['state'], 'stopped')
            session.bridge.pause.assert_not_called()
            self.assertEqual(read_json(session.directory / 'stop.json')['session_id'], session.session)


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Emuera runtime')
class EmueraManagedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='gameqa-emuera-managed-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'sample'
        self.source.mkdir()
        self.script = self.source / 'gameqa-emuera-fixture.erb'
        original = Path(__file__).resolve().parents[1] / 'plugins/emuera/samples' / self.script.name
        shutil.copyfile(original, self.script)
        self.destination = self.root / 'session'
        self.bridge = self.destination / 'bridge'
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns('*.exe', 'tmp', 'appdata', 'localappdata'))

    def test_only_registered_script_and_runtime_are_admitted(self):
        plan = admission.make_plan(self.source, self.destination, artifacts=COMPONENTS)
        self.assertEqual(plan['backend'], 'emuera_authored')
        self.assertEqual(admission.revalidate_plan(plan), plan)
        components = self.root / 'components'
        components.mkdir()
        runtime = components / 'Emuera.exe'
        runtime.write_bytes((Path(COMPONENTS) / runtime.name).read_bytes() + b'changed')
        self.assertEqual(admission.inspect(self.source, artifacts=components)['launch_readiness'], 'blocked')
        self.script.write_bytes(self.script.read_bytes() + b'\n; changed\n')
        self.assertEqual(admission.inspect(self.source, artifacts=COMPONENTS)['launch_readiness'], 'blocked')
        self.assertFalse(self.destination.exists())

    def test_overlong_clr_path_is_rejected_by_mcp_before_preparation(self):
        launcher = self.destination / 'runtime/GameQaEmuera.exe'
        padding = 253 - len(str(launcher).encode('utf-16-le')) // 2 - 1
        self.assertGreater(padding, 0)
        self.destination = self.destination / ('d' * padding)
        self.bridge = self.destination / 'bridge'
        with self.connect() as client:
            error = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=COMPONENTS,
                             destination=str(self.destination), expect_error=True)
            self.assertIn('emuera_runtime_path_too_long', error['message'])
            self.assertFalse(self.destination.exists())
            self.assertFalse((self.root / 'session').exists())

    def connect(self):
        exe = Path(COMPONENTS) / 'Emuera.exe'
        portable = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        return mcp(self.root, exe, command=[portable] if portable else None)

    def rpc(self, client, name, *, expect_error=False, **arguments):
        if 'request_id' in arguments:
            arguments['request_id'] = self.destination.name + '-' + arguments['request_id']
        client.send('tools/call', {'name': name, 'arguments': arguments})
        response = client.responses.get(timeout=10)
        client.records[-1]['response'] = response
        self.assertEqual(response['id'], client.number)
        if expect_error:
            self.assertIn('error', response)
            return response['error']
        self.assertNotIn('error', response)
        return json.loads(response['result']['content'][0]['text'])

    def wait_state(self, client, expected):
        def poll():
            state = self.rpc(client, 'game_status', directory=str(self.destination))
            terminal = state['state'] in {'failed', 'cleanup_failed', 'stopped'}
            if terminal:
                self.assertEqual(state['state'], expected, state)
            return state if state['state'] == expected and (not terminal or not state['worker_alive']) else None
        return until(poll, seconds=30)

    def prepare(self, client, checkpoint=None):
        result = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=COMPONENTS,
                          destination=str(self.destination),
                          **({'checkpoint': str(checkpoint)} if checkpoint is not None else {}))
        plan = result['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id='prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def start(self, client, plan):
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id='start', confirm=True)

    def ready(self, client, checkpoint=None):
        self.start(client, self.prepare(client, checkpoint))
        state = self.wait_state(client, 'ready_paused')
        self.assertEqual((state['paused'], state['held']), (True, []))
        self.assertFalse((self.bridge / 'input.json').exists())
        self.assertEqual(admission.file_digest(state['screenshot']), state['screenshot_sha256'])
        self.rpc(client, 'game_bind', directory=str(self.bridge), session_id=state['session_id'], confirm=True)
        self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resume', confirm=True)
        return state

    def assert_reaped(self, state, client):
        ended = read_json(self.bridge / 'termination.json')
        pids = [state['pid'], state['worker_pid'], client.child.pid, *ended['capture_worker_pids']]
        self.assertTrue(ended['capture_worker_pids'])
        self.assertFalse(any(_pid_path(pid) for pid in pids))

    def input_bounds(self, observer):
        from gameqakit.desktop import k, u
        u.OpenDesktopW.argtypes = [W.LPCWSTR, W.DWORD, W.BOOL, W.DWORD]
        u.OpenDesktopW.restype = W.HANDLE
        u.GetThreadDesktop.argtypes = [W.DWORD]
        u.GetThreadDesktop.restype = W.HANDLE
        u.SetThreadDesktop.argtypes = [W.HANDLE]
        u.MapWindowPoints.argtypes = [W.HWND, W.HWND, ctypes.c_void_p, W.UINT]
        u.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
        name = read_json(self.bridge / 'supervisor.json')['desktop_name']
        def measure():
            previous = u.GetThreadDesktop(k.GetCurrentThreadId())
            desktop = u.OpenDesktopW(name, 0, False, 0x01ff)
            self.assertTrue(desktop)
            try:
                self.assertTrue(u.SetThreadDesktop(desktop))
                bounds = W.RECT()
                self.assertTrue(u.GetWindowRect(observer['input_hwnd'], ctypes.byref(bounds)))
                u.MapWindowPoints(None, observer['hwnd'], ctypes.byref(bounds), 2)
                return bounds
            finally:
                self.assertTrue(u.SetThreadDesktop(previous))
                self.assertTrue(u.CloseDesktop(desktop))
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(measure).result(timeout=3)

    def test_registered_legacy_menu_script_still_prepares_and_consumes_input(self):
        legacy = Path(__file__).resolve().parent / 'emuera_fixture/menu-legacy.erb'
        shutil.copyfile(legacy, self.script)
        with self.connect() as client:
            ready = self.ready(client)
            result = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                              command_id='legacy-confirm', confirm=True)
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
            self.assertEqual((self.destination / 'runtime/erb/bridge.erb').read_bytes(), legacy.read_bytes())
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['source_unchanged'] and stopped['runtime_source_unchanged'])
        self.assert_reaped(ready, client)

    def test_prepared_runtime_change_blocks_start(self):
        with self.connect() as client:
            plan = self.prepare(client)
            launcher = self.destination / 'runtime/GameQaEmuera.exe'
            with launcher.open('ab') as stream:
                stream.write(b'changed')
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('runtime_changed', failed['error'])
            self.assertFalse(any(self.bridge.iterdir()))

    def test_confirm_draws_new_phase_wait_sends_no_input_and_stop_releases(self):
        with self.connect() as client:
            ready = self.ready(client)
            result = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                              command_id='enter', confirm=True)
            self.assertTrue(result['press_consumed'] and result['release_consumed'])
            with Image.open(result['screenshot']) as after, Image.open(ready['screenshot']) as before:
                pixels = after.convert('RGB')
                self.assertIsNotNone(ImageChops.difference(before.convert('RGB'), pixels).getbbox())
                self.assertGreater(sum(1 for r, g, b in pixels.getdata() if 30 <= r <= 95 and g > 160 and 70 <= b <= 170), 100)
            self.assertEqual(admission.file_digest(result['screenshot']), result['screenshot_sha256'])
            observer = read_json(self.bridge / 'observer.json')
            bounds = self.input_bounds(observer)
            waited = self.rpc(client, 'control_action', directory=str(self.bridge), action='wait', duration_ms=50,
                              command_id='wait', confirm=True)
            self.assertFalse(waited['press_consumed'] or waited['release_consumed'])
            self.assertEqual(read_json(self.bridge / 'observer.json')['events'], observer['events'])
            self.assertEqual(admission.file_digest(waited['screenshot']), waited['screenshot_sha256'])
            with Image.open(result['screenshot']) as before, Image.open(waited['screenshot']) as after:
                self.assertGreater(bounds.top, 0)
                self.assertLess(bounds.top, before.height)
                # 输入框光标会自行闪烁；游戏输出区仍须逐像素一致，等待不得消费任何输入。
                area = (0, 0, before.width, bounds.top)
                difference = ImageChops.difference(before.convert('RGB'), after.convert('RGB'))
                self.assertIsNone(difference.crop(area).getbbox())
                if changed := difference.getbbox():
                    self.assertGreaterEqual(changed[1], bounds.top)
                    self.assertLessEqual(changed[3], bounds.bottom)
                    self.assertEqual(changed[2] - changed[0], 1)
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['release_confirmed'] and stopped['target_exited'])
            self.assertTrue(stopped['source_unchanged'] and stopped['runtime_source_unchanged'])
            self.assertEqual(stopped['termination_reason'], 'stop_requested')
        self.assert_reaped(ready, client)

    def test_mcp_numeric_submit_and_recorded_unicode_route(self):
        with self.connect() as client:
            ready = self.ready(client)
            for index in range(3):
                self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=50,
                         command_id='menu-' + str(index), confirm=True)
            number = self.rpc(client, 'control_action', directory=str(self.bridge), action='submit', text='7',
                              duration_ms=70, command_id='number', confirm=True)
            self.assertEqual(number['submitted_text'], '7')
            self.rpc(client, 'route_begin', goal='输入中文名称并核对菜单结果', confirm=True)
            named = self.rpc(client, 'route_step', step_id='name', label='提交中文名称', action='submit',
                             text='凯伊测试', duration_ms=70, confirm=True)
            self.assertEqual(named['state'], 'done', named)
            self.assertTrue(named['pause_confirmed'])
            with Image.open(named['screenshot']) as image:
                self.assertGreater(sum(1 for r, g, b in image.convert('RGB').getdata()
                                       if abs(r - 64) <= 12 and abs(g - 180) <= 12 and abs(b - 255) <= 12), 100)
            again = self.rpc(client, 'route_step', step_id='name', label='提交中文名称', action='submit',
                             text='凯伊测试', duration_ms=70, confirm=True)
            self.assertEqual(again['command_id'], named['command_id'])
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['source_unchanged'] and stopped['runtime_source_unchanged'])
            self.rpc(client, 'route_finish', outcome='unverified', note='等待截图人工复核', confirm=True)
        self.assert_reaped(ready, client)

    def storage_start(self, client, prefix='storage'):
        for index in range(3):
            self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=50,
                     command_id=prefix + '-menu-' + str(index), confirm=True)
        for ident, text in (('number', '7'), ('name', '凯伊测试')):
            self.rpc(client, 'control_action', directory=str(self.bridge), action='submit', text=text,
                     duration_ms=70, command_id=prefix + '-' + ident, confirm=True)
        return self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                        command_id=prefix + '-save', confirm=True)

    def assert_storage_image(self, result, colour):
        self.assertTrue(result['press_consumed'] and result['release_consumed'])
        self.assertEqual(admission.file_digest(result['screenshot']), result['screenshot_sha256'])
        with Image.open(result['screenshot']) as image:
            pixels = list(image.convert('RGB').getdata())
        self.assertGreater(sum(all(abs(c - target) <= 12 for c, target in zip(pixel, colour))
                               for pixel in pixels), 120)
        self.assertLess(sum(r > 200 and g < 100 and b < 100 for r, g, b in pixels), 50)

    def test_managed_native_save_change_and_load_restores_original_value(self):
        save = self.destination / 'runtime/save01.sav'
        with self.connect() as client:
            ready = self.ready(client)
            self.assertFalse(save.exists())
            saved = self.storage_start(client)
            self.assertTrue(save.is_file(), '登记场景尚未通过原生 SAVEDATA 创建槽 1')
            digest = admission.file_digest(save)
            self.assert_storage_image(saved, (64, 220, 128))
            changed = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                               command_id='storage-change', confirm=True)
            self.assert_storage_image(changed, (255, 180, 64))
            loaded = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                              command_id='storage-load', confirm=True)
            self.assert_storage_image(loaded, (64, 180, 255))
            self.assertEqual(admission.file_digest(save), digest)
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['release_confirmed'] and stopped['target_exited'])
            self.assertTrue(stopped['source_unchanged'] and stopped['runtime_source_unchanged'])
        self.assert_reaped(ready, client)
        shutil.copy2(save, self.root / 'self-authored-save01.sav')
        (self.root / 'storage-ledger.json').write_text(json.dumps({
            'kind': 'managed-self-authored-native-save', 'slot': 1, 'before': 'absent',
            'path': 'session/runtime/save01.sav', 'sha256': digest, 'value_saved': 123,
            'value_changed': 999, 'value_loaded': 123, 'raw_save_edited': False,
            'backup': 'self-authored-save01.sav',
            'restore': 'Only this generated test directory; never copy into an original game or user save.'},
            ensure_ascii=False, indent=2), encoding='utf-8')

    def test_managed_storage_pause_rejects_load_without_changing_save(self):
        save = self.destination / 'runtime/save01.sav'
        with self.connect() as client:
            ready = self.ready(client)
            self.storage_start(client)
            self.assertTrue(save.is_file(), '登记场景尚未创建原生存档')
            digest = admission.file_digest(save)
            self.rpc(client, 'control_pause', directory=str(self.bridge), command_id='storage-pause', confirm=True)
            until(lambda: self.rpc(client, 'control_status', directory=str(self.bridge))['paused'], seconds=5)
            before = read_json(self.bridge / 'observer.json')['events']
            self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                     command_id='storage-blocked', confirm=True, expect_error=True)
            self.assertEqual(read_json(self.bridge / 'observer.json')['events'], before)
            self.assertEqual(admission.file_digest(save), digest)
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='storage-resume', confirm=True)
            for ident in ('change', 'load'):
                result = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm',
                                  duration_ms=70, command_id='storage-' + ident, confirm=True)
            self.assert_storage_image(result, (64, 180, 255))
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            self.wait_state(client, 'stopped')
        self.assert_reaped(ready, client)

    def storage_missing_or_corrupt(self, *, corrupt):
        save = self.destination / 'runtime/save01.sav'
        with self.connect() as client:
            ready = self.ready(client)
            self.storage_start(client)
            self.assertTrue(save.is_file())
            backup = self.root / 'before-failure-save01.sav'
            shutil.copy2(save, backup)
            original = admission.file_digest(backup)
            self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                     command_id='storage-change', confirm=True)
            (self.root / 'storage-ledger.json').write_text(json.dumps({
                'kind': 'self-authored-failure-injection', 'slot': 1, 'before_sha256': original,
                'backup': 'before-failure-save01.sav', 'injection': 'corrupt' if corrupt else 'missing',
                'recovery': 'pending', 'user_saves_touched': False}, indent=2), encoding='utf-8')
            if corrupt:
                save.write_bytes(b'not-an-emuera-save')
            else:
                save.unlink()
            failure = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                               command_id='storage-invalid-load', confirm=True)
            with Image.open(failure['screenshot']) as image:
                red = sum(r > 200 and g < 100 and b < 100 for r, g, b in image.convert('RGB').getdata())
            self.assertGreater(red, 120, '缺档／坏档必须明确显示原生读档失败，不能假报已恢复')
            self.assertTrue(self.rpc(client, 'control_status', directory=str(self.bridge))['connected'])
            self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                     command_id='storage-restart', confirm=True)
            saved = self.storage_start(client, prefix='recovery')
            self.assert_storage_image(saved, (64, 220, 128))
            for ident in ('change-again', 'load-again'):
                loaded = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                                  command_id='storage-' + ident, confirm=True)
            self.assert_storage_image(loaded, (64, 180, 255))
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            stopped = self.wait_state(client, 'stopped')
            self.assertTrue(stopped['target_exited'] and stopped['release_confirmed'])
        self.assert_reaped(ready, client)
        self.assertEqual(admission.file_digest(backup), original)
        shutil.copy2(save, self.root / 'recovered-save01.sav')
        (self.root / 'storage-ledger.json').write_text(json.dumps({
            'kind': 'self-authored-failure-injection', 'slot': 1, 'before_sha256': original,
            'backup': 'before-failure-save01.sav', 'injection': 'corrupt' if corrupt else 'missing',
            'recovery': 'Native SAVEDATA in this same authored fixture, followed by native LOADDATA.',
            'recovered_copy': 'recovered-save01.sav', 'user_saves_touched': False},
            ensure_ascii=False, indent=2), encoding='utf-8')

    def test_managed_missing_save_is_visible_and_native_save_recovers(self):
        self.storage_missing_or_corrupt(corrupt=False)

    def test_managed_corrupt_save_is_visible_and_native_save_recovers(self):
        self.storage_missing_or_corrupt(corrupt=True)

    def checkpoint_origin(self, client):
        ready = self.ready(client)
        self.assert_storage_image(self.storage_start(client), (64, 220, 128))
        changed = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                           command_id='storage-change', confirm=True)
        self.assert_storage_image(changed, (255, 180, 64))
        self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
        state = self.wait_state(client, 'stopped')
        self.assertIs(state.get('checkpoint_available'), True, state)
        self.rpc(client, 'game_unbind')
        return ready

    def test_managed_checkpoint_new_controller_and_native_load(self):
        origin = self.destination
        with self.connect() as client:
            first = self.checkpoint_origin(client)
        self.assert_reaped(first, client)
        archive = self.root / 'original-controller'
        archive.mkdir()
        for name in ('mcp-transcript.json', 'mcp-stderr.log'):
            shutil.copy2(self.root / name, archive / name)
        records = {name: (origin / name).read_bytes() for name in
                   ('checkpoint-origin.json', 'session.json', 'cleanup.json', 'bridge/connection.json')}
        good = (origin / 'runtime/save01.sav').read_bytes()
        self.destination = self.root / 'restored'
        self.bridge = self.destination / 'bridge'
        with self.connect() as client:
            second = self.ready(client, checkpoint=origin)
            self.assertNotEqual(second['session_id'], first['session_id'])
            self.assertNotEqual(second['pid'], first['pid'])
            self.assertEqual((self.destination / 'runtime/save01.sav').read_bytes(), good)
            loaded = self.storage_start(client)
            self.assert_storage_image(loaded, (64, 180, 255))
            self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
            state = self.wait_state(client, 'stopped')
            self.assertIs(state.get('checkpoint_available'), True, state)
        self.assert_reaped(second, client)
        self.assertEqual((origin / 'runtime/save01.sav').read_bytes(), good)
        self.assertEqual({name: (origin / name).read_bytes() for name in records}, records)
        shutil.copy2(origin / 'runtime/save01.sav', self.root / 'checkpoint-save01.sav')
        (self.root / 'storage-ledger.json').write_text(json.dumps({
            'kind': 'stopped-managed-checkpoint', 'slot': 1, 'backup': 'checkpoint-save01.sav',
            'source': 'session/runtime/save01.sav', 'destination': 'restored/runtime/save01.sav',
            'original_session': first['session_id'], 'restored_session': second['session_id'],
            'sha256': admission.file_digest(origin / 'runtime/save01.sav'),
            'saved': 123, 'changed_before_stop': 999, 'native_loaded_in_new_process': 123,
            'original_records_unchanged': True, 'user_saves_touched': False}, indent=2), encoding='utf-8')

    def test_managed_prepared_checkpoint_change_is_rejected_before_launch(self):
        with self.connect() as client:
            ready = self.checkpoint_origin(client)
            origin = self.destination
            self.destination = self.root / 'changed-copy'
            self.bridge = self.destination / 'bridge'
            plan = self.prepare(client, checkpoint=origin)
            save = self.destination / 'runtime/save01.sav'
            shutil.copy2(save, self.root / 'before-change-save01.sav')
            (self.root / 'storage-ledger.json').write_text(json.dumps({
                'kind': 'prepared-self-authored-checkpoint-corruption', 'slot': 1,
                'path': 'changed-copy/runtime/save01.sav', 'backup': 'before-change-save01.sav',
                'restore': 'Only after this owned session is stopped; never modify an original game.',
                'user_saves_touched': False}, indent=2), encoding='utf-8')
            save.write_bytes(b'invalid prepared self-authored save')
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('invalid_checkpoint_save', failed['error'])
            self.assertTrue(failed['target_exited'])
            self.assertFalse((self.bridge / 'connection.json').exists())
        self.bridge = origin / 'bridge'
        self.assert_reaped(ready, client)

    def test_capture_failure_preserves_consumption_and_stops(self):
        with self.connect() as client:
            ready = self.ready(client)
            (self.bridge / 'screenshots/failed-capture.png').mkdir()
            error = self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                             command_id='failed-capture', confirm=True, expect_error=True)
            self.assertIn('取图失败', error['message'])
            receipt = read_json(self.bridge / 'results/failed-capture.json')
            self.assertEqual((receipt['ok'], receipt['press_consumed'], receipt['release_consumed']), (False, True, True))
            failed = self.wait_state(client, 'failed')
            self.assertIn('observation_failed', failed['error'])
            self.assertTrue(failed['target_exited'] and failed['release_confirmed'])
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='blocked', confirm=True, expect_error=True)
            self.assertEqual(read_json(self.bridge / 'request.json')['id'], 'failed-capture')
        self.assert_reaped(ready, client)
