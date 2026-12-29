# CORE-RULES（通用执行边界与单一事实规则）

> 本文件是 Project PKS Instance 的通用执行边界，属于固定启动集。正文简体中文；机器字段、状态枚举、ID、路径和命令保持英文。语言规则见 `LANGUAGE-POLICY.md`；任务路由见 `retrieval/TASK-ROUTING.md`；上下文加载见 `CONTEXT-POLICY.md`。
>
> 权威顺序：产品 `PRODUCT-DECISIONS.md` > 跨领域实施基线 > 六份功能设计 > 对应 JSON Schema / 模板 / 验收用例。本文件只声明边界，不复制各工作流的详细规则。

## 1. 单一事实来源

| 数据对象 | 唯一路径 | 边界 |
|---|---|---|
| 项目档案 | `project/PROFILE.yaml` | 项目形态、仓库、组件、技术、Capability、全局约束的唯一权威 |
| 本地配置 | `.pks/config.yaml` | 本地仓库路径映射和实例设置；路径相对 Instance Root 解析 |
| 初始化里程碑 | `.pks/bootstrap-state.yaml` | 仅 B0/B1 初始化状态，不存放每次任务状态 |
| 路由计划 | Route Result（临时对象） | 当前任务临时计划，不默认持久化，不写入路由数据库 |
| BUG | `work/bugs/<BUG-ID>-<slug>.md` | 既有行为缺陷事实与处理过程的唯一权威 |
| Feature | `work/features/<FEAT-ID>-<slug>/` | 需求、范围、任务和验收的唯一权威；一 Feature 一份 FEATURE.md + 一份 TASKS.md |
| API Contract | `work/api-contracts/` | 跨组件预期接口约定 |
| ADR | `work/decisions/` | 已接受的技术决策和理由 |
| Integration | `work/integration/` | 真实跨组件联调证据 |
| Handoff | `work/handoffs/` | 会话续接和过程线索，不取代正式工作记录 |
| Canonical Knowledge | `knowledge/domains/<domain-id>/` | 跨任务可复用、具备范围/Owner/证据的稳定事实 |
| Candidate | `knowledge/candidates/` | 待验证主张，不是权威知识，不进入默认启动集 |
| 生成投影 | `state/ACTIVE-BUGS.md`、`state/ACTIVE-FEATURES.md` | 只读投影，禁止手工维护第二份状态 |

规则：

1. 一个事实只有一个权威文件；其他文件通过 ID 和路径引用，不复制第二份权威正文。
2. 正式工作记录只写入 `work/`；不在 `docs/` 下另建平行记录目录。
3. ID 统一由 `project.id` 派生 PROJECT-CODE（去连字符、大写、首字符非 `A`–`Z` 加 `P`、不截断），形状 `^<TYPE>-[A-Z][A-Z0-9]*-[0-9]{3,}$`；序号只增不复用，创建采用独占创建。
4. `task_id` 在所属 Feature 的 `TASKS.md` Frontmatter 内唯一；跨 Feature 引用使用 `(feature_id, task_id)`。

## 2. 状态轴不得混用

- Bootstrap 阶段状态与任务状态分离。
- Knowledge Candidate 只有 `proposed` / `promoted` / `rejected`；审批是事件，不是状态。
- Canonical Knowledge 的 `status`、`verification` 与 Freshness 三轴分离。
- BUG 的生命周期、`verification`、`severity`、`change_class`、`risk_overlay` 分轴记录。
- Feature 的 `lifecycle_status`、派生 `status`、`verification` 分离；`archived` 不等于 verified。
- Task `done` 必须同时满足 `verification.result: Passed`。
- 验收结果只用 `Passed` / `Failed` / `Not Run` / `Blocked`；无真实执行不得 `Passed`，`Skipped` / `Blocked` 不得记为 `Passed`。

## 3. 证据优先，未知保持未知

1. 源码、测试、构建文件、配置和真实运行证据是实现事实的主要依据；业务意图需要明确授权来源。
2. 不把 Agent 推断写成已验证事实；不确定项保留 `inferred` / `pending` / `unknown` 并写明下一步。
3. 发现冲突、缺失或不完整信息时明确报告，不静默猜测。
4. 引用证据给出可定位路径（仓库 ID + 相对路径 + 符号/行）或真实命令输出。

## 4. 渐进初始化与按需披露

