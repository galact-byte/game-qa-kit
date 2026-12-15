---
description: MCP 标准流、动作确认与路线验收
paths:
  - gameqakit/mcp*.py
  - gameqakit/route*.py
  - gameqakit/suite*.py
  - gameqakit/branch_queue.py
  - tests/test_*mcp*.py
  - tests/test_route*.py
  - tests/test_suite*.py
  - docs/MCP.md
  - docs/ROUTE-TESTING.md
---
# 协议与路线

## 接口边界

`gameqakit/mcp_server.py` 用标准输出传 JSON-RPC，异常诊断写标准错误。新增工具时同步核对 `docs/MCP.md`、工具发现、参数校验及确认要求。用 `tests/test_sessions.py` 的 stdio 生命周期用例检查输出仍能解析，不能只直接调用处理函数。

桌面输入与后台控制桥是不同入口。按 `README.md` 区分使用场景，后台调用失败不能改发桌面按键。`t_control_result` 用于查回执，不是再次执行命令的入口。

## 结果语义

`gameqakit/route_report.py` 的 `RouteRun.step` 记录动作步骤，`finish` 默认结果是 `unverified`。成功执行动作不证明达成玩法目标。记录目标、停止位置、画面和复核结论，缺证据时保留未验证状态。

参照 `tests/test_route_mcp.py` 同时检查工具可发现、需要确认、活动路线阻止未记录动作、解绑和创建者停止后完整记录仍可读取。多路线报告按 `docs/REGRESSION-SUITES.md` 核对各路线结果，不用汇总成功掩盖单条缺证。
