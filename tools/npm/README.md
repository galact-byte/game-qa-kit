# GameQA

需要 Node.js 22 或更高版本、系统 tar 和本机支持的桌面环境。支持 Windows x64、macOS 和 Linux 的 x64、arm64。不同平台的游戏控制能力有所不同。

```sh
npm install -g @galact-byte/game-qa-kit
gameqa install
gameqa --version
```

`gameqa` 打开桌面程序，`gameqa --mcp` 通过标准输入输出提供 MCP 服务。首次运行会从 GitHub Release 下载与启动器版本一致的程序并核对内置 SHA-256；建议先执行 `gameqa install`，避免 MCP 首次连接超时。没有安装脚本。`--version` 显示启动器版本，不触发下载。

设置 `GAMEQA_CACHE_DIR` 可指定个人可写的绝对缓存路径。请在终端和 AI 客户端设置同一个值。安装完成后，运行已安装的命令无需联网。更新用 `npm update -g @galact-byte/game-qa-kit`，再执行 `gameqa install`。锁定或回退时在包名后加 `@版本号`。卸载用 `npm uninstall -g @galact-byte/game-qa-kit`，不自动删除缓存。`gameqa install` 输出当前版本目录，确认程序已退出、个人数据已另存后再手动清理。校验失败请检查网络，不要绕过校验。

[项目说明](https://github.com/galact-byte/game-qa-kit) · [MCP 接入指南](https://github.com/galact-byte/game-qa-kit/blob/main/docs/MCP.md)
