"""Qt 离屏交互测试；不向真实游戏发送输入。"""
from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from PIL import Image

from gameqakit import gui, profile, sessions
from gameqakit.analysis import EventStore


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.p = profile.GameProfile(name="test", proc="GAMEQA_TEST_NO_SUCH_PROCESS",
                                     data_dir=str(self.root / "data"))
        self.app = gui.App()
        self.app.profile = self.p
        self.addCleanup(self.cleanup)

    def cleanup(self):
        sessions.stop_watch(self.p)
        end = time.monotonic() + 5
        while sessions.watch_status(self.p)["running"] and time.monotonic() < end:
            self.qt.processEvents()
            time.sleep(0.01)
        for child in list(sessions._CHILDREN.values()):
            child.wait(timeout=5)
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def test_gui_entry_keeps_window_alive(self):
        import subprocess
        import sys
        script = '''
import gc, runpy
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QTimer
original = QApplication.exec
def check():
    gc.collect()
    assert any(w.isVisible() for w in QApplication.topLevelWidgets())
    QTimer.singleShot(0, QApplication.quit)
    return original()
QApplication.exec = staticmethod(check)
runpy.run_module('gameqakit.gui', run_name='__main__')
raise AssertionError('GUI entry did not run')
'''
        subprocess.run([sys.executable, '-B', '-c', script], check=True, timeout=25,
                       env=dict(os.environ, GAMEQAKIT_PROFILES=str(self.root / 'empty')))

    def test_profile_selection_tracks_loaded_profile(self):
        directory = self.root / 'selection'
        with mock.patch.object(profile, '_PROFILES_DIR', directory):
            profile.save_profile(self.p)
            (directory / 'broken.json').write_text('{', encoding='utf-8')
            window = gui.App()
            self.addCleanup(window.close)
            combo = window.cb_profile
            with self.subTest('initial'):
                self.assertEqual(combo.currentIndex(), -1)
            combo.setCurrentText('test')
            combo.activated.emit(combo.currentIndex())
            for busy in (True, False):
                window._watch_busy = busy
                combo.setCurrentText('broken')
                combo.activated.emit(combo.currentIndex())
                with self.subTest(busy=busy):
                    self.assertEqual(combo.currentText(), window.profile.name)

    def test_broken_profile_does_not_prevent_exe_selection(self):
        directory = self.root / 'profiles'
        directory.mkdir()
        (directory / 'bad.json').write_text('{}', encoding='utf-8')
        (directory / '.last_profile').write_bytes(b'\xff')
        exe = self.root / 'Sample.exe'
        exe.touch()
        with mock.patch.object(profile, '_PROFILES_DIR', directory):
            self.assertIsNone(profile.load_last_profile_name())
            self.assertTrue(profile.create_or_load_from_exe(exe)[1])

    def test_late_capture_does_not_cross_profiles(self):
        with mock.patch.object(gui.win32, 'find_profile_window', return_value=1), \
             mock.patch.object(gui.win32, 'capture'):
            self.app.profile = profile.GameProfile(name='other', proc='other')
            self.app._capture(self.p)
            self.assertFalse(self.app._recent_frames)

    def pump_until(self, predicate):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            self.qt.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail("GUI 状态未更新")

    def test_gui_starts_shared_session_and_shows_real_counters(self):
        self.app.e_interval.setText("0.05")
        self.app._toggle_watch()
        self.pump_until(lambda: self.app._watch_running and self.app.card_watch.isEnabled())
        status = sessions.watch_status(self.p)
        self.assertTrue(status["running"])
        self.pump_until(lambda: "采集" in self.app.lb_stats.text())
        self.app._toggle_watch()
        self.pump_until(lambda: not self.app._watch_running)
        self.assertFalse(sessions.watch_status(self.p)["running"])

    def test_new_profile_saves_selected_process_and_keeps_runtime_pid(self):
        selected = profile.GameProfile(name="selected-game", proc="Game", exe_path="E:/games/Game.exe",
                                       target_pid=321, data_dir=str(self.root / "selected-data"))
        directory = self.root / "profiles"
        with mock.patch.object(profile, "_PROFILES_DIR", directory), \
             mock.patch.object(gui, "ProfileDialog") as dialog:
            dialog.return_value.exec.return_value = 1
            dialog.return_value.result_profile.return_value = selected
            self.app._new_profile()
            saved = profile.load_profile("selected-game")
        self.assertEqual(saved.exe_path, selected.exe_path)
        self.assertIsNone(saved.target_pid)
        self.assertEqual(self.app.profile.target_pid, 321)
        self.assertIn("已创建 profile", self.app.txt.toPlainText())

    def test_profile_editing_is_blocked_while_capture_is_running(self):
        self.app._watch_running = True
        with mock.patch.object(gui, "ProfileDialog", side_effect=AssertionError("不应打开配置编辑器")):
            self.app._new_profile()
            self.app._edit_profile()
        self.assertIn("停止", self.app.txt.toPlainText())
        self.assertIs(self.app.profile, self.p)

    def test_capture_starting_during_profile_dialog_prevents_saving(self):
        def accept_while_capture_starts():
            self.app._watch_running = True
            return 1
        for action in (self.app._new_profile, self.app._edit_profile):
            with self.subTest(action=action.__name__):
                self.app._watch_running = False
                with mock.patch.object(gui, "ProfileDialog") as dialog, \
                     mock.patch.object(gui._profile, "load_profile", return_value=self.p), \
                     mock.patch.object(gui._profile, "save_profile") as save:
                    dialog.return_value.exec.side_effect = accept_while_capture_starts
                    dialog.return_value.result_profile.return_value = self.p
                    action()
                save.assert_not_called()
                self.assertIs(self.app.profile, self.p)

    def test_invalid_settings_show_error_without_starting_worker(self):
        self.app.e_interval.setText("0")
        self.app._toggle_watch()
        self.pump_until(lambda: "错误" in self.app.txt.toPlainText() or "无法" in self.app.txt.toPlainText())
        self.assertFalse(self.p.watch_dir.exists())

    def test_action_card_is_keyboard_operable(self):
        self.app.show()
        self.app.card_watch.setFocus()
        self.app.e_interval.setText("0.05")
        QTest.keyClick(self.app.card_watch, Qt.Key.Key_Return)
        # 轮询可早于启动回执；只有卡片恢复可用后才能发下一次键盘动作。
        self.pump_until(lambda: self.app._watch_running and self.app.card_watch.isEnabled())
        QTest.keyClick(self.app.card_watch, Qt.Key.Key_Space)
        self.pump_until(lambda: not self.app._watch_running)
        self.assertFalse(sessions.watch_status(self.p)["running"])

    def test_suspect_dialog_displays_evidence_and_empty_state(self):
        directory = self.p.watch_dir / "example"
        store = EventStore(directory)
        task = {"hwnd": 123, "captured_at": "2026-01-01T00:00:00", "native_text": "请求超时",
                "capture_region": [0, 0, 160, 90], "image": Image.new("RGB", (160, 90), "gray")}
        store.inspect(task)
        sessions.write_json(self.p.state_dir / "watch_current.json", {"dir": str(directory)})
        dialog = gui.SuspectDialog(self.p, self.app)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.items.count(), 1)
        self.assertIn("NETWORK_TIMEOUT", dialog.detail.toPlainText())
        self.assertIn("待复核", dialog.detail.toPlainText())
        self.assertFalse(dialog.preview.pixmap().isNull())
        empty = profile.GameProfile(name="empty", proc="x", data_dir=str(self.root / "empty"))
        other = gui.SuspectDialog(empty, self.app)
        self.addCleanup(other.close)
        self.assertEqual(other.items.count(), 0)
        self.assertIn("无", other.summary.text())

    def test_pick_game_exe_auto_creates_and_reuses_profile(self):
        profiles_dir = self.root / "profiles"
        game_dir = self.root / "StarTower"
        game_dir.mkdir(parents=True)
        exe = game_dir / "Game.exe"
        exe.write_bytes(b"MZ")
        self.app.profile = None
        self.assertEqual(self.app.stage_stack.currentIndex(), 0)
        with mock.patch.object(profile, "_PROFILES_DIR", profiles_dir), \
             mock.patch.object(gui.QFileDialog, "getOpenFileName", return_value=(str(exe), "")):
            self.app._pick_game_exe()
            self.assertIsNotNone(self.app.profile)
            self.assertEqual(self.app.profile.name, "StarTower")
            self.assertEqual(self.app.profile.proc, "Game")
            self.assertEqual(self.app.stage_stack.currentIndex(), 1)
            self.assertEqual(profile.list_profiles(), ["StarTower"])
            # 再次选择同一个 EXE 时直接复用，不重复新建 -2
            self.app._pick_game_exe()
            self.assertEqual(self.app.profile.name, "StarTower")
            self.assertEqual(profile.list_profiles(), ["StarTower"])

    def test_one_step_mark_by_quick_tag_enter_and_empty_click(self):
        recorded = []
        img = self.root / "mark_demo.png"
        Image.new("RGB", (160, 90), "navy").save(img)

        def fake_mark(note, *args, **kwargs):
            recorded.append(note)
            return {"ok": True, "marked": str(img), "note": note, "dir": str(self.root)}

        with mock.patch.object(gui._watch, "mark", side_effect=fake_mark), \
             mock.patch.object(gui.win32, "profile_target", return_value={"pid": None}):
            # 1) 不填备注直接点「标记疑点」
            self.app.card_mark.click()
            self.pump_until(lambda: len(recorded) == 1)
            self.assertEqual(recorded[-1], "")

            # 2) 输入备注后直接按回车标记并清空输入框
            self.app.e_note.setText("对话框右侧溢出")
            self.app.e_note.returnPressed.emit()
            self.pump_until(lambda: len(recorded) == 2)
            self.assertEqual(recorded[-1], "对话框右侧溢出")
            self.assertEqual(self.app.e_note.text(), "")

            # 3) 一键点击快捷标签直接标记
            self.app.quick_tag_buttons[0].click()
            self.pump_until(lambda: len(recorded) == 3)
            self.assertEqual(recorded[-1], "未译")
            self.pump_until(lambda: self.app.lb_thumb.has_image())


if __name__ == "__main__":
    unittest.main()
