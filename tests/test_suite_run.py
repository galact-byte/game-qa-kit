"""套件执行测试只替代游戏启动边界，步骤使用真实桥、绑定和路线实现。"""
import copy
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock

from gameqakit import admission, route_suite, sessions
from gameqakit.game_session import Binding
from gameqakit.route_report import RouteRun
from gameqakit.sessions import write_json
from tests.test_branch_queue import LifecyclePeer
from tests.test_route_report import FileBridge
from tests import test_rgss_admission as fixtures


class RoutePeer(LifecyclePeer):
    def __init__(self, directory):
        super().__init__(directory)
        self.binding = Binding()
        self.route = self.bridge = None
        self.bad_cleanup = False

    def call(self, name, arguments):
        if name.startswith('game_') and name != 'game_bind':
            result = super().call(name, arguments)
            if name == 'game_start':
                self.bridge = FileBridge(Path(self.plan['destination']))
                self.bridge.meta['engine'] = self.bridge.state['engine'] = 'rpgmaker_vxace'
                write_json(self.bridge.root / 'connection.json', self.bridge.meta)
                self.bridge.publish()
                self.state.update(bridge_directory=str(self.bridge.root), session_id='route-session')
            elif name == 'game_stop':
                self.binding.close()
                if self.bridge:
                    self.bridge.close()
                self.stop_confirmed('cleanup_failed' if self.bad_cleanup else 'stopped')
                self.state.update(target_exited=True, release_confirmed=True, source_unchanged=True)
            return copy.deepcopy(self.state)
        self.calls.append((name, copy.deepcopy(arguments)))
        if name == 'game_bind':
            return self.binding.bind(arguments['directory'], arguments['session_id'])
        if name == 'control_status':
            return self.binding.client_for({}).status()
        if name == 'route_begin':
            self.route = RouteRun(self.binding, arguments['goal'])
            return self.route.status()
        if name == 'route_step':
            args = {k: v for k, v in arguments.items() if k not in ('confirm', 'include_image')}
            row = self.route.step(**args)
            if row.get('image'):
                row['screenshot'] = str(self.route.directory / row['image'])
            return row
        if name == 'route_finish':
            return self.route.finish(arguments['outcome'], arguments['note'])
        raise AssertionError('unexpected tool: ' + name)

    def close(self):
        if self.bridge:
            self.bridge.close()
        self.binding.close()
        return super().close()


class SuiteRunTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('gameqakit.suite_run'), '缺少套件执行器')
        self.api = importlib.import_module('gameqakit.suite_run')
        fixtures.RgssAdmissionTests.setUp(self)
        self.bridge = FileBridge(self.root / 'baseline')
        self.addCleanup(self.bridge.close)
        binding = Binding()
        binding.bind(self.bridge.root, 'route-session')
        self.addCleanup(binding.close)
        route = RouteRun(binding, '验证地图')
        route.step('map', '地图可见', 'wait', frames=1)
        route.step('confirm', '确认后画面', 'confirm', frames=1)
        route.finish('passed', '参考画面已审阅')
        cases = []
        for index in range(3):
            directory = self.root / ('case-' + str(index))
            route_suite.save_case(route.directory / 'report.json', directory, name='路线' + str(index),
                                  start='新工程初始画面', engine='rpgmaker_vxace')
            cases.append(directory)
        route_suite.save_suite(cases, self.root / 'suite', name='三路线回归')
        self.peers = []
        self.run = self.api.SuiteRun(peer_factory=self.peer)
        self.addCleanup(self.run.close)

    def peer(self, directory):
        peer = RoutePeer(directory)
        self.peers.append(peer)
        return peer

    def plan(self, name='run', baseline=None):
        return self.api.make_plan(self.root / 'suite', source=self.source, artifacts=self.artifacts,
                                  directory=self.root / name, baseline=baseline)

    def start(self, name='run', baseline=None):
        return self.run.start(self.plan(name, baseline), confirm=True)

    def advance(self, key=None):
        self.counter = getattr(self, 'counter', 0) + 1
        return self.run.advance(request_id=key or 'request-' + str(self.counter))

    def gate(self):
        for _ in range(20):
            state = self.advance()
            if state['state'] == 'awaiting_review':
                return state['pending_review']
        self.fail('未到达审图关卡')

    def review(self, gate, outcome='passed', note='已查看本轮新图，目标符合预期'):
        return self.run.review(gate['token'], outcome=outcome, note=note,
                               screenshot_sha256=gate['current']['sha256'])

    def complete(self):
        for _ in range(100):
            state = self.advance()
            if state['state'] == 'awaiting_review':
                self.review(state['pending_review'])
            elif state['state'] == 'completed':
                return state
            elif state['state'] == 'blocked':
                self.fail(str(state))
        self.fail('套件未收口')

    def test_plan_is_read_only_and_binds_definition_source_checkpoint_and_scope(self):
        plan = self.plan()
        self.assertFalse((self.root / 'run').exists())
        self.assertEqual(len(plan['batch']['branches']), 3)
        self.assertEqual(plan['batch']['max_active'], 1)
        self.assertTrue(all('只' in change for change in plan['changes'][:1]))
        self.assertIn('suite_fingerprint', plan)
        with self.assertRaises(ValueError):
            self.run.start(plan, confirm=False)
        self.assertEqual(self.peers, [])

    @unittest.skipUnless(os.name == 'nt', 'Windows 共享报告读者')
    def test_cancel_publishes_new_reports_while_shared_readers_keep_the_old_versions(self):
        self.start()
        summary = self.root / 'run' / 'summary.json'
        html = self.root / 'run' / 'report.html'
        previous = json.loads(summary.read_text(encoding='utf-8'))
        previous_html = html.read_bytes()
        with sessions.open_shared(summary) as json_reader, sessions.open_shared(html) as html_reader:
            self.run.cancel()
            self.assertEqual(json.loads(json_reader.read()), previous)
            self.assertEqual(html_reader.read(), previous_html)
            self.assertEqual(json.loads(summary.read_text(encoding='utf-8'))['state'], 'cancelled')
            self.assertNotEqual(html.read_bytes(), previous_html)

    def test_gate_requires_new_review_and_does_not_reuse_old_pass(self):
        self.start()
        gate = self.gate()
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])
        for _ in range(3):
            self.advance()
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])
        self.assertTrue(Path(gate['current']['path']).is_file())
        self.assertTrue(Path(gate['reference']['path']).is_file())
        self.assertNotIn('outcome', gate)
        with self.assertRaises(ValueError):
            self.run.review(gate['token'], outcome='passed', note='', screenshot_sha256=gate['current']['sha256'])
        self.review(gate)
        gate2 = self.gate()
        self.assertNotEqual(gate['token'], gate2['token'])

    def test_advance_and_review_retries_never_send_another_action(self):
        self.start()
        gate = self.gate()
        before = list(self.peers[0].bridge.actions)
        result = self.advance('fixed-request')
        self.assertEqual(result, self.advance('fixed-request'))
        self.assertEqual(before, self.peers[0].bridge.actions)
        self.review(gate)
        self.review(gate)
        with self.assertRaises(ValueError):
            self.review(gate, 'failed', '改变原结论')
        self.assertEqual(before, self.peers[0].bridge.actions)

    def test_three_cases_two_runs_have_independent_evidence_and_verified_cleanup(self):
        self.start()
        first = self.complete()
        self.assertEqual([row['outcome'] for row in first['cases']], ['passed'] * 3)
        self.assertTrue(all(row['cleanup_verified'] for row in first['cases']))
        first_paths = {step['current']['path'] for row in first['cases'] for step in row['steps']}
        self.run.close()
        self.run = self.api.SuiteRun(peer_factory=self.peer)
        self.addCleanup(self.run.close)
        self.start('run-2', self.root / 'run')
        second_gate = self.gate()
        self.assertEqual(second_gate['reference']['source'], 'previous_run')
        self.assertEqual(self.run.status()['state'], 'awaiting_review')
        second = self.complete()
        second_paths = {step['current']['path'] for row in second['cases'] for step in row['steps']}
        self.assertFalse(first_paths & second_paths)
        self.assertEqual(len(self.peers), 6)
        self.assertTrue(all(peer.closed for peer in self.peers))
        self.assertEqual(first['run_id'], self.api.read_report(self.root / 'run')['run_id'])

    def test_visible_change_is_saved_as_failed_without_replaying_or_inheriting_pass(self):
        from PIL import Image

        class ChangedPeer(RoutePeer):
            def call(self, name, arguments):
                if name == 'route_step':
                    self.bridge.state['frame'] = max(180, self.bridge.state['frame'])
                return super().call(name, arguments)

        self.run.close()
        self.run = self.api.SuiteRun(peer_factory=ChangedPeer)
        self.addCleanup(self.run.close)
        self.start()
        gate = self.gate()
        with Image.open(gate['current']['path']) as current, Image.open(gate['reference']['path']) as reference:
            self.assertNotEqual(current.getpixel((0, 0)), reference.getpixel((0, 0)))
        self.assertEqual(self.run.status()['state'], 'awaiting_review')
        self.review(gate, outcome='failed', note='本轮蓝色状态与参考绿色状态不同，未到达预期地图')
        state = self.complete()
        failed = state['cases'][0]
        self.assertEqual(failed['outcome'], 'failed')
        self.assertEqual(len(failed['steps']), 1)
        self.assertTrue(failed['cleanup_verified'])
        self.assertEqual(failed['steps'][0]['review']['outcome'], 'failed')
        self.assertIn('预期地图', failed['steps'][0]['review']['note'])
        report = self.api.read_report(self.root / 'run')
        self.assertEqual(report['cases'][0]['outcome'], 'failed')
        evidence = os.environ.get('GAMEQAKIT_TEST_EVIDENCE')
        if evidence:
            shutil.copytree(self.root / 'run', Path(evidence) / self._testMethodName)

    def test_unknown_action_is_never_resent_and_later_cases_are_blocked(self):
        self.start()
        # 第一关完成后令第二个动作没有回执。
        self.review(self.gate())
        self.peers[0].bridge.skip_action = True
        state = self.advance()
        self.assertEqual(state['state'], 'blocked')
        request = (self.peers[0].bridge.root / 'request.json').read_bytes()
        for _ in range(3):
            self.advance()
        self.assertEqual(request, (self.peers[0].bridge.root / 'request.json').read_bytes())
        self.assertEqual(len(self.peers), 1)
        self.assertEqual(state['cases'][0]['outcome'], 'unverified')

    def test_tampered_current_image_blocks_review_and_followup_input(self):
        self.start()
        gate = self.gate()
        Path(gate['current']['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '摘要|证据'):
            self.review(gate)
        self.assertEqual(self.run.status()['state'], 'blocked')
        self.advance()
        self.assertEqual(len(self.peers), 1)

    def test_changed_target_during_review_blocks_without_next_input(self):
        self.start()
        gate = self.gate()
        self.peers[0].bridge.meta['session_id'] = 'other-session'
        write_json(self.peers[0].bridge.root / 'connection.json', self.peers[0].bridge.meta)
        with self.assertRaises((ValueError, RuntimeError)):
            self.review(gate)
        self.assertEqual(self.run.status()['state'], 'blocked')
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])

    def test_cleanup_failure_stops_before_second_case(self):
        self.start()
        self.review(self.gate())
        self.peers[0].bad_cleanup = True
        self.review(self.gate())
        state = self.advance()
        self.assertEqual(state['state'], 'blocked')
        self.assertEqual(len(self.peers), 1)
        self.assertFalse(state['cases'][0]['cleanup_verified'])

    def test_cancel_at_review_never_continues_or_resumes_from_disk(self):
        self.start()
        self.gate()
        self.run.cancel()
        for _ in range(3):
            self.advance()
        self.assertEqual(self.run.status()['state'], 'cancelled')
        self.assertEqual(len(self.peers), 1)
        recorded = self.api.read_report(self.root / 'run')
        self.assertFalse(recorded['can_control'])
        self.assertTrue(all(row['outcome'] != 'passed' for row in recorded['cases']))

    def test_changed_definition_or_source_after_inspect_does_not_start(self):
        plan = self.plan()
        (self.source / 'Game.ini').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.run.start(plan, confirm=True)
        self.assertEqual(self.peers, [])
        self.assertFalse((self.root / 'run').exists())

    def test_report_is_offline_portable_escaped_and_keeps_both_images(self):
        self.start()
        self.complete()
        html = (self.root / 'run' / 'report.html').read_text(encoding='utf-8')
        self.assertIn('本轮新图', html)
        self.assertIn('历史对照', html)
        self.assertIn('data:image/png;base64,', html)
        self.assertNotIn('<script', html)
        self.assertNotIn(str(self.root), html)
        from gameqakit.suite_report import render
        data = self.run.status()
        data['name'] = '<script>unsafe</script>'
        escaped = render(data, self.root / 'run')
        self.assertIn('&lt;script&gt;unsafe&lt;/script&gt;', escaped)
        moved = self.root / 'moved'
        shutil.copytree(self.root / 'run', moved)
        self.assertTrue(self.api.read_report(moved)['cases'][0]['cleanup_verified'])
        from gameqakit.suite_run import _check_report_images
        _check_report_images(self.api.read_report(moved), moved)

    def test_large_project_report_can_be_read_and_used_as_baseline_without_relaxing_control_limit(self):
        cases = [self.root / ('case-' + str(index)) for index in range(3)]
        for index in range(3, 6):
            case = self.root / ('case-' + str(index))
            route_suite.save_case(next((self.bridge.root.parent / 'route-reports').glob('*/report.json')), case,
                                  name='路线' + str(index), start='新工程初始画面', engine='rpgmaker_vxace')
            cases.append(case)
        suite = self.root / 'six-suite'
        route_suite.save_suite(cases, suite, name='六路线回归')
        plan = self.api.make_plan(suite, source=self.source, artifacts=self.artifacts,
                                  directory=self.root / 'run')
        self.run.start(plan, confirm=True)
        for _ in range(100):
            state = self.advance()
            if state['state'] == 'awaiting_review':
                gate = state['pending_review']
                self.run.review(gate['token'], outcome='passed', note='已核验图' * 1000,
                                screenshot_sha256=gate['current']['sha256'])
            elif state['state'] == 'completed':
                break
            elif state['state'] == 'blocked':
                self.fail(str(state))
        else:
            self.fail('套件未收口')
        summary = self.root / 'run' / 'summary.json'
        self.assertGreater(summary.stat().st_size, 131072)
        recorded = self.api.read_report(self.root / 'run')
        self.assertEqual(recorded['state'], 'completed')
        self.assertTrue(all(row['cleanup_verified'] and row['outcome'] == 'passed'
                            for row in recorded['cases']))
        self.assertFalse(recorded['can_control'])
        self.api.make_plan(suite, source=self.source, artifacts=self.artifacts,
                           directory=self.root / 'next-batch', baseline=self.root / 'run')
        with self.assertRaisesRegex(ValueError, '128 KiB'):
            sessions.read_json(summary)

    def test_offline_tampered_evidence_does_not_keep_pass(self):
        self.start()
        state = self.complete()
        Path(state['cases'][0]['steps'][0]['current']['path']).write_bytes(b'changed')
        data = self.api.read_report(self.root / 'run')
        self.assertEqual(data['cases'][0]['outcome'], 'unverified')
        self.assertIn('evidence_error', data['cases'][0])
        with self.assertRaises(ValueError):
            self.plan('after-tamper', baseline=self.root / 'run')

    def test_missing_snapshot_in_offline_summary_cannot_keep_pass_or_be_baseline(self):
        self.start()
        state = self.complete()
        del state['cases'][0]['steps'][0]['current']
        write_json(self.root / 'run' / 'summary.json', state)
        recorded = self.api.read_report(self.root / 'run')
        self.assertEqual(recorded['cases'][0]['outcome'], 'unverified')
        with self.assertRaises(ValueError):
            self.plan('after-missing', baseline=self.root / 'run')

    def test_close_still_releases_owner_when_report_disk_is_unwritable(self):
        self.start()
        self.gate()
        with mock.patch('gameqakit.suite_run.write_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.run.close()
        self.assertTrue(self.peers[0].closed)
        self.assertFalse(self.run.status()['live'])
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])

    def test_report_write_failure_stops_without_another_input(self):
        self.start()
        gate = self.gate()
        with mock.patch('gameqakit.suite_run.write_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.review(gate)
        self.assertEqual(self.run.status()['state'], 'blocked')
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])
        self.advance()
        self.assertEqual(len(self.peers), 1)

    def test_missing_positive_original_check_blocks_new_case(self):
        self.start()
        self.review(self.gate())
        gate = self.gate()
        original_call = self.peers[0].call
        def missing_check(name, arguments):
            value = original_call(name, arguments)
            if name == 'game_status':
                value.pop('source_unchanged', None)
                value.pop('original_unchanged', None)
            return value
        self.peers[0].call = missing_check
        self.review(gate)
        self.assertEqual(self.advance()['state'], 'blocked')
        self.assertEqual(len(self.peers), 1)

    def test_all_actions_preflight_against_actual_bridge_before_first_step(self):
        self.start()
        self.advance()
        self.advance()
        peer = self.peers[0]
        peer.bridge.state['capabilities'] = ['confirm']
        peer.bridge.publish()
        state = self.advance()
        self.assertEqual(state['state'], 'blocked')
        self.assertEqual(peer.bridge.actions, [])

    def test_interrupted_report_is_not_a_live_creator_or_a_pass(self):
        self.start()
        self.gate()
        recorded = self.api.read_report(self.root / 'run')
        self.assertEqual(recorded['state'], 'interrupted_unverified')
        self.assertFalse(recorded['can_control'])
        self.assertFalse(recorded['live'])


if __name__ == '__main__':
    unittest.main()
