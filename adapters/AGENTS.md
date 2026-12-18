# AGENTS.md（Workspace Root 薄入口模板）

> 供多仓库 Workspace 使用。**可选**；只有用户明确同意后才创建到 Workspace Root。

本 Workspace 的项目上下文与工程知识由 PKS 管理。PKS 实例位置由本目录的 `.pks-workspace.yaml` 唯一定位（`pks_instance_path` 字段，指向 Project PKS Instance 目录，可在 Workspace 内部、外部或不同盘符）：

- 读取 `.pks-workspace.yaml` → 解析 `pks_instance_path`；
- 实例入口：`<pks_instance_path>/AGENTS.md`；
- 开始任务前先读取实例入口及其固定启动集（Core Rules / Context Policy / Task Routing）。

本文件不含项目知识正文，不复制实例路径；实例未就绪时按实例 `CONTEXT-POLICY.md` 的安全降级规则执行。不读取本 Workspace 中的 `.env`、私钥和凭据文件。
