# PKS-REPOSITORY-LIFECYCLE-001 实施报告

> 任务：Project Repository Lifecycle Management（Repository List / Inspect / Remove / Move / Restore / Reconcile，Config/Profile 生命周期一致，历史引用保护，Checker 与 Agent 规则适配）。
> 报告语言：简体中文。最终状态：**Partial**（核心功能、新增 A–T 测试及相关回归全部通过；既有 CLI 套件存在 2 项与本任务无关的 Windows 8.3 短路径环境失败，详见 §8/§9）。

## 1. 源码基线

| 项目 | 结果 |
|---|---|
| Product Repository | `D:/Lihaoming/PROJECTS/BJRAEE/PKS/pks-product` |
| Branch | `main` |
| HEAD SHA | `55e377564b071da480ccdd56f99edd3d97086e77` |
| 工作区变更（实施前） | `git status --short` 为空；`git diff --stat` 为空（干净工作区） |
| Remote | `origin https://github.com/tscJack/Project-Knowledge-System.git` |
| 实施方式 | 直接在当前分支工作区修改；未自动 Commit / Push；未覆盖其他任务未提交代码 |

实施前已核查 `pks.py`、`scripts/b0_install.py`、`scripts/b1_profile.py`、`scripts/pks_paths.py`、`scripts/validate_instance.py`、`scripts/pks_check.py`、`schemas/config.schema.json`、`schemas/project-profile.schema.json`、`schemas/bootstrap-state.schema.json`、`core/agent-system/CORE-RULES.md`、`core/agent-system/CONTEXT-POLICY.md`、`templates/instance/AGENTS.md`、`MANAGED-FILES.md`、`product-manifest.json`，以及 BUG / Feature / TASK / Knowledge / Candidate / Canonical Knowledge、`pks_index.py`、所有读取 `repository_id` / `component_id` 的消费者（`b1_profile.py`、`pks_check.py`、`validate_instance.py`、`route_task.py`、`b2_first_task.py`、`knowledge_check.py`、`feature_workflow.py`、`bug_workflow.py`、`pks.py`）和测试/CI 命令。

### 影响分析

| 文件或模块 | 原行为 | 生命周期变更后的影响 |
|---|---|---|
| Config Schema | `repositories` 仅含 path/kind/base | 增加可选 `status`（active / pending_revalidation，缺省 active）；新增可选 `retired_repositories`（kind/last_path/last_base/retired_at/reason） |
| Profile Schema | Repository 拓扑事实无生命周期字段 | 增加可选 `lifecycle_status`（active / pending_revalidation / retired，缺省 active 兼容旧 Profile） |
| B1 Merge | 按稳定 ID 增量补充、不删除；不推断仓库删除 | 跳过 Retired 扫描与合并；Pending 仅在本次成功扫描且 Profile 校验通过后恢复 Active；不自动 Retire / 不自动恢复 Retired；保持增量语义与幂等 |
| Path Resolver | 统一按 base 解析 `repositories` 路径 | Retired 不参与正常解析（显式抛 `PathResolveError`）；新增 `last_path`/`last_base` 只读解析供展示；新增生命周期集合、一致性、可用命令/能力与事务写入辅助 |
| Validator | Schema 校验 + 状态派生核对 | 新增 Config/Profile Repository 生命周期一致性与跨集合 ID 唯一校验 |
| Checker | 仅用 Config `repositories` 键校验 Task 引用与路径 | 区分 active / pending / retired / known；Retired 不解析路径；历史 Task/Knowledge 引用合法；活动 Task 指向 Retired 或 Retired Component → Blocked；未知 ID → Failed；Config/Profile 不一致 → Blocked |
| Feature / BUG / Task / Knowledge | Task 有 `repository_id`；Knowledge `source` 有 `repository_id` | 历史引用（Task done/not_applicable）允许指向 Retired；未完成任务指向 Retired 被 Remove 阻断且 Checker Blocked；Knowledge 历史来源保留且不降级 Canonical |
| Core Rules | Agent 仅按普通项目事实使用 Profile | 增加 Retired/Pending 使用边界与 Scope 检查；保持 4 文件固定启动集，不新增启动文件 |
| Route / B2 消费者 | 读取 Config 全部 repositories 与 Profile 全部 capabilities/components | 最小调整：仅 Active 作为当前开发目标；Pending/Retired 不参与当前能力与组件选择 |

