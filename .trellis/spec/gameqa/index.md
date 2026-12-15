---
description: 游戏 QA 主仓库的模块边界与验证入口
paths:
  - gameqakit/**
  - plugins/**
  - tests/**
  - tools/**
  - .github/workflows/**
  - launch.py
---
# 游戏 QA 开发索引

## 开发前检查

先核对实际工作树、分支和已有改动。以当前树的 `docs/DEVELOPMENT.md` 和实现为准，不能把另一工作树的能力视为已合入。按改动选择规范：

- 截图、分析、共享状态或进程退出：[观察与会话](observation.md)。
- 识别游戏、准备副本、绑定或实现引擎动作：[接入与控制桥](control.md)。
- MCP 工具、路线记录或结果判定：[协议与路线](protocol.md)。
- 测试选择、便携包和发布资产：[验证与交付](verification.md)。

修改跨层行为时，沿调用方、执行方、回执和失败清理逐层核对。例如改动作结果，需同时核对控制桥与路线记录；只改人工盯屏不应引入控制租约。
