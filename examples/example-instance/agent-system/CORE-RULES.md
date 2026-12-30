# CORE-RULES（通用执行边界与单一事实规则）

> 本文件是 Project PKS Instance 的通用执行边界，属于固定启动集。正文简体中文；机器字段、状态枚举、ID、路径和命令保持英文。语言规则见 `LANGUAGE-POLICY.md`；任务路由见 `retrieval/TASK-ROUTING.md`；上下文加载见 `CONTEXT-POLICY.md`。
>
> 权威顺序：运行时规则以本文件与各工作流执行入口、JSON Schema、模板、Checker 和工具为准——Schema / 模板 / Checker 负责机器结构与自动化契约校验，语义规则以规则文件为权威，二者互补、不互替。本文件只声明边界，不复制各工作流的详细规则。

## 产品规则与 Instance 本地扩展

`agent-system/CORE-RULES.md` 是 PKS 产品管理的通用安全与执行规则，随产品版本升级。Instance 可选创建 `agent-system/CORE-RULES.local.md` 保存项目专属补充规则；该文件由项目维护者管理，不属于产品 Managed 文件，升级不得覆盖或删除。

本地扩展只能增加项目事实、约束和偏好，不得覆盖、削弱、豁免或绕过本文件中的任何产品规则。发生冲突时始终以本文件为准，并向用户报告冲突。不得通过在本地文件中重述或改写产品规则来改变其含义。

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
2. 正式工作记录只写入 `work/`；不在 `docs/` 下另建平行记录目录。正式工作记录（BUG / Feature / ADR / Knowledge 等）是所属工作流的必要产出，不属于"普通文档"；文档创建限制只约束额外说明性或重复性文件，不得用于跳过正式记录。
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
7. 永久保护 PKS Product Repository、Project PKS Instance、Workspace 根目录、Source Repository 根目录、`.git`、`.pks`、`.pks-workspace.yaml`、`.gitignore`、`AGENTS.md`、`CLAUDE.md`、`agent-system/CORE-RULES.md`、`agent-system/CORE-RULES.local.md`、`agent-system/CONTEXT-POLICY.md`、`agent-system/LANGUAGE-POLICY.md`、`agent-system/KNOWLEDGE-LIFECYCLE.md`、`retrieval/TASK-ROUTING.md`、`retrieval/RETRIEVAL-POLICY.md`、`.env*`、`.ssh`、`.aws`、`.azure`、`.kube`、`.gnupg`、`.docker`、私钥、证书密钥库和凭据文件。预检阻断后不得自行覆盖保护规则。
8. 不得把“清理”“整理”“修复”理解为删除授权。用户没有明确要求删除时，优先提出候选清单；范围不清楚、产品规则缺失或预检无法完成时，一律停止删除并向用户说明。
9. `pks safety delete-check` 是只读预检，不执行删除，也不是操作系统级沙箱。Agent 不得绕过它直接执行宽范围删除命令；外部 Harness / Shell 若具备权限限制能力，应继续使用最小权限与沙箱。

## 6. 范围纪律

1. 不擅自增加状态、Task Type、角色、知识域或 ID 前缀；发现设计缺口先报告，不自行绕过。
2. 同一功能只保留一个权威 Schema / 模板 / 规则入口。
3. 需要偏离设计时先提交偏差请求并暂停受影响实现，不得先写代码再解释。

## 7. 收尾 Profile Impact Check

Feature / BUG 收尾（Knowledge Closeout 之后）执行一次轻量检查：本次任务是否改变了 `project/PROFILE.yaml` 记录的项目级事实。这是收尾判断步骤，不是独立工作流：不重新执行 B1，不重建 Profile，不新增脚本、Schema 或状态。

三种结果与处理：

1. **No Impact**（普通任务最常见）：不修改 PROFILE.yaml，不更新 `meta.updated_at`，不创建额外 Profile 记录，正常完成收尾。
2. **Impact Detected**：只更新受影响字段——保留其余字段；更新对应 Evidence（kind/path/observed_at 按 `schemas/project-profile.schema.json`）；Status 按证据设置（仅用户明确确认用 `user_confirmed`，真实配置/源码观察用 `observed`，证据不足保持 `unknown`，不把推断写成已确认）；关闭已解决的对应 Unknown（不新增临时疑问）；更新 `meta.updated_at`；用现有 Schema / Checker 验证。禁止整文件重建。
3. **Uncertain**：保留原值与原有状态，不静默覆盖 `user_confirmed` 内容；必要时按 Schema 更新相应 Unknown 并向用户报告待确认项，不为消除 Unknown 数量而推测补全。

应更新的项目级事实（仅限长期事实）：仓库增减、仓库长期职责变化、`project.shape` 演进、主要语言/框架引入或移除、Build/Test/Lint 命令长期变化、新的项目级能力、全局约束变化、用户确认的用途/生命周期、原有事实被证实错误。分支只在长期跟踪分支语义实际变化且有证据时更新，临时 Feature/修复分支不更新。

