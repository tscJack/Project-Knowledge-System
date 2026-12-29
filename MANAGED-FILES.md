# MANAGED-FILES（产品源文件 → 实例安装目的地映射）

> 本清单定义 Managed / User-owned / Generated 文件边界。上游升级时按本表处理；当前使用安全的人工升级流程。

## 1. Ownership 定义

| 类别 | 定义 | 升级规则 |
|---|---|---|
| **Managed** | 由产品仓库定义内容、实例安装受管副本的文件 | 升级时先 diff，用户确认后替换；实例内不得手工修改（修改会丢失并破坏一致性检查） |
| **User-owned** | 由项目创建和维护的文件（项目事实、项目知识、记录） | 产品升级永不覆盖、永不删除 |
| **Generated** | 由脚本/生成器产出的投影或索引 | 只能由生成器重建，禁止手工编辑 |

## 2. Product Source → Instance Destination 映射

### 2.1 Managed 文件

| Product Source（上游唯一源） | Instance Destination | 安装时机 | 模板副本 |
|---|---|---|---|
| `core/agent-system/CORE-RULES.md` | `agent-system/CORE-RULES.md` | 实例创建（B0 前） | `templates/instance/agent-system/CORE-RULES.md` |
| `core/agent-system/CONTEXT-POLICY.md` | `agent-system/CONTEXT-POLICY.md` | 同上 | `templates/instance/agent-system/CONTEXT-POLICY.md` |
| `core/agent-system/LANGUAGE-POLICY.md` | `agent-system/LANGUAGE-POLICY.md` | 同上 | `templates/instance/agent-system/LANGUAGE-POLICY.md` |
| `core/agent-system/KNOWLEDGE-LIFECYCLE.md` | `agent-system/KNOWLEDGE-LIFECYCLE.md` | 同上 | `templates/instance/agent-system/KNOWLEDGE-LIFECYCLE.md` |
| `core/retrieval/TASK-ROUTING.md` | `retrieval/TASK-ROUTING.md` | 同上 | `templates/instance/retrieval/TASK-ROUTING.md` |
| `core/retrieval/RETRIEVAL-POLICY.md` | `retrieval/RETRIEVAL-POLICY.md` | 同上 | `templates/instance/retrieval/RETRIEVAL-POLICY.md` |
| `roles/frontend.md` | `roles/frontend.md` | 同上 | `templates/instance/roles/frontend.md` |
| `roles/backend.md` | `roles/backend.md` | 同上 | `templates/instance/roles/backend.md` |
| `roles/fullstack.md` | `roles/fullstack.md` | 同上 | `templates/instance/roles/fullstack.md` |
| `adapters/AGENTS.md`（workspace 版） | `<workspace-root>/AGENTS.md` | 仅用户明确同意后 | — |
| `adapters/CLAUDE.md`（workspace 版） | `<workspace-root>/CLAUDE.md` | 仅用户明确同意后 | — |
| `templates/instance/AGENTS.md`（实例版） | `<instance-root>/AGENTS.md` | 实例创建时 | 即模板本身 |
| `templates/instance/CLAUDE.md`（实例版） | `<instance-root>/CLAUDE.md` | 实例创建时 | 即模板本身 |

### 2.2 记录模板（实例按需复制，复制后为 User-owned 工作记录）

| Product Source | Instance Destination | 创建时机 |
|---|---|---|
| `templates/BUG-TEMPLATE.md` | `work/bugs/<BUG-ID>-<slug>.md`（按模板） | 正式 BUG 创建时 |
| `templates/FEATURE-TEMPLATE.md` | `work/features/<FEAT-ID>-<slug>/FEATURE.md`（按模板） | Feature 创建时 |
| `templates/TASKS-TEMPLATE.md` | `work/features/<FEAT-ID>-<slug>/TASKS.md`（按模板） | Feature 创建时 |
| `templates/API-CONTRACT-TEMPLATE.md` | `work/api-contracts/<API-ID>-<slug>.md` | 有共享接口约定时 |
| `templates/ADR-TEMPLATE.md` | `work/decisions/<ADR-ID>-<slug>.md` | 有长期决策时 |
| `templates/INTEGRATION-TEMPLATE.md` | `work/integration/<INT-ID>-<slug>.md` | 真实联调时 |
| `templates/HANDOFF-TEMPLATE.md` | `work/handoffs/<HANDOFF-ID>-<slug>.md` | 独立 L2 / 跨任务交接时 |
| `templates/KNOWLEDGE-TEMPLATE.md` | `knowledge/domains/<domain-id>/<KNOW-ID>-<slug>.md` | 首条 Canonical Knowledge 时 |
| `templates/CANDIDATE-TEMPLATE.md` | `knowledge/candidates/<KC-ID>-<slug>.md` | 满足 Candidate 准入四条件时 |

