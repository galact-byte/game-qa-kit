#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Frost 浅色桌面端视觉体系与共享控件（PyQt6 统一 QSS + 自适应图像视图）。"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QGuiApplication, QPixmap
from PyQt6.QtWidgets import QLabel, QSizePolicy

from . import icons

# Frost 浅色设计令牌（建筑灰白画布 + 纯白功能带 + 深青主色 + 告警玫红）
BG = "#f1f5f9"
SURFACE = "#ffffff"
SURFACE_SUBTLE = "#f8fafc"
SURFACE_RECESSED = "#e8eef5"
BORDER = "#dbe3ec"
BORDER_STRONG = "#cbd5e1"

TEXT = "#0f172a"
TEXT_SECONDARY = "#475569"
TEXT_MUTED = "#64748b"

PRIMARY = "#0f766e"
PRIMARY_HOVER = "#0d625b"
PRIMARY_TINT = "#f0fdfa"
PRIMARY_BORDER = "#99f6e4"

ACCENT = "#e11d48"
ACCENT_HOVER = "#be123c"
ACCENT_TINT = "#fff1f2"
ACCENT_BORDER = "#fecdd3"

INK_BTN = "#0f172a"
INK_BTN_HOVER = "#1e293b"

# 兼容旧导出名
SURFACE_CARD = SURFACE
TEXT_PRIMARY = TEXT
BRAND = PRIMARY


