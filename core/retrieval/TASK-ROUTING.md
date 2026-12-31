# TASK-ROUTING（唯一任务与角色路由入口）

> 本文件是复杂任务、边界不清任务和需要正式追踪任务的分类参考，按需加载，不属于默认启动集。它提供任务类型和工作流选择参考，不要求每个任务都创建 Route Result 或执行 Router 命令。
>
> 正文简体中文；机器标识保持英文。本文件不复制角色调查清单、工作流细节和 L0–L4 完整规则——它们各有独立权威来源。

## 1. 何时需要正式路由

1. 路由不是每个任务开始前的必做步骤。任务类型、目标和风险清晰时，Agent 可直接开始工作。
2. 只有任务边界不清、存在多个合理工作流、需要跨仓库/跨组件协调、需要正式 BUG / Feature 追踪，或用户要求给出结构化路由结果时，才读取本文件并进行正式路由。
3. 简单、局部、低风险任务走 Quick Change：不要求调用 Router，不生成 Route Result，不做广泛历史检索或知识治理。
4. 无法可靠分类时，先缩小范围或向用户提出一个关键问题；不得仅因 Router 未运行而阻断本可安全完成的简单任务。

### 1.1 统一 Runtime 路由入口

仅在正式路由确实有帮助时，从 Instance 的 `.pks/local-paths.yaml` 读取共享 Product Runtime 的 `product_root`，通过产品根目录的统一入口执行路由；不要为简单任务调用：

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

API Contract、Integration、Documentation 是条件 Overlay，不是主 Task Type。一个任务只有一个主工作流；组合角色不启动重复工作流或生成重复记录。此表用于需要正式分类的任务，不代表小型局部改动必须创建对应记录。

### 2.1 bug-workflow 执行入口与正式记录保障（统一 Runtime）

路由到 `bug-workflow` 后，优先通过静态注册的 Runtime 工具执行。先从 Instance 本机配置读取 `product_root`，再使用产品根目录的 `pks.py`；Runtime 将参数转交给原有工作流脚本，不复制业务逻辑：

| 步骤 | Runtime 调用入口 | 底层产品资产 |
|---|---|---|
| 分流准入（B-01/B-02） | `python <product_root>/pks.py runtime run bug intake --request <描述> ...` | `tools/workflows/bug_workflow.py intake` |
| 正式记录创建（B-03，含 ID 独占分配） | `python <product_root>/pks.py runtime run bug create --instance <Instance Path> ...` | `tools/workflows/bug_workflow.py create`、`tools/knowledge/next_id.py`、`templates/BUG-TEMPLATE.md` |
| 记录 Schema | 由原有 BUG Workflow / Checker 校验 | `schemas/bug.schema.json` |
| 证据 / 根因 / 状态机 / 条件知识处置 | `python <product_root>/pks.py runtime run bug <subcommand> --instance <Instance Path> ...` | 原 `tools/workflows/bug_workflow.py` 子命令 |
| ACTIVE-BUGS 投影 | `python <product_root>/pks.py runtime run bug index --instance <Instance Path>` | `tools/workflows/bug_workflow.py index`（`state/ACTIVE-BUGS.md` 只由索引生成器维护） |
| 完整性检查 | `python <product_root>/pks.py runtime run bug integrity --instance <Instance Path>`；必要时使用 `runtime run check` | `tools/workflows/bug_workflow.py integrity`、`tools/quality/pks_check.py` |

Runtime 不注入确认参数或改变 BUG 工作流的准入、状态转换、条件触发的知识处置和退出码语义。任何需要用户授权的操作仍由原有 BUG Workflow 门禁负责。
保障条款（路由完成不等于工作流完成）：

1. 需要正式追踪的缺陷（例如 P0/P1、反复出现、根因不明、多模块影响、需要跨会话跟踪或用户明确要求登记）必须执行 `bug-workflow`；此时确认是既有行为偏离且无可复用主记录后，必须创建正式 BUG 记录。范围明确、可直接复现、局部低风险且无需持续追踪的小修复可走 Quick Change，不强制创建 BUG 文件。
2. 已存在同一缺陷记录时更新原记录（`--similar-bug` / duplicate 处置），不新建重复记录。
3. 未确认疑点按 intake 分流处理，不创建正式记录。
4. 不得因用户未单独要求"创建文档"而跳过正式记录；正式工作记录不属于普通文档，普通文档创建限制不适用于它。
5. 记录创建或写入失败必须报告 `Blocked` 并保留现场；禁止在正式记录缺失时报告 bug-workflow 已完成。
6. Route Result 是临时计划不持久化；正式工作记录按本节创建，两者互不替代。

工作流资产缺失时按 `agent-system/CONTEXT-POLICY.md` §3.4 降级矩阵执行，不因规范文档缺失而进入只读模式中止正式记录创建。

