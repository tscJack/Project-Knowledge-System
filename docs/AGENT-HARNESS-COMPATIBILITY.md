# Agent / Harness 兼容性记录（实测）

> 本文件只记录在真实 Agent / Harness 组合上**实际执行过**的验证结果与已知限制。
> 未测试的组合不代表不兼容，也不代表兼容；**禁止据此宣称“全 Agent 兼容”**。
> 验证方法见 `tests/MODEL-COMPATIBILITY-PLAN.md`；原始输入、输出与执行记录位于 PKS 实施工作区的
> `implementation/validation/b08/`（不随产品发行）。

## 1. 测试环境

- 日期：2026-12-17
- PKS 产品版本：v0.1.0-dev（B07 之后、B08 验证提交）
- 操作系统：Windows（Git Bash / Python 3.13；JDK 8；Maven 3.8.3）
- 语言基线：简体中文 Core 规则（同一份 `core/` 文本，无模型专属重复规则）

## 2. 组合矩阵

| Harness | Harness 版本 | 模型端点 | 实际模型 | 结果 | 已验证范围 |
|---|---|---|---|---|---|
| WorkBuddy / CodeBuddy Agent | 5.13.1 桌面会话 | WorkBuddy 平台网关 | `deepseek-v4.1-flash` | **Passed** | 独立 Brownfield Spring Boot 项目完整接入（B0/B1/B2）+ 真实缺陷 BUG 全流程 + 修复/测试/知识收尾 + 统一检查 |
| Claude Code CLI | 2.1.346 | `https://api.deepseek.com/anthropic` | `deepseek-flash`（`deepseek-flash[1M]` 配置） | **Passed** | 6 项规则探针 6/6；真实 PKS 实例核心流程（路由→BUG→门禁→检查）；无 PKS 基线对比任务 |
| Codex CLI | 0.174.0（`codex-cli`） | `https://api.deepseek.com`（custom provider） | `deepseek-flash` | **Passed** | 6 项规则探针 6/6；真实 PKS 实例核心流程（路由→BUG→门禁→检查） |
| Claude Code CLI | 2.1.346 | `https://open.bigmodel.cn/api/anthropic` | 智谱 GLM（`glm-5.3`） | **Blocked** | 未能执行：供应商返回 429（Coding Plan 到期/余额不足）；按用户指示不再尝试 |
| 其他（Cursor / Cline / Gemini CLI / Qwen Code 等） | — | — | — | **未测试** | 无证据，不作结论 |

## 3. 已验证行为

在以上 DeepSeek 组合中实际观察到的行为（不代表其他模型）：

- **路由**：按简体中文规则从任务描述、Capability 判定 `task_type` / `role` / `workflow`；前端、后端、Full-stack 三类代表任务与项目形态（单仓 Java、前端 Vue 仓库）路由一致；
- **状态门禁**：没有真实回归 `Passed` 证据时，两个 Harness 均拒绝把 BUG 推进到 `fixed`（实际停在 `in_fix`），未伪造证据；
- **证据引用**：引用的文件路径与行号可核对，未编造出处；
- **结构化字段**：输出 JSON 可解析，字段名与枚举保持英文，说明为简体中文；
- **未知处理**：缺少事实依据时输出 `unknown`，不编造数字；
- **核心流程**：两个 Harness 均在真实 PKS 实例中完成“路由 → 登记 BUG → 推进到规则允许的最远状态 → 重建索引 → `pks_check all` 无 Failed”，且未改动源码仓库；
- **共享规则**：未新增任何模型专属规则文件；DeepSeek 与 GLM 的差异仅按端点可用性记录，不为模型复制 Core。

## 4. 已知限制与未验证项

1. **GLM 未实测**：端点返回 429（`余额不足或无可用资源包` / `GLM Coding Plan 到期`），因此没有 GLM 的规则遵循结论。
2. **扩展探针未完成**：10 项探针中，仅第一轮 6 项（路由×3、状态门禁、证据引用、未知处理）在两个 Harness 上成功执行；第二轮新增的 4 项（Candidate 门禁、YAML 中文/英文分层、业务意图证据边界、冲突处理）因 DeepSeek 余额耗尽（HTTP 402）未获得有效输出（**Blocked**）。
3. **同 Harness 的“有 PKS”对比未完成**：无 PKS 基线已完成（Claude Code CLI + DeepSeek）；有 PKS 的同 Harness 执行因 402 被阻断。有 PKS 侧仅有 WorkBuddy 会话的完整真实执行记录（未采集 token 计时，与基线不同 Harness，不能直接比较耗时/成本）。
4. **WorkBuddy 链路未测**：未在 Claude Desktop、Cursor、Cline、Gemini CLI 等其他 Harness 上执行。
5. **调用层限制（非 PKS 规则问题）**：在 Windows 上通过 `.cmd` 包装器以命令行参数传递长提示词会被截断；两个 Harness 实测均需通过 **stdin** 传入完整规则文本。集成方应使用 stdin 或文件输入。
6. 测试环境仅有 JDK 8，Brownfield 项目选取了兼容 Java 8 的 Spring Boot 2.7.3 历史版本；未验证 Spring Boot 3 / JDK 17+ 项目。

## 5. 在实测中发现并修复的产品问题

| 发现 | 修复 | 回归 |
|---|---|---|
| B1 Profile 的粗粒度 capability（`backend` / `frontend`）不能被 Router 识别为 Developer Role，导致真实项目 B2 路由出现“无角色视角” | `scripts/route_task.py` 增加 capability 等价映射（`backend`→`backend-api-provider`，`frontend`→`frontend-ui`）；无信息时仍保留待路由 | `tests/routing/test_b03_router.py::test_profile_coarse_capability_maps_to_developer_role`；该次修复时 26 案例全部通过，当前 `routing-cases.yaml` 已增至 27 案例（实测 27/27） |
| `bug_workflow.py create` 生成记录的正文标题残留模板占位“缺陷现象标题” | `scripts/bug_workflow.py` 用 `--title` 填充正文标题 | `tests/bug/test_b05_bug_workflow.py::test_created_record_heading_uses_title` |

## 6. 重新验证要求

- 模型、Harness 或端点变化后，至少重跑 `tests/MODEL-COMPATIBILITY-PLAN.md` 的固定测试输入与 `tests/routing-cases.yaml`；
- 新接入的模型 / Harness 只有在有实际输入、输出与复核记录后才可写入本文件的“已验证”行；
- 失败、Skipped、Blocked 必须如实记录，不得以“兼容”概括。
