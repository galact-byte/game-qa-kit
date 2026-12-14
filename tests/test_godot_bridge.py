"""Godot 桥真实运行回归；显式提供已有引擎程序后才运行。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import hashlib
import json
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest

from PIL import Image, ImageChops
from gameqakit.control import BridgeClient, write_connection
from gameqakit.sessions import open_shared, read_json, write_json

BRIDGE = Path(__file__).resolve().parents[1] / 'plugins/godot/GameQaBridge.gd'
RUNTIME = os.environ.get('GAMEQAKIT_TEST_GODOT', '')


def fixture_pack(path, *, black=False, bright_speck=False, no_focus=False, render_control=False, native_opengl=False,
                 audio_probe=False, storage_probe=False, slow_duplicate_publish=False):
    """自写场景以真实 Input 查询移动方块，不替桥生成动作或回执。"""
    files = {
        '.godot/global_script_class_cache.cfg': b'list=[]\n',
        'project.godot': b'''config_version=5
[application]
config/name="GameQA Godot Fixture"
run/main_scene="res://main.tscn"
config/use_custom_user_dir=true
config/custom_user_dir_name="gameqa-godot-fixture"
[display]
window/size/viewport_width=320
window/size/viewport_height=240
[rendering]
renderer/rendering_method="gl_compatibility"
''',
        'main.tscn': b'''[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://main.gd" id="1"]
[node name="Fixture" type="Node2D"]
script = ExtResource("1")
''',
        'main.gd': ('''extends Node2D
var marker: ColorRect
var clicks = 0
var confirms = 0
func _ready():
    var background = ColorRect.new()
    background.color = Color.BLACK if %s else Color(0.12, 0.16, 0.22)
    background.size = Vector2(320, 240)
    add_child(background)
    marker = ColorRect.new()
    marker.color = Color.BLACK if %s else Color8(255, 128, 32)
    marker.size = Vector2(32, 32)
    marker.position = Vector2(60, 100)
    add_child(marker)
    if not %s:
        var button = Button.new()
        button.text = "Test"
        button.position = Vector2(210, 150)
        button.size = Vector2(80, 40)
        button.pressed.connect(func():
            clicks += 1
            marker.color = Color.RED)
        add_child(button)
    if %s:
        var speck = ColorRect.new()
        speck.color = Color.WHITE
        speck.size = Vector2.ONE
        speck.position = Vector2(2, 2)
        add_child(speck)
func _process(_delta):
    if Input.is_action_just_pressed("ui_accept"):
        confirms += 1
        if FileAccess.file_exists(OS.get_environment("GAMEQA_FIXTURE_STATE") + ".blank"):
            var cover = ColorRect.new()
            cover.color = Color.BLACK
            cover.size = Vector2(320, 240)
            add_child(cover)
            OS.delay_msec(220)
    if Input.is_action_pressed("ui_right"):
        marker.position.x += 4
    if Input.is_action_pressed("ui_left"):
        marker.position.x -= 4
    var fixture_path = OS.get_environment("GAMEQA_FIXTURE_STATE")
    var output = FileAccess.open(fixture_path + ".part", FileAccess.WRITE)
    output.store_string(JSON.stringify({"x": marker.position.x,
        "right_pressed": Input.is_action_pressed("ui_right"),
        "left_pressed": Input.is_action_pressed("ui_left"),
        "mouse_pressed": Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT),
        "clicks": clicks, "confirms": confirms,
        "user_data_dir": OS.get_user_data_dir()}))
    output.close()
    DirAccess.rename_absolute(fixture_path + ".part", fixture_path)
''' % ('true' if black else 'false', 'true' if black else 'false',
       'true' if black else 'false', 'true' if bright_speck else 'false')).encode(),
    }
    if storage_probe:
        # 遥测只在内容变化时发布，避免空闲每帧的同步替换阻塞游戏主循环。
        files['main.gd'] = files['main.gd'].replace(b'var confirms = 0\n', b'var confirms = 0\nvar last_fixture_state = ""\n').replace(
            b'    var output = FileAccess.open(fixture_path + ".part", FileAccess.WRITE)\n    output.store_string(JSON.stringify(',
            b'    var fixture_state = JSON.stringify(').replace(
            b'        "user_data_dir": OS.get_user_data_dir()}))\n    output.close()\n    DirAccess.rename_absolute(fixture_path + ".part", fixture_path)', b'''        "user_data_dir": OS.get_user_data_dir()})
    if fixture_state == last_fixture_state:
        return
    var output = FileAccess.open(fixture_path + ".part", FileAccess.WRITE)
    if output == null:
        return
    output.store_string(fixture_state)
    var write_ok = output.get_error() == OK
    output.close()
    if write_ok and DirAccess.rename_absolute(fixture_path + ".part", fixture_path) == OK:
        last_fixture_state = fixture_state''')
        files['main.gd'] = files['main.gd'].replace(b'func _ready():\n', b'''var saves = 0
var loads = 0
var storage_result = "idle"
func _ready():
''').replace(b'func _process(_delta):\n', b'''func save_progress():
    var output = FileAccess.open("user://progress.json", FileAccess.WRITE)
    if output == null:
        storage_result = "open_failed"
        return
    output.store_string(JSON.stringify({"version": 1, "x": marker.position.x}))
    var error = output.get_error()
    output.close()
    if error != OK:
        storage_result = "write_failed"
        return
    saves += 1
    storage_result = "saved"
func load_progress():
    if not FileAccess.file_exists("user://progress.json"):
        storage_result = "missing"
        return
    var input = FileAccess.open("user://progress.json", FileAccess.READ)
    if input == null:
        storage_result = "open_failed"
        return
    var body = input.get_as_text()
    input.close()
    var parser = JSON.new()
    if parser.parse(body) != OK:
        storage_result = "invalid"
        return
    var saved = parser.data
    if not (saved is Dictionary) or saved.get("version") != 1:
        storage_result = "invalid"
        return
    if typeof(saved.get("x")) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(float(saved.x)):
        storage_result = "invalid"
        return
    marker.position.x = float(saved.x)
    loads += 1
    storage_result = "loaded"
func _process(_delta):
    if Input.is_action_just_pressed("ui_up"):
        save_progress()
    if Input.is_action_just_pressed("ui_down"):
        load_progress()
''').replace(b'        "clicks": clicks, "confirms": confirms,\n', b'''        "clicks": clicks, "confirms": confirms,
        "up_pressed": Input.is_action_pressed("ui_up"),
        "down_pressed": Input.is_action_pressed("ui_down"),
        "saves": saves, "loads": loads, "storage_result": storage_result,
''')
    if audio_probe:
        files['main.gd'] = files['main.gd'].replace(b'func _ready():\n', b'''var audio: AudioStreamPlayer
var audio_restarts = 0
func _ready():
    audio = AudioStreamPlayer.new()
    var wave = AudioStreamWAV.new()
    wave.format = AudioStreamWAV.FORMAT_8_BITS
    wave.mix_rate = 11025
    var samples = PackedByteArray()
    samples.resize(11025 * 16)
    for index in range(samples.size()):
        samples[index] = 112 if index % 2 else 144
    wave.data = samples
    wave.loop_mode = AudioStreamWAV.LOOP_FORWARD
    wave.loop_end = samples.size()
    audio.stream = wave
    audio.volume_db = -30
    add_child(audio)
    # Never send the test signal to a real output device, including a broken launch path.
    if AudioServer.get_driver_name() == "Dummy":
        audio.play()
''').replace(b'func _process(_delta):\n', b'''func _process(_delta):
    if audio_restarts == 0 and FileAccess.file_exists(OS.get_environment("GAMEQA_FIXTURE_STATE") + ".restart-audio"):
        AudioServer.set_bus_mute(0, false)
        AudioServer.set_bus_volume_db(0, 6)
        audio.volume_db = 6
        audio.stream = audio.stream.duplicate()
        if AudioServer.get_driver_name() == "Dummy":
            audio.play()
        audio_restarts += 1
''').replace(b'        "clicks": clicks, "confirms": confirms,\n', b'''        "clicks": clicks, "confirms": confirms,
        "audio_driver": AudioServer.get_driver_name(), "audio_playing": audio.playing,
        "playback_position": audio.get_playback_position(), "audio_restarts": audio_restarts,
        "master_muted": AudioServer.is_bus_mute(0), "master_volume_db": AudioServer.get_bus_volume_db(0),
''')
    if render_control:
        files['main.gd'] = files['main.gd'].replace(b'func _process(_delta):\n', b'''func _process(_delta):
    if FileAccess.file_exists(OS.get_environment("GAMEQA_FIXTURE_STATE") + ".no-auto-draw"):
        RenderingServer.render_loop_enabled = false
''').replace(b'        "clicks": clicks, "confirms": confirms,\n', b'''        "clicks": clicks, "confirms": confirms,
        "render_loop_enabled": RenderingServer.render_loop_enabled,
''')
    if native_opengl:
        # Windows 桥夹具固定原生 OpenGL，避免 ANGLE 自动检测的 WMI 查询占用启动预算。
        files['project.godot'] = files['project.godot'].replace(
            b'renderer/rendering_method="gl_compatibility"\n',
            b'renderer/rendering_method="gl_compatibility"\ngl_compatibility/fallback_to_angle=false\n')
    if no_focus:
        files['project.godot'] = files['project.godot'].replace(
            b'[display]\n', b'[display]\nwindow/size/no_focus=true\n')
    if slow_duplicate_publish:
        files['main.gd'] = files['main.gd'].replace(
            b'DirAccess.rename_absolute(fixture_path + ".part", fixture_path)',
            b'publish_fixture(fixture_path + ".part", fixture_path)') + b'''
func publish_fixture(source: String, target: String) -> Error:
    if FileAccess.file_exists(target) and FileAccess.get_file_as_string(source) == FileAccess.get_file_as_string(target):
        OS.delay_msec(3000)
    return DirAccess.rename_absolute(source, target)
'''
    index, contents = struct.pack('<I', len(files)), b''
    for name, data in files.items():
        encoded = ('res://' + name).encode() + b'\0'
        encoded += bytes(-len(encoded) % 4)
        index += (struct.pack('<I', len(encoded)) + encoded + struct.pack('<QQ', len(contents), len(data))
                  + hashlib.md5(data).digest() + struct.pack('<I', 0))
        contents += data + bytes(-len(data) % 16)
    base = (96 + len(index) + 15) // 16 * 16
    header = struct.pack('<4s5IQ16I', b'GDPC', 2, 4, 5, 1, 2, base, *([0] * 16))
    path.write_bytes(header + index + bytes(base - 96 - len(index)) + contents)


@unittest.skipUnless(os.name == 'nt' and RUNTIME, '需 Windows 与 GAMEQAKIT_TEST_GODOT 已有引擎程序')
class GodotBridgeTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(BRIDGE.is_file(), 'Godot 控制桥尚未实现')
        self.temp = tempfile.TemporaryDirectory(prefix='gameqa-godot-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        evidence = os.environ.get('GAMEQAKIT_TEST_EVIDENCE')
        if evidence:
            self.addCleanup(lambda: shutil.copytree(self.root, Path(evidence) / self.id().split('.')[-1],
                dirs_exist_ok=True, ignore=shutil.ignore_patterns('*.exe', '*.pck', 'appdata', 'localappdata', 'tmp')))
        self.exe = self.root / 'fixture.exe'
        shutil.copy2(RUNTIME, self.exe)
        self.directory = self.root / 'bridge'
        self.directory.mkdir()
        for name in ('tmp', 'appdata', 'localappdata'):
            (self.root / name).mkdir()

    def start(self, *, black=False, bright_speck=False, wrong_session=False, render_control=False,
              audio_probe=False, audio_driver='Dummy', storage_probe=False, bridge_session='fixture-session',
              slow_duplicate_publish=False):
        from gameqakit.desktop import DesktopProcess
        fixture_pack(self.root / 'fixture.pck', black=black, bright_speck=bright_speck,
                     render_control=render_control, native_opengl=True, audio_probe=audio_probe, storage_probe=storage_probe,
                     slow_duplicate_publish=slow_duplicate_publish)
        self.host = DesktopProcess([str(self.exe), '--main-pack', str(self.root / 'fixture.pck'),
            '--script', str(BRIDGE), *(['--audio-driver', audio_driver] if audio_driver else []), '--max-fps', '60',
            '--log-file', str(self.root / 'godot.log')], cwd=self.root, env={
                'GAMEQAKIT_BRIDGE_DIR': str(self.directory), 'GAMEQAKIT_SESSION_ID': bridge_session,
                'GAMEQA_FIXTURE_STATE': str(self.root / 'fixture-state.json'),
                'APPDATA': str(self.root / 'appdata'), 'LOCALAPPDATA': str(self.root / 'localappdata'),
                'TEMP': str(self.root / 'tmp'), 'TMP': str(self.root / 'tmp')})
        self.host.__enter__()
        self.addCleanup(self.host.close)
        write_connection(self.directory, {'protocol': 1, 'session_id': 'other-session' if wrong_session else bridge_session,
            'pid': self.host.pid, 'exe_path': str(self.exe), 'engine': 'godot'})
        self.client = BridgeClient(self.directory, pid=self.host.pid, exe_path=str(self.exe))
        self.host.run()
        return self.until(lambda: ((self.directory / 'status.json').exists()
            and (self.client.status().get('observation_seq', 0) > 0 or self.client.status().get('error')))
            or not self.host.alive())

    def until(self, condition, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = condition()
            if result:
                return result
            time.sleep(.02)
        log = (self.root / 'godot.log').read_text(encoding='utf-8', errors='replace') if (self.root / 'godot.log').exists() else ''
        self.fail('Godot 条件未达成：' + log[-3000:])

    def fixture(self):
        # 测试夹具状态不参与桥判定，仅独立核对真实场景读取到的输入。
        try:
            return read_json(self.root / 'fixture-state.json')
        except (OSError, ValueError):
            return {}

    def test_starts_paused_with_real_scene_preview_and_isolated_user_data(self):
        self.start()
        state = self.client.status()
        self.assertTrue(state['connected'])
        self.assertTrue(state['paused'])
        self.assertEqual(state['held'], [])
        self.assertEqual(state['screen'], [320, 240])
        self.assertEqual(self.fixture()['x'], 60)
        self.assertTrue(Path(self.fixture()['user_data_dir']).is_relative_to(self.root))
        with Image.open(self.directory / state['observation_screenshot']) as shot:
            self.assertEqual(shot.getpixel((65, 105))[:3], (255, 128, 32))

    def test_dummy_audio_driver_is_reported_without_relying_on_master_mute(self):
        self.start(audio_probe=True)
        self.until(lambda: self.fixture().get('audio_playing'))
        native = self.fixture()
        self.assertEqual(native['audio_driver'], 'Dummy')
        self.assertFalse(native['master_muted'])
        state = self.client.status()
        self.assertEqual(state['audio_driver'], 'Dummy')
        self.assertIs(state['audio_muted'], True)
        (self.root / 'audio-probe.json').write_text(
            json.dumps({'native': native, 'bridge': state}, indent=2), encoding='utf-8')

    def test_dummy_audio_keeps_playing_after_volume_raise_and_stream_reload(self):
        self.start(audio_probe=True)
        self.until(lambda: self.fixture().get('audio_playing'))
        initial = self.fixture()
        self.client.resume(command_id='resume')
        self.client.action('wait', frames=12, command_id='playing')
        playing = self.fixture()
        self.assertGreater(playing['playback_position'], initial['playback_position'])
        (self.root / 'fixture-state.json.restart-audio').touch()
        self.until(lambda: self.fixture().get('audio_restarts') == 1)
        self.client.action('wait', frames=12, command_id='reloaded')
        reloaded = self.fixture()
        self.assertTrue(reloaded['audio_playing'])
        self.assertGreater(reloaded['playback_position'], 0)
        self.assertAlmostEqual(reloaded['master_volume_db'], 6, places=4)
        self.assertFalse(reloaded['master_muted'])
        self.assertEqual(reloaded['audio_driver'], 'Dummy')
        state = self.client.status()
        self.assertIs(state['audio_muted'], True)
        self.assertEqual(state['audio_driver'], 'Dummy')
        self.assertGreater(state['frame'], 24)
        (self.root / 'audio-probe.json').write_text(json.dumps(
            {'initial': initial, 'playing': playing, 'reloaded': reloaded, 'bridge': state}, indent=2),
            encoding='utf-8')

    def test_non_dummy_audio_driver_is_not_reported_as_muted(self):
        self.start(audio_probe=True, audio_driver=None)
        self.until(lambda: 'audio_driver' in self.fixture())
        native = self.fixture()
        if native['audio_driver'] == 'Dummy':
            self.skipTest('本机默认音频驱动回退 Dummy，未覆盖非 Dummy 分支')
        self.assertFalse(native['audio_playing'])
        state = self.client.status()
        self.assertEqual(state['audio_driver'], native['audio_driver'])
        self.assertIs(state['audio_muted'], False)
        (self.root / 'audio-probe.json').write_text(
            json.dumps({'native': native, 'bridge': state}, indent=2), encoding='utf-8')

    def test_input_moves_actual_scene_and_releases_before_receipt(self):
        self.start()
        self.client.resume(command_id='resume')
        before = Image.open(self.directory / 'screenshots/resume.png').convert('RGB')
        result = self.client.action('move', direction='right', frames=10, command_id='right')
        self.assertEqual(self.fixture()['x'], 100)
        self.assertFalse(self.fixture()['right_pressed'])
        self.assertTrue(result['consumed'])
        after = Image.open(result['screenshot']).convert('RGB')
        self.assertIsNotNone(ImageChops.difference(before, after).getbbox())
        self.assertEqual(after.getpixel((105, 105)), (255, 128, 32))
        self.assertEqual(self.client.status()['held'], [])
        again = self.client.action('move', direction='right', frames=10, command_id='right')
        self.assertEqual(again['screenshot_sha256'], result['screenshot_sha256'])
        self.assertEqual(self.fixture()['x'], 100)

    def test_released_status_is_visible_when_action_receipt_appears(self):
        bridge = self.root / 'delayed-receipt-bridge.gd'
        original = BRIDGE.read_text(encoding='utf-8')
        publication = '    return _write_buffer(name, JSON.stringify(value).to_utf8_buffer())'
        self.assertEqual(original.count(publication), 1)
        bridge.write_text(original.replace(publication, '''    var published = _write_buffer(name, JSON.stringify(value).to_utf8_buffer())
    if name == "results/right.json":
        OS.delay_msec(350)
    return published'''), encoding='utf-8')
        # 只延长真实文件发布间隙，输入、松键和取图仍执行原桥逻辑。
        with patch(__name__ + '.BRIDGE', bridge):
            self.start()
        self.client.resume(command_id='resume')
        result = self.client.action('move', direction='right', frames=10, command_id='right')
        state = self.client.status()
        self.assertGreaterEqual(state['frame'], result['frame'])
        self.assertEqual(state['held'], [])
        self.assertEqual(self.fixture()['x'], 100)
        self.assertFalse(self.fixture()['right_pressed'])

    def test_idle_storage_telemetry_does_not_block_resume_on_duplicate_publication(self):
        # 模拟已实测的慢文件发布，仅延迟内容完全相同的冗余替换。
        self.start(storage_probe=True, slow_duplicate_publish=True)
        time.sleep(.1)
        resumed = self.client.resume(command_id='resume')
        self.assertTrue(resumed['ok'], resumed)
        result = self.client.action('move', direction='right', frames=6, command_id='right')
        self.assertTrue(result['consumed'], result)
        self.assertEqual(self.fixture()['x'], 84)
        with Image.open(result['screenshot']) as shot:
            self.assertEqual(shot.getpixel((89, 105))[:3], (255, 128, 32))
        self.client.action('move', direction='up', frames=2, command_id='save')
        self.assertEqual(self.fixture()['storage_result'], 'saved')
        self.assertEqual(self.fixture()['saves'], 1)
        self.assertEqual(self.client.status()['held'], [])

    def test_click_reaches_normal_gui_and_mouse_is_released(self):
        self.start()
        self.client.resume(command_id='resume')
        result = self.client.action('click', x=230, y=170, frames=2, command_id='click')
        self.assertEqual(self.fixture()['clicks'], 1)
        self.assertFalse(self.fixture()['mouse_pressed'])
        self.assertEqual(self.client.status()['held'], [])
        with Image.open(result['screenshot']) as shot:
            self.assertEqual(shot.getpixel((65, 105))[:3], (255, 0, 0))

    def test_confirm_reaches_normal_input_action(self):
        self.start()
        self.client.resume(command_id='resume')
        self.client.action('confirm', frames=2, command_id='confirm')
        self.assertEqual(self.fixture()['confirms'], 1)

    def check_legacy_replacement_stall(self, name):
        diagnostic = self.root / 'slow-publication.gd'
        text = BRIDGE.read_text('utf-8').replace('DirAccess.rename_absolute(', '_legacy_rename(')
        text += '''
func _legacy_rename(source: String, target: String) -> Error:
    if target.ends_with("%s") and FileAccess.file_exists(directory.path_join("slow-legacy-rename")):
        if FileAccess.file_exists(target):
            var removed = DirAccess.remove_absolute(target)
            if removed != OK:
                return removed
            OS.delay_msec(2500)
    return DirAccess.rename_absolute(source, target)
''' % name
        diagnostic.write_text(text, encoding='utf-8')
        with patch(__name__ + '.BRIDGE', diagnostic):
            self.start()
        # 模拟阶段记录中的旧目标删除后长停顿，保持原有心跳与命令期限。
        (self.directory / 'slow-legacy-rename').touch()
        self.client.resume(command_id='resume-with-publication-stall')
        result = self.client.action('move', direction='right', frames=2,
                                    command_id='move-with-publication-stall')
        self.assertTrue(result['consumed'], result)
        self.assertEqual(self.client.status()['held'], [])

    def test_status_publication_avoids_legacy_delete_then_move_stall(self):
        self.check_legacy_replacement_stall('status.json')

    def test_image_publication_avoids_legacy_delete_then_move_stall(self):
        self.check_legacy_replacement_stall('screenshots/observation.png')

    def check_publication_with_retained_reader(self, name):
        self.start()
        before = self.client.status()
        with open_shared(self.directory / name) as reader:
            original = reader.read()
            for _ in range(12):
                state = self.client.status()
                self.assertTrue(state.get('connected'), state)
                self.assertFalse(state.get('error'), state)
                time.sleep(.05)
            after = self.client.status()
            self.assertGreater(after['frame'], before['frame'])
            self.assertGreater(after['observation_seq'], before['observation_seq'])
            reader.seek(0)
            self.assertEqual(reader.read(), original)
        self.client.resume(command_id='resume-after-retained-reader')
        self.assertTrue(self.client.action('move', direction='right', frames=2,
                                          command_id='move-after-retained-reader')['consumed'])
        self.assertEqual(self.client.status()['held'], [])

    @unittest.skipUnless(os.name == 'nt', 'Windows 文件替换共享读者回归')
    def test_status_publication_preserves_live_state_with_retained_reader(self):
        self.check_publication_with_retained_reader('status.json')

    @unittest.skipUnless(os.name == 'nt', 'Windows 文件替换共享读者回归')
    def test_image_publication_preserves_live_state_with_retained_reader(self):
        self.check_publication_with_retained_reader('screenshots/observation.png')

    def test_observation_keeps_updating_while_input_is_paused(self):
        self.start()
        before = self.client.status()
        def refreshed():
            state = self.client.status()
            if state['observation_seq'] > before['observation_seq'] and state['frame'] > before['frame']:
                return state
        state = self.until(refreshed)
        self.assertGreater(state['frame'], before['frame'])
        self.assertTrue(state['paused'])
        self.assertEqual(self.fixture()['x'], 60)

    def disable_automatic_rendering(self):
        (self.root / 'fixture-state.json.no-auto-draw').touch()
        self.until(lambda: self.fixture().get('render_loop_enabled') is False)
        frame = self.client.status()['frame']
        self.until(lambda: self.client.status()['frame'] > frame + 3)

    def test_paused_observation_updates_when_automatic_rendering_stops(self):
        self.start(render_control=True)
        self.disable_automatic_rendering()
        before = self.client.status()
        self.until(lambda: self.client.status()['observation_seq'] > before['observation_seq'], timeout=3)
        self.assertTrue(self.client.status()['paused'])
        self.assertEqual(self.fixture()['x'], 60)

    def test_action_returns_fresh_scene_image_without_automatic_rendering(self):
        self.start(render_control=True)
        self.disable_automatic_rendering()
        self.client.resume(command_id='resume', timeout=3)
        result = self.client.action('move', direction='right', frames=10, command_id='right', timeout=3)
        self.assertEqual(self.fixture()['x'], 100)
        self.assertFalse(self.fixture()['right_pressed'])
        self.assertTrue(result['consumed'])
        with Image.open(result['screenshot']) as image:
            image = image.convert('RGB')
            self.assertEqual(image.getpixel((105, 105)), (255, 128, 32))
            self.assertEqual(image.getpixel((65, 105)), image.getpixel((20, 20)))
        self.assertEqual(self.client.status()['held'], [])
        again = self.client.action('move', direction='right', frames=10, command_id='right', timeout=3)
        self.assertEqual(again['screenshot_sha256'], result['screenshot_sha256'])
        self.assertEqual(self.fixture()['x'], 100)

    def assert_release_without_automatic_rendering(self, reason):
        self.start(render_control=True)
        self.disable_automatic_rendering()
        self.client.resume(command_id='resume', timeout=3)
        self.raw_request('long', {'action': 'move', 'direction': 'right', 'frames': 120})
        self.until(lambda: self.fixture().get('right_pressed'))
        if reason == 'manual_pause':
            self.client.pause()
        else:
            write_json(self.directory / 'lease.json', {'session_id': 'fixture-session', 'expires_at': time.time() - 1})
        self.until(lambda: self.client.status()['paused'] and not self.fixture()['right_pressed'])
        self.assertEqual(self.client.result('long')['error'], reason)
        self.assertEqual(self.client.status()['held'], [])

    def test_manual_pause_releases_input_without_automatic_rendering(self):
        self.assert_release_without_automatic_rendering('manual_pause')

    def test_lease_expiry_releases_input_without_automatic_rendering(self):
        self.assert_release_without_automatic_rendering('lease_expired')

    def test_capture_write_failure_stops_active_input(self):
        self.start()
        self.client.resume(command_id='resume')
        self.raw_request('long', {'action': 'move', 'direction': 'right', 'frames': 120})
        self.until(lambda: self.fixture().get('right_pressed'))
        # 仅在本次测试目录用同名目录阻断发布，覆盖安全保存的打开失败路径。
        def block_next_capture():
            target = self.directory / 'screenshots/observation.png'
            target.unlink(missing_ok=True)
            try:
                target.mkdir()
            except FileExistsError:
                return False
            return True
        self.until(block_next_capture)
        self.until(lambda: self.client.status().get('error') == 'capture_write_failed')
        self.until(lambda: not self.fixture().get('right_pressed'))
        self.assertTrue(self.client.status()['paused'])
        self.assertEqual(self.client.status()['capabilities'], [])
        self.assertEqual(self.client.result('long')['status'], 'failed')
        self.assertEqual(self.client.result('long')['error'], 'capture_write_failed')

    def test_native_image_replacement_failure_releases_active_input(self):
        self.start()
        self.client.resume(command_id='resume')
        # 不共享删除权限，迫使安全保存的关闭阶段失败，而不是打开阶段失败。
        with (self.directory / 'screenshots/observation.png').open('rb'):
            self.raw_request('locked-image', {'action': 'move', 'direction': 'right', 'frames': 120})
            self.until(lambda: self.client.status().get('error') == 'capture_write_failed')
            self.until(lambda: not self.fixture().get('right_pressed'))
            state = self.client.status()
            self.assertTrue(state['paused'])
            self.assertEqual(state['held'], [])
            self.assertEqual(state['capabilities'], [])
            result = self.client.result('locked-image')
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error'], 'capture_write_failed')

    def test_first_frame_capture_failure_does_not_hide_consumed_input(self):
        self.start()
        self.client.resume(command_id='resume')
        (self.root / 'fixture-state.json.blank').touch()
        self.raw_request('black-after-confirm', {'action': 'confirm', 'frames': 10})
        self.until(lambda: self.client.status().get('error') == 'blank_capture')
        self.assertEqual(self.fixture()['confirms'], 1)
        result = read_json(self.directory / 'results/black-after-confirm.json')
        self.assertFalse(result['ok'])
        self.assertTrue(result['consumed'])
        self.assertEqual(self.client.status()['held'], [])

    def test_target_exit_is_reported_and_does_not_accept_new_input(self):
        self.start()
        self.host.close()
        self.assertFalse(self.client.status()['connected'])
        with self.assertRaisesRegex(RuntimeError, '目标进程已退出'):
            self.client.resume(command_id='after-exit')

    def test_pause_interrupts_active_action_and_target_reads_release(self):
        self.start()
        self.client.resume(command_id='resume')
        self.raw_request('long', {'action': 'move', 'direction': 'right', 'frames': 120})
        self.until(lambda: self.fixture().get('right_pressed'))
        self.client.pause()
        self.until(lambda: self.client.status().get('paused') and not self.fixture().get('right_pressed'))
        self.assertEqual(self.client.result('long')['status'], 'failed')
        self.assertEqual(self.client.status()['held'], [])
        self.assertLess(self.fixture()['x'], 540)

    def raw_request(self, command_id, payload, *, session='fixture-session', pause_id=''):
        state = self.client.status()
        request = {'protocol': 1, 'session_id': session, 'id': command_id, 'payload': payload,
                   'after_frame': state['frame'], 'pause_id': pause_id, 'created_at': time.time()}
        (self.directory / 'requests').mkdir(exist_ok=True)
        write_json(self.directory / 'requests' / (command_id + '.json'), request)
        write_json(self.directory / 'lease.json', {'session_id': 'fixture-session', 'expires_at': time.time() + 1.5})
        write_json(self.directory / 'request.json', request)

    def test_atomic_lease_renewal_does_not_pause_live_bridge(self):
        self.start()
        resumed = self.client.resume(command_id='resume')
        # 回执先于状态文件发布；先等同一帧状态，避免把启动暂停误判成续租失效。
        self.until(lambda: self.client.status().get('frame', -1) >= resumed['frame'])
        stop = threading.Event()

        def renew():
            count = 0
            while not stop.is_set():
                write_json(self.directory / 'lease.json', {
                    'session_id': 'fixture-session', 'expires_at': time.time() + 1.5})
                count += 1
            return count

        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(renew)
            try:
                deadline = time.monotonic() + 4
                while True:
                    state = self.client.status()
                    if ((state['connected'] and state['paused']) or writer.done()
                            or time.monotonic() >= deadline):
                        break
                    time.sleep(.015)
            finally:
                stop.set()
            count = writer.result()
        self.assertTrue(state['connected'], state)
        self.assertFalse(state['paused'], f'{count} renewals: {state}')
        self.assertGreater(count, 10)
        result = self.client.action('move', direction='right', frames=10, command_id='right')
        self.assertTrue(result['consumed'])
        self.assertEqual(self.fixture()['x'], 100)

    def test_lease_expiry_releases_active_input_without_replaying_command(self):
        self.start()
        self.client.resume(command_id='resume')
        self.raw_request('long', {'action': 'move', 'direction': 'right', 'frames': 120})
        self.until(lambda: self.fixture().get('right_pressed'))
        write_json(self.directory / 'lease.json', {'session_id': 'fixture-session', 'expires_at': time.time() - 1})
        self.until(lambda: self.client.status().get('paused') and not self.fixture().get('right_pressed'))
        self.assertEqual(self.client.result('long')['status'], 'failed')
        self.assertEqual(self.client.status()['error'], 'lease_expired')

    def test_missing_lease_releases_active_input_without_reusing_previous_expiry(self):
        self.start()
        self.client.resume(command_id='resume')
        self.raw_request('long', {'action': 'move', 'direction': 'right', 'frames': 120})
        self.until(lambda: self.fixture().get('right_pressed'))
        lease_path = self.directory / 'lease.json'
        expires_at = read_json(lease_path)['expires_at']

        def remove_lease():
            try:
                lease_path.unlink()
            except PermissionError:
                return False
            return True

        self.until(remove_lease)
        self.until(lambda: self.client.status().get('error') == 'lease_expired')
        state = self.client.status()
        self.assertTrue(state['paused'])
        self.assertLess(state['updated_at'], expires_at)
        self.assertEqual(self.client.result('long')['error'], 'lease_expired')
        self.until(lambda: self.fixture().get('right_pressed') is False)

    def test_stale_pause_generation_cannot_resume(self):
        self.start()
        self.client.pause()
        self.raw_request('stale', {'action': 'resume', 'frames': 1}, pause_id='')
        self.until(lambda: self.client.result('stale')['status'] == 'failed')
        self.assertEqual(self.fixture()['x'], 60)
        self.assertTrue(self.client.status()['paused'])

    def test_invalid_payload_is_rejected_without_input(self):
        self.start()
        self.raw_request('invalid', {'action': 'move', 'direction': 'right', 'frames': 1, 'duration_ms': 10})
        self.until(lambda: self.client.result('invalid')['status'] == 'failed')
        self.assertEqual(self.fixture()['x'], 60)
        self.assertTrue(self.client.status()['paused'])

    def test_black_capture_fails_closed_and_does_not_advertise_control(self):
        self.start(black=True)
        state = self.client.status()
        self.assertTrue(state['paused'])
        self.assertEqual(state['capabilities'], [])
        self.assertTrue(state['error'])
        self.assertEqual(self.fixture()['x'], 60)

    def test_black_capture_with_one_bright_pixel_is_still_rejected(self):
        self.start(black=True, bright_speck=True)
        state = self.client.status()
        self.assertEqual(state['capabilities'], [])
        self.assertEqual(state['error'], 'blank_capture')
        self.assertEqual(self.fixture()['x'], 60)

    def test_wrong_session_never_starts_scene_or_publishes_ready(self):
        self.start(wrong_session=True)
        self.assertFalse(self.host.alive())
        self.assertFalse((self.root / 'fixture-state.json').exists())
        self.assertFalse((self.directory / 'status.json').exists())


if __name__ == '__main__':
    unittest.main()