## 2. 当前实现问题（实施前）

1. **Reconfigure 能力有限**：`pks.py cmd_reconfigure()` 只能新增仓库（Clone + 放置 + 追加 config + B1 增量合并）；路径移动与移除仅展示人工计划，且未阻止复用已移除 Repository ID。
2. **B1 Profile 合并限制**：`merge_profile()` 只做增量补充与用户确认保护，没有生命周期字段；仓库目录暂时不可解析时只保留旧条目，无法区分“路径暂时故障”与“用户正式移除”，也无法表达 `pending_revalidation` / `retired`。
3. **Config / Profile 一致性约束不足**：`validate_instance.py` 仅做各自 Schema 校验；`pks.py` 最终验证只比较 Config 与 Profile 集合相等，没有生命周期状态一致性与 Retired Registry 概念。
4. **Checker 历史引用问题**：`pks_check.py check_links()` 把所有 Config `repositories` 键当作唯一合法集合；Repository 移除后历史 Task 引用会被判 Failed，且没有活动/历史任务、Retired Component、Retired Knowledge 来源的区分；`check_config()` 对 Retired 也会解析路径并在缺失时 Failed。
5. **缺少统一操作入口**：没有 Repository List / Inspect / Remove / Move / Restore / Reconcile；历史记录保护与 Agent 规则未显式覆盖 Retired/Pending。

## 3. 最终数据模型

### 3.1 Config（`.pks/config.yaml`）

```yaml
repositories:
  backend:
    path: services/backend
    kind: source
    base: workspace
    status: active            # 缺省（旧配置）= active；Move/Restore 后可为 pending_revalidation

  frontend:
    path: frontend
    kind: source
    base: workspace
    status: pending_revalidation

retired_repositories:          # 可缺省；旧实例完全兼容
  legacy-service:
    kind: source
    last_path: legacy-service
    last_base: workspace
    retired_at: "2026-12-25"
    reason: "该服务已经从当前项目拆分"
```

规则：
- `repositories` 保存 Active 与 Pending 仓库；`retired_repositories` 保存已解除关联的稳定身份。
- 旧 Config 无 `status` 默认 `active`；`retired_repositories` 可缺省；`last_path` 为可移植相对路径，沿用 `last_base`（缺省按 `instance` 兼容）。
- 不保存 Remote URL 或任何凭据；`retired_at` 使用日期；`reason` 必填。
- 两个集合的 Repository ID 不允许重复（代码校验，Checker/Validator/Reconcile 均报告）。
- Retired 不参与正常路径解析与 B1 扫描；Pending 可被 B1 解析核验，但不得作为正常开发目标。

### 3.2 Profile（`project/PROFILE.yaml`）

```yaml
topology:
  repositories:
    - id: backend
      kind: source
      structure: single-project
      lifecycle_status: active
    - id: legacy-service
      kind: source
      structure: single-project
      lifecycle_status: retired
```

允许值：`active` / `pending_revalidation` / `retired`。旧 Profile 无 `lifecycle_status` 按 `active` 兼容。Config 为操作依据，Profile 为可读投影；两者必须一致：
- Config Active + Pending IDs == Profile 非 Retired IDs；
- Config Retired IDs == Profile Retired IDs；
- 同一 Repository 的 active / pending 状态一致。

### 3.3 相关事实与历史数据

- Remove 不清空 `topology.components`、`technology`、`commands`、`capabilities`、`constraints`、`unknowns`、Evidence；保留历史事实，通过 Repository Scope 判断当前适用性。
- 仅属于 Retired/Pending 的 Commands 不进入 `available_profile_commands()`；仅指向 Retired/Pending 的 Capability 不进入当前可用能力；多仓库共享事实保留其 Active Scope。
- BUG / Feature / Task / Knowledge 历史记录继续引用 Retired Repository；Canonical Knowledge 不自动删除或降级。

## 4. CLI 使用方法

统一入口：`python pks.py repo ...`（未新增第二套 CLI）。

