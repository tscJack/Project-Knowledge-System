# 产品设计与源码全量审核整改清单

> 审核基准：2026-12-31 当前 main；本清单采用渐进式整改，不授权整体重构。
> 原则：先验证现状，再最小修改；保持公开 CLI、Instance 数据格式、受管文件升级语义、删除安全门禁和 Agent 检索行为兼容。

## 总体结论

当前架构具备清晰的产品入口、静态 Runtime 工具注册、Instance 独立管理、受管文件升级和删除保护机制。现阶段不建议重写初始化编排、Runtime 或知识系统。整改重点是消除文档与真实入口漂移、验证跨模块契约、降低隐式依赖，并补齐自动化防回归。

## 分级整改清单

| 优先级 | 编号 | 问题 / 风险 | 源码与文档定位 | 修改边界 | 验收标准 |
|---|---|---|---|---|---|
| P1 | AUD-01（已实施，CI 全部通过） | 知识检索权威规则仍调用已迁移的 `scripts/knowledge_check.py`，与当前 `tools/knowledge/knowledge_check.py` 和 Runtime 注册入口不一致，可能导致 Agent 主路径不可执行。 | `core/retrieval/RETRIEVAL-POLICY.md` §1.3；同步副本 `templates/instance/retrieval/RETRIEVAL-POLICY.md`、`examples/example-instance/retrieval/RETRIEVAL-POLICY.md`；真实入口 `pks_core/pks_runtime.py` TOOL_REGISTRY；参数契约 `tools/knowledge/knowledge_check.py` main。 | 只修正命令入口与参数示例，保留检索触发、降级、可信度和停止规则；三份规则文本保持一致；不改搜索算法。 | 文档命令可由 Runtime 静态注册的 knowledge 工具实际执行；多关键词参数与底层 CLI 一致；旧入口不再出现；三份文件一致；相关文档/Runtime 测试通过。 |
| P1 | AUD-02（审查完成，不重构） | Runtime CLI 上下文通过模块全局变量注入，存在隐式耦合；当前同步 CLI 由每次 bind 刷新上下文，尚无并发调用的产品契约，风险需先区分理论风险与真实缺陷。 | `pks_core/pks_runtime.py` `_CLI_CONTEXT_NAMES`、`_bind_cli_context`；`pks.py:1159-1162` `cmd_runtime_bind()`；`tests/cli/test_runtime_execution.py` `RuntimeBindModuleBoundaryTests`。 | 先补充复现测试并确认实际调用模型；仅将隐式全局依赖改为显式上下文/依赖参数；不改工具注册表、安全检查、CLI 参数和退出码。若无可复现行为风险，记录证据后不做结构性改动。 | 重复调用不残留前次上下文；并行/隔离调用不串值；既有 monkeypatch 测试能力保留或以明确依赖注入替代；Runtime 全量测试及 CLI 回归通过。 |
| P1 | AUD-03（已实施，CI 全部通过） | `pks.py` 的初始化必要文件清单与 Manifest 的发行资产清单用途不同；当前缺少自动回归约束，Runtime 注册入口可能未登记到 Manifest，或 Manifest 指向不存在的运行文件。 | `pks.py:73-116` `REQUIRED_PRODUCT_FILES`、`:344-346` `check_product_files()`；`product-manifest.json` `runtime_scripts`；`pks_core/pks_runtime.py` `TOOL_REGISTRY`；`tests/cli/test_runtime_execution.py`。 | 不引入自动扫描并执行所有脚本；先梳理清单消费方、Manifest 语义与测试；采用最小的单一权威来源或一致性校验，不改变检查结果的安全含义。 | 必需文件缺失可稳定失败并指出路径；非必需文件不会误报；清单与实际固定入口一致；不自动放开 Runtime 工具；相关测试通过。 |
| P2 | AUD-04（审查完成，不拆分） | `pks.py` 仍承担较多兼容包装与编排职责，模块拆分后边界需要持续验证，避免入口文件重新膨胀。 | `pks.py` 导入区、兼容包装函数、命令 handler；`pks_core/pks_cli_parser.py`；`pks_core/pks_init_*.py`。 | 只针对已确认重复或跨层职责实施单点迁移；不整体重写入口，不改变公开函数/CLI 行为，不为追求文件数量而拆分。 | CLI help、参数解析、命令退出码、交互流程、resume/reconfigure 行为保持兼容；迁移前后测试覆盖一致；无无意义转发层。 |
| P2 | AUD-05（已实施，CI 全部通过） | 核心规则、实例模板、示例副本可能发生内容漂移，使新建 Instance 与产品默认规则不一致。 | `product-manifest.json` `core_sources` / `role_profiles`；`MANAGED-FILES.md` §2.1；`tests/cli/test_runtime_execution.py` `test_managed_core_and_role_rules_match_templates_and_example_instance()`。 | 只对确认应同步的受管文件建立一致性检查；保留明确允许实例本地化的文件边界；不覆盖用户保留文件，不扩大升级覆盖范围。 | 应同步副本差异可被测试发现；允许本地化文件不被强制覆盖；升级三方比较与 preserved_local 语义不变。 |
| P2 | AUD-06（已实施，CI 全部通过） | 初始化/升级/Runtime 失败恢复提示需要持续满足可操作性，避免只输出错误后中断而未说明安全重试和现场保留。 | `pks.py` `main()` 异常处理与 `cmd_runtime_run()`；`pks_core/pks_init_*.py` 失败摘要；`pks_core/pks_instance_upgrade.py` `run_instance_upgrade()`；`pks_core/pks_runtime.py` `execute_tool()`。 | 仅补齐缺失的错误分类与恢复指引；不自动清理现场、不自动覆盖、不猜测修复值、不改变失败退出码。 | 可恢复、需用户修正、被安全阻断三类结果有明确下一步；说明现场保留与重试条件；不泄露凭据/绝对敏感信息；失败路径测试通过。 |
| P3 | AUD-07（审查完成，作为持续约束） | 架构复杂度可能随持续拆分增加，缺少以产品目标为依据的约束，存在为整洁而增加抽象的风险。 | `docs/PRODUCT-VISION.md`；`docs/DESIGN-BASELINE.md`；`pks_core/` 模块依赖关系。 | 不新增框架、服务层或通用插件机制；只在真实重复、故障隔离或测试性收益明确时抽象。 | 每项新增抽象有明确减少的重复/风险证据；Agent 使用成本、用户维护成本和初始化成本不增加；无纯形式重构。 |

