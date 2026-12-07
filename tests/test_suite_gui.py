"""普通用户套件流程：无需编辑 JSON，逐步审图及关闭回收。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import time
import unittest
from unittest import mock

from PyQt6.QtWidgets import QApplication, QMessageBox
from gameqakit.suite_gui import SuiteDialog
from tests import test_suite_run as fixtures


class SuiteGuiTests(unittest.TestCase):
    peer = fixtures.SuiteRunTests.peer

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.SuiteRunTests.setUp(self)
        self.dialog = SuiteDialog(runner=self.run)
        self.dialog.suite.setText(str(self.root / 'suite'))
        self.dialog.source.setText(str(self.source))
        self.dialog.artifacts.setText(str(self.artifacts))
        self.dialog.qa_root.setText(str(self.root / 'qa'))
        self.dialog.timer.stop()
        self.addCleanup(self.dialog.deleteLater)

    def drain(self):
        deadline = time.monotonic() + 8
        while self.dialog.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.assertFalse(self.dialog.busy, '界面线程未完成')

    def start(self):
        self.dialog.check.click()
        self.drain()
        self.assertTrue(self.dialog.start.isEnabled())
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.dialog.start.click()
        self.drain()

    def gate(self):
        for _ in range(20):
            self.dialog._poll()
            self.drain()
            if self.dialog.gate:
                return self.dialog.gate
            time.sleep(.02)
        self.fail(self.dialog.state.text())

    def test_wide_and_narrow_layout_keep_controls_inside_horizontal_viewport(self):
        self.start()
        self.gate()
        self.dialog.tabs.setCurrentIndex(1)
        self.dialog.show()
        for width in (1120, 640):
            with self.subTest(width=width):
                self.dialog.resize(width, 800)
                for _ in range(3):
                    self.app.processEvents()
                area = self.dialog.tabs.widget(1)
                self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                for widget in (self.dialog.check, self.dialog.start, self.dialog.cancel,
                               self.dialog.open_report, self.dialog.current, self.dialog.reference,
                               self.dialog.review_note, self.dialog.review):
                    point = widget.mapTo(area.widget(), widget.rect().topLeft())
                    self.assertGreaterEqual(point.x(), 0)
                    self.assertLessEqual(point.x() + widget.width(), area.widget().width())
                area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                self.app.processEvents()
                point = self.dialog.review.mapTo(area.viewport(), self.dialog.review.rect().bottomRight())
                self.assertLessEqual(point.y(), area.viewport().height())
        self.dialog.reject()
        self.drain()

    def test_readonly_confirmation_cancel_and_changed_fields(self):
        self.dialog.check.click()
        self.drain()
        plan = self.dialog.plan
        self.assertEqual(self.peers, [])
        self.assertIn('路线0', self.dialog.detail.toPlainText())
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            self.dialog.start.click()
        self.assertEqual(self.peers, [])
        self.assertFalse(Path(plan['directory']).exists())
        self.dialog.baseline.setText('changed')
        self.assertIsNone(self.dialog.plan)
        self.assertFalse(self.dialog.start.isEnabled())

    def test_review_requires_visible_verified_new_pair_note_and_explicit_outcome(self):
        self.start()
        self.gate()
        self.assertFalse(self.dialog.review.isEnabled())
        self.dialog.review_note.setPlainText('本轮双图已经检查，目标符合')
        self.dialog.outcome.setCurrentIndex(1)
        self.assertFalse(self.dialog.review.isEnabled())
        self.dialog.seen.setChecked(True)
        self.assertTrue(self.dialog.review.isEnabled())
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])
        self.dialog.review.click()
        self.drain()
        self.assertIsNone(self.dialog.gate)
        self.gate()
        self.assertFalse(self.dialog.seen.isChecked())
        self.assertEqual(self.dialog.outcome.currentIndex(), 0)
        self.assertFalse(self.dialog.review.isEnabled())
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait', 'resume', 'confirm'])

    def test_image_changed_before_submit_blocks_without_next_action(self):
        self.start()
        gate = self.gate()
        Path(gate['current']['path']).write_bytes(b'changed')
        self.dialog.review_note.setPlainText('本轮已检查')
        self.dialog.outcome.setCurrentIndex(1)
        self.dialog.seen.setChecked(True)
        self.dialog.review.click()
        self.drain()
        self.assertEqual(self.run.status()['state'], 'blocked')
        self.assertEqual(self.peers[0].bridge.actions, ['resume', 'wait'])
        self.assertIn('失败', self.dialog.state.text())

    def test_close_and_escape_wait_for_owned_cleanup_without_losing_evidence(self):
        self.start()
        self.gate()
        self.dialog.reject()
        self.drain()
        self.assertTrue(self.dialog.closed)
        self.assertEqual(len(self.peers), 1)
        self.assertEqual(self.run.status()['state'], 'cancelled')
        self.assertTrue(self.run.status()['cases'][0]['cleanup_verified'])
        self.assertTrue((Path(self.dialog.last_data['report_directory']) / 'report.html').exists())

    def test_library_add_remove_reorder_and_save_without_editing_definition(self):
        self.dialog._add_case(self.root / 'case-0')
        self.dialog._add_case(self.root / 'case-1')
        self.dialog._add_case(self.root / 'case-2')
        self.dialog.cases.setCurrentRow(2)
        self.dialog._move_case(-1)
        self.dialog.cases.setCurrentRow(0)
        self.dialog._remove_case()
        self.dialog.suite_name.setText('日常菜单回归')
        self.dialog.save_suite.click()
        self.drain()
        from gameqakit.route_suite import load_suite
        data = load_suite(self.dialog.suite.text())
        self.assertEqual([case['name'] for case in data['cases']], ['路线2', '路线1'])
        self.assertEqual(self.peers, [])
        self.assertEqual(self.dialog.tabs.currentIndex(), 1)

    def test_offline_report_opens_no_creator_and_cannot_resume(self):
        self.run.start(fixtures.SuiteRunTests.plan(self), confirm=True)
        self.run.close()
        self.dialog._read_history(Path(self.run.data['report_directory']))
        self.drain()
        self.assertEqual(self.peers, [])
        self.assertIn('只读', self.dialog.history_detail.toPlainText())
        self.assertNotIn('passed', self.dialog.history_detail.toPlainText())

    def test_blank_directory_check_reports_error_without_throwing_from_qt_slot(self):
        self.dialog.qa_root.clear()
        self.dialog._check()
        self.drain()
        self.assertIsNone(self.dialog.plan)
        self.assertIn('目录不能为空', self.dialog.state.text())
        self.assertEqual(self.peers, [])

    def test_library_destination_cannot_write_inside_original_game(self):
        self.dialog.qa_root.setText(str(self.source))
        self.dialog._add_case(self.root / 'case-0')
        self.dialog.suite_name.setText('原件保护')
        self.dialog.save_suite.click()
        self.drain()
        self.assertFalse((self.source / 'route-library').exists())
        self.assertIn('原件', self.dialog.library_state.text())

    def test_passed_route_can_be_imported_using_human_fields_only(self):
        report = next(self.root.rglob('report.json'))
        self.dialog.case_name.setText('日常确认')
        self.dialog.case_start.setText('全新工程初始画面')
        self.dialog.case_engine.setCurrentIndex(self.dialog.case_engine.findData('rpgmaker_vxace'))
        with mock.patch('gameqakit.suite_gui.QFileDialog.getOpenFileName', return_value=(str(report), '')):
            self.dialog.import_route.click()
        self.drain()
        self.assertEqual(self.dialog.cases.count(), 1)
        self.assertIn('日常确认', self.dialog.cases.item(0).text())
        self.assertEqual(self.peers, [])

    def test_main_application_exposes_dedicated_suite_entry(self):
        from gameqakit.gui import App
        with mock.patch.object(App, '_refresh_profiles'):
            app = App()
        self.addCleanup(app.deleteLater)
        self.addCleanup(app.watch_timer.stop)
        self.assertEqual(app.b_suite.accessibleName(), '多路线回归')
        with mock.patch('gameqakit.suite_gui.SuiteDialog') as dialog:
            app.b_suite.click()
        dialog.return_value.exec.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