```powershell
# List（只读）
python pks.py repo list --workspace C:\work\platform

# Inspect（只读）
python pks.py repo inspect --workspace C:\work\platform --id backend

# Remove（先 dry-run 看影响分析）
python pks.py repo remove --workspace C:\work\platform --id backend --dry-run

# Remove（非交互必须 --yes + --reason + --confirm-id 精确确认）
python pks.py repo remove --workspace C:\work\platform --id backend `
  --reason "该服务已从当前项目拆分" --confirm-id backend --yes

# 移除最后一个 Active Repository 需显式允许空项目
python pks.py repo remove --workspace C:\work\platform --id backend `
  --reason "项目结束" --confirm-id backend --yes --allow-empty-project

# Move / Rebind（外部完成目录移动后更新路径映射）
python pks.py repo move --workspace C:\work\platform --id backend `
  --path services/backend --base workspace --confirm-id backend --yes

# 旧路径不可访问或无法比对 Remote 时必须显式确认同一 Repository
python pks.py repo move --workspace C:\work\platform --id backend `
  --path services/backend --base workspace --confirm-id backend `
  --confirm-same-repo --yes

# Restore（原 ID 重新加入，先 pending_revalidation，B1 成功后 Active）
python pks.py repo restore --workspace C:\work\platform --id backend `
  --path backend --base workspace --confirm-id backend --yes

# Reconcile（只读）
python pks.py repo reconcile --workspace C:\work\platform
```

行为摘要：
- `remove`：仅 Active 可移除；存在未完成 Task 引用时 Blocked 且文件不变；最后一个 Active 需 `--allow-empty-project`；Config 移入 `retired_repositories`、Profile 标记 retired；保留全部历史引用；不删除源码目录、Git 数据、历史记录或实例。
- `move`：目标必须存在且 `git rev-parse --show-toplevel` 与目标一致；同时可访问旧/新路径时比较标准化 Remote（不一致 Blocked）；旧路径不可访问或无法比对时需 `--confirm-same-repo`；不移动目录、不 Clone、不改 Remote、不改变 ID；更新后 `pending_revalidation`，调用 B1，核验通过才恢复 Active。
- `restore`：ID 必须在 `retired_repositories`；验证目标 Git Root 与身份；保留原 ID 重新加入为 `pending_revalidation`；调用 B1，成功才恢复 Active；失败保持 `pending_revalidation`、说明原因、返回非零且保留历史 Profile/工作记录。
- `reconcile`：只读，检查生命周期一致、重复 ID、路径/Git Root、重复 Git Root、Retired 关联未完成工作、未知 Repository ID 引用、Pending 长期未核验；不自动删除、移动或恢复。

## 5. 实际代码变更

| 文件 | 变更原因 |
|---|---|
| `pks.py` | 新增 `repo` 子命令（list/inspect/remove/move/restore/reconcile）、确认与影响分析、Remote 身份核对、历史引用扫描、事务写入与写后校验、B1 调用；`cmd_reconfigure` 阻止复用 Retired ID 并引导 Restore；`already_initialized_report` 展示 Retired 摘要 |
| `scripts/pks_paths.py` | 生命周期常量与集合/一致性辅助、Retired 禁止正常解析、`last_path` 只读解析、可用命令/能力过滤、多文件安全事务写入（临时文件 + 原字节备份 + 原子替换 + 回滚） |
| `scripts/b1_profile.py` | 跳过 Retired 扫描；新仓库写入 `lifecycle_status: active`；合并保护 Retired；Pending 仅在本次成功扫描且 Profile 校验通过后恢复 Active；同步 Config Pending → Active（仅实际核验成功的仓库）；保持增量/幂等/用户确认保护 |
| `scripts/validate_instance.py` | 新增 Config/Profile Repository 生命周期一致性与跨集合唯一校验 |
| `scripts/pks_check.py` | Config 检查区分 Active/Pending/Retired（Retired 不解析路径、Pending 校验 Git Root）；生命周期不一致 Blocked；links 区分 known/active/pending/retired，历史 Task/Knowledge 合法、活动 Task/Component 指向 Retired Blocked、未知 ID Failed |
| `schemas/config.schema.json` | `repositories[].status` 与 `retired_repositories` 契约（保留原有 additionalProperties 与安全约束） |
| `schemas/project-profile.schema.json` | `$defs/repository.lifecycle_status` 枚举（非必填，兼容旧 Profile） |
| `core/agent-system/CORE-RULES.md`、`core/agent-system/CONTEXT-POLICY.md`、`templates/instance/agent-system/*` 同步副本 | 增加简短 Repository 生命周期使用边界；不新增固定启动文件 |
| `scripts/route_task.py`、`scripts/b2_first_task.py` | 最小消费者修正：Retired/Pending 不参与当前开发目标、当前 Capability/Component 选择 |
| `docs/USER-GUIDE-zh-CN.md`、`docs/CLI-REFERENCE-zh-CN.md`、`scripts/README.md`、`MANAGED-FILES.md`、`product-manifest.json` | 用户/维护者文档、资产登记与新测试文件登记 |
| `tests/repository/test_repository_lifecycle.py` | 新增独立临时 Instance + Git Fixture 的 A–T 自动化测试 |

