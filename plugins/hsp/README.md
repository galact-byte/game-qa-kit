# HSP3 后台控制插件（实验）

本插件面向 Windows x86 HSP3，使用既有协议 v1 / INI 和统一 MCP 动作。当前实测为本机官方 HSP 3.7 运行时的空白工程，以及《八星帝》同一份外置字节码的标题和读取界面。兼容范围限定为下述构建和样本。

## 通用受管入口

场景目录只放仓库自写样本 `samples/gameqa-hsp-fixture.ax`。组件目录放登记的 `hsp3.exe`（SHA-256 `5eeb5ed1bb3f8d7aeac90d35e2f4c1d15f02586a8e8a79484072838b95b7fec8`）和按下文构建的 `GameQaHsp.dll`。选择新目录创建隔离副本后再启动。MCP 实测覆盖暂停首图、持续预览、右移、菜单开关、松键及进程退出、预览故障回收与改动副本拒启。商业字节码沿用下文的独立入口。

字节码可从仓库的 `tests/hsp/Probe.hsp` 重建。在构建目录将脚本命名为 `probe.hsp`，使用 HSP 3.7 的 `hspcmp.exe -ogameqa-hsp-fixture.ax --compath=<HSP安装目录>/common/ probe.hsp`（关闭调试输出）。SHA-256 应为 `6ca089127a166fedbe0253110636ad28f0c53103fb296c68cfd563cd2f78fb7c`。

## 构建与接入

使用已经安装的 MSVC x86 和 HSP 插件 SDK，不自动安装或下载：

```bash
python plugins/hsp/build.py --output <输出目录>/GameQaHsp.dll --sdk <HSP安装目录>/hspsdk/hpi3sample --vcvars <VS安装目录>/VC/Auxiliary/Build/vcvars32.bat
python plugins/hsp/build.py --test-core --output <输出目录>/core.exe --vcvars <VS安装目录>/VC/Auxiliary/Build/vcvars32.bat
python plugins/hsp/prepare.py --source <副本>/start.ax --output <副本>/gameqa.ax
```

`prepare.py` 保留已有代码、数据与插件表，追加桥注册信息，输出必须是新文件。把 DLL 放在测试脚本旁，使用匹配的官方 HSP 运行时执行 `gameqa.ax`。内嵌字节码的原 EXE 不会自动读取这个外置脚本；不能仅修改旁边的 `start.ax` 就认定桥已载入。运行时替换只在已批准的隔离副本内进行，其他运行时版本和游戏须重新验证。

通过 `DesktopProcess` 创建独立桌面子进程，设置 `GAMEQAKIT_BRIDGE_DIR` 和随机 `GAMEQAKIT_SESSION_ID`，调用 `write_connection` 写入协议、当前 PID、完整运行时路径、`command_format=ini`、`engine=hsp3`，随后才调用子进程的 `run()`。桥核对实际线程桌面与 `GAMEQAKIT_DESKTOP_NAME`，不符时拒绝输入。接入示例和会话语义见 [后台控制](../../docs/BACKGROUND-CONTROL.md)。

## 输入与生命周期

- HPI3 接管 `getkey`；当前运行时的 `stick` 直接读取 `GetAsyncKeyState`，由目标运行时的导入表适配，并处理其 `GetActiveWindow` 判断。仅作用于目标进程。
- 鼠标坐标通过目标窗口自身的消息缓存更新；真实子 `Button` 控件使用按下／松开消息，不直接调用业务回调。暂停取消按压，不能生成点击。
- 在 `HSPCTX.msgfunc` 的等待处理边界接入更新并继续调用原处理函数；不能将插件注册阶段当作窗口已创建。更新计数表示桥处理边界，不能理解为渲染帧率或固定时长。
- 支持 `move`、`confirm`、`cancel`、`wait`、`press`、`release`、`click`，动作与截图一起返回；初始暂停。无消费、截图失败、优先暂停和过期租约会停止动作并释放输入。旧会话暂停隔离，未放宽现有时限。
- 独立桌面隔离用户活动桌面的输入，不隔离文件系统、注册表和网络；复制前须查明实际保存位置。没有最小化或任意扩展 DLL 的兼容保证。

## 深目录取图

Windows 桥将控制文件、回执及图片路径规范化为扩展长度路径，PNG 通过文件流编码后发布，避免 GDI+ 文件名保存接口的旧路径上限。HSP 3.7 x86 自写探针已验证超过 259 字符的截图与整个桥目录、中文／emoji 路径和 64 字符命令编号；正常输入保存、移位后读回及后续移动均通过。使用本轮重建的 DLL，不能以旧包替代此修复；这不代表 HSP 运行时、编译器或任意游戏资源都支持长路径。实际 Windows 冻结 MCP 补验中，整个受管运行目录过长仍在启动阶段报 `WinError 267`（目录名称无效）；此限制未解决，请使用较短的工作目录。

## 可重复验证

