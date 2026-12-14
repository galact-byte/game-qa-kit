"""固定自写原生存读档场景，经真实 stdio MCP 绑定及动作验证。"""
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import test_godot_storage as godot
from tests import test_hsp_storage as hsp
from tests import test_unity_storage as unity
from tests.native_input_mcp import Mcp, process_exited


class HspObservationReadTests(unittest.TestCase):
    def case(self):
        case = hsp.HspStorageTests('test_normal_input_restores_position_and_overwrites_save')
        case.app = Path('unused-probe')
        case.host = Mock()
        case.host.alive.return_value = True
        return case

    def test_partial_json_is_read_again_within_existing_wait(self):
        partial = json.JSONDecodeError('Incomplete JSON', '{', 1)
        with patch.object(hsp, 'read_json', side_effect=[partial, {'x': 52}]) as reader, \
                patch.object(hsp.time, 'sleep'):
            self.assertEqual(self.case().observed(), {'x': 52})
        self.assertEqual(reader.call_count, 2)

    def test_permanently_invalid_json_still_exhausts_three_second_wait(self):
        partial = json.JSONDecodeError('Incomplete JSON', '{', 1)
        with patch.object(hsp, 'read_json', side_effect=partial), \
                patch.object(hsp.time, 'monotonic', side_effect=[0, 0, 3.01]), \
                patch.object(hsp.time, 'sleep'), \
                self.assertRaisesRegex(AssertionError, 'did not reach'):
            self.case().observed()

    def test_file_permission_errors_are_not_hidden(self):
        with patch.object(hsp, 'read_json', side_effect=PermissionError('Access denied')), \
                self.assertRaises(PermissionError):
            self.case().observed()


class StorageMcpClient:
    """复用原生场景断言，所有待测动作均通过真实 MCP 进程执行。"""
    def __init__(self, case, directory, executable):
        self.case = case
        self.directory = directory
        output = case.root / ('mcp-' + directory.name)
        output.mkdir()
        frozen = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        self.rpc = Mcp(output, Path(executable), command=[frozen] if frozen else None)
        case.addCleanup(self.close)
        bound = self.rpc.call('game_bind', directory=str(directory),
                              session_id=case.native_client.status()['session_id'], confirm=True)
        case.assertEqual((bound['bound'], bound['can_control'], bound['can_stop']), (True, True, False))
        case.assertEqual(bound['pid'], case.host.pid)
        self.closed = False

    def status(self):
        return self.rpc.call('control_status', directory=str(self.directory))

    def resume(self, *, command_id):
        return self.rpc.call('control_resume', directory=str(self.directory),
                             command_id=command_id, confirm=True)

    def pause(self):
        return self.rpc.call('control_pause', directory=str(self.directory))

    def action(self, action, *, command_id, **options):
        receipt = self.rpc.call('control_action', directory=str(self.directory), action=action,
                                command_id=command_id, confirm=True, include_image=True, **options)
        saved = self.rpc.call('control_result', directory=str(self.directory), command_id=command_id,
                              include_image=True)
        self.case.assertEqual(saved['id'], receipt['id'])
        self.case.assertEqual(saved['screenshot_sha256'], receipt['screenshot_sha256'])
        screenshot = Path(saved['screenshot'])
        self.case.assertTrue(screenshot.resolve().is_relative_to(self.directory.resolve()))
        self.case.assertEqual(hashlib.sha256(screenshot.read_bytes()).hexdigest(), receipt['screenshot_sha256'])
        images = [part for part in self.rpc.records[-1]['response']['result']['content'] if part['type'] == 'image']
        self.case.assertEqual(len(images), 1)
        self.case.assertEqual(images[0]['sha256'], receipt['screenshot_sha256'])
        return receipt

    def close(self):
        if getattr(self, 'closed', False):
            return
        self.rpc.close()
        self.case.assertTrue(process_exited(self.rpc.child.pid))
        self.closed = True


class StorageMcpFlow:
    def start(self, *args, **kwargs):
        # 场景启动与原生存档位置仍沿用已有独立桥夹具；不经过受管准入或导入。
        ready = super().start(*args, **kwargs)
        self.native_client = self.client
        self.client = StorageMcpClient(self, self.directory,
                                       getattr(self, 'executable', None) or self.exe)
        self.client.pause()
        self.until(lambda: self.native_client.status().get('paused') is True
                   and self.native_client.status().get('held') == [])
        self.client.resume(command_id='mcp-resume-' + self.directory.name)
        self.mcp_clients = [*getattr(self, 'mcp_clients', []), self.client]
        return ready

    def finish(self, *args, **kwargs):
        super().finish(*args, **kwargs)
        records = []
        for client in self.mcp_clients:
            client.close()
            records.append(dict(pid=client.rpc.child.pid, command=client.rpc.child.args,
                                exited=True, requests=len(client.rpc.records)))
        (self.root / 'mcp-storage-checks.json').write_text(json.dumps(records, indent=2), encoding='utf-8')


class GodotStorageMcpTests(StorageMcpFlow, godot.GodotStorageTests):
    pass


class HspStorageMcpTests(StorageMcpFlow, hsp.HspStorageTests):
    pass


class UnityStorageMcpTests(StorageMcpFlow, unity.UnityStorageTests):
    pass
