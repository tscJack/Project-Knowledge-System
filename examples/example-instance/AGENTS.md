# PKS 入口（模板）

> 这是 Project PKS Instance 的通用 Agent 薄入口。只做引用，不复制规则正文。

本目录是一个 Project PKS Instance。开始任何任务前，按顺序读取固定启动集：

1. `agent-system/CORE-RULES.md` — 执行边界与单一事实规则；
2. `agent-system/CONTEXT-POLICY.md` — 最小上下文与按需加载；
3. `retrieval/TASK-ROUTING.md` — 任务分类与角色路由。

要求：

- 自然语言输出使用简体中文；机器字段、枚举、路径保持英文（见 `agent-system/LANGUAGE-POLICY.md`）。
- 初始化未完成或启动集文件缺失时，按 `agent-system/CONTEXT-POLICY.md` §3 的安全降级规则执行。
- 所有写入边界、安全规则和单一事实要求以 `agent-system/CORE-RULES.md` 为准。
