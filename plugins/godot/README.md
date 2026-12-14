# Godot 4.5.1 自写样本接入

本目录提供使用 v1 帧协议的 `GameQaBridge.gd`。通用「AI 后台接入」和 MCP `game_*` 入口仅接受本仓库的自写样本和已登记的 Godot 4.5.1 运行时，不支持商业 PCK 或其他版本。

## 启动自写样本

1. 在源码根目录运行 `python -c "from pathlib import Path; from tests.test_godot_bridge import fixture_pack; p = Path('godot-sample'); p.mkdir(); fixture_pack(p / 'fixture.pck')"`。选择新目录，避免覆盖已有样本。生成的目录只应包含 `fixture.pck`。
2. 在后台组件目录准备本机已有的 `godot-runtime.exe`，SHA-256 必须为 `2a2ffce588f342dc40d4d913da7682bfda24fb986c543b1bf88afe69fe1e7aab`。只识别同一构建，不下载或分发运行时。
3. 在「AI 后台接入」选择上述游戏目录、组件目录和 QA 数据目录，检查并确认准备后启动。启动时不会自动输入；须先取得有效首图，随后由 MCP 显式连接和恢复。动作后取图失败时停止输入，并回收本次启动的游戏进程。

## 固定自写探针的受管停机 checkpoint

仅 Godot 4.5.1 的精确登记存读档探针新增受管入口。通过 `game_inspect` 的 `checkpoint` 指定已正常停止的旧受管目录；验证来源、单档格式／摘要、桥与 worker 身份及退出后，只把 `appdata/gameqa-godot-fixture/progress.json` 复制到全新准备目录，再建立启动基线。启动后仍须正常下键读档，不自动回放旧动作。上键保存、下键读取；不接收裸档、任意 PCK 或准备后塞档。

`tests.test_native_checkpoint_managed.GodotNativeCheckpointManagedTests` 在源码与新 Windows 本地候选实际冻结 MCP 各通过 3 项、无跳过，两链 24 张动作图已查看。覆盖保存停机、新会话读回和继续操作、缺档／坏档／额外档／错身份拒绝、好档恢复、准备后改档拒启与控制端退出回收。三引擎共用公共回归 89 项只计一次。固定 shader_cache 可留在旧目录但逐路径拒绝链接，不纳入存档、不迁移；其他额外文件照常拒绝。身份、输入、完整性与期限守卫不变；商业、其他平台／构建、长期及真人并发未验。后续 `tests.test_suite_native_checkpoint.GodotCheckpointSuiteTests` 已在源码与同一候选实际冻结 MCP 各通过 4 项，无跳过：三路线两轮、跨批审图、取消、失败后新副本及来源档变化拒绝均已核对，两链 62 张动作图和 38 对审阅记录已检查。公共套件／checkpoint 回归 45 项只计一次。仅新增测试，未改产品或重建候选；套件证据见 `<三引擎checkpoint套件验证目录>/HANDOFF.md`。证据见 `<三引擎受管存读档验证目录>/HANDOFF.md`，本地候选尚未发布。

## 固定自写探针的原生存读档（此前独立桥验证）

`tests/test_godot_storage.py` 使用可选测试 PCK，经正常上／下方向输入调用 Godot 原生 `FileAccess` 和 JSON 保存／读取位置。源码桥与本地候选中提取的同一随包桥各通过 4 项，覆盖同进程读回、重复保存、新独立桥会话读取、缺失及损坏文件拒绝后的继续操作；44 张动作图已核对，暂停松键、退出及原运行时摘要另验，受影响回归 58 项全部通过。

此批仅补充独立桥验证，不修改产品桥或默认登记 PCK，不新增受管 MCP 的存档导入或检查点选择。未登记测试 PCK 仍不能从通用受管入口启动；商业存档、其他版本／平台、长期与真人并发未验。本地验证尚未发布。

实际 MCP 链另已补验：`tests.test_native_storage_mcp.GodotStorageMcpTests` 经源码 `gameqakit.mcp_server` 与既有 Windows 候选 `GameQA-MCP.exe` 各通过 3 项，无跳过；覆盖保存／覆写／读回、新桥会话读取、缺档／坏档拒绝后的继续移动。两链 76 张动作图已查看，暂停、解绑与游戏／MCP 退出另核对。公共回归与另外两引擎共用一次 34 项通过，不重复相加。此前两批移动动作返回结果未知，仍未归因；后续通过不代表修复。此为显式绑定的可选独立桥探针，不开放通用受管存档导入，亦不改变默认登记 PCK、产品桥、守卫或期限。证据见 `<原生存读档MCP验证目录>/HANDOFF.md`，尚未发布。

