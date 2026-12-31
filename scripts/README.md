# PKS 脚本目录说明

本目录提供轻量本地 Python 工具，用于把初始化、路由、记录校验、状态门禁、索引生成和知识生命周期中的确定性步骤自动化。它们不是常驻服务，也不是要求开发者学习的一套大型 CLI 平台。

> **普通使用者入口：** 请先阅读 [`../docs/GETTING-STARTED-zh-CN.md`](../docs/GETTING-STARTED-zh-CN.md)。面向用户的 CLI 入口是产品仓库根目录的 `pks.py`；它编排并复用本目录的 B0 / B1 / 校验器脚本，不复制其核心逻辑。注意：`pks.py init` 默认把当前终端目录作为 Workspace，首次初始化应在目标 Workspace 中调用产品仓库内的 `pks.py`，或显式传入 `--workspace`。

本文件面向 PKS 产品维护者，介绍底层脚本职责。首次参与产品开发请先阅读 [`../docs/DEVELOPER-GUIDE-zh-CN.md`](../docs/DEVELOPER-GUIDE-zh-CN.md)；普通日常操作请阅读 [`../docs/USER-GUIDE-zh-CN.md`](../docs/USER-GUIDE-zh-CN.md)。

## 1. 运行依赖

- Python 3.11+；
- Python 包：`PyYAML`、`jsonschema`；
- `git` 可用于实例/源码仓库边界及版本信息检查。

安装：

```bash
python -m pip install PyYAML jsonschema
```

所有脚本均可通过 `python scripts/<script>.py --help` 查看参数；带子命令的工作流脚本可通过 `python scripts/<script>.py <subcommand> --help` 查看。

## 2. 按能力划分的脚本

### 公共组件

| 脚本 | 职责 |
|---|---|
| `pks_cli_parser.py` | CLI 参数与帮助文本的唯一解析定义；由根目录 `pks.py` 注入命令处理器与静态工具 ID，保留 `pks.build_parser()` 兼容入口 |
| `pks_workflow_common.py` | BUG / Feature 共用 Markdown Frontmatter 读写与章节定位；通过显式匹配模式保留两类记录的历史格式差异 |
| `pks_repository_cli.py` | Repository Lifecycle 的六个 CLI 子命令实现；由 `pks.py repo` 分发并注入兼容运行时依赖 |
| `pks_agent_check.py` | Workspace → Instance → 固定规则文件的只读 Agent 入口诊断；由 `pks.py agent check` 兼容分发 |
| `pks_init_display.py` | 初始化计划、入口状态标签与初始化结果页展示；由 `pks.py` 保留兼容函数入口并注入当前 CLI 上下文 |
| `pks_init_precheck.py` | 初始化前路径安全预检、向导即时路径检查与 Agent 入口只读判定；由 `pks.py` 保留兼容函数入口 |
| `pks_reconfigure.py` | `init --reconfigure` 的差异计划、授权校验、仓库新增与配置更新；复用当前 CLI 上下文并保留 `pks.cmd_reconfigure()` 兼容入口 |
| `pks_init_attach.py` | `init --local-repo` 的本地仓库输入、Git 快照、路径边界预检与 Brownfield Attach 执行；由 `pks.py` 保留原函数签名兼容入口 |
| `pks_init_wizard.py` | 初始化项目 / 仓库交互输入、返回导航、配置编辑和计划确认；`pks.py` 保留原函数签名兼容入口，InitPlan 构建继续留在 CLI 编排层 |
| `pks_init_clone.py` | Git 远端可达性验证、分支名称 / 实际分支检查、Clone 子进程和真实进度展示；由 `pks.py` 保留原函数签名兼容入口 |
| `pks_init_staging.py` | 初始化 Clone staging 的 Git 完整性探测、安全放置和 B0 前置门禁；由 `pks.py` 保留原函数签名兼容入口，继续由 `execute_plan()` 统一编排 |
| `pks_init_execution.py` | B0 / B1 子进程调用、精简结果摘要、实例最终验证和失败诊断；由 `pks.py` 保留原函数签名兼容入口 |
| `pks_init_orchestrator.py` | 初始化恢复、远端验证、Clone、放置、B0/B1、最终验证和收尾的阶段编排；由 `pks.py` 保留 `execute_plan()` 原函数签名兼容入口 |
| `pks_init_finalize.py` | Agent 入口状态归档、Workspace 指针 Schema 校验更新、本次 run 所有权校验与安全清理；由 `pks.py` 保留原函数签名兼容入口 |
| `pks_init_plan.py` | 将 CLI 输入构建为唯一 `InitPlan`，并依据状态快照重建严格一致的 `--resume` 计划；由 `pks.py` 保留原函数签名兼容入口 |
| `pks_init_state.py` | `state.json` 原子读写、阶段转换、仓库状态记录和初始状态构造；保留旧函数接口及 `save_state` 替代钩子 |
| `pks_init_command.py` | `init` 命令顶层协调、依赖自举与重启、非交互校验、已初始化工作区报告；`pks.py` 保留公开 `cmd_init()` 分发入口 |

