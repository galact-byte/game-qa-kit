"""登记的自写 Emuera 工程：三条路线两批复测；所有输入限独立副本。"""
import base64
import hashlib
import json
import os
from pathlib import Path
import time
import unittest

from PIL import Image

from gameqakit import admission, route_suite
from gameqakit.win32 import _pid_path
from tests.native_input_mcp import mcp
from tests import test_emuera_managed as fixture
from tests.test_emuera_bridge import COMPONENTS


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Emuera runtime')
class SuiteEmueraTests(unittest.TestCase):
    setUp = fixture.EmueraManagedTests.setUp
    ready = fixture.EmueraManagedTests.ready
    wait_state = fixture.EmueraManagedTests.wait_state

    def rpc(self, client, tool, **arguments):
        client.send('tools/call', {'name': tool, 'arguments': arguments})
        response = client.responses.get(timeout=10)
        client.records[-1]['response'] = response
        self.assertEqual(response['id'], client.number)
        self.assertNotIn('error', response)
        return json.loads(response['result']['content'][0]['text'])

    def call(self, client, tool, **arguments):
        result = self.rpc(client, tool, **arguments)
        response = client.records[-1]['response']
        images = []
        for row in response.get('result', {}).get('content', []):
            if row.get('type') == 'image':
                raw = base64.b64decode(row.pop('data'), validate=True)
                row.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                images.append(row)
        return result, images

    def prepare(self, client, checkpoint=None):
        result = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=COMPONENTS,
                          destination=str(self.destination),
                          **({'checkpoint': str(checkpoint)} if checkpoint is not None else {}))
        self.rpc(client, 'game_prepare', plan=result['plan'], request_id='prepare-' + self.destination.name, confirm=True)
        self.wait_state(client, 'prepared')
        return result['plan']

    def start(self, client, plan):
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id='start-' + self.destination.name, confirm=True)

    def connect_at(self, directory):
        directory.mkdir(parents=True, exist_ok=False)
        portable = os.environ.get('GAMEQAKIT_TEST_PORTABLE_MCP')
        return mcp(directory, Path(COMPONENTS) / 'Emuera.exe', command=[portable] if portable else None)

    def steps(self, count):
        definitions = [
            ('enter', '确认开始', 'confirm', None, (64, 220, 128)),
            ('release', '确认松键', 'confirm', None, (255, 180, 64)),
            ('menu', '进入数字菜单', 'confirm', None, None),
            ('number', '提交数字 7', 'submit', '7', (220, 64, 200)),
            ('name', '提交中文名称', 'submit', '凯伊测试', (64, 180, 255)),
        ]
        return definitions[:count]

    def check_picture(self, path, color):
        with Image.open(path) as picture:
            self.assertGreaterEqual(picture.width, 640)
            self.assertGreaterEqual(picture.height, 400)
            if color is not None:
                self.assertGreater(sum(all(abs(channel - target) <= 12 for channel, target in zip(pixel, color))
                                       for pixel in picture.convert('RGB').getdata()), 100)

    def test_three_routes_repeat_two_batches_with_fresh_review_and_verified_cleanup(self):
        original_root = self.root
        original_script = admission.file_digest(self.script)
        cases = []
        expected_steps = {}
        # 每个参考路线也在全新副本执行，按实际颜色断言后留图，不能用伪造记录组套。
        for index, length in enumerate((1, 4, 5)):
            self.destination = original_root / ('r' + str(index))
            self.bridge = self.destination / 'bridge'
            with self.connect_at(original_root / ('reference-client-' + str(index))) as client:
                ready = self.ready(client)
                self.call(client, 'route_begin', goal='自写菜单参考路线 ' + str(index), confirm=True)
                for step_id, title, action, text, color in self.steps(length):
                    args = dict(step_id=step_id, label=title, action=action, duration_ms=70, confirm=True)
                    if text is not None:
                        args['text'] = text
                    step, _ = self.call(client, 'route_step', **args)
                    self.assertEqual(step['state'], 'done', step)
                    self.check_picture(step['screenshot'], color)
                self.call(client, 'game_stop', directory=str(self.destination), request_id='stop-' + str(index), confirm=True)
                ended = self.wait_state(client, 'stopped')
                self.assertTrue(ended['target_exited'] and ended['release_confirmed'] and ended['source_unchanged'])
                route, _ = self.call(client, 'route_finish', outcome='passed', note='自写工程的具名阶段与彩色输出断言通过；原图保留供审阅', confirm=True)
                case_path = original_root / ('case-' + str(index))
                case, _ = self.call(client, 'suite_case_save', report=str(Path(route['report_directory']) / 'report.json'),
                                    directory=str(case_path), name=['确认开始', '数字菜单', '中文名称'][index],
                                    start='自写工程 PHASE 0，全新启动', engine='emuera', confirm=True)
                expected_steps[case['case_id']] = self.steps(length)
                cases.append(case_path)
            self.assertFalse(_pid_path(ready['pid']))
        suite_path = original_root / 'suite'
        route_suite.save_suite(cases, suite_path, name='自写菜单三路线回归')
        previous = None
        all_paths, all_sessions = set(), set()
        for batch in range(2):
            output = original_root / ('batch-' + str(batch))
            with self.connect_at(original_root / ('batch-client-' + str(batch))) as client:
                args = dict(suite=str(suite_path), source=str(self.source), artifacts=COMPONENTS, directory=str(output))
                if previous:
                    args['baseline'] = str(previous)
                plan, _ = self.call(client, 'suite_inspect', **args)
                self.assertFalse(output.exists())
                self.call(client, 'suite_start', plan=plan, confirm=True)
                deadline = time.monotonic() + 240
                counter = reviews = 0
                while time.monotonic() < deadline:
                    state, images = self.call(client, 'suite_advance', request_id='advance-' + str(counter), confirm=True)
                    counter += 1
                    self.assertNotIn(state['state'], ('blocked', 'cancelled'), state)
                    if state['state'] == 'awaiting_review':
                        gate = state['pending_review']
                        self.assertEqual(len(images), 2)
                        self.assertEqual(images[0]['sha256'], gate['current']['sha256'])
                        self.assertEqual(images[1]['sha256'], gate['reference']['sha256'])
                        self.assertEqual(gate['reference']['source'], 'previous_run' if batch else 'confirmed_case')
                        row = next(item for item in expected_steps[gate['case_id']] if item[0] == gate['step_id'])
                        self.check_picture(gate['current']['path'], row[-1])
                        before, _ = self.call(client, 'suite_status')
                        self.assertEqual(before['state'], 'awaiting_review')
                        self.call(client, 'suite_review', token=gate['token'], outcome='passed',
                                  note='本轮彩色阶段断言及图片摘要通过；未沿用历史通过结论',
                                  screenshot_sha256=gate['current']['sha256'], confirm=True)
                        reviews += 1
                    elif state['state'] == 'completed':
                        break
                    time.sleep(.02)
                self.assertEqual(state['state'], 'completed', state)
                self.assertTrue(state['settled'])
                self.assertEqual(reviews, 10)
                self.assertEqual([row['outcome'] for row in state['cases']], ['passed'] * 3)
                self.assertTrue(all(row['cleanup_verified'] for row in state['cases']))
                paths = {step['current']['path'] for row in state['cases'] for step in row['steps']}
                sessions = {row['lifecycle']['session']['session_id'] for row in state['cases']}
                self.assertFalse(paths & all_paths)
                self.assertFalse(sessions & all_sessions)
                all_paths.update(paths)
                all_sessions.update(sessions)
                for row in state['cases']:
                    self.assertFalse(_pid_path(row['lifecycle']['session']['pid']))
                previous = output
        self.assertEqual(len(all_paths), 20)
        self.assertEqual(len(all_sessions), 6)
        self.assertEqual(admission.file_digest(self.script), original_script)


if __name__ == '__main__':
    unittest.main()