不更新（按既有机制记入 Feature / BUG / Knowledge 即可）：普通页面、组件、CRUD 接口、局部字段或样式修改、临时脚本、一次性技术实现。功能新增不等于 Capability 变化：只有形成项目级、长期有效且已有证据的通用能力才更新 `capabilities`。

边界：本检查只判断项目级事实变化；不为记录 Profile 修改创建 Candidate、Feature 或 BUG；Profile 不是开发日志，也不替代 Canonical Knowledge。Quick Change 不强制走完整流程，但实际改变项目级命令、全局框架配置等事实时仍应更新受影响字段。

## 8. Repository 生命周期边界

1. `repository_id` 是稳定身份，`path` 是可变位置：Move / Restore 不改变 Repository ID，Retired Repository ID 不得被其他 Repository 复用。
2. Retired Repository 仅供历史追溯：历史 BUG / Feature / Task / Knowledge 引用继续有效；不得把 Retired Repository 作为新开发任务的目标仓库，也不因历史记录引用 Retired Repository 而否定历史记录有效性。
3. Pending Revalidation Repository 尚未完成 B1 核验，不得用于正常代码修改、构建和部署；仅可被解析与核验。
4. 使用 Profile 中的 Components、Technology、Commands 和 Capability 时，必须检查其 Repository Scope 与失效标记：仅属于 Retired / Pending Repository 或最近 B1 核验未再观察到的条目不得推荐为当前可用；多仓库共享事实保留其仍然有效的 Active Scope。
5. Remove 只解除 Repository 与当前 Project PKS Instance 的关联，不删除源码目录、Git 数据、历史记录或实例；路径暂时不可解析不等于用户移除。


## 9. Product Runtime 定位与调用

1. Product Runtime 是共享的 PKS 产品源码库；Project PKS Instance 只保存项目知识和本机定位，不复制整套产品脚本。
2. 只有确实需要调用 PKS 自动化脚本或 Checker 时，才读取本 Instance 的 `.pks/local-paths.yaml` 中的 `product_root`；不得把它加入每次会话的默认启动读取集。
3. 对五个已注册的日常工作流工具（`route`、`bug`、`feature`、`knowledge`、`check`），统一使用 `python <product_root>/pks.py runtime run <Tool ID> ...`；按底层工具契约显式传入当前 Instance 路径。Runtime 只做固定工具分发和参数转发，不替代底层工作流。
4. 需要了解工具能力或参数时运行 `python <product_root>/pks.py runtime describe <Tool ID> --json`；BUG / Feature 可追加子命令（例如 `runtime describe bug create --json`）。参数契约直接来自底层 CLI 的 `argparse --help`，不要复制维护第二份参数表。需要确认可用工具时运行 `runtime list`；Runtime 入口异常或产品更新后可运行只读检查 `runtime check`，不要在每个任务开始时重复检查。
5. 旧 `pks.py workflow <tool>` 入口继续兼容；新规则优先使用 `runtime run`。Runtime 只接受静态注册的 Tool ID，不接受任意脚本路径或 Shell 命令。
6. Runtime 不会注入 `--yes`、确认参数或授权。写入、状态转换、升级和其他高风险操作必须继续遵循对应底层工作流的准入和用户授权门禁；不得为了绕过阻断改用其他命令。
7. 不在 Runtime 注册表中的专用维护操作，继续使用相应产品规则明确指定的独立命令；不得把它们伪装成 Runtime 工具，也不得向 `runtime run` 传入脚本路径。
8. `product_root` 缺失或无效时停止 PKS 工具调用，不扫描磁盘、不猜测其他安装目录；提示用户使用当前 PKS 产品源码库执行 `pks.py runtime bind --instance <Instance Path>`。
9. 不把 Product Runtime 脚本复制到 Instance 或业务源码仓库；产品工具更新由共享产品源码库统一提供。Runtime 检查只验证本地注册表和脚本入口，不能证明 Agent / Harness 在运行时实际读取了规则。

## 10. Instance Upgrade（受控升级）

1. 用户明确要求升级 PKS Instance 时，才运行产品 CLI 的 `instance upgrade`；不在普通开发任务或每次会话启动时自动检查、下载或升级。
2. 从本 Instance 的 `.pks/local-paths.yaml` 读取 `product_root`，并使用该 Product Runtime 执行只读预检：`python <product_root>/pks.py instance upgrade --instance <Instance Path>`。
3. 预检会检查产品版本、升级协议、Config Schema、受管文件基线和文件差异。只有明确授权后才添加 `--yes` 执行。
4. 受管文件缺少可信基线或已被本地修改时，默认保留；只有用户逐文件明确接受后，才可通过重复传入 `--accept-managed <相对路径>` 覆盖对应文件。
5. 升级器不得删除旧受管文件，不得覆盖 PROFILE、Repository 配置、BUG、Feature、Task、Knowledge、Skill 或其他项目自有数据。升级前备份；写入或校验失败必须回滚。
6. 版本或升级协议超出当前兼容范围、Config Schema 校验失败、Instance Git 边界不合法或路径不安全时，停止升级并报告原因；不得绕过阻断继续复制文件。
