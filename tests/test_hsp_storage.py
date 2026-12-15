"""HSP 自写场景经正常输入原生存读档，不改准入或原存档。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

from PIL import Image

from gameqakit.control import BridgeClient, write_connection
from gameqakit.desktop import DesktopProcess
from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from tests.hsp_smoke import storage_probe_source

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = os.environ.get('GAMEQAKIT_TEST_HSP')
COMPILER = os.environ.get('GAMEQAKIT_TEST_HSP_COMPILER')
COMMON = os.environ.get('GAMEQAKIT_TEST_HSP_COMMON')


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and COMPILER and COMMON,
                     '需 Windows、现有 HSP 编译器及已登记组件')
class HspStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-hsp-storage-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = self.root / 'app'
        self.app.mkdir()
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns('*.exe', '*.dll'))
        self.executable = self.app / 'HspStorageProbe.exe'
        shutil.copy2(Path(COMPONENTS) / 'hsp3.exe', self.executable)
        shutil.copy2(Path(COMPONENTS) / 'GameQaHsp.dll', self.app / 'GameQaHsp.dll')
        source = (ROOT / 'tests/hsp/Probe.hsp').read_text(encoding='utf-8')
        (self.app / 'probe.hsp').write_text(storage_probe_source(source), encoding='utf-8')
        result = subprocess.run([COMPILER, '-oprobe.ax', '--compath=' + COMMON.rstrip('/\\') + '/', 'probe.hsp'],
                                cwd=self.app, capture_output=True, timeout=20)
        (self.root / 'compile.log').write_bytes(result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode('utf-8', errors='replace'))
        self.records = []
        self.save = self.app / 'progress.bin'

    def until(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                return result
            self.assertTrue(self.host.alive(), 'HSP probe exited unexpectedly')
            time.sleep(.02)
        self.fail('HSP probe did not reach the expected state')

    def start(self, session='storage-first'):
        self.directory = self.root / session
        self.directory.mkdir()
        self.session = session
        self.host = DesktopProcess([str(self.executable), str(self.app / 'probe.ax')], cwd=self.app,
                                   env={'GAMEQAKIT_BRIDGE_DIR': str(self.directory),
                                        'GAMEQAKIT_SESSION_ID': session})
        self.host.__enter__()
        self.addCleanup(self.host.close)
        write_connection(self.directory, {'protocol': 1, 'session_id': session, 'pid': self.host.pid,
                                          'exe_path': str(self.executable), 'command_format': 'ini', 'engine': 'hsp3'})
        self.client = BridgeClient(self.directory, pid=self.host.pid, exe_path=self.executable)
        self.host.run()
        ready = self.until(lambda: (state := self.client.status()).get('connected') and state.get('input_ready') and state)
        self.assertEqual((ready['paused'], ready['held'], ready['session_id']), (True, [], session))
        self.client.resume(command_id='resume-' + session)
        return ready

    def observed(self):
        def complete():
            try:
                return read_json(self.app / 'observed.json')
            except json.JSONDecodeError:
                # 探针每帧直接重写观测文件，半写 JSON 只能在既有等待期限内重新读取。
                return None
        return self.until(complete)

    def action(self, identifier, action='move', **options):
        receipt = self.client.action(action, command_id=identifier, **options)
        self.assertTrue(receipt['consumed'], receipt)
        status = self.client.status()
        self.assertEqual((status['session_id'], status['held']), (self.session, []))
        observed = self.observed()
        self.records.append(dict(id=identifier, receipt=receipt, observed=observed))
        return receipt

    def check_x(self, receipt, x):
        self.assertEqual(self.observed()['x'], x)
        with Image.open(receipt['screenshot']) as image:
            rgb = image.convert('RGB')
            self.assertEqual(rgb.getpixel((x + 5, 245)), (0, 100, 200))
            self.assertNotEqual(rgb.getpixel((x - 1, 245)), (0, 100, 200))

    def finish(self, **checks):
        self.client.pause()
        self.until(lambda: (s := self.client.status()).get('paused') and s.get('held') == [])
        checks.update(session=self.session, pid=self.host.pid, actions=self.records)
        self.host.close()
        self.assertFalse(_pid_path(checks['pid']))
        checks['exited'] = True
        if self.save.exists():
            checks['save_sha256'] = hashlib.sha256(self.save.read_bytes()).hexdigest()
        (self.root / 'storage-checks.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')

    def check_long_path(self, minimum, label):
        base = self.root / label
        while len(str(base)) < minimum:
            base /= 'b' * min(40, max(1, minimum - 1 - len(str(base))))
        base.mkdir(parents=True)
        self.root = base
        self.start()
        command = 'deep-' + 'x' * 59
        receipt = self.action(command, direction='right', frames=6)
        self.assertGreater(len(receipt['screenshot']), 259)
        self.assertTrue((self.directory / 'results' / (command + '.json')).is_file())
        self.check_x(receipt, 52)
        self.check_x(self.action('deep-save', 'confirm'), 52)
        self.action('deep-move-again', direction='right', frames=6)
        self.check_x(self.action('deep-load', 'cancel'), 52)
        self.assertEqual(self.save.read_bytes(), b'\x34\x00\x00\x00')
        self.finish(kind='long-screenshot-path', saved_positions=[52])

    def test_screenshot_beyond_legacy_path_limit_preserves_input_and_save(self):
        self.check_long_path(220, 'a' * 40)

    def test_entire_bridge_directory_beyond_legacy_limit_accepts_unicode_and_maximum_id(self):
        self.check_long_path(270, '桥接😀')

    def test_normal_input_restores_position_and_overwrites_save(self):
        self.start()
        self.action('position-52', direction='right', frames=6)
        saved = self.action('save-52', 'confirm')
        self.assertEqual(self.observed().get('storage_result'), 'saved')
        self.check_x(saved, 52)
        self.assertEqual(self.save.read_bytes(), b'\x34\x00\x00\x00')
        self.action('position-64', direction='right', frames=6)
        loaded = self.action('load-52', 'cancel')
        self.assertEqual(self.observed()['storage_result'], 'loaded')
        self.check_x(loaded, 52)
        self.action('position-60', direction='right', frames=4)
        self.action('overwrite-60', 'confirm')
        self.assertEqual(self.save.read_bytes(), b'\x3c\x00\x00\x00')
        self.action('position-48', direction='left', frames=6)
        self.check_x(self.action('load-60', 'cancel'), 60)
        self.check_x(self.action('continue-64', direction='right', frames=2), 64)
        self.assertEqual((self.observed()['saves'], self.observed()['loads']), (2, 2))
        self.finish(kind='same-process', saved_positions=[52, 60], continued_x=64)

    def test_new_bridge_session_loads_only_progress_and_accepts_next_move(self):
        first = self.start()
        self.action('position-52', direction='right', frames=6)
        self.action('save-first', 'confirm')
        self.assertEqual(self.observed().get('storage_result'), 'saved')
        before = self.save.read_bytes()
        first_pid = self.host.pid
        first_directory = self.directory
        self.host.close()
        self.assertFalse(_pid_path(first_pid))
        first_status = read_json(first_directory / 'status.json')
        second = self.start('storage-second')
        self.assertNotEqual(first['session_id'], second['session_id'])
        self.assertNotEqual(first_pid, self.host.pid)
        self.assertEqual(self.observed()['x'], 40)
        self.check_x(self.action('load-second', 'cancel'), 52)
        self.assertEqual(self.observed()['storage_result'], 'loaded')
        self.assertEqual(self.save.read_bytes(), before)
        self.assertEqual(read_json(first_directory / 'status.json'), first_status)
        self.assertFalse((self.directory / 'results/save-first.json').exists())
        self.check_x(self.action('continue-second', direction='right', frames=2), 56)
        self.finish(kind='new-session', first_pid=first_pid, first_exited=True, continued_x=56)

    def test_missing_and_invalid_save_leave_gameplay_usable(self):
        self.start()
        missing = self.action('missing-save', 'cancel')
        self.assertEqual(self.observed().get('storage_result'), 'missing')
        self.check_x(missing, 40)
        self.assertFalse(self.save.exists())
        invalid = (b'', b'abc', b'abcde', struct.pack('<i', -1), struct.pack('<i', 616))
        hashes = []
        for index, body in enumerate(invalid):
            self.save.write_bytes(body)
            hashes.append(hashlib.sha256(body).hexdigest())
            self.check_x(self.action('invalid-' + str(index), 'cancel'), 40)
            self.assertEqual(self.observed()['storage_result'], 'invalid')
            self.assertEqual(self.save.read_bytes(), body)
        self.check_x(self.action('continue-after-invalid', direction='right', frames=2), 44)
        self.action('replace-invalid', 'confirm')
        self.assertEqual(self.observed()['storage_result'], 'saved')
        self.assertEqual(self.save.read_bytes(), b'\x2c\x00\x00\x00')
        self.finish(kind='missing-invalid', invalid_sha256=hashes, continued_x=44)
