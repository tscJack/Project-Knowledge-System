# KNOWLEDGE-LIFECYCLE（知识生命周期入口）

> 本文件是实例内知识生命周期行为的唯一入口，运行时规则以本文件与 knowledge 工具（`scripts/knowledge_check.py` 等）、`schemas/knowledge.schema.json` 为准；设计出处（功能设计 `PKS-FD-KNOW-001`，设计包 v0.6）仅作历史追溯，经 `docs/DESIGN-BASELINE.md` 定位，不构成运行时可定位文件。完整校验、演进和 Freshness 机制由 Batch 04 实现；本入口先行冻结核心门禁，防止各 Agent 自行发明知识流程。

## 1. 何时触发知识处置

1. 任务收尾（含 BUG Closeout、Feature Closeout）判断是否产生跨任务可复用知识。
2. 只有真实任务过程暴露出可复用事实、约束或方法时才处置；普通简单任务允许直接记录 `no new reusable knowledge`。
3. 生产 P0/P1、复杂或多根因问题、用户明确要求沉淀时必须给出处置结论。

## 2. 处置优先级

1. **直接回写优先：** 证据充分、适用范围明确、Canonical Owner 唯一且不引入新政策时，直接更新唯一 Canonical Owner（`knowledge/domains/<domain-id>/` 下对应文件），不建 Candidate。
2. **Candidate 准入（四项全部成立才创建）：** 主张清晰；跨任务复用价值明确；暂时不能进入 Canonical（如证据待补、Owner 待确认、需授权）；不是既有记录的重复副本。
3. **无新增知识：** 检查后没有可复用内容时明确记录，不强制生成。

## 3. 核心门禁

1. 先查现有 Canonical / BUG / Feature / ADR，确认不是重复内容，再决定创建。
2. Candidate 只有 `proposed` / `promoted` / `rejected` 三态；不加 `approved`、`validated`、`merged` 等状态。
3. 审批是一次授权事件；批准但尚未写入 Canonical 时 Candidate 保持 `proposed`。
4. Merge / Promote 只有在 Canonical 写入成功后才把 Candidate 置为 `promoted`，并记录目标路径与 commit。
5. Rejected Candidate 保留文件和理由，不删除、不移动。
6. Canonical Knowledge 的 `status`（active/deprecated/archived）、`verification`（verified/inferred/pending）与 Freshness 三轴分离；`verified` 必须有 Evidence、`verified_at`、`review_interval_days`、`review_after`。
7. 业务规则、权限/安全、数据治理、生产数据订正、架构强约束和外部 API 契约属敏感决策：写入或修改正式规则前必须取得对应 Owner 或用户批准。
8. 不把未验证推测、Agent 推断或会话摘要直接写入正式知识。

## 4. 文件与模板

- Canonical Knowledge：`knowledge/domains/<domain-id>/<KNOW-ID>-<slug>.md`，使用 `schemas/knowledge.schema.json` 与模板 `templates/KNOWLEDGE-TEMPLATE.md`。
- Candidate：`knowledge/candidates/<KC-ID>-<slug>.md`，使用 `templates/CANDIDATE-TEMPLATE.md`，不添加 YAML Frontmatter。
- ID 形状：`KNOW-<PROJECT-CODE>-###` / `KC-<PROJECT-CODE>-###`；只增不复用。
- 知识索引 `knowledge/INDEX.md` 只在首次写入 Canonical Knowledge 时创建，只索引 Canonical Owner。
