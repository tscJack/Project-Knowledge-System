# KNOWLEDGE-LIFECYCLE（知识生命周期入口）

> 本文件是实例内知识生命周期行为的唯一入口，运行时规则以本文件与 knowledge 工具（`scripts/knowledge_check.py` 等）、`schemas/knowledge.schema.json` 为准。本入口只声明核心门禁，防止各 Agent 自行发明知识流程。

## 1. 何时触发知识处置

1. 不要求每个任务或每次 BUG / Feature 收尾都运行 Knowledge Closeout。
2. 只有真实任务产生了值得跨任务复用的新事实、约束或方法时，才进入知识处置；日常小任务没有新增知识时直接结束，不需要生成 `no new reusable knowledge` 记录。
3. 生产 P0/P1、复杂或多根因问题、发现会影响后续工作的关键新约束，或用户明确要求沉淀时，才必须给出知识处置结论。

## 2. 处置优先级

1. **直接回写优先：** 证据充分、适用范围明确、Canonical Owner 唯一且不引入新政策时，直接更新唯一 Canonical Owner（`knowledge/domains/<domain-id>/` 下对应文件），不建 Candidate。
2. **Candidate 准入（四项全部成立才创建）：** 主张清晰；跨任务复用价值明确；暂时不能进入 Canonical（如证据待补、Owner 待确认、需授权）；不是既有记录的重复副本。
3. **无新增知识：** 检查后没有可复用内容时明确记录，不强制生成。

## 3. 知识使用与证据（Knowledge Activation）

检索命中或读取不等于激活。知识只有在实质改变当前方案、避免了重要重复调查、影响实现/验证结果，或其偏离揭示了需要维护的旧结论时，才值得在已有工作记录中留下简短引用。

1. **不记录日常使用过程：** 仅按现有约定完成常规工作、读取后未采用、或对结果没有实质影响的知识，不写 `applied` / `deviated` 日志。
2. **有持续复用价值时再记录：** 在已经存在的 BUG / Feature / Handoff 记录中写 KNOW-ID（或路径）和一句影响说明；不为记录知识使用而新建工作记录、Handoff 或报告。
3. **偏离不自动修改知识：** 当前证据与 Canonical 冲突且影响后续任务时，记录差异并按需进入 Evolution；单次不适用或小范围偏离不自动修改知识状态。证据不足时保留 `unknown`，不得为填满字段而推断；不得直接改写或废弃 Canonical 来迁就单次任务结论。
4. 使用证据不能替代知识本身验证，不能把 `inferred` / `pending` 变成 `verified`；知识的 `status`、`verification` 与 Freshness 三轴不因单次使用或偏离而改变。

## 4. 核心门禁

1. 先查现有 Canonical / BUG / Feature / ADR，确认不是重复内容，再决定创建。
2. Candidate 只有 `proposed` / `promoted` / `rejected` 三态；不加 `approved`、`validated`、`merged` 等状态。
3. 审批是一次授权事件；批准但尚未写入 Canonical 时 Candidate 保持 `proposed`。
4. Merge / Promote 只有在 Canonical 写入成功后才把 Candidate 置为 `promoted`，并记录目标路径与 commit。
5. Rejected Candidate 保留文件和理由，不删除、不移动。
6. Canonical Knowledge 的 `status`（active/deprecated/archived）、`verification`（verified/inferred/pending）与 Freshness 三轴分离；`verified` 必须有 Evidence、`verified_at`、`review_interval_days`、`review_after`。
7. 业务规则、权限/安全、数据治理、生产数据订正、架构强约束和外部 API 契约属敏感决策：写入或修改正式规则前必须取得对应 Owner 或用户批准。
8. 不把未验证推测、Agent 推断或会话摘要直接写入正式知识。

## 5. 文件与模板

- Canonical Knowledge：`knowledge/domains/<domain-id>/<KNOW-ID>-<slug>.md`，使用 `schemas/knowledge.schema.json` 与模板 `templates/KNOWLEDGE-TEMPLATE.md`。
- Candidate：`knowledge/candidates/<KC-ID>-<slug>.md`，使用 `templates/CANDIDATE-TEMPLATE.md`，不添加 YAML Frontmatter。
- ID 形状：`KNOW-<PROJECT-CODE>-###` / `KC-<PROJECT-CODE>-###`；只增不复用。
- `knowledge/INDEX.md` 是可选的人工导航，不要求创建或持续维护；有需要时可由项目自行保留。程序化知识发现以 `scripts/knowledge_check.py search` 和 Canonical 目录为准；索引缺失或过期不阻断任务，也不得要求 Agent 为更新索引而额外执行收尾操作。
- Canonical `keywords` 建议至少填写一个中文业务词与一个英文技术词（中英同文档命中，提升 `search` 召回）。
