# TASK-ROUTING（唯一任务与角色路由入口）

> 本文件是实例内任务分类、角色判定和主工作流选择的唯一入口，属于固定启动集。本文件声明分类表、加载条件和重路由触发，防止并行规则。
>
> 正文简体中文；机器标识保持英文。本文件不复制角色调查清单、工作流细节和 L0–L4 完整规则——它们各有独立权威来源。

## 1. 何时路由

1. 每个非平凡任务（修改源码、创建记录、执行验证）开始时执行一次路由。
2. 纯咨询、纯阅读且无产出的请求可跳过路由，直接回答。
3. 路由失败（无法分类）时按 `research-decision` 保守处理，并在 Route Result 中说明置信度。

### 1.1 统一 Runtime 路由入口

从 Instance 的 `.pks/local-paths.yaml` 读取共享 Product Runtime 的 `product_root`，通过产品根目录的统一入口执行路由：

```powershell
python <product_root>/pks.py runtime run route --instance <Instance Path> --request "任务描述"
```

Route Result 默认只输出到标准输出，不持久化。除非用户明确要求保存路由结果，否则不要添加底层 `--out`。如果需要确认工具参数，按需使用 `python <product_root>/pks.py runtime describe route --json`；BUG / Feature 子命令参数可使用 `runtime describe bug <subcommand> --json` 或 `runtime describe feature <subcommand> --json` 查询。参数帮助来自底层 CLI，不要自行编造或维护第二份参数表。如果 Runtime 工具列表需要确认，可使用 `python <product_root>/pks.py runtime list`；不要在每次任务中重复全量检查。不得直接拼接或执行任意脚本路径。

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

### 2.1 bug-workflow 执行入口与正式记录保障（统一 Runtime）

路由到 `bug-workflow` 后，优先通过静态注册的 Runtime 工具执行。先从 Instance 本机配置读取 `product_root`，再使用产品根目录的 `pks.py`；Runtime 将参数转交给原有工作流脚本，不复制业务逻辑：

| 步骤 | Runtime 调用入口 | 底层产品资产 |
|---|---|---|
| 分流准入（B-01/B-02） | `python <product_root>/pks.py runtime run bug intake --request <描述> ...` | `scripts/bug_workflow.py intake` |
| 正式记录创建（B-03，含 ID 独占分配） | `python <product_root>/pks.py runtime run bug create --instance <Instance Path> ...` | `scripts/bug_workflow.py create`、`scripts/next_id.py`、`templates/BUG-TEMPLATE.md` |
| 记录 Schema | 由原有 BUG Workflow / Checker 校验 | `schemas/bug.schema.json` |
| 证据 / 根因 / 状态机 / Closeout | `python <product_root>/pks.py runtime run bug <subcommand> --instance <Instance Path> ...` | 原 `scripts/bug_workflow.py` 子命令 |
| ACTIVE-BUGS 投影 | `python <product_root>/pks.py runtime run bug index --instance <Instance Path>` | `scripts/bug_workflow.py index`（`state/ACTIVE-BUGS.md` 只由索引生成器维护） |
| 完整性检查 | `python <product_root>/pks.py runtime run bug integrity --instance <Instance Path>`；必要时使用 `runtime run check` | `scripts/bug_workflow.py integrity`、`scripts/pks_check.py` |

Runtime 不注入确认参数或改变 BUG 工作流的准入、状态转换、知识收尾和退出码语义。任何需要用户授权的操作仍由原有 BUG Workflow 门禁负责。
保障条款（路由完成不等于工作流完成）：

1. `bug-incident` 必须执行 `bug-workflow`；已确认既有行为偏离且无可复用主记录时，必须创建正式 BUG 记录——这是工作流的必要产出，不是可选文档。
2. 已存在同一缺陷记录时更新原记录（`--similar-bug` / duplicate 处置），不新建重复记录。
3. 未确认疑点按 intake 分流处理，不创建正式记录。
4. 不得因用户未单独要求"创建文档"而跳过正式记录；正式工作记录不属于普通文档，普通文档创建限制不适用于它。
5. 记录创建或写入失败必须报告 `Blocked` 并保留现场；禁止在正式记录缺失时报告 bug-workflow 已完成。
6. Route Result 是临时计划不持久化；正式工作记录按本节创建，两者互不替代。

工作流资产缺失时按 `agent-system/CONTEXT-POLICY.md` §3.4 降级矩阵执行，不因规范文档缺失而进入只读模式中止正式记录创建。

### 2.2 quick-change 轻量执行边界

`quick-change` 适用于范围明确、局部且低风险的修改，例如局部文案、标签、样式、注释或说明文字调整。满足以下条件时优先走轻量路径：

1. 目标位于一个明确的 Active Source Repository 和局部模块内，影响文件数量有限；
2. 不新增业务能力，不改变交互行为、业务规则、API / Schema 契约、字段语义或数据结构；
3. 不涉及权限 / 安全边界、生产数据、部署发布、不可逆操作或外部系统写入；
4. 不属于已确认的既有行为缺陷（走 `bug-workflow`），也不是需要继续推进既有 Feature 的任务。

