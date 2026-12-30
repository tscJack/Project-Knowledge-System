# CONTEXT-POLICY（最小上下文与按需加载）

> 本文件是固定规则上下文与入口定位开销的唯一声明者。正文简体中文；机器标识保持英文。路由规则见 `retrieval/TASK-ROUTING.md`；检索次序见 `retrieval/RETRIEVAL-POLICY.md`。

## 1. 固定启动集

> 固定启动集即固定规则上下文（Fixed Core Context）；入口定位开销（Bootstrap / Locator Overhead）单独统计。

### 1.1 固定规则上下文（Fixed Core Context）

每个 Agent 会话进入 Project PKS Instance 后，默认加载以下规则：

1. 实例入口文件：实例根 `AGENTS.md`（Claude Code 经实例根 `CLAUDE.md` 的 `@AGENTS.md` 引用同一入口）；
2. `agent-system/CORE-RULES.md`；
3. `agent-system/CONTEXT-POLICY.md`（本文件）；
4. `retrieval/TASK-ROUTING.md`。

若 `agent-system/CORE-RULES.local.md` 存在，入口必须额外加载该文件；不存在时不产生额外读取。该文件只允许补充本地约束，不得覆盖、削弱或解除 `CORE-RULES.md` 的产品安全底线。发生冲突时以产品规则为准。

固定规则上下文不包含三份 Role Profile 全文、`project/PROFILE.yaml` 全文、`knowledge/` 内容、`work/` 历史记录、`.pks/bootstrap-state.yaml`、`state/` 投影和任何业务文档。

### 1.2 入口定位开销（Bootstrap / Locator Overhead）

入口定位文件仅用于定位实例，不计入固定规则正文；实际读取仍有少量 Token 成本，须如实统计：Workspace Root 薄入口 `AGENTS.md`、`.pks-workspace.yaml` 定位指针及必要的入口引用文件。定位文件不得复制 Core 规则正文或用户事实；`.pks/local-paths.yaml` 属运行时路径映射，默认启动不读取。

## 2. 按需加载上下文（Progressive Context）

涉及文件或目录删除的任务仍使用既有固定规则上下文。执行删除前必须遵守 `CORE-RULES.md` 删除操作约束，并按需调用产品 CLI 的 `safety delete-check`；不得因为任务被路由为 Quick Change 就跳过删除安全检查。

1. 每个非平凡任务先按 `retrieval/TASK-ROUTING.md` 路由，再按 `retrieval/RETRIEVAL-POLICY.md` 的次序加载必要内容。
2. Role Profile 只加载本次选中的角色；Full-stack 任务仅在端内深查需要时补充对应单端文件。
3. 大文件只读取相关章节；优先用精确 ID、路径、符号定位，禁止默认全量读取或批量加载目录。
4. `knowledge/candidates/` 只在明确 Candidate ID、续接关联记录或正在审查时读取。
5. 任务临时 Route Result 不持久化；会话结束不要求输出知识治理报告。

## 3. 加载失败与降级

1. 入口或必需启动集文件缺失时，先提示缺失清单，再按只读安全模式继续：不做写入、不做破坏性操作，建议先完成初始化。
2. `.pks/config.yaml` 缺失或仓库路径不可解析时，不猜测路径；向用户确认后继续。
3. Profile 未建立（B1 未完成）时允许继续任务，但涉及项目事实的结论一律标记 `unknown` / `pending`。
4. Repository 生命周期以 `.pks/config.yaml` 为操作依据；Retired 仅供历史追溯，Pending Revalidation 不得用于正常代码修改、构建和部署。

## 4. 工作流资产缺失降级矩阵

工作流资产缺失不等于启动集缺失：BUG / Feature / Knowledge 等工作流的规范文档、Schema、模板或工具缺失时，按下表降级继续；正式记录创建不得因资产缺失被静默跳过。

| 情形 | 降级动作 |
|---|---|
| A. 启动集 / 必需入口文件缺失 | 按 §3 只读安全模式，不做写入 |
| B. 工作流规范文档缺失 | 优先按产品 Manifest 定位实际安装的受管规范与工具；不反复搜索不存在的独立设计文件，不新建平行工作流 |
| C. 记录 Schema 缺失 | 正式模板与创建工具可用时仍可创建 `reported` 记录；Schema 校验标记 `Blocked` |
| D. 正式模板缺失 | 从产品受管资产（`templates/`）获取正式模板；不得自造竞争性模板 |
| E. `work/` 目录不存在 | 具备写入权限时按需创建 Canonical Path |
| F. 规范、模板与工具全部不可用 | 不自造新状态机或记录规范；报告缺失资产清单与恢复步骤，标记 `Blocked` |
