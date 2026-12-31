# Project-Knowledge-System

PKS 是面向 AI Coding Agent 的轻量级项目上下文与工程知识连续性系统。它将项目背景、工程约束、历史任务和可复用知识保存在独立的 Project PKS Instance 中，让不同会话和 Agent 在需要时恢复关键上下文，减少重复调查与无效上下文消耗。

> **当前版本：** `v0.1.0`（核心能力阶段性基线，预发行版本）
> **许可证：** [Apache-2.0](LICENSE)
> **默认语言：** 简体中文；机器字段、状态、ID、路径和命令使用英文。

## 核心能力

- **项目接入：** 统一 CLI 完成仓库接入、Instance 创建、最小 Profile 生成和校验。
- **多仓库管理：** 支持 Backend、Frontend、Monorepo、附加仓库，以及 Repository 移除、移动、恢复和核对。
- **Agent 上下文：** 小型固定启动集、渐进式加载、Frontend / Backend / Full-stack 角色视角。
- **任务与历史：** 任务路由、历史 Feature / BUG / API Contract 发现、Feature 续作和 BUG 复发识别。
- **工程工作流：** BUG、Feature、TASKS、验收、API Contract、ADR、Integration 和 Handoff。
- **知识生命周期：** Candidate、Validation、Promotion、Canonical Knowledge 检查和 Evolution。
- **知识检索：** 多关键词、文本规范化、确定性排序、匹配原因和适用性线索。
- **质量保障：** 产品 / 实例 Checker、路由金标准、单元测试和跨平台回归。

以上是已实现能力概览，不代表所有 Agent、模型或操作系统均已完成兼容性验证。

## 快速开始

先 Clone 产品仓库：

```bash
git clone https://github.com/tscJack/Project-Knowledge-System.git
```

**重要：** `pks.py init` 默认把启动命令时的当前终端目录作为 Workspace。请在目标 Workspace 中调用产品仓库内的 `pks.py`，不要在 PKS 产品仓库根目录直接运行不带 `--workspace` 的初始化。

PowerShell：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\work\my-project"
New-Item -ItemType Directory -Force $Workspace | Out-Null
Set-Location $Workspace
python "$PksRoot\pks.py" doctor
python "$PksRoot\pks.py" init
```

Bash：

```bash
PKS_ROOT="/opt/Project-Knowledge-System"
WORKSPACE="$HOME/work/my-project"
mkdir -p "$WORKSPACE"
cd "$WORKSPACE"
python "$PKS_ROOT/pks.py" doctor
python "$PKS_ROOT/pks.py" init
```

**已有本地项目：** 不需要重新 Clone。仍使用 `pks.py init`，选择已有本地仓库模式，将本地 Git 仓库原地关联到独立 PKS Instance（Workspace 必须位于源码 Git Root 之外）：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\PKSData\MyApp-Workspace"

# 先检查计划；本地仓库可以在 Workspace 外部
python "$PksRoot\pks.py" init --workspace "$Workspace" --local-repo backend="D:\Projects\MyApp\backend" --local-repo frontend="D:\Projects\MyApp\frontend" --dry-run

# 确认后执行
python "$PksRoot\pks.py" init --workspace "$Workspace" --local-repo backend="D:\Projects\MyApp\backend" --local-repo frontend="D:\Projects\MyApp\frontend" --non-interactive --yes
```

先检查 dry-run 计划；确认后只需移除 `--dry-run`，保留 `--non-interactive --yes` 执行。该模式不 Clone、不移动源码、不改源码 Git 分支或配置；已有 `AGENTS.md` 不会被覆盖。

依赖缺失时，初始化会提示在产品仓库隔离 `.venv` 中安装所需包。第一次使用请按[首次使用指南](docs/GETTING-STARTED-zh-CN.md)操作。

## 三个必须区分的目录

- **PKS Product Repository：** 本仓库，保存通用规则、模板、Schema、脚本、测试和产品文档。
- **Project PKS Instance：** 某个具体项目的知识与工程记录，独立于业务源码仓库。
- **Source Repository：** 实际业务代码仓库，保持原有 Git 管理方式。

每个开发环境建议只维护一份 PKS Product Repository，供多个 Project PKS Instance 共用。新 Instance 在初始化时自动记录当前产品目录；旧 Instance 可使用 pks.py runtime bind 显式绑定。Agent 只有在需要调用 PKS 自动化脚本或 Checker 时才定位并访问产品源码库。

推荐将 Project PKS Instance 与源码仓库放在 Workspace 下彼此平级的独立目录。不要把 PKS 管理文件写入业务源码仓库，也不要把 Workspace 放进 PKS 产品仓库或已有源码 Git 仓库内部。

## 共享 Product Runtime

新实例自动把当前产品源码库位置写入 Instance 的本机文件 .pks/local-paths.yaml（字段 product_root）；该文件已被实例 Git 忽略。已有实例或产品目录移动后，可使用 python pks.py runtime bind --instance <Instance Path> --dry-run 预览，并在确认后加 --yes 完成绑定。多个 Instance 可以共用同一份产品安装目录，不需要在每个业务项目中重复 Clone 产品仓库。

## Instance Upgrade（受控升级）

已有 Instance 无需重新初始化即可升级 PKS 受管规则和模板。新 Instance 在 B0 自动记录受管文件安装基线；旧 Instance 可以直接运行只读预检。升级会先检查版本/协议兼容性与文件差异，默认保护人工修改和项目自有数据，确认后才备份并应用更新，失败自动回滚。

