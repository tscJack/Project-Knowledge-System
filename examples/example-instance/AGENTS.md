# PKS 入口（模板）

> 这是 Project PKS Instance 的通用 Agent 薄入口，也是固定规则上下文（Fixed Core Context）的实例入口文件。只做引用，不复制规则正文。
> 本文件与下列 3 个规则文件共同构成不超过 4 个文件的固定规则上下文；Workspace Root 薄入口和 `.pks-workspace.yaml` 属于入口定位开销，不计入这 4 个文件。

本目录是一个 Project PKS Instance。进入本实例后，在已读取本入口文件的基础上按顺序读取其余固定规则文件：

1. `agent-system/CORE-RULES.md` — 执行边界与单一事实规则；
2. `agent-system/CONTEXT-POLICY.md` — 最小上下文与按需加载；
3. `retrieval/TASK-ROUTING.md` — 任务分类与角色路由。

`CLAUDE.md` 通过 `@AGENTS.md` 引用本入口，只解决入口发现，不含或不计入额外规则文件。

要求：

- 自然语言输出使用简体中文；机器字段、枚举、路径保持英文（见 `agent-system/LANGUAGE-POLICY.md`）。
- 初始化未完成或启动集文件缺失时，按 `agent-system/CONTEXT-POLICY.md` §3 的安全降级规则执行。
- 所有写入边界、安全规则和单一事实要求以 `agent-system/CORE-RULES.md` 为准。
