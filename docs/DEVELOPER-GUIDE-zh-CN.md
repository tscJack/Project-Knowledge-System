# PKS 产品开发者指南

> 产品版本：`v0.1.0`
> 适用对象：第一次参与 PKS 产品本身开发、维护或贡献的开发者。
> 不适用于：仅使用 PKS 管理自己项目的普通开发者；普通使用者请先读[首次使用指南](GETTING-STARTED-zh-CN.md)。

本指南说明 PKS 产品由哪些部分组成、修改时应该查找哪个权威入口、如何验证变更，以及怎样避免破坏产品的轻量化和文件所有权边界。

## 1. 开发前先理解产品目标

PKS 的最终目标是保持轻量、高效、可持续：不要求用户大量维护知识，不要求 Agent 消耗大量 Token 理解复杂系统，并在需要时提供最有价值的项目知识。

产品设计必须遵守：

- **Progressive Rigor：** 根据真实风险和需求决定严谨度，不为所有任务建立重流程。
- **Knowledge Activation：** 让相关知识在真实任务中发挥作用，而不是只增加知识文件或命中数量。
- **证据优先：** 区分已验证事实、推断和待确认信息。
- **渐进加载：** 固定启动集保持小型，其他上下文按任务需要读取。
- **低维护：** 优先复用已有规则、Schema、模板和脚本，不轻易增加新子系统。

完整决策基线见[产品目标与设计原则](PRODUCT-VISION.md)。

## 2. 开发环境

必需环境：

- Git；
- Python 3.11 或更高版本；
- 依赖：`PyYAML`、`jsonschema`。

在产品仓库根目录执行：

```bash
python -m pip install -r requirements.txt
python tools/quality/pks_check.py product
```

建议从独立分支开展一个主题明确的修改。不要直接在 main 上编辑，也不要将本机绝对路径、真实凭据、业务项目数据或 Agent 对话原文提交到产品仓库。

## 3. 产品架构速览

PKS 采用文件优先、离线可用的结构。主要职责如下：

| 组成 | 位置 | 主要职责 |
|---|---|---|
| 产品入口与编排 | `pks.py` | CLI 主入口、命令分发和初始化编排；保留 `build_parser()`、`cmd_repo()`、`cmd_agent_check()`、`cmd_runtime_bind()` 兼容入口 |
| CLI 参数定义 | `pks_core/pks_cli_parser.py` | 集中维护命令、参数、别名与帮助文本；由 `pks.py` 注入处理器与静态工具 ID |
| Repository Lifecycle CLI | `pks_core/pks_repository_cli.py` | 实现 Repository 的 list / inspect / remove / move / restore / reconcile；复用 `pks.py` 运行时依赖与 `pks_paths.py` 路径事务能力 |
| Agent 入口诊断 CLI | `pks_core/pks_agent_check.py` | 只读检查 Workspace → Instance → 固定规则文件定位链；复用 `pks.py` 当前运行时上下文，不重复导入 CLI 入口 |
| Runtime CLI | `pks_core/pks_runtime.py` | 静态工具注册、固定入口检查、受控执行，以及 `runtime bind`；由 `pks.py` 注入当前运行时依赖并保留公开命令入口 |
| 初始化展示 | `pks_core/pks_init_display.py` | 集中渲染初始化计划、Agent 入口状态与成功/失败结果页；不执行初始化或改变检查结论 |
| 初始化前安全预检 | `pks_core/pks_init_precheck.py` | 集中处理 Workspace / Instance 路径安全检查、向导即时预检与 Agent 入口只读判定；`pks.py` 保留兼容入口 |
| Reconfigure CLI | `pks_core/pks_reconfigure.py` | 实现 `init --reconfigure` 的差异计划、明确授权、仓库新增和配置更新；复用 `pks.py` 当前上下文，不重复导入 CLI 入口 |
| Brownfield Attach | `pks_core/pks_init_attach.py` | 实现 `init --local-repo` 的本地仓库输入、Git 快照、路径边界预检和接入流程；复用当前 CLI 上下文并保留兼容入口 |
| 初始化向导 | `pks_core/pks_init_wizard.py` | 承接项目 / 仓库交互输入、导航、配置编辑与计划确认；`pks.py` 保留兼容入口，最终计划构建仍由入口层负责 |
| Clone 执行 | `pks_core/pks_init_clone.py` | 承接 Git 远端可达性验证、分支校验、Clone 子进程与真实进度展示；`pks.py` 保留兼容入口 |
| Clone Staging | `pks_core/pks_init_staging.py` | 探测临时 Clone 仓库的 HEAD、origin、分支、工作区与目标目录冲突；执行安全放置及 B0 前置门禁；不接管 `execute_plan()` 编排 |
| 初始化执行与验证 | `pks_core/pks_init_execution.py` | 承接 B0 / B1 子进程调用、结果摘要、实例最终验证与失败诊断；由 `pks.py` 保留兼容入口 |
| 初始化主编排 | `pks_core/pks_init_orchestrator.py` | 承接 `execute_plan()` 的恢复、远端验证、Clone、放置、B0/B1、最终验证与收尾阶段编排；`pks.py` 保留原函数签名兼容入口 |
| 初始化最终收尾 | `pks_core/pks_init_finalize.py` | 承接 Agent 入口状态归档、Workspace 指针更新和本次运行状态安全清理；`pks.py` 保留原函数签名兼容入口 |
| 初始化计划与恢复 | `pks_core/pks_init_plan.py` | 承接 CLI 输入到 `InitPlan` 的构建和 `--resume` 原计划重建；`pks.py` 保留原函数签名兼容入口，数据结构保持不变 |
| 初始化状态管理 | `pks_core/pks_init_state.py` | 承接 `state.json` 原子读写、阶段转换、仓库状态记录与初始状态构建；状态格式不变，`pks.py` 保留原函数签名兼容入口 |
| 初始化命令协调 | `pks_core/pks_init_command.py` | 承接 `cmd_init()` 顶层流程、依赖自举、非交互模式与已初始化项目识别；`pks.py` 保留公开命令处理器兼容入口 |
| 通用 Agent 规则 | `core/agent-system/`、`core/retrieval/` | 固定上下文、按需加载、知识生命周期、任务路由和检索策略 |
| Agent 薄适配 | `adapters/` | 发现和引用 PKS 入口；不复制 Core 正文 |
| 角色能力 | `roles/` | Frontend、Backend、Full-stack 的角色视角 |
| 机器契约 | `schemas/` | 配置、Profile、工作记录、路由结果等结构校验 |
| 受管模板 | `templates/` | 新实例和 BUG / Feature / Knowledge 记录模板 |
| 内部实现模块 | `pks_core/` | CLI、初始化、Runtime、路径与共享实现；不作为独立命令执行 |
| 独立工具 | `tools/` | 初始化、路由、BUG / Feature、Knowledge 与质量检查工具 |
| 开发辅助工具 | `devtools/` | 路由评测等仅供产品维护的辅助工具 |
| 回归验证 | `tests/` | 单元测试、固定行为用例、路由金标准和跨平台回归 |
| 示例与文档 | `examples/`、`docs/` | 合成样本、用户指南、兼容性证据和开发说明 |
| 发行契约 | `product-manifest.json`、`MANAGED-FILES.md` | 发行资产清单与产品文件到实例文件的唯一映射 |

