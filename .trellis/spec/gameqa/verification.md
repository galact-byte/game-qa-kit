---
description: 聚焦测试、源码与便携包差异、平台验收和发布检查
paths:
  - tests/**
  - tools/**
  - .github/workflows/**
  - gameqakit/application.py
  - gameqakit/packaging_check.py
  - launch.py
  - docs/releases/**
  - docs/PACKAGING.md
---
# 验证与交付

## 选用验证入口

从仓库根目录运行，按 `docs/DEVELOPMENT.md` 选择受影响范围。例：

```bash
python -W error::ResourceWarning -m unittest discover -s tests -p test_control.py -v
node --test tests/rpgmaker_bridge.test.js
```

跨模块回归入口是 `python -W error::ResourceWarning -m unittest discover -s tests -v`。先核对平台依赖和运行范围；跳过项、模拟结果、单个样本和真实平台验收分开报告。`docs/ENGINE-COVERAGE.md` 中的支持范围要与实测版本、样本和操作一致。

## npm 离线复用

运行 `node --test tests/npm_launcher.test.mjs`。隔离用户目录，带 `GAMEQA_CACHE_DIR` 执行 `install`，随后移除该变量并拦截 `fetch`，用 `--mcp` 验证 `initialize` 与 `tools/list`。显式指定另一空目录并设置 `GAMEQA_OFFLINE=1` 时必须失败、标准输出为空且无下载；登记入口指纹变化时拒绝启动。旧缓存登记是用户信任现有文件，不等同于验证原始发布包。

## 便携包与发布

修改启动路径或子进程时核对 `gameqakit/application.py` 的 `main` 和 `docs/PACKAGING.md`。源码启动成功不证明冻结程序能启动工作进程。打包验证应覆盖实际产物、资源路径和退出清理。

`tests/test_release_assembly.py` 同时验证五平台归集为一份校验清单，以及平台缺失或归档损坏时拒绝组装。`.github/workflows/windows-release.yml` 的发布阶段依赖 Windows 和原生平台构建，校验 `SHA256SUMS.txt` 后才创建发布。单独构建不等于正式发布。

提交、推送和正式发布分别核对授权。获批发布时使用既有手动工作流，不提前创建标签；发布后核对版本、说明、五份平台包和清单。内部日志、机器路径与测试素材不写入公开说明。
