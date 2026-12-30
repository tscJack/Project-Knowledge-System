# PKS 入口（模板）

> 这是 Project PKS Instance 的通用 Agent 薄入口。只声明默认规则入口，不复制规则正文。

进入本实例后，默认读取：

1. `agent-system/CORE-RULES.md` — 产品级安全底线、数据边界和基本执行原则；
2. `agent-system/CORE-RULES.local.md` — 可选的项目补充规则；仅当文件存在时读取，且不得削弱或绕过产品规则。

其他规则均按任务需要加载，不属于默认启动集：

- 任务复杂、边界不清或确实需要正式追踪时，读取 `retrieval/TASK-ROUTING.md`；
- 需要查找历史工作记录或 Canonical Knowledge 时，读取 `retrieval/RETRIEVAL-POLICY.md`；
- 初始化/入口故障或需要判断上下文加载策略时，读取 `agent-system/CONTEXT-POLICY.md`；
- 创建或修改正式工作记录时，按需读取 `agent-system/LANGUAGE-POLICY.md`、对应模板和 Schema。

简单、局部、低风险的任务直接处理，不要求先运行 PKS Router 或执行完整工作流。

`CLAUDE.md` 通过 `@AGENTS.md` 引用本入口，不重复规则正文。自然语言沟通默认使用简体中文；机器字段、受控枚举、ID、路径和命令保持英文。

产品规则优先级高于所有 Instance 本地补充规则；遇到冲突时遵守产品规则并报告冲突。安全规则缺失时，不执行删除、覆盖、升级和其他高风险写入。
