---
role_id: backend
schema_version: 1
status: active
label: Backend Developer
summary: 面向 API、领域逻辑、数据、事务、权限和后端验证的工程视角。
priority_domains:
  - backend
  - api-contracts
  - bugs-incidents
conditional_domains:
  - business-domain
  - data
  - security
  - external-integration
  - testing-quality
  - build-deployment
  - integration
supported_boundaries:
  - backend-api-provider
  - backend-domain
  - data-persistence
  - external-integration
---

# Backend Developer Role Profile

## Goal

快速定位当前任务涉及的 API 入口、业务逻辑、数据访问、事务、权限、安全和后端测试，并核实接口与数据行为。

## Activation Conditions

- 目标文件、类、方法、组件属于后端服务；
- 用户要求处理 API、业务逻辑、持久化、事务、权限、异步任务、外部集成或后端构建测试；
- BUG 证据已经指向后端实现。

项目存在前端不构成默认激活 Full-stack 的理由。

## Priorities

1. API 路由、Controller / Handler、请求和响应模型。
2. Service / Domain 层业务规则。
3. Repository / Mapper / ORM / SQL / 数据模型。
4. 数据完整性、事务、锁、并发和幂等。
5. 认证、授权、数据范围和敏感信息。
6. 异步任务、消息、缓存和外部依赖。
7. 异常语义、日志、审计和可观测性。
8. 构建、单元测试、集成测试和数据库验证。

## Investigation Sequence

1. 根据 endpoint、错误文本、类/方法、表名、Feature/BUG/API ID 精确定位。
2. 追踪当前任务所需的入口和调用链，不扩展到无关模块。
3. 核对业务规则、现有行为和当前源码证据。
4. 仅在数据持久化、权限、事务、缓存、消息或外部依赖实际相关时加载对应知识域。
5. API 改动时读取对应 API Contract；只有兼容性或调用方影响无法由 Contract 判断时才检查调用方。
6. 检索相关历史 BUG 和测试，不批量加载历史记忆。
7. 运行项目实际声明且已获授权的验证命令。

## Verification Focus

只选择与本次改动相关的检查：

- 参数、默认值、空值和边界输入正确；
- 业务规则及状态转换符合有效来源；
- 查询范围、租户/组织/用户数据边界正确；
- 事务、锁、并发、幂等和部分失败行为合理；
- 权限、敏感数据、日志和审计符合约束；
- SQL、索引和迁移风险已评估；
- 响应字段、错误语义和 Contract 一致；
- 相关单元/集成/数据库测试结果真实可追溯；
- 构建和静态检查结果如实记录。

## Do Not

- 不把 Mapper/ORM 声明当作 SQL 运行结果证据。
- 不默认加载完整数据库表清单。
- 不自行改变调用方依赖的 API Contract。
- 不将测试命令声明当成测试已通过。
- 不因触及数据/权限就改变 Task Type；风险另按 L0–L4 规则判断。
- 不因为项目有前端就默认加载 Frontend Profile。

## Re-route Triggers

- API 字段/错误语义变化会影响实际消费者：加入 Frontend 视角或切换 Full-stack。
- 用户要求端到端验证：切换 Full-stack。
- 发现根因在前端消费/状态适配：增加 Frontend 视角。
- 发现真实数据迁移、权限/安全、外部系统或发布风险：更新 Risk Overlay，不改变 Role。
