#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""高 DPI 线性图标与应用微标（内联矢量 SVG，零外部资源依赖）。"""
from __future__ import annotations

from PyQt6.QtCore import QByteArray, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

# 描边类图标（fill=none, stroke=color）
_STROKE = {
    "viewfinder": '<path d="M4 8V6a2 2 0 0 1 2-2h2"/><path d="M16 4h2a2 2 0 0 1 2 2v2"/><path d="M20 16v2a2 2 0 0 1-2 2h-2"/><path d="M8 20H6a2 2 0 0 1-2-2v-2"/><circle cx="12" cy="12" r="3.2"/>',
    "eye": '<circle cx="12" cy="12" r="3"/><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/>',
    "search": '<circle cx="11" cy="11" r="7.5"/><line x1="20.5" y1="20.5" x2="16.4" y2="16.4"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8.5" cy="9.2" r="1.4"/><path d="M21 15.5l-4.8-4.8L5.5 20"/>',
    "camera": '<path d="M22 18a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h3.2l1.6-2.4A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.2.6L16.8 7H20a2 2 0 0 1 2 2z"/><circle cx="12" cy="13.5" r="3.5"/>',
    "file": '<path d="M14 2.5H6.5a2 2 0 0 0-2 2v15a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V8z"/><polyline points="14 2.5 14 8 19.5 8"/><line x1="15.5" y1="13" x2="8.5" y2="13"/><line x1="15.5" y1="17" x2="8.5" y2="17"/>',
    "database": '<ellipse cx="12" cy="5.5" rx="8.5" ry="3"/><path d="M20.5 12c0 1.66-3.8 3-8.5 3s-8.5-1.34-8.5-3"/><path d="M3.5 5.5v13c0 1.66 3.8 3 8.5 3s8.5-1.34 8.5-3v-13"/>',
    "folder": '<path d="M21.5 18.5a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h4.8l2 2.5h8.2a2 2 0 0 1 2 2z"/>',
    "folder_plus": '<path d="M21.5 18.5a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h4.8l2 2.5h8.2a2 2 0 0 1 2 2z"/><line x1="12" y1="10.5" x2="12" y2="16.5"/><line x1="9" y1="13.5" x2="15" y2="13.5"/>',
    "grid": '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
    "chevron": '<polyline points="6 9.5 12 15.5 18 9.5"/>',
    "chevron_up": '<polyline points="6 14.5 12 8.5 18 14.5"/>',
    "chevron_right": '<polyline points="9.5 6 15.5 12 9.5 18"/>',
    "sliders": '<line x1="4" y1="7" x2="20" y2="7"/><circle cx="9" cy="7" r="2"/><line x1="4" y1="17" x2="20" y2="17"/><circle cx="15" cy="17" r="2"/>',
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "edit": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    "trash": '<polyline points="3.5 6 20.5 6"/><path d="M8.5 6V4a1.5 1.5 0 0 1 1.5-1.5h4A1.5 1.5 0 0 1 15.5 4v2"/><path d="M6 6l1 13.5a2 2 0 0 0 2 1.8h6a2 2 0 0 0 2-1.8L18 6"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="0.8"/><line x1="9" y1="2.5" x2="9" y2="6"/><line x1="15" y1="2.5" x2="15" y2="6"/><line x1="9" y1="18" x2="9" y2="21.5"/><line x1="15" y1="18" x2="15" y2="21.5"/><line x1="2.5" y1="9" x2="6" y2="9"/><line x1="2.5" y1="15" x2="6" y2="15"/><line x1="18" y1="9" x2="21.5" y2="9"/><line x1="18" y1="15" x2="21.5" y2="15"/>',
    "layers": '<polygon points="12 3 2.5 8 12 13 21.5 8 12 3"/><polyline points="2.5 12.5 12 17.5 21.5 12.5"/><polyline points="2.5 17 12 22 21.5 17"/>',
    "alert": '<path d="M10.3 3.9L2.2 18a2 2 0 0 0 1.7 3h16.2a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9.5" x2="12" y2="14"/><line x1="12" y1="17.5" x2="12.01" y2="17.5"/>',
    "terminal": '<polyline points="4.5 16.5 9.5 11.5 4.5 6.5"/><line x1="12" y1="18.5" x2="19.5" y2="18.5"/>',
    "external": '<path d="M14 4h6v6"/><line x1="10.5" y1="13.5" x2="20" y2="4"/><path d="M18.5 13.5v5a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-11a2 2 0 0 1 2-2h5"/>',
    "refresh": '<path d="M20 5v5h-5"/><path d="M4 19v-5h5"/><path d="M19.2 10A7.5 7.5 0 0 0 6.3 6.8L4 9"/><path d="M4.8 14a7.5 7.5 0 0 0 12.9 3.2L20 15"/>',
    "flag": '<path d="M5 21V4.5"/><path d="M5 5h12.5l-2.2 4.2 2.2 4.3H5"/>',
    "check": '<polyline points="4.5 12.5 9.5 17.5 19.5 7"/>',
}