仅在全新的项目外目录运行，保留日志、回执和 PNG；不传原游戏目录：

```bash
python tests/hsp_smoke.py --runtime <HSP安装目录>/hsp3.exe --compiler <HSP安装目录>/hspcmp.dll --common <HSP安装目录>/common --plugin <构建目录>/GameQaHsp.dll --work <全新证据目录>
```

增加 `--wait-loop` 验证 `wait` 路径，默认使用 `await`；增加 `--desktop-mismatch` 验证桌面绑定不符时拒绝输入。空白工程检查 getkey/stick 位移、菜单、画布点击、原生按钮、按压暂停不误点击、旧会话暂停、运行中暂停、租约过期与前台采样。

### 固定自写探针的受管停机 checkpoint

仅 HSP 3.7 x86 的精确登记存读档 AX 新增受管入口。通过 `game_inspect` 的 `checkpoint` 指定已正常停止的旧受管目录；来源、4 字节存档格式／摘要、桥与 worker 身份及退出核验后，只复制 `runtime/progress.bin` 到全新准备目录并建立启动基线。确认键保存、取消键读取；新会话须正常读取，不自动回放旧动作。不接收裸档、任意 AX 或准备后塞档。

`tests.test_native_checkpoint_managed.HspNativeCheckpointManagedTests` 在源码与新 Windows 本地候选实际冻结 MCP 各通过 3 项、无跳过，两链 24 张动作图已查看。覆盖保存停机、新会话读回后继续、缺档／坏档／额外档／错身份拒绝及恢复、准备后改档拒启和控制端退出回收。三引擎共用公共回归 89 项只计一次；身份、输入、完整性与期限守卫不变。商业、其他平台／构建、长期及真人并发未验。后续 `tests.test_suite_native_checkpoint.HspCheckpointSuiteTests` 已在源码与同一候选实际冻结 MCP 各通过 4 项，无跳过：三路线两轮、跨批审图、取消、失败后新副本及来源档变化拒绝均已核对，两链 62 张动作图和 38 对审阅记录已检查。公共套件／checkpoint 回归 45 项只计一次。该套件批曾在深目录取图失败，短目录对照不追认旧批通过；后续桥取图修复见上方“深目录取图”，原始失败仍保留。该套件批仅新增测试，未改产品或重建候选，证据见 `<三引擎checkpoint套件验证目录>/HANDOFF.md`。证据见 `<三引擎受管存读档验证目录>/HANDOFF.md`，本地候选尚未发布。

### 自写探针的原生存读档（此前独立桥验证）

可选的 `tests.hsp_smoke.storage_probe_source()` 基于默认空白脚本生成独立探针，经正常确认／取消键调用 HSP 原生 `bsave`／`bload`。已验证保存位置 52、移位后读回、重复保存 60；退出后新桥会话仍可读回位置 52 并继续移动。缺档、空档、截断／加长及越界整数均拒绝读回，原测试字节不变，随后正常保存与移动仍可用。3 项专项与 34 项受影响回归通过、无跳过，21 张动作图已查看。

复验仅用已有编译器及登记组件，输出进入独立临时目录；不要传原游戏或用户存档目录：

```powershell
$env:GAMEQAKIT_TEST_HSP = "<已登记HSP组件目录>"
$env:GAMEQAKIT_TEST_HSP_COMPILER = "<HSP安装目录>/hspcmp.exe"
$env:GAMEQAKIT_TEST_HSP_COMMON = "<HSP安装目录>/common"
python -m unittest tests.test_hsp_storage
```

此批只增加可选测试探针及用例，不修改默认登记 AX、产品桥或准入守卫；独立探针不进入通用受管入口，也不提供用户存档／检查点导入。证据见 `<HSP原生存读档验证目录>/HANDOFF.md`，尚未发布。不扩大商业、其他构建／平台、长期或真人并发结论。

实际 MCP 链另由 `tests.test_native_storage_mcp.HspStorageMcpTests` 补验：源码 `gameqakit.mcp_server` 与既有 Windows 候选 `GameQA-MCP.exe` 各通过 3 项，无跳过，覆盖保存／覆写／读回、新桥会话读取及缺档／坏档拒绝后继续移动。两链 58 张动作图已查看，暂停、解绑及游戏／MCP 退出另核对。测试读取探针状态时遇到半写 JSON，现仅在原 3 秒测试等待内重新读取；不改变产品期限。公共 34 项回归仅计一次，详见 `<原生存读档MCP验证目录>/HANDOFF.md`。此为显式绑定的可选独立桥探针，不改变默认登记 AX、产品桥或准入范围，尚未发布。

商业副本已验证 LOAD 打开读取界面、分页 01–10→11–20、两次关闭返回标题及暂停释放；没有读取原存档，不宣称战斗、剧情、保存／读入进度、全流程或长期稳定。商业界面的“关闭”按钮未被证明是原生控件；原生按钮证据仅来自空白工程。
