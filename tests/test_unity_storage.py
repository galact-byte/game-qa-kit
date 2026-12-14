"""Unity 2020 Mono 自写场景通过正常输入保存／读取独立测试档。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import uuid

from gameqakit.control import BridgeClient, write_connection
from gameqakit.desktop import DesktopProcess
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from tests import unity_smoke as smoke

SOURCE = os.environ.get('GAMEQAKIT_TEST_UNITY_STORAGE_SOURCE')
LOADER = os.environ.get('GAMEQAKIT_TEST_UNITY_STORAGE_LOADER')


@unittest.skipUnless(os.name == 'nt' and SOURCE and LOADER, '需 Windows 与既有 Unity 自写样本及加载器')
class UnityStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-unity-storage-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.records = []
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns('app'))
        identity = 'GameQaKitStorage_' + uuid.uuid4().hex
        self.app, self.executable, self.originals = smoke.prepare(
            Path(SOURCE), self.root, identity, loader=Path(LOADER), storage_probe=True)
        if bridge_sources := os.environ.get('GAMEQAKIT_TEST_UNITY_STORAGE_BRIDGE_SOURCE'):
            smoke.build.compile_sources(self.app / 'BepInEx/plugins/GameQaBridge.dll',
                                        sorted(Path(bridge_sources).glob('*.cs')), smoke.build.references(self.app))
        self.progress = self.root / 'progress'
        self.progress.mkdir()
        self.save = self.progress / 'progress.json'
        self.addCleanup(self.check_originals)

    def check_originals(self):
        self.assertTrue(all(smoke.digest(Path(path)) == digest for path, digest in self.originals.items()),
                        'Unity source or loader was changed')

    def until(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if result := predicate():
                return result
            self.assertTrue(self.host.alive(), 'Unity storage probe exited unexpectedly')
            time.sleep(.05)
        self.fail('Unity storage probe did not reach the expected state')

    def start(self, session='storage-first'):
        self.session = session
        self.directory = self.root / session
        self.directory.mkdir()
        temporary = self.root / (session + '-tmp')
        temporary.mkdir()
        self.host = DesktopProcess([str(self.executable), '-force-d3d11', '-screen-fullscreen', '0',
                                    '-screen-width', '640', '-screen-height', '480',
                                    '-logFile', str(self.root / (session + '-player.log'))], cwd=self.app,
                                   env={'GAMEQAKIT_BRIDGE_DIR': str(self.directory),
                                        'GAMEQAKIT_SESSION_ID': session,
                                        'GAMEQAKIT_INPUT_BACKEND': 'legacy',
                                        'GAMEQAKIT_PROBE_SAVE_DIR': str(self.progress),
                                        'TEMP': str(temporary), 'TMP': str(temporary)})
        self.host.__enter__()
        self.addCleanup(self.host.close)
        write_connection(self.directory, {'protocol': 1, 'session_id': session, 'pid': self.host.pid,
                                          'exe_path': str(self.executable), 'command_format': 'ini',
                                          'engine': 'unity_mono'})
        self.client = BridgeClient(self.directory, pid=self.host.pid, exe_path=self.executable)
        self.host.run()
        ready = self.until(lambda: (s := self.client.status()).get('connected') and s.get('input_ready') and s, 25)
        self.assertEqual((ready['paused'], ready['held'], ready['session_id']), (True, [], session))
        resumed = self.client.resume(command_id='resume-' + session)
        self.record(resumed)
        self.check_position(resumed, 0, 0)
        return ready

    def record(self, receipt):
        self.records.append(dict(session=self.session, receipt=receipt,
                                 screenshot_relative=Path(receipt['screenshot']).relative_to(self.root).as_posix()))

    def action(self, identifier, action='move', **options):
        receipt = self.client.action(action, command_id=identifier, **options)
        self.assertTrue(receipt['consumed'], receipt)
        status = self.client.status()
        self.assertEqual((status['session_id'], status['held']), (self.session, []))
        self.record(receipt)
        return receipt

    def storage_result(self, receipt, expected):
        self.assertIn('STORAGE=' + expected, '\n'.join(receipt['state']['ui_text']))

    def check_position(self, receipt, x, y=0):
        position = smoke.actor(receipt)
        self.assertAlmostEqual(position[0], x, places=4)
        self.assertAlmostEqual(position[1], y, places=4)

    def close_session(self):
        self.client.pause()
        self.until(lambda: (s := self.client.status()).get('paused') and s.get('held') == [])
        pid = self.host.pid
        self.host.close()
        self.assertFalse(_pid_path(pid), 'Unity test process survived close')
        return pid

    def finish(self, **checks):
        checks.update(pid=self.close_session(), actions=self.records, exited=True)
        if self.save.exists():
            checks['save_sha256'] = hashlib.sha256(self.save.read_bytes()).hexdigest()
        (self.root / 'storage-checks.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')

    def test_normal_input_restores_position_and_overwrites_save(self):
        self.start()
        self.check_position(self.action('right-six', direction='right', frames=6), .6)
        saved = self.action('save-first', 'confirm')
        self.assertTrue(self.save.is_file(), 'Normal confirm did not create the native Unity save')
        self.storage_result(saved, 'saved')
        data = json.loads(self.save.read_bytes())
        self.assertEqual(data['format'], 1)
        self.assertAlmostEqual(data['x'], .6, places=4)
        self.assertEqual(data['y'], 0)
        self.check_position(self.action('right-again', direction='right', frames=6), 1.2)
        loaded = self.action('load-first', 'cancel')
        self.storage_result(loaded, 'loaded')
        self.check_position(loaded, .6)
        self.action('up-four', direction='up', frames=4)
        self.action('save-overwrite', 'confirm')
        data = json.loads(self.save.read_bytes())
        self.assertAlmostEqual(data['x'], .6, places=4)
        self.assertAlmostEqual(data['y'], .4, places=4)
        self.action('left-six', direction='left', frames=6)
        self.check_position(self.action('load-overwrite', 'cancel'), .6, .4)
        self.check_position(self.action('continue-right', direction='right', frames=2), .8, .4)
        self.finish(kind='same-process', saved_positions=[[.6, 0], [.6, .4]])

    def test_new_bridge_session_loads_progress_without_replaying_old_actions(self):
        first = self.start()
        self.action('first-right', direction='right', frames=6)
        saved = self.action('save-first', 'confirm')
        self.assertTrue(self.save.is_file(), 'Normal confirm did not create the native Unity save')
        self.storage_result(saved, 'saved')
        body = self.save.read_bytes()
        first_directory = self.directory
        first_pid = self.close_session()
        first_status = read_json(first_directory / 'status.json')
        second = self.start('storage-second')
        self.assertNotEqual(first_pid, self.host.pid)
        self.assertNotEqual(first['session_id'], second['session_id'])
        loaded = self.action('load-second', 'cancel')
        self.storage_result(loaded, 'loaded')
        self.check_position(loaded, .6)
        self.assertEqual(self.save.read_bytes(), body)
        self.assertEqual(read_json(first_directory / 'status.json'), first_status)
        self.assertFalse((self.directory / 'results/save-first.json').exists())
        self.check_position(self.action('continue-second', direction='right', frames=2), .8)
        self.finish(kind='new-session', first_pid=first_pid, first_exited=True)

    def test_missing_and_invalid_save_leave_gameplay_usable(self):
        self.start()
        missing = self.action('missing', 'cancel')
        self.storage_result(missing, 'missing')
        self.check_position(missing, 0)
        self.assertFalse(self.save.exists())
        invalid = [b'', b'not-json', b'{}', b'{"format":2,"x":0,"y":0}',
                   b'{"format":1,"x":999,"y":0}', b'{"format":1,"x":0,"y":-999}',
                   b'{"format":1,"x":NaN,"y":0}', b' ' * 4097]
        hashes = []
        for index, body in enumerate(invalid):
            self.save.write_bytes(body)
            hashes.append(hashlib.sha256(body).hexdigest())
            loaded = self.action('invalid-' + str(index), 'cancel')
            self.storage_result(loaded, 'invalid')
            self.check_position(loaded, 0)
            self.assertEqual(self.save.read_bytes(), body)
        self.check_position(self.action('continue-invalid', direction='right', frames=2), .2)
        self.storage_result(self.action('replace-invalid', 'confirm'), 'saved')
        self.check_position(self.action('continue-saved', direction='up', frames=2), .2, .2)
        self.finish(kind='missing-invalid', invalid_sha256=hashes)

    def test_write_error_does_not_break_subsequent_save_and_move(self):
        self.start()
        self.save.mkdir()
        failed = self.action('blocked-save', 'confirm')
        self.storage_result(failed, 'error')
        self.check_position(failed, 0)
        self.assertTrue(self.save.is_dir())
        self.save.rmdir()
        self.check_position(self.action('continue-write-error', direction='right', frames=2), .2)
        self.storage_result(self.action('save-recovered', 'confirm'), 'saved')
        self.assertTrue(self.save.is_file())
        self.action('move-after-save', direction='up', frames=2)
        self.check_position(self.action('load-recovered', 'cancel'), .2)
        self.finish(kind='write-error-recovery')
