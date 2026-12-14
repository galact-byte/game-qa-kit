"""Audio-boundary instrumentation for the authored Ren'Py fixture only."""
import math
import struct
import wave


PROBE = '''init -999 python:
    import builtins as _ap_builtins
    import json as _ap_json
    import os as _ap_os
    from renpy.audio import renpysound as _ap_native
    _ap_builtins.gameqa_audio_probe = dict(writes={}, playback=[], initial=None, phase="initial")
    _ap_original_volume = _ap_native.set_volume
    def _ap_record_volume(number, volume):
        state = _ap_builtins.gameqa_audio_probe
        key = str(number)
        previous = state["writes"].get(key, dict(count=0, maximum=0.0))
        state["writes"][key] = dict(count=previous["count"] + 1,
            maximum=max(previous["maximum"], volume), last=volume)
        return _ap_original_volume(number, volume)
    _ap_native.set_volume = _ap_record_volume
    def _ap_record_playback(original):
        def record(number, *args, **kwargs):
            state = _ap_builtins.gameqa_audio_probe
            state["playback"].append(dict(number=number,
                volume=state["writes"].get(str(number), {}).get("last")))
            return original(number, *args, **kwargs)
        return record
    _ap_native.play = _ap_record_playback(_ap_native.play)
    _ap_native.queue = _ap_record_playback(_ap_native.queue)
init python:
    renpy.music.register_channel("gameqa_custom", mixer="music", loop=True)
    renpy.music.register_channel("gameqa_late", mixer="music", loop=True)
    def _ap_preferences():
        return dict(volumes=dict(renpy.game.preferences.volumes),
            mute=dict(renpy.game.preferences.mute))
    def _ap_begin(name, abnormal):
        if name != "start":
            return
        for channel in ("voice", "movie"):
            _ap_native.set_volume(renpy.audio.audio.get_channel(channel).number, .67)
        for channel in ("music", "sound", "voice", "gameqa_custom"):
            renpy.music.play("probe.wav", channel=channel, loop=True)
        state = _ap_builtins.gameqa_audio_probe
        state["initial"] = _ap_preferences()
    config.label_callbacks.append(_ap_begin)
    def _ap_poll():
        state = _ap_builtins.gameqa_audio_probe
        if state["initial"] is None:
            return
        root = _ap_os.environ["GAMEQA_FIXTURE_ROOT"]
        # 标准 voice 会在交互开始时被引擎清空，在周期回调补播以覆盖真实解码。
        if renpy.music.get_playing(channel="voice") is None:
            renpy.music.play("probe.wav", channel="voice", loop=True)
        if _ap_os.path.exists(_ap_os.path.join(root, "raise-volume")) and state["phase"] == "initial":
            renpy.game.preferences.volumes["music"] = .73
            renpy.game.preferences.mute["music"] = False
            renpy.music.set_volume(.83, channel="music")
            renpy.music.play("probe.wav", channel="gameqa_late", loop=True)
            state["phase"] = "raised"
            state["expected"] = _ap_preferences()
        names = ("music", "sound", "voice", "movie", "gameqa_custom")
        if state["phase"] == "raised":
            # 读档恢复交互起点的音频上下文，外部探针状态不回滚；重新发起迟播以验证读档后的原生增益。
            if renpy.music.get_playing(channel="gameqa_late") is None:
                renpy.music.play("probe.wav", channel="gameqa_late", loop=True)
            names += ("gameqa_late",)
        report = dict(writes=state["writes"], playback=state["playback"], initial=state["initial"],
            expected=state.get("expected", state["initial"]), preferences=_ap_preferences(),
            phase=state["phase"], channels={name: renpy.audio.audio.get_channel(name).number for name in names},
            positions={name: renpy.music.get_pos(channel=name) for name in names if name != "movie"},
            channel_volume=renpy.audio.audio.get_channel("music").context.secondary_volume)
        path = _ap_os.path.join(root, "audio-probe.json")
        with open(path + ".part", "w", encoding="utf-8") as stream:
            _ap_json.dump(report, stream)
        _ap_os.replace(path + ".part", path)
    config.periodic_callbacks.append(_ap_poll)
'''


def install_audio_probe(root):
    (root / 'game/audio-probe.rpy').write_text(PROBE, encoding='utf-8')
    with wave.open(str(root / 'game/probe.wav'), 'wb') as stream:
        stream.setparams((1, 2, 22050, 0, 'NONE', 'not compressed'))
        stream.writeframes(b''.join(struct.pack('<h', int(3000 * math.sin(2 * math.pi * 440 * n / 22050)))
                                   for n in range(22050 * 3)))
