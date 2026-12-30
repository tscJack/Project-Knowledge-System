# AGENTS.md（Workspace Root 薄入口模板）

> 供多仓库 Workspace 使用。**可选**；只有用户明确同意后才创建到 Workspace Root。
> 本文件只负责入口定位，不属于实例内的固定规则上下文。

本 Workspace 的项目上下文与工程知识由 PKS 管理。本文件只负责定位 Project PKS Instance；实例位置由本目录的 `.pks-workspace.yaml` 唯一定位（`pks_instance_path` 字段，指向实例目录，可在 Workspace 内部、外部或不同盘符）：

- 读取 `.pks-workspace.yaml` → 解析 `pks_instance_path`；
- 进入实例根后读取实例入口 `<pks_instance_path>/AGENTS.md`；
- 以实例入口为起点，默认只读取实例 `AGENTS.md` 与 `agent-system/CORE-RULES.md`；`CORE-RULES.local.md` 仅在存在时读取。其他规则文件按任务需要加载，不要求每次会话启动时全部读取。

本文件与实例入口职责不同：本文件只做入口定位、不复制 Core 规则正文或项目知识正文；实例入口负责读取产品核心规则。不要为了统计启动成本而额外读取规则文件。实例未就绪时按需查阅实例 `CONTEXT-POLICY.md`；不读取本 Workspace 中的 `.env`、私钥和凭据文件。
