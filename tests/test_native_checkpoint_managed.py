"""固定三探针的真实受管 MCP：停机单档复制、原生读回和失败生命周期。"""
import base64
import hashlib
import json
import os
from pathlib import Path
import time
import unittest

from PIL import Image

from gameqakit.admission import file_digest
from gameqakit.native_checkpoint import SLOTS
from gameqakit.sessions import read_json, write_json
from tests.native_input_mcp import mcp, process_exited, until

COMPONENTS = os.environ.get('GAMEQAKIT_TEST_NATIVE_MANAGED')
EVIDENCE = os.environ.get('GAMEQAKIT_TEST_EVIDENCE')


class NativeCheckpointFlow:
    def setUp(self):
        case = {'test_stopped_save_cross_session_missing_bad_and_recovery': 'restore',
                'test_prepared_save_change_rejected_before_launch': 'changed-save',
                'test_controller_exit_reaps_owned_processes_without_checkpoint': 'owner-exit'}[self._testMethodName]
        self.root = Path(EVIDENCE) / (self.component + '-' + case)
        self.root.mkdir(parents=True, exist_ok=False)
        component = Path(COMPONENTS) / self.component
        self.source, self.artifacts = component / 'source', component / 'artifacts'
        self.destination = self.root / 'original'
        self.identities = []
        frozen = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        self.command = [frozen] if frozen else None

    def connect(self):
        return mcp(self.root, Path(os.sys.executable), command=self.command)

    def rpc(self, client, name, **arguments):
        client.send('tools/call', {'name': name, 'arguments': arguments})
        response = client.responses.get(timeout=8)
        self.assertEqual(response['id'], client.number)
        for item in response.get('result', {}).get('content', []):
            if item.get('type') == 'image':
                data = base64.b64decode(item.pop('data'), validate=True)
                item.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        client.records[-1]['response'] = response
        client.records[-1]['received_at'] = time.time()
        self.assertNotIn('error', response, response)
        return json.loads(response['result']['content'][0]['text'])

    def state(self, client, expected):
        def poll():
            state = self.rpc(client, 'game_status', directory=str(self.destination))
            terminal = state['state'] in ('stopped', 'failed', 'cleanup_failed')
            if terminal:
                self.assertEqual(state['state'], expected, state)
            if state['state'] == expected and (not terminal or not state['worker_alive']):
                return state
        return until(poll, seconds=30)

    def inspect(self, client, origin=None):
        return self.rpc(client, 'game_inspect', path=str(self.source), artifacts=str(self.artifacts),
                        destination=str(self.destination), **({'checkpoint': str(origin)} if origin else {}))

    def prepare(self, client, origin=None):
        inspected = self.inspect(client, origin)
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id='prepare-' + self.destination.name, confirm=True)
        self.state(client, 'prepared')
        return plan

    def start(self, client, plan):
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id='start-' + self.destination.name, confirm=True)

    def ready(self, client, origin=None):
        self.start(client, self.prepare(client, origin))
        ready = self.state(client, 'ready_paused')
        self.assertEqual((ready['paused'], ready['held']), (True, []))
        self.assertEqual(ready['engine'], self.engine)
        self.assertEqual(file_digest(ready['screenshot']), ready['screenshot_sha256'])
        self.identities.extend([ready['pid'], ready['worker_pid']])
        self.bridge = self.destination / 'bridge'
        self.rpc(client, 'game_bind', directory=str(self.bridge), session_id=ready['session_id'], confirm=True)
        self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resume', confirm=True)
        return ready

    def action(self, client, ident, kind='move', direction='right', frames=6):
        if self.engine == 'godot' and kind in ('save', 'load'):
            options = dict(action='move', direction='up' if kind == 'save' else 'down', frames=2)
        elif kind in ('save', 'load'):
            options = dict(action='confirm' if kind == 'save' else 'cancel', frames=2)
        else:
            options = dict(action=kind, direction=direction, frames=frames)
        result = self.rpc(client, 'control_action', directory=str(self.bridge), command_id=ident,
                          confirm=True, include_image=True, **options)
        self.assertTrue(result['consumed'], result)
        self.assertEqual(file_digest(result['screenshot']), result['screenshot_sha256'])
        self.assertEqual(read_json(self.bridge / 'status.json')['held'], [])
        self.assertTrue(any(item.get('type') == 'image' and item['sha256'] == result['screenshot_sha256']
                            for item in client.records[-1]['response']['result']['content']), result)
        return result

    def position(self, receipt):
        with Image.open(receipt['screenshot']) as image:
            rgb = image.convert('RGB')
            if self.engine == 'unity_mono':
                from tests.unity_smoke import actor
                return actor(receipt)
            y, color = (105, (255, 128, 32)) if self.engine == 'godot' else (245, (0, 100, 200))
            points = [x for x in range(rgb.width) if rgb.getpixel((x, y)) == color]
            self.assertTrue(points, receipt)
            return min(points)

    def stop(self, client):
        self.rpc(client, 'game_stop', directory=str(self.destination),
                 request_id='stop-' + self.destination.name, confirm=True)
        state = self.state(client, 'stopped')
        for key in ('release_confirmed', 'target_exited', 'source_unchanged',
                    'runtime_source_unchanged', 'artifact_unchanged', 'checkpoint_available'):
            self.assertIs(state.get(key), True, state)
        self.rpc(client, 'game_unbind')
        return state

    def reaped(self, client):
        self.identities.append(client.child.pid)
        until(lambda: all(process_exited(pid) for pid in self.identities), seconds=30)
        write_json(self.root / 'exit-checks.json', [dict(pid=pid, exited=process_exited(pid))
                                                   for pid in self.identities])

    def test_stopped_save_cross_session_missing_bad_and_recovery(self):
        with self.connect() as client:
            ready = self.ready(client)
            self.action(client, 'move-before-save')
            saved_position = self.position(self.action(client, 'save', 'save'))
            origin = self.destination
            slot = origin / SLOTS[self.engine]
            good = slot.read_bytes()
            backup = self.root / 'slot-before-corruption.bin'
            backup.write_bytes(good)
            self.stop(client)
            origin_records = {p: (origin / p).read_bytes() for p in
                              ('checkpoint-origin.json', 'session.json', 'cleanup.json', 'bridge/connection.json')}
            flows = []
            for name in ('restored', 'recovered'):
                if name == 'recovered':
                    for mode in ('missing', 'bad', 'extra', 'identity'):
                        self.destination = self.root / ('rejected-' + mode)
                        if mode == 'missing':
                            slot.unlink()
                        elif mode == 'bad':
                            slot.write_bytes(b'invalid save')
                        elif mode == 'extra':
                            slot.write_bytes(good)
                            (slot.parent / 'unregistered-slot.json').write_bytes(b'{}')
                        else:
                            (slot.parent / 'unregistered-slot.json').unlink()
                            connection = read_json(origin / 'bridge/connection.json')
                            connection['pid'] = 1
                            write_json(origin / 'bridge/connection.json', connection)
                        blocked = self.inspect(client, origin)
                        self.assertEqual(blocked['launch_readiness'], 'blocked', blocked)
                        self.assertIn('checkpoint_not_ready', [row['code'] for row in blocked['blockers']])
                        self.assertFalse(self.destination.exists())
                        flows.append(dict(mode=mode, blockers=blocked['blockers']))
                    (origin / 'bridge/connection.json').write_bytes(origin_records['bridge/connection.json'])
                    slot.write_bytes(backup.read_bytes())
                self.destination = self.root / name
                restored = self.ready(client, origin)
                self.assertNotEqual(restored['session_id'], ready['session_id'])
                self.assertEqual((self.destination / SLOTS[self.engine]).read_bytes(), good)
                self.assertFalse((self.bridge / 'results/save.json').exists())
                loaded_position = self.position(self.action(client, name + '-load', 'load'))
                self.assertEqual(loaded_position, saved_position)
                continued = self.position(self.action(client, name + '-continue'))
                self.assertNotEqual(continued, saved_position)
                self.action(client, name + '-resave', 'save')
                self.stop(client)
                self.assertEqual(slot.read_bytes(), good)
                self.assertEqual({p: (origin / p).read_bytes() for p in origin_records}, origin_records)
                flows.append(dict(mode=name, session_id=restored['session_id'], saved_position=saved_position,
                                  loaded_position=loaded_position, continued_position=continued))
            write_json(self.root / 'storage-checks.json', dict(engine=self.engine, original_session=ready['session_id'],
                       save=str(slot), backup=str(backup), sha256=file_digest(slot), flows=flows))
        self.reaped(client)

    def test_prepared_save_change_rejected_before_launch(self):
        with self.connect() as client:
            self.ready(client)
            self.action(client, 'move-before-save')
            self.action(client, 'save', 'save')
            origin = self.destination
            self.stop(client)
            self.destination = self.root / 'changed-copy'
            plan = self.prepare(client, origin)
            (self.destination / SLOTS[self.engine]).write_bytes(b'invalid prepared save')
            self.start(client, plan)
            failed = self.state(client, 'failed')
            self.assertIn('invalid_checkpoint_save', failed['error'])
            self.assertNotIn('pid', failed)
            self.assertFalse((self.destination / 'bridge/connection.json').exists())
            self.assertFalse((self.destination / 'checkpoint-origin.json').exists())
            self.identities.append(failed['worker_pid'])
            self.destination = self.root / 'changed-origin'
            plan = self.prepare(client, origin)
            slot = origin / SLOTS[self.engine]
            good = slot.read_bytes()
            backup = self.root / 'origin-before-change.bin'
            backup.write_bytes(good)
            try:
                slot.write_bytes(b'invalid origin save')
                self.start(client, plan)
                failed = self.state(client, 'failed')
                self.assertIn('invalid_checkpoint_save', failed['error'])
                self.assertNotIn('pid', failed)
                self.assertFalse((self.destination / 'bridge/connection.json').exists())
                self.assertFalse((self.destination / 'checkpoint-origin.json').exists())
                self.identities.append(failed['worker_pid'])
            finally:
                slot.write_bytes(backup.read_bytes())
            write_json(self.root / 'change-checks.json', dict(origin=str(slot), backup=str(backup),
                       restored=file_digest(slot) == hashlib.sha256(good).hexdigest(),
                       rejected=['prepared-copy', 'origin-after-prepare']))
        self.reaped(client)

    def test_controller_exit_reaps_owned_processes_without_checkpoint(self):
        with self.connect() as client:
            self.ready(client)
            self.action(client, 'move-before-save')
            self.action(client, 'save', 'save')
            client.child.kill()
            client.child.wait(3)
            until(lambda: all(process_exited(pid) for pid in self.identities), seconds=30)
            self.assertFalse((self.destination / 'checkpoint-origin.json').exists())
        self.reaped(client)


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需 Windows、三探针组件与独立证据目录')
class GodotNativeCheckpointManagedTests(NativeCheckpointFlow, unittest.TestCase):
    component, engine = 'godot', 'godot'


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需 Windows、三探针组件与独立证据目录')
class HspNativeCheckpointManagedTests(NativeCheckpointFlow, unittest.TestCase):
    component, engine = 'hsp', 'hsp3'


@unittest.skipUnless(os.name == 'nt' and COMPONENTS and EVIDENCE, '需 Windows、三探针组件与独立证据目录')
class UnityNativeCheckpointManagedTests(NativeCheckpointFlow, unittest.TestCase):
    component, engine = 'unity', 'unity_mono'
