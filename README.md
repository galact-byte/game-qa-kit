<div align="center">

# game-qa-kit

游戏截图、疑点标记与 AI 测试工具

[**下载程序**](https://github.com/galact-byte/game-qa-kit/releases/latest) · [通过 npm 安装](#通过-npm-安装) · [MCP 接入指南](docs/MCP.md) · [支持哪些游戏](docs/ENGINE-COVERAGE.md)

</div>

给游戏开发者、测试人员和汉化校对者使用。正常玩游戏时自动留图，看到问题随手标记，结束后按时间线复核；也可以接入 AI 客户端，让 AI 查看画面、整理记录，操作已适配的游戏。

![game-qa-kit 主界面](docs/images/screenshot.png)

## 能做什么

| 使用方式 | 可以做的事 |
|---|---|
| 手动测试 | 按画面变化留图，为疑点添加截图和备注，汇总复核日志 |
| AI 协助 | 通过 MCP 查看游戏画面、读取疑点记录、整理测试结果 |
| AI 后台操作 | 接入支持的游戏后，移动、操作菜单、暂停，并查看操作后的画面 |

人工盯屏可以直接使用。AI 后台操作需要对应的游戏桥和组件，兼容范围见下文。

## 下载后开始使用

1. 从 [Releases](https://github.com/galact-byte/game-qa-kit/releases/latest) 下载 Windows x64 ZIP，完整解压，打开 **`GameQA/GameQA.exe`**。不需要安装 Python。
2. 打开游戏，把游戏的 `.exe` 拖入主窗口，或点「选游戏 EXE」。首次选择会自动建档，以后选择同一路径会复用配置。需要指定运行中的进程时，用「工具 → 手动新建配置」。
3. 确认顶部的游戏配置，点「开始盯屏」，切回游戏正常玩。发现问题时，点「未译」「错字」等标签即可标记，也可以输入备注后按回车。
4. 点下方的缩略图回看留图，点「待复核」查看疑点。测试结束后点「停止盯屏」，等停止完成，再点「导出日志」。

下次启动会恢复上次加载的配置，不会自动开始盯屏。切换游戏前请先停止盯屏。

记录保存在配置的「QA 数据目录」，可从「工具 → 打开数据目录」进入。便携版默认使用程序旁的 `data/<配置名称>/`，配置文件在 `profiles/`。

请保留完整解压目录，EXE 需要旁边的 `_internal`。升级时解压到新目录，再迁移自己的 `profiles/` 和 `data/`；配置中另行指定的数据目录继续使用原路径。

## macOS 与 Linux

从 [Releases](https://github.com/galact-byte/game-qa-kit/releases/latest) 按系统和芯片下载 x64 或 arm64 程序包。macOS 解压后打开 `GameQA.app`；Linux 解压后打开 `GameQA/GameQA`，无需安装 Python。

这些平台可使用配置读写、存档快照、已有证据复核和公共 MCP 工具，不能视为具备与 Windows 相同的游戏采集和后台操作能力。

macOS 14 及更新版本的 Apple Silicon 窗口采集仍为实验功能，支持人工标记和证据归档；Metal 画面可能重复，真实游戏、普通桌面和首次授权／撤权尚未验证。Godot 后台控制仅限固定实验组件，需显式启用，默认关闭。Intel、Linux 和其他引擎的可用范围见[跨平台说明](docs/UNIVERSAL-BUILD.md)。

macOS 包采用临时签名，尚未获得开发者签名或公证。Linux x64 要求 glibc 2.35 或更新版本，arm64 要求 glibc 2.39 或更新版本；较旧系统、Wayland 和日常桌面使用尚未验证。下载、数据目录和兼容范围见[跨平台说明](docs/UNIVERSAL-BUILD.md)。

## 通过 npm 安装

已有 Node.js 22 或更高版本和系统 `tar` 的用户，也可以用 [npm 启动器](https://www.npmjs.com/package/@galact-byte/game-qa-kit) 管理版本。

```sh
npm install -g @galact-byte/game-qa-kit
gameqa install
```

`gameqa install` 从 GitHub Releases 下载与启动器版本一致的程序，核对 SHA-256 后缓存。之后运行 `gameqa` 打开主界面，或用 `gameqa --mcp` 启动 MCP 服务。

## 让 AI 调用

不想全局安装时，可以直接运行 `npx -y @galact-byte/game-qa-kit@0.5.4 --mcp`。首次启动需要下载程序，建议先在终端把 `--mcp` 换成 `install` 运行一次，避免客户端连接超时。详见 [npm 接入配置](docs/MCP.md#npm-启动器)。

便携包内有两个入口：

- **`GameQA.exe`**：双击打开主界面。
- **`GameQA-MCP.exe`**：填入 AI 客户端的 MCP 配置，由客户端自动启动，无需手动打开，也不必同时运行主界面。

下面是常见的 MCP 配置格式，把 `command` 改成实际解压路径：

```json
{
  "mcpServers": {
    "gameqa": {
      "command": "E:/Apps/GameQA/GameQA-MCP.exe"
    }
  }
}
```

配置好后重新连接 MCP。游戏配置、工具用法和源码启动方式见 [MCP 接入指南](docs/MCP.md)。

需要 AI 操作游戏时，从主程序的「工具 → AI 后台接入」开始：选择游戏与所需组件，检查准备摘要，确认后启动测试副本。接入步骤见 [游戏接入说明](docs/GAME-ADMISSION.md)。

还提供[具名路线与结果页](docs/ROUTE-TESTING.md)：让已连接的 AI 从测试进度走一段指定路线，留下每步画面、停止位置与复核结论，再从「查看测试结果」打开。它不内置 AI，也不自动规划或通关；动作执行成功和玩法目标达成分别记录。

从 v0.4.8 起可使用[多路线回归](docs/REGRESSION-SUITES.md)：把已检查通过的路线保存为用例，在界面中组套、确认范围并依次复测。每步暂停等待本轮审图，可对照以前批次；历史通过不会自动变成本轮通过。套件按顺序运行，不是多实例并行。

## 游戏兼容范围

截图能否在后台正常更新，取决于游戏和窗口状态。最小化或后台停帧可能导致采集失败。

后台控制已在 RPG Maker MV／MZ、VX Ace、Unity、Wolf RPG、HSP3、SRPG Studio 和 DuckStation 的指定版本或样本上验证过。另有 EasyRPG 等引擎的固定自写样本受管入口，覆盖范围以表内记录为准。**支持某个引擎，不代表该引擎的所有游戏都能接入。** 不同游戏需要的组件、可执行的操作也有区别。

接入前请查看 [引擎覆盖表](docs/ENGINE-COVERAGE.md)；准备组件和操作步骤见 [游戏接入说明](docs/GAME-ADMISSION.md)。

使用时还需留意：

- 人工盯屏不主动抢焦点。MCP 中的桌面点击／按键使用前台输入，后台操作请使用已接入的控制桥。另有[限定窗口的提权截图与消息工具](docs/BACKGROUND-WINDOWS.md)；明日方舟实测截图成功，窗口消息点击未通过。
- 自动疑点需要人工复核，没有疑点记录也不代表游戏没有问题。
- 普通截图和标记无需模型。画面正文识别需另配 OCR；工具不自动下载模型或安装额外依赖。

## 从源码运行

安装 Python 和项目依赖，在仓库目录执行：

```bash
python -m pip install -r requirements.txt
python -m gameqakit.gui
# Windows 也可运行 python launch.py 或双击 start.bat
```

也可以使用仓库中的 `start.bat`。开发、测试和打包说明见下方文档。

## 文档

- [MCP 接入指南](docs/MCP.md) · [游戏接入说明](docs/GAME-ADMISSION.md) · [路线测试](docs/ROUTE-TESTING.md) · [多路线回归](docs/REGRESSION-SUITES.md)
- [引擎覆盖表](docs/ENGINE-COVERAGE.md) · [后台控制说明](docs/BACKGROUND-CONTROL.md)
- [开发与测试](docs/DEVELOPMENT.md) · [Windows 打包](docs/PACKAGING.md)
- [迭代路线](docs/ROADMAP.md) · [修改记录](CHANGES.md)

## 许可证

项目代码使用 [MIT](LICENSE) 许可证。第三方组件遵循各自许可，见 [第三方组件说明](tools/THIRD-PARTY.md)。