常见调用链：

```text
pks.py（产品 CLI 入口）
  ├── pks_core/pks_cli_parser.py：集中定义命令、参数与帮助文本
  ├── pks_core/pks_repository_cli.py：Repository Lifecycle 命令实现
  ├── pks_core/pks_agent_check.py：Agent 入口只读诊断实现
  ├── pks_core/pks_runtime.py：Runtime 绑定、固定入口检查与受控执行
  ├── pks_core/pks_init_display.py：初始化计划与结果页展示
  ├── pks_core/pks_init_attach.py：已有本地 Git 仓库接入与安全预检
  ├── pks_core/pks_init_wizard.py：初始化向导输入、导航与配置编辑
  ├── pks_core/pks_init_clone.py：Git 远端验证、Clone 执行与进度展示
  ├── pks_core/pks_init_staging.py：Clone staging 恢复探测、安全放置与 B0 门禁
  ├── pks_core/pks_init_execution.py：B0 / B1 子进程执行、最终验证与失败诊断
  ├── pks_core/pks_init_orchestrator.py：初始化阶段顺序、状态转换与结果收尾编排
  ├── pks_core/pks_init_plan.py：初始化计划构建与 --resume 原计划重建
  ├── pks_core/pks_init_finalize.py：Agent 入口归档、Workspace 指针更新和运行状态安全清理
  ├── pks_core/pks_init_state.py：state.json 原子持久化、阶段迁移和仓库状态记录
  ├── pks_core/pks_init_command.py：init 命令流程、依赖自举与模式分流
  ├── 命令处理与初始化编排
  ├── tools/：按能力分类的初始化、路由、BUG / Feature、Knowledge 和检查工具
  └── templates/ + schemas/：生成和校验 Project PKS Instance

Agent 会话
  ├── Instance Entry
  ├── CORE-RULES + CONTEXT-POLICY + TASK-ROUTING
  └── 按需检索工作记录、Project Profile、Canonical Knowledge 和源码
```

## 4. 修改前先找到唯一权威来源

不同类型的改动通常对应不同权威文件：

| 你要修改的内容 | 先检查 | 通常需要同步 |
|---|---|---|
| Agent 通用规则 | `core/` | `templates/instance/` 对应受管副本、`MANAGED-FILES.md`、规则测试 |
| Role Profile | `roles/` | `templates/instance/roles/`、Frontmatter Schema、路由测试 |
| 数据结构或状态字段 | `schemas/` | 对应模板、脚本、示例、Checker 和测试 |
| BUG / Feature 行为 | `tools/workflows/bug_workflow.py` / `feature_workflow.py` | `pks_workflow_common.py` 的共用格式能力、Schema、模板和对应测试；使用手册只描述工作步骤 |
| Knowledge 检索与生命周期 | `tools/knowledge/` | Core 检索 / 生命周期规则、模板、测试 |
| 初始化或路径行为 | `pks.py`、`tools/bootstrap/b0_install.py`、`b1_profile.py`、`pks_paths.py` | CLI 参考、用户指南、路径与 CLI 测试 |
| 新增发行文件 | 对应目录 | `product-manifest.json`、文档导航和检查 |
| 实例文件映射 | `MANAGED-FILES.md` | 产品源文件、实例模板和所有权说明 |

