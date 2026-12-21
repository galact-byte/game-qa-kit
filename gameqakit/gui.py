#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""game-qa-kit 图形界面（PyQt6）— Frost 浅色纵向盯屏工作台。

主线：选游戏 EXE 自动建档 → 开始盯屏 → 正常游玩（画面变化自动留证）→
一键点标签/回车/点标记疑点 → 复核疑点并导出日志。
"""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gameqakit import profile as _profile          # noqa: E402
from gameqakit import watch as _watch, saves as _saves, icons, sessions, theme  # noqa: E402
from gameqakit.platform_support import window_backend as win32, require_windows, info as platform_info  # noqa: E402

from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QDesktopServices, QFontDatabase, QKeySequence, QPixmap, QShortcut  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

ACCENT = theme.PRIMARY
QSS = theme.build_qss()
_QUICK_TAGS = ("未译", "错字", "溢出", "异常")


class ActionButton(QPushButton):
    """同时支持空格与回车键触发的紧凑操作按钮。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self.isEnabled():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class Card(ActionButton):
    """兼容旧接口的动作按钮别名。"""

    def __init__(self, icon_name: str, title: str, subtitle: str = "", primary: bool = False):
        super().__init__(title)
        self.primary = primary
        self.icon_color = "#ffffff" if primary else theme.TEXT_SECONDARY
        self.setObjectName("btnTeal" if primary else "btnOutline")
        self.setAccessibleName(title)
        if subtitle:
            self.setToolTip(subtitle)
        self.set_icon(icon_name)

    def set_icon(self, name: str):
        self.setIcon(icons.icon(name, self.icon_color, 15))
        self.setIconSize(QSize(15, 15))

    def set_text(self, title: str, subtitle: str = ""):
        self.setText(title)
        self.setAccessibleName(title)
        if subtitle:
            self.setToolTip(subtitle)


class Signals(QObject):
    log = pyqtSignal(str)
    thumb = pyqtSignal(object, str, str, bool)
    watch_result = pyqtSignal(dict)


class SuspectDialog(QDialog):
    """每页只读取二十条元数据，选中时才加载一张原图。"""

    def __init__(self, profile, parent=None):
        super().__init__(parent)
        self.profile, self.offset, self.rows = profile, 0, []
        self._current_image_path: Path | None = None
        self.setWindowTitle("待复核疑点")
        self.resize(920, 620)
        self.setStyleSheet(theme.build_qss())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel("待复核疑点", objectName="dialogTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        head.addWidget(self.summary, 2)
        layout.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)

        self.items = QListWidget()
        self.items.setAccessibleName("疑点列表")
        self.items.setMinimumWidth(240)
        self.items.setMaximumWidth(290)
        body.addWidget(self.items)

        right = QVBoxLayout()
        right.setSpacing(10)

        self.preview = theme.ScalableImageView("暂无原图", dark_stage=True)
        self.preview.setMinimumSize(360, 220)
        right.addWidget(self.preview, 3)

        meta_card = QFrame(objectName="panel")
        meta_lay = QHBoxLayout(meta_card)
        meta_lay.setContentsMargins(12, 8, 12, 8)
        meta_lay.setSpacing(16)
        self.lb_meta_kind = QLabel("未选择疑点")
        self.lb_meta_kind.setStyleSheet(f"font-weight: 600; color: {theme.TEXT};")
        self.lb_meta_time = QLabel("", objectName="mono")
        meta_lay.addWidget(self.lb_meta_kind, 1)
        meta_lay.addWidget(self.lb_meta_time)
        right.addWidget(meta_card)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("疑点依据与原图路径")
        self.detail.setMinimumHeight(130)
        right.addWidget(self.detail, 2)

        body.addLayout(right, 1)
        layout.addLayout(body, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.b_open_dir = QPushButton("打开截图目录")
        self.b_open_dir.setIcon(icons.icon("folder", theme.TEXT_SECONDARY, 15))
        self.b_open_dir.clicked.connect(self._open_image_dir)
        buttons.addWidget(self.b_open_dir)
        buttons.addStretch(1)

        self.previous = QPushButton("上一页")
        self.next = QPushButton("下一页")
        refresh = QPushButton("刷新")
        close = QPushButton("关闭")
        close.setObjectName("primary")
        for button in (self.previous, self.next, refresh, close):
            button.setMinimumHeight(34)
            buttons.addWidget(button)
        self.previous.clicked.connect(lambda: self._page(-20))
        self.next.clicked.connect(lambda: self._page(20))
        refresh.clicked.connect(self._load)
        close.clicked.connect(self.accept)
        self.items.currentRowChanged.connect(self._select)
        layout.addLayout(buttons)
        self._load()

    def _open_image_dir(self):
        target = self._current_image_path.parent if self._current_image_path else self.profile.watch_dir
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def _page(self, delta):
        self.offset = max(0, self.offset + delta)
        self._load()

    def _load(self):
        result = _watch.watch_events(self.profile.state_dir, self.profile.watch_dir,
                                     limit=20, offset=self.offset)
        self.rows = result["events"]
        self._current_image_path = None
        self.items.clear()
        self.detail.clear()
        self.preview.clear_image("暂无原图")
        for row in self.rows:
            categories = ", ".join(item["category"] for item in row["findings"])
            self.items.addItem(f"#{row['sequence']} · {categories}\n{row['captured_at']}")
        total = result["total"]
        self.summary.setText(
            f"共 {total} 处自动疑点，均待复核；没有疑点不等于没有缺陷。" if total else
            "当前无自动疑点；请继续查看人工标记和普通留图，不能据此判定无缺陷。"
        )
        if result.get("errors"):
            self.summary.setText(self.summary.text() + "\n" + "\n".join(result["errors"]))
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + 20 < total)
        if self.rows:
            self.items.setCurrentRow(0)
        else:
            self.lb_meta_kind.setText("暂无待复核记录")
            self.lb_meta_time.setText("")

    def _select(self, index):
        if not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        cats = " / ".join(item.get("category", "") for item in row.get("findings", [])) or "疑点"
        status_text = row.get("review_status") or "待复核"
        self.lb_meta_kind.setText(f"{cats} · {status_text}")
        self.lb_meta_time.setText(f"#{row.get('sequence', '-')} · {row.get('captured_at', '')}")
        self.detail.setPlainText(json.dumps(row, ensure_ascii=False, indent=2))
        img_path = Path(row["image"])
        self._current_image_path = img_path
        if not self.preview.set_pixmap_from_path(img_path):
            self.preview.clear_image("原图无法读取，请检查证据路径")