### 2.3 机器 Schema（实例引用，不复制）

| Product Source | 用途 |
|---|---|
| `schemas/*.schema.json`（当前 11 个，以目录实际文件为准） | 结构校验的唯一权威；实例和检查器按版本引用，不在实例内复制副本 |

### 2.4 User-owned 文件（实例创建，产品永不覆盖）

| Instance Path | 创建时机 | 内容 |
|---|---|---|
| `.pks/config.yaml` | B0 | 本地仓库路径映射与 Repository 生命周期注册（`repositories` active/pending；`retired_repositories` 历史身份） |
| `.pks/bootstrap-state.yaml` | B0 | 初始化里程碑 |
| `project/PROFILE.yaml` | B1 | 唯一项目档案（`topology.repositories[].lifecycle_status` 为 Config 生命周期投影） |
| `work/`、`knowledge/`、`memory/` 下全部记录 | 真实任务 | BUG / Feature / Knowledge / Candidate 等 |
| `knowledge/INDEX.md` | 首条 Canonical Knowledge | 只索引 Canonical Owner |
| `skills/` | 项目维护者按需创建 | 项目专属 Agent Skill，由项目维护者管理，产品初始化不自动安装或覆盖 |
| `.pks/id-sequences.yaml`（可选） | 需要本地序号计数时 | 无中央服务的轻量辅助 |

### 2.5 Generated 文件

| Instance Path | 生成器 | 规则 |
|---|---|---|
| `state/ACTIVE-BUGS.md` | 索引生成器 | 只读投影；处理中与处置/重复引用分区 |
| `state/ACTIVE-FEATURES.md` | 索引生成器 | 只读投影 |

### 2.6 本机运行时定位文件

| 位置 | 归属 | 规则 |
|---|---|---|
| .pks/local-paths.yaml | 本机运行时配置（Generated / Local-only） | 由 B0 创建，记录 workspace_root 与共享 Product Runtime 的 product_root；加入实例 .gitignore，不提交到 Project PKS Git。旧 Instance 可通过 pks.py runtime bind --instance <path> 显式补绑；命令仅更新此文件，不修改项目数据。 |

### 2.7 CLI 与运行状态（B09 起不进入实例安装映射）

| 位置 | 归属 | 规则 |
|---|---|---|
| `pks.py`、`requirements.txt`（产品仓库根） | Product Source | 简化初始化 CLI 与依赖清单；只存在于产品仓库，不安装到实例 |
| `<workspace>/.pks-init/`（state.json、staging） | 临时运行状态 | `pks.py init` 的恢复状态与 Clone staging；不属于 Managed / User-owned / Generated 三类实例文件；成功后自动清理，失败时保留供 `--resume`；不进入任何源码仓库与实例 Git |
| `<workspace>/AGENTS.md`、`<workspace>/CLAUDE.md` | Managed（按 2.1） | B09 起 `pks.py init` 经 B0 按"缺失或已引用 PKS 才写入、否则保留并报告 needs_manual_merge"的独占规则处理；CLAUDE.md 仅在入口有效且不存在时创建，已存在永不覆盖 |

## 3. 升级安全规则

1. 升级前列出所有受影响的 Managed 文件及 diff，不静默覆盖。
2. 实例内 Managed 副本与上游源不一致时，先报告差异，由用户决定接受升级或保留本地说明。
3. User-owned 与 Generated 文件不参与 Managed 升级。
4. 当前版本不提供自动升级 CLI；人工流程即可完成上述步骤。Product Runtime 绑定（runtime bind）只建立本机路径，不执行 Managed 文件升级或版本迁移。