### 初始化与实例配置

| 脚本 | 职责 |
|---|---|
| `pks_bootstrap_common.py` | 共用库：YAML / Schema、路径解析、嵌套边界、状态派生、独占写入、敏感文件识别 |
| `agent_entry.py` | 纯标准库入口识别：要求 Workspace 指针到 Instance AGENTS.md 的显式定位链，排除普通提及、注释和代码示例 |
| `b0_install.py` | 安装实例模板、建立实例 Git 边界、关联源码仓库、写入 `.pks/config.yaml` 和初始化状态 |
| `b1_profile.py` | 对源码仓库执行有限只读发现，生成 `project/PROFILE.yaml`；未知事实保留 unknown/pending |
| `b2_first_task.py` | 使用统一 Router 执行首个真实任务的任务驱动发现，写入首任务发现里程碑 |
| `validate_instance.py` | 校验 config、bootstrap-state、Profile、Schema 与 Config/Profile Repository 生命周期一致性 |
| `pks_paths.py` | 统一路径解析；Repository 生命周期集合 / 一致性辅助与多文件安全事务写入 |
| `next_id.py` | 从 Canonical Path 扫描最大序号并独占创建记录，避免中央序号数据库 |

> Repository 生命周期管理（list / inspect / remove / move / restore / reconcile）的公开入口仍是产品根 `pks.py repo`（见 `docs/CLI-REFERENCE-zh-CN.md` §9），命令实现位于 `pks_repository_cli.py`；路径解析与多文件事务写入继续以 `pks_paths.py` 为唯一权威。B1 扫描与 Profile 合并会跳过 Retired Repository，并在 Pending Repository 重新核验成功后恢复 Active。

> 编排关系：`pks.py` 暴露 `init` 公开命令入口并分发给 `pks_init_command.py`；该模块负责依赖自举、模式分流、首次初始化与恢复协调；Git 远端验证与 Clone 子进程由 `pks_init_clone.py` 承接；B0 / B1 子进程、最终验证与失败诊断由 `pks_init_execution.py` 承接；Clone/staging 状态、恢复和 B0/B1 阶段顺序由 `pks_init_orchestrator.py` 承接；Agent 入口归档、Workspace 指针更新和状态目录安全清理由 `pks_init_finalize.py` 承接；state.json 持久化与阶段状态转换由 `pks_init_state.py` 承接；`pks.py` 保留公开 CLI 入口与跨模块兼容接口。

### 路由

| 脚本 | 职责 |
|---|---|
| `route_task.py` | 根据任务描述、项目 Capability、证据和显式角色输出临时 Route Result；默认 stdout，不持久化 |
| `eval_routing.py` | 对 `tests/routing-cases.yaml` 固定路由案例执行回归评测 |

### Knowledge Lifecycle

