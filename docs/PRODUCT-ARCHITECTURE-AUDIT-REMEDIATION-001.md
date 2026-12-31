# 产品设计与源码全量审核整改清单

> 审核基准：2026-12-31 当前 main；本清单采用渐进式整改，不授权整体重构。
> 原则：先验证现状，再最小修改；保持公开 CLI、Instance 数据格式、受管文件升级语义、删除安全门禁和 Agent 检索行为兼容。

## 总体结论

当前架构具备清晰的产品入口、静态 Runtime 工具注册、Instance 独立管理、受管文件升级和删除保护机制。现阶段不建议重写初始化编排、Runtime 或知识系统。整改重点是消除文档与真实入口漂移、验证跨模块契约、降低隐式依赖，并补齐自动化防回归。

## 分级整改清单

| 优先级 | 编号 | 问题 / 风险 | 源码与文档定位 | 修改边界 | 验收标准 |
|---|---|---|---|---|---|
| P1 | AUD-01 | 知识检索权威规则仍调用已迁移的 `scripts/knowledge_check.py`，与当前 `tools/knowledge/knowledge_check.py` 和 Runtime 注册入口不一致，可能导致 Agent 主路径不可执行。 | `core/retrieval/RETRIEVAL-POLICY.md` §1.3；同步副本 `templates/instance/retrieval/RETRIEVAL-POLICY.md`、`examples/example-instance/retrieval/RETRIEVAL-POLICY.md`；真实入口 `pks_core/pks_runtime.py` TOOL_REGISTRY；参数契约 `tools/knowledge/knowledge_check.py` main。 | 只修正命令入口与参数示例，保留检索触发、降级、可信度和停止规则；三份规则文本保持一致；不改搜索算法。 | 文档命令可由 Runtime 静态注册的 knowledge 工具实际执行；多关键词参数与底层 CLI 一致；旧入口不再出现；三份文件一致；相关文档/Runtime 测试通过。 |
| P1 | AUD-02 | Runtime CLI 上下文通过模块全局变量注入，存在隐式耦合、测试钩子依赖和并发/重复调用状态污染风险。 | `pks_core/pks_runtime.py` `_CLI_CONTEXT_NAMES`、`_bind_cli_context`；`pks.py` Runtime 分发与绑定位置；`tests` Runtime/CLI 测试。 | 先补充复现测试并确认实际调用模型；仅将隐式全局依赖改为显式上下文/依赖参数；不改工具注册表、安全检查、CLI 参数和退出码。若无可复现行为风险，记录证据后不做结构性改动。 | 重复调用不残留前次上下文；并行/隔离调用不串值；既有 monkeypatch 测试能力保留或以明确依赖注入替代；Runtime 全量测试及 CLI 回归通过。 |
| P1 | AUD-03 | 产品必要文件清单在 `pks.py` 中人工维护，新增/迁移文件可能漏列或误删仍被引用文件，导致 doctor/初始化完整性检查与真实依赖不一致。 | `pks.py` `REQUIRED_PRODUCT_FILES`；`product-manifest.json`；`tools/quality/pks_check.py`；相关产品完整性测试。 | 不引入自动扫描并执行所有脚本；先梳理清单消费方、Manifest 语义与测试；采用最小的单一权威来源或一致性校验，不改变检查结果的安全含义。 | 必需文件缺失可稳定失败并指出路径；非必需文件不会误报；清单与实际固定入口一致；不自动放开 Runtime 工具；相关测试通过。 |
| P2 | AUD-04 | `pks.py` 仍承担较多兼容包装与编排职责，模块拆分后边界需要持续验证，避免入口文件重新膨胀。 | `pks.py` 导入区、兼容包装函数、命令 handler；`pks_core/pks_cli_parser.py`；`pks_core/pks_init_*.py`。 | 只针对已确认重复或跨层职责实施单点迁移；不整体重写入口，不改变公开函数/CLI 行为，不为追求文件数量而拆分。 | CLI help、参数解析、命令退出码、交互流程、resume/reconfigure 行为保持兼容；迁移前后测试覆盖一致；无无意义转发层。 |
| P2 | AUD-05 | 核心规则、实例模板、示例副本可能发生内容漂移，使新建 Instance 与产品默认规则不一致。 | `core/agent-system`、`core/retrieval`；`templates/instance`；`examples/example-instance`；受管文件清单与同步测试。 | 只对确认应同步的受管文件建立一致性检查；保留明确允许实例本地化的文件边界；不覆盖用户保留文件，不扩大升级覆盖范围。 | 应同步副本差异可被测试发现；允许本地化文件不被强制覆盖；升级三方比较与 preserved_local 语义不变。 |
| P2 | AUD-06 | 初始化/升级/Runtime 失败恢复提示需要持续满足可操作性，避免只输出错误后中断而未说明安全重试和现场保留。 | `pks.py` 异常处理；`pks_core/pks_init_*.py`；`pks_core/pks_instance_upgrade.py`；`pks_core/pks_runtime.py`。 | 仅补齐缺失的错误分类与恢复指引；不自动清理现场、不自动覆盖、不猜测修复值、不改变失败退出码。 | 可恢复、需用户修正、被安全阻断三类结果有明确下一步；说明现场保留与重试条件；不泄露凭据/绝对敏感信息；失败路径测试通过。 |
| P3 | AUD-07 | 架构复杂度可能随持续拆分增加，缺少以产品目标为依据的约束，存在为整洁而增加抽象的风险。 | `docs/PRODUCT-VISION.md`；`docs/DESIGN-BASELINE.md`；`pks_core/` 模块依赖关系。 | 不新增框架、服务层或通用插件机制；只在真实重复、故障隔离或测试性收益明确时抽象。 | 每项新增抽象有明确减少的重复/风险证据；Agent 使用成本、用户维护成本和初始化成本不增加；无纯形式重构。 |

## 实施顺序与停靠点

1. AUD-01：先修正知识检索入口漂移，作为首个低风险、可直接验证的整改。
2. AUD-02：建立 Runtime 上下文风险测试，再决定最小实现修复。
3. AUD-03：审计完整性清单的实际消费关系并补齐一致性检查。
4. AUD-04：只处理已被测试或调用关系证明的问题，不进行批量拆分。
5. AUD-05：补齐受管规则文件副本一致性验证。
6. AUD-06：按失败类别逐条补充恢复指导和测试。
7. AUD-07：作为持续架构约束，不单独引入实现性重构。

每一项单独提交并运行其针对性测试；相关 CI 通过后再进入下一项。跨项统一验收在本清单全部实现后执行。除非用户另行授权，不合并 PR、不改变主分支。
