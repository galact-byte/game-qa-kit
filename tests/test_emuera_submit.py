"""单行菜单提交的协议、参数和回执边界。"""
import unittest

from gameqakit.control_time import validate_payload, validate_result, validate_state
from gameqakit.mcp_server import TOOLS


class EmueraSubmitTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(engine='emuera', timing_mode='duration_ms', pause_scope='input',
                          simulation_pause=False, observation_seq=1, max_duration_ms=1000,
                          buttons=['ok'], held=[], capabilities=['confirm', 'submit', 'wait'], text_input_ready=True)
        self.payload = dict(action='submit', text='7', duration_ms=50)

    def test_numeric_and_unicode_single_line(self):
        validate_state(self.state)
        for text in ('7', '-12', '凯伊测试', 'name with spaces', '😀' * 64):
            with self.subTest(text=text):
                validate_payload({**self.payload, 'text': text}, self.state)

    def test_invalid_text_rejected(self):
        for text in (None, 7, True, '', 'x' * 129, '😀' * 65, '\r', '\n', 'a\tb',
                     'a\0b', '\x7f', '\x85', '\u2028', '\u2029', '\ud800'):
            with self.subTest(text=repr(text)), self.assertRaises(ValueError):
                validate_payload({**self.payload, 'text': text}, self.state)
        for change in ({'duration_ms': True}, {'duration_ms': 1001}, {'frames': 1}, {'unexpected': 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_payload({**self.payload, **change}, self.state)

    def test_unsupported_engine_and_capability_rejected(self):
        for state in ({**self.state, 'engine': 'kirikiri'}, {**self.state, 'capabilities': ['confirm', 'wait']},
                      {**self.state, 'text_input_ready': False}):
            with self.subTest(state=state), self.assertRaises(ValueError):
                validate_payload(self.payload, state)
        with self.assertRaises(RuntimeError):
            validate_state({**self.state, 'engine': 'hsp'})

    def test_receipt_requires_original_handler_text_evidence(self):
        request = dict(payload=self.payload, after_observation_seq=1, pause_id='')
        receipt = dict(consumed=True, press_consumed=True, release_consumed=True, held=[],
                       observation_seq=2, pause_id='', timing_mode='duration_ms', pause_scope='input',
                       simulation_pause=False, started_monotonic_ms=1, completed_monotonic_ms=60,
                       screenshot_sha256='a' * 64, submitted_text='7')
        validate_result(receipt, request)
        for value in (None, '', '8'):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                validate_result({**receipt, 'submitted_text': value}, request)

    def test_time_route_resume_and_wait_are_not_input_consumption(self):
        from gameqakit.route_report import RouteRun
        for action in ('resume', 'wait', 'submit'):
            consumed = action == 'submit'
            result = dict(protocol=2, status='done', ok=True, consumed=consumed, historical=False)
            RouteRun._check_result(result, action=action)
            with self.assertRaises(TimeoutError):
                RouteRun._check_result({**result, 'consumed': not consumed}, action=action)

    def test_mcp_and_route_advertise_submit_and_text(self):
        for tool in ('control_action', 'route_step'):
            properties = TOOLS[tool][1]['properties']
            self.assertIn('submit', properties['action']['enum'])
            self.assertEqual(properties['text']['type'], 'string')
