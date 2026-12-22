# PKS-PROFILE-IMPACT-CHECK-001-REPORT

> 任务：Project Profile 影响检查与渐进式维护机制（PKS Product Rule Enhancement）
> 执行日期：2026-12-22 · 产品仓库：`D:\Lihaoming\PROJECTS\BJRAEE\PKS\pks-product`（remote 已核对为 `https://github.com/tscJack/Project-Knowledge-System.git`，HEAD `aa95f66`，main 分支）

---

## 1. 现有 Profile 结构审计结果

**Passed。** `schemas/project-profile.schema.json`（v1）覆盖 `project`（id/name/purpose/shape/lifecycle）、`topology.repositories[].responsibility`、`technology.languages/frameworks`（`technologyEntry`：name + scope + version fact）、`capabilities`、`commands`、`constraints`、`unknowns`、`meta.created_at/updated_at`。Fact 统一为 `{value, status, evidence}`，Status 枚举 `observed / user_confirmed / inferred / verified / pending / unknown`（capability 另有 `not_applicable`）；Evidence kind 枚举 9 类（含 `user_confirmation`）；`verified` 强制 `verified_at` + 非空 evidence；Unknown 支持 `open/resolved/deferred` + `resolved_by/resolved_at`。本次未扩展任何字段。

## 2. 现有 B1 更新机制分析

**Passed。** `scripts/b1_profile.py` 的 `merge_profile()`（B1-08.6/7）语义：只填充缺失字段、冲突保留旧值并记录 skipped、`topology.repositories` 按 id 只增不改不删、branch 按当前 Git 检出观测值更新、合并后刷新 `meta.updated_at`。结论确认：日常收尾的 Profile Impact Check ≠ 重新执行 B1；B1 是初始化/增量合并入口，收尾检查只做字段级局部更新。

## 3. 现有 Feature / BUG Closeout 入口

**Passed。** 存在公共收尾入口：

- 规则层：`core/agent-system/CORE-RULES.md` 为固定启动集公共规则；`agent-system/KNOWLEDGE-LIFECYCLE.md` §1 已声明"任务收尾（含 BUG Closeout、Feature Closeout）"。
- 执行层：`scripts/feature_workflow.py closeout`（F-10）与 `scripts/bug_workflow.py closeout`（B-11），两者复用 `knowledge_closeout.decide()`。

因此选择：规则落在 CORE-RULES.md 新增 §7；两个现有 closeout 命令各追加一行输出提醒。未新建工作流、脚本或命令。

## 4. Profile Impact Check 最终规则

新增 `core/agent-system/CORE-RULES.md` §7（收尾 Profile Impact Check），要点：

- **触发时机**：Feature / BUG 收尾（Knowledge Closeout 之后）执行一次轻量检查；Quick Change 不强制走完整流程，但实际改变项目级事实时仍更新受影响字段。
- **No Impact**（普通任务最常见）：不修改 PROFILE.yaml、不更新 `meta.updated_at`、不创建记录、不重跑 B1。
- **Impact Detected**：只更新受影响字段并保留其余；Evidence 按 Schema 补齐；Status 按证据设置（用户确认才 `user_confirmed`、真实观察才 `observed`、不足保持 `unknown`）；关闭已解决 Unknown；刷新 `meta.updated_at`；Schema/Checker 验证；禁止整文件重建。
- **Uncertain**：保留原值与状态，不静默覆盖 `user_confirmed`，必要时更新 Unknown 并报告。
- **触发矩阵**：仓库增减/职责变化、shape 演进、语言/框架、Build/Test/Lint 命令长期变化、项目级能力、全局约束、用户确认用途/生命周期、原有事实被证实错误；临时分支不更新；普通页面/组件/CRUD/临时脚本不更新；功能新增 ≠ Capability 变化。
- **边界**：不为 Profile 修改创建 Candidate/Feature/BUG；Profile 不是开发日志，不替代 Canonical Knowledge。

## 5. 修改的权威 Core 文件

| 文件 | 变更 |
|---|---|
| `core/agent-system/CORE-RULES.md` | 新增 §7「收尾 Profile Impact Check」（约 20 行） |
| `scripts/feature_workflow.py` | `cmd_closeout`（F-10）输出末尾追加 1 行 Profile Impact Check 提醒 |
| `scripts/bug_workflow.py` | `cmd_closeout`（B-11）输出末尾追加 1 行 Profile Impact Check 提醒 |

## 6. Managed 模板同步结果

**Passed。** `templates/instance/agent-system/CORE-RULES.md` 已从 Core 权威源整文件同步（diff 确认一致）。脚本不属于模板映射（B09 起不进入实例安装映射）。

## 7. 当前 BJRAEE AMS Instance 同步结果

**Passed（保留既有差异）。** `D:\Lihaoming\PROJECTS\BJRAEE\agent-workspace\project-pks\agent-system\CORE-RULES.md` 已增量添加 §7。该实例副本第 5 行存在一处修改前既有的差异（多一句"设计来源经 `docs/DESIGN-BASELINE.md` 追溯"说明），按 Managed 升级安全规则未静默覆盖，予以保留并在此报告；除该行外与 Core 权威源一致。`project/PROFILE.yaml` 未修改（`meta.updated_at` 仍为 `2026-12-21`）。

## 8. 最近前端 Feature 回顾结论