轻量路径只执行以下必要动作：

1. 使用一次最小路由判断确认任务类型、目标角色和范围；Route Result 仅作为当前会话的临时计划，不写入文件，不要求单独生成任务记录，也不向用户展开原始 JSON。
2. 根据目标路径和当前请求定位代码；只读取直接相关文件、必要依赖和配置，不全量扫描源码、Profile、工作记录或知识库。
3. 仅当用户明确引用历史任务 / 既有约定，或当前代码证据表明必须复用时，才检索对应历史记录或 Knowledge；不得为了证明“没有历史记录”而广泛搜索。
4. 实施最小范围修改；不创建 Feature、BUG、Handoff、ADR、Integration、Candidate 或额外说明文档。
5. 运行最贴近变更的必要验证；只有影响范围或风险证据要求时才扩大验证。未实际运行的检查必须如实标记 `Not Run`，不得写成 `Passed`。
6. 简要报告改动范围、实际验证命令及结果；没有可复用知识时直接结束，不执行 Knowledge Closeout、全量 Checker、索引重建或其他完整工作流收尾。

**升级边界：** 以下任一情况出现时，不得继续按轻量路径执行：发现既有行为缺陷、业务行为 / 规则变化、API / Schema / 字段或数据结构变化、跨 Repository / 跨组件影响、权限 / 安全影响、生产 / 外部系统操作，或影响范围无法可靠界定。先按实际意图重新选择 BUG、Feature、Refactoring、Research 或其他适用流程；升级时复用已完成的调查和修改，不重复从头执行。

Route Result 的 `recheck_triggers` 非空时，表示初步分类存在必须复核的边界；在复核完成前不得执行轻量路径，也不得把任务标记为已完成。

用户明确要求建立正式追踪记录时，按真实任务类型创建对应记录；不得仅为满足流程而创建记录。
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

## 7. 历史工作记录发现与关联

1. 对 bug-incident、new-feature、continue-feature，以及用户提到“之前 / 上次 / 昨天 / 继续 / 类似 / 再次 / 复发 / 调整既有功能”等历史语义的任务，路由完成前必须先做一次有限的历史记录发现；不要求用户提供精确 ID 或文件名。
2. Feature：先检查 work/features/*/FEATURE.md 的 Frontmatter（ID、title、keywords、lifecycle_status、verification、api_ids）和必要标题；只有候选相关时再读取该目录的 TASKS.md，确认当前阶段、未完成 Task 和 Workstream。唯一且高相关的候选可作为续作目标；多个合理候选必须向用户确认；无候选时不得编造 ID。
3. BUG：检查 work/bugs/BUG-*.md 的 ID、title、status、feature_id、api_ids 及现象/根因摘要。复发或相同根因优先复用原 BUG（通过既有 --similar-bug / duplicate 机制关联）；仅主题相似但现象或根因不同，不得强行合并。多个候选必须确认。
4. API Contract：当任务涉及 API、端点、请求/响应字段、错误码、分页、兼容性或跨端对齐时，检查 work/api-contracts/ 中的 ID、标题、端点、Provider / Consumer 与状态；优先复用唯一 Owner。多个契约候选必须确认；不得创建重复契约。
5. 唯一候选被确认适用后，将其 ID / 路径带入 Route Result 或工作流命令；Feature 续作使用 --task-type continue-feature --existing-record-id FEAT-...。BUG 使用既有 --similar-bug 关联参数，不把 BUG ID 填入 Feature 字段。
6. archived / cancelled Feature、closed / wont_fix / duplicate BUG 和 deprecated Contract 只作为历史参考；不得因命中而自动重新激活、重开或改变状态。确需恢复时走现有状态机与确认门禁。
7. 候选不唯一、证据不足或记录结构不完整时，明确展示候选及状态并询问一个关键问题；不静默选择、不创建重复记录。无匹配时按当前任务真实意图进入新建或局部修改流程。

## 8. 角色不确定性

1. 角色证据优先级仍为用户显式指定、目标路径/模块/符号、任务工程意图、Profile Capability。
2. Capability 只证明项目具备某种能力，不证明本次任务使用该能力。多仓库同时存在 Frontend 与 Backend Capability 时，禁止把 Frontend 当默认角色，也禁止仅凭项目形态推断 Full-stack。
3. 请求缺少目标路径、模块、接口、页面或明确工程边界，且多个角色均可能时，Route Result 使用 role.primary: null、source: fallback、confidence: low，并说明需要补充的最小信息；不得伪装为 not_applicable。
4. 只有 Profile 明确只有一个可用工程角色时，才允许按单一 Capability 做 fallback，Route Result 的 confidence 为 medium。若存在多个可用角色且证据不足，按第 3 条输出 confidence: low。用户显式角色优先；目标路径冲突按既有 partial 规则报告。
5. 角色未决不抹掉任务类型对应的检索域（例如 bugs-incidents / feature-work）；先做历史记录发现，再询问最关键的工程边界。

## 9. 检索与停止

路由完成后按 retrieval/RETRIEVAL-POLICY.md 执行最小检索；满足停止条件后不再扩展范围。
