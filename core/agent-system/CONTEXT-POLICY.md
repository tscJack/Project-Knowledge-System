# CONTEXT-POLICY（最小上下文与按需加载）

> 本文件是固定启动集的唯一声明者。正文简体中文；机器标识保持英文。路由规则见 `retrieval/TASK-ROUTING.md`；检索次序见 `retrieval/RETRIEVAL-POLICY.md`。

## 1. 固定启动集

每个 Agent 会话默认只加载以下文件（不超过 4 个）：

1. 当前 Agent 入口文件（实例根 `AGENTS.md`，或对应 Agent 的薄入口）；
2. `agent-system/CORE-RULES.md`；
3. `agent-system/CONTEXT-POLICY.md`（本文件）；
4. `retrieval/TASK-ROUTING.md`。

启动集内不包含：三份 Role Profile 全文、`project/PROFILE.yaml` 全文、`knowledge/` 内容、`work/` 历史记录、`.pks/bootstrap-state.yaml`、`state/` 投影和任何业务文档。需要时按路由计划局部读取。

## 2. 按需加载规则

1. 每个非平凡任务先按 `retrieval/TASK-ROUTING.md` 路由，再按 `retrieval/RETRIEVAL-POLICY.md` 的次序加载必要内容。
2. Role Profile 只加载本次选中的角色；Full-stack 任务仅在端内深查需要时补充对应单端文件。
3. 大文件只读取相关章节；优先用精确 ID、路径、符号定位，禁止默认全量读取或批量加载目录。
4. `knowledge/candidates/` 只在明确 Candidate ID、续接关联记录或正在审查时读取。
5. 任务临时 Route Result 不持久化；会话结束不要求输出知识治理报告。

## 3. 加载失败与降级

1. 入口或启动集文件缺失时，先提示缺失清单，再按只读安全模式继续：不做写入、不做破坏性操作，建议先完成初始化。
2. `.pks/config.yaml` 缺失或仓库路径不可解析时，不猜测路径；向用户确认后继续。
3. Profile 未建立（B1 未完成）时允许继续任务，但涉及项目事实的结论一律标记 `unknown` / `pending`。
