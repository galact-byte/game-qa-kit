"""只读接入检查与版本化操作摘要；不启动、不加载、不发游戏输入。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

from .engines import inspect_game


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def file_digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def no_links(path):
    path = Path(path).absolute()
    for item in (path, *path.parents):
        if item.is_symlink() or item.is_junction():
            raise ValueError('reparse_path_rejected：请选择不经过链接的真实目录')


def validate_destination(source, destination):
    source, destination = Path(source).absolute(), Path(destination).absolute()
    no_links(source)
    no_links(destination)
    source, destination = source.resolve(), destination.resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError('overlapping_paths：QA 会话与原游戏目录不能重叠')
    if destination.exists():
        raise ValueError('destination_exists：每次接入必须使用全新会话目录')
    return destination


def inspect(path, *, artifacts=None, checkpoint=None):
    no_links(path)
    result = inspect_game(path)
    result.update(schema_version=1, manual_observation=True, launch_readiness='unknown', blockers=[])

    def block(code, message, field, recovery):
        result['blockers'].append(dict(code=code, message=message, field=field, recovery=recovery))

    if result['engine'] == 'unknown':
        block('unknown_engine', '尚未识别这个游戏的后台接入方式。', 'source', '请正常打开游戏，使用人工盯屏。')
    elif result['engine'] == 'rpgmaker_2000_2003':
        from plugins.easyrpg import prepare as easyrpg
        result['blockers'] = easyrpg.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='easyrpg_authored', profile_id='easyrpg-0.8-rm2k-authored-fixed')
    elif result['engine'] == 'bakin_candidate':
        from plugins.bakin import prepare as bakin
        result['blockers'] = bakin.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='bakin_fixed', profile_id=bakin.BUILD['build_id'])
    elif result['engine'] == 'gamemaker_authored_candidate':
        from plugins.gamemaker import prepare as gamemaker
        result['blockers'] = gamemaker.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='gamemaker_authored', profile_id='gamemaker-2026.0.0.23-yyc-authored-fixed')
    elif result['engine'] == 'artemis_authored_candidate':
        from plugins.artemis import prepare as artemis
        result['blockers'] = artemis.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='artemis_authored', profile_id='artemis-x64-authored-fixed')
    elif result['engine'] in ('unity_mono', 'unity_il2cpp'):
        from plugins.unity import prepare as unity
        result['blockers'] = unity.inspect(Path(result['root']), artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result['profile_id'] = unity.build_profile(result['root'])['profile_id']
    elif result['engine'] in ('rpgmaker_mv', 'rpgmaker_mz'):
        from plugins.rpgmaker_js import prepare as rpgmaker
        result['blockers'] = rpgmaker.inspect(Path(result['root']), artifacts, result['engine'])
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result['profile_id'] = result['engine'] + '-sdk-fixed'
    elif result['engine'] == 'rpgmaker_vxace':
        from plugins.rgss3 import prepare as rgss
        result['blockers'] = rgss.inspect(Path(result['root']), artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result['profile_id'] = rgss.project_profile(result['root'])['profile_id']
    elif result['engine'] == 'wolf_candidate':
        from plugins.wolf import prepare as wolf
        result['blockers'] = wolf.inspect(Path(result['root']), artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result['profile_id'] = 'wolf-official-fixed'
    elif result['engine'] == 'godot4':
        from plugins.godot import prepare as godot
        result['blockers'] = godot.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='godot_authored', profile_id=(godot.component().get('component_id')
                          if sys.platform == 'darwin' else 'godot-4.5.1-authored-fixed'))
    elif result['engine'] == 'renpy_authored_candidate':
        from plugins.renpy import prepare as renpy
        result['blockers'] = renpy.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='renpy_authored', profile_id='renpy-8.3.2-authored-fixed')
    elif result['engine'] == 'tyrano_authored_candidate':
        from plugins.tyrano import prepare as tyrano
        result['blockers'] = tyrano.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='tyrano_authored', profile_id='tyrano-ver5-electron-7.1.2-authored-fixed')
    elif result['engine'] == 'emuera_authored_candidate':
        from plugins.emuera import prepare as emuera
        result['blockers'] = emuera.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='emuera_authored', profile_id='emuera-1.824-authored-fixed')
    elif result['engine'] == 'kirikiri_authored_candidate':
        from plugins.kirikiri import prepare_authored as kirikiri
        result['blockers'] = kirikiri.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='kirikiri_authored', profile_id='kirikiri-2.32.2.426-window-authored-fixed')
    elif result['engine'] == 'flash_authored_candidate':
        from plugins.flash import prepare as flash
        result['blockers'], edge = flash.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='flash_authored', profile_id='flash-ruffle-0.7.1-edge-fixed', artifacts=str(edge))
    elif result['engine'] == 'hsp_authored_candidate':
        from plugins.hsp import prepare_authored as hsp
        result['blockers'] = hsp.inspect(result['root'], artifacts)
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
        if not result['blockers']:
            result.update(adapter='hsp_authored', profile_id='hsp-3.7-x86-authored-fixed')
    elif result.get('profile_id') != 'srpgstudio-x86-fixed':
        result['launch_readiness'] = 'not_migrated'
        block('recipe_unavailable', '已识别引擎，但这个构建尚无已核查的产品启动流程。',
              'source', '仍可人工盯屏；后台接入需先补齐该构建的准备和保存边界。')
    else:
        from plugins.native_input.prepare import RESOURCES, validate_image
        source = Path(result['root'])
        try:
            validate_image(source / 'game.exe')
            for name in RESOURCES:
                item = source / name
                no_links(item)
                if not item.exists():
                    raise ValueError('missing_known_resource:' + name)
            config = (source / 'game.ini').read_bytes()
            if config.count(b'NonActiveAnimationPlay=1') != 1 or config.count(b'NonActiveMusicPlay=0') != 1:
                raise ValueError('unsupported_background_configuration')
        except (OSError, ValueError) as exc:
            block('source_not_ready', str(exc), 'source', '请选择完整、未经准备修改的已登记游戏源目录。')
        artifacts = Path(artifacts).absolute() if artifacts else None
        if artifacts:
            for name in ('native-host.exe', 'native-input.dll'):
                no_links(artifacts / name)
                if not (artifacts / name).is_file():
                    block('missing_artifact', '缺少本机产物：' + name, 'artifacts', '选择已有完整构建目录。')
        else:
            block('missing_artifact', '尚未选择已有原生宿主和控制桥。', 'artifacts', '选择已有构建目录，无需重新安装。')
        result['launch_readiness'] = 'blocked' if result['blockers'] else 'ready'
    native_engines = {'godot4': 'godot', 'hsp_authored_candidate': 'hsp3', 'unity_mono': 'unity_mono',
                      'emuera_authored_candidate': 'emuera'}
    if result['launch_readiness'] == 'ready' and result['engine'] in native_engines:
        from .native_checkpoint import _recipe
        if _recipe(native_engines[result['engine']]).storage_profile(result['root']):
            result['storage_probe'] = True
            if 'storage' not in result['profile_id']:
                result['profile_id'] = result['profile_id'].removesuffix('-fixed') + '-storage-fixed'
    if checkpoint is not None:
        try:
            if result['engine'] == 'rpgmaker_vxace':
                from plugins.rgss3.prepare import checkpoint_snapshot
                result['checkpoint'] = checkpoint_snapshot(checkpoint, source=result['root'], artifacts=artifacts)
            elif result['engine'] in ('rpgmaker_mv', 'rpgmaker_mz'):
                from plugins.rpgmaker_js.prepare import checkpoint_snapshot
                result['checkpoint'] = checkpoint_snapshot(checkpoint, engine=result['engine'],
                    source=result['root'], artifacts=artifacts)
            elif result.get('adapter') in ('easyrpg_authored', 'gamemaker_authored', 'artemis_authored', 'tyrano_authored', 'renpy_authored', 'flash_authored'):
                from .authored_checkpoint import checkpoint_snapshot
                engine = 'tyranoscript' if result['adapter'] == 'tyrano_authored' else result['adapter'].removesuffix('_authored')
                result['checkpoint'] = checkpoint_snapshot(checkpoint, engine=engine,
                    source=result['root'], artifacts=artifacts)
            elif result.get('storage_probe'):
                from .native_checkpoint import checkpoint_snapshot
                result['checkpoint'] = checkpoint_snapshot(checkpoint, engine=native_engines[result['engine']],
                    source=result['root'], artifacts=artifacts)
            else:
                raise ValueError('unsupported_checkpoint_engine：此固定构建未登记停机检查点')
        except (OSError, ValueError) as exc:
            block('checkpoint_not_ready', str(exc), 'checkpoint',
                  'VX Ace 仅 1—7 号测试档；MV/MZ 还需 global 索引。固定自写存读档探针须选择正常停止、含自产档和来源记录的完整会话，不接收裸档。')
            result['launch_readiness'] = 'blocked'
    return result


def make_plan(source, destination, *, artifacts, checkpoint=None):
    result = inspect(source, artifacts=artifacts, checkpoint=checkpoint)
    if result['launch_readiness'] != 'ready':
        raise ValueError('; '.join(row['message'] for row in result['blockers']))
    destination = validate_destination(result['root'], destination)
    source, artifacts = Path(result['root']), Path(result.get('artifacts') or artifacts).absolute()
    if result['engine'] == 'rpgmaker_2000_2003':
        from plugins.easyrpg import prepare as easyrpg
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='easyrpg_authored', engine='easyrpg', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=easyrpg.source_digests(source), artifact_digests=easyrpg.artifact_digests(artifacts),
                       data_policy='blank-authored-rm2k-private-config-save', desktop='private',
                       changes=['仅复制登记的自写 RM2K 场景与独立源码运行时，不带商业工程或原存档',
                                '独立桌面、软件渲染、零输入等首图；配置、存档与临时文件留在会话内',
                                '按正常游戏逻辑消费输入后回执；结束进程树并复核原样本与运行时'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'bakin_candidate':
        from plugins.bakin import prepare as bakin
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='bakin_fixed', engine='bakin', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=bakin.source_digests(source), artifact_digests=bakin.artifact_digests(artifacts),
                       data_policy='blank-bakin-fixed-private-config-save', desktop='private',
                       changes=['仅复制登记的固定商业构建，不带原存档和附带诊断工具',
                                '300 秒内完成复制、原生启动器解包与组件核对，再安装副本引擎桥；播放器保持原始字节',
                                '独立桌面受管启动上限 60 秒；有效首图前零输入，取图上限 3 秒，黑白门槛 0.999',
                                '正常输入查询分别确认按下、持键与释放；结束进程树并核对原件，保留副本证据'])
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'gamemaker_authored_candidate':
        from plugins.gamemaker import prepare as gamemaker
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='gamemaker_authored', engine='gamemaker', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=gamemaker.source_digests(source), artifact_digests=gamemaker.artifact_digests(artifacts),
                       data_policy='blank-authored-gamemaker-yyc-private-runtime', desktop='private',
                       changes=['仅复制登记的自写 YYC 成品与配置，不带商业工程、原存档或开发工具',
                                '独立桌面挂起创建，先绑定会话和目标，再恢复；有效首图前保持输入暂停',
                                '普通 keyboard_check 消费后分别确认按下和松开；不发送用户桌面输入',
                                '结束自有进程树并复核原工程与组件；独立桌面不等于文件系统沙箱'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'artemis_authored_candidate':
        from plugins.artemis import prepare as artemis
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='artemis_authored', engine='artemis', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=artemis.source_digests(source), artifact_digests=artemis.artifact_digests(artifacts),
                       data_policy='blank-authored-artemis-private-save', desktop='private',
                       changes=['只复制登记的自写场景和本机固定运行时，不带商业脚本与原存档',
                                '会话内安装 Lua 输入桥，独立桌面启动，首图合格前保持零输入',
                                '普通场景采样后分别确认按下与松开；保存和临时目录留在副本内',
                                '结束自有进程树并复核原场景和运行时；不分发商业 EXE 或 DLL'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'flash_authored_candidate':
        from plugins.flash import prepare as flash
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='flash_authored', engine='flash', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=flash.source_digests(source), artifact_digests=flash.artifact_digests(artifacts),
                       data_policy='blank-authored-flash-private-edge-profile', desktop='private',
                       changes=['复制已登记自写 SWF 与 Ruffle Web 资源至会话目录',
                                '独立桌面使用固定 Edge 和独立用户配置，首图合格后保持输入暂停',
                                '停止时回收本次浏览器进程树并核对原作品及组件摘要'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] in ('unity_mono', 'unity_il2cpp'):
        from plugins.unity import prepare as unity
        profile = unity.build_profile(source)
        copied_progress = profile['input_backend'] == 'rewired'
        payload = dict(schema_version=1, backend=profile['backend'], engine=result['engine'],
                       unity_profile=profile['profile_id'], source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=unity.source_digests(source),
                       artifact_digests=unity.artifact_digests(artifacts, input_system=profile['input_backend'] == 'input_system',
                                                            rewired=profile['input_backend'] == 'rewired',
                                                            il2cpp=result['engine'] == 'unity_il2cpp'),
                       data_policy='copied-unity-progress-private-identity' if copied_progress else 'blank-unity-identity-preserve-progress', desktop='private',
                       changes=[('固定自写场景：只修改副本的独立产品标识、后台运行、窗口化及启动默认音量，加载已登记的输入与音频夹具' if profile.get('fixture_plugins')
                                 else '只修改副本：复制 SaveData 和 OtherConfigData 以保留初始化及原进度，原目录只读' if copied_progress
                                 else '只修改副本：独立产品标识、后台运行和窗口化设置，不带原 SaveData 和插件'),
                                ('加载 IL2CPP 输入桥、BepInEx 6、匹配的 Doorstop 及已核查离线运行库，不自动更新互操作程序集' if result['engine'] == 'unity_il2cpp'
                                 else '加载所选 Unity 输入后端桥、BepInEx 5 和匹配的 Doorstop；不自动输入'),
                                '随机产品标识使用目录联接将 LocalLow 游戏数据留在 QA 会话内',
                                '启动后确认输入暂停、松键及有效引擎首图；不宣称停止 Unity 仿真',
                                '结束自有进程，核对原目录、原存档和 PlayerPrefs；移除自有联接，保留新进度'])
        unity.validate_runtime_paths(payload, profile)
        _native_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] in ('rpgmaker_mv', 'rpgmaker_mz'):
        from plugins.rpgmaker_js import prepare as rpgmaker
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='rpgmaker_js', engine=result['engine'], source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=fingerprint(rpgmaker.source_digests(source, result['engine'])),
                       artifact_digests=fingerprint(rpgmaker.artifact_digests(artifacts)),
                       data_policy='blank-sdk-progress-private-nwjs-profile', desktop='private',
                       changes=['只修改副本：完整工程与已登记 NW.js，不带原存档',
                                '加载现有 JavaScript 控制桥；随机产品标识、独立浏览器数据与临时目录',
                                '初始暂停、松键并取得有效引擎首图；不自动输入',
                                '结束自有进程并核对原工程、运行时和原浏览器数据；保留新增进度'])
        if checkpoint is not None:
            validate_destination(result['checkpoint']['directory'], destination)
            payload['checkpoint'] = result['checkpoint']
            payload['data_policy'] = 'checkpoint-sdk-progress-private-nwjs-profile'
            payload['changes'][0] = '只修改副本：完整登记工程与 NW.js；仅带摘要所列专用测试档及索引，不带原 save 目录'
            payload['changes'].append('准备时核验并复制检查点后再生成启动基线；不写回检查点或原档，仅接受 1—7 号测试档')
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'rpgmaker_vxace':
        from plugins.rgss3 import prepare as rgss
        validate_destination(artifacts, destination)
        commercial = result['profile_id'] == rgss.COMMERCIAL_PROFILE['profile_id']
        payload = dict(schema_version=1, backend='rgss3', engine=result['engine'], source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=fingerprint(rgss.source_digests(source)),
                       artifact_digests=fingerprint(rgss.artifact_digests(artifacts, commercial=commercial)),
                       data_policy='blank-sdk-progress-private-rgss301', desktop='private',
                       changes=['只修改副本：固定 VX Ace SDK 与已登记 RGSS301，不带原存档',
                                '仅副本配置改用 RGSS301；在已核查 Main 入口前加载现有 RGSS3 控制桥',
                                '初始暂停、松键并取得有效引擎首图；不自动输入，不宣称停止仿真',
                                '结束自有进程并核对原工程与 DLL；新存档留在 QA 副本中'])
        if commercial:
            payload.update(profile_id=result['profile_id'], data_policy='blank-commercial-progress-private-rgss300',
                           changes=['只修改全新副本：固定商业工程与原配 RGSS300，不带原存档或全局进度',
                                    '安全展开已登记 RGSS3 归档，在已核查实际入口前加载现有桥；DLL 与 INI 保留原字节',
                                    '独立桌面初始暂停、松键并取得有效首图；不自动输入',
                                    '结束自有进程并核对原工程与 DLL；新存档只留 QA 副本'])
        if checkpoint is not None:
            validate_destination(result['checkpoint']['directory'], destination)
            payload['checkpoint'] = result['checkpoint']
            payload['data_policy'] = ('checkpoint-commercial-progress-private-rgss300' if commercial
                                      else 'checkpoint-sdk-progress-private-rgss301')
            payload['changes'][0] = ('只修改副本：固定商业工程与原配 RGSS300；仅带摘要所列专用测试检查点' if commercial
                                     else '只修改副本：固定 VX Ace SDK 与已登记 RGSS301；仅带摘要所列专用测试检查点')
            payload['changes'].append('准备时核验并复制检查点后再生成启动基线；不写回检查点或原档，9 号档禁止导入')
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'wolf_candidate':
        from plugins.wolf import prepare as wolf
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='wolf', source=str(source), destination=str(destination),
                       artifacts=str(artifacts), source_digests=fingerprint(wolf.source_digests(source)),
                       artifact_digests=wolf.artifact_digests(artifacts),
                       data_policy='blank-official-wolf-preserve-progress', desktop='private',
                       changes=['只修改全新官方范例副本，不带原存档、Tool 或 MTool，原目录只读',
                                '加载已选择的 Wolf 原生桥和注入器；仅此子进程创建时禁用旧扩展点，不改系统设置',
                                '显式零按键初始化，最多 120 完整循环／3 秒，首张有效图后暂停，不自动执行菜单',
                                '默认旧入口不变；结束自有 Job 并核对原目录与产物，保留新进度和失败证据'])
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'godot4':
        from plugins.godot import prepare as godot
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='godot_authored', engine='godot', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=godot.source_digests(source), artifact_digests=godot.artifact_digests(artifacts),
                       data_policy='blank-authored-godot-private-user-dir',
                       desktop='nonactivating' if sys.platform == 'darwin' else 'private',
                       platform='darwin-arm64' if sys.platform == 'darwin' else 'win32-x64',
                       changes=['只复制已登记自写场景、固定运行时与工具自带的控制桥，不带存档',
                                ('使用不激活窗口和会话内用户目录；暂停等首图，不自动输入' if sys.platform == 'darwin'
                                 else '使用独立桌面和会话内用户目录；暂停等首图，不自动输入'),
                                '结束自有进程，保留截图和回执；不支持商业游戏'])
        _native_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'renpy_authored_candidate':
        from plugins.renpy import prepare as renpy
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='renpy_authored', engine='renpy', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=renpy.source_digests(source), artifact_digests=renpy.artifact_digests(artifacts),
                       data_policy='blank-authored-renpy-private-saves', desktop='private',
                       changes=['仅复制登记的自写脚本和固定运行时文件，不复制商业工程、原存档或原持久数据',
                                '初始暂停，零输入等待有效首图；存档、持久数据和临时文件留在新会话目录',
                                '结束自有进程并核对原样本及运行时；保留回执与截图'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'tyrano_authored_candidate':
        from plugins.tyrano import prepare as tyrano
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='tyrano_authored', engine='tyranoscript', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=tyrano.source_digests(source), artifact_digests=tyrano.artifact_digests(artifacts),
                       data_policy='blank-authored-tyrano-private-user-data', desktop='private',
                       changes=['仅复制已登记运行组件与自写场景，不带商业工程、存档或浏览器数据',
                                '在独立桌面初始暂停，零输入等待有效首图；用户数据与临时文件留在会话内',
                                '结束自有进程并核对原组件和场景；保留回执与截图'])
        _authored_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'emuera_authored_candidate':
        from plugins.emuera import prepare as emuera
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='emuera_authored', engine='emuera', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=emuera.source_digests(source), artifact_digests=emuera.artifact_digests(artifacts),
                       data_policy='blank-authored-emuera-private-saves', desktop='private',
                       changes=['仅复制已登记的运行时与自写场景；在副本中构建 GameQA 启动器',
                                '在独立桌面暂停等待首图，存档和临时文件留在新会话目录',
                                '结束自有进程并核对原组件和场景，保留回执与截图'])
        emuera.validate_runtime_paths(payload)
        _native_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'kirikiri_authored_candidate':
        from plugins.kirikiri import prepare_authored as kirikiri
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='kirikiri_authored', engine='kirikiri', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=kirikiri.source_digests(source), artifact_digests=kirikiri.artifact_digests(artifacts),
                       data_policy='blank-authored-kirikiri-private-saves', desktop='private',
                       changes=['仅复制登记的自写 Window 脚本、固定运行时与工具自带控制桥',
                                '使用独立桌面，零输入等有效首图，存档和临时文件留在新会话目录',
                                '结束自有进程并核对原组件与场景，保留回执和截图'])
        return {**payload, 'fingerprint': fingerprint(payload)}
    if result['engine'] == 'hsp_authored_candidate':
        from plugins.hsp import prepare_authored as hsp
        validate_destination(artifacts, destination)
        payload = dict(schema_version=1, backend='hsp_authored', engine='hsp3', source=str(source),
                       destination=str(destination), artifacts=str(artifacts),
                       source_digests=hsp.source_digests(source), artifact_digests=hsp.artifact_digests(artifacts),
                       data_policy='blank-authored-hsp-private-output', desktop='private',
                       changes=['仅复制登记的自写字节码、固定运行时和本机构建的控制桥',
                                '使用独立桌面，等待暂停首图，保留截图、回执和隔离副本'])
        hsp.validate_runtime_paths(payload)
        _native_checkpoint_plan(payload, result, destination)
        return {**payload, 'fingerprint': fingerprint(payload)}
    keys = ('game.exe', 'game.ini', 'data.dts', 'runtime.rts', 'system.dat', 'environment.evs')
    payload = dict(schema_version=1, backend='native_input', source=str(source),
                   destination=str(destination), artifacts=str(artifacts),
                   source_digests={name: file_digest(source / name) for name in keys},
                   artifact_digests={name: file_digest(artifacts / name) for name in ('native-host.exe', 'native-input.dll')},
                   data_policy='blank-menu-only-preserve-runtime', desktop='current',
                   changes=['只读原目录；新建完整资源副本，不带原 Save',
                            '仅副本 game.ini 修改已核查的后台选项',
                            '加载所选本机原生桥，初始暂停；不自动发菜单动作',
                            '结束自有进程并核对基线，保留副本及可能的新进度',
                            '新入口独占动作客户端，不与旧客户端同时控制同一桥'])
    return {**payload, 'fingerprint': fingerprint(payload)}


def _native_checkpoint_plan(payload, inspected, destination):
    if not inspected.get('storage_probe'):
        return
    validate_destination(payload['artifacts'], destination)
    payload.update(storage_probe=True, profile_id=inspected['profile_id'],
                   data_policy='blank-authored-native-storage-probe-private')
    payload['changes'].append('仅登记的固定自写探针通过正常输入保存和读回；自产档留在会话内，不导入任意游戏存档')
    checkpoint = inspected.get('checkpoint')
    if checkpoint is not None:
        validate_destination(checkpoint['directory'], destination)
        payload.update(checkpoint=checkpoint, data_policy='checkpoint-authored-native-single-save-private')
        payload['changes'].append('只读核验正常停机记录、精确进程身份及来源摘要，仅复制所列自产档到全新会话；旧会话和原档不写回')


def _authored_checkpoint_plan(payload, inspected, destination):
    checkpoint = inspected.get('checkpoint')
    if checkpoint is not None:
        validate_destination(checkpoint['directory'], destination)
        payload['checkpoint'] = checkpoint
        if payload['engine'] == 'renpy':
            payload['data_policy'] = 'checkpoint-authored-renpy-single-save-private'
            payload['changes'].append('只迁移正常停机自写场景的原生槽 1；不复制持久数据、签名密钥或控制身份，保留引擎原生跨会话读档确认')
        elif payload['engine'] in ('artemis', 'tyranoscript'):
            payload['data_policy'] = 'checkpoint-authored-single-save-private-runtime'
            payload['changes'].append('只读核验已停止自写场景的单一游戏进度档与来源记录；准备阶段复制后生成完整性基线，不迁移备份或未完成写入，不覆盖旧会话')
        else:
            payload['data_policy'] = 'checkpoint-authored-slot-1-private-runtime'
            payload['changes'].append('只读核验已停止样本的自产槽 1 与来源记录；准备阶段复制后生成完整性基线，不覆盖旧会话或原档')


def revalidate_plan(plan):
    if plan.get('schema_version') != 1 or plan.get('backend') not in ('native_input', 'unity_mono_legacy', 'unity_mono_input_system', 'unity_mono_rewired', 'unity_il2cpp_input_system', 'rpgmaker_js', 'rgss3', 'wolf', 'godot_authored', 'renpy_authored', 'tyrano_authored', 'emuera_authored', 'kirikiri_authored', 'hsp_authored', 'flash_authored', 'easyrpg_authored', 'artemis_authored', 'gamemaker_authored', 'bakin_fixed'):
        raise ValueError('unsupported_plan')
    checkpoint = plan.get('checkpoint')
    if checkpoint is not None and (not isinstance(checkpoint, dict) or not isinstance(checkpoint.get('directory'), str)):
        raise ValueError('invalid_checkpoint_plan')
    actual = make_plan(plan['source'], plan['destination'], artifacts=plan['artifacts'],
                       checkpoint=checkpoint['directory'] if checkpoint is not None else None)
    if actual != plan:
        raise ValueError('plan_changed：原游戏、构建或操作摘要已变化，请重新检查并确认')
    return actual


def preference_locator():
    from .profile import profiles_dir
    return profiles_dir() / '.admission-location.txt'


def load_preferences(qa_root=None):
    from .sessions import read_json, read_text
    if qa_root is None:
        locator = preference_locator()
        no_links(locator)
        if not locator.exists():
            return {}
        qa_root = read_text(locator).strip()
        if not qa_root:
            raise ValueError('invalid_preferences_location')
    root = Path(qa_root).absolute()
    no_links(root)
    path = root / 'admission-preferences.json'
    no_links(path)
    if not path.exists():
        return {'qa_root': str(root)}
    value = read_json(path)
    if (not isinstance(value, dict) or value.get('schema_version') != 1
            or set(value) - {'schema_version', 'source', 'artifacts'}
            or any(not isinstance(value.get(key, ''), str) for key in ('source', 'artifacts'))):
        raise ValueError('invalid_preferences：目录偏好格式不受支持，请重新选择目录')
    return {**value, 'qa_root': str(root)}


def save_preferences(qa_root, *, source, artifacts):
    from .sessions import write_json, write_text
    root, source_path = Path(qa_root).absolute(), Path(source).absolute()
    no_links(root)
    no_links(source_path)
    if root == source_path or root in source_path.parents or source_path in root.parents:
        raise ValueError('overlapping_paths：QA 数据目录与游戏源目录不能重叠')
    path, locator = root / 'admission-preferences.json', preference_locator()
    no_links(path)
    no_links(locator)
    root.mkdir(parents=True, exist_ok=True)
    write_json(path, {'schema_version': 1, 'source': str(source_path), 'artifacts': artifacts})
    write_text(locator, str(root))


def list_sessions(qa_root, *, limit=100):
    from .sessions import read_json
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit 必须为 1–100 的整数')
    root = Path(qa_root).absolute()
    no_links(root)
    rows, errors, truncated = [], [], False
    # 只检查父目录的直接子项；总检查数量同样有界，损坏记录不能造成无限扫描。
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries):
            if index >= 1000:
                truncated = True
                break
            folder = Path(entry.path)
            if not entry.is_dir(follow_symlinks=False) or entry.name.startswith('.'):
                continue
            try:
                no_links(folder)
                record = folder / 'session.json'
                no_links(record)
                if not record.is_file():
                    continue
                value = read_json(record)
                if not isinstance(value, dict) or value.get('schema_version') != 1:
                    raise ValueError('unsupported_session_record')
                if len(rows) >= limit:
                    truncated = True
                    break
                rows.append({**value, 'directory': str(folder), 'bridge_directory': str(folder / 'bridge')})
            except (OSError, ValueError) as exc:
                errors.append({'directory': str(folder), 'error': str(exc)})
    return {'sessions': rows, 'errors': errors, 'truncated': truncated}