### 2.2 quick-change 轻量执行边界

Quick Change 适用于范围明确、局部、低风险且无需独立追踪的任务，包括文案/样式调整、局部修正，以及验收明确的小型功能改动。是否属于 Quick Change 看实际影响，不只看用户使用“修改”还是“新增”等措辞。

满足以下条件时直接走轻量路径：

1. 目标位于一个明确的 Active Source Repository 和局部模块内，影响范围容易界定；
2. 不改变共享 API / Schema 契约、数据结构、权限/安全边界或外部系统行为，不涉及生产数据、部署发布和不可逆操作；
3. 需求和预期结果清楚，必要验证可以在局部范围内完成；
4. 不需要跨会话跟踪、跨组件协调或正式验收记录。

轻量路径只做必要工作：定位直接相关文件、实施最小修改、运行贴近变更的验证，并简要报告结果。不调用 Router CLI，不创建 Feature / BUG / Handoff / ADR / Integration / Candidate，不执行 Knowledge Closeout、全量 Checker、索引重建或广泛历史搜索。

**升级条件：** 发现跨仓库或跨组件影响、共享契约/数据结构/权限变化、生产或外部系统操作、根因不清或需要持续跟踪时，再转入相应正式工作流；复用已经完成的调查，不从头重做。删除操作仍始终遵守 CORE-RULES 的独立安全预检和授权要求。

用户明确要求建立正式追踪记录时，按真实任务类型创建对应记录。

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

1. 仅当用户明确提到之前/上次/继续/复发/类似问题，提供了历史 ID，或当前证据表明可能与已有记录重复时，才做有限的历史记录发现。新 BUG / 新 Feature 不因类型本身而必须扫描既有记录；不要求用户提供精确 ID 或文件名。
2. Feature：先检查 work/features/*/FEATURE.md 的 Frontmatter（ID、title、keywords、lifecycle_status、verification、api_ids）和必要标题；只有候选相关时再读取该目录的 TASKS.md，确认当前阶段、未完成 Task 和 Workstream。唯一且高相关的候选可作为续作目标；多个合理候选必须向用户确认；无候选时不得编造 ID。
3. BUG：检查 work/bugs/BUG-*.md 的 ID、title、status、feature_id、api_ids 及现象/根因摘要。复发或相同根因优先复用原 BUG（通过既有 --similar-bug / duplicate 机制关联）；仅主题相似但现象或根因不同，不得强行合并。多个候选必须确认。
4. API Contract：当任务涉及 API、端点、请求/响应字段、错误码、分页、兼容性或跨端对齐时，检查 work/api-contracts/ 中的 ID、标题、端点、Provider / Consumer 与状态；优先复用唯一 Owner。多个契约候选必须确认；不得创建重复契约。
5. 需要关联既有记录时，才将确认的 ID / 路径带入工作流命令；Feature 续作使用 --task-type continue-feature --existing-record-id FEAT-...。BUG 使用既有 --similar-bug 关联参数，不把 BUG ID 填入 Feature 字段。
6. archived / cancelled Feature、closed / wont_fix / duplicate BUG 和 deprecated Contract 只作为历史参考；不得因命中而自动重新激活、重开或改变状态。确需恢复时走现有状态机与确认门禁。
7. 候选不唯一、证据不足或记录结构不完整时，明确展示候选及状态并询问一个关键问题；不静默选择、不创建重复记录。无匹配时按当前任务真实意图进入新建或局部修改流程。

## 8. 角色不确定性

1. 角色证据优先级仍为用户显式指定、目标路径/模块/符号、任务工程意图、Profile Capability。
2. Capability 只证明项目具备某种能力，不证明本次任务使用该能力。多仓库同时存在 Frontend 与 Backend Capability 时，禁止把 Frontend 当默认角色，也禁止仅凭项目形态推断 Full-stack。
3. 请求缺少目标路径、模块、接口、页面或明确工程边界，且多个角色均可能时，Route Result 使用 role.primary: null、source: fallback、confidence: low，并说明需要补充的最小信息；不得伪装为 not_applicable。
4. 只有 Profile 明确只有一个可用工程角色时，才允许按单一 Capability 做 fallback，Route Result 的 confidence 为 medium。若存在多个可用角色且证据不足，按第 3 条输出 confidence: low。用户显式角色优先；目标路径冲突按既有 partial 规则报告。
5. 角色未决不抹掉任务类型对应的检索域（例如 bugs-incidents / feature-work）；只有 §7 所列历史线索存在时才先做有限历史发现，否则直接询问最关键的工程边界。

## 9. 检索与停止

路由完成后按 retrieval/RETRIEVAL-POLICY.md 执行最小检索；满足停止条件后不再扩展范围。
