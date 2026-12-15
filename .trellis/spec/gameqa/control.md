---
description: 只读接入检查、受管副本、后台动作和回执
paths:
  - gameqakit/admission*.py
  - gameqakit/control*.py
  - gameqakit/engines.py
  - gameqakit/game_*.py
  - gameqakit/background*.py
  - gameqakit/desktop.py
  - gameqakit/process*.py
  - gameqakit/inputs.py
  - gameqakit/saves.py
  - plugins/**
  - tests/test_*admission*.py
  - tests/test_*control*.py
  - tests/test_*bridge*.py
  - tests/test_game_session.py
  - tests/rpgmaker_bridge.test.js
---
# 接入与控制桥

## 从识别到就绪

`gameqakit/engines.py` 的识别线索不能代替 `gameqakit/admission.py` 的接入条件。按 `tests/test_admission.py` 验证未知引擎只观察、已识别但没有配方时明确阻止、拒绝已存在或与来源重叠的目标目录。检查阶段不写原件；准备副本前核对计划指纹与来源内容。

`gameqakit/admission_runtime.py` 的 `validate_ready` 区分首图待定、图像无效和就绪。不能只凭进程存在宣告可操作。观察连接不占动作租约，也不靠发送试探按键确认连接。涉及存档时只用获准的独立测试副本，记录备份和恢复方法。

## 从动作到回执

统一动作和结果查询在 `gameqakit/control.py`，引擎实现留在插件内。例如 `plugins/rpgmaker_js/session.py` 与 `plugins/rpgmaker_js/GameQaBridge.js` 配套，验证同时看 `tests/test_control.py` 和 `tests/rpgmaker_bridge.test.js`。新适配按 `skills/game-control-adapter/SKILL.md` 核对，不从单个样本外推全引擎支持。

- 入队前核对目标进程、会话、能力和参数；暂停、能力缺失或身份不符时不能退回前台输入。
- 同命令 ID、同载荷复用结果，不重复发动作；载荷不同则拒绝。超时请求暂停，后续用 `result` 查询原 ID。请求暂停与已确认松键是两种状态。
- 确认图像属于本次命令，拒绝旧帧、越界路径和损坏图像。原生传输格式不同也不能降低证据要求。
