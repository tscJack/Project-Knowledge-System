---
schema_version: 1
feature_id: FEAT-MYAPP-001
coordinator: "待分配"
tasks:
  - task_id: BE-01
    title: "实现后端接口"
    workstream: backend
    owner: "待分配"
    repository_id: backend
    component_id: null
    scope: "仅修改目标服务接口及相关测试"
    depends_on: []
    status: not_started
    done_when:
      - "接口按已确认 Contract 实现"
      - "相关单元测试通过并提供证据"
    verification:
      method: "执行后端目标测试"
      command: "请替换为 PROFILE.yaml 中真实声明的命令"
      result: "Not Run"
      evidence: []
  - task_id: QA-01
    title: "执行 Feature 验收"
    workstream: qa
    owner: "待分配"
    repository_id: null
    component_id: null
    scope: "覆盖 FEATURE.md 中全部强制 Acceptance Criteria"
    depends_on: [BE-01]
    status: not_started
    done_when:
      - "全部强制 AC 均有结果和证据"
    verification:
      method: "按 AC 执行测试并记录结果"
      command: null
      result: "Not Run"
      evidence: []
decisions: []
---

# Feature Tasks（任务拆分）

> YAML Frontmatter 是任务元数据的唯一机器事实来源。以下正文只记录协作说明、阻塞讨论和追加式变更日志，不得重复维护任务状态。

## Coordination

- 由 `coordinator` 组织任务依赖、范围和验收收口。
- 每项任务必须有 Owner、明确范围、依赖、Done 条件和验证结果。

## Blockers and decisions

| 日期 | 阻塞/决策 | Owner | 解除条件/结论 |
|---|---|---|---|

## Breakpoint（仅任务中断/切换 Agent 时填写）

- **正在做：**
- **下一步：**
- **未决问题：**
- **已知坑：**

## Change log（追加式）

| 日期 | 变更 | 作者/Owner |
|---|---|---|
| 2026-12-16 | 初始任务拆分 | 待填写 |
