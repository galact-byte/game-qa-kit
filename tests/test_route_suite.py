"""可复用用例与回归套件的真实文件、关卡和故障边界。"""
import copy
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from gameqakit import admission
from gameqakit.sessions import read_json, write_json
from gameqakit.route_report import RouteRun
from tests.test_route_report import FileBridge
from gameqakit.game_session import Binding


class SuiteLibraryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('gameqakit.route_suite'), '缺少可复用路线套件实现')
        self.api = importlib.import_module('gameqakit.route_suite')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bridge = FileBridge(self.root / 'source-run')
        self.addCleanup(self.bridge.close)
        self.binding = Binding()
        self.binding.bind(self.bridge.root, 'route-session')
        self.addCleanup(self.binding.close)
        self.route = RouteRun(self.binding, '检查地图与菜单')
        self.route.step('map', '地图起点', 'wait', frames=1)
        self.route.step('menu', '打开菜单', 'confirm', frames=1)
        self.route.finish('passed', '已看图，地图与菜单符合预期')

    def save_case(self, name='地图和菜单'):
        return self.api.save_case(self.route.directory / 'report.json', self.root / name,
                                  name=name, start='全新自写场景，从标题开始', engine='rpgmaker_mv')

    def test_saved_case_has_no_old_control_identity_and_requires_fresh_review(self):
        case = self.save_case()
        text = json.dumps(case, ensure_ascii=False)
        for key in ('pid', 'exe_path', 'session_id', 'command_id', 'passed', 'cleanup_verified'):
            self.assertNotIn('"' + key + '"', text)
        self.assertEqual(case['steps'][0]['step_id'], 'map')
        self.assertTrue(all(step['check'] for step in case['steps']))
        self.assertEqual(case['steps'][0]['options'], {'frames': 1})
        self.assertEqual(case['engine'], 'rpgmaker_mv')
        self.assertTrue((self.root / '地图和菜单' / case['steps'][0]['reference']['image']).is_file())
        with self.assertRaises((ValueError, FileExistsError)):
            self.save_case()

    def test_long_route_case_and_suite_are_not_limited_as_control_messages(self):
        data = self.route.status()
        original = data['steps'][0]
        data['steps'] = []
        for index in range(256):
            row = copy.deepcopy(original)
            row['step_id'] = f'step-{index:04d}'
            row['request']['label'] = '检查目标' * 50
            data['steps'].append(row)
        report = self.route.directory / 'report.json'
        write_json(report, data)
        self.assertGreater(report.stat().st_size, 131072)
        case = self.save_case()
        case_root = self.root / '地图和菜单'
        self.assertGreater((case_root / 'case.json').stat().st_size, 131072)
        self.assertEqual(len(self.api.read_case(case_root)['steps']), 256)
        suite_root = self.root / 'long-suite'
        suite = self.api.save_suite([case_root], suite_root, name='长路线回归')
        self.assertGreater((suite_root / 'suite.json').stat().st_size, 131072)
        self.assertEqual(self.api.load_suite(suite_root), suite)
        self.assertEqual(suite['cases'][0]['case_id'], case['case_id'])
        with self.assertRaisesRegex(ValueError, '128 KiB'):
            read_json(report)
        data['steps'][0]['screenshot_sha256'] = '0' * 64
        write_json(report, data)
        with self.assertRaisesRegex(ValueError, '摘要|证据'):
            self.api.save_case(report, self.root / 'tampered-long', name='长路线',
                               start='测试起点', engine='rpgmaker_mv')
        self.assertFalse((self.root / 'tampered-long').exists())

    def test_unreviewed_route_cannot_be_saved_as_a_confirmed_case(self):
        data = self.route.status()
        data['outcome'] = 'unverified'
        write_json(self.route.directory / 'report.json', data)
        with self.assertRaisesRegex(ValueError, '复核|通过'):
            self.save_case()
        self.assertFalse((self.root / '地图和菜单').exists())

    def test_changed_source_image_is_rejected_without_export(self):
        (self.route.directory / self.route.data['steps'][0]['image']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '摘要|证据'):
            self.save_case()
        self.assertFalse((self.root / '地图和菜单').exists())

    def test_reference_root_alias_resolves_before_containment_check(self):
        row = self.route.data['steps'][0]
        reference = dict(image=row['image'], sha256=row['screenshot_sha256'])
        alias = self.route.directory / 'images' / '..'
        image = self.api.verified_image(alias, reference)
        self.assertEqual(image, (self.route.directory / row['image']).resolve())
        self.assertEqual(self.api.path(alias), self.route.directory.resolve())
        with self.assertRaises(ValueError):
            self.api.verified_image(alias, dict(reference, image='../outside.png'))

    def test_suite_snapshots_definitions_and_survives_source_library_move(self):
        self.save_case()
        suite = self.api.save_suite([self.root / '地图和菜单'], self.root / 'suite', name='日常回归')
        self.assertEqual(len(suite['cases']), 1)
        self.assertEqual(self.api.load_suite(self.root / 'suite'), suite)
        (self.root / '地图和菜单' / 'case.json').unlink()
        self.assertEqual(self.api.load_suite(self.root / 'suite'), suite)
        self.assertNotIn(str(self.root), json.dumps(suite))

    def test_tampered_definition_or_reference_is_rejected(self):
        self.save_case()
        self.api.save_suite([self.root / '地图和菜单'], self.root / 'suite', name='日常回归')
        data = read_json(self.root / 'suite' / 'suite.json')
        data['cases'][0]['steps'][0]['options']['frames'] = 120
        write_json(self.root / 'suite' / 'suite.json', data)
        with self.assertRaisesRegex(ValueError, '摘要'):
            self.api.load_suite(self.root / 'suite')

    def test_path_escape_and_extra_action_fields_rejected_even_with_new_digest(self):
        self.save_case()
        suite = self.api.save_suite([self.root / '地图和菜单'], self.root / 'suite', name='日常回归')
        for change in ('image', 'action'):
            value = copy.deepcopy(suite)
            step = value['cases'][0]['steps'][0]
            if change == 'image':
                step['reference']['image'] = '../outside.png'
            else:
                step['options']['command_id'] = 'old-command'
            value['fingerprint'] = admission.fingerprint({k: v for k, v in value.items() if k != 'fingerprint'})
            write_json(self.root / 'suite' / 'suite.json', value)
            with self.assertRaises(ValueError):
                self.api.load_suite(self.root / 'suite')

    def test_duplicate_cases_and_empty_suite_are_rejected(self):
        self.save_case()
        for cases in ([], [self.root / '地图和菜单'] * 2):
            with self.assertRaises(ValueError):
                self.api.save_suite(cases, self.root / 'suite', name='日常回归')
        self.assertFalse((self.root / 'suite').exists())

    def test_export_rejects_special_loading_flow_without_replay_contract(self):
        data = read_json(self.route.directory / 'report.json')
        data['steps'][0]['request']['options']['loading_mode'] = 'bakin_title_new_game_v1'
        write_json(self.route.directory / 'report.json', data)
        with self.assertRaisesRegex(ValueError, '参数|加载'):
            self.save_case()


if __name__ == '__main__':
    unittest.main()