未引入数据库、MCP、RAG、第三方依赖、后台服务；未修改 BUG/Feature/Candidate/Canonical 生命周期；未重构整个 Profile Merge；未自动 Commit/Push。

## 6. 数据保护

- **Remove 没有删除源码**：仅修改 `.pks/config.yaml` 与 `project/PROFILE.yaml`；源码目录、Git 仓库/历史、其他 Workspace 文件、Project PKS Instance、历史 BUG/Feature/Task/Knowledge 均保持不变（测试 A/E/C 验证）。
- **历史引用保持有效**：Retired Repository 仍是稳定历史身份；历史 Task（done/not_applicable）与 Knowledge 来源继续通过 Checker；活动未完成任务指向 Retired 时 Blocked（测试 C/T）。
- **Move 保留 Repository ID**：仅更新路径映射与状态；Remote 不一致阻断；旧路径不可访问需 `--confirm-same-repo`；不移动目录、不 Clone、不改 Remote（测试 F/G/H）。
- **Restore 经过重新核验**：保留原 ID 与既有 Profile 事实；先 `pending_revalidation`，B1 成功才 Active；失败保持 Pending 并返回非零，不报告成功（测试 I/J/K）。
- **用户确认数据没有被覆盖**：B1 合并保护 `user_confirmed` / `verified`；Remove/Move/Restore 只改生命周期字段，不清空 responsibility、commands、capabilities 等；测试 Q/S 验证。
- **写入安全**：加载并验证原始 Config/Profile → 内存构造 → Schema 与一致性校验 → 临时文件 → 原字节备份 → 原子替换 → 异常回滚 → 操作后 `validate_instance.py`；测试 R 模拟第二个文件替换失败并验证回滚与无临时文件残留。
- **不自动猜测**：Reconcile 与 Checker 只报告 Config/Profile 不一致并给出恢复建议；路径暂时不存在不推断删除；不自动恢复/移动/删除。

## 7. 测试结果（A–T）

测试文件：`tests/repository/test_repository_lifecycle.py`；全部使用独立临时 Workspace / Instance / Git Fixture；不触碰正式 BJRAEE AMS 实例。

