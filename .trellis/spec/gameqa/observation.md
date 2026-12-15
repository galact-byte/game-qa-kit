---
description: 人工盯屏、疑点留证及跨进程状态生命周期
paths:
  - gameqakit/watch.py
  - gameqakit/analysis.py
  - gameqakit/dedup.py
  - gameqakit/sessions.py
  - gameqakit/profile.py
  - gameqakit/gui.py
  - gameqakit/*capture*.py
  - tests/test_analysis.py
  - tests/test_sessions.py
  - tests/test_*capture*.py
---
# 观察与会话

## 目标与图像

按 `docs/DEVELOPMENT.md` 的配置约定，`gameqakit/profile.py` 的 `exe_path` 可持久化，`target_pid` 只用于当前对象或会话。指定路径后不能退回同名窗口；同路径多进程时要求明确选择。

`gameqakit/watch.py` 的普通留图和 `gameqakit/analysis.py` 的疑点分析分别决策。dHash 相近不代表像素或标题没变；跨线程保存使用独立图像副本。普通图允许缩小，疑点保留原图和依据。`tests/test_analysis.py` 覆盖静止画面留证失败重试，以及繁体中文和英文界面不自动判错。

## 状态与退出

复用 `gameqakit/sessions.py` 的 `SessionLease`、`write_json` 和 `read_json`。发布状态通过临时文件替换；短时占用可有限重试，持续失败要保留旧状态、清理临时文件并报告错误。不要把无效 JSON 当作空闲会话。

按 `tests/test_sessions.py` 同时验证重复启动、幂等停止和失效状态。`running=false` 不证明进程已退出；清理日志前等工作进程实际结束。分析线程还需覆盖状态写入失败时的退出路径。
