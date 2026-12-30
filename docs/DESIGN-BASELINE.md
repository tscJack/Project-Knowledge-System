# 设计基线（Design Baseline）

> 本文件面向 PKS 产品维护者，用于历史设计追溯，不是普通开发者日常使用 PKS 的必读资料；日常接入与使用请阅读 [`USER-GUIDE-zh-CN.md`](USER-GUIDE-zh-CN.md)。

本产品的权威设计基线是 **`PKS-Product-Design-Package-v0.6`**（Batch 00 修订输出，已冻结）。设计基线独立于产品仓库维护，不作为产品发行内容；其位置与追溯方式如下：

## 设计基线包含

- `00-product/` — PRD、产品决策、语言政策、开源路线；
- `01-baseline/` — 跨领域实施基线、唯一物理路径映射（CANONICAL-PATH-MAP）、最小支持记录契约；
- `01-functional-design/` — 六份功能设计（Bootstrap / Profile / Role Routing / Knowledge / BUG / Feature）；
- `02-schemas-and-examples/` — 设计期机器契约快照；
- `03-*-evaluation/` — 行为验收用例；
- `04-source-basis/` — tag1216 机制来源映射（仅机制，不含业务知识）。

## 位置与追溯

- 设计基线当前存放在 PKS 实施工作区的 `design-reference/product-design/PKS-Product-Design-Package-v0.6/`（实施工作区结构见其 `WORKSPACE-README.md`）；
- 实施批次（B00–B08）的实施报告、验收记录存放在实施工作区 `implementation/reports/`；
- 文件级追溯：`implementation/reports/B00-DESIGN-FILE-INVENTORY.md` 记录设计包 v0.6 全部 57 个文件的 SHA-256。

## 与产品发行资产的关系

- **发行资产的唯一权威**：本仓库根 `schemas/`、`templates/`、`roles/`、`core/`、`tests/`（见根 `product-manifest.json` 与 `MANAGED-FILES.md`）；
- **设计基线**：`PKS-Product-Design-Package-v0.6` 是 Batch 00 冻结的历史设计快照（含独立 `VALIDATION-REPORT.md`），只用于追溯，不构成后续实现的永久约束。当前产品发行资产以本仓库为准；日常优化无需回写或升级外部设计包，只有重要产品方向决策确有追溯价值时才补充简短决策记录；
- 两者内容在 v0.1.0 时点一致（由 B01 校验脚本确认 hash 一致）；
- 本仓库不包含实施报告、验收日志或设计过程附件。