1. 知识不完整时可以开始工作；禁止把全量源码扫描、一次性生成全部清单作为前置条件。
2. 每次任务只读取必要上下文；固定启动集由 `CONTEXT-POLICY.md` 唯一声明。
3. 初始化中断可恢复、重复运行幂等；不覆盖用户已有内容。
4. 普通任务不强制建立 Candidate 或生成知识治理报告。

## 5. 安全与授权边界

1. 不读取 `.env`、私钥、凭据文件内容；不写入真实凭据、Token、Cookie、个人敏感信息或未脱敏生产数据。
2. 生产数据变更、生产部署、不可逆操作、外部系统写入必须取得明确用户授权；`risk_overlay: L4` 是风险标记，不构成执行授权。
3. 不向业务源码仓库写入 PKS 管理文件；Workspace Root 薄入口只在用户明确同意后创建。
4. ADR `accepted` 不自动授权修改生产数据。
5. 删除操作采用“先预检、再授权、后执行”：
   - 任何文件或目录删除前，必须明确精确目标和任务范围，并调用 `pks safety delete-check`；目标必须属于当前 Instance 注册的 Active Source Repository，且严格位于本次任务的 `--scope` 内。
   - 预检返回 `approval_required` 只代表路径与内容检查通过，不代表用户已授权；除用户已经明确要求删除同一精确路径外，必须先向用户展示目标、递归范围、文件数量、大小和 Git 未提交状态，再取得明确授权。
   - 目录删除必须显式使用 `--recursive` 进行预检；批量或递归删除必须逐项列出目标和影响，不得用通配符扩大范围。目标目录包含受保护文件、Git 元数据、链接或 Junction 时阻断。
   - 删除涉及 Git 已修改、未跟踪或尚未提交的文件时，必须提醒用户并取得明确授权；不得用 `git clean`、`git reset --hard`、宽范围 `git restore` 等命令绕过预检。
6. 永久禁止 Agent 删除磁盘/文件系统根目录、操作系统目录、系统盘根、Program Files / ProgramData、用户主目录本身，以及任何包含这些路径的上级目录；不得通过更换命令、脚本、通配符或符号链接绕过。
7. 永久保护 PKS Product Repository、Project PKS Instance、Workspace 根目录、Source Repository 根目录、`.git`、`.pks`、`.pks-workspace.yaml`、`.gitignore`、`AGENTS.md`、`CLAUDE.md`、`.env*`、`.ssh`、`.aws`、`.azure`、`.kube`、`.gnupg`、`.docker`、私钥、证书密钥库和凭据文件。预检阻断后不得自行覆盖保护规则。
8. 不得把“清理”“整理”“修复”理解为删除授权。用户没有明确要求删除时，优先提出候选清单；范围不清楚、产品规则缺失或预检无法完成时，一律停止删除并向用户说明。
9. `pks safety delete-check` 是只读预检，不执行删除，也不是操作系统级沙箱。Agent 不得绕过它直接执行宽范围删除命令；外部 Harness / Shell 若具备权限限制能力，应继续使用最小权限与沙箱。

## 6. 范围纪律

1. 不擅自增加状态、Task Type、角色、知识域或 ID 前缀；发现设计缺口先报告，不自行绕过。
2. 同一功能只保留一个权威 Schema / 模板 / 规则入口。
3. 需要偏离设计时先提交偏差请求并暂停受影响实现，不得先写代码再解释。

## 10. Instance Upgrade（受控升级）

1. 用户明确要求升级 PKS Instance 时，才运行产品 CLI 的 `instance upgrade`；不在普通开发任务或每次会话启动时自动检查、下载或升级。
2. 从本 Instance 的 `.pks/local-paths.yaml` 读取 `product_root`，并使用该 Product Runtime 执行只读预检：`python <product_root>/pks.py instance upgrade --instance <Instance Path>`。
3. 预检会检查产品版本、升级协议、Config Schema、受管文件基线和文件差异。只有明确授权后才添加 `--yes` 执行。
4. 受管文件缺少可信基线或已被本地修改时，默认保留；只有用户逐文件明确接受后，才可通过重复传入 `--accept-managed <相对路径>` 覆盖对应文件。
5. 升级器不得删除旧受管文件，不得覆盖 PROFILE、Repository 配置、BUG、Feature、Task、Knowledge、Skill 或其他项目自有数据。升级前备份；写入或校验失败必须回滚。
6. 版本或升级协议超出当前兼容范围、Config Schema 校验失败、Instance Git 边界不合法或路径不安全时，停止升级并报告原因；不得绕过阻断继续复制文件。
