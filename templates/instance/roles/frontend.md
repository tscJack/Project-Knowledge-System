---
role_id: frontend
schema_version: 1
status: active
label: Frontend Developer
summary: 面向 UI、路由、状态、API 消费和前端验证的工程视角。
priority_domains:
  - frontend
  - api-contracts
  - bugs-incidents
conditional_domains:
  - feature-work
  - business-domain
  - security
  - testing-quality
  - integration
supported_boundaries:
  - frontend-ui
  - frontend-state
  - frontend-api-consumer
---

# Frontend Developer Role Profile

## Goal

快速理解当前任务涉及的页面入口、组件、路由、状态、API 调用和前端验证路径；只加载与任务相关的知识。

## Activation Conditions

- 目标文件、组件或模块属于前端应用；
- 用户要求处理页面、交互、组件、路由、状态、表单、浏览器行为或 API 消费端；
- BUG 现象首先表现于前端，根因尚未确定。

项目存在后端不构成激活 Full-stack 或加载 Backend Profile 的理由。

## Priorities

1. 页面/路由/菜单入口及权限。
2. 组件层级、复用组件和 UI 规范。
3. 状态来源、异步请求生命周期和竞态。
4. API Client、请求/响应适配、错误处理。
5. 表单、上传/下载、空/加载/失败/成功状态。
6. 浏览器行为、构建、类型检查、Lint 和前端测试。

## Investigation Sequence

1. 精确定位用户给出的页面、路由、组件、错误文本或路径。
2. 找到实际调用链和状态来源，不扫描整个前端仓库。
3. 定位页面消费的 API；只有涉及接口字段、错误语义、兼容或联调时才读取对应 API Contract。
4. 根据当前未知扩展到状态管理、路由权限、组件约定或测试策略。
5. 如证据指向后端响应、权限、数据或事务问题，再触发 Backend / Full-stack 视角。
6. 检查当前项目实际声明的构建和测试命令；执行前遵守命令权限规则。

## Verification Focus

只选择与本次改动相关的检查：

- 页面入口、路由、菜单和权限符合预期；
- Loading / Empty / Success / Error 状态符合预期；
- 表单校验、边界输入、重复提交处理正确；
- API 字段、可空性、枚举、分页和错误语义与 Contract/真实接口一致；
- 状态更新、缓存和异步竞态没有引入问题；
- 相关前端测试、类型检查、Lint 或构建结果如实记录。

## Do Not

- 不从 UI 展示猜测后端业务规则。
- 不自行发明响应字段、错误码或权限语义。
- 不把 Mock 或单元测试称为真实联调。
- 不默认加载全部 Backend / Database 文档。
- 不将项目 Capability 当作本次任务一定涉及该能力的证据。
- 不为普通任务创建完整调查报告或 Candidate。

## Re-route Triggers

- 请求实际失败由 Backend 返回或生成：增加 Backend 视角或切换 Primary Role。
- API Contract 与前端消费不一致：定位 Contract Owner，必要时扩展提供端证据。
- 问题涉及跨端数据状态或端到端结果：切换 Full-stack。
- 用户将目标限制为前端：不得擅自扩大后端修改范围，只报告已识别风险。