特别注意：

1. `core/` 是通用规则权威来源，`templates/instance/` 中对应文件是安装副本；不能让两者长期分叉。
2. `examples/example-instance/` 是样例，不是另一份规则权威源。
3. `Project PKS Instance` 内的 User-owned 内容不应被产品升级覆盖。
4. 不要仅修改脚本而遗漏 Schema、模板、测试、Manifest 或用户文档。
5. 如果现有机制能够解决问题，不要为局部问题新增一个平行子系统。

## 5. 推荐的变更流程

1. **确认问题：** 用真实任务或可复现案例描述要解决的问题。
2. **定位权威源：** 查找现有规则、脚本、Schema 和模板，确认当前机制为何不足。
3. **确定最小变更：** 明确影响文件、兼容性和用户可感知行为，避免顺手重构无关区域。
4. **同步资产：** 按第 4 节更新相关规则、模板、Schema、Manifest 和文档。
5. **增加回归：** 为新行为和关键边界添加正向、负向测试。
6. **运行检查：** 至少运行受影响测试、产品自检和必要的完整测试目录矩阵。
7. **复核差异：** 执行 `git diff --check`，检查是否误改 User-owned 文件、是否把 Skipped / Blocked 描述成 Passed。
8. **提交 PR：** 一个 PR 聚焦一个主题，填写仓库 PR 模板，披露未执行的验证和已知限制。

如果设计边界需要变化，先提出偏差说明并获得产品决策，不要先写代码再解释。

## 6. 测试与验证

### 6.1 产品自检

```bash
python tools/quality/pks_check.py product
python pks.py doctor
```

### 6.2 运行单个测试目录

```bash
python -m unittest discover -s tests/routing -v
python -m unittest discover -s tests/knowledge -v
python -m unittest discover -s tests/cli -v
```

按变更范围选择 BUG、Feature、Repository、Bootstrap、Checker 或 Workflow-sync 对应目录。

### 6.3 完整测试目录矩阵

Bash：

```bash
for d in tests/*/; do
  echo "== $d"
  python -m unittest discover -s "$d" || exit 1
done
```

PowerShell：

```powershell
Get-ChildItem tests -Directory | ForEach-Object {
    Write-Host "== $($_.Name)"
    python -m unittest discover -s $_.FullName
    if ($LASTEXITCODE -ne 0) {
        throw "测试目录失败：$($_.Name)"
    }
}
```

路由金标准：

```bash
python devtools/eval_routing.py
```

CI 使用 Ubuntu 环境；涉及 Windows 路径、终端、Git 行为时，还需要在真实 Windows 环境复核。真实 Agent / Harness 行为必须与代码单元测试分开记录，不能用单元测试代替。

## 7. 文档维护规范

面向 PKS 使用者的内容放在：

- `README.md`：产品入口、能力概览和文档导航；
- `docs/GETTING-STARTED-zh-CN.md`：首次接触和首次初始化；
- `docs/USER-GUIDE-zh-CN.md`：日常使用和操作细节；
- `docs/CLI-REFERENCE-zh-CN.md`：CLI 命令与参数的唯一权威来源。

面向 PKS 产品维护者的内容放在：

- 本指南：架构、修改入口与验证方法；
- `CONTRIBUTING.md`：贡献边界和 PR 要求；
- `tools/README.md`：底层脚本职责与维护者直接调用方式，不重复列出公开 CLI 参数；
- `MANAGED-FILES.md`：文件映射和所有权；
- `docs/PRODUCT-VISION.md`：产品目标与取舍原则；
- `docs/AGENT-HARNESS-COMPATIBILITY.md`：实测兼容性证据。

同一事实只保留一个权威来源。CLI Reference 是公开命令契约的唯一来源；User Guide 解释何时、为何及如何完成任务，不复制完整参数表；Getting Started 只保留首次使用步骤；tools/README 只说明底层脚本职责和维护者入口。其他文档通过链接指向，不复制成长篇平行说明。

## 8. 发版前检查

阶段性基线或正式发行前，至少确认：

- [ ] `product-manifest.json` 中版本、许可证和发行文件清单正确；
- [ ] README、首次使用指南和使用手册版本一致；
- [ ] `CHANGELOG.md` 说明本阶段功能、验证范围与未完成项；
- [ ] 根目录 `LICENSE` 与 Manifest 中许可证一致；
- [ ] 产品自检和相关测试通过，CI 结果如实记录；
- [ ] Windows / Linux 相关回归按变更影响执行；
- [ ] Agent / Harness 兼容性表仅记录实测，不推断未测组合；
- [ ] Git Tag 指向完成合并且验证过的 main commit。

`v0.1.0` 是当前核心能力阶段性基线。它不代表所有 Agent / 模型兼容性或所有场景均已完成验证。