class ProfileDialog(QDialog):
    """新建/编辑一个游戏 profile。"""

    def __init__(self, parent=None, existing=None):
        super().__init__(parent)
        self.setWindowTitle("编辑游戏配置" if existing else "新建游戏配置")
        self.setMinimumWidth(620)
        self.setStyleSheet(theme.build_qss())

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)

        intro = QLabel("先打开游戏从进程列表选择，或直接浏览游戏 .exe，自动填充进程与路径。\n"
                       "存档目录等可选信息可稍后补充。")
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(10)
        self.e_name = QLineEdit()
        self.e_proc = QLineEdit()
        self.e_title = QLineEdit()
        self.e_save = QLineEdit()
        self.e_globs = QLineEdit()
        self.e_data = QLineEdit()
        self.e_path = QLineEdit()
        self.e_path.setReadOnly(True)
        self.e_path.setPlaceholderText("选择进程或浏览 .exe 后自动读取；用于区分同名程序")
        self._selected = None
        self._client_size = existing.client_size if existing else None
        self._notes = existing.notes if existing else ""
        self.e_proc.textChanged.connect(self._manual_process_changed)
        self.e_title.setPlaceholderText("可空，留空更安全（只按进程名匹配）")
        self.e_proc.setPlaceholderText("如 Game")
        self.e_globs.setPlaceholderText("如 data*.dat, *.var（逗号分隔，改档才需）")
        self.e_data.setPlaceholderText("新配置请选择 QA 数据目录，原有配置保持原位置")

        if existing:
            self.e_name.setText(existing.name)
            self.e_name.setEnabled(False)
            self.e_proc.setText(existing.proc)
            self.e_title.setText(existing.title_substr or "")
            self.e_path.setText(existing.exe_path or "")
            self.e_save.setText(existing.savedata_dir or "")
            self.e_globs.setText(", ".join(existing.save_globs))
            self.e_data.setText(existing.data_dir or "")
            self._regions = existing.regions
        else:
            self._regions = {}

        picker = QWidget()
        row = QHBoxLayout(picker)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.cb_process = QComboBox()
        self.cb_process.setAccessibleName("运行中的游戏进程")
        self.cb_process.setMinimumHeight(36)
        self.cb_process.setMinimumContentsLength(28)
        self.cb_process.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_process.currentIndexChanged.connect(self._select_process)
        row.addWidget(self.cb_process, 1)
        refresh = QPushButton("刷新")
        refresh.setIcon(icons.icon("refresh", theme.TEXT_SECONDARY, 14))
        refresh.setMinimumHeight(36)
        refresh.clicked.connect(self._refresh_processes)
        row.addWidget(refresh)
        form.addRow("运行中的程序", picker)

        self.lb_process_hint = QLabel()
        self.lb_process_hint.setObjectName("hint")
        self.lb_process_hint.setWordWrap(True)
        form.addRow(self.lb_process_hint)

        form.addRow("名称 *", self.e_name)
        form.addRow("进程名 *", self.e_proc)
        form.addRow("程序路径", self._with_exe_browse(self.e_path))
        form.addRow("窗口标题子串", self.e_title)
        form.addRow("存档目录", self._with_browse(self.e_save))
        form.addRow("存档文件模式", self.e_globs)
        form.addRow("QA 数据目录", self._with_browse(self.e_data))
        outer.addLayout(form)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = bb.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn:
            ok_btn.setText("保存配置")
            ok_btn.setObjectName("primary")
        cancel_btn = bb.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn:
            cancel_btn.setText("取消")
        bb.accepted.connect(self._on_ok)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

        if platform_info()['features']['window_capture']:
            self._refresh_processes()
        else:
            intro.setText('手动填写配置名称、游戏标识和 QA 数据目录。\n'
                          '可以配置存档目录并复核已有记录；游戏窗口采集暂未开放。')
            self.cb_process.setEnabled(False)
            refresh.setEnabled(False)
            self.lb_process_hint.setText('当前通用版支持手动配置；自动读取游戏进程暂仅支持 Windows。')

    def _manual_process_changed(self):
        if self._selected:
            self._client_size = None
            self.cb_process.blockSignals(True)
            self.cb_process.setCurrentIndex(0)
            self.cb_process.blockSignals(False)
            self.lb_process_hint.setText("已改为手动配置；请选择进程以恢复精确定位。")
        self._selected = None
        self.e_path.clear()

    def _refresh_processes(self):
        previous = self._selected["pid"] if self._selected else None
        self.cb_process.blockSignals(True)
        self.cb_process.clear()
        self.cb_process.addItem("请选择运行中的游戏（也可手动填写）", None)
        try:
            rows = win32.list_process_targets()
            for item in rows:
                self.cb_process.addItem(f"{item['name']} · PID {item['pid']} · {item['title']}", item)
            self.lb_process_hint.setText(f"找到 {len(rows)} 个有窗口的程序；请选择游戏。" if rows else
                                         "未找到可读取的程序，请打开游戏后刷新，或直接浏览 .exe。")
        except Exception as exc:
            self.lb_process_hint.setText(f"读取进程失败：{exc}；仍可手动填写。")
        index = next((i for i in range(1, self.cb_process.count())
                      if self.cb_process.itemData(i)["pid"] == previous), 0)
        self.cb_process.setCurrentIndex(index)
        self.cb_process.blockSignals(False)
        self._select_process(index)

    def _select_process(self, index):
        item = self.cb_process.itemData(index)
        if not item:
            self._selected = None
            return
        self.e_proc.blockSignals(True)
        self.e_proc.setText(Path(item["exe_path"]).stem)
        self.e_proc.blockSignals(False)
        self.e_path.setText(item["exe_path"])
        self.e_path.setToolTip(item["exe_path"])
        self.e_title.clear()
        self.e_title.setPlaceholderText("通常留空；已用程序路径定位")
        self._selected = item
        self._client_size = item["client_size"]
        self.cb_process.setToolTip(f"{item['title']}\n{item['exe_path']}")
        if not self.e_name.text().strip():
            self.e_name.setText(_profile.derive_profile_name(item["exe_path"]))
        size = f"窗口 {self._client_size[0]}×{self._client_size[1]}" if self._client_size else "窗口已最小化，尺寸待恢复后读取"
        self.lb_process_hint.setText(f"已读取 PID {item['pid']}，{size}；未猜测存档目录。")

    def _with_exe_browse(self, edit):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(edit, 1)
        b = QPushButton("选 EXE…")
        b.clicked.connect(self._browse_exe)
        h.addWidget(b)
        return w

    def _browse_exe(self):
        fp, _ = QFileDialog.getOpenFileName(
            self, "选择游戏可执行文件", self.e_path.text() or "",
            "可执行文件 (*.exe);;所有文件 (*.*)",
        )
        if not fp:
            return
        exe = Path(fp)
        self._selected = None
        self.e_proc.blockSignals(True)
        self.e_proc.setText(exe.stem)
        self.e_proc.blockSignals(False)
        self.e_path.setText(str(exe))
        self.e_path.setToolTip(str(exe))
        if self.e_name.isEnabled() and not self.e_name.text().strip():
            self.e_name.setText(_profile.derive_profile_name(exe))
        self.lb_process_hint.setText(f"已选定程序：{exe.name}；请确认 QA 数据目录后保存。")

    def _with_browse(self, edit):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(edit, 1)
        b = QPushButton("浏览")
        b.clicked.connect(lambda: self._browse(edit))
        h.addWidget(b)
        return w

    def _browse(self, edit):
        d = QFileDialog.getExistingDirectory(self, "选择目录", edit.text() or "")
        if d:
            edit.setText(d)

    def _on_ok(self):
        if not self.e_name.text().strip() or not self.e_proc.text().strip():
            QMessageBox.warning(self, "缺少必填", "名称和进程名不能为空")
            return
        if self.e_name.isEnabled() and not self.e_data.text().strip():
            QMessageBox.warning(self, "缺少 QA 数据目录", "请明确选择 QA 数据目录，用于保存截图、观察记录和证据。")
            return
        self.accept()

    def result_profile(self):
        globs = [g.strip() for g in self.e_globs.text().split(",") if g.strip()]
        return _profile.GameProfile(
            name=self.e_name.text().strip(), proc=self.e_proc.text().strip(),
            title_substr=self.e_title.text().strip() or None,
            savedata_dir=self.e_save.text().strip() or None,
            save_globs=globs, data_dir=self.e_data.text().strip() or None,
            regions=self._regions, client_size=self._client_size, notes=self._notes,
            exe_path=self.e_path.text().strip() or None,
            target_pid=self._selected["pid"] if self._selected else None,
            target_source=self._selected if self._selected and sys.platform == 'darwin' else None)


