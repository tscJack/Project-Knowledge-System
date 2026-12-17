# scripts/（轻量检查 / 初始化 / ID 辅助脚本）

本目录存放产品附带的轻量 Python 脚本。这些脚本不是强制 CLI 产品（BASELINE §6.3：轻量本地辅助脚本不是用户必须学习的 CLI 产品）；Agent 也可以按各功能设计的人工流程完成相同工作，脚本只是把确定性步骤自动化。

## 已交付（Batch 02）

| 脚本 | 职责 | 对应设计 |
|---|---|---|
| `pks_bootstrap_common.py` | 共用库：Schema 校验、实例根相对路径解析、嵌套检查、overall_status 派生、独占创建、凭据文件识别 | Bootstrap §3/§4 |
| `b0_install.py` | B0 Install/Attach：目标确认、模板安装、独立 Git 边界（需 `--git` 用户同意）、仓库关联、薄入口（需 `--entry`）、幂等/断点恢复 | Bootstrap §5 |
| `b1_profile.py` | B1 最小项目档案：有限只读发现（根目录一层 + 构建文件 allowlist + CI 入口）、生成 `project/PROFILE.yaml`、unknown 保留 | Bootstrap §6 |
| `validate_instance.py` | 校验 config / bootstrap-state / PROFILE 及 overall_status 派生一致性 | Bootstrap §3.3/§4 |
| `next_id.py` | 最小 ID 创建辅助：从 Canonical Path 扫描最大序号 + 独占创建，不建第二份序号库 | BASELINE §6.3 |

## 运行约束

- 只依赖 Python 标准库 + PyYAML + jsonschema；
- B1 绝不读取凭据文件内容（`.env`/`*.pem`/`*.key`/`gradle.properties` 等只记录存在）、不运行构建/测试、不安装依赖、不递归源码树；
- 所有写入采用独占创建，绝不覆盖用户文件；重复执行幂等。

## Batch 03 交付（路由与 B2）

| 脚本 | 职责 | 对应设计 |
|---|---|---|
| `route_task.py` | 确定性任务路由：Task Type 判定、角色选择、固定 Workflow 映射、最小检索计划与停止条件；产出符合 route-result.schema.json 的临时 Route Result（默认不持久化） | Role Router §3–§10 |
| `b2_first_task.py` | Bootstrap B2：首个真实任务发现——只调用统一 Router，有限发现知识域/记录/路径（不创建空目录），里程碑写入 bootstrap-state | Bootstrap §7 |
| `eval_routing.py` | 路由评测：对 `tests/routing-cases.yaml` 26 个固定案例批量回归 | Role Router §16 |

## Batch 06 交付（Feature Workflow）

| 脚本 | 职责 | 对应设计 |
|---|---|---|
| `feature_workflow.py` | 子命令：intake（准入分流）/ create（唯一 FEATURE.md + TASKS.md，Lightweight/Cross-component/Monorepo 路径）/ task-add + task-update（TASKS Frontmatter 唯一任务数据源，done 需真实证据，依赖环拒绝）/ ac-set（验收结果）/ contract（共享契约确认）/ integration（真实联调，单文件追加轮次，静态不能 Passed）/ advance（生命周期状态机与 Ready/Verified/Release/Archive 门禁）/ scope-change（spec_version 递增+重新确认）/ closeout（复用知识决策）/ index（ACTIVE-FEATURES 投影）/ check（Checker：Schema/依赖环/状态一致性/投影同步） | Feature Workflow §2–§6 |

## Batch 07 交付（统一检查器 / 索引区域 / CI）

| 脚本 | 职责 | 对应设计 |
|---|---|---|
| `pks_index.py` | ACTIVE-BUGS / ACTIVE-FEATURES 生成区渲染与写回：**只改生成区域（begin/end 标记之间），逐字节保留用户维护区**；确定性重建（无动态日期）；旧版整文件自动迁移 | B07 §5 / Gate 7 |
| `pks_check.py` | 统一离线检查器：config / profile / bootstrap / bugs / features / tasks / acceptance / status / knowledge / candidates / integration / links / ids / secrets / index / all [--fast] [--only] / product；结果区分 `Passed / Failed / Skipped / Blocked`（Skipped 不计 Passed）；损坏文件降级为 Failed 并给出可读原因，不崩溃 | B07 §1–§10 |

## 后续批次

| 计划能力 | 交付批次 | 说明 |
|---|---|---|
| 知识生命周期校验（Candidate 三态、验证证据） | B04 | 独立、可组合的检查器 |
| 记录 Schema 校验、任务依赖/无环检查、状态门禁检查 | B05–B07 | 可在无 CLI 环境调用的检查器 |
| `state/ACTIVE-BUGS.md` / `ACTIVE-FEATURES.md` 索引生成（含处置分区） | B07 | 只重建生成区域，不覆盖用户维护区 |
| 实例内重复 ID 全量检查、Secret/PII 静态检查 | B07 | `Passed` / `Failed` / `Skipped` / `Blocked` 明确区分 |