| ID | 场景 | 结果 | 证据摘要 |
|---|---|---|---|
| A | 正常 Remove | Passed | Config 移入 retired_repositories；Profile lifecycle_status=retired；源码与 Git HEAD/工作区不变；Validator/Checker 通过 |
| B | 存在未完成 Task 时 Remove | Passed | 返回非零并提示未完成 Task；Config/Profile 字节快照不变 |
| C | Remove 后历史 Feature / BUG / Task / Knowledge 引用 | Passed | 历史记录保留；Checker links/knowledge 通过；新增活动 Task 指向 Retired 时 Blocked |
| D | Retired 命令 | Passed | `available_profile_commands` 仅返回 Active 仓库命令；inspect 标记历史/不可用，不推荐当前执行 |
| E | Remove 后 Checker | Passed | Retired last_path 不存在不 Failed；Active 路径缺失 Failed；Profile/links 通过 |
| F | Move 到有效 Git Root | Passed | ID 不变；路径更新；pending_revalidation → B1 核验 → active；源码 Git 内容完好 |
| G | Move 到错误 Git Root | Passed | 非 Git 目录与仓库子目录均 Blocked；Config/Profile 不变 |
| H | Move 身份无法确认 | Passed | Remote 不一致即使显式确认也阻断；旧路径不可访问未显式确认时阻断且不变更 |
| I | Restore 已移除 Repository | Passed | B1 执行前 Config/Profile 均为 pending_revalidation；原 ID 保留；历史 Profile 事实保留 |
| J | Restore 后 B1 成功 | Passed | 恢复 active；retired 条目移除；Validator 通过 |
| K | Restore 后 B1 失败 | Passed | 保持 pending_revalidation；返回非零并明确“Restore 未成功”；不删除历史 |
| L | Add 与 Retired ID 冲突 | Passed | `--reconfigure` 阻止复用并提示 `repo restore`；文件不变 |
| M | 最后一个 Repository Remove | Passed | 默认 Blocked；显式 `--allow-empty-project` 后成功；Validator/Checker 通过 |
| N | Reconcile 只读 | Passed | 正常与不一致场景均不写入文件；不一致报告 Blocked 与恢复建议；Checker 同步 Blocked |
| O | 旧版 Config / Profile | Passed | 去除 status/lifecycle_status/retired_repositories 后 Validator/Checker/List 通过；B1 兼容 |
| P | 重复执行 Remove / Move / Restore | Passed | 重复 Remove/Restore 明确状态错误且文件不变；相同路径 Move 幂等无变化 |
| Q | Profile 的用户确认数据 | Passed | purpose / responsibility / command / capability 的 user_confirmed 在 Remove、B1、Restore 后保持 |
| R | 写入中途失败 | Passed | 第二次 os.replace 失败触发回滚；Config/Profile 字节不变；无 .tmp 残留；Validator 通过 |
| S | 多仓库共享 Technology / Capability | Passed | 共享 capability 保留双仓库 Scope；frontend 命令/技术保留；再次 B1 不连带删除 |
| T | 不同 Repository 历史引用隔离 | Passed | backend 历史任务不阻塞 frontend 未完成任务；Checker 通过；inspect 引用各自隔离 |

执行命令与结果：

```text
python -m unittest discover -s tests/repository -v
Ran 20 tests in 104.372s — OK
```

## 8. 回归结果

| 检查/测试套件 | 命令 | 结果 | 说明 |
|---|---|---|---|
| 产品自检 | `python scripts/pks_check.py product` | Passed | 通过=15 失败=0；Manifest 123 项资产存在 |
| 环境自检 | `python pks.py doctor` | Passed | Python 3.13.14 / git 2.55 / PyYAML / jsonschema 可用 |
| 路由评测 | `python scripts/eval_routing.py` | Passed | 27/27 cases Passed |
| B0/B1 Bootstrap | `python -m unittest discover -s tests/bootstrap` | Passed | 55 tests OK（含 Profile Merge / Command Merge / 实例路径） |
| BUG Workflow | `python -m unittest discover -s tests/bug` | Passed | 37 tests OK |
| Checker | `python -m unittest discover -s tests/checker` | Passed | 28 tests OK（修正 `--only config,bootstrap` 行数兼容） |
| CLI | `python -m unittest discover -s tests/cli` | Partial | 264 tests：262 通过，2 失败（`test_pks_paths_v4` 的 `test_explicit_workspace_overrides`、`test_instance_follows_workspace_change`）：Windows 8.3 短路径（`ADMINI~1`）与 `Path.resolve()` 长路径比较差异；该路径逻辑未在本任务修改，属既有环境问题 |
| Feature Workflow | `python -m unittest discover -s tests/feature` | Passed | 47 tests OK |
| Knowledge | `python -m unittest discover -s tests/knowledge` | Passed | 43 tests OK |
| Repository Lifecycle（新增） | `python -m unittest discover -s tests/repository` | Passed | 20 tests OK（A–T） |
| Routing | `python -m unittest discover -s tests/routing` | Passed | 13 tests OK |
| Workflow Sync | `python -m unittest discover -s tests/workflow-sync` | Passed | 45 tests OK |

