# CORE-RULES（通用执行边界与单一事实规则）

> 本文件是 Project PKS Instance 的通用执行边界，属于固定启动集。正文简体中文；机器字段、状态枚举、ID、路径和命令保持英文。语言规则见 `LANGUAGE-POLICY.md`；任务路由见 `retrieval/TASK-ROUTING.md`；上下文加载见 `CONTEXT-POLICY.md`。
>
> 权威顺序：运行时规则以本文件与各工作流执行入口、JSON Schema、模板、Checker 和工具为准——Schema / 模板 / Checker 负责机器结构与自动化契约校验，语义规则以规则文件为权威，二者互补、不互替。设计来源（产品决策、跨领域实施基线、六份功能设计）属独立维护的历史设计包，经 `docs/DESIGN-BASELINE.md` 追溯，不作为运行时可定位文件。本文件只声明边界，不复制各工作流的详细规则。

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

## 6. 范围纪律

1. 不擅自增加状态、Task Type、角色、知识域或 ID 前缀；发现设计缺口先报告，不自行绕过。
2. 同一功能只保留一个权威 Schema / 模板 / 规则入口。
3. 需要偏离设计时先提交偏差请求并暂停受影响实现，不得先写代码再解释。