class App(QMainWindow):
    """纵向三段式浅色盯屏主窗口：顶部控制栏 → 中央取景画布与胶片轨 → 底部一步标记栏。"""

    def __init__(self):
        super().__init__()
        if sys.platform == 'linux' and getattr(sys, 'frozen', False):
            font = Path(sys._MEIPASS) / 'fonts/NotoSansCJK-Regular.ttc'
            if not font.is_file() or QFontDatabase.addApplicationFont(str(font)) < 0:
                raise RuntimeError('包内中文字体缺失或损坏，请重新解压完整的 Linux 测试包')
        self._profile_obj = None
        self._watch_running = self._watch_busy = self._owns_watch = self._closing = False
        self._last_warning = self._last_error = ""
        self._last_saved_count = -1
        self._log_count = 0
        self._recent_frames: list[dict] = []  # [{"path", "note", "flagged", "time"}]
        self._selected_frame_idx = -1
        self._capture_available = platform_info()['features']['window_capture']

        self.sig = Signals()
        self.sig.log.connect(self._log)
        self.sig.thumb.connect(self._on_capture_ready)
        self.sig.watch_result.connect(self._watch_result)

        self.setWindowTitle("GameQA Kit · 盯屏巡检")
        self.setWindowIcon(icons.app_icon())
        self.resize(960, 640)
        self.setMinimumSize(820, 560)
        self.setAcceptDrops(True)
        self.setStyleSheet(theme.build_qss())

        self._build()
        self._setup_shortcuts()
        self._refresh_profiles()
        self._restore_last_profile()
        self._sync_ui_state()

        self.watch_timer = QTimer(self)
        self.watch_timer.timeout.connect(self._poll_watch)
        self.watch_timer.start(500)

    @property
    def profile(self):
        return self._profile_obj

    @profile.setter
    def profile(self, value):
        self._profile_obj = value
        if hasattr(self, "stage_stack"):
            self._sync_ui_state()

    # ---------------- UI 构建 ----------------
    def _build(self):
        central = QWidget(objectName="centralRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Band 1: 顶部统一控制栏 (52px) ----
        header = QFrame(objectName="studioHeader")
        header.setFixedHeight(54)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 0, 14, 0)
        hl.setSpacing(8)

        brand_icon = QLabel()
        brand_icon.setPixmap(icons.pixmap("viewfinder", theme.PRIMARY, 18))
        hl.addWidget(brand_icon)

        # startup_check.py 校验 h1 的中文显示
        self.lb_brand = QLabel("盯屏巡检", objectName="h1")
        hl.addWidget(self.lb_brand)

        self.cb_profile = QComboBox()
        self.cb_profile.setAccessibleName("当前游戏配置")
        self.cb_profile.setMinimumWidth(155)
        self.cb_profile.setMaximumWidth(230)
        self.cb_profile.setFixedHeight(34)
        self.cb_profile.activated.connect(self._on_profile_activated)
        hl.addWidget(self.cb_profile)

        self.b_select_exe = ActionButton("选游戏 EXE")
        self.b_select_exe.setIcon(icons.icon("folder_plus", theme.PRIMARY, 15))
        self.b_select_exe.setIconSize(QSize(15, 15))
        self.b_select_exe.setFixedHeight(34)
        self.b_select_exe.setToolTip("选择游戏 .exe 自动创建或加载配置，也支持直接拖入窗口")
        self.b_select_exe.clicked.connect(self._pick_game_exe)
        hl.addWidget(self.b_select_exe)

        hl.addStretch(1)

        self.lb_watch = QLabel("● 未运行", objectName="badgeIdle")
        self.lb_watch.setFixedHeight(26)
        hl.addWidget(self.lb_watch, 0, Qt.AlignmentFlag.AlignVCenter)

        self.b_params = ActionButton("参数")
        self.b_params.setObjectName("btnGhost")
        self.b_params.setIcon(icons.icon("sliders", theme.TEXT_SECONDARY, 15))
        self.b_params.setIconSize(QSize(15, 15))
        self.b_params.setFixedHeight(34)
        self.b_params.setToolTip("展开或收起截屏间隔、阈值、区域与分析方式")
        self.b_params.clicked.connect(self._toggle_params)
        hl.addWidget(self.b_params)

        self.b_tools = ActionButton("工具")
        self.b_tools.setObjectName("btnGhost")
        self.b_tools.setIcon(icons.icon("grid", theme.TEXT_SECONDARY, 15))
        self.b_tools.setIconSize(QSize(15, 15))
        self.b_tools.setFixedHeight(34)
        self.b_tools.setToolTip("窗口检测、截图、存档快照、配置编辑及高级工具")
        self.b_tools.clicked.connect(self._toggle_tools_popover)
        hl.addWidget(self.b_tools)

        self.card_watch = ActionButton("开始盯屏")
        self.card_watch.setObjectName("btnTeal")
        self.card_watch.setIcon(icons.icon("play", "#ffffff", 13))
        self.card_watch.setIconSize(QSize(13, 13))
        self.card_watch.setFixedHeight(34)
        self.card_watch.setMinimumWidth(104)
        self.card_watch.setAccessibleName("开始盯屏")
        self.card_watch.clicked.connect(self._toggle_watch)
        hl.addWidget(self.card_watch)
        root.addWidget(header)

        # ---- 弹出式工具菜单（保留真实 QPushButton 兼容测试与键盘操作） ----
        self._build_tools_popover()

        # ---- Band 1.5: 可折叠参数条（默认收起） ----
        self.param_ribbon = QFrame(objectName="paramRibbon")
        self.param_ribbon.setVisible(False)
        pr = QHBoxLayout(self.param_ribbon)
        pr.setContentsMargins(14, 7, 14, 7)
        pr.setSpacing(10)

        pr.addWidget(QLabel("间隔"))
        self.e_interval = QLineEdit("2.0")
        self.e_interval.setFixedWidth(56)
        self.e_interval.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pr.addWidget(self.e_interval)
        pr.addWidget(QLabel("秒"))

        pr.addWidget(QLabel("阈值"))
        self.e_threshold = QLineEdit("4")
        self.e_threshold.setFixedWidth(48)
        self.e_threshold.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pr.addWidget(self.e_threshold)

        pr.addWidget(QLabel("区域"))
        self.e_region = QLineEdit()
        self.e_region.setPlaceholderText("留空截整窗，如 0,560,1200,160")
        self.e_region.setMinimumWidth(180)
        pr.addWidget(self.e_region, 1)

        pr.addWidget(QLabel("分析"))
        self.cb_analysis = QComboBox()
        self.cb_analysis.setAccessibleName("分析方式")
        self.cb_analysis.addItem("窗口标题筛选（无需模型）", "rules")
        self.cb_analysis.addItem("OCR＋窗口标题（可选依赖）", "ocr")
        self.cb_analysis.addItem("仅留图", "off")
        self.cb_analysis.setToolTip("OCR 不可用时继续留图并提示降级；自动疑点必须人工或模型复核。")
        pr.addWidget(self.cb_analysis)
        root.addWidget(self.param_ribbon)

        # ---- 非 Windows 平台说明条 ----
        if sys.platform != 'win32':
            notice = QLabel(
                '可选择游戏窗口截图、持续采集及人工标记；首次使用请允许屏幕录制。AI 后台控制尚未接入此平台。'
                if self._capture_available else
                '通用测试版：可编辑配置、查看存档快照及复核已有证据。此平台的游戏窗口采集与后台控制尚未接入。',
                objectName='hint',
            )
            notice.setWordWrap(True)
            notice.setContentsMargins(14, 6, 14, 2)
            root.addWidget(notice)

        # ---- Band 2: 中央取景画布（空态 EXE 引导 / 盯屏取景窗） ----
        stage_wrap = QWidget()
        sl = QVBoxLayout(stage_wrap)
        sl.setContentsMargins(14, 12, 14, 10)
        sl.setSpacing(10)

        self.stage_stack = QStackedWidget()
        sl.addWidget(self.stage_stack, 1)

        # Page 0: 空态 · EXE 拖放引导画布
        self.dropzone = QFrame(objectName="dropzone")
        dz = QVBoxLayout(self.dropzone)
        dz.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dz.setSpacing(10)
        dz.setContentsMargins(32, 32, 32, 32)

        icon_box = QFrame(objectName="dropIconBox")
        icon_box.setFixedSize(52, 52)
        ibl = QVBoxLayout(icon_box)
        ibl.setContentsMargins(0, 0, 0, 0)
        ibl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop_ic = QLabel()
        drop_ic.setPixmap(icons.pixmap("folder_plus", theme.PRIMARY, 24))
        ibl.addWidget(drop_ic)
        dz.addWidget(icon_box, alignment=Qt.AlignmentFlag.AlignCenter)

        empty_title = QLabel("选择或拖入游戏 .exe 开始盯屏", objectName="emptyTitle")
        dz.addWidget(empty_title, alignment=Qt.AlignmentFlag.AlignCenter)

        empty_desc = QLabel(
            "选定游戏可执行文件后自动创建独立留证目录，无需手动填表。\n你只管正常游玩，发现问题一键标记。",
            objectName="emptyDesc",
        )
        empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dz.addWidget(empty_desc, alignment=Qt.AlignmentFlag.AlignCenter)

        empty_btns = QHBoxLayout()
        empty_btns.setSpacing(10)
        self.b_empty_exe = ActionButton("选择游戏 EXE…")
        self.b_empty_exe.setObjectName("btnTeal")
        self.b_empty_exe.setIcon(icons.icon("plus", "#ffffff", 14))
        self.b_empty_exe.setFixedHeight(36)
        self.b_empty_exe.clicked.connect(self._pick_game_exe)
        empty_btns.addWidget(self.b_empty_exe)

        self.b_empty_manual = ActionButton("从运行中进程创建")
        self.b_empty_manual.setFixedHeight(36)
        self.b_empty_manual.clicked.connect(self._new_profile)
        empty_btns.addWidget(self.b_empty_manual)
        dz.addLayout(empty_btns)
        self.stage_stack.addWidget(self.dropzone)

        # Page 1: 活跃态 · 居中取景画布 + 缩略图胶片轨
        active_page = QWidget()
        al = QVBoxLayout(active_page)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)

        viewport = QFrame(objectName="viewportFrame")
        vl = QVBoxLayout(viewport)
        vl.setContentsMargins(10, 8, 10, 8)
        vl.setSpacing(6)

        # 画布内顶部轻态 HUD（运行统计 + 纯截图小按钮 + 打开目录）
        hud_top = QHBoxLayout()
        hud_top.setSpacing(6)
        self.lb_stats = QLabel("尚未开始采集；点右上角「开始盯屏」或直接标记当前画面。")
        self.lb_stats.setAccessibleName("盯屏运行统计")
        self.lb_stats.setStyleSheet("color: #cbd5e1; font-size: 11.5px;")
        self.lb_stats.setWordWrap(True)
        hud_top.addWidget(self.lb_stats, 1)

        # 精简后的纯截图入口：放在取景窗右上角轻按钮，不与底栏「标记疑点」重叠
        self.card_shot = ActionButton("纯截图")
        self.card_shot.setObjectName("hudBtn")
        self.card_shot.setIcon(icons.icon("camera", "#f8fafc", 13))
        self.card_shot.setIconSize(QSize(13, 13))
        self.card_shot.setToolTip("仅存一张普通截图到 shots 目录（不计入疑点日志），快捷键 Ctrl+Shift+S")
        self.card_shot.clicked.connect(self._trigger_capture)
        hud_top.addWidget(self.card_shot)

        b_hud_dir = ActionButton("数据目录")
        b_hud_dir.setObjectName("hudBtn")
        b_hud_dir.setIcon(icons.icon("folder", "#f8fafc", 13))
        b_hud_dir.setIconSize(QSize(13, 13))
        b_hud_dir.clicked.connect(self._open_data)
        hud_top.addWidget(b_hud_dir)
        vl.addLayout(hud_top)

        self.lb_thumb = theme.ScalableImageView("开始盯屏或标记疑点后，这里会实时显示游戏画面", dark_stage=False)
        self.lb_thumb.setStyleSheet("color: #94a3b8; background: transparent;")
        self.lb_thumb.setMinimumHeight(150)
        vl.addWidget(self.lb_thumb, 1)

        hud_bot = QHBoxLayout()
        hud_bot.setSpacing(8)
        self.lb_frame_caption = QLabel("等待画面留证", objectName="viewportCaption")
        hud_bot.addWidget(self.lb_frame_caption)
        hud_bot.addStretch(1)
        self.lb_frame_flag = QLabel("", objectName="viewportFlag")
        self.lb_frame_flag.setVisible(False)
        hud_bot.addWidget(self.lb_frame_flag)
        vl.addLayout(hud_bot)
        al.addWidget(viewport, 1)

        # 底部缩略图胶片轨
        film_row = QHBoxLayout()
        film_row.setContentsMargins(0, 0, 0, 0)
        film_row.setSpacing(8)

        self.film_scroll = QScrollArea()
        self.film_scroll.setFixedHeight(62)
        self.film_scroll.setWidgetResizable(True)
        self.film_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.film_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.film_scroll.viewport().setStyleSheet("background: transparent;")
        self.film_container = QWidget()
        self.film_container.setStyleSheet("background: transparent;")
        self.film_layout = QHBoxLayout(self.film_container)
        self.film_layout.setContentsMargins(0, 2, 0, 2)
        self.film_layout.setSpacing(8)
        self.film_layout.addStretch(1)
        self.film_scroll.setWidget(self.film_container)
        film_row.addWidget(self.film_scroll, 1)

        film_meta = QVBoxLayout()
        film_meta.setSpacing(2)
        film_meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lb_film_summary = QLabel("本次 0 帧", objectName="mono")
        film_meta.addWidget(self.lb_film_summary, alignment=Qt.AlignmentFlag.AlignRight)
        b_film_review = QPushButton("查看疑点 ›", objectName="linkBtn")
        b_film_review.clicked.connect(self._show_events)
        film_meta.addWidget(b_film_review, alignment=Qt.AlignmentFlag.AlignRight)
        film_row.addLayout(film_meta)
        al.addLayout(film_row)

        self.stage_stack.addWidget(active_page)
        root.addWidget(stage_wrap, 1)

        # ---- Band 3: 底部一步标记操作栏（精简聚焦：标记 / 待复核 / 导出日志） ----
        deck = QFrame(objectName="commandDeck")
        deck.setFixedHeight(58)
        dl = QHBoxLayout(deck)
        dl.setContentsMargins(14, 9, 14, 9)
        dl.setSpacing(8)

        self.mark_composer = QFrame(objectName="markComposer")
        self.mark_composer.setFixedHeight(38)
        mc = QHBoxLayout(self.mark_composer)
        mc.setContentsMargins(10, 2, 5, 2)
        mc.setSpacing(5)

        flag_ic = QLabel()
        flag_ic.setPixmap(icons.pixmap("flag", theme.TEXT_MUTED, 15))
        mc.addWidget(flag_ic)

        self.e_note = QLineEdit(objectName="markInput")
        self.e_note.setPlaceholderText("备注可选，按回车直接标记当前画面…")
        self.e_note.returnPressed.connect(lambda: self._trigger_mark(""))
        self.e_note.installEventFilter(self)
        mc.addWidget(self.e_note, 1)

        self.quick_tag_buttons: list[QPushButton] = []
        for tag in _QUICK_TAGS:
            btn = ActionButton(tag)
            btn.setObjectName("qtag")
            btn.setToolTip(f"点击立即以「{tag}」标记当前画面，无需再点按钮")
            btn.clicked.connect(lambda checked=False, t=tag: self._trigger_mark(t))
            self.quick_tag_buttons.append(btn)
            mc.addWidget(btn)
        dl.addWidget(self.mark_composer, 1)

        self.card_mark = ActionButton("标记疑点")
        self.card_mark.setObjectName("btnMark")
        self.card_mark.setIcon(icons.icon("flag_fill", "#fb7185", 14))
        self.card_mark.setIconSize(QSize(14, 14))
        self.card_mark.setFixedHeight(38)
        self.card_mark.setAccessibleName("标记疑点")
        self.card_mark.setToolTip("直接点击即可标记当前画面（备注可空），快捷键 Ctrl+M")
        self.card_mark.clicked.connect(lambda: self._trigger_mark(""))
        dl.addWidget(self.card_mark)

        sep = QFrame()
        sep.setFixedSize(1, 22)
        sep.setStyleSheet(f"background: {theme.BORDER};")
        dl.addWidget(sep)

        self.b_events = ActionButton("待复核")
        self.b_events.setFixedHeight(38)
        self.b_events.setToolTip("查看自动识别与待人工复核的疑点")
        self.b_events.clicked.connect(self._show_events)
        dl.addWidget(self.b_events)

        self.card_report = ActionButton("导出日志")
        self.card_report.setIcon(icons.icon("file", theme.TEXT_SECONDARY, 15))
        self.card_report.setIconSize(QSize(15, 15))
        self.card_report.setFixedHeight(38)
        self.card_report.setAccessibleName("汇总复核日志")
        self.card_report.setToolTip("汇总本次盯屏的人工标记、自动疑点与画面时间线")
        self.card_report.clicked.connect(lambda: self._run(self._report))
        dl.addWidget(self.card_report)
        root.addWidget(deck)

        # ---- Band 4: 可折叠运行日志抽屉 + 28px 底部状态条 ----
        self.txt = QPlainTextEdit(objectName="logDrawer")
        self.txt.setReadOnly(True)
        self.txt.setFixedHeight(124)
        self.txt.setVisible(False)
        root.addWidget(self.txt)

        footer = QFrame(objectName="statusFooter")
        footer.setFixedHeight(28)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 0, 10, 0)
        fl.setSpacing(8)

        self.lb_status = QLabel("就绪 · 请选择或拖入游戏 .exe 自动建档", objectName="muted")
        self.lb_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        fl.addWidget(self.lb_status, 1)

        self.b_log_toggle = QPushButton("运行日志 (0)", objectName="footerToggle")
        self.b_log_toggle.setIcon(icons.icon("chevron_up", theme.TEXT_SECONDARY, 12))
        self.b_log_toggle.setIconSize(QSize(12, 12))
        self.b_log_toggle.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.b_log_toggle.clicked.connect(self._toggle_log_drawer)
        fl.addWidget(self.b_log_toggle)
        root.addWidget(footer)

        # ---- 非 Windows 平台功能禁用 ----
        if sys.platform != 'win32':
            disabled = (self.b_admission,) if self._capture_available else (
                self.b_window, self.b_admission, self.card_watch, self.card_mark,
                self.card_shot, self.e_interval, self.e_threshold,
                self.e_region, self.e_note, self.cb_analysis, *self.quick_tag_buttons,
            )
            for widget in disabled:
                widget.setEnabled(False)
                widget.setToolTip('此功能尚未接入当前平台')

    def _build_tools_popover(self):
        self.tools_popover = QFrame(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.tools_popover.setObjectName("popoverPanel")
        self.tools_popover.setFixedWidth(226)
        lay = QVBoxLayout(self.tools_popover)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(2)

        def add_group(title: str):
            lbl = QLabel(title, objectName="sectionLabel")
            lbl.setContentsMargins(10, 4, 8, 2)
            lay.addWidget(lbl)

        def add_item(icon_name: str, text: str, slot, *, accessible: str | None = None):
            btn = ActionButton("  " + text)
            btn.setObjectName("menuItem")
            btn.setIcon(icons.icon(icon_name, theme.TEXT_SECONDARY, 15))
            btn.setIconSize(QSize(15, 15))
            if accessible:
                btn.setAccessibleName(accessible)

            def wrapped():
                self.tools_popover.hide()
                slot()

            btn.clicked.connect(wrapped)
            lay.addWidget(btn)
            return btn

        def add_div():
            d = QFrame()
            d.setFixedHeight(1)
            d.setStyleSheet(f"background: {theme.BORDER}; margin: 4px 6px;")
            lay.addWidget(d)

        add_group("日常辅助")
        self.b_window = add_item("search", "检测游戏窗口", lambda: self._run(self._check_window))
        self.b_menu_shot = add_item("camera", "存一张普通截图", self._trigger_capture)
        self.b_saves = add_item("database", "查看存档快照", lambda: self._run(self._list_saves))
        self.b_open_data = add_item("folder", "打开数据目录", self._open_data)

        add_div()
        add_group("配置管理")
        self.b_new_profile = add_item("plus", "手动新建配置…", self._new_profile)
        self.b_edit_profile = add_item("edit", "编辑当前配置…", self._edit_profile)
        self.b_del_profile = add_item("trash", "删除当前配置", self._delete_current_profile)

        add_div()
        add_group("自动化与高级")
        self.b_suite = add_item("layers", "多路线回归", self._route_suite, accessible="多路线回归")
        self.b_admission = add_item("cpu", "AI 后台接入", self._game_admission)

    def _setup_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+M"), self, activated=lambda: self._trigger_mark(""))
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, activated=self._trigger_capture)

    def eventFilter(self, obj, event):
        if obj is self.e_note and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.mark_composer.setProperty("focused", event.type() == QEvent.Type.FocusIn)
            self.mark_composer.style().unpolish(self.mark_composer)
            self.mark_composer.style().polish(self.mark_composer)
        return super().eventFilter(obj, event)

    # ---------------- 拖放 .exe 自动建档 ----------------
    def _extract_dropped_exe(self, event) -> Path | None:
        if not event.mimeData().hasUrls():
            return None
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_file() and (sys.platform != "win32" or p.suffix.lower() == ".exe"):
                    return p
        return None

    def _set_drop_highlight(self, active: bool):
        self.dropzone.setProperty("dragover", active)
        self.dropzone.style().unpolish(self.dropzone)
        self.dropzone.style().polish(self.dropzone)

    def dragEnterEvent(self, event):
        if self._extract_dropped_exe(event) is not None:
            self._set_drop_highlight(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_drop_highlight(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_drop_highlight(False)
        exe = self._extract_dropped_exe(event)
        if exe is not None:
            event.acceptProposedAction()
            self._load_or_create_from_exe(exe)

    # ---------------- UI 交互辅助 ----------------
    def _toggle_params(self):
        vis = not self.param_ribbon.isVisible()
        self.param_ribbon.setVisible(vis)
        self.b_params.setProperty("active", vis)
        self.b_params.style().unpolish(self.b_params)
        self.b_params.style().polish(self.b_params)

    def _toggle_tools_popover(self):
        if self.tools_popover.isVisible():
            self.tools_popover.hide()
            return
        pos = self.b_tools.mapToGlobal(QPoint(self.b_tools.width() - self.tools_popover.width(), self.b_tools.height() + 4))
        self.tools_popover.move(pos)
        self.tools_popover.show()

    def _toggle_log_drawer(self):
        vis = not self.txt.isVisible()
        self.txt.setVisible(vis)
        self.b_log_toggle.setText(f"运行日志 ({self._log_count})")
        self.b_log_toggle.setIcon(icons.icon("chevron" if vis else "chevron_up", theme.TEXT_SECONDARY, 12))

    def _sync_ui_state(self):
        has_profile = self.profile is not None
        self.stage_stack.setCurrentIndex(1 if has_profile else 0)
        self.setWindowTitle(f"GameQA Kit · {self.profile.name}" if has_profile else "GameQA Kit · 盯屏巡检")
        can_capture = has_profile and self._capture_available
        self.card_watch.setEnabled(can_capture and not self._watch_busy)
        self.card_mark.setEnabled(can_capture)
        self.card_shot.setEnabled(can_capture)
        self.b_menu_shot.setEnabled(can_capture)
        self.e_note.setEnabled(can_capture)
        for btn in self.quick_tag_buttons:
            btn.setEnabled(can_capture)
        self.b_events.setEnabled(has_profile)
        self.card_report.setEnabled(has_profile)
        self.b_edit_profile.setEnabled(has_profile)
        self.b_del_profile.setEnabled(has_profile)
        self.b_saves.setEnabled(has_profile)
        self.b_open_data.setEnabled(has_profile)
        self.b_window.setEnabled(can_capture)

    # ---------------- 基础设施 ----------------
    def _log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self.txt.appendPlainText(f"[{ts}] {msg}")
        self._log_count += 1
        self.lb_status.setText(f"{ts}  {msg}")
        self.b_log_toggle.setText(f"运行日志 ({self._log_count})")

    def _run(self, fn):
        def worker():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self.sig.log.emit(f"错误：{e}")
        threading.Thread(target=worker, daemon=True).start()

    def _need_profile(self):
        if not self.profile:
            raise RuntimeError("请先点击「选游戏 EXE」或拖入游戏程序")
        return self.profile

    def _parse_region(self):
        s = self.e_region.text().strip()
        return [int(x) for x in s.split(",")] if s else None

    # ---------------- 胶片缩略图轨 ----------------
    def _clear_filmstrip(self):
        self._recent_frames.clear()
        self._selected_frame_idx = -1
        self._rebuild_filmstrip()
        self.lb_thumb.clear_image("开始盯屏或标记疑点后，这里会实时显示游戏画面")
        self.lb_frame_caption.setText("等待画面留证")
        self.lb_frame_flag.setVisible(False)

    def _on_capture_ready(self, profile, path, note, flagged):
        if profile is self.profile and not self._closing:
            self._on_new_thumb(path, note, flagged)

    def _on_new_thumb(self, path: str, note: str, flagged: bool):
        item = {
            "path": path,
            "note": note,
            "flagged": flagged,
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        # 去重同一路径
        self._recent_frames = [f for f in self._recent_frames if f["path"] != path]
        self._recent_frames.insert(0, item)
        self._recent_frames = self._recent_frames[:12]
        self._select_frame(0)

    def _select_frame(self, idx: int):
        if not 0 <= idx < len(self._recent_frames):
            return
        self._selected_frame_idx = idx
        item = self._recent_frames[idx]
        self._show_thumb(item["path"])
        fname = Path(item["path"]).name
        self.lb_frame_caption.setText(f"{item['time']} · {fname}")
        if item["flagged"]:
            self.lb_frame_flag.setText(f"疑点 · {item['note']}" if item["note"] else "已标记疑点")
            self.lb_frame_flag.setVisible(True)
        else:
            self.lb_frame_flag.setVisible(False)
        self._rebuild_filmstrip()

    def _rebuild_filmstrip(self):
        while self.film_layout.count() > 1:
            child = self.film_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
        for idx, item in enumerate(self._recent_frames):
            btn = QPushButton()
            btn.setObjectName("thumbBtn")
            btn.setFixedSize(94, 52)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("active", idx == self._selected_frame_idx)
            btn.setProperty("flagged", item["flagged"])
            btn.setToolTip(f"{item['time']}  {item['note'] or Path(item['path']).name}")
            pm = QPixmap()
            try:
                pm.loadFromData(Path(item["path"]).read_bytes())
            except OSError:
                pass
            if not pm.isNull():
                scaled = pm.scaled(90, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                btn.setIcon(icons.QIcon(scaled))
                btn.setIconSize(QSize(90, 48))
            btn.clicked.connect(lambda checked=False, i=idx: self._select_frame(i))
            self.film_layout.insertWidget(idx, btn)
        marks = sum(1 for f in self._recent_frames if f["flagged"])
        self.lb_film_summary.setText(f"最近 {len(self._recent_frames)} 帧 · {marks} 标记")

    def _latest_watch_image(self, profile) -> Path | None:
        watch_dir = _watch._active_watch_dir(profile.state_dir, profile.watch_dir)
        if not watch_dir or not watch_dir.is_dir():
            return None
        pngs = [p for p in watch_dir.glob("*.png") if p.is_file()]
        return max(pngs, key=lambda p: p.stat().st_mtime_ns, default=None)

    # ---------------- 动作 ----------------
    def _game_admission(self):
        require_windows('AI 后台接入')
        from .admission_gui import AdmissionDialog
        AdmissionDialog(self).exec()

    def _route_suite(self):
        from .suite_gui import SuiteDialog
        SuiteDialog(self).exec()

    def _refresh_profiles(self):
        self.cb_profile.clear()
        self.cb_profile.setPlaceholderText("未选择游戏")
        self.cb_profile.addItems(_profile.list_profiles())
        self._restore_selection()

    def _restore_selection(self):
        index = self.cb_profile.findText(self.profile.name) if self.profile else -1
        self.cb_profile.setCurrentIndex(index)

    def _restore_last_profile(self):
        names = _profile.list_profiles()
        if not names:
            return
        last = _profile.load_last_profile_name()
        target = last if last in names else None
        if target:
            self.cb_profile.blockSignals(True)
            self.cb_profile.setCurrentText(target)
            self.cb_profile.blockSignals(False)
            self._load_profile()

    def _on_profile_activated(self):
        self._load_profile()

    def _pick_game_exe(self):
        if not self._profile_editable():
            return
        fp, _ = QFileDialog.getOpenFileName(
            self, "选择游戏可执行文件 (.exe)", "",
            "游戏可执行文件 (*.exe);;所有文件 (*.*)",
        )
        if fp:
            self._load_or_create_from_exe(Path(fp))

    def _load_or_create_from_exe(self, exe_path: Path):
        if not self._profile_editable():
            return
        try:
            prof, created = _profile.create_or_load_from_exe(exe_path)
            self._refresh_profiles()
            self.cb_profile.blockSignals(True)
            self.cb_profile.setCurrentText(prof.name)
            self.cb_profile.blockSignals(False)
            self.profile = prof
            self._owns_watch = False
            self._last_warning = self._last_error = ""
            self._last_saved_count = -1
            self._clear_filmstrip()
            self._sync_ui_state()
            self._poll_watch()
            action = "已自动创建并加载" if created else "已复用已有配置"
            self._log(f"{action}：{prof.name}（{Path(prof.exe_path or prof.proc).name}）")
        except Exception as exc:  # noqa: BLE001
            self._log(f"无法从 EXE 创建配置：{exc}")

    def _load_profile(self) -> bool:
        try:
            if self._watch_busy:
                self._log("请等待当前盯屏操作完成，再切换配置")
                return False
            if self.profile and sessions.watch_status(self.profile)["running"]:
                self._log("请先停止当前会话，再切换 profile")
                return False
            name = self.cb_profile.currentText()
            if not name:
                return False
            loaded = _profile.load_profile(name)
            if loaded.name != name:
                raise ValueError("配置名称与文件名不一致，请检查配置文件")
            self.profile = loaded
            _profile.save_last_profile_name(loaded.name)
            self._owns_watch = False
            self._last_warning = self._last_error = ""
            self._last_saved_count = -1
            self._clear_filmstrip()
            self._sync_ui_state()
            self._poll_watch()
            self._log(f"加载 profile：{name}（proc={self.profile.proc}）")
            return True
        except Exception as e:  # noqa: BLE001
            self._log(f"加载失败：{e}")
            return False
        finally:
            self._restore_selection()

    def _profile_editable(self):
        try:
            busy = self._watch_running or self._watch_busy or (
                self.profile and sessions.watch_status(self.profile).get("running"))
        except Exception as exc:
            self._log(f"无法确认盯屏状态，暂不修改配置：{exc}")
            return False
        if busy:
            self._log("请先停止当前盯屏，再修改游戏配置")
        return not busy

    def _new_profile(self):
        if not self._profile_editable():
            return
        dlg = ProfileDialog(self)
        if dlg.exec():
            if not self._profile_editable():
                return
            try:
                p = dlg.result_profile()
                _profile.save_profile(p)
                self._refresh_profiles()
                self.cb_profile.blockSignals(True)
                self.cb_profile.setCurrentText(p.name)
                self.cb_profile.blockSignals(False)
                if self._load_profile():
                    self.profile = p
                    self._sync_ui_state()
                    self._log(f"已创建 profile：{p.name}")
            except Exception as e:  # noqa: BLE001
                self._log(f"创建失败：{e}")

    def _edit_profile(self):
        if not self._profile_editable():
            return
        name = self.profile.name if self.profile else self.cb_profile.currentText()
        if not name or name == "未选择游戏":
            self._log("请先选中一个 profile 再编辑")
            return
        try:
            cur = _profile.load_profile(name)
        except Exception as e:  # noqa: BLE001
            self._log(f"读取失败：{e}")
            return
        dlg = ProfileDialog(self, existing=cur)
        if dlg.exec():
            if not self._profile_editable():
                return
            try:
                p = dlg.result_profile()
                _profile.save_profile(p)
                self._refresh_profiles()
                self.cb_profile.blockSignals(True)
                self.cb_profile.setCurrentText(p.name)
                self.cb_profile.blockSignals(False)
                if self._load_profile():
                    self.profile = p
                    self._sync_ui_state()
                    self._log(f"已保存 profile：{p.name}")
            except Exception as e:  # noqa: BLE001
                self._log(f"保存失败：{e}")

    def _delete_current_profile(self):
        if not self._profile_editable() or not self.profile:
            return
        name = self.profile.name
        ans = QMessageBox.question(
            self, "删除游戏配置",
            f"确定删除配置「{name}」吗？（不会删除已保存的截图与存档数据）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            _profile.delete_profile(name)
            self.profile = None
            self._clear_filmstrip()
            self._refresh_profiles()
            self._sync_ui_state()
            self._log(f"已删除配置：{name}")
        except Exception as exc:  # noqa: BLE001
            self._log(f"删除失败：{exc}")

    def _check_window(self):
        p = self._need_profile()
        try:
            hwnd = win32.find_profile_window(p)
            info = win32.window_info(hwnd)
            self.sig.log.emit(f"窗口就绪 hwnd={hwnd} 客户区={info['client']} "
                              f"{'(被前台遮挡)' if info['occluded_by_foreground'] else '(前台)'}")
        except Exception as e:  # noqa: BLE001
            self.sig.log.emit(f"未找到游戏窗口：{e}")

    def _set_watch_state(self, running):
        if running:
            self.lb_watch.setText("● 盯屏中")
            self.lb_watch.setObjectName("badgeLive")
            self.card_watch.setObjectName("btnRose")
            self.card_watch.setIcon(icons.icon("stop", "#ffffff", 13))
            self.card_watch.setText("停止盯屏")
            self.card_watch.setAccessibleName("停止盯屏")
        else:
            self.lb_watch.setText("● 未运行")
            self.lb_watch.setObjectName("badgeIdle")
            self.card_watch.setObjectName("btnTeal")
            self.card_watch.setIcon(icons.icon("play", "#ffffff", 13))
            self.card_watch.setText("开始盯屏")
            self.card_watch.setAccessibleName("开始盯屏")
        for w in (self.lb_watch, self.card_watch):
            w.style().unpolish(w)
            w.style().polish(w)

    def _toggle_watch(self):
        if not self._capture_available:
            self._log('此平台的游戏窗口采集尚未接入')
            return
        if self._watch_busy:
            return
        try:
            p = self._need_profile()
            stopping = self._watch_running
            options = {} if stopping else dict(
                interval=float(self.e_interval.text() or 2.0),
                threshold=int(self.e_threshold.text() or 4),
                region=self._parse_region(),
                analysis_mode=self.cb_analysis.currentData(),
            )
            if not stopping:
                _watch.validate_options(**options)
            self._watch_busy = True
            self.cb_profile.setEnabled(False)
            self.card_watch.setEnabled(False)
            self._log("正在停止盯屏…" if stopping else "正在启动后台盯屏…")

            def action():
                try:
                    result = sessions.stop_watch(p) if stopping else sessions.start_watch(p, **options)
                    result["_owner"] = not stopping and not result.get("already_running", False)
                    if self._closing and result["_owner"]:
                        sessions.stop_watch(p)
                except Exception as exc:
                    result = {"error": str(exc)}
                if not self._closing:
                    self.sig.watch_result.emit(result)

            threading.Thread(target=action, name="GameQA-Control", daemon=False).start()
        except Exception as exc:
            self._log(f"无法开始盯屏：{exc}")

    def _watch_result(self, result):
        self._watch_busy = False
        if "error" in result:
            self._log(f"盯屏错误：{result['error']}")
            self.card_watch.setEnabled(self._capture_available and self.profile is not None)
            return
        if result.get("_owner"):
            self._owns_watch = True
        self._apply_stats(result)

    def _poll_watch(self):
        if self.profile and not self._closing:
            self._apply_stats(sessions.watch_status(self.profile))

    def _apply_stats(self, result):
        if self.profile is not None and self.stage_stack.currentIndex() == 0:
            self._sync_ui_state()
        self._watch_running = result.get("running", False)
        self._set_watch_state(self._watch_running)
        stopping = result.get("watch") == "stopping"
        can_capture = self._capture_available and self.profile is not None
        self.card_watch.setEnabled(can_capture and not self._watch_busy and not stopping)
        if stopping:
            self.card_watch.setText("停止中")
            self.card_watch.setAccessibleName("停止中")
        self.cb_profile.setEnabled(not (self._watch_running or self._watch_busy or stopping))
        self.cb_analysis.setEnabled(self._capture_available and not self._watch_running and not self._watch_busy)

        suspects = result.get("suspects", 0)
        self.b_events.setText(f"待复核 ({suspects})" if suspects else "待复核")

        counts = "  ·  ".join(f"{label} {result.get(key, 0)}" for label, key in (
            ("采集", "captured"), ("留图", "saved"), ("分析", "analyzed"),
            ("疑点", "suspects"), ("分析丢帧", "dropped"), ("积压", "queue_depth")))
        warning = result.get("analysis_warning", "")
        error = result.get("last_error", "")
        suffix = ("\n降级：" + warning) if warning else ""
        if error:
            suffix += "\n最近错误：" + error
        self.lb_stats.setText(counts + suffix)
        if warning and warning != self._last_warning:
            self._log(f"分析降级：{warning}")
        if error and error != self._last_error:
            self._log(error)
        self._last_warning, self._last_error = warning, error

        saved = result.get("saved", 0)
        if self.profile and saved > 0 and saved != self._last_saved_count:
            self._last_saved_count = saved
            latest = self._latest_watch_image(self.profile)
            if latest is not None:
                self._on_new_thumb(str(latest), "自动留证", False)

    def _show_events(self):
        try:
            SuspectDialog(self._need_profile(), self).exec()
        except Exception as exc:
            self._log(f"无法查看疑点：{exc}")

    def _trigger_mark(self, tag: str = ""):
        if not self._capture_available:
            return
        try:
            p = self._need_profile()
        except Exception as exc:
            self._log(f"错误：{exc}")
            return
        typed = self.e_note.text().strip()
        note = f"[{tag}] {typed}".strip() if tag and typed else (tag or typed)
        self.e_note.clear()
        self._run(lambda: self._mark(p, note))

    def _mark(self, p=None, note: str | None = None):
        p = p or self._need_profile()
        final_note = self.e_note.text().strip() if note is None else note
        r = _watch.mark(
            final_note, p.proc, p.state_dir, p.watch_dir,
            title_substr=p.title_substr, exe_path=p.exe_path,
            target_pid=win32.profile_target(p)["pid"],
            **({'target_source': win32.find_profile_window(p)} if sys.platform == 'darwin' else {}),
        )
        label = f"已标记疑点：{r['marked']}" + (f"（{final_note}）" if final_note else "")
        self.sig.log.emit(label)
        self.sig.thumb.emit(p, r["marked"], final_note, True)

    def _trigger_capture(self):
        if not self._capture_available:
            return
        try:
            p = self._need_profile()
            region = self._parse_region()
        except Exception as exc:
            self._log(f"错误：{exc}")
            return
        self._run(lambda: self._capture(p, region))

    def _capture(self, p=None, region=None):
        p = p or self._need_profile()
        hwnd = win32.find_profile_window(p)
        p.shots_dir.mkdir(parents=True, exist_ok=True)
        out = p.shots_dir / f"shot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
        win32.capture(hwnd, out, region=region)
        self.sig.log.emit(f"普通截图：{out}")
        self.sig.thumb.emit(p, str(out), "普通截图", False)

    def _report(self):
        p = self._need_profile()
        r = _watch.watch_report(p.state_dir, p.watch_dir)
        self.sig.log.emit(f"复核日志：{r['report']}（画面 {r['frames']} 标记 {r['marks']} 自动疑点 {r['suspects']}）")

    def _list_saves(self):
        p = self._need_profile()
        rows = _saves.list_saves(p.saves_dir)
        self.sig.log.emit(f"快照 {len(rows)} 个：" + ", ".join(x["name"] for x in rows[:20]))

    def _open_data(self):
        if not self.profile:
            return
        d = self.profile.data_path
        d.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(d.resolve()))):
            self._log(f"无法打开数据目录，请手动访问：{d}")

    def _show_thumb(self, path):
        if not self.lb_thumb.set_pixmap_from_path(path):
            self.lb_thumb.clear_image("预览失败")

    def closeEvent(self, e):
        self._closing = True
        self.watch_timer.stop()
        if self.profile and self._owns_watch:
            try:
                sessions.stop_watch(self.profile)
            except Exception as exc:
                self._log(f"停止请求失败：{exc}")
        super().closeEvent(e)


def main():
    # 全局异常钩子：防止任何槽函数未捕获异常触发 Qt abort 导致闪退
    def _hook(exc_type, exc, tb):
        import traceback
        traceback.print_exception(exc_type, exc, tb)
    sys.excepthook = _hook
    app = QApplication(sys.argv)
    app.setWindowIcon(icons.app_icon())
    window = App()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
