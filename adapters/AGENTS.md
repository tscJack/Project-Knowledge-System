# AGENTS.md（Workspace Root 薄入口模板）

> 供多仓库 Workspace 使用。**可选**；只有用户明确同意后才创建到 Workspace Root。
> 本文件属于**入口定位开销（Bootstrap / Locator Overhead）**，不是 4 个文件的固定规则上下文（Fixed Core Context）之一。

本 Workspace 的项目上下文与工程知识由 PKS 管理。本文件只负责定位 Project PKS Instance；实例位置由本目录的 `.pks-workspace.yaml` 唯一定位（`pks_instance_path` 字段，指向实例目录，可在 Workspace 内部、外部或不同盘符）：

- 读取 `.pks-workspace.yaml` → 解析 `pks_instance_path`；
- 进入实例根后读取实例入口 `<pks_instance_path>/AGENTS.md`；
- 以实例入口为起点，按 `CONTEXT-POLICY.md` 加载固定规则上下文（实例入口 + `CORE-RULES.md` + `CONTEXT-POLICY.md` + `TASK-ROUTING.md`，不超过 4 个文件）。

本文件与实例入口职责不同：本文件只做入口定位、不复制 Core 规则正文、不复制项目知识正文；实例入口才计入固定规则上下文。两者不重复加载同一规则正文；定位读取产生的少量 Token 成本按固定规则上下文之外如实统计。实例未就绪时按实例 `CONTEXT-POLICY.md` 的安全降级规则执行。不读取本 Workspace 中的 `.env`、私钥和凭据文件。
