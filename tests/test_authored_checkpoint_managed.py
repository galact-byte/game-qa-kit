"""真实 MCP：停机自产档跨新会话读取、坏档／缺档拒绝及恢复。"""
from gameqakit.admission import file_digest
from gameqakit.sessions import read_json, write_json
from gameqakit.win32 import _pid_path
from tests import test_easyrpg_managed as easyrpg
from tests import test_gamemaker_managed as gamemaker
from tests.native_input_mcp import process_exited, until


class CheckpointFlow:
    def checkpoint_action(self, client, ident, action='wait', direction=None, duration=80):
        options = dict(action=action, duration_ms=duration, command_id=ident, confirm=True)
        if direction:
            options['direction'] = direction
        result = self.rpc(client, 'control_action', directory=str(self.bridge), **options)
        if action != 'wait':
            self.assertTrue(result['press_consumed'] and result['release_consumed'], result)
        return self.bridge / result['screenshot']

    def checkpoint_ready(self, client, origin, name):
        self.destination = self.root / name
        self.bridge = self.destination / 'bridge'
        inspection = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=self.components,
                              checkpoint=str(origin), destination=str(self.destination))
        self.assertEqual(inspection['launch_readiness'], 'ready', inspection)
        plan = inspection['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id='prepare-' + name, confirm=True)
        self.checkpoint_state(client, 'prepared')
        self.assertEqual(read_json(self.destination / 'checkpoint-before.json'), plan['checkpoint'])
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id='start-' + name, confirm=True)
        ready = self.checkpoint_state(client, 'ready_paused')
        self.assertEqual((ready['paused'], ready['held']), (True, []))
        self.assertFalse((self.bridge / 'request.json').exists())
        self.rpc(client, 'game_bind', directory=str(self.bridge), session_id=ready['session_id'], confirm=True)
        self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resume-' + name, confirm=True)
        return ready

    def checkpoint_state(self, client, expected):
        def poll():
            state = self.rpc(client, 'game_status', directory=str(self.destination))
            if state['state'] in ('stopped', 'failed', 'cleanup_failed'):
                self.assertEqual(state['state'], expected, state)
            return state if state['state'] == expected and (expected not in ('stopped', 'failed', 'cleanup_failed')
                                                           or not state['worker_alive']) else None
        return until(poll, seconds=30)

    def checkpoint_stop(self, client, ready):
        self.rpc(client, 'game_stop', directory=str(self.destination),
                 request_id='checkpoint-stop-' + self.destination.name, confirm=True)
        state = self.checkpoint_state(client, 'stopped')
        self.assertTrue(state['release_confirmed'] and state['target_exited'], state)
        self.assertTrue(state['source_unchanged'] and state['runtime_source_unchanged'], state)
        self.assertTrue(state.get('checkpoint_available'), state)
        ended = read_json(self.bridge / 'termination.json')
        self.processes.extend([ready['pid'], ready['worker_pid'], *ended['capture_worker_pids']])
        until(lambda: all(process_exited(pid) for pid in self.processes), seconds=30)
        paths = [dict(pid=pid, exe=str(_pid_path(pid) or ''), exited=process_exited(pid))
                 for pid in self.processes]
        write_json(self.root / 'checkpoint-exit-paths.json', paths)
        self.assertTrue(all(p['exited'] for p in paths), paths)
        self.rpc(client, 'game_unbind')
        return state

    def checkpoint_flow(self, engine):
        self.components = easyrpg.COMPONENTS if engine == 'easyrpg' else gamemaker.COMPONENTS
        marker = easyrpg.character_x if engine == 'easyrpg' else gamemaker.marker
        relative = ('runtime/save/Save01.lsd' if engine == 'easyrpg' else
                    'savedata/gqk_gamemaker_probe_20261119/gameqa-slot-1.json')
        self.processes, actions = [], []
        with self.connect() as client:
            ready = self.ready(client)
            self.move(client, 'checkpoint-before-save', 180)
            if engine == 'easyrpg':
                self.checkpoint_action(client, 'save-menu', 'cancel')
                for index in range(3):
                    self.checkpoint_action(client, 'save-down-' + str(index), 'move', 'down')
                self.checkpoint_action(client, 'save-slots', 'confirm')
                self.checkpoint_action(client, 'save-commit', 'confirm')
                self.checkpoint_action(client, 'save-map', 'cancel')
            else:
                self.checkpoint_action(client, 'save-commit', 'confirm')
            image = self.checkpoint_action(client, 'save-settled', duration=300)
            saved_x = marker(image)
            origin = self.destination
            slot = origin / relative
            good = slot.read_bytes()
            backup = self.root / 'slot-1-before-corruption.bin'
            backup.write_bytes(good)
            good_digest = file_digest(backup)
            self.checkpoint_stop(client, ready)
            proof_before = (origin / 'checkpoint-origin.json').read_bytes()
            for name in ('restored', 'recovered'):
                if name == 'recovered':
                    for mode in ('missing', 'bad'):
                        if mode == 'missing':
                            slot.unlink()
                        else:
                            slot.write_bytes(b'invalid save for rejection test')
                        inspection = self.rpc(client, 'game_inspect', path=str(self.source),
                                              artifacts=self.components, checkpoint=str(origin),
                                              destination=str(self.root / ('rejected-' + mode)))
                        self.assertEqual(inspection['launch_readiness'], 'blocked', inspection)
                        self.assertEqual(inspection['blockers'][-1]['code'], 'checkpoint_not_ready')
                        self.assertFalse((self.root / ('rejected-' + mode)).exists())
                        actions.append(dict(mode=mode, blockers=inspection['blockers']))
                    slot.write_bytes(backup.read_bytes())
                    self.assertEqual(file_digest(slot), good_digest)
                restored = self.checkpoint_ready(client, origin, name)
                self.assertNotEqual(restored['session_id'], ready['session_id'])
                self.assertEqual((self.destination / relative).read_bytes(), good)
                if engine == 'easyrpg':
                    for ident, action, direction in (
                            ('return-menu', 'cancel', None), ('select-quit', 'move', 'up'),
                            ('quit-dialog', 'confirm', None), ('quit-yes', 'move', 'up'),
                            ('return-title', 'confirm', None)):
                        self.checkpoint_action(client, name + '-' + ident, action, direction)
                    self.checkpoint_action(client, name + '-title-settled', duration=300)
                    self.checkpoint_action(client, name + '-load-slots', 'confirm')
                    self.checkpoint_action(client, name + '-load-slot', 'confirm')
                else:
                    self.checkpoint_action(client, name + '-load-slot', 'cancel')
                image = self.checkpoint_action(client, name + '-loaded-settled', duration=400)
                restored_x = marker(image)
                self.assertEqual(restored_x, saved_x)
                actions.append(dict(mode=name, screenshot=str(image.relative_to(self.root)),
                                    saved_x=saved_x, restored_x=restored_x,
                                    session_id=restored['session_id'], pid=restored['pid'],
                                    worker_pid=restored['worker_pid']))
                self.checkpoint_stop(client, restored)
                self.assertEqual(slot.read_bytes(), good)
                self.assertEqual((origin / 'checkpoint-origin.json').read_bytes(), proof_before)
            write_json(self.root / 'checkpoint-storage.json', dict(engine=engine, origin=str(origin),
                       slot=relative, before_backup=str(backup), before_sha256=good_digest,
                       after_sha256=file_digest(slot), original_session_id=ready['session_id'],
                       actions=actions, restoration='仅所有自有进程退出后，从本轮备份还原槽 1，再准备新目录'))
        self.assertTrue(process_exited(client.child.pid))


class EasyRpgCheckpointManagedTests(CheckpointFlow, easyrpg.EasyRpgManagedTests):
    def test_stopped_slot_cross_session_missing_bad_and_recovery(self):
        self.checkpoint_flow('easyrpg')


class GameMakerCheckpointManagedTests(CheckpointFlow, gamemaker.GameMakerManagedTests):
    def test_stopped_slot_cross_session_missing_bad_and_recovery(self):
        self.checkpoint_flow('gamemaker')
