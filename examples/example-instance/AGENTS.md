# PKS 入口（模板）

> 这是 Project PKS Instance 的通用 Agent 薄入口。只做规则引用，不复制规则正文。

进入本实例后，按顺序读取：

1. `agent-system/CORE-RULES.md` — 产品级执行边界、安全底线与工作流规则（不可被本地扩展解除或降低）；
2. `agent-system/CORE-RULES.local.md` — 可选的 Instance 本地补充规则；仅当文件存在时读取。只能增加项目约束、事实和偏好，不得覆盖、削弱或绕过产品级规则；
3. `agent-system/CONTEXT-POLICY.md` — 最小上下文与按需加载；
4. `retrieval/TASK-ROUTING.md` — 任务分类与角色路由。

`CLAUDE.md` 通过 `@AGENTS.md` 引用本入口，不重复规则正文。

要求：

- 自然语言输出使用简体中文；机器字段、枚举、路径保持英文（见 `agent-system/LANGUAGE-POLICY.md`）。
- 初始化未完成或必需启动文件缺失时，按 `agent-system/CONTEXT-POLICY.md` 的安全降级规则执行。
- 产品规则优先级高于所有 Instance 本地补充规则；遇到冲突时遵守产品规则并报告冲突。
