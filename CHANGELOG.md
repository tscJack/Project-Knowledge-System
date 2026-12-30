# 更新记录（CHANGELOG）

本文件记录面向使用者可见的产品版本变化。实现过程、临时测试日志和逐次提交记录不放在这里。

## Unreleased

- **Runtime 能力发现与参数契约：** 新增 `pks.py runtime describe`，从五类底层工具自身的 argparse 帮助动态读取能力说明和参数契约，支持 JSON 输出及 BUG / Feature 子命令级查询；不复制维护第二份参数定义，不执行实际工作流。Agent Core Rules 与 Instance 模板同步加入按需查询规则。
- **Runtime 统一执行入口：** 新增 `pks.py runtime list / check / run`，以静态注册表发现并受控执行 Route、BUG、Feature、Knowledge 与 Checker 五类工具；统一入口复用原有工作流脚本、参数契约、退出码和授权门禁。旧 `workflow` 命令保持兼容；固定脚本入口检查拒绝路径穿越、符号链接 / Junction / Reparse Point 及任意脚本路径。Agent Core Rules / Task Routing 与 Instance 模板同步改为优先使用 Runtime，不纳入初始化、删除预检、Instance Upgrade、Repository 生命周期和本机 Runtime 绑定等专用命令。

- **轻量任务工作流：** 为局部文案、标签、样式等低风险修改明确 quick-change 路径，默认不创建 Feature / BUG / Handoff / ADR / Candidate，不执行完整知识收尾或全量 Checker；路由发现 API、数据、安全权限、外部集成、跨端或目标角色未决等信号时增加复核提示，要求升级到适用完整流程。
- **初始化向导导航与错误恢复：** 每个阶段集中显示一次返回/取消操作说明，不再逐字段重复；字段标题与说明紧凑排列；代码来源选项集中展示且不在输入提示重复；工作区和实例目录标记“可直接回车”，默认路径只展示一次。统一支持 `back` / `:back` 返回和 `cancel` / `:cancel` 取消；编辑中返回会恢复编辑前参数快照，仓库重新录入前明确提示清空范围。若需将命令词作为普通字段值，可用 `=back` / `=cancel` 转义；同名 Windows 相对目录可写 `.\back` / `.\cancel`。补充跨阶段导航、单次提示、命令别名、路径冲突和取消边界测试。

- **Agent 入口诊断：** 新增只读命令 `pks.py agent check --workspace <PATH>`，检查 Workspace 指针 Schema、Instance Config Schema、Instance 固定入口文件及 Workspace `AGENTS.md` / `CLAUDE.md` 引用；明确区分磁盘配置检查与 Harness 实际加载验证，不自动修改用户入口文件。
- **统一工作流 CLI：** 新增 `pks.py workflow` 薄转发入口，统一调用 BUG、Feature、Route、Knowledge 与 Checker 现有脚本，沿用原参数、退出码和业务门禁，不复制工作流实现。
- **删除防护边界：** 补充 Harness 层最小文件权限、系统/凭据目录拒绝和危险命令人工审批建议；明确 PKS 预检不能代替 Harness 权限或操作系统沙箱。

- **Instance Upgrade（受控升级）：** 新 Instance 在 B0 自动生成受管文件 SHA-256 安装基线；新增 `pks.py instance upgrade`，默认只读检查版本/升级协议兼容性、Config Schema 和受管文件差异。用户确认后才应用更新，缺少基线或被本地修改的文件默认保留；支持逐文件明确接受覆盖，升级前备份、升级后校验、失败自动回滚。不会删除旧文件或修改项目画像、Repository、BUG、Feature、Task、Knowledge、Skill 等项目自有数据。

- **删除操作安全约束：** Core Rules 与实例模板新增删除保护边界；新增只读 CLI `pks safety delete-check`，校验 Active Source Repository / 任务 scope、系统与 PKS 关键路径、敏感文件、递归目录内容、Symbolic Link / Junction 和 Git 未提交状态。预检不执行删除，且不替代用户授权或操作系统沙箱。

- **共享 Product Runtime 定位：** 新 Instance 在 B0 阶段把当前产品源码库路径记录到被 Git 忽略的 .pks/local-paths.yaml；新增 pks.py runtime bind，供旧 Instance 或产品目录移动后显式、安全地补绑。Agent 仅在调用 PKS 自动化工具时读取该定位，不复制产品脚本，不自动扫描磁盘猜测路径。
- **仓库结构选择：** 交互式远端初始化在录入仓库前支持选择单仓库 / Monorepo、前后端分离或自定义多仓库；向导按所选结构收集必要信息，避免通过连续留空字段来表达项目结构；已有命令行仓库参数保持兼容。
- **非交互模式提示：** IDE / Agent / 自动化环境显式使用或自动检测进入非交互模式时，CLI 明确提示模式原因、必填参数和安全授权边界；参数不完整时给出远端 / 本地可改写命令模板与 dry-run 预览指引。

