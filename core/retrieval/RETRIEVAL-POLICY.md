# RETRIEVAL-POLICY（检索次序与停止规则）

> 本文件定义需要复用历史资料时的检索次序、精确定位要求和停止条件，按需加载，不属于默认启动集。路由入口见 `retrieval/TASK-ROUTING.md`；启动说明见 `agent-system/CONTEXT-POLICY.md`。

## 1. 检索次序

1. **当前请求：** 请求中已给出的精确 ID、路径、错误文本、方法/类、端点、表名——直接使用，不重复检索。
2. **工作记录：** 按精确 ID / 路径查 work/（BUG、Feature、API Contract、ADR、Integration）；先查 Canonical Owner，不查副本。没有精确 ID 时，对历史语义和既有行为相关任务执行有限发现：
   - **Feature**：检查 work/features/*/FEATURE.md Frontmatter 的 ID / title / keywords / lifecycle_status / verification / api_ids；只对高相关候选读取对应 TASKS.md，确认阶段、未完成 Task 与 Workstream。
   - **BUG**：检查 work/bugs/BUG-*.md 的 ID / title / status / feature_id / api_ids，并按需读取缺陷现象、根因摘要；复发优先核对是否为同一缺陷，不按主题相似度强行合并。
   - **API Contract**：涉及端点、字段、请求/响应、错误语义、分页或兼容性时，检查 work/api-contracts/ 的 ID / 标题 / Provider / Consumer / 状态及端点内容。
   - 先读有限元数据，再读少量候选正文；不得全量加载所有工作记录，不创建新索引，不以文件名 slug 作为唯一匹配依据。
   - 唯一高相关候选才可关联；多个候选需用户确认；无匹配才按当前需求新建或局部修改。归档/关闭/弃用记录只作历史参考，不自动重新激活。
   - 续作 Feature 时将确认的 ID 传入 route_task.py --task-type continue-feature --existing-record-id FEAT-...；复发 BUG 使用 bug_workflow.py intake --similar-bug BUG-... 既有机制；不得把 BUG ID 当作 Feature ID。
3. **项目知识：** 按 Route Result `required_domains` 与任务关键词发现 Canonical Knowledge：
   a. **主路径（PKS 产品仓库可访问时）**：在产品仓库根目录执行 `python pks.py runtime run knowledge search --instance <Project PKS Instance 路径> --keyword <关键词1> --keyword <关键词2>`；`--keyword` 可重复传入，旧的单次调用方式保持兼容。检索对全角/半角、英文大小写和常见标点做规范化；按标题/关键词完整匹配、包含匹配及受阈值约束的中文连续二元组覆盖匹配计算确定性相关性分数，并输出命中原因与稳定排序。中文近似匹配仅表示词面重叠，不代表语义理解；不得据此推断同义词。`tools/knowledge/knowledge_check.py` 属于产品仓库内部工具，不在实例内；优先通过产品仓库根目录的统一入口 `python pks.py runtime run knowledge ...` 调用，并以同时存在 `pks.py` 与 `product-manifest.json` 判定产品仓库，且只能使用当前工作区已打开、已授权挂载或会话中明确提供的位置——不猜测路径、不扫描磁盘或用户 Home 目录、不在实例配置中写入未确认的绝对路径、不要求用户临时复制脚本；无法可靠定位产品仓库时直接进入降级路径。多关键词可一次传入并合并排序结果；同一 Canonical 只输出一次；
   b. **降级路径（产品仓库不可访问或无法可靠定位时）**：按 `agent-system/CONTEXT-POLICY.md` §4 降级——按任务路由确定 Knowledge Domain，在实例 `knowledge/domains/<domain>/` 下按文件名、KNOW-ID 与 Frontmatter（title / keywords）有限匹配，仅读取命中知识的必要章节，不做全量正文读取；出现跨 Domain 线索时可扩展到必要 Domain；`knowledge/INDEX.md`（若存在）可作补充导航，但不是唯一检索入口。**工具不可用 ≠ 0 hits**：只有主路径正常执行并返回 0 hits 才能判定"无命中"；工具不可用时必须走降级路径继续检索，降级仍无命中或降级也不可用时，显式报告"检索受限"，不伪装为已完成全面知识搜索；
   c. 只读取命中 Canonical 的相关章节（Summary / 适用段 / Caveats）；`knowledge/candidates/` 不在默认检索范围（仅明确 Candidate ID、续接关联记录或审查 Candidate 时读取）。
   d. 搜索结果仅是候选导航，不等于知识可采用。读取候选时先快速确认适用范围与可信状态；`deprecated` / `archived` 只作历史参考，`inferred` / `pending` 只作线索。仅当知识会实质影响当前方案或执行时，才进一步核对来源和时效。搜索器只输出元数据和匹配原因，不自动读取整篇正文、不修改知识、不提升可信度。单条 Frontmatter 缺失、YAML 损坏或文件不可读时应告警并跳过该记录，继续检索其他记录；告警不等于 0 hits。
4. **项目档案：** `project/PROFILE.yaml` 中与任务相关的仓库、组件、Capability、命令条目。
5. **源码与配置：** 按 Profile 声明的仓库路径做精确文件/符号定位；引用给出 `repository_id + 相对路径 + 符号/行`。

### 1.1 知识检索的触发与豁免

需要检索的信号包括：用户明确要求沿用既有做法或调查结论；提及历史 BUG / Feature / API / Knowledge ID；任务属于重复故障、复杂根因调查或跨会话续作；当前源码/测试线索显示已有知识可能避免重复调查；任务涉及高风险业务规则且需要核对已确认约束。

**不得仅因为 Task Type 是 BUG、Feature、Refactoring 或 Research，就自动搜索整个知识库。** 新建记录前只在重复或续作可能性真实存在时检查相关目录；简单局部任务默认不检索。一次精准检索无相关结果且没有新线索时停止，不为了证明“没有知识”扩大范围。

工具不可用时，只有确实需要历史知识才能安全继续的任务才走有限降级查找；其他任务直接基于当前证据完成，不虚报“已完成全面检索”。无历史或知识线索的简单任务可跳过检索；不得因任务属于 BUG、Feature、Refactoring 或 Research 就默认全库扫描。

### 1.2 知识命中后的处理

知识命中后先做三个快速判断，不要求逐项填写检查表；以下内容是必要判断，不是每条命中都要输出的审计报告：

1. **适用范围：** 知识的仓库、组件、模块和 Caveats 是否覆盖当前任务；不适用时忽略，不扩展检索。
2. **当前可信度：** 只有 `status: active` 且 `verification: verified` 的知识可作为既定约束；`deprecated` / `archived` 只作历史参考，`inferred` / `pending` 仅作线索，必须由当前证据核实。
3. **时效与来源：** 只有当知识会实质影响方案或修改时，才核对 `review_after`、来源锚点和必要的当前证据；过期、来源已变化或存在冲突时先回源验证。

### 偏离规则

当前事实与知识不一致时，以可核实的当前证据为准；证据不足时保留 `unknown`，不推断填充。不要为迁就单次任务直接改写或废弃 Canonical Knowledge。只有差异会影响后续任务或揭示知识失效时，才记录差异并进入 `knowledge_evolve.py` 的修订流程；单次不适用或小范围偏离不自动改变知识状态。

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
5. 知识检索停止：主路径正常执行且 0 hits，或降级路径（§1.b）在其 Domain 范围内确认无命中且无可扩展线索，或已找到并核实当前任务所需的相关知识。无需为每条命中强制填写“采用 / 偏离 / 不适用”结论。降级检索受限时，只有该信息对任务完成有实质影响时才向用户说明检索限制；不得虚报全面检索。

停止后进入执行；执行中新证据触发 `TASK-ROUTING.md` §6 的动态重路由，才允许扩大范围。

## 4. 冲突与缺失处理

1. 同一事实出现两个权威来源时，报告冲突并暂停写入，不静默选择一边。
2. 检索无结果时区分“确无”与“未查”：只有按本文件次序查过对应 Canonical Path 才能说“确无”。
3. Profile 未声明且源码未确认的事实一律标记 `unknown`，不写入记录正文当作事实。