def build_qss() -> str:
    """生成全应用统一的 Frost 浅色样式表。"""
    chevron = icons.save_png("chevron", "#64748b", 24) if QGuiApplication.instance() is not None else ""
    chevron_rule = (
        f'QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}'
        if chevron
        else "QComboBox::down-arrow { width: 10px; height: 10px; }"
    )
    return f"""
* {{
    font-family: "HarmonyOS Sans SC", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
    color: {TEXT};
}}

QMainWindow, QDialog {{
    background: {BG};
}}

QWidget#centralRoot {{
    background: {BG};
}}

QLabel {{
    background: transparent;
}}

QLabel#h1 {{
    font-size: 15px;
    font-weight: 700;
    color: {TEXT};
}}

QLabel#dialogTitle {{
    font-size: 17px;
    font-weight: 700;
    color: {TEXT};
}}

QLabel#muted, QLabel#hint, QLabel#sub {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}

QLabel#sectionLabel {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
}}

QLabel#mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    color: {TEXT_SECONDARY};
}}

/* ---- Band 1: 顶部统一工作栏 ---- */
QFrame#studioHeader {{
    background: {SURFACE};
    border-bottom: 1px solid {BORDER};
}}

QFrame#paramRibbon {{
    background: {SURFACE_SUBTLE};
    border-bottom: 1px solid {BORDER};
}}

QFrame#commandDeck {{
    background: {SURFACE};
    border-top: 1px solid {BORDER};
}}

QFrame#statusFooter {{
    background: {SURFACE_SUBTLE};
    border-top: 1px solid {BORDER};
}}

QFrame#panel, QFrame#cardBox {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}

/* ---- 居中取景画布与空态拖放区 ---- */
QFrame#viewportFrame {{
    background: #0f172a;
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
}}

QLabel#viewportCaption {{
    background: rgba(15, 23, 42, 0.85);
    color: #e2e8f0;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 5px;
    padding: 3px 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
}}

QLabel#viewportFlag {{
    background: rgba(225, 29, 72, 0.92);
    color: #ffffff;
    border-radius: 5px;
    padding: 3px 9px;
    font-size: 11.5px;
    font-weight: 600;
}}

QFrame#dropzone {{
    background: {SURFACE};
    border: 1.5px dashed #b8c4d4;
    border-radius: 10px;
}}

QFrame#dropzone[dragover="true"] {{
    background: {PRIMARY_TINT};
    border: 2px dashed {PRIMARY};
}}

QFrame#dropIconBox {{
    background: {BG};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}

QLabel#emptyTitle {{
    font-size: 16px;
    font-weight: 700;
    color: {TEXT};
}}

QLabel#emptyDesc {{
    font-size: 13px;
    color: {TEXT_SECONDARY};
}}

/* ---- 胶片缩略图轨 ---- */
QPushButton#thumbBtn {{
    background: #0f172a;
    border: 2px solid {BORDER};
    border-radius: 6px;
    padding: 0;
}}

QPushButton#thumbBtn:hover {{
    border-color: #94a3b8;
}}

QPushButton#thumbBtn[active="true"] {{
    border: 2px solid {PRIMARY};
}}

QPushButton#thumbBtn[flagged="true"] {{
    border-top: 3px solid {ACCENT};
}}

/* ---- 统一标记输入复合栏 ---- */
QFrame#markComposer {{
    background: {SURFACE_SUBTLE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
}}

QFrame#markComposer[focused="true"] {{
    background: {SURFACE};
    border: 1.5px solid {PRIMARY};
}}

QLineEdit#markInput {{
    background: transparent;
    border: none;
    padding: 4px 6px;
    font-size: 13px;
    color: {TEXT};
}}

QLineEdit#markInput:disabled {{
    color: {TEXT_MUTED};
    background: transparent;
}}

QPushButton#qtag {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 3px 8px;
    min-height: 24px;
    font-size: 11.5px;
    font-weight: 600;
    color: {TEXT_SECONDARY};
}}

QPushButton#qtag:hover {{
    background: {PRIMARY_TINT};
    border-color: {PRIMARY};
    color: {PRIMARY};
}}

QPushButton#qtag:disabled {{
    color: #94a3b8;
    background: {SURFACE_SUBTLE};
    border-color: {BORDER};
}}

/* ---- 按钮体系（圆角 ≤ 8px，无大胶囊） ---- */
QPushButton {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
    padding: 6px 12px;
    min-height: 30px;
    font-weight: 600;
    color: {TEXT};
}}

QPushButton:hover {{
    background: {SURFACE_SUBTLE};
    border-color: #94a3b8;
}}

QPushButton:focus {{
    border: 1.5px solid {PRIMARY};
}}

QPushButton:disabled {{
    color: #94a3b8;
    background: {SURFACE_SUBTLE};
    border-color: {BORDER};
}}

QPushButton#primary, QPushButton#btnTeal {{
    background: {PRIMARY};
    border: 1px solid {PRIMARY};
    color: #ffffff;
}}

QPushButton#primary:hover, QPushButton#btnTeal:hover {{
    background: {PRIMARY_HOVER};
    border-color: {PRIMARY_HOVER};
}}

QPushButton#primary:disabled, QPushButton#btnTeal:disabled {{
    background: #99c4c0;
    border-color: #99c4c0;
    color: #ffffff;
}}

QPushButton#btnRose, QPushButton#danger {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: #ffffff;
}}

QPushButton#btnRose:hover, QPushButton#danger:hover {{
    background: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}

QPushButton#btnRose:disabled, QPushButton#danger:disabled {{
    background: #f3a6b6;
    border-color: #f3a6b6;
    color: #ffffff;
}}

QPushButton#btnMark {{
    background: {INK_BTN};
    border: 1px solid {INK_BTN};
    color: #ffffff;
    padding: 6px 14px;
}}

QPushButton#btnMark:hover {{
    background: {INK_BTN_HOVER};
    border-color: {INK_BTN_HOVER};
}}

QPushButton#btnMark:disabled {{
    background: #94a3b8;
    border-color: #94a3b8;
    color: #ffffff;
}}

QPushButton#btnGhost, QPushButton#ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {TEXT_SECONDARY};
    padding: 5px 10px;
}}

QPushButton#btnGhost:hover, QPushButton#ghost:hover {{
    background: {BG};
    color: {TEXT};
}}

QPushButton#btnGhost[active="true"] {{
    background: {PRIMARY_TINT};
    border: 1px solid {PRIMARY_BORDER};
    color: {PRIMARY};
}}

QPushButton#hudBtn {{
    background: rgba(15, 23, 42, 0.78);
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 6px;
    color: #f8fafc;
    padding: 4px 10px;
    min-height: 24px;
    font-size: 11.5px;
    font-weight: 500;
}}

QPushButton#hudBtn:hover {{
    background: rgba(15, 23, 42, 0.94);
    border-color: rgba(255, 255, 255, 0.32);
}}

QPushButton#hudBtn:disabled {{
    background: rgba(15, 23, 42, 0.45);
    color: #94a3b8;
}}

QPushButton#linkBtn {{
    background: transparent;
    border: none;
    color: {PRIMARY};
    font-weight: 600;
    padding: 2px 4px;
    min-height: 20px;
}}

QPushButton#linkBtn:hover {{
    text-decoration: underline;
}}

QPushButton#footerToggle {{
    background: transparent;
    border: none;
    border-radius: 4px;
    color: {TEXT_SECONDARY};
    font-size: 11.5px;
    font-weight: 600;
    padding: 2px 6px;
    min-height: 20px;
}}

QPushButton#footerToggle:hover {{
    background: {BG};
    color: {TEXT};
}}

/* ---- 弹出工具菜单 ---- */
QFrame#popoverPanel {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
}}

QPushButton#menuItem {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 7px 10px;
    min-height: 28px;
    text-align: left;
    font-weight: 500;
    color: {TEXT};
}}

QPushButton#menuItem:hover {{
    background: {BG};
}}

QPushButton#menuItem:disabled {{
    color: #94a3b8;
    background: transparent;
}}

/* ---- 输入框与下拉框 ---- */
QLineEdit, QComboBox {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
    padding: 5px 9px;
    min-height: 24px;
    color: {TEXT};
}}

QLineEdit:focus, QComboBox:focus {{
    border: 1.5px solid {PRIMARY};
}}

QLineEdit:disabled, QComboBox:disabled {{
    background: {SURFACE_SUBTLE};
    border-color: {BORDER};
    color: {TEXT_MUTED};
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
    subcontrol-origin: padding;
    subcontrol-position: center right;
}}

{chevron_rule}

QComboBox QAbstractItemView {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
    padding: 4px;
    outline: none;
    selection-background-color: {PRIMARY_TINT};
    selection-color: {PRIMARY};
}}

/* ---- 文本区、列表、树与标签页 ---- */
QPlainTextEdit {{
    background: {SURFACE_SUBTLE};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    color: {TEXT_SECONDARY};
}}

QPlainTextEdit#logDrawer {{
    background: {SURFACE_SUBTLE};
    border: none;
    border-top: 1px solid {BORDER};
    border-radius: 0;
    padding: 6px 12px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11.5px;
    color: {TEXT_SECONDARY};
}}

QListWidget, QTreeWidget {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 4px;
    outline: none;
}}

QListWidget::item {{
    padding: 8px 10px;
    border-radius: 6px;
    border: 1px solid transparent;
    margin-bottom: 3px;
}}

QListWidget::item:hover {{
    background: {SURFACE_SUBTLE};
}}

QListWidget::item:selected {{
    background: {PRIMARY_TINT};
    border: 1px solid {PRIMARY_BORDER};
    color: {TEXT};
}}

QHeaderView::section {{
    background: {SURFACE_SUBTLE};
    color: {TEXT_SECONDARY};
    font-weight: 600;
    font-size: 12px;
    padding: 6px 10px;
    border: none;
    border-bottom: 1px solid {BORDER};
}}

QTabWidget::pane {{
    border: 1px solid {BORDER};
    border-radius: 8px;
    background: {SURFACE};
    top: -1px;
}}

QTabBar::tab {{
    background: transparent;
    color: {TEXT_SECONDARY};
    font-weight: 600;
    padding: 9px 16px;
    margin-right: 4px;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}}

QTabBar::tab:hover {{
    color: {TEXT};
    background: {SURFACE_SUBTLE};
}}

QTabBar::tab:selected {{
    background: {SURFACE};
    color: {PRIMARY};
    border-color: {BORDER};
}}

QScrollArea {{
    border: none;
    background: transparent;
}}

QLabel#evidence {{
    background: #0f172a;
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    color: #94a3b8;
}}

QLabel#badgeLive {{
    background: {ACCENT_TINT};
    color: {ACCENT};
    border: 1px solid {ACCENT_BORDER};
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11.5px;
    font-weight: 700;
}}

QLabel#badgeIdle {{
    background: {SURFACE_SUBTLE};
    color: {TEXT_SECONDARY};
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11.5px;
    font-weight: 600;
}}

QLabel#badgeTeal {{
    background: {PRIMARY_TINT};
    color: {PRIMARY};
    border: 1px solid {PRIMARY_BORDER};
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11.5px;
    font-weight: 600;
}}

QCheckBox {{
    spacing: 7px;
    color: {TEXT};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1.5px solid {BORDER_STRONG};
    border-radius: 4px;
    background: {SURFACE};
}}

QCheckBox::indicator:checked {{
    background: {PRIMARY};
    border-color: {PRIMARY};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}

QScrollBar::handle:vertical {{
    background: #cbd5e1;
    border-radius: 4px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background: #94a3b8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    height: 0;
    width: 0;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 0 2px;
}}

QScrollBar::handle:horizontal {{
    background: #cbd5e1;
    border-radius: 4px;
    min-width: 28px;
}}
"""


