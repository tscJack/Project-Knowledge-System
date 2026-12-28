# TASK-ROUTING（唯一任务与角色路由入口）

> 本文件是实例内任务分类、角色判定和主工作流选择的唯一入口，属于固定启动集。它同步产品级路由的关键行为边界；Route Result 字段约束以 `schemas/route-result.schema.json` 为准。
>
> 正文简体中文；机器标识保持英文。本文件不复制角色调查清单、工作流细节和 L0–L4 完整规则——它们各有独立权威来源。

## 1. 何时路由

1. 每个非平凡任务（修改源码、创建记录、执行验证）开始时执行一次路由。
2. 纯咨询、纯阅读且无产出的请求可跳过路由，直接回答。
3. 路由失败（无法分类）时按 `research-decision` 保守处理，并在 Route Result 中说明置信度。

## 2. Task Type 与 Workflow 唯一映射

| `task.type` | `workflow.primary` | 记录 / 入口 |
|---|---|---|
| `quick-change` | `quick-change` | 直接修改 + 必要验证；按实际变更级别记录 |
| `bug-incident` | `bug-workflow` | `work/bugs/`；规则见 BUG Workflow 设计 |
| `new-feature` | `feature-workflow` | `work/features/`；规则见 Feature Workflow 设计 |
| `continue-feature` | `feature-workflow` | 续作既有 Feature；Task Type 携带目标 Feature ID，沿用其当前阶段和 Workstream，不是第二套工作流 |
| `refactoring` | `refactoring-handoff` | L2 / Handoff 与行为保持验证；必要时 ADR |
| `research-decision` | `research` | 调查与方案决策；持久决策建 ADR |
| `test-verification` | `test-verification` | 测试/验收；无真实执行不得 Passed |
| `build-deploy` | `build-deploy` | 构建、部署、发布和回滚 |

API Contract、Integration、Documentation 是条件 Overlay，不是主 Task Type。一个任务只有一个主工作流；组合角色不启动重复工作流或生成重复记录。

## 3. Developer Role 判定

判定优先级（从高到低）：

1. 用户显式指定的角色；
2. 目标文件、模块、错误信息的工程视角证据；
3. `project/PROFILE.yaml` 的组件与 Capability 推断；
4. 置信度不足且影响检索范围或验收质量时，向用户提出一个关键问题。

规则：

- 首批角色为 `frontend` / `backend` / `fullstack`；Profile 按需加载，不进入固定启动集。
- Full-stack 只在任务证据需要跨端视角时激活，不因项目结构自动启用。
- 一个 Primary Role + 必要 Secondary Role（≤2）；不无限叠加。
- 角色不能改变风险授权、事实可信度和验收标准。
- 无工程视角的任务允许 `role.primary: null` + `source: not_applicable` + `confidence: high`。
- 多个工程角色均有可能且现有证据无法区分时，允许 `role.primary: null` + `source: fallback` + `confidence: low`；此时不得默认选择 Frontend，也不得仅凭项目 Capability 推断 Full-stack。
- `primary: null` 时 `secondary` 必须为空且 `explicit_override: false`；其他 `source/confidence` 组合无效。

## 4. Project Capability 约束

1. 路由结果只允许指向 `project/PROFILE.yaml` 确认存在的仓库、组件和 Capability；未确认的引用必须标记 `unknown`，不得当作事实。
2. Capability 描述项目存在什么；Role 描述本次从哪个视角工作；两者不互相替代。
3. Profile 缺失（B1 未完成）时按安全只读 fallback 继续，不猜测项目结构。

## 5. Change Classification 衔接

- 基础级别 L0–L3 按变更性质判定：BUG=L1、Feature=L3、Refactoring=L2、quick-change 按实际变化判定（L0/L1/L2）。
- `risk_overlay: L4` 是附加风险覆盖，不替换基础 Change Class，不授予生产执行授权。
- BUG 查明并非既有行为缺陷时必须重新分流，不留在 BUG 中伪装。
- 详细门禁见对应工作流设计；本文件只负责把任务接到正确入口。

## 6. 输出与重路由

1. 路由产出符合 `schemas/route-result.schema.json` 的 Route Result；它是当前任务临时计划，不默认持久化，不写入路由数据库。
2. 输出给用户的是简短路由摘要（Task Type、主工作流、角色、检索范围）；不输出冗长内部报告。
3. 动态重路由触发条件（局部更新，不重启工作流）：
   - 新证据表明根因/影响面在另一端或另一仓库；
   - 任务范围被用户显式修改；
   - 发现必须先处理的前置阻塞（如契约缺失、权限不足）。

## 7. 历史工作记录发现

对历史语义相关任务执行有限发现，不要求用户先提供记录 ID：

1. **Feature**：检查 `work/features/*/FEATURE.md` 的 ID、标题、关键词和生命周期状态；仅对高相关候选读取对应 `TASKS.md`，确认阶段与未完成任务。
2. **BUG**：检查 `work/bugs/BUG-*.md` 的 ID、标题、状态、现象和根因摘要；确认是同一缺陷复发时优先关联原 BUG，不因主题相似而强行合并。
3. **API Contract**：涉及端点、请求/响应字段、错误语义或兼容性时，检查 `work/api-contracts/` 中相关契约及其 Provider / Consumer / 状态。
4. 只先读有限元数据，再读取少量候选正文；不得全量加载工作记录或建立额外索引。
5. 唯一高相关候选才可关联；多个候选必须向用户确认；无匹配才按当前任务意图新建。
6. 归档 Feature、关闭 BUG、弃用 Contract 仅作历史参考，不自动恢复、重开或改变状态。

## 8. 检索与停止

路由完成后按 `retrieval/RETRIEVAL-POLICY.md` 执行最小检索；满足停止条件后不再扩展范围。