- **Clone 实时进度：** 远端仓库克隆改为流式读取 Git 的真实进度输出，按阶段展示实际百分比与仓库标识；不估算进度，不改变失败恢复状态和 Clone 返回契约。
- **初始化结果统一与精简：** 远端 Clone 与已有本地仓库接入共用完成页；默认合并检查结论与数量统计，隐藏重复 Project ID 和不适用的 CLAUDE.md，保留源码保护结果、B2 边界及单一下一步指引。失败时仍展示未通过项、检查摘要和 Agent 入口人工处理要求。
- **初始化执行输出精简：** 正常模式隐藏 B0 / B1 成功子脚本的内部执行明细，但保留压缩后的 B1 项目画像摘要；`--verbose` 仍展示完整细节，失败时保留诊断输出。Clone 在交互终端使用单行动态进度，日志模式按 25% 节点输出；清理阶段仅展示一次真实结果，状态异常时明确提示保留现场；Agent 入口进度不重复展开文件状态，文件结果统一放在完成页。完成页明确说明 B2 未执行以及初始化未运行构建、测试或安装依赖。

- **已有项目接入：** 扩展统一入口 `pks.py init`，新增 `--local-repo ID=PATH`，可将 Workspace 内已有本地 Git 仓库原地关联到独立 Project PKS Instance；复用 B0 / B1，不重复 Clone，不移动或修改源码仓库。
- **本地仓库交互：** 本地仓库模式提供明确的 `ID=PATH` 输入示例，支持空回车或 `n/N` 结束录入，并在录入时拦截重复 Repository ID 和指向同一 Git Root 的重复路径。
- **Windows CLI 编码：** 修正 `pks_check.py` 在管道捕获模式下沿用系统代码页输出中文、与初始化编排层 UTF-8 解码不一致导致的状态摘要乱码；真实终端仍保留平台原生 Unicode 输出。
- **本地初始化步骤导航：** 已有本地仓库接入的确认计划与确认提示统一显示第 3 阶段“确认初始化”，避免导航停留在第 2 阶段。
- **初始化路径交互：** Workspace 与 PKS Instance 的默认路径和显式路径统一执行即时安全校验；路径冲突时必须重新输入有效路径或取消，不再允许回车绕过检查；已有本地源码仓库位于 Workspace 内时继续允许 Brownfield Attach。
- **初始化计划编辑：** 最终确认前可返回修改项目名称、Project ID、Workspace、PKS Instance 或重新录入当前模式的仓库配置；每次修改后重新生成并展示计划，确认前不执行写入或网络操作。
- **输入即时校验：** 远端仓库录入时拦截重复 Repository ID / Git URL；Project ID 在当前输入阶段校验命名规则，避免结束向导后才报错。

## v0.1.0 — 2026-12-29

**阶段定位：核心能力阶段性基线（预发行版本）。**

### 主要能力

- **项目接入：** 通过统一 CLI 完成 Workspace 与 Project PKS Instance 初始化、源码仓库 Clone、B0 / B1 和实例校验；支持恢复与显式重新配置。
- **多仓库与生命周期：** 支持 Backend、Frontend、Monorepo 和附加仓库；通过稳定 Repository ID 管理关联、移动、移除、恢复和一致性核对。
- **最小上下文：** 提供固定启动集、渐进式加载、语言政策和 Frontend / Backend / Full-stack 角色 Profile。
- **任务路由：** 根据任务意图、项目能力和仓库证据生成临时 Route Result；证据不足时允许低置信度或待确认结果。
- **历史发现：** 有限发现相关 Feature、BUG、API Contract，支持历史 Feature 续作与 BUG 复发识别。
- **工作流：** 提供 BUG、Feature、TASKS、验收、API Contract、ADR、Integration 和 Handoff 等项目工作记录机制。
- **知识生命周期：** 支持 Candidate、Validation、Promotion、Canonical Knowledge 检查与知识演进。
- **知识检索：** 支持多关键词、文本规范化、匹配原因、确定性排序和适用性线索；不引入 RAG、Embedding 或向量数据库。
- **质量保障：** 提供产品 / 实例 Checker、路由金标准、单元测试和 Linux / Windows 跨平台回归。

### 阶段验证

- main 分支合并后的 GitHub Actions Run #82：成功；完整测试目录矩阵执行通过。
- PR #3 目标 HEAD 的测试矩阵：9 个目录共 591 项通过；Windows CLI 全量回归 264/264 通过。
- 已有真实项目和 Agent / Harness 验证记录见 [兼容性报告](docs/AGENT-HARNESS-COMPATIBILITY.md)。

### 已知限制与未完成验证

- 不宣称全 Agent / 全模型兼容；GLM 和其他 Harness 仍有未完成的实测。
- Candidate 审批、YAML 中英文分层、业务意图证据边界、冲突处理等扩展探针尚未全部完成。
- 同一 Harness 下有 PKS / 无 PKS 的 A/B 效果对照尚未完成。
- 不提供 GUI、Dashboard、云端知识服务、RAG 或向量检索。

### 许可证

自本版本起采用 Apache License 2.0，详见根目录 `LICENSE`。