| 脚本 | 职责 |
|---|---|
| `knowledge_check.py` | 检查 Canonical Knowledge、Candidate、重复知识或按关键词搜索 |
| `knowledge_closeout.py` | 根据可复用价值、证据、范围、Owner、重复和敏感政策条件给出知识处置结论；本身不创建记录 |
| `promote_candidate.py` | 对 Candidate 执行 merge / promote / reject；对写入失败有事务性保护 |
| `knowledge_evolve.py` | 对 Canonical Knowledge 执行 refine / correct / deprecate / supersede / archive / refresh-review |

### BUG / Feature 工作流

| 脚本 | 职责 |
|---|---|
| `bug_workflow.py` | BUG 准入、创建、证据、根因、状态门禁、知识收尾、索引与完整性检查 |
| `feature_workflow.py` | Feature 准入、创建、TASKS、AC、Contract、Integration、生命周期、Scope Change、知识收尾、索引与检查 |

### 检查与索引

| 脚本 | 职责 |
|---|---|
| `pks_index.py` | 公共索引投影渲染能力；仅更新受标记的生成区域，保留用户维护区域 |
| `pks_check.py` | 统一离线检查器，检查产品资产或 Project PKS Instance |
| `pks_instance_upgrade.py` | 执行受控 Instance Upgrade：兼容性预检、受管文件差异、安装基线、备份与失败回滚 |
| `pks_runtime.py` | 静态 Runtime 工具注册、固定入口检查、受控参数转发，以及 `runtime bind` 命令实现；由 `pks.py` 保留兼容分发入口，不扫描开放任意脚本 |

## 3. 维护者常用脚本

面向普通开发者的 pks.py 命令由 [CLI-REFERENCE-zh-CN.md](../docs/CLI-REFERENCE-zh-CN.md) 统一维护；本文件不重复列出 Runtime、Repository、初始化等公开命令及参数。

产品维护者直接运行底层脚本时，可参考以下入口：

- 产品发行资产检查：python scripts/pks_check.py product
- 实例全量检查：python scripts/pks_check.py all --instance /path/to/project-pks
- 实例快速检查（报告会明确标记 Skipped）：python scripts/pks_check.py all --instance /path/to/project-pks --fast
- 路由脚本直接调试：python scripts/route_task.py --instance /path/to/project-pks --request "任务描述"
- 查看底层工作流脚本参数：python scripts/bug_workflow.py --help、python scripts/feature_workflow.py --help、python scripts/knowledge_check.py --help

这些命令是维护、诊断或测试底层脚本的入口，不构成另一套日常用户 CLI。需要执行面向用户的命令时，使用产品根目录 pks.py 并查阅 CLI Reference。

## 4. 检查结果语义

检查器使用四种结果：

- `Passed`：执行了该项检查且通过；
- `Failed`：检查发现问题；
- `Skipped`：根据模式、状态或适用性没有执行；
- `Blocked`：前置条件缺失，当前无法检查。

`Skipped` / `Blocked` 不得算作 `Passed`。`pks_check.py` 的退出码只反映是否存在 Failed / Blocked；阅读报告时必须同时核对状态明细和汇总。

## 5. 安全与写入约束

1. B1 不递归源码树、不运行 Build/Test、不安装依赖，不读取 `.env`、私钥或其他凭据文件内容。
2. B0 只有在显式传入 `--git` 时才会对实例执行 `git init`；不会初始化业务源码仓库。
3. 创建记录时遵循独占写入，避免覆盖已有用户文件。
4. 状态推进必须通过工作流门禁，不能直接编辑 Frontmatter 伪造 Passed / Verified / Closed。
5. Index 是 Generated 投影，只能由生成器维护标记区域。
6. `risk_overlay: L4` 不是生产写操作授权。

## 6. 维护脚本时的配套要求

新增或修改脚本行为时，必须同步检查：

1. 对应 JSON Schema；
2. 对应 Markdown 模板；
3. 对应固定验收用例；
4. `pks_check.py` 的统一检查入口；
5. `product-manifest.json` 发行资产清单（新增发行文件时）；
6. 用户手册与本 README；
7. `MANAGED-FILES.md`（涉及实例安装文件时）。

不得仅修改脚本而不更新机器契约和回归测试。不得把一次性的执行报告、模型对话或中间文件作为产品脚本资产。