**Passed（No Impact）。** 回顾 `FEAT-BJRAEEAMS-001-asset-map-cockpit-edit`（地图资产详情页新增台账一致的编辑功能）：修改 2 个 Vue 文件（`AssetCockpitTian.vue`、`AssetMapTian2.vue`），全部复用既有接口（`asset/getAssetDetail`、暂存/提交接口），无新增框架、无仓库变化、无命令变化。按 §6.1 触发矩阵判定：**No Impact，PROFILE.yaml 保持不变**。结论与本次新规则一致——普通 Vue/Quasar 功能修改不触发 Profile 更新。

## 9. Test A–F 实际执行结果（隔离实例）

隔离实例：`%TEMP%\pks-impact-test\workspace`（最小假仓库 backend/frontend/mobile + 真实实例结构副本），未污染真实 PROFILE.yaml。

| 测试 | 场景 | 结果 | 关键验证 |
|---|---|---|---|
| Test A | 普通前端 Feature（改一个 Vue 组件） | **Passed** | PROFILE.yaml SHA256 前后一致（`24306acd…`），不创建记录，Schema 通过 |
| Test B | frontend/package.json 新增 echarts 长期框架 | **Passed** | 仅 `technology.frameworks` +1 条（observed + `package_configuration` evidence，locator `dependencies.echarts`）与 `meta.updated_at` 变化；字段级 diff 证明其余字段不变 |
| Test C | 新增 mobile 源码仓库映射 | **Passed** | `topology.repositories` 追加 mobile（responsibility 保持 unknown），`project.shape` 判定仍为 multi-repo，未重建 Profile |
| Test D | 用户确认项目用途 | **Passed** | `project.purpose` 置为用户值 + `user_confirmed` + `kind: user_confirmation` evidence；UNKNOWN-001 → `resolved / resolved_by: user / resolved_at` |
| Test E | Agent 推测 pinia 但无证据 | **Passed** | 不覆盖现有 Profile，无字段写入，SHA256 不变 |
| Test F | user_confirmed 与源码线索冲突 | **Passed** | 不静默覆盖，保留原值，输出冲突报告（confirmed vs observed）等待用户裁决，Profile 不修改 |

## 10. Schema 和 Checker 验证结果

| 检查 | 结果 |
|---|---|
| `validate_instance.py --instance <隔离实例>`（含 project-profile.schema.json） | **Passed**（每步 4/4 通过） |
| `python scripts/pks_check.py product` | **Passed**（通过=15 失败=0） |
| `python scripts/pks_check.py all --instance "<隔离实例>"` | **Passed**（通过=23 失败=0 跳过=2[无 BUG/Integration 记录，按需创建]） |
| Core/Template 同步检查（diff） | **Passed**（core == templates/instance） |
| 真实实例 `validate_instance.py` | **Passed**（4/4，PROFILE.yaml 未动） |

## 11. 是否增加 Token 和日常操作成本

**最小化。** 固定启动集（CORE-RULES.md）净增约 20 行规则文本（约 1.2KB），为唯一持续成本；closeout 输出净增 1 行提示；无影响时收尾不产生任何额外读取、记录或写入。不要求读取 PROFILE.yaml 全文以外的新文档（且仅在检查不确定时才需要读取）。

## 12. 是否引入新的脚本、Schema、状态或工作流

**全部为否。** 未新增 Python 脚本（仅修改 2 个现有 closeout 命令输出）、未新增 Schema 字段或状态枚举、未新建 Profile Lifecycle / Manager / CLI 命令 / 独立工作流。规则承载于现有 CORE-RULES.md，检查动作由 Agent 在现有收尾步骤中执行。

## 13. Git 状态

产品仓库 main 分支 @ `aa95f66`，本次修改 4 个文件（未提交，遵守禁止擅自提交/推送/打 Tag）：

```
 M core/agent-system/CORE-RULES.md
 M scripts/bug_workflow.py
 M scripts/feature_workflow.py
 M templates/instance/agent-system/CORE-RULES.md
```

另有 11 个先前任务遗留的未跟踪 `PKS-*-REPORT.md`（未触碰）。`git diff --check` 通过（无空白错误）。BJRAEE AMS workspace 与 Backend/Frontend 业务源码零修改。

## 14. 遗留问题

1. **既有测试失败（非本次引入）**：`tests/cli/test_pks_paths_v4.py` 的 `test_instance_follows_workspace_change`、`test_explicit_workspace_overrides` 失败，根因是 Windows 8.3 短路径（`ADMINI~1`）与 `Path.resolve()` 长路径（`Administrator`）不一致，属环境相关既有缺陷，与本次修改无交集（本次未触碰 `pks_paths` / init 链路）。建议后续单独修复（如统一 `Path(...).resolve(strict=False)` 口径或比较前规范化短路径）。
2. **实例副本既有差异**：BJRAEE AMS Instance 的 `agent-system/CORE-RULES.md` 第 5 行比 Core 多一句设计基线追溯说明（修改前已存在）。已保留；如需对齐，由用户确认后在下一次 Managed 升级中处理。
3. 其余测试目录（bootstrap / bug / checker / feature / knowledge / routing / workflow-sync）全量通过。

## 结论

最终成功标准达成：普通 Feature（Test A、FEAT-BJRAEEAMS-001 回顾）不会无意义修改 PROFILE.yaml；真实项目级事实变化（Test B/C/D）能局部、有证据、Status 正确地更新；不确定与冲突（Test E/F）不会被擅自写成确定事实。