## 后台音频

受管入口原已使用 `--audio-driver Dummy`，仅本次启动的进程使用无输出音频驱动，不改系统音量、其他实例或游戏音量设置。桥状态新增 `audio_driver`（原生 `AudioServer.get_driver_name()`）和 `audio_muted`（驱动是否为 `Dummy`）；后者不是 Master 总线的 mute 标记，也不表示非 Dummy 驱动当前一定在发声。

Windows 固定自写场景已验证：播放器和播放时钟继续运行，总线取消静音、音量调高至 +6 dB、音频流重新载入后仍使用 Dummy；默认 WASAPI 的无播放对照报告 `audio_muted=false`，不把字段写死为 true。真实受管 MCP 的就绪及动作后查询均保留音频状态。此结果不是声卡回环录音，不代表其他平台、商业音频插件、视频或长期稳定性已验。

## 已验证范围

真实 Godot 进程在独立 Win32 Desktop／Job 中运行。输入经 `Input.parse_input_event` 交给引擎，画面从视口读取，不使用系统键鼠。桥按 SceneTree 的实际处理帧计数；暂停只停止合成输入，场景逻辑和预览继续运行。

`tests/test_godot_managed.py` 的真实 MCP 用例覆盖暂停首图、右移 40 像素并读到松键、退出及回收、黑屏保留已消费回执并拒绝后续操作，以及准备后篡改副本时拒绝启动。`tests/test_godot_bridge.py` 的真实运行测试覆盖：

- 初始暂停、场景首图与测试用户目录；正常方向输入后的场景位移与释放。
- 引擎确认键、正常 GUI 按钮点击及鼠标释放；输入暂停时预览仍更新。
- 原子续租期间短暂打不开文件可重试，仍以刚读到的租约截止时间为准。手动暂停、租约过期或持续读不到租约时中断动作，场景实际读到松键。
- 错误会话、无效参数及过期暂停代次拒绝；目标退出后拒绝继续输入。
- 黑图、带单个亮点的黑图拒绝；PNG 写入失败停止动作并撤销控制能力；同帧已消费输入的失败回执保留 `consumed=true`。

这些结果不证明商业游戏的保存隔离、自定义主循环兼容、存读档、玩法或长期稳定性，也不替代真人键鼠并发验收。桥不提供进程外写入守卫；仅重定向 AppData 或复制目录不构成通用数据沙箱。

## 文件发布

桥在身份核对通过的独立 Godot 进程中启用 `OS.set_use_file_access_save_and_swap(true)`，由引擎原生安全保存发布状态、动作结果和 PNG，避免 Windows `DirAccess.rename_absolute()` 的先删后移过程。该设置作用于当前进程后续的 `FileAccess` 写入，不修改其他进程或系统配置。关闭接口不返回替换错误，因此桥须读回并逐字节核对后才报告成功；失败仍按原有规则暂停、松键或拒绝后续操作，不延长心跳和命令期限。固定存档探针的遥测仅在内容变化时发布，失败不会推进去重缓存。

## 验证方式

准备本机已有的匹配运行时，设置以下环境变量后运行：

```powershell
$env:GAMEQAKIT_TEST_GODOT = '<Godot 4.5.1 运行时 EXE 完整路径>'
$env:GAMEQAKIT_TEST_EVIDENCE = '<全新测试证据目录>'
python -B -X utf8 -W error::ResourceWarning -m unittest tests.test_godot_managed tests.test_godot_bridge -v
```

测试使用自写 PCK 和场景，不加载商业游戏资源。未指定运行时时，实机用例明确跳过，不计为通过。设置 `TMP`／`TEMP` 可指定测试临时目录。证据目录保留状态、回执、PNG 与日志；运行时副本不随证据复制。

连接校验要求协议、会话、PID、EXE 路径和引擎标识一致。脚本通过显式 `--script` 入口运行，项目必须使用默认 `SceneTree`；正常启动项目声明的主场景，不通过脚本直接修改任务结果。截图失败后保持暂停，不回退到桌面输入。

## 当前阻碍

本机另外两个运行时分别报告 4.6.3、4.7.2，启动自写工程时都拒绝 `--main-pack`，报错包含 `disable_path_overrides`。这说明这两个固定构建不能沿用当前测试入口，不能据此断言所有 4.6／4.7 运行时都不兼容，也不能因 PCK 头中的版本号就宣称运行时兼容。

这两个构建的外部脚本接入、资源补丁方案及商业资源保存边界尚待确定。当前不修改原游戏、不更换运行时、不绕过其编译限制；变更接入架构后应重新设计并验收。
