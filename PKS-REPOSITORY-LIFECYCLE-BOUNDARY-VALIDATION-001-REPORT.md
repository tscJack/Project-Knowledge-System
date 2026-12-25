# PKS-REPOSITORY-LIFECYCLE-BOUNDARY-VALIDATION-001 验证报告

## 1. 执行基线

| 项目 | 结果 |
|---|---|
| 当前 Branch | `main` |
| 当前 HEAD SHA | `55e377564b071da480ccdd56f99edd3d97086e77` |
| 报告基线 SHA | `55e377564b071da480ccdd56f99edd3d97086e77`（可访问，`git cat-file -t` 为 commit） |
| 执行前工作区状态 | HEAD 未变化；工作区包含上一轮 Repository Lifecycle 实现未提交改动（18 个修改文件 + 2 个未跟踪文件）；暂存区为空（`git diff --cached --stat` 无输出） |
| 执行方式 | 基线验证使用独立临时副本（`git clone --no-hardlinks`，检出 55e3775，含 `.git`）；当前验证使用工作区；未执行 reset / clean / 切换分支；未 Commit / Push |

本次实际修改文件（相对执行前工作区新增的修正）：

- `pks.py`
- `scripts/pks_paths.py`
- `scripts/b1_profile.py`
- `scripts/b2_first_task.py`
- `schemas/project-profile.schema.json`
- `core/agent-system/CORE-RULES.md`、`templates/instance/agent-system/CORE-RULES.md`
- `docs/CLI-REFERENCE-zh-CN.md`、`docs/USER-GUIDE-zh-CN.md`
- `product-manifest.json`
- `tests/repository/test_lifecycle_boundary.py`（新增）

## 2. 四项验证结果

| 编号 | 验证内容 | 结果 | 主要证据 | 是否修改代码 |
|---|---|---|---|---|
| A | CLI 短路径失败归因 | Passed | 基线副本与当前版本完整 CLI 套件均为 264 tests / 2 Failed，失败用例与断言完全相同 | 否 |
| B | Profile 消费者生命周期过滤 | Passed | 全量消费者审计；Route / B2 / Inspect / B1 摘要边界测试通过 | 是 |
| C | Restore 后陈旧事实风险 | Passed | 独立 Fixture 复现问题并修复；C1–C3 场景测试通过 | 是 |
| D | Remove 未归属工作提示 | Passed | Dry-run 全量展示、未确认 Blocked、确认后执行且记录不变测试通过 | 是 |

### 2.1 任务 A：CLI 两项失败归因

**基线版本测试（独立临时 Git Clone，HEAD 55e3775）：**

```text
python -m unittest discover -s tests/cli
Ran 264 tests in 451.565s
FAILED (failures=2)
FAIL: test_explicit_workspace_overrides (test_pks_paths_v4.TestWorkspaceDefault)
FAIL: test_instance_follows_workspace_change (test_pks_paths_v4.TestInstanceDefault)
```

**当前版本测试：**

```text
python -m unittest discover -s tests/cli
Ran 264 tests in 450.139s
FAILED (failures=2)
FAIL: test_explicit_workspace_overrides (test_pks_paths_v4.TestWorkspaceDefault)
FAIL: test_instance_follows_workspace_change (test_pks_paths_v4.TestInstanceDefault)
```

**根因：**

- 当前环境 `TEMP=C:\Users\ADMINI~1\AppData\Local\Temp`；`fsutil 8dot3name query C:` 显示 C: 卷已启用 8.3 短名称（卷状态 0，注册表状态 2）。
- `tests/cli/test_pks_paths_v4.py` 使用 `tempfile.mkdtemp()` 得到含 `ADMINI~1` 的短路径；`pks.py wizard_default_paths()` 使用 `os.path.abspath()` 保留短路径，测试断言使用 `Path.resolve()` 展开为 `C:\Users\Administrator\...` 长路径，导致字符串比较失败。
- 两版本失败路径与断言完全一致；失败用例不经过 `scripts/pks_paths.py`。
- `scripts/pks_paths.py` 相对 55e3775 的差异仅新增 Repository Lifecycle 辅助函数、`resolve_repo_path` 的 retired 拦截与 `_resolve_entry_path` 抽取；`resolve_workspace_root`、`_resolve_against`、`_normalize` 未修改；`pks.py` 的 `wizard_default_paths` 区域未修改。
- 结论：**既有环境兼容性问题，不是本次改动引入的回归**；按规则不修改路径代码，不降低测试断言。
- Linux 验证：CI 配置为 `ubuntu-latest` + Python 3.11；本机 WSL 被安全策略阻止、Docker 未安装，Ubuntu 测试 **Not Run**。

