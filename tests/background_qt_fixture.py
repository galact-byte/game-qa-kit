"""独立桌面用 Qt 控件，无网络、账号或真实用户内容。"""
import json
import os
from pathlib import Path
import sys
from PySide6.QtCore import QTimer, qVersion
from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QLineEdit, QLabel

root = Path(sys.argv[1])
app = QApplication([])
window = QWidget()
window.setWindowTitle('GameQA owned Qt fixture')
window.resize(360, 220)
button = QPushButton('Navigation A', window)
button.setGeometry(20, 20, 200, 40)
button.setStyleSheet('background:#355a88;color:white')
edit = QLineEdit(window)
edit.setGeometry(20, 90, 300, 40)
label = QLabel('Owned test content only', window)
label.setGeometry(20, 160, 300, 30)
clicked = 0
last = None


def publish(name, value):
    target = root / name
    temporary = target.with_suffix('.part')
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temporary.replace(target)


def navigate():
    global clicked
    clicked += 1
    button.setText('Navigation B')
    button.setStyleSheet('background:#227744;color:white')


def save_state():
    global last
    value = {'clicks': clicked, 'text': edit.text(), 'cursor': edit.cursorPosition()}
    if value != last:
        publish('state.json', value)
        last = value


button.clicked.connect(navigate)
window.show()
edit.setFocus()
scale = window.devicePixelRatioF()
def physical_rect(widget):
    rect = widget.geometry()
    return [round(value * scale) for value in (rect.x(), rect.y(), rect.width(), rect.height())]
publish('target.json', {'pid': os.getpid(), 'hwnd': int(window.winId()),
                        'size': [round(window.width() * scale), round(window.height() * scale)],
                        'qt_version': qVersion(), 'device_pixel_ratio': scale,
                        'regions': {'navigation': physical_rect(button), 'text': physical_rect(edit)}})
timer = QTimer()
timer.timeout.connect(save_state)
timer.start(30)
app.exec()
