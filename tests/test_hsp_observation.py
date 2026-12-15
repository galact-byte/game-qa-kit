"""HSP 测试观测读取：容忍探针半写 JSON，保持有界等待与内容断言。"""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tests import test_hsp_managed as managed


class HspObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-hsp-observation-')
        self.addCleanup(temporary.cleanup)
        self.case = managed.HspManagedTests('test_first_image_then_resume_move_and_stop')
        self.case.destination = Path(temporary.name)
        self.path = self.case.destination / 'runtime/observed.json'
        self.path.parent.mkdir()

    def test_partial_json_is_read_again_within_bounded_budget(self):
        self.path.write_text('{"x":', encoding='utf-8')
        def finish_write(_):
            self.path.write_text('{"x":52,"menu":1}', encoding='utf-8')
        with patch('tests.native_input_smoke.time', wraps=time) as clock:
            clock.sleep.side_effect = finish_write
            self.assertEqual(self.case.observed(), {'x': 52, 'menu': 1})

    def test_wrong_but_complete_observation_is_returned_for_assertion(self):
        self.path.write_text('{"menu":99}', encoding='utf-8')
        self.assertEqual(self.case.observed(), {'menu': 99})

    def test_permanent_partial_json_still_expires(self):
        self.path.write_text('{"x":', encoding='utf-8')
        with patch('tests.native_input_smoke.time', wraps=time) as clock:
            clock.monotonic.side_effect = [0, 0, 4]
            clock.sleep.return_value = None
            with self.assertRaisesRegex(AssertionError, 'bounded wait expired'):
                self.case.observed()
