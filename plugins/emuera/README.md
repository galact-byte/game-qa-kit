# Emuera 固定构建后台控制桥

本目录为固定 Emuera 1.824／.NET Framework 4.5 的自写工程提供 v2 毫秒协议桥。通用入口只接受仓库登记的自写场景与[来源记录](SOURCES.md)中的原 EXE SHA-256。

## 通用接入

在「准备游戏」中选择 `plugins/emuera/samples/` 目录，组件目录选包含已登记 `Emuera.exe` 的本机目录，再指定一个全新的 E 盘测试目录。便携包内的场景位于 `GameQA/_internal/plugins/emuera/samples/`。本机需要 Windows .NET Framework 4 的 C# 编译器。准备阶段会复制场景与运行时并编译启动器，启动前再次核对副本摘要。

启动后先在独立桌面取得场景就绪的首图，此时输入暂停。显式恢复后可发送确认、等待，以及数字／文本菜单提交。退出会核对松键与进程回收，运行副本、截图和回执保留在测试目录。

## 组成与输入

- `build.py`：使用本机已有的 .NET Framework 4 C# 编译器构建 x86 启动器；不下载或安装工具。`--testing` 仅供故障夹具使用，生产构建不包含遮图或卡死开关。
- `Launcher.cs`：STA 启动器通过原程序集入口运行引擎，在原入口设置 WinForms 默认值之后绑定目标输入框。确认动作投递正常 Enter 消息；菜单提交在目标 UI 线程设置原输入框文本后，仍由原 Enter 处理器提交；在原 `richTextBox1_KeyDown` 返回后的观察器中确认按下，在目标 UI 线程的 KeyUp 事件中确认松开。每次发送前重新核对处理器顺序；待处理输入期间不通过嵌套消息循环发布活性。
- `host.py`：独立 Python 宿主入口，使用共用 `gameqakit/duration_host.py` 监督循环，持有 Win32 Desktop／Job，管理 BridgeClient 会话、租约、暂停、真实输入回执和保护期限。
- `capture_worker.py`：保留的取图入口，转交共用 `gameqakit/capture_worker.py`；连接本批桌面并沿用现有客户区取图和无效图像判据，阻塞时由宿主回收。

开放 `confirm`、`submit`、`wait` 与显式恢复，动作 `duration_ms` 为 1–1000 的整数，按钮仅声明 `ok`。初始输入暂停；`pause_scope=input`、`simulation_pause=false`。UI 观察序号不代表游戏帧，暂停时游戏仍可运行并持续生成新预览。只有实际按下、实际松开和操作后的有效新图齐备，才发布确认动作成功回执。

`submit` 用于已进入 `INPUT`／`INPUTS` 的数字或单行文本提示：仅当 `control_status.text_input_ready=true` 时提交，普通 Enter 等待界面拒绝文本，不排队或盲目重试。`text` 为非空单行字符串，最多 128 个 UTF-16 代码单元；换行、控制字符、Unicode 行分隔符及孤立代理项会在输入前拒绝。数字也传字符串，例如 `"7"`。此动作不支持 v1 或其他引擎。

```json
{"action":"submit","text":"7","duration_ms":70,"command_id":"choose-7","confirm":true}
```

上例用于已绑定本批实例的 MCP `control_action`；名称输入可把 `text` 换成中文名称。具名路线 `route_step` 接受相同参数，并另外要求 `step_id` 和 `label`。`submitted_text` 回执只在原处理器返回后记录；成功还须确认松键和操作后新图，游戏是否接受选项仍应检查画面。相同编号相同内容返回既有回执，不重复输入；不同内容不能复用编号。文本会进入本地请求、回执及路线记录，不用于密码或其他敏感输入。

桥只设置原输入框并走原 Enter 提交路径，不直接改写 `RESULT`／`RESULTS`、场景、保存／读取函数或游戏进度。当前自写样本依次演示两次 Enter、再一次 Enter 打开数字菜单、提交 `7`、提交 `凯伊测试`；正确分支分别显示 `NUMBER ACCEPTED 7` 和 `NAME ACCEPTED 凯伊测试`。场景文件采用 UTF-8 BOM，避免固定运行时按旧代码页误读中文。登记的旧确认场景、数字／文本菜单场景和新增存读档场景均可识别；旧确认场景没有数字菜单，旧菜单场景没有受管存读档。

## 自写场景存读档与停机检查点

新增登记场景在数字／名称菜单之后，第 1 槽保存 `123`，把当前值改成 `999`，再通过原生 `LOADDATA` 读取为 `123`。缺档或坏档时显示 `LOAD UNAVAILABLE` 并允许重新创建测试档，不把无效存档当成成功。所有保存和读取仍由原脚本处理 Enter 完成；控制桥不调用保存函数或改写存档内容。

完成有效保存并正常停止后，`checkpoint-origin.json` 记录固定运行时／脚本摘要、存档摘要和已退出的进程身份。之后可把该停机运行副本作为来源，指定同一组件目录和新的目标目录准备另一会话；新进程读取复制的磁盘存档。来源仍运行、身份或摘要变化、缺档／坏档、准备后变动及旧菜单场景均会拒绝。检查点不会覆盖已有目标，也不恢复桥会话或输入租约。暂停时拒绝新读档输入，须先确认恢复完成。

