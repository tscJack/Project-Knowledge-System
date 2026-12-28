# RETRIEVAL-POLICY（检索次序与停止规则）

> 本文件定义任务上下文的检索次序、精确定位要求和停止条件。正文简体中文；机器标识保持英文。路由入口见 `retrieval/TASK-ROUTING.md`；启动集见 `agent-system/CONTEXT-POLICY.md`。

## 1. 检索次序

1. **当前请求：** 请求中已给出的精确 ID、路径、错误文本、方法/类、端点、表名——直接使用，不重复检索。
2. **工作记录：** 按精确 ID / 路径查 work/（BUG、Feature、API Contract、ADR、Integration）；先查 Canonical Owner，不查副本。没有精确 ID 时，对历史语义和既有行为相关任务执行有限发现：
   - **Feature**：检查 work/features/*/FEATURE.md Frontmatter 的 ID / title / keywords / lifecycle_status / verification / api_ids；只对高相关候选读取对应 TASKS.md，确认阶段、未完成 Task 与 Workstream。
   - **BUG**：检查 work/bugs/BUG-*.md 的 ID / title / status / feature_id / api_ids，并按需读取缺陷现象、根因摘要；复发优先核对是否为同一缺陷，不按主题相似度强行合并。
   - **API Contract**：涉及端点、字段、请求/响应、错误语义、分页或兼容性时，检查 work/api-contracts/ 的 ID / 标题 / Provider / Consumer / 状态及端点内容。
   - 先读有限元数据，再读少量候选正文；不得全量加载所有工作记录，不创建新索引，不以文件名 slug 作为唯一匹配依据。
   - 唯一高相关候选才可关联；多个候选需用户确认；无匹配才按当前需求新建或局部修改。归档/关闭/弃用记录只作历史参考，不自动重新激活。
   - 续作 Feature 时将确认的 ID 传入 route_task.py --task-type continue-feature --existing-record-id FEAT-...；复发 BUG 使用 bug_workflow.py intake --similar-bug BUG-... 既有机制；不得把 BUG ID 当作 Feature ID。
   - **Feature**：检查 work/features/*/FEATURE.md Frontmatter 的 ID / title / keywords / lifecycle_status / verification / api_ids；只对高相关候选读取对应 TASKS.md，确认阶段、未完成 Task 与 Workstream。
   - **BUG**：检查 work/bugs/BUG-*.md 的 ID / title / status / feature_id / api_ids，并按需读取缺陷现象、根因摘要；复发优先核对是否为同一缺陷，不按主题相似度强行合并。
   - **API Contract**：涉及端点、字段、请求/响应、错误语义、分页或兼容性时，检查 work/api-contracts/ 的 ID / 标题 / Provider / Consumer / 状态及端点内容。
   - 先读有限元数据，再读少量候选正文；不得全量加载所有工作记录，不创建新索引，不以文件名 slug 作为唯一匹配依据。
   - 唯一高相关候选才可关联；多个候选需用户确认；无匹配才按当前需求新建或局部修改。归档/关闭/弃用记录只作历史参考，不自动重新激活。
   - 续作 Feature 时将确认的 ID 传入 route_task.py --task-type continue-feature --existing-record-id FEAT-...；复发 BUG 使用 bug_workflow.py intake --similar-bug BUG-... 既有机制；不得把 BUG ID 当作 Feature ID。
3. **项目知识：** 按 Route Result `required_domains` 与任务关键词发现 Canonical Knowledge：
   a. **主路径（PKS 产品仓库可访问时）**：在产品仓库根目录执行 `python scripts/knowledge_check.py search --instance <Project PKS Instance 路径> --keyword <关键词1> --keyword <关键词2>`；`--keyword` 可重复传入，旧的单次调用方式保持兼容。检索对全角/半角、英文大小写和常见标点做规范化；按标题/关键词完整匹配、包含匹配及受阈值约束的中文连续二元组覆盖匹配计算确定性相关性分数，并输出命中原因与稳定排序。中文近似匹配仅表示词面重叠，不代表语义理解；不得据此推断同义词。`scripts/knowledge_check.py` 属于产品仓库、不在实例内；产品仓库以同时存在 `scripts/knowledge_check.py` 与 `product-manifest.json` 判定，且只能使用当前工作区已打开、已授权挂载或会话中明确提供的位置——不猜测路径、不扫描磁盘或用户 Home 目录、不在实例配置中写入未确认的绝对路径、不要求用户临时复制脚本；无法可靠定位产品仓库时直接进入降级路径。多关键词可一次传入并合并排序结果；同一 Canonical 只输出一次；
   b. **降级路径（产品仓库不可访问或无法可靠定位时）**：按 `agent-system/CONTEXT-POLICY.md` §3.4 降级——按任务路由确定 Knowledge Domain，在实例 `knowledge/domains/<domain>/` 下按文件名、KNOW-ID 与 Frontmatter（title / keywords）有限匹配，仅读取命中知识的必要章节，不做全量正文读取；出现跨 Domain 线索时可扩展到必要 Domain；`knowledge/INDEX.md`（若存在）可作补充导航，但不是唯一检索入口。**工具不可用 ≠ 0 hits**：只有主路径正常执行并返回 0 hits 才能判定"无命中"；工具不可用时必须走降级路径继续检索，降级仍无命中或降级也不可用时，显式报告"检索受限"，不伪装为已完成全面知识搜索；
   c. 只读取命中 Canonical 的相关章节（Summary / 适用段 / Caveats）；`knowledge/candidates/` 不在默认检索范围（仅明确 Candidate ID、续接关联记录或审查 Candidate 时读取）。
