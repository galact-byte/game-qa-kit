# GameQA

需要 Node.js 22 或更高版本、系统 tar 和本机支持的桌面环境。支持 Windows x64、macOS 和 Linux 的 x64、arm64。不同平台的游戏控制能力有所不同。

```sh
npm install -g @galact-byte/game-qa-kit
gameqa install
gameqa --version
```

`gameqa` 打开桌面程序，`gameqa --mcp` 通过标准输入输出提供 MCP 服务。首次运行会从 GitHub Release 下载与启动器版本一致的程序并核对内置 SHA-256；建议先执行 `gameqa install`，避免 MCP 首次连接超时。没有安装脚本。`--version` 显示启动器版本，不触发下载。

## 复用本地程序

`GAMEQA_CACHE_DIR` 指定个人可写的绝对缓存路径。显式设置时只用该目录；未设置时先查默认缓存，再查用户主目录 `.gameqa/installs` 中同版本、同平台、同发布摘要的记录。新安装自动登记。某些 MCP 客户端会用项目的 `env` 整体替换全局 `env`，建议在项目中也保留需要的变量。

升级启动器后，如旧缓存尚未登记，请在终端将 `GAMEQA_CACHE_DIR` 指向原缓存根目录，设置 `GAMEQA_OFFLINE=1`，再运行 `gameqa install`。只登记自己信任的缓存：启动器记录入口文件的 SHA-256 以检查后续变化，不能据此证明旧程序来自官方归档。请勿使用他人可写的目录。登记后客户端即使没传缓存路径也能复用。保留多个副本时，运行 `install` 选择要登记的副本。

- `GAMEQA_OFFLINE=1` 禁止启动器下载；找不到程序时退出并报告查找位置。它不限制 `npx` 本身的联网行为，离线使用请预装 npm 包。
- `GAMEQA_EXECUTABLE` 优先使用你信任的本地程序绝对路径，不检查发布版本，也不回退下载。Windows 的 `--mcp` 指向 `GameQA-MCP.exe`，桌面启动指向 `GameQA.exe`；其他平台指向 GameQA 主程序。运行 `install` 前请取消该变量。

## 升级与卸载

更新用 `npm update -g @galact-byte/game-qa-kit`，再执行 `gameqa install`。锁定或回退时在包名后加 `@版本号`。卸载用 `npm uninstall -g @galact-byte/game-qa-kit`，不自动删除缓存。`gameqa install` 输出当前版本目录，确认程序已退出、个人数据已另存后再手动清理。校验失败请检查网络，不要绕过校验。

[项目说明](https://github.com/galact-byte/game-qa-kit) · [MCP 接入指南](https://github.com/galact-byte/game-qa-kit/blob/main/docs/MCP.md)