环境限制：本地为 Windows / Git Bash / Python 3.13.14；GitHub Actions 的 Ubuntu 流水线未在本机执行（见 §9 Not Run）；未在正式 BJRAEE AMS Instance 上执行任何 Remove/Move/Restore 测试。

## 9. 剩余问题

### 已解决
- Repository List / Inspect / Remove / Move / Restore / Reconcile 统一入口（`pks.py repo`）。
- Config `status` + `retired_repositories` 与 Profile `lifecycle_status` 数据模型及旧数据兼容。
- Config/Profile 生命周期一致校验（Validator + Checker + Reconcile）。
- 历史 Task/Component/Knowledge 引用保护与活动 Task 指向 Retired 的 Blocked 判定。
- B1 跳过 Retired、不自动 Retire、不自动恢复 Retired、Pending 仅在成功核验后恢复 Active。
- Retired ID 不可被 `--reconfigure` 复用；必须 Restore。
- 多文件事务写入与失败回滚（测试 R）。
- Core Rules / Context Policy 最小规则更新，固定启动集保持 4 文件不变。

### 已知限制
- `reconcile` 的“Pending 长期未核验”使用 Config 文件 mtime 作为轻量时间代理（阈值 14 天），未新增持久化 `pending_since` 字段。
- Remote 身份核对依赖 `origin` remote 标准化比较；无 origin 或旧路径不可访问时依赖 `--confirm-same-repo` / `--confirm-id` 显式确认；不持久化 Remote 指纹（避免保存潜在凭据 URL）。
- `move` / `restore` 要求实际目录已由用户/外部工具准备好；PKS 不移动目录、不 Clone。
- `repo remove` 的未完成工作检查以 Task 状态（非 done / not_applicable）为准；没有 repository_id 的 Feature/BUG 不强行推断归属。
- `tests/cli` 的 2 项 Windows 8.3 短路径失败为既有环境问题，本任务未修改相关逻辑，未在本任务范围修复。
- 交互式 TTY 确认提示（输入精确 Repository ID）已实现但自动化测试仅覆盖非交互路径。

### 后续候选
- 在 Config `repositories[]` 增加可选 `pending_since` 日期以精确统计 Pending 时长。
- 将 Commands/Capability 的 Scope 可用性检查集中到共享 helper 并补充更多消费者（当前已用于 `pks_paths`、`route_task`、`repo inspect`）。
- Reconcile 增加更细的嵌套 Git Root / 重复注册诊断分类。
- 在 CI（Ubuntu）中增加 `tests/repository` 的矩阵覆盖（当前本地已运行）。

### Not Run
- GitHub Actions `pks-check` 云端流水线（Ubuntu）未执行；本地执行了等价命令（见 §8）。
- 正式 BJRAEE AMS Instance 上的生命周期操作演练：按任务约束禁止执行。
- 交互式终端手工向导测试（非自动化）。

### Blocked
- 无任务范围内的 Blocked 项；仅正式业务实例演练按任务约束被排除。

## 最终验收核对

- [x] Repository ID 与路径职责分离。
- [x] 支持 Repository List / Inspect。
- [x] 支持显式 Remove（默认 Blocked 未完成工作；空项目需显式允许；不删除源码/Git）。
- [x] 支持 Move / Rebind（Git Root 校验、Remote 核对、显式身份确认、ID 不变）。
- [x] 支持 Restore（原 ID、Pending、B1 核验后 Active，失败保持 Pending）。
- [x] 支持只读 Reconcile。
- [x] Config 与 Profile 生命周期一致（Validator / Checker / Reconcile）。
- [x] 旧 Config / Profile 兼容。
- [x] Retired 不参与当前开发目标选择；Pending 不用于正常开发目标。
- [x] 历史引用继续有效；活动任务不能依赖 Retired Repository。
- [x] B1 不根据扫描遗漏推断删除。
- [x] Remove 不删除源码和 Git 数据；Move 不改变 Repository ID。
- [x] Restore 必须经过 B1 核验。
- [x] Checker 正确识别生命周期状态。
- [x] 操作写入安全且具有失败回滚能力。
- [x] A–T 自动化测试全部通过；相关回归通过（CLI 2 项既有环境失败见 §8）。
- [x] 无无关架构重构和额外依赖。
