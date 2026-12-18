# TASK-ROUTING（唯一任务与角色路由入口）

> 本文件是实例内任务分类、角色判定和主工作流选择的唯一入口，属于固定启动集。完整路由行为、Route Result 生成和 26+ 路由案例回归由 Batch 03 实现；本文件先行冻结分类表、加载条件和重路由触发，防止并行规则。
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
| `bug-incident` | `bug-workflow` | `work/bugs/`；正式 BUG 记录是工作流必要产出（执行入口见 §2.1） |
| `new-feature` | `feature-workflow` | `work/features/`；规则见 Feature Workflow 设计 |
| `continue-feature` | `feature-workflow` | 续作既有 Feature；Task Type 携带目标 Feature ID，沿用其当前阶段和 Workstream，不是第二套工作流 |
| `refactoring` | `refactoring-handoff` | L2 / Handoff 与行为保持验证；必要时 ADR |
| `research-decision` | `research` | 调查与方案决策；持久决策建 ADR |
| `test-verification` | `test-verification` | 测试/验收；无真实执行不得 Passed |
| `build-deploy` | `build-deploy` | 构建、部署、发布和回滚 |

API Contract、Integration、Documentation 是条件 Overlay，不是主 Task Type。一个任务只有一个主工作流；组合角色不启动重复工作流或生成重复记录。

### 2.1 bug-workflow 执行入口与正式记录保障

路由到 `bug-workflow` 后，按 PKS 产品受管资产执行（资产位于产品仓库，由 Manifest 登记，不由实例复制正文）：

| 步骤 | 资产 |
|---|---|
| 分流准入（B-01/B-02） | `scripts/bug_workflow.py intake` |
| 正式记录创建（B-03，含 ID 独占分配） | `scripts/bug_workflow.py create` + `scripts/next_id.py` + `templates/BUG-TEMPLATE.md` |
| 记录 Schema | `schemas/bug.schema.json` |
| 证据 / 根因 / 状态机 / Closeout | `scripts/bug_workflow.py evidence / root-cause / transition / closeout` |
| ACTIVE-BUGS 投影 | `scripts/bug_workflow.py index`（`state/ACTIVE-BUGS.md` 只由索引生成器维护） |
| 完整性检查 | `scripts/bug_workflow.py integrity`；`scripts/pks_check.py`（bugs / status 域） |

保障条款（路由完成不等于工作流完成）：

1. `bug-incident` 必须执行 `bug-workflow`；已确认既有行为偏离且无可复用主记录时，必须创建正式 BUG 记录——这是工作流的必要产出，不是可选文档。
2. 已存在同一缺陷记录时更新原记录（`--similar-bug` / duplicate 处置），不新建重复记录。
3. 未确认疑点按 intake 分流处理，不创建正式记录。
4. 不得因用户未单独要求"创建文档"而跳过正式记录；正式工作记录不属于普通文档，普通文档创建限制不适用于它。
5. 记录创建或写入失败必须报告 `Blocked` 并保留现场；禁止在正式记录缺失时报告 bug-workflow 已完成。
6. Route Result 是临时计划不持久化；正式工作记录按本节创建，两者互不替代。

工作流资产缺失时按 `agent-system/CONTEXT-POLICY.md` §3.4 降级矩阵执行，不因规范文档缺失而进入只读模式中止正式记录创建。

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
- 无工程视角的任务允许 `role.primary: null` + `source: not_applicable`。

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

1. 路由产出符合 `schemas/route-result.schema.json` 的 Route Result；它是当前任务临时计划，不默认持久化，不写入路由数据库。"不持久化"仅约束 Route Result 本身，正式工作记录按 §2.1 照常创建。
2. 输出给用户的是简短路由摘要（Task Type、主工作流、角色、检索范围）；不输出冗长内部报告。
3. 动态重路由触发条件（局部更新，不重启工作流）：
   - 新证据表明根因/影响面在另一端或另一仓库；
   - 任务范围被用户显式修改；
   - 发现必须先处理的前置阻塞（如契约缺失、权限不足）。

## 7. 检索与停止

路由完成后按 `retrieval/RETRIEVAL-POLICY.md` 执行最小检索；满足停止条件后不再扩展范围。