### 2.2 任务 B：Profile 生命周期过滤消费者审计

| 文件与函数 | 数据来源 | 是否向 Agent 暴露/推荐当前事实 | 生命周期处理 | 审计结论 |
|---|---|---|---|---|
| `scripts/pks_paths.py:available_profile_commands` | Profile `commands` + Config | 是（当前可执行命令） | 仅 Active Repository，且排除 `revalidation_status: stale` | 已修正并测试 |
| `scripts/pks_paths.py:available_profile_capabilities` | Profile `capabilities` + Config | 是（当前可用能力） | 仅 Active 且未被 `stale_repository_ids` 标记的 Scope；共享能力保留有效 Active Scope | 已修正并测试 |
| `scripts/route_task.py:route` | Config + Profile | 是（角色、Scope 仓库/组件） | 仓库仅 Active；Capability 经 `available_profile_capabilities`；Component 排除 Pending/Retired | 正确，已测试 |
| `scripts/b2_first_task.py:run` | Route Result + Config | 是（首任务发现） | 调用统一 Router；目标路径仅 Active；Retired/Pending 明确 NOT_FOUND 状态 | 已修正并测试 |
| `pks.py:cmd_repo_inspect` | Config + Profile | 诊断/历史展示 | 显示生命周期；Commands/Capabilities/Components 区分当前可用与历史/已失效 | 已修正并测试 |
| `pks.py:cmd_repo_remove` | Config + Profile + 工作记录 | 影响分析（非推荐） | 展示 Profile 事实与历史引用；新增未归属工作展示与确认 | 已修正并测试 |
| `pks.py:cmd_repo_list` / `cmd_repo_reconcile` | Config + Profile | 只读展示/诊断 | 区分 Active / Pending / Retired；Reconcile 校验引用 | 正确 |
| `pks.py:already_initialized_report` | Config | 只读展示 | 仅列 Active 路径，另列 Retired 摘要 | 正确 |
| `scripts/b1_profile.py:merge_profile` / 摘要 | Profile + 扫描结果 | 生成/合并与 CLI 摘要 | 跳过 Retired 扫描；标记陈旧 Commands/Capabilities；摘要使用过滤后的当前命令/能力 | 已修正并测试 |
| `scripts/pks_check.py` | Config + Profile | 校验/诊断 | 校验生命周期一致、Retired 引用、Component 归属；不推荐当前事实 | 正确 |
| `scripts/validate_instance.py` | Config + Profile | 校验 | 生命周期一致性与 ID 唯一校验 | 正确 |
| `scripts/knowledge_check.py` | Config repositories + Knowledge | 知识校验 | 不读取 Commands/Capabilities/Components；Retired 来源不强制锚点校验 | 非该类消费者，无需修改 |
| `scripts/feature_workflow.py` / `bug_workflow.py` | 工作记录 | 否 | 不读取 Profile Commands/Capabilities/Components | 非该类消费者，无需修改 |
| `core/agent-system/CORE-RULES.md`（模板同步） | Agent 规则 | 是（规则约束） | 明确 Components / Technology / Commands / Capability 需检查 Scope 与失效标记 | 已更新 |
| `core/retrieval/TASK-ROUTING.md` / `RETRIEVAL-POLICY.md` | Agent 规则 | 是（通用引用） | 受固定启动集 `CORE-RULES.md` §8 约束，无独立绕过逻辑 | 审计通过，无需修改 |

测试证据：`test_B_active_pending_retired_consumers`、`test_B_shared_capability_keeps_active_scope` 通过（覆盖 Active / Pending / Retired 的 Commands、Capabilities、Components，Route 与 B2 实际调用链，Inspect 与 B1 摘要历史展示）。

### 2.3 任务 C：Restore 后陈旧 Profile 事实

**问题复现（修复前）：** backend 原版本含 `pom.xml` + `Makefile`（`make test` / `make build`）；Remove 后 Restore 到仅含 README 的新目录并执行 B1：

```text
commands all: cmd-backend-01 make test, cmd-backend-02 make build, cmd-frontend-03 npm run build
available cmds: cmd-backend-01 make test, cmd-backend-02 make build, cmd-frontend-03 npm run build
caps all: backend scope [backend], frontend scope [frontend]
available caps: backend, frontend
```