4. **项目档案：** `project/PROFILE.yaml` 中与任务相关的仓库、组件、Capability、命令条目。
5. **源码与配置：** 按 Profile 声明的仓库路径做精确文件/符号定位；引用给出 `repository_id + 相对路径 + 符号/行`。

   d. 搜索结果仅是候选导航，不等于知识可采用。结果应先检查 `status`、`verification`、`review_after` 与 `scope`；`deprecated` / `archived` 只作历史参考，`inferred` / `pending` 只作线索，过期或日期异常的知识必须回源复核。搜索器只输出元数据和匹配原因，不自动读取整篇正文、不修改知识、不提升可信度。单条 Frontmatter 缺失、YAML 损坏或文件不可读时应告警并跳过该记录，继续检索其他记录；告警不等于 0 hits。

### 1.1 知识检索的触发与豁免

1. 需要检索：`bug-incident`、`new-feature`、`continue-feature`、`refactoring`、`research-decision`，以及涉及既有约定或历史结论的 `test-verification` 与 `build-deploy`。
2. 可跳过检索：纯咨询且无产出的任务；源码事实已完全明确、无既有结论可复用的局部 `quick-change`。不因体现 PKS 能力而检索；Route Result 未给出知识域且任务无历史结论诉求时，直接进入本节第 4–5 步。
3. 重新检索仅在动态重路由（`TASK-ROUTING.md` §6）或已采用知识被新证据证伪时发生，不做无边界反复搜索。

### 1.2 知识命中后的处理

检索命中不代表知识适用；读取不代表激活。命中后按以下顺序处理：

1. 适用性判断（最小六项，缺一不可）：
   - **Scope**：`scope` 的 `repository_ids` / `component_ids` / `modules` 是否覆盖当前任务目标；
   - **Status**：`status: active` 才可作为约束依据；`deprecated` / `archived` 只作历史参考，不作依据；
   - **Verification**：`verified` 可作为约束依据；`inferred` / `pending` 只作线索，结论必须另行核实；
   - **Freshness**：`review_after` 已过期，或 `knowledge_check.py canonical --check-anchor` 报告来源源码已变化时，先核实当前源码再采用；
   - **Caveats**：正文 Caveats 与 `scope` 边界之外的场景不适用；
   - **Evidence**：`source` 指向的事实与当前源码是否一致（必要时抽查）。
2. "知识本身可信"与"知识适用于本任务"是两个独立判断：`verified` 不等于对当前任务无条件适用，不得因 `verified` 跳过 Scope / Caveats 核查。
3. 判断结论三选一：**采用**（按 4 应用，并按 `agent-system/KNOWLEDGE-LIFECYCLE.md` 留一行使用证据）/ **偏离**（按 5 处理）/ **不适用**（继续本节后续检索次序，不留记录）。
4. 采用后的应用方式（自然融入任务，不建独立计划或报告）：
   - 将知识作为方案约束：实现遵循已确认的机制与约定，不在无新证据时另起炉灶；
   - 规避已知错误路径：根因分析时对照"已排除假设"，不重复已证伪的排查方向；
   - 复用历史调查成果：直接引用知识中的结论与证据锚点，不重复调查；
   - 补充针对性验证：知识覆盖的场景在回归 / 验收中显式覆盖；
   - 影响范围识别：按 `scope` 检查知识关联模块是否受本次改动影响。
5. 偏离规则：
   - 优先用当前源码、测试、运行结果或用户明确决策等更强证据核实冲突；证据无法判定时保留 `unknown`，不静默选择任一知识当作事实；
   - 偏离必须留一行证据（KNOW-ID + 当前证据 + 理由），不静默忽略；
   - 偏离不自动修改或废弃 Canonical Knowledge，其 `status` / `verification` / Freshness 不因单次偏离改变；
   - 确认知识本身需要修订时，进入既有 Knowledge Evolution（`scripts/knowledge_evolve.py`：correct / supersede / deprecate），按其证据与授权门禁执行；
   - 多条知识冲突时按本文件 §4.1 报告冲突并暂停写入，交 Owner 裁决。

## 2. 精确定位要求

1. 优先 ID / 路径 / 符号 / 唯一错误字符串；禁止默认全量读取目录或批量加载所有记录。
2. 大文件只读相关章节；一次检索读取的文件数量与任务规模成比例。
3. `knowledge/candidates/` 只在明确 Candidate ID、续接关联记录或审查 Candidate 时读取。
4. `state/ACTIVE-*.md` 只作为入口投影；确认状态必须回读权威记录。

## 3. 停止规则

满足以下任一条件即停止检索，不再扩展：

1. 必要证据齐备：能回答“改动什么文件、依据什么约束、如何验证结果”。
2. 复用明确：既有 BUG / Feature / Canonical Knowledge 已覆盖当前问题的根因与处理方式。
3. 边界确认：已确认该范围内不存在相关记录（对应目录为空或 ID 无命中），并记录“已查无”。
4. 达到任务声明的检索范围上限（Route Result `stop_when` 条件成立）。
5. 知识检索停止：主路径正常执行且 0 hits，或降级路径（§1.3.b）在其 Domain 范围内确认无命中且无可扩展线索，或命中知识已完成适用性判断（采用 / 偏离 / 不适用三者必有其一），不再扩展检索。降级检索受限时必须显式报告受限情况，不得视为已完成全面检索。

停止后进入执行；执行中新证据触发 `TASK-ROUTING.md` §6 的动态重路由，才允许扩大范围。

## 4. 冲突与缺失处理

1. 同一事实出现两个权威来源时，报告冲突并暂停写入，不静默选择一边。
2. 检索无结果时区分“确无”与“未查”：只有按本文件次序查过对应 Canonical Path 才能说“确无”。
3. Profile 未声明且源码未确认的事实一律标记 `unknown`，不写入记录正文当作事实。
