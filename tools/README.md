# PKS 工具目录

本目录保存可独立启动的确定性工具。它们按职责分类，避免所有工具堆放在同一个目录。普通使用者仍以产品根目录的 `pks.py` 作为唯一公开 CLI。

| 分类 | 主要内容 | 用途 |
|---|---|---|
| `bootstrap/` | `b0_install.py`、`b1_profile.py`、`b2_first_task.py`、`validate_instance.py` | 创建实例、整理项目基础信息、首次任务发现与实例验证 |
| `routing/` | `route_task.py` | 生成任务路由结果 |
| `workflows/` | `bug_workflow.py`、`feature_workflow.py` | BUG 与 Feature 工作流 |
| `knowledge/` | Knowledge 检查、收尾、演进、候选提升和编号工具 | 知识生命周期与记录辅助 |
| `quality/` | `pks_check.py` | 产品与实例离线检查 |

产品维护者可直接调用底层工具进行诊断或测试：

```bash
python tools/quality/pks_check.py product
python tools/routing/route_task.py --help
python tools/workflows/bug_workflow.py --help
python tools/workflows/feature_workflow.py --help
python tools/knowledge/knowledge_check.py --help
```

需要日常使用 PKS 时，请运行 `python pks.py --help` 并查阅 [CLI 参考](../docs/CLI-REFERENCE-zh-CN.md)。底层工具的直接调用不构成另一套公开用户 CLI。

Runtime 只允许执行 `pks_core/pks_runtime.py` 中静态注册的固定入口。目录中的其他文件不会因为放在 `tools/` 下而自动获得 Runtime 执行权限。