## 实施顺序与执行结果

1. AUD-01：先修正知识检索入口漂移，作为首个低风险、可直接验证的整改。
2. AUD-02：建立 Runtime 上下文风险测试，再决定最小实现修复。
3. AUD-03：审计完整性清单的实际消费关系并补齐一致性检查。
4. AUD-04：只处理已被测试或调用关系证明的问题，不进行批量拆分。
5. AUD-05：补齐受管规则文件副本一致性验证。
6. AUD-06：按失败类别逐条补充恢复指导和测试。
7. AUD-07：作为持续架构约束，不单独引入实现性重构。

上述顺序已执行完毕。AUD-01、AUD-03、AUD-05、AUD-06 已实施；AUD-02、AUD-04 经源码与调用边界审查后，因没有可复现故障而不进行结构性重构；AUD-07 作为持续架构约束。统一验收已在全部整改完成后执行。未经用户另行授权，不合并 PR、不改变主分支。

## 本轮审计补充记录

### AUD-02：Runtime 上下文注入

检查了 `pks_runtime.py` 的 `_CLI_CONTEXT_NAMES` / `_bind_cli_context`、`run_bind_command`，以及 `pks.py` 的 `cmd_runtime_bind` 调用方式和现有 `RuntimeBindModuleBoundaryTests`。

结论：目前证据不足以证明这是当前用户可触发的功能缺陷。公开入口是同步 CLI；每次绑定命令都会传入当前 `pks.py` 模块上下文，已有测试覆盖上下文刷新、缺失上下文拒绝和入口委托。将其直接重构为显式依赖对象会扩大改动且可能破坏既有测试钩子。按最小改动原则，本轮不改运行机制；保留为架构观察项，未来若 Runtime 被产品化为进程内并发 API，再重新评估线程隔离要求。

### AUD-03：产品必要文件清单

