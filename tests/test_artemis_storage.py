"""固定 Artemis 场景在正常输入消费后保存及读取，仅写新建副本。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import unittest

from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from tests.native_input_mcp import until
from tests import test_artemis_managed as managed

COMPONENTS = managed.COMPONENTS
marker = managed.marker


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, '需 Windows 与精确登记 Artemis 组件')
class ArtemisStorageTests(unittest.TestCase):
    connect = managed.ArtemisManagedTests.connect
    response = managed.ArtemisManagedTests.response
    state = managed.ArtemisManagedTests.state
    ready = managed.ArtemisManagedTests.ready
    stop = managed.ArtemisManagedTests.stop

    def setUp(self):
        managed.ArtemisManagedTests.setUp(self)
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            destination = Path(evidence) / self._testMethodName
            def retain():
                for session in ('session', 'second-session'):
                    saved = self.root / session / 'runtime/savedata'
                    if saved.exists():
                        shutil.copytree(saved, destination / session / 'runtime/savedata', dirs_exist_ok=True)
            self.addCleanup(retain)

    def rpc(self, client, name, expect_error=False, **arguments):
        if name in ('game_prepare', 'game_start', 'game_stop'):
            arguments['request_id'] = self.destination.name + '-' + arguments['request_id']
        return managed.ArtemisManagedTests.rpc(self, client, name, expect_error, **arguments)

    def action(self, client, ident, direction):
        result = self.rpc(client, 'control_action', directory=str(self.bridge), action='move',
                          direction=direction, duration_ms=500, command_id=ident, confirm=True)
        self.assertTrue(result['press_consumed'] and result['release_consumed'], result)
        self.assertEqual(result['held'], [])
        self.assertGreater(result['target_release_sample'], result['target_press_sample'])
        return result

    def native(self):
        def read():
            try:
                fields = (self.destination / 'runtime/storage-state.tsv').read_text('ascii').strip().split('\t')
                if len(fields) == 4:
                    return dict(x=int(fields[0]), result=fields[1], saves=int(fields[2]), loads=int(fields[3]))
            except (FileNotFoundError, PermissionError, ValueError):
                pass
        return until(read, seconds=3)

    def save(self):
        return self.destination / 'runtime/savedata/gameqa-progress.sav'

    def check(self, receipt, expected):
        self.assertEqual(marker(self.bridge / receipt['screenshot']), expected)
        self.assertEqual(self.native()['x'], expected)

    def record(self, kind, ready, client, **extra):
        self.stop(client)
        self.assertFalse(_pid_path(ready['pid']))
        termination = read_json(self.bridge / 'termination.json')
        value = dict(kind=kind, native=self.native(), pid=ready['pid'], exited=True,
                     termination=termination, **extra)
        if self.save().is_file():
            value['save_sha256'] = hashlib.sha256(self.save().read_bytes()).hexdigest()
        (self.root / 'storage-checks.json').write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf-8')

    def test_normal_input_saves_overwrites_and_loads_then_continues(self):
        with self.connect() as client:
            ready = self.ready(client)
            first = self.action(client, 'position-first', 'right')
            saved_x = marker(self.bridge / first['screenshot'])
            self.assertGreater(saved_x, 80)
            self.action(client, 'save-first', 'up')
            self.assertEqual(self.native()['result'], 'saved')
            self.assertEqual(self.save().read_text('ascii'), f'GQA_SAVE1 {saved_x}\n')
            before_pause = self.save().read_bytes()
            self.rpc(client, 'control_pause', directory=str(self.bridge))
            paused = until(lambda: (s := read_json(self.bridge / 'status.json')).get('paused')
                           and not s.get('held') and s.get('target_ack_kind') == 4 and s, seconds=3)
            self.assertTrue(paused['target_paused'])
            self.rpc(client, 'control_action', expect_error=True, directory=str(self.bridge), action='move',
                     direction='up', duration_ms=500, command_id='save-while-paused', confirm=True)
            self.assertEqual(self.save().read_bytes(), before_pause)
            self.assertEqual(self.native()['saves'], 1)
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resume-after-pause', confirm=True)
            moved = self.action(client, 'position-second', 'right')
            self.assertGreater(marker(self.bridge / moved['screenshot']), saved_x)
            loaded = self.action(client, 'load-first', 'down')
            self.assertEqual(self.native()['result'], 'loaded')
            self.check(loaded, saved_x)
            second = self.action(client, 'continue-and-overwrite', 'right')
            second_x = marker(self.bridge / second['screenshot'])
            self.action(client, 'save-second', 'up')
            self.assertEqual(self.save().read_text('ascii'), f'GQA_SAVE1 {second_x}\n')
            self.action(client, 'advance-again', 'right')
            self.check(self.action(client, 'load-second', 'down'), second_x)
            self.assertEqual((self.native()['saves'], self.native()['loads']), (2, 2))
            self.record('same-process', ready, client, saved_positions=[saved_x, second_x])

    def test_new_managed_session_loads_only_saved_progress(self):
        with self.connect() as first:
            ready = self.ready(first)
            moved = self.action(first, 'position-first', 'right')
            saved_x = marker(self.bridge / moved['screenshot'])
            self.action(first, 'save-first', 'up')
            before = self.save().read_bytes()
            first_save = self.save()
            first_bridge = self.bridge
            first_session = ready['session_id']
            self.stop(first)
            self.assertFalse(_pid_path(ready['pid']))
            old_status = (first_bridge / 'status.json').read_bytes()
        self.destination = self.root / 'second-session'
        self.bridge = self.destination / 'bridge'
        with self.connect(self.root / 'second-client') as second:
            second_ready = self.ready(second)
            self.assertNotEqual(second_ready['pid'], ready['pid'])
            self.assertNotEqual(second_ready['session_id'], first_session)
            self.assertFalse(self.save().exists())
            self.rpc(second, 'control_pause', directory=str(self.bridge))
            until(lambda: (s := read_json(self.bridge / 'status.json')).get('paused')
                  and not s.get('held') and s.get('target_ack_kind') == 4, seconds=3)
            shutil.copyfile(first_save, self.save())
            self.rpc(second, 'control_resume', directory=str(self.bridge), command_id='resume-after-transfer', confirm=True)
            self.check(self.action(second, 'load-second', 'down'), saved_x)
            self.assertEqual(self.native()['result'], 'loaded')
            self.assertEqual(self.save().read_bytes(), before)
            self.assertFalse((self.bridge / 'results/save-first.json').exists())
            self.assertEqual((first_bridge / 'status.json').read_bytes(), old_status)
            moved = self.action(second, 'continue-second', 'right')
            self.assertGreater(marker(self.bridge / moved['screenshot']), saved_x)
            self.record('new-session', second_ready, second, first_pid=ready['pid'], first_exited=True)

    def test_missing_invalid_save_and_write_failure_preserve_playability(self):
        with self.connect() as client:
            ready = self.ready(client)
            self.check(self.action(client, 'missing', 'down'), 80)
            self.assertEqual(self.native()['result'], 'missing')
            invalid = ('', 'bad', 'GQA_SAVE2 100\n', 'GQA_SAVE1 79\n',
                       'GQA_SAVE1 541\n', 'GQA_SAVE1 1.5\n', 'GQA_SAVE1 100\nextra')
            for index, body in enumerate(invalid):
                self.save().write_text(body, 'ascii')
                self.check(self.action(client, f'invalid-{index}', 'down'), 80)
                self.assertEqual(self.native()['result'], 'invalid', body)
                shutil.copyfile(self.save(), self.root / f'invalid-{index}.sav')
            moved = self.action(client, 'continue-invalid', 'right')
            saved_x = marker(self.bridge / moved['screenshot'])
            self.action(client, 'replace-invalid', 'up')
            good = self.save().read_bytes()
            shutil.copyfile(self.save(), self.root / 'good-progress.sav')
            self.action(client, 'advance-before-failure', 'right')
            obstacle = self.save().with_name(self.save().name + '.next')
            obstacle.mkdir()
            self.action(client, 'blocked-save', 'up')
            self.assertEqual(self.native()['result'], 'write_failed')
            self.assertEqual(self.save().read_bytes(), good)
            obstacle.rmdir()
            self.check(self.action(client, 'load-after-failure', 'down'), saved_x)
            self.action(client, 'continue-after-failure', 'right')
            self.record('missing-invalid-write-failure', ready, client, invalid_cases=len(invalid))
