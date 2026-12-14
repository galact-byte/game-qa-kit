# TyranoScript 自写样本接入

本目录为固定 TyranoScript Ver5（引擎数值版本 `500`）／Electron 7.1.2 的自写工程提供现有 v2 毫秒协议桥和受管入口。商业工程仍只识别，不由工具启动。

## 受管接入

在[通用接入入口](../../docs/GAME-ADMISSION.md)中，游戏目录选择仅含 `gameqa-tyrano-fixture.ks` 的 `plugins/tyrano/samples/`，组件目录选择本机已登记的复制件根目录。准备时只复制固定运行组件和自写样本，不复制原剧情、存档和浏览器数据。启动前复核全部已准备文件，在独立桌面暂停取首图；必须显式恢复才接收输入。黑屏保留已有消费回执、拒绝后续输入并回收本批进程。

受管输入仍只开放确认和等待。固定自写场景在会话根目录通过 `mode.json` 的 `action` 选择 `next`、`qsave` 或 `qload`，再由正常 Enter 输入调用引擎原生推进、quicksave 或 quickload；未提供通用存档导入工具，也不适用于商业工程。缺少模式文件时保持正常推进。

该固定场景使用原生文件保存模式，测试档写入会话的 `runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav`；用户数据和缓存写入会话的 `data/`，证据留在 `bridge/`，结束后不自动删除运行副本。模式文件仅用于自写测试场景，不是普通游戏接入的配置要求；不得向原游戏复制本桥或测试档。

## 默认静音

窗口桥在加载自写场景前调用 Electron 原生 `webContents.setAudioMuted(true)`，只静音本方受管窗口，不改系统音量、游戏的音量设置或另开的无桥实例。`control_status` 的 `audio_muted` 由原生窗口实时读取，不以常量宣称成功。

固定版本自写 WAV 检查覆盖播放、调高音量、媒体重新加载和播放时钟继续推进；另验原生状态变化的真实报告及整页重新加载后仍静音。无桥初始值作为对照，不在未静音窗口播放测试音。整页重新加载检查只覆盖音频状态，不代表重载后的输入／观察桥已重新接入。视频、Web Audio、商业音频插件及其他 Electron 版本未逐项验证。

## 组成与输入

- `host.py`：复用 `DesktopProcess`，持有独立 Win32 Desktop／Job，写入会话连接及监督记录，并用自己的单调时钟回收停滞进程树。宿主异常退出也由 Job 关闭回收。
- `MainBridge.js`：主进程的真实输入、取图、控制文件与回执。使用 Electron `webContents.sendInputEvent`，只开放 Enter 确认、等待与恢复；动作 `duration_ms` 为 1–1000 的整数。
- `Observer.js`：页内只读观察真实键盘事件、引擎键保持状态和绘制活性。DOM 分发结束后才确认按下／松开；不调用场景推进接口或修改游戏进度。

初始输入暂停，显式恢复后才接受动作；`pause_scope=input`、`simulation_pause=false`。网页逻辑与动画继续运行，观察序号不代表游戏帧数。预览约每 200 毫秒更新，动作图独立保存并附 SHA-256。只有按下、松开确认和操作后的有效图像齐备才成功；截图失败的回执保留已消费输入。

引擎须已经加载场景，窗口显示后再经历两次绘制观察才取首图。首图全黑、近乎全黑或全白时停止输入，不重试动作或降低 99.9% 判据。短时控制文件共享冲突最多重试 100 毫秒，超过期限按失败处理。

## 生命周期

独立宿主保持 15 秒启动、1 秒主／渲染线程停滞、3 秒截图和 1 秒未确认输入期限；客户端租约仍为 1.5 秒。暂停、租约失效和控制文件错误先释放按键，目标确认松键后才回执；缺少确认时回收本次 Job。持续读取错误不能顺延释放期限。

显式关闭时，先停止接单并确认松键，再请求 Electron 正常退出，使 localStorage 能刷盘。宿主给正常退出最多 1 秒；窗口阻止退出或进程卡住仍强制回收，不延长原故障期限。异常终止不保证尚未刷盘的游戏数据持久化。

`termination.json` 记录退出原因及回收结果。会话连接、租约、输入与请求留在桥对象中，不放入 `kag.stat` 或游戏存档；正常读取旧游戏进度不会恢复旧控制会话。

## 验证方式

需要本机已有、来源与摘要已核对的复制组件目录，包括 `engine-runtime.exe`、Electron 运行文件、`locales/`、`resources/app/tyrano/`、`index.html` 与 `data/system/Config.tjs`。两套回归使用同一份仓库自写场景及窗口入口，不运行商业剧情或携带原存档。

```powershell
$env:TMP = '<E 盘测试临时目录>'
$env:TEMP = $env:TMP
$env:GAMEQAKIT_TEST_TYRANO = '<已有复制组件目录>'
$env:GAMEQAKIT_TEST_EVIDENCE = '<全新测试证据目录>'
python -B -X utf8 -W error::ResourceWarning -m unittest tests.test_tyrano_managed tests.test_tyrano_bridge tests.test_tyrano_storage -v
```

缺少 Windows 或组件目录时，真实运行测试明确跳过，不计为通过。`tests.test_tyrano_storage` 经受管 MCP 覆盖同进程保存／移位／读回、新会话仅复制自产测试档后的读回、缺档／坏档拒绝、写入失败后继续操作与重新保存，以及暂停松键且不写档。每个用例均创建独立副本，不复制旧桥身份；测试档另存到证据中的 `preserved-saves/`。

设置 `$env:GAMEQAKIT_TEST_TYRANO_MANAGED_MCP = '<本地候选内 GameQA-MCP.exe>'` 后，受管和存读档用例直接启动该冻结 EXE，并核对 MCP 与 worker 的实际进程路径；独立桥用例不受此变量影响。既有独立桥另验文件及 localStorage 模式，不将其结果等同于受管链路。程序旁 `.sav`、用户数据、缓存及临时文件均在测试目录，原组件摘要另外核对。所有运行副本由测试创建并回收，失败现场及回执图像另存证据目录。

自写主进程必须先调用 `configure(app)` 设置路径，再创建窗口并调用 `start(window)`，随后加载自写场景。验证所用的 CLI 为：

```powershell
python plugins/tyrano/host.py --runtime '<自写工程运行时绝对路径>' --directory '<全新会话绝对路径>' --session '<新会话编号>' --data-root '<隔离运行数据绝对路径>'
```

CLI 拒绝已存在连接的会话和 `resources/app.asar` 商业封装。这些检查与固定 EXE 摘要只约束当前实验布局，不认证网页脚本，也不构成任意工程的安全启动器。

## 来源与使用边界

组件来源、固定摘要及许可范围见 [来源声明](SOURCES.md)。仓库只包含自有桥、宿主和夹具，不分发运行时、解出的引擎、商业资源或存档。

仅验证这个运行时与自写工程。鼠标虽有独立探针，未加入本桥；取消键、方向键、帧动作、跨命令保持按键、仿真暂停、其他 Electron／NW.js 版本、商业游戏、长期稳定性和真人并发均未验。产品识别仍为 `tyranoscript_candidate`、`adapter=null`、`control_verified=false`。

独立桌面只隔离桌面输入，路径重定向只约束已核对的自写工程；它们不隔离任意文件、注册表或网络写入。不要把此目录直接放进原游戏作为通用安装方式。撤回本目录即可移除实验桥，共用协议和现有适配器无接口变化，无游戏数据迁移。
