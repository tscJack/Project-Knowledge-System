# scripts/（轻量检查 / 索引 / ID 辅助脚本）

本目录用于存放产品附带的轻量 Python 脚本。**当前版本（Batch 01）尚无可执行脚本**——按实施路线图：

| 计划能力 | 交付批次 | 说明 |
|---|---|---|
| 记录 Schema 校验、任务依赖/无环检查、状态门禁检查 | B05–B07 | 独立、可组合、可在无 CLI 环境调用的检查器 |
| `state/ACTIVE-BUGS.md` / `ACTIVE-FEATURES.md` 索引生成（含处置分区） | B07 | 只重建生成区域，不覆盖用户维护区 |
| 实例内重复 ID 全量检查、Secret/PII 静态检查 | B07 | `Passed` / `Failed` / `Skipped` / `Blocked` 明确区分 |
| 路由评测工具（对固定案例批量检查） | B03 | 输入 `tests/routing-cases.yaml` |

约束：不引入必需数据库、RAG、MCP、常驻服务或强制 CLI；脚本只依赖 Python 标准库和 PyYAML / jsonschema。