确认：旧 Commands 与 Capability 因 B1 增量合并保留，Repository 恢复 Active 后重新进入当前可用列表。

**修正机制：**

- 新增可选字段：Command `revalidation_status`（`current` / `stale`，缺省视为当前有效）；Capability `stale_repository_ids`（按 Repository Scope 标记失效，历史 Scope 与共享 Scope 保留）。
- `b1_profile.merge_profile()` 在每次 B1 实际扫描仓库后：
  - 对已扫描仓库中具有可靠来源、本次未再观察到的 declared Command 标记 `stale`（保留记录、Evidence、id）；重新观察到同来源时更新记录并清除标记；`user_confirmed` 不自动降级。
  - 对已扫描仓库中曾由该仓库 Evidence 支撑、本次未再观察到的 Capability 将该 Repository 加入 `stale_repository_ids`；重新观察到时移除；`user_confirmed` / `verified` 不自动降级；无仓库证据的手工共享 Capability 保守保留。
- `pks_paths.available_profile_commands()` / `available_profile_capabilities()` 排除 stale 项；共享 Capability 仅在存在 Active 且非 stale 的 Scope 时可用。
- `repo inspect` 明确显示“历史/已失效（最近 B1 未再观察到）”；B1 摘要按过滤后的当前可用能力输出。

**测试证据：**

- `test_C1_stale_command_and_reexpose`：删除入口后旧命令保留但为 stale、不进入当前可用；重复 B1 幂等；代码恢复同来源入口后原记录恢复当前有效并清除 stale，另一未恢复命令保持 stale。
- `test_C2_stale_capability_not_selected`：能力失效后保留历史记录并标记 stale，不进入可用能力，Route 不再据此选择 backend 角色。
- `test_C3_shared_capability_restore_isolation`：共享能力在单仓库 Remove/Restore 后保留其他 Active Scope；仅失效 Scope 被标记 stale；全部 Scope 失效/不可用时能力不再当前可用，但历史记录保留。
- 重复 B1 幂等、`user_confirmed` 保护与既有增量合并语义保持不变。

### 2.4 任务 D：Remove 未归属活动 Feature / BUG

- 归属判定只使用结构化字段：Feature 是否已有 Task 带 `repository_id`；BUG 是否关联到有明确仓库 Task 的 Feature（`feature_id`）。不按名称、路径、关键词推断。
- 活动 Feature：`lifecycle_status` 不在 `verified` / `released` / `archived` / `cancelled`；活动 BUG：`status` 不在 `verified` / `closed` / `wont_fix` / `duplicate`。
- Remove 影响分析新增：
  - “未归属活动记录”数量及全部记录（类型、ID、status、title），明确说明归属无法确定、不会自动修改或迁移；
  - “未归属历史记录”Feature / BUG 统计（不影响 Remove）。
- Dry-run 展示全部风险与提示，不写入文件；实际执行未提供 `--confirm-unclassified-work`（非交互）时 Blocked 且 Config/Profile 不变；交互模式额外确认，取消不修改；显式确认后仅执行生命周期变更，不修改 Feature/BUG 文件，不补写 `repository_id`。

测试证据：`test_D_dry_run_shows_all_and_blocks_without_confirmation`、`test_D_confirm_allows_remove_without_touching_records`、`test_D_only_historical_unclassified_does_not_block`、`test_D_classified_records_are_not_unclassified`、`test_D_interactive_cancel_keeps_files` 全部通过。

## 3. 代码修改

| 文件 | 修改原因 | 解决的问题 | 是否影响既有行为 | 历史/用户确认保护 |
|---|---|---|---|---|
| `schemas/project-profile.schema.json` | 记录 Command / Capability 的最近核验失效状态 | C | 仅新增可选字段，旧 Profile 兼容 | 不删除历史；不改变 `declaration_status` / `status` |
| `scripts/pks_paths.py` | 可用命令/能力过滤 stale Scope | B/C | 仅过滤失效项，Active 正常项不变 | 历史记录保留 |
| `scripts/b1_profile.py` | B1 扫描后标记/清除 stale；摘要过滤 | C/B | 重复 B1 幂等；增量合并不变 | 跳过 `user_confirmed` / `verified`；不删除记录 |
| `pks.py` | Inspect 标记历史/失效；Remove 未归属工作展示、确认与 dry-run 提示 | B/D | Remove 非交互新增 `--confirm-unclassified-work`；存在未归属活动记录时默认 Blocked；dry-run 只读展示风险 | 不修改 Feature/BUG 记录；不推断归属 |
| `scripts/b2_first_task.py` | Retired 目标路径给出明确状态提示 | B | 仅提示更准确，仍 NOT_FOUND | 无 |
| `core/agent-system/CORE-RULES.md` + 模板副本 | Agent 规则纳入 Components 与失效标记 | B | 规则约束补充，不新增启动文件 | 无 |
| `docs/CLI-REFERENCE-zh-CN.md`、`docs/USER-GUIDE-zh-CN.md` | 同步 Remove 新确认参数、dry-run 与 stale 行为 | D/C | 文档与行为一致 | 无 |
| `product-manifest.json` | 登记新增边界测试文件 | 资产完整性 | 无 | 无 |
| `tests/repository/test_lifecycle_boundary.py` | 新增 B/C/D 自动化验证 | B/C/D | 无 | 独立临时 Fixture |

