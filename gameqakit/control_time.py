"""时间协议的边界校验；观察序号不表示游戏帧。"""
import re

BUTTONS = {'up', 'down', 'left', 'right', 'ok', 'cancel'}
LOADING_MODE = 'bakin_title_new_game_v1'
FIELDS = {'move': {'direction', 'duration_ms'}, 'confirm': {'duration_ms'},
          'cancel': {'duration_ms'}, 'wait': {'duration_ms'}, 'resume': set(),
          'submit': {'text', 'duration_ms'}}


def _buttons(value):
    return isinstance(value, list) and all(isinstance(item, str) and item in BUTTONS for item in value)


def validate_state(state):
    if (state.get('timing_mode') != 'duration_ms' or state.get('pause_scope') != 'input'
            or state.get('simulation_pause') is not False or 'frame' in state
            or type(state.get('observation_seq')) is not int or state['observation_seq'] < 0
            or type(state.get('max_duration_ms')) is not int or not 1 <= state['max_duration_ms'] <= 1000
            or not _buttons(state.get('buttons')) or not _buttons(state.get('held'))
            or any(action not in FIELDS or action == 'resume' for action in state['capabilities'])
            or 'submit' in state['capabilities'] and state.get('engine') != 'emuera'):
        raise RuntimeError('时间协议的观察序号、能力或暂停语义无效')
    modes = state.get('loading_modes', [])
    if modes not in ([], [LOADING_MODE]) or modes and state.get('engine') != 'bakin':
        raise RuntimeError('未登记的加载能力声明')


def validate_payload(payload, state):
    action = payload['action']
    extra = set()
    if 'loading_mode' in payload:
        if (payload['loading_mode'] != LOADING_MODE or action != 'confirm'
                or state.get('engine') != 'bakin' or state.get('loading_modes') != [LOADING_MODE]
                or state.get('target_scene') != 'TITLE' or state.get('target_title_state') != 'TITLE'):
            raise ValueError('加载意图仅用于已声明能力的 Bakin 标题新游戏确认')
        extra.add('loading_mode')
    if action not in FIELDS or set(payload) != FIELDS[action] | {'action'} | extra:
        raise ValueError('时间后端仅接受显式毫秒动作，不接受 frames、press/release、click 或额外字段')
    if action == 'resume':
        return
    if action == 'submit':
        text = payload['text']
        if (state.get('engine') != 'emuera' or action not in state.get('capabilities', [])
                or state.get('text_input_ready') is not True
                or not isinstance(text, str) or not text
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 or char in '\u2028\u2029'
                       or 0xd800 <= ord(char) <= 0xdfff for char in text)
                or len(text.encode('utf-16-le')) > 256):
            raise ValueError('文本提交仅支持 Emuera 已声明能力的非空单行文本，最多 128 个 UTF-16 单元')
    duration = payload['duration_ms']
    if type(duration) is not int or not 1 <= duration <= state['max_duration_ms']:
        raise ValueError(f"duration_ms 必须为 1..{state['max_duration_ms']} 的整数")
    button = (payload.get('direction') if action == 'move' else 'ok' if action == 'confirm'
              else 'cancel' if action == 'cancel' else 'ok' if action == 'submit' else None)
    if action == 'move' and button not in {'up', 'down', 'left', 'right'}:
        raise ValueError('移动方向必须为 up/down/left/right')
    if button is not None and button not in state['buttons']:
        raise ValueError('时间后端未声明此按钮能力')


def validate_result(result, request):
    keyed = request['payload']['action'] not in ('resume', 'wait')
    if (request['payload']['action'] == 'submit'
            and result.get('submitted_text') != request['payload']['text']):
        raise RuntimeError('缺少原处理器对本次文本提交的消费证据')
    loading = request['payload'].get('loading_mode') == LOADING_MODE
    if loading:
        elapsed = result.get('loading_elapsed_ms')
        reviewed = result.get('reviewed_observation_seq')
        if (result.get('result_kind') != LOADING_MODE or result.get('paused') is not True
                or result.get('visual_reviewed') is not True or result.get('map_loading') is not False
                or result.get('map_fade') != 'None' or result.get('target_scene') != 'MAP'
                or not isinstance(result.get('loading_pause_id'), str)
                or not re.fullmatch('[A-Za-z0-9_-]{1,64}', result['loading_pause_id'])
                or type(elapsed) is not int or not 0 <= elapsed <= 300000
                or type(reviewed) is not int or not request['after_observation_seq'] < reviewed <= result.get('observation_seq', -1)):
            raise RuntimeError('加载缺少暂停、真实释放、地图完成或本次画面审核证据')
    elif result.get('result_kind') is not None:
        raise RuntimeError('普通动作不能接收加载回执')
    start, end = result.get('started_monotonic_ms'), result.get('completed_monotonic_ms')
    if (result.get('consumed') is not keyed or result.get('press_consumed') is not keyed
            or result.get('release_consumed') is not keyed
            or type(result.get('observation_seq')) is not int
            or result['observation_seq'] <= request['after_observation_seq']
            or result.get('pause_id') != request.get('pause_id', '')
            or result.get('timing_mode') != 'duration_ms' or result.get('pause_scope') != 'input'
            or result.get('simulation_pause') is not False or result.get('held') != []
            or type(start) is not int or type(end) is not int or not 0 <= end - start <= (305000 if loading else 5000)
            or not isinstance(result.get('screenshot_sha256'), str)
            or not re.fullmatch('[0-9a-f]{64}', result['screenshot_sha256'])
            or 'frame' in result or 'capture_frame' in result):
        raise RuntimeError('缺少时间动作后的新观察、输入消费或松键证据，停止自动操作')