只支持该登记自写场景的 `runtime/save01.sav` 布局，不是任意 Emuera 存档迁移工具。旧确认／菜单场景仍可按原方式启动，但不导出停机检查点。

同一停机检查点可作为多路线套件的来源，每条路线启动独立副本；源码与新 Windows 本地候选实际冻结 MCP 已验证三路线重复两轮、跨批逐步审阅、取消、失败结论保留后接续新副本及来源变化拒绝。候选尚未发布，不代表商业脚本或长期运行验收。

请为测试副本选择短目录。本机 .NET Framework 编译输出路径对照中，230 个字符可构建，259 个字符编译失败，280／320 个字符在工作目录阶段失败；这些是固定环境的实测点，不是通用安全长度上限。本轮未改变目录布局或解决长路径兼容。

## 生命周期

沿用 15 秒启动、1.5 秒客户端租约、1 秒 UI 活性停滞、3 秒截图、1 秒释放确认与关闭期限。控制文件短时共享冲突最多重试 100 毫秒；不提高首图 99.9% 判据。纯黑、近乎全黑或白色首图后不发送输入。

人工暂停、租约失效和持续控制文件读取错误先停止新输入并请求释放，目标确认后才结束动作；反复暂停和读取错误不能刷新首次释放时间。目标未确认松开或 UI 卡死时，由独立宿主回收本批 Job。截图失败回执保留已发生的按下和松开事实，暂停状态先于回执发布，避免客户端读到旧状态。

正常关闭先确认松键，再请求原窗口退出，最多一秒后强制回收；不为配置写盘延长期限。宿主被终止时 Job 关闭回收目标；取图进程同样受 Job 约束。`termination.json` 保留退出原因、未完成动作的消费事实和取图进程 PID。

## 构建与验证

需要 Windows、本机已有的 .NET Framework 4 编译器及已核对的原 `Emuera.exe` 复制组件。仓库不提供原运行时。

```powershell
python plugins/emuera/build.py --output '<E 盘自写工程目录>/GameQaEmuera.exe'
$env:TMP = '<E 盘测试临时目录>'
$env:TEMP = $env:TMP
$env:GAMEQAKIT_TEST_EMUERA = '<包含已核对 Emuera.exe 的组件目录>'
$env:GAMEQAKIT_TEST_EVIDENCE = '<全新证据目录>'
python -B -X utf8 -W error::ResourceWarning -m unittest tests.test_emuera_submit tests.test_emuera_bridge tests.test_emuera_managed -v
```

测试构造自写 CSV／ERB，不运行商业剧情、不携带原存档。缺少 Windows 或显式组件目录时真实测试明确跳过，不计为通过；组件摘要错误时拒绝启动。正常存读档夹具通过 Enter 触发原 ERB 逻辑，在第 1 槽保存 `123`、改为 `999`、同进程和新会话读取为 `123`。`storage-ledger.json` 记录新建文件、摘要与还原方式，自写存档证据单独保留。

宿主只支持这一实验布局：原 `Emuera.exe` 与 `GameQaEmuera.exe` 同目录，自写工程含 `csv/GAMEBASE.csv`、`erb/bridge.erb`，会话目录必须全新。文件存在检查不认证脚本来源，固定 EXE 摘要也不认证任意工程。

```powershell
python plugins/emuera/host.py --runtime '<自写工程>/Emuera.exe' --launcher '<自写工程>/GameQaEmuera.exe' --directory '<全新会话绝对路径>' --session '<新会话编号>'
```

原入口中的 `Application.ExecutablePath` 与 `ExeName` 会指向启动器；脚本、配置和保存仍基于同一自写工程目录。默认配置采用目录保存模式，本夹具实际生成程序旁的 `save01.sav`；未把这个文件名推断为所有版本或配置的通用规则。子进程 APPDATA／LOCALAPPDATA／TMP／TEMP 指向运行副本内专用目录，生成的配置、存档与运行副本只用于本批验证。纯自写工程恢复方法是先关闭本批 Job、再重新构造新批次，不覆盖旧证据。

## 使用边界与回退

通用入口验证范围为固定构建的自写场景。数字／中文菜单已在登记的自写场景和真实 MCP／具名路线验证，不等于商业游戏菜单已验收。商业游戏及其存档、其他版本、长期稳定性与真人并发仍待验证；受管存读档与停机检查点仅限上述登记自写场景。商业样本识别为 `emuera_candidate`，使用 `adapter=null` 和 `control_verified=false`。

独立桌面只隔离桌面输入，不隔离任意文件、注册表或网络。路径定向仅针对已核查的实验工程，不能把本桥直接放入原游戏当作安全启动器。

仓库仅包含自有桥、构建脚本和夹具，不分发反编译输出、原运行时、商业资源或原存档。来源及许可限制见 [SOURCES.md](SOURCES.md)。移除本目录和对应测试可撤回 Emuera 实验桥；共用监督器还服务 KiriKiri，不随单个插件删除。现有确认／等待及受管入口兼容；新增 `submit` 需要新宿主、新启动器与新会话配套部署，不混用旧组件。回退使用上一版完整组件和旧登记场景，不覆盖旧会话证据。