class ScalableImageView(QLabel):
    """按比例无裁切自适应缩放的图片视图；窗口缩放时重绘，支持内存字节加载避免缓存。"""

    def __init__(self, placeholder: str = "", *, dark_stage: bool = True, parent=None):
        super().__init__(placeholder, parent)
        self._original = QPixmap()
        self._placeholder = placeholder
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        if dark_stage:
            self.setObjectName("evidence")

    def set_pixmap_from_path(self, path: str | Path) -> bool:
        try:
            raw = Path(path).read_bytes()
        except OSError:
            return self.set_pixmap_from_bytes(b"")
        return self.set_pixmap_from_bytes(raw)

    def set_pixmap_from_bytes(self, data: bytes) -> bool:
        pm = QPixmap()
        if data:
            pm.loadFromData(data)
        if pm.isNull():
            self._original = QPixmap()
            super().setPixmap(QPixmap())
            if self._placeholder:
                self.setText(self._placeholder)
            return False
        self._original = pm
        self._apply_scaled()
        return True

    def clear_image(self, text: str | None = None) -> None:
        self._original = QPixmap()
        super().setPixmap(QPixmap())
        self.setText(self._placeholder if text is None else text)

    def has_image(self) -> bool:
        return not self._original.isNull()

    def _apply_scaled(self) -> None:
        if self._original.isNull():
            return
        target = self.size()
        if target.width() < 24 or target.height() < 24:
            target = QSize(max(target.width(), 480), max(target.height(), 270))
        scaled = self._original.scaled(
            target,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        super().setPixmap(scaled)

    def resizeEvent(self, event):
        if not self._original.isNull():
            self._apply_scaled()
        if event is not None:
            super().resizeEvent(event)
