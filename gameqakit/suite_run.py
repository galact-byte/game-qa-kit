"""串行复测编排：每例独立创建者，逐步暂停审图，核验回收后才启动下一例。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import threading
import time
import uuid

from . import admission, branch_queue, route_suite as definitions
from .route_report import _text
from .sessions import read_json_document, write_json, write_text

FINAL = {'completed', 'cancelled', 'blocked', 'interrupted_unverified'}


def _ref(root, image, digest, **extra):
    ref = dict(image=image, sha256=digest)
    result = definitions.verified_image(root, ref)
    return dict(ref, path=str(result), **extra)


def _verified_ref(root, ref):
    result = _ref(root, ref['image'], ref['sha256'])
    if result['path'] != ref['path']:
        raise ValueError('证据路径不属于本轮报告')
    return result


def make_plan(suite_directory, *, source, artifacts, directory, checkpoint=None, baseline=None):
    root, output = definitions.path(suite_directory), definitions.path(directory)
    suite = definitions.load_suite(root)
    if output.exists():
        raise ValueError('本轮目录必须全新，不能覆盖证据')
    inputs = [root, definitions.path(source), definitions.path(artifacts)]
    if checkpoint is not None:
        inputs.append(definitions.path(checkpoint))
    previous = None
    if baseline is not None:
        previous = read_report(baseline)
        inputs.append(definitions.path(baseline))
        if previous['suite_fingerprint'] != suite['fingerprint']:
            raise ValueError('历史批次不属于同一定义，不能对齐步骤')
        _check_report_images(previous, inputs[-1])
    if any(branch_queue._overlap(output, item) for item in inputs):
        raise ValueError('本轮目录不能与定义、原件、检查点或历史批次重叠')
    specs = [dict(id=case['case_id'], path=str(source), artifacts=str(artifacts),
                  destination=str(output / 'sessions' / case['case_id']),
                  **({'checkpoint': str(checkpoint)} if checkpoint is not None else {})) for case in suite['cases']]
    batch = branch_queue.make_plan(specs, max_active=1, report_directory=output / 'queue')
    for case, row in zip(suite['cases'], batch['branches']):
        if case['engine'] != row['plan'].get('engine', row['plan']['backend']):
            raise ValueError('用例引擎与选择的游戏不匹配')
    payload = dict(schema_version=1, suite_directory=str(root), suite_fingerprint=suite['fingerprint'],
                   directory=str(output), batch=batch, baseline=str(inputs[-1]) if baseline is not None else None,
                   baseline_fingerprint=admission.fingerprint(previous) if previous else None,
                   changes=['只修改全新测试副本，不写回原游戏、检查点或旧结果',
                            '每例独立启动和回收；全部步骤等待本轮审图，不复用历史通过结论',
                            '用例可能含游戏内存盘或菜单选择，所有新增进度仅留本轮副本',
                            *[case['name'] + '：' + case['start'] for case in suite['cases']]])
    return definitions._seal(payload)


def _check_report_images(data, root):
    for case in data['cases']:
        if case.get('evidence_error') or not case['steps']:
            raise ValueError('历史批次缺少完整步骤证据，不能作为对照')
        for step in case['steps']:
            for key in ('current', 'reference'):
                if not step.get(key):
                    raise ValueError('历史批次缺少本轮或对照截图')
                _verified_ref(root, step[key])


def read_report(directory):
    root = definitions.path(directory)
    data = read_json_document(definitions.path(root / 'summary.json'))
    if data.get('schema_version') != 1 or not isinstance(data.get('cases'), list):
        raise ValueError('不支持的套件结果版本')
    definition = definitions.load_suite(root / 'definition')
    expected = {case['case_id']: case for case in definition['cases']}
    if {case['case_id'] for case in data['cases']} != set(expected):
        raise ValueError('套件结果与留存定义的用例不一致')
    for case in data['cases']:
        if case['outcome'] == 'passed' and (case.get('cleanup_verified') is not True or
                [step['step_id'] for step in case['steps']] != [step['step_id'] for step in expected[case['case_id']]['steps']]):
            case.update(outcome='unverified', evidence_error='步骤缺失或回收未确认')
        for step in case['steps']:
            for key in ('current', 'reference'):
                try:
                    verified = _ref(root, step[key]['image'], step[key]['sha256'])
                    step[key]['path'] = verified['path']
                except (OSError, ValueError, KeyError) as exc:
                    case.update(outcome='unverified', evidence_error=str(exc))
            if case['outcome'] == 'passed' and (step.get('review', {}).get('outcome') != 'passed' or
                    step.get('review', {}).get('screenshot_sha256') != step.get('current', {}).get('sha256')):
                case.update(outcome='unverified', evidence_error='缺少对应本轮截图的通过复核')
    data.update(live=False, can_control=False, report_directory=str(root))
    if data['state'] not in FINAL:
        data.update(recorded_state=data['state'], state='interrupted_unverified')
        for case in data['cases']:
            if not case.get('cleanup_verified'):
                case.update(recorded_state=case['state'], state='interrupted_unverified', outcome='unverified')
    return data


class SuiteRun:
    def __init__(self, *, peer_factory=None):
        self._factory = peer_factory
        self._lock = threading.RLock()
        self.plan = self.data = self.suite = self.root = self._queue = None
        self._index = 0
        self._requests, self._reviews = {}, {}
        self._closed = False
        self._stop_mode = None

    def start(self, plan, *, confirm=False):
        with self._lock:
            if confirm is not True:
                raise ValueError('开始套件需要明确确认操作范围')
            if self.plan is not None:
                if plan != self.plan:
                    raise ValueError('本创建者已持有另一套件，请另建运行器')
                return self.status()
            definitions._unseal(plan)
            batch = plan['batch']
            arguments = dict(source=batch['branches'][0]['plan']['source'],
                             artifacts=batch['branches'][0]['plan']['artifacts'], directory=plan['directory'],
                             baseline=plan['baseline'])
            if batch['branches'][0]['plan'].get('checkpoint'):
                arguments['checkpoint'] = batch['branches'][0]['plan']['checkpoint']['directory']
            if make_plan(plan['suite_directory'], **arguments) != plan:
                raise ValueError('定义、原件、组件、检查点或历史证据变化，请重新检查')
            for row in batch['branches']:
                admission.revalidate_plan(row['plan'])
            self.root = definitions.path(plan['directory'])
            self.root.mkdir(parents=True, exist_ok=False)
            self.plan = deepcopy(plan)
            self.suite = definitions.load_suite(plan['suite_directory'])
            copies = [(step['reference']['image'], definitions.verified_image(
                       definitions.path(plan['suite_directory']), step['reference']).read_bytes())
                      for case in self.suite['cases'] for step in case['steps']]
            definitions._write_package(self.root / 'definition', 'suite.json', self.suite, copies)
            self.data = dict(schema_version=1, run_id=uuid.uuid4().hex, name=self.suite['name'],
                             suite_fingerprint=self.suite['fingerprint'], state='running', started_at=time.time(),
                             report_directory=str(self.root), pending_review=None, cases=[
                                 dict(case_id=case['case_id'], name=case['name'], start=case['start'],
                                      state='queued', outcome='unverified', steps=[], cleanup_verified=False)
                                 for case in self.suite['cases']])
            write_json(self.root / 'plan.json', self.plan)
            self._flush()
            return self.status()

    def status(self):
        with self._lock:
            settled = (self._queue is None and (self.data is None or (
                self.data['state'] in FINAL and all(not row.get('lifecycle') or row.get('cleanup_verified') is True
                                                    for row in self.data['cases']))))
            return deepcopy(dict(self.data, live=not self._closed, can_control=False, settled=settled,
                                 pending_cleanup=self._queue is not None) if self.data else
                            dict(state='idle', live=not self._closed, can_control=False, settled=settled, cases=[]))

    def _flush(self):
        try:
            admission.no_links(self.root)
            write_json(self.root / 'summary.json', self.data, shared_readers=True)
            from .suite_report import render
            write_text(self.root / 'report.html', render(self.data, self.root), shared_readers=True)
        except Exception:
            self._stop_mode = 'blocked'
            if self.data:
                self.data.update(state='blocked', stop_reason='报告写入失败，停止后续输入', pending_review=None)
            if self._queue:
                self._queue.cancel()
            raise

    def _halt(self, reason, mode='blocked'):
        self._stop_mode = mode
        self.data.update(state=mode, stop_reason=reason, pending_review=None)
        if self._queue:
            self._queue.cancel()
        for row in self.data['cases']:
            if row['state'] == 'queued':
                row['state'] = 'cancelled' if mode == 'cancelled' else 'not_run'
        self._flush()

    def _call(self, name, **arguments):
        return self._queue.route_call(self.suite['cases'][self._index]['case_id'], name, arguments)

    def _new_case(self):
        branch = self.plan['batch']['branches'][self._index]
        payload = dict(schema_version=1, branches=[branch], max_active=1,
                       report_directory=str(self.root / 'queue' / branch['id']))
        queue = branch_queue.BatchQueue(peer_factory=self._factory)
        queue.start(definitions._seal(payload), confirm=True)
        self._queue = queue
        self.data['cases'][self._index]['state'] = 'starting'

    def _poll(self):
        state = self._queue.status()
        child = state['branches'][0]
        row = self.data['cases'][self._index]
        row['lifecycle'] = child
        if child['state'] in branch_queue.TERMINAL:
            session = child.get('session', {})
            clean = (child.get('cleanup_verified') is True and session.get('target_exited') is True
                     and session.get('release_confirmed') is True
                     and (session.get('source_unchanged') is True or session.get('original_unchanged') is True))
            row['cleanup_verified'] = clean
            row['state'] = 'finished' if clean else 'cleanup_failed'
            if row['outcome'] == 'passed' and (not clean or child['state'] != 'passed'):
                row['outcome'] = 'unverified'
            self._queue.close()
            self._queue = None
            if not clean:
                self._halt('实例回收或原件校验未确认，后续用例已阻断')
            elif self._stop_mode is None:
                self._index += 1
                if self._index == len(self.suite['cases']):
                    self.data.update(state='completed', finished_at=time.time())
            return False
        if state['state'] == 'blocked':
            self._halt('分支创建者失联或结果未知，停止后续输入')
            return False
        return child['state'] == 'ready'

    def _target(self):
        state = self._call('control_status')
        row = self.data['cases'][self._index]
        if (state.get('connected') is not True or state.get('paused') is not True or state.get('held') != []
                or any(state.get(k) != value for k, value in row['target'].items())):
            raise RuntimeError('目标身份或桥状态变化，未确认暂停松键')
        return state

    def _reference(self, case, step):
        relative = 'reference/' + case['case_id'] + '/' + step['step_id'] + '.png'
        source_kind, old_outcome = 'confirmed_case', '参考用例已审阅；不代表本轮结论'
        original = definitions.verified_image(self.root / 'definition', step['reference'])
        digest = step['reference']['sha256']
        if self.plan['baseline']:
            previous = read_report(self.plan['baseline'])
            if admission.fingerprint(previous) != self.plan['baseline_fingerprint']:
                raise ValueError('历史批次摘要变化')
            old_case = next((r for r in previous['cases'] if r['case_id'] == case['case_id']), None)
            old_step = next((r for r in (old_case or {}).get('steps', []) if r['step_id'] == step['step_id']), None)
            if old_step is None or not old_step.get('current'):
                raise ValueError('历史批次缺少对应步骤证据，不替换为其他图片')
            original = Path(_verified_ref(definitions.path(self.plan['baseline']), old_step['current'])['path'])
            digest = old_step['current']['sha256']
            source_kind, old_outcome = 'previous_run', old_step.get('review', {}).get('outcome', 'unverified')
        destination = self.root / relative
        admission.no_links(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('xb') as stream:
            stream.write(original.read_bytes())
        return _ref(self.root, relative, digest, source=source_kind, prior_outcome=old_outcome)

    def advance(self, *, request_id):
        with self._lock:
            definitions._id(request_id)
            if request_id in self._requests:
                if self._requests[request_id] is None:
                    raise RuntimeError('原推进请求结果未知，不重发动作')
                return deepcopy(self._requests[request_id])
            if self.data is None or self._closed:
                raise RuntimeError('没有活动套件')
            self._requests[request_id] = None
            try:
                if self._queue and not self._poll():
                    pass
                elif self._stop_mode is not None or self.data['state'] == 'completed':
                    pass
                elif self.data.get('pending_review'):
                    self._target()
                elif self._queue is None:
                    self._new_case()
                else:
                    row, case = self.data['cases'][self._index], self.suite['cases'][self._index]
                    if 'target' not in row:
                        child = row['lifecycle']['session']
                        self._call('game_bind', directory=child['bridge_directory'],
                                   session_id=child['session_id'], confirm=True)
                        state = self._call('control_status')
                        if state.get('engine') != case['engine']:
                            raise ValueError('运行时引擎与用例不匹配')
                        definitions.validate_runtime(case, state)
                        row['target'] = {key: state.get(key) for key in ('session_id', 'pid', 'exe_path', 'started_at')}
                        self._target()
                        self._call('route_begin', goal=case['goal'], confirm=True)
                    else:
                        self._target()
                    spec = case['steps'][len(row['steps'])]
                    reference = self._reference(case, spec)
                    # 请求意图在副作用前写盘；中断只读显示未知，不从磁盘恢复重放。
                    self.data['inflight'] = dict(request_id=request_id, case_id=case['case_id'], step_id=spec['step_id'])
                    self._flush()
                    result = self._call('route_step', step_id=spec['step_id'], label=spec['label'],
                                        action=spec['action'], timeout=spec['timeout'], include_image=False,
                                        confirm=True, **spec['options'])
                    current = dict(step_id=spec['step_id'], label=spec['label'], check=spec['check'],
                                   action_state=result['state'], command_id=result.get('command_id'), reference=reference)
                    row['steps'].append(current)
                    if result['state'] != 'done' or result.get('pause_confirmed') is not True:
                        current['error'] = result.get('error', '未确认暂停松键')
                        raise RuntimeError('动作失败或结果未知，禁止盲目重发：' + current['error'])
                    original = definitions.path(result['screenshot'])
                    expected = definitions.path(self.plan['batch']['branches'][self._index]['plan']['destination'])
                    if not original.is_relative_to(expected):
                        raise ValueError('本轮截图不属于当前测试副本')
                    if admission.file_digest(original) != result.get('screenshot_sha256'):
                        raise ValueError('本轮截图摘要变化')
                    relative = 'images/' + case['case_id'] + '/' + spec['step_id'] + '.png'
                    output = self.root / relative
                    admission.no_links(output)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with output.open('xb') as stream:
                        stream.write(original.read_bytes())
                    current['current'] = _ref(self.root, relative, result['screenshot_sha256'])
                    self._target()
                    pending = dict(token=uuid.uuid4().hex, case_id=case['case_id'], step_id=spec['step_id'],
                                   label=spec['label'], check=spec['check'], current=current['current'], reference=reference)
                    row['state'] = self.data['state'] = 'awaiting_review'
                    self.data['pending_review'] = pending
                    self.data.pop('inflight', None)
            except Exception as exc:
                self._halt(str(exc))
            self._flush()
            result = self.status()
            self._requests[request_id] = result
            return deepcopy(result)

    def review(self, token, *, outcome, note, screenshot_sha256):
        with self._lock:
            if outcome not in ('passed', 'failed', 'unverified'):
                raise ValueError('复核结果必须为 passed、failed 或 unverified')
            note = _text(note, '本轮审图说明', 4000)
            judgment = dict(outcome=outcome, note=note, screenshot_sha256=screenshot_sha256)
            if token in self._reviews:
                if judgment != self._reviews[token]:
                    raise ValueError('关卡结论已记录，不能改写原结论')
                return self.status()
            pending = (self.data or {}).get('pending_review')
            if self._closed or self._stop_mode or not pending or pending['token'] != token:
                raise ValueError('审图关卡已失效，不能提交旧画面结论')
            if screenshot_sha256 != pending['current']['sha256']:
                raise ValueError('请先查看本关卡的本轮新图，截图摘要不匹配')
            try:
                _verified_ref(self.root, pending['current'])
                _verified_ref(self.root, pending['reference'])
                self._target()
                row = self.data['cases'][self._index]
                row['steps'][-1]['review'] = dict(judgment, token=token, reviewed_at=time.time())
                self._reviews[token] = judgment
                self.data.update(pending_review=None, state='running')
                row['state'] = 'running'
                if outcome != 'passed' or len(row['steps']) == len(self.suite['cases'][self._index]['steps']):
                    row.update(outcome=outcome, state='stopping')
                    self._call('route_finish', outcome=outcome, note=note, confirm=True)
                    evidence = [step[key]['path'] for step in row['steps'] for key in ('current', 'reference') if key in step]
                    self._queue.finish(row['case_id'], outcome=outcome, evidence=evidence, note=note)
                self._flush()
            except Exception as exc:
                self._halt(str(exc))
                raise
            return self.status()

    def cancel(self):
        with self._lock:
            if self.data is not None and self.data['state'] not in FINAL:
                self._halt('用户取消，未完成关卡不计通过', mode='cancelled')
            return self.status()

    def close(self):
        with self._lock:
            if self._closed:
                return
            try:
                if self.data and self.data['state'] not in FINAL:
                    self._halt('创建者连接结束，未完成复核', mode='cancelled')
            finally:
                try:
                    if self._queue:
                        self._queue.close()
                        self._poll()
                finally:
                    self._closed = True
                    if self.data:
                        self._flush()