未解决的边界问题（有意保留，不扩大本次范围）：
- 缺少可靠来源（无 Evidence.path）的历史 Command 无法自动判定变化，B1 继续保守保留并报告，不自动标记 stale。
- `user_confirmed` / `verified` 的 Commands 与 Capabilities 不自动降级；如与当前代码冲突由 B1 报告或人工复核。
- `pending_since`、Remote 指纹、复杂 Git Root 诊断、事务日志等按范围要求未新增。
- Windows 8.3 短路径下 2 项既有 CLI 测试失败保留（环境问题，基线同样失败）。

## 4. 回归结果

| 命令 | 结果 | 数量/明细 |
|---|---|---|
| `python -m unittest discover -s tests/repository -v` | Passed | 30 tests OK（既有 A–T 20 + 新增 B/C/D 10） |
| `python -m unittest discover -s tests/cli -v` | Partial | 264 tests：262 Passed，2 Failed；失败：`test_pks_paths_v4.TestWorkspaceDefault.test_explicit_workspace_overrides`、`test_pks_paths_v4.TestInstanceDefault.test_instance_follows_workspace_change`；基线副本同样 264/2 Failed，原因一致（Windows 8.3 短路径） |
| `python -m unittest discover -s tests/bootstrap -v` | Passed | 55 tests OK |
| `python -m unittest discover -s tests/checker -v` | Passed | 28 tests OK |
| `python -m unittest discover -s tests/routing -v` | Passed | 13 tests OK |
| `python -m unittest discover -s tests/workflow-sync -v` | Passed | 45 tests OK |
| `python -m unittest discover -s tests/bug -v` | Passed | 37 tests OK |
| `python -m unittest discover -s tests/feature -v` | Passed | 47 tests OK |
| `python -m unittest discover -s tests/knowledge -v` | Passed | 43 tests OK |
| `python scripts/pks_check.py product` | Passed | 通过=15 失败=0；Manifest 124 项资产存在 |
| `python pks.py doctor` | Passed | 全部通过（Python 3.13.14 / git 2.55.0 / PyYAML / jsonschema） |
| `python scripts/eval_routing.py` | Passed | 27/27 cases Passed |

Not Run / Blocked：
- GitHub Actions Ubuntu 流水线及 Linux 本地验证 **Not Run**（CI 配置为 `ubuntu-latest` / Python 3.11；本机 WSL 被安全策略阻止，Docker 未安装）。
- 正式 BJRAEE AMS Instance 生命周期操作 **Blocked**（任务明确禁止）。

## 5. 最终结论

**Passed**

四项核心验证全部通过：A 确认为既有 Windows 8.3 环境问题且基线与当前一致；B 完成全量消费者审计并修正实际暴露点；C 复现并修复 Restore 后陈旧事实重新生效问题；D 完成未归属活动 Feature/BUG 的展示与显式确认保护。相关回归通过，新增边界测试 10 项全部通过；仅 CLI 套件保留 2 项与基线完全一致的既有环境失败（未隐藏、未降低断言）。

## 6. 后续建议

1. 如需 Windows 8.3 短路径环境 CLI 套件全绿，可单独决定是否统一 `wizard_default_paths` 与测试断言的路径规范化（本次按归因结论未修改）；同时建议在 Ubuntu CI 中运行同一套件以覆盖跨平台。
2. 如希望进一步减少人工确认负担，可评估为“无可靠来源历史 Command”与“`user_confirmed` / `verified` 事实冲突”提供显式复核流程；当前保留记录并由 B1 报告，不自动降级。