# 填充类图标（fill=color, stroke=none）
_FILL = {
    "play": '<polygon points="6.5 4.5 19.5 12 6.5 19.5 6.5 4.5"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    "flag_fill": '<path d="M5 21V4h12l-2 4.5L19 13H7v8H5Z"/>',
    "star": '<polygon points="12 2.5 14.95 8.45 21.5 9.4 16.75 14.03 17.87 20.55 12 17.46 6.13 20.55 7.25 14.03 2.5 9.4 9.05 8.45 12 2.5"/>',
}

_APP_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect x="3" y="3" width="58" height="58" rx="14" fill="#0f172a"/>'
    '<path d="M16 23V17a2 2 0 0 1 2-2h6M40 15h6a2 2 0 0 1 2 2v6M48 41v6a2 2 0 0 1-2 2h-6M24 49h-6a2 2 0 0 1-2-2v-6"'
    ' fill="none" stroke="#94a3b8" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
    '<circle cx="32" cy="32" r="9.5" fill="none" stroke="#14b8a6" stroke-width="3.4"/>'
    '<circle cx="32" cy="32" r="3.4" fill="#ffffff"/>'
    '<circle cx="47" cy="17" r="3.5" fill="#e11d48"/>'
    '</svg>'
)


def _svg(name: str, color: str) -> str:
    if name in _FILL:
        body, extra = _FILL[name], f'fill="{color}" stroke="none"'
    else:
        body = _STROKE.get(name, _STROKE["viewfinder"])
        extra = f'fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"'
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {extra}>{body}</svg>'


def _render_svg(svg_text: str, pixel_size: int, dpr: float = 1.0) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    pm = QPixmap(pixel_size, pixel_size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter)
    painter.end()
    if dpr != 1.0:
        pm.setDevicePixelRatio(dpr)
    return pm


def pixmap(name: str, color: str = "#475569", size: int = 18, *, dpr: float = 2.0) -> QPixmap:
    scale = max(1.0, float(dpr))
    return _render_svg(_svg(name, color), max(1, int(round(size * scale))), dpr=scale)


def icon(name: str, color: str = "#475569", size: int = 16) -> QIcon:
    qicon = QIcon()
    qicon.addPixmap(pixmap(name, color, size, dpr=2.0), QIcon.Mode.Normal, QIcon.State.Off)
    qicon.addPixmap(pixmap(name, "#94a3b8", size, dpr=2.0), QIcon.Mode.Disabled, QIcon.State.Off)
    return qicon


def app_icon() -> QIcon:
    qicon = QIcon()
    for sz in (16, 24, 32, 48, 64):
        qicon.addPixmap(_render_svg(_APP_ICON_SVG, sz * 2, dpr=2.0))
    return qicon


def save_png(name: str, color: str = "#64748b", size: int = 24) -> str:
    """把图标渲染为高分 PNG 落盘到临时目录，返回正斜杠路径供 QSS url() 使用。"""
    import tempfile
    from pathlib import Path

    try:
        d = Path(tempfile.gettempdir()) / "gameqakit_icons"
        d.mkdir(parents=True, exist_ok=True)
        fp = d / f"{name}_{color.lstrip('#')}_{size}_v3.png"
        if not fp.exists():
            _render_svg(_svg(name, color), size, dpr=1.0).save(str(fp), "PNG")
        return str(fp).replace("\\", "/")
    except OSError:
        return ""
