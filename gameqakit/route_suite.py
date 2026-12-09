"""可复用路线定义；定义不携带进程控制权或历史通过声明。"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
import re
import uuid

from . import admission
from .control import _ACTION_FIELDS, _BUTTONS, _OPTIONAL_BUTTONS
from .route_report import _text
from .sessions import read_json_document, write_json


def path(value):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError('目录不能为空')
    result = Path(value).absolute()
    admission.no_links(result)
    return result.resolve()


def image_path(root, relative):
    if not isinstance(relative, str) or not re.fullmatch(r'[A-Za-z0-9_/-]+\.png', relative):
        raise ValueError('证据图片路径无效')
    root = path(root)
    result = path(root / relative)
    if not result.is_relative_to(root) or not result.is_file():
        raise ValueError('证据图片越界或不存在')
    return result


def verified_image(root, ref):
    if not isinstance(ref, dict) or set(ref) != {'image', 'sha256'}:
        raise ValueError('证据引用无效')
    result = image_path(root, ref['image'])
    if admission.file_digest(result) != ref['sha256']:
        raise ValueError('证据图片摘要已变化')
    return result


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise ValueError('编号必须为 1～64 位字母、数字、下划线或连字符')
    return value


def validate_step(step):
    _id(step['step_id'])
    _text(step['label'], '步骤名称', 200)
    _text(step['check'], '检查目标', 500)
    action, options = step['action'], step['options']
    if action not in _ACTION_FIELDS or not isinstance(options, dict):
        raise ValueError('未知路线动作')
    if set(options) - (_ACTION_FIELDS[action] | {'duration_ms'}):
        raise ValueError('不支持的重放参数或专用加载流程')
    timeout = step['timeout']
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .05 <= timeout <= 15:
        raise ValueError('动作超时必须为 0.05～15 秒')
    if 'duration_ms' in options:
        if 'frames' in options or type(options['duration_ms']) is not int or not 1 <= options['duration_ms'] <= 1000:
            raise ValueError('时间动作单位无效，不与帧数换算')
    elif type(options.get('frames', 1)) is not int or not 1 <= options.get('frames', 1) <= 120:
        raise ValueError('帧数必须为 1～120')
    if action == 'move' and options.get('direction') not in ('up', 'down', 'left', 'right'):
        raise ValueError('移动方向无效')
    if action == 'press' or (action == 'release' and 'button' in options):
        if options.get('button') not in _BUTTONS | _OPTIONAL_BUTTONS:
            raise ValueError('按钮无效')
    if action == 'click' and any(type(options.get(k)) is not int or options[k] < 0 for k in ('x', 'y')):
        raise ValueError('点击坐标无效')
    if 'duration_ms' in options:
        from .control_time import validate_payload
        validate_payload({'action': action, **options}, dict(engine='emuera', text_input_ready=True,
                         capabilities=['submit'], max_duration_ms=1000,
                         buttons=['up', 'down', 'left', 'right', 'ok', 'cancel']))
    elif action == 'submit':
        raise ValueError('文本提交需要显式时间动作单位')


def validate_runtime(case, state):
    """在首个动作前检查整例静态能力；界面就绪由每步现有桥再次检查。"""
    for step in case['steps']:
        action, options = step['action'], step['options']
        if action not in state.get('capabilities', []):
            raise ValueError('插件未声明用例动作：' + action)
        timed = state.get('protocol') == 2
        if timed != ('duration_ms' in options):
            raise ValueError('用例持续单位与实际桥不匹配，不自动换算')
        if timed:
            from .control_time import validate_payload
            validate_payload({'action': action, **options}, {**state, 'text_input_ready': True})
        else:
            if (action not in ('wait', 'release') and options.get('frames', 1) > state.get('max_input_frames', 120)):
                raise ValueError('用例按键超过插件实际限帧')
            if options.get('button') in _OPTIONAL_BUTTONS and options['button'] not in state.get('buttons', []):
                raise ValueError('插件未声明用例按钮')
            if action == 'click':
                screen = state.get('screen', [])
                if len(screen) != 2 or options['x'] >= screen[0] or options['y'] >= screen[1]:
                    raise ValueError('用例坐标超出实际游戏画面')


def validate_case(case, root):
    if case.get('schema_version') != 1:
        raise ValueError('不支持的用例版本')
    _id(case['case_id'])
    for key, maximum in (('name', 200), ('goal', 500), ('start', 500), ('engine', 100)):
        _text(case[key], key, maximum)
    steps = case['steps']
    if not isinstance(steps, list) or not 1 <= len(steps) <= 1000:
        raise ValueError('每个用例需要 1～1000 个步骤')
    ids = set()
    for step in steps:
        validate_step(step)
        if step['step_id'] in ids:
            raise ValueError('步骤编号重复')
        ids.add(step['step_id'])
        verified_image(root, step['reference'])
    return case


def _seal(value):
    return {**value, 'fingerprint': admission.fingerprint(value)}


def _unseal(value):
    if not isinstance(value, dict) or value.get('fingerprint') != admission.fingerprint(
            {k: v for k, v in value.items() if k != 'fingerprint'}):
        raise ValueError('定义摘要已变化，请重新检查来源')
    return value


def save_case(report, destination, *, name, start, engine):
    report, destination = path(report), path(destination)
    data = read_json_document(report)
    if data.get('state') != 'finished' or data.get('outcome') != 'passed' or not data.get('steps'):
        raise ValueError('只能保存已复核通过且有实际步骤的路线')
    case = dict(schema_version=1, case_id=uuid.uuid4().hex, name=_text(name, '用例名称', 200),
                goal=_text(data['goal'], '目标', 500), start=_text(start, '起点说明', 500),
                engine=_text(engine, '引擎', 100), steps=[])
    copies = []
    for row in data['steps']:
        if row.get('state') != 'done' or row.get('pause_confirmed') is not True:
            raise ValueError('用例包含未完成步骤或未确认暂停')
        original = verified_image(report.parent, dict(image=row['image'], sha256=row['screenshot_sha256']))
        request = row['request']
        relative = 'images/' + _id(row['step_id']) + '.png'
        step = dict(step_id=row['step_id'], label=request['label'], action=request['action'],
                    options=deepcopy(request['options']), timeout=request['timeout'], check=request['label'],
                    reference=dict(image=relative, sha256=row['screenshot_sha256']))
        validate_step(step)
        case['steps'].append(step)
        copies.append((relative, original.read_bytes()))
    _write_package(destination, 'case.json', _seal(case), copies)
    return read_case(destination)


def _write_package(destination, filename, data, copies):
    if destination.exists():
        raise FileExistsError('输出目录必须全新，不覆盖旧定义或证据：' + str(destination))
    destination.mkdir(parents=True, exist_ok=False)
    # 摘要文件最后写入；中断残留目录不能被当作有效定义使用。
    for relative, body in copies:
        target = destination / relative
        admission.no_links(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(body)
    write_json(destination / filename, data)


def read_case(directory):
    root = path(directory)
    case = _unseal(read_json_document(path(root / 'case.json')))
    return validate_case(case, root)


def save_suite(cases, destination, *, name):
    if not isinstance(cases, list) or not 1 <= len(cases) <= 100:
        raise ValueError('套件需要 1～100 个用例')
    rows, copies, ids = [], [], set()
    for item in cases:
        root = path(item)
        case = deepcopy(read_case(root))
        case.pop('fingerprint')
        if case['case_id'] in ids:
            raise ValueError('套件不能重复加入同一用例')
        ids.add(case['case_id'])
        for step in case['steps']:
            original = verified_image(root, step['reference'])
            relative = 'reference/' + case['case_id'] + '/' + step['step_id'] + '.png'
            step['reference']['image'] = relative
            copies.append((relative, original.read_bytes()))
        rows.append(case)
    suite = _seal(dict(schema_version=1, suite_id=uuid.uuid4().hex,
                       name=_text(name, '套件名称', 200), cases=rows))
    _write_package(path(destination), 'suite.json', suite, copies)
    return load_suite(destination)


def load_suite(directory):
    root = path(directory)
    data = _unseal(read_json_document(path(root / 'suite.json')))
    if data.get('schema_version') != 1:
        raise ValueError('不支持的套件版本')
    _id(data['suite_id'])
    _text(data['name'], '套件名称', 200)
    cases = data['cases']
    if not isinstance(cases, list) or not 1 <= len(cases) <= 100:
        raise ValueError('套件用例数量无效')
    if len({case['case_id'] for case in cases}) != len(cases):
        raise ValueError('用例编号重复')
    for case in cases:
        validate_case(case, root)
    return data