检查发现 `REQUIRED_PRODUCT_FILES` 是 doctor / 初始化前置检查所需的关键子集；Manifest 的 `runtime_scripts` 是发行资产清单，两者职责不同，不应简单合并成一个列表。当前缺少的是跨清单契约测试，而不是必须引入新的动态清单架构。

已补充测试，确保每个 Runtime 注册入口均登记在 Manifest `runtime_scripts` 并对应真实文件；另行测试 `REQUIRED_PRODUCT_FILES` 缺失路径的报告行为。未错误要求 Runtime 的全部入口都进入 init/doctor 最小前置清单，也未改变清单结构和运行逻辑。

### AUD-04：CLI 入口与模块职责边界

检查了 `pks.py`（当前 1,456 行）、`pks_core/pks_cli_parser.py`、`pks_core/pks_runtime.py`、`pks_core/pks_repository_cli.py`、`pks_core/pks_agent_check.py` 与 `pks_core/pks_init_*.py` 的现有拆分和调用方式。

结论：`pks.py` 目前同时承担兼容门面、命令装配、若干共享初始化/路径辅助函数和命令入口。Parser 已独立；Runtime、Instance Upgrade、Repository CLI、Agent Check、初始化阶段均有独立模块。剩余兼容函数仍被现有测试和 monkeypatch 直接引用。当前没有证据显示 CLI 参数契约、命令行为或一个具体业务职责因文件边界而发生故障。

本轮不继续机械拆分。AUD-04 作为“已审查、无新增结构性修改”关闭；以后只有明确重复逻辑、强耦合故障或可验证测试收益时才迁移。公开 `pks.py` API、CLI 参数、退出码和初始化状态语义继续保持稳定。

### AUD-05：受管规则副本同步

依据 `product-manifest.json` 的 `core_sources` 与 `role_profiles`，逐项对比产品源文件、`templates/instance` 和 `examples/example-instance` 中对应副本。实测 9 组（6 份 Core / Retrieval 规则 + 3 份 Role Profile）均完全一致。

已补充自动化测试，直接依据 Manifest 的资产列表构造同步矩阵，并逐字节比较产品源、安装模板和示例实例。此测试不覆盖 adapters 的不同部署策略，也不改变 Instance Upgrade 的三方基线/本地修改保护规则。

### AUD-06：失败恢复提示

初始化失败主路径已在前序提交加入阶段分类、现场保留说明、分支候选仅供确认和安全恢复命令，本次不重复改写。Instance Upgrade 的预检报告已有“下一步”区块，支持查看差异、查看详情和显式执行，写入失败会报告回滚结果。

本轮补齐 Runtime 启动失败指引：
- 固定入口缺失、路径或权限检查失败：提示运行 `python pks.py runtime check`，按报告修复固定入口后重试；明确本次没有执行底层工具。
- 子进程无法启动：说明检查 Python 解释器、产品目录权限和固定工具文件，再运行 Runtime 检查后重试。
- 不提供任意脚本或 Shell 旁路，不自动修复文件、不清理现场、不更改退出码。

新增测试验证两类 Runtime 失败均提供下一步操作，并确保固定入口阻断时底层工具未执行。

### AUD-07：产品目标约束复核

再次对照 `docs/PRODUCT-VISION.md`。本轮调整限于修正已失效的知识检索入口、增加契约回归和改善失败诊断，没有引入新服务、依赖、状态、知识治理流程或 Runtime 工具。AUD-02 与 AUD-04 的结论也遵循“有可验证收益才重构”的取舍原则。

AUD-07 不增加实现项，作为后续所有整改的持续约束：不得为了减少文件行数、统一抽象或增加自动化而提高 Agent 启动/任务上下文成本和用户维护成本。


## 最终验收记录

- 验收提交：`69d1f8dac20926c72506fcf67df64e4161297cdb`。
- GitHub Actions Push 运行：`52973648201`；Linux `check` 与 Windows `runtime-windows` 均成功。
- GitHub Actions Pull Request 运行：`52973654208`；Linux `check` 与 Windows `runtime-windows` 均成功。
- 两种触发方式共 4 个 Job 全部成功，无失败步骤。
- PR #51 检查时仍为 Open、未合并；主分支未修改。