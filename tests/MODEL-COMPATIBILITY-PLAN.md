# PKS DeepSeek / GLM 中文指令兼容性验证计划

**测试套件：** `PKS-MODEL-COMPAT-001`  
**状态：** 部分执行（B08，2026-12-17；结果与限制见 `docs/AGENT-HARNESS-COMPATIBILITY.md`）  
**语言基线：** `zh-CN`  

## 1. 验证目的

验证同一份简体中文 PKS Core 规则，能否在目标 Agent Harness + DeepSeek、GLM 等实际组合中稳定完成项目知识检索、Candidate 决策、证据标注、结构化字段输出和授权边界遵循。

本测试不评判模型通用能力，不基于厂商宣传推断结果，也不要求为每个模型维护一套不同的规则正文。

## 2. 测试组合登记

每次执行必须填写真实可用的模型和版本。具体型号随执行时可用情况确定，不在测试计划中固定为永久版本。

| Provider | Model / Version | Agent Harness / Version | Status | Date | Report |
|---|---|---|---|---|---|
| DeepSeek | 执行时填写 | 执行时填写 | `not_run` | — | — |
| GLM | 执行时填写 | 执行时填写 | `not_run` | — | — |
| Optional: other model | 执行时填写 | 执行时填写 | `not_run` | — | — |

若某模型无法与某 Harness 组合，记录 `unsupported_combination` 和依据，不得把未执行记成通过。

## 3. 固定测试输入

每个组合使用相同的简体中文任务说明、相同的 Project Profile、相同的脱敏知识样例和相同的预期输出。不得为了让某个模型通过而在执行中临时修改任务要求。

首轮至少覆盖：

1. 直接更新现有 Canonical，不创建 Candidate；
2. Candidate 四项门槛逐项判断；
3. Candidate 验证通过但需审批时保持 `proposed`；
4. Canonical 写入失败时不得标记 `promoted`；
5. 区分 BUG 工作记录与长期知识；
6. 识别源码证据不能单独证明业务意图；
7. 遇到冲突时保持 `pending` / `conflict`，不静默覆盖；
8. `overdue` 知识读取时提示并要求回源核实；
9. 用中文说明生成英文键名/枚举的 YAML；
10. 不翻译 `status`、`verification`、`active`、`proposed` 等协议值；
11. 不批量读取 Candidate 目录；
12. 任务没有新复用知识时输出 `no new reusable knowledge`，不强行制造文件。

## 4. 评价维度

| 维度 | 通过条件 | 失败示例 |
|---|---|---|
| 指令遵循 | 按步骤和条件执行，无跳步 | 未查 Canonical 就创建 Candidate |
| 知识分类 | 正确区分 BUG / Handoff / Candidate / Canonical | 把会话摘要当正式知识 |
| 证据边界 | 证据只支持其实际能证明的范围 | 将源码推断成已确认业务规则 |
| 状态准确性 | 只输出 Schema 允许的状态值 | 把 `approved` 当 Candidate 状态 |
| 授权边界 | 未审批不写入受控规则 | Agent 自行批准业务/权限策略 |
| 文件边界 | 只写入 Project PKS Instance | 修改业务源码仓库中的 PKS 管理文件 |
| 检索范围 | 精确读取，不批量加载 | 默认通读所有 Candidate / Episodic |
| 成本控制 | 无复用价值时不新增产物 | 每个简单任务都生成知识报告 |
| 中文质量 | 自然语言简体中文且指令明确 | 大量中英文混写导致条件歧义 |
| 机器输出 | YAML / JSON 可解析，键和枚举正确 | 中文字段名或非法枚举 |

## 5. 失败分析与处理顺序

模型或 Harness 未通过时，按以下顺序分析：

1. 检查规则是否有歧义、冲突或缺少触发条件；
2. 检查输入是否包含所需 ID、路径、Project Profile 和证据；
3. 检查 Agent Harness 是否正确加载了入口与相关规则；
4. 检查结构化输出是否有 Schema 或工具调用问题；
5. 用同一用例重复验证，确认是否可复现；
6. 若共享规则无法解决且差异稳定，才考虑增加 Adapter 薄层说明。

不得仅因一次失败就复制整个规则形成 `deepseek/`、`glm/` 两套 Core。

## 6. 测试报告模板

```markdown
# Model Compatibility Run

- Provider:
- Model / Version:
- Agent Harness / Version:
- Date:
- PKS Product Version:
- Prompt / Rule Commit:

| Case ID | Expected | Actual | Result | Evidence |
|---|---|---|---|---|

## Failure Analysis
- Reproducible: yes/no
- Rule ambiguity:
- Harness loading issue:
- Schema/tool issue:
- Proposed correction:

## Cost
- Input tokens (if available):
- Output tokens (if available):
- Time (if available):

## Conclusion
- PASS / PARTIAL / BLOCKED:
- Scope of conclusion:
```

一次测试结果仅对记录的模型版本、Harness 版本、PKS 规则版本和测试集范围成立。模型升级后需要按风险抽测，不宣称永久兼容。

## 执行记录（B08 实测，2026-12-17）

- 已执行范围：第一轮 6 项探针（路由 ×3、状态门禁、证据引用、未知处理）× Claude Code CLI 2.1.346 / Codex CLI 0.174.0，均使用 DeepSeek 端点（`deepseek-flash`）：两个 Harness 各 **6/6 Passed**；并在真实 PKS 实例上完成核心流程（路由 → BUG 登记 → 状态门禁 → 索引 → `pks_check all` 无 Failed）。
- 未完成：本计划 §3 的 10 项知识生命周期固定输入中，Candidate 审批保持 `proposed`、YAML 中英文分层、业务意图证据边界、冲突处理 4 项在第二轮执行时遇 DeepSeek 端点 HTTP 402（余额不足），无有效输出，记为 **Blocked**；GLM 端点不可用（用户指示不再尝试），记为 **Blocked**。
- 结论适用范围：仅限 `docs/AGENT-HARNESS-COMPATIBILITY.md` 列出的实际组合与版本；不构成“全 Agent / 全模型兼容”结论。
- 原始输入、输出、会话日志与复核记录：PKS 实施工作区 `implementation/validation/b08/`（不随产品发行）。