从当前产品仓库执行：

```powershell
python pks.py instance upgrade --instance <Instance Path>
python pks.py instance upgrade --instance <Instance Path> --yes
```

缺少基线或本地修改的受管文件默认保留；逐文件确认覆盖使用 `--accept-managed <相对路径>`。详细规则见 [CLI 参考](docs/CLI-REFERENCE-zh-CN.md#11-instance-upgrade受控升级) 与 [Managed Files 映射](MANAGED-FILES.md)。

## 文档阅读路径

| 你的目标 | 推荐文档 |
|---|---|
| 第一次使用、初始化并运行首个任务 | [首次使用指南](docs/GETTING-STARTED-zh-CN.md) |
| 日常开发、BUG、Feature、知识与故障处理 | [完整使用手册](docs/USER-GUIDE-zh-CN.md) |
| CLI 参数、默认值、退出码和 Repository 命令 | [CLI 参考](docs/CLI-REFERENCE-zh-CN.md) |
| 第一次参与 PKS 产品开发 | [产品开发者指南](docs/DEVELOPER-GUIDE-zh-CN.md) |
| 底层脚本职责 | [工具目录说明](tools/README.md) |
| 产品目标与设计取舍 | [产品目标与设计原则](docs/PRODUCT-VISION.md) |
| Agent / 模型实测情况 | [兼容性记录](docs/AGENT-HARNESS-COMPATIBILITY.md) |
| 产品文件与实例文件映射 | [Managed Files 映射](MANAGED-FILES.md) |

## 仓库目录

| 路径 | 主要职责 |
|---|---|
| `core/` | Agent 通用规则、上下文策略、知识生命周期、检索与任务路由 |
| `adapters/` | Agent 薄入口模板，只负责发现和引用 Core |
| `roles/` | Frontend / Backend / Full-stack 角色 Profile |
| `schemas/` | 配置、Profile、工作记录和路由结果的机器契约 |
| `templates/` | 工作记录模板与 Project PKS Instance 模板 |
| `pks_core/` | CLI、初始化、Runtime 与共享实现模块 |
| `tools/` | 按能力分类的独立执行工具 |
| `devtools/` | 产品开发与质量评测辅助工具 |
| `tests/` | 单元测试、行为验收和路由金标准 |
| `examples/` | 合成示例项目与示例实例 |
| `docs/` | 用户指南、开发者文档、兼容性与产品决策 |

## 环境要求

- Git；
- Python 3.11 或更高版本；
- `PyYAML`、`jsonschema`（初始化可按确认提示安装到产品仓库隔离环境）。

PKS 不依赖数据库、RAG、向量数据库、知识图谱、常驻服务或云端知识服务。

## 当前阶段与已知边界

`v0.1.0` 是 PKS 核心能力的阶段性基线，不代表 `1.0` 稳定版，也不宣称全 Agent / 全模型兼容。

目前已有 WorkBuddy / DeepSeek、Claude Code / DeepSeek、Codex / DeepSeek 的部分真实使用记录；GLM、部分扩展规则探针、同一 Harness 下有 PKS / 无 PKS 对照及更多 Harness 仍有未验证项。具体范围以[兼容性记录](docs/AGENT-HARNESS-COMPATIBILITY.md)为准。

阶段功能清单见 [CHANGELOG.md](CHANGELOG.md)，产品原则见 [PRODUCT-VISION.md](docs/PRODUCT-VISION.md)。

## 许可证

PKS 使用 [Apache License 2.0](LICENSE)。使用、修改和分发时请遵守许可证条款。


## Agent 入口检查与日常工作流

初始化后可执行只读入口诊断，检查 Workspace 指针、Instance 固定规则文件和 Agent 入口引用：

```powershell
python pks.py agent check --workspace <Workspace Path>
```

该检查不会修改任何入口文件，也不能证明当前 Harness 已在运行时读取文件；具体 Agent 加载状态仍需在对应 Workspace 内实际验证。

日常 BUG、Feature、Route、Knowledge 和 Checker 工具优先通过受控 Runtime 入口发现、检查和执行：

```powershell
# 查看静态注册的五类工具并检查固定入口
python pks.py runtime list
python pks.py runtime check

# 查询工具能力与参数契约（JSON 适合 Agent 使用）
python pks.py runtime describe route --json
python pks.py runtime describe bug create --json

# 查看或执行各类工作流
python pks.py runtime run route --help
python pks.py runtime run bug --help
python pks.py runtime run feature --help
python pks.py runtime run knowledge --help
python pks.py runtime run check --help
```

Runtime 只开放静态注册的五类工具，不扫描开放任意脚本或 Shell 命令；底层脚本仍独立维护，统一入口只负责固定工具分发、参数转发和结果包装。原有 `pks.py workflow` 命令继续兼容，并与 Runtime 共用执行器。

## 删除操作安全

PKS 为 Agent 删除操作提供只读路径预检：`python pks.py safety delete-check`。它检查任务范围、Active Source Repository、系统与 PKS 受保护路径、递归目录内容及 Git 未提交状态。预检不执行删除；预检通过仍需用户授权。详细规则见 [删除操作安全约束](docs/DELETE-SAFETY-zh-CN.md)。

