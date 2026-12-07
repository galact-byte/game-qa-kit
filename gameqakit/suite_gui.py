"""多路线回归的人机入口；文件检查及创建者操作不占用 Qt 线程。"""
from datetime import datetime
import os
from pathlib import Path
import threading
import uuid

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                            QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                            QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTabWidget,
                            QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import admission, route_suite
from .suite_report import label
from .suite_run import FINAL, SuiteRun, make_plan, read_report


class _Signals(QObject):
    result = pyqtSignal(str, object, str)


class EvidenceImage(QLabel):
    def __init__(self, heading):
        super().__init__()
        self.original = QPixmap()
        self.setAccessibleName(heading)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(180, 144)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setObjectName('evidence')

    def load(self, path):
        self.original = QPixmap(str(path))
        self.resizeEvent(None)
        return not self.original.isNull()

    def resizeEvent(self, event):
        if not self.original.isNull():
            self.setPixmap(self.original.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
        if event is not None:
            super().resizeEvent(event)


class SuiteDialog(QDialog):
    def __init__(self, parent=None, *, runner=None):
        super().__init__(parent)
        self.runner = runner if runner is not None else SuiteRun()
        self.busy = self.closing = self.closed = False
        self.plan = self.gate = self.last_data = None
        self.images_valid = False
        self.path_widgets = []
        self.sig = _Signals(self)
        self.sig.result.connect(self._result)
        self.setWindowTitle('多路线回归')
        self.resize(1120, 840)
        self.setMinimumSize(640, 560)
        from .gui import QSS
        self.setStyleSheet(QSS + '''
QDialog{background:#ffffff}QPushButton{min-height:32px;padding:6px 12px;border:1px solid #dfe3e8;border-radius:8px;background:#ffffff}
QPushButton:hover{border-color:#2f6bff;background:#f0f4ff}QPushButton:focus{border:2px solid #2f6bff}
QPushButton:disabled,QLineEdit:disabled,QComboBox:disabled{color:#737c86;background:#f1f3f5;border-color:#dfe3e8}
QPushButton#primary{background:#2f6bff;color:white}QPushButton#primary:disabled{background:#e1e6ef;color:#697380}
QLabel#evidence{background:#f5f6f8;border:1px solid #dfe3e8;border-radius:8px}QTabWidget::pane{border:1px solid #dfe3e8}
QTabBar::tab{padding:12px 16px}QScrollArea{border:none;background:white}QTreeWidget{border:1px solid #dfe3e8;border-radius:8px}
''')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 16, 24, 16)
        outer.setSpacing(12)
        title = QLabel('多路线回归', objectName='h1')
        outer.addWidget(title)
        hint = QLabel('测过的玩法保存成用例，下次成套复测。每步暂停等本轮审图；历史通过不自动沿用。')
        hint.setWordWrap(True)
        outer.addWidget(hint)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self._library_page()
        self._run_page()
        self._history_page()
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.finish = self._button('关闭', self.close)
        footer.addWidget(self.finish)
        outer.addLayout(footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(350)
        self._controls()

    def _page(self, name):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tabs.addTab(scroll, name)
        return layout

    def _button(self, title, action):
        button = QPushButton(title)
        button.setAccessibleName(title)
        button.setMinimumHeight(44)
        button.clicked.connect(action)
        return button

    def _paths(self, layout, rows):
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for title, field in rows:
            field.setAccessibleName(title)
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(field, 1)
            button = self._button('选择…', lambda checked=False, f=field, t=title: self._choose(f, t))
            button.setAccessibleName('选择' + title)
            row.addWidget(button)
            form.addRow(title, row)
            self.path_widgets.extend((field, button))
            field.textChanged.connect(self._invalidate)
        layout.addLayout(form)

    def _library_page(self):
        layout = self._page('组建套件')
        description = QLabel('先将 AI 已审阅通过的路线存为用例，或加入已有用例。调整顺序后保存整套，无需编辑配置文件。')
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QFormLayout()
        self.case_name, self.case_start = QLineEdit(), QLineEdit()
        self.case_engine = QComboBox()
        for title, engine in [('RPG Maker MV', 'rpgmaker_mv'), ('RPG Maker MZ', 'rpgmaker_mz'),
                              ('RPG Maker VX Ace', 'rpgmaker_vxace'), ('Emuera', 'emuera'), ('Godot', 'godot'),
                              ('Wolf', 'wolf'), ('Unity', 'unity'), ('原生输入', 'native_input'),
                              ('Ren’Py', 'renpy'), ('TyranoScript', 'tyranoscript'), ('KiriKiri', 'kirikiri'),
                              ('HSP3', 'hsp3'), ('Bakin', 'bakin'), ('EasyRPG', 'easyrpg'),
                              ('GameMaker', 'gamemaker'), ('Artemis', 'artemis'), ('Flash', 'flash')]:
            self.case_engine.addItem(title, engine)
        for title, field in [('用例名称', self.case_name), ('起点与前置条件', self.case_start), ('路线引擎', self.case_engine)]:
            field.setAccessibleName(title)
            form.addRow(title, field)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.import_route = self._button('从已通过路线保存用例…', self._import_route)
        self.import_case = self._button('加入已有用例…', self._choose_case)
        row.addWidget(self.import_route)
        row.addWidget(self.import_case)
        row.addStretch(1)
        layout.addLayout(row)
        self.cases = QListWidget()
        self.cases.setAccessibleName('套件用例及执行顺序')
        self.cases.setMinimumHeight(140)
        layout.addWidget(self.cases, 1)
        actions = QHBoxLayout()
        self.case_actions = [self._button('上移', lambda: self._move_case(-1)),
                             self._button('下移', lambda: self._move_case(1)),
                             self._button('移出套件', self._remove_case)]
        for button in self.case_actions:
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.suite_name = QLineEdit()
        self.suite_name.setAccessibleName('套件名称')
        naming = QFormLayout()
        naming.addRow('套件名称', self.suite_name)
        layout.addLayout(naming)
        save_row = QHBoxLayout()
        self.save_suite = self._button('保存套件并去复测', self._save_suite)
        self.save_suite.setObjectName('primary')
        save_row.addWidget(self.save_suite)
        save_row.addStretch(1)
        layout.addLayout(save_row)
        self.library_state = QLabel('用例和套件保存至“运行与审图”中选择的 QA 数据目录，不覆盖旧文件。')
        self.library_state.setWordWrap(True)
        self.library_state.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.library_state)

    def _run_page(self):
        layout = self._page('运行与审图')
        self.suite, self.source, self.qa_root, self.artifacts = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        self.checkpoint, self.baseline = QLineEdit(), QLineEdit()
        try:
            preferences = admission.load_preferences()
        except (OSError, ValueError):
            preferences = {}
        self.source.setText(preferences.get('source', ''))
        self.qa_root.setText(preferences.get('qa_root', ''))
        self.artifacts.setText(preferences.get('artifacts', os.environ.get('GAMEQAKIT_NATIVE_ARTIFACTS', '')))
        self._paths(layout, [('测试套件', self.suite), ('游戏原件目录', self.source), ('QA 数据目录', self.qa_root),
                             ('后台组件目录', self.artifacts), ('检查点（可选）', self.checkpoint), ('历史批次（可选）', self.baseline)])
        self.checkpoint.setPlaceholderText('留空从原件副本启动；仅适配器认可的测试档可导入')
        self.baseline.setPlaceholderText('留空对照已确认用例；选旧批次则对照其对应步骤')
        self.source.textChanged.connect(self.checkpoint.clear)
        controls = QHBoxLayout()
        self.check = self._button('只读检查范围', self._check)
        self.start = self._button('确认并开始整套', self._start)
        self.start.setObjectName('primary')
        self.cancel = self._button('取消并回收', lambda: self._run('cancel', self.runner.cancel))
        self.open_report = self._button('查看完整报告', self._open_report)
        for button in (self.check, self.start, self.cancel, self.open_report):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.state = QLabel('尚未检查；选择目录不会启动游戏。')
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.TextFormat.PlainText)
        self.state.setAccessibleName('套件执行状态')
        layout.addWidget(self.state)
        self.progress = QTreeWidget()
        self.progress.setHeaderLabels(['用例', '已审步骤', '本轮结论', '回收及原件'])
        self.progress.setAccessibleName('逐例执行进度')
        self.progress.setMinimumHeight(100)
        self.progress.setMaximumHeight(160)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName('范围检查与操作记录')
        self.detail.setMaximumHeight(140)
        layout.addWidget(self.detail)
        self.review_area = QWidget()
        review_layout = QVBoxLayout(self.review_area)
        review_layout.setContentsMargins(0, 0, 0, 0)
        self.goal = QLabel()
        self.goal.setWordWrap(True)
        self.goal.setTextFormat(Qt.TextFormat.PlainText)
        review_layout.addWidget(self.goal)
        self.pair = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.pair.setSpacing(16)
        self.current, self.reference = EvidenceImage('本轮新图'), EvidenceImage('历史对照图')
        for heading, image, key in [('本轮新图', self.current, 'current'), ('历史对照', self.reference, 'reference')]:
            col = QVBoxLayout()
            col.addWidget(QLabel(heading))
            col.addWidget(image, 1)
            button = self._button('查看原图', lambda checked=False, k=key: self._open_image(k))
            button.setAccessibleName('查看' + heading + '原图')
            col.addWidget(button)
            self.pair.addLayout(col, 1)
        review_layout.addLayout(self.pair)
        self.seen = QCheckBox('已查看本轮新图，并对照目标与历史图片；不按图片相似程度直接判定。')
        self.seen.setAccessibleName('确认已查看本轮新图')
        review_layout.addWidget(self.seen)
        judgment = QFormLayout()
        self.outcome = QComboBox()
        self.outcome.setAccessibleName('本轮审图结论')
        for title, value in [('请选择本轮结论', None), ('通过', 'passed'), ('失败', 'failed'), ('暂不能核验', 'unverified')]:
            self.outcome.addItem(title, value)
        self.review_note = QPlainTextEdit()
        self.review_note.setAccessibleName('本轮审图依据')
        self.review_note.setMaximumHeight(76)
        judgment.addRow('本轮结论', self.outcome)
        judgment.addRow('看到的结果与判断依据', self.review_note)
        review_layout.addLayout(judgment)
        review_actions = QHBoxLayout()
        self.review = self._button('记录本轮结论并继续', self._review)
        self.review.setObjectName('primary')
        review_actions.addWidget(self.review)
        review_actions.addStretch(1)
        review_layout.addLayout(review_actions)
        self.seen.toggled.connect(self._controls)
        self.outcome.currentIndexChanged.connect(self._controls)
        self.review_note.textChanged.connect(self._controls)
        layout.addWidget(self.review_area)
        self.review_area.hide()
        layout.addStretch(1)

    def _history_page(self):
        layout = self._page('历史结果')
        row = QHBoxLayout()
        self.history = self._button('选择历史批次…', self._choose_history)
        self.history_open = self._button('打开离线报告', self._open_history)
        self.history_open.setEnabled(False)
        self.history_directory = None
        row.addWidget(self.history)
        row.addWidget(self.history_open)
        row.addStretch(1)
        layout.addLayout(row)
        self.history_detail = QPlainTextEdit('只读查看旧批次，不恢复执行，也不获取停止任何游戏的权限。')
        self.history_detail.setAccessibleName('历史批次只读结果')
        self.history_detail.setReadOnly(True)
        layout.addWidget(self.history_detail, 1)

    def _choose(self, field, title):
        value = QFileDialog.getExistingDirectory(self, '选择' + title, field.text())
        if value:
            field.setText(value)

    def _invalidate(self):
        self.plan = None
        if hasattr(self, 'check'):
            self._controls()

    def _controls(self):
        if not hasattr(self, 'review'):
            return
        active = self.last_data is not None and not self.last_data.get('settled')
        available = not self.busy and not self.closing
        for widget in self.path_widgets:
            widget.setEnabled(available and not active)
        self.check.setEnabled(available and not active)
        self.start.setEnabled(available and not active and self.plan is not None)
        self.cancel.setEnabled(available and active and self.last_data['state'] not in FINAL)
        self.review.setEnabled(bool(available and self.gate and self.images_valid and self.seen.isChecked()
                                    and self.outcome.currentData() and self.review_note.toPlainText().strip()))
        for widget in (self.seen, self.outcome, self.review_note):
            widget.setEnabled(available and self.gate is not None and self.images_valid)
        for widget in (self.import_route, self.import_case, self.save_suite, *self.case_actions):
            widget.setEnabled(available)
        self.open_report.setEnabled(available and self.last_data is not None)

    def _run(self, operation, action):
        if self.busy:
            return
        self.busy = True
        self._controls()
        def worker():
            try:
                self.sig.result.emit(operation, action(), '')
            except Exception as exc:
                self.sig.result.emit(operation, None, str(exc))
        threading.Thread(target=worker, daemon=True).start()

    def _result(self, operation, value, error):
        self.busy = False
        if error:
            if self.runner.data is not None:
                self._apply(self.runner.status())
            self.state.setText('操作失败：' + error)
            self.detail.appendPlainText(operation + '：' + error)
            if operation.startswith('library'):
                self.library_state.setText('操作失败：' + error)
            if operation == 'history':
                self.history_detail.setPlainText('读取失败：' + error)
            if operation == 'close':
                self.closing = False
                self.timer.start()
        elif operation == 'check':
            self.plan = value
            batch = value['batch']
            lines = [*value['changes'], '原件：' + batch['branches'][0]['plan']['source'], '本轮输出：' + value['directory']]
            lines += ['用例 ' + row['id'] + ' → ' + row['plan']['destination'] for row in batch['branches']]
            seed = batch['branches'][0]['plan'].get('checkpoint')
            if seed:
                lines += ['检查点：' + seed['directory'], '导入文件：' + '、'.join(seed['files'])]
            self.detail.setPlainText('\n'.join(lines))
            self.state.setText('检查完成，尚未启动。请核对上方目录、起点与操作范围。')
        elif operation == 'library-suite':
            self.suite.setText(str(value))
            self.library_state.setText('套件已保存：' + str(value))
            self.tabs.setCurrentIndex(1)
        elif operation == 'library-case':
            self._add_case(value)
            self.library_state.setText('用例已保存：' + str(value))
        elif operation == 'library-add':
            self._insert_case(*value)
        elif operation == 'history':
            self.history_directory = Path(value['report_directory'])
            rows = ['只读历史结果；不恢复输入或进程控制。', label(value['state'])]
            rows += [row['name'] + '：' + label(row['outcome']) + '；回收及原件：'
                     + ('已确认' if row.get('cleanup_verified') else '未确认') for row in value['cases']]
            self.history_detail.setPlainText('\n'.join(rows))
            self.history_open.setEnabled(True)
        elif operation == 'close':
            self.last_data = value
            self.closed = True
            self.close()
            return
        else:
            self._apply(value)
        self._controls()
        if self.closing and not self.busy:
            self._close_runner()

    def _check(self):
        args = dict(source=self.source.text(), artifacts=self.artifacts.text(),
                    checkpoint=self.checkpoint.text().strip() or None, baseline=self.baseline.text().strip() or None)
        suite, qa_root = self.suite.text(), self.qa_root.text()
        def check():
            directory = route_suite.path(qa_root) / 'suite-runs' / uuid.uuid4().hex
            return make_plan(suite, directory=str(directory), **args)
        self._run('check', check)

    def _start(self):
        if not self.plan:
            return
        text = self.detail.toPlainText() + '\n\n仅创建全新副本。每一步都要审阅本轮新图后继续，取消也须等回收核验。'
        if QMessageBox.question(self, '确认整套测试范围', text,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        plan = self.plan
        def start():
            if self.runner.data is not None and self.runner.status().get('settled'):
                self.runner.close()
                self.runner = SuiteRun()
            return self.runner.start(plan, confirm=True)
        self._run('start', start)

    def _poll(self):
        if self.busy or self.closing or not self.runner.data:
            return
        data = self.runner.status()
        if data['state'] == 'awaiting_review' or (data['state'] in FINAL and not data.get('pending_cleanup')):
            return
        request = uuid.uuid4().hex
        self._run('advance', lambda: self.runner.advance(request_id=request))

    def _apply(self, data):
        if not isinstance(data, dict):
            return
        self.last_data = data
        self.state.setText(label(data['state']) + ('：' + data['stop_reason'] if data.get('stop_reason') else ''))
        self.progress.clear()
        for row in data['cases']:
            reviewed = sum('review' in step for step in row['steps'])
            QTreeWidgetItem(self.progress, [row['name'], str(reviewed), label(row['outcome']),
                                           '已确认' if row.get('cleanup_verified') else '未确认'])
        self.progress.show()
        for column in range(4):
            self.progress.resizeColumnToContents(column)
        gate = data.get('pending_review')
        if gate != self.gate:
            self.gate = gate
            self.images_valid = False
            self.seen.setChecked(False)
            self.outcome.setCurrentIndex(0)
            self.review_note.clear()
            self.review_area.setVisible(gate is not None)
            if gate:
                try:
                    valid = []
                    for key, widget in [('current', self.current), ('reference', self.reference)]:
                        ref = gate[key]
                        path = route_suite.verified_image(Path(data['report_directory']), {k: ref[k] for k in ('image', 'sha256')})
                        valid.append(widget.load(path))
                    self.images_valid = all(valid)
                    self.goal.setText(gate['label'] + ' · 本轮检查：' + gate['check']
                                      + '\n对照来源：' + ('上一批对应步骤' if gate['reference']['source'] == 'previous_run' else '已确认用例')
                                      + '；历史结论仅供参考。')
                    if not self.images_valid:
                        self.state.setText('图片无法解码，不能提交通过。请取消并检查证据。')
                except (OSError, ValueError, KeyError) as exc:
                    self.state.setText('证据读取失败：' + str(exc))
        self._controls()

    def _review(self):
        gate = self.gate
        if not gate:
            return
        args = dict(outcome=self.outcome.currentData(), note=self.review_note.toPlainText(),
                    screenshot_sha256=gate['current']['sha256'])
        self._run('review', lambda: self.runner.review(gate['token'], **args))

    def _choose_case(self):
        path = QFileDialog.getExistingDirectory(self, '加入已有用例')
        if path:
            self._run('library-add', lambda: (path, route_suite.read_case(path)))

    def _insert_case(self, path, case):
        for i in range(self.cases.count()):
            if self.cases.item(i).data(Qt.ItemDataRole.UserRole)[1] == case['case_id']:
                self.library_state.setText('此用例已经加入套件，未重复添加。')
                return
        item = QListWidgetItem(case['name'] + ' · ' + str(len(case['steps'])) + ' 步')
        item.setData(Qt.ItemDataRole.UserRole, (str(path), case['case_id']))
        item.setToolTip(str(path))
        self.cases.addItem(item)

    def _add_case(self, path):
        self._insert_case(path, route_suite.read_case(path))

    def _move_case(self, delta):
        index = self.cases.currentRow()
        if index >= 0 and 0 <= index + delta < self.cases.count():
            item = self.cases.takeItem(index)
            self.cases.insertItem(index + delta, item)
            self.cases.setCurrentRow(index + delta)

    def _remove_case(self):
        self.cases.takeItem(self.cases.currentRow())

    def _library_output(self, category):
        destination = route_suite.path(self.qa_root.text()) / 'route-library' / category / (datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:8])
        for field in (self.source, self.artifacts, self.checkpoint, self.baseline, self.suite):
            if field.text().strip():
                protected = route_suite.path(field.text())
                if destination.is_relative_to(protected) or protected.is_relative_to(destination):
                    raise ValueError('用例库不能写入游戏原件、组件、检查点、历史结果或既有定义')
        return destination

    def _import_route(self):
        report, _ = QFileDialog.getOpenFileName(self, '选择已审阅通过的路线 report.json', filter='路线记录 (report.json)')
        if not report:
            return
        try:
            destination = self._library_output('cases')
            options = dict(name=self.case_name.text(), start=self.case_start.text(), engine=self.case_engine.currentData())
        except (ValueError, OSError) as exc:
            self.library_state.setText(str(exc))
            return
        def save():
            route_suite.save_case(report, destination, **options)
            return destination
        self._run('library-case', save)

    def _save_suite(self):
        try:
            destination = self._library_output('suites')
        except (ValueError, OSError) as exc:
            self.library_state.setText(str(exc))
            return
        cases = [self.cases.item(i).data(Qt.ItemDataRole.UserRole)[0] for i in range(self.cases.count())]
        name = self.suite_name.text()
        def save():
            route_suite.save_suite(cases, destination, name=name)
            return destination
        self._run('library-suite', save)

    def _choose_history(self):
        path = QFileDialog.getExistingDirectory(self, '选择历史批次')
        if path:
            self._read_history(path)

    def _read_history(self, path):
        self._run('history', lambda: read_report(path))

    def _open_history(self):
        if self.history_directory:
            self._open(self.history_directory / 'report.html')

    def _open_report(self):
        if self.last_data:
            self._open(Path(self.last_data['report_directory']) / 'report.html')

    def _open_image(self, key):
        if self.gate:
            try:
                ref = self.gate[key]
                path = route_suite.verified_image(Path(self.last_data['report_directory']), {k: ref[k] for k in ('image', 'sha256')})
                self._open(path)
            except (ValueError, OSError) as exc:
                self.state.setText('证据不可用：' + str(exc))

    def _open(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.state.setText('无法打开文件，请手动查看：' + str(path))

    def resizeEvent(self, event):
        if hasattr(self, 'pair'):
            self.pair.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 800 else QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)

    def _close_runner(self):
        self.timer.stop()
        def close():
            self.runner.close()
            return self.runner.status()
        self._run('close', close)

    def closeEvent(self, event):
        if self.closed:
            event.accept()
            return
        event.ignore()
        self.closing = True
        self.state.setText('正在取消后续步骤并回收本创建者的实例，请等待核验完成。')
        self._controls()
        if not self.busy:
            self._close_runner()

    def reject(self):
        self.close()
