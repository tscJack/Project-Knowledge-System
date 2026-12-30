# PKS 首次使用指南

> 产品版本：`v0.1.0`
> 适用对象：第一次接触 PKS、希望将它用于真实软件项目的开发者。
> 目标：完成产品准备、项目初始化，并让 Agent 开始处理第一个真实任务。

本指南只介绍第一次使用所需的步骤。日常任务、BUG / Feature / Knowledge 工作流和全部参数见[完整使用手册](USER-GUIDE-zh-CN.md)与[CLI 参考](CLI-REFERENCE-zh-CN.md)。

## 1. 先理解 PKS

PKS 是一个帮助 AI Coding Agent 跨会话复用项目上下文和工程知识的轻量级系统。

它把项目档案、工程约束、历史 BUG / Feature、接口契约和可复用知识保存在独立的 Project PKS Instance 中。Agent 开始任务时，按任务需要加载相应内容，而不是每次从头扫描整个项目。

PKS 不替代 Agent、Git 或开发者的决策，也不会自动扫描并理解整个代码库。

## 2. 认识三个目录

使用 PKS 时要区分以下目录：

| 名称 | 用途 | 示例 |
|---|---|---|
| PKS Product Repository | PKS 产品本身，保存通用规则、脚本、模板和测试 | `D:\tools\Project-Knowledge-System` |
| Workspace | 当前项目的工作区，容纳实例和源码仓库 | `D:\work\my-app` |
| Project PKS Instance | 当前项目专属知识与工作记录 | `D:\work\my-app\project-pks` |

Workspace 内的业务源码仓库（例如 `backend/`、`frontend/`）与 `project-pks/` 是平级目录。不要把 Project PKS Instance 放进业务源码 Git 仓库，也不要在 PKS 产品仓库内部创建 Workspace。

## 3. 准备环境

开始前需要：

- Git；
- Python 3.11 或更高版本；
- 能访问源码 Git 仓库的凭据（SSH Key、SSH Agent 或系统 Git Credential Manager）；
- 一个你有权使用的 Agent / Harness。

`PyYAML` 和 `jsonschema` 是 PKS 脚本依赖。若尚未安装，`pks.py init` 会在你确认初始化计划后，提示在 PKS 产品仓库内建立隔离 `.venv` 并安装依赖，不会写入全局 Python 环境。也可以按提示手动安装。

## 4. 获取 PKS 产品仓库

在工具目录中 Clone 产品仓库。不要把它放到业务源码仓库内部：

```bash
git clone https://github.com/tscJack/Project-Knowledge-System.git
```

记下克隆后的绝对路径。下文用 `PksRoot` / `PKS_ROOT` 表示这个目录。

## 5. 初始化一个项目

### 5.0 已有本地项目：仍从 init 进入，不要重复 Clone

如果项目源码已经在本机，并且包含一个或多个独立 Git 仓库，仍使用统一入口 `pks.py init`，选择“已有本地仓库”模式。它会创建独立 Project PKS Instance，并原地关联本地仓库。

例如：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\PKSData\MyApp-Workspace"

# 先检查，不写入；源码仓库可位于 Workspace 外部
python "$PksRoot\pks.py" init --workspace "$Workspace" --local-repo backend="D:\Projects\MyApp\backend" --local-repo frontend="D:\Projects\MyApp\frontend" --dry-run

# 检查计划无误后执行
python "$PksRoot\pks.py" init --workspace "$Workspace" --local-repo backend="D:\Projects\MyApp\backend" --local-repo frontend="D:\Projects\MyApp\frontend" --non-interactive --yes
```

本地仓库模式要求 Workspace 位于所有源码 Git Root 之外；每个 `--local-repo ID=PATH` 必须指向一个独立 Git Root，可以位于 Workspace 内部，也可以位于 Workspace 外部。相对路径以 Workspace 为基准，绝对路径也可使用，但 Workspace 与源码仓库必须位于同一盘符/卷，以便保存可移植的相对路径。若 Workspace 本身就是 Git Root，请不要在该目录写入 PKS 指针；可在产品数据目录创建一个独立 Workspace，再用绝对路径关联原有源码仓库。

该模式不 Clone、不移动源码、不切换分支、不修改源码 Git 配置或文件。已有入口文件（如 `AGENTS.md`）不会被覆盖；若现有入口尚未引用 `.pks-workspace.yaml`，需人工合并 PKS 定位引用。默认 Instance 目录必须不存在，已有 Instance 不会被覆盖。

如果你要从远端 Clone 新项目，请继续使用下方 `pks.py init` 流程。

### 5.1 先确定仓库结构与 Workspace

首次交互式远端初始化会先让你选择仓库结构：

- **单仓库 / Monorepo：** 一个 Git 仓库包含完整项目代码。
- **前后端分离：** 分别提供 Backend 与 Frontend 两个 Git 仓库。
- **自定义多仓库：** 按 `仓库ID=Git URL` 输入一个或多个仓库。

选择结构后，向导只询问该结构所需的仓库信息。已有本地仓库接入仍使用本地仓库列表，不显示远端结构选择。若通过命令行已经提供远端 URL，则直接沿用参数，不重复询问结构。

Workspace 是项目代码仓库和 Project PKS Instance 的共同工作区。首次初始化建议选择一个**尚不存在或为空的目录**。

PKS 默认使用启动命令时的当前终端目录作为 Workspace。因此，必须在目标 Workspace 中运行命令，或显式传入 `--workspace`。不要在 PKS 产品仓库根目录运行不带 `--workspace` 的初始化命令。

在 IDE、Agent、CI 或计划任务中，如果标准输入不是交互终端，PKS 会自动切换到非交互模式并说明必填参数。此模式不会读取缺失信息、不会自动添加 `--yes`；建议先使用 `--non-interactive --yes --dry-run` 预览完整计划，再移除 `--dry-run` 执行。完整命令模板见 [CLI Reference](CLI-REFERENCE-zh-CN.md)。

### 5.2 Windows PowerShell

将下面的路径改成实际路径后执行：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\work\my-app"

New-Item -ItemType Directory -Force $Workspace | Out-Null
Set-Location $Workspace

# 环境检查；缺少可选 Python 包时会显示相应提示
python "$PksRoot\pks.py" doctor

# 开始项目初始化
python "$PksRoot\pks.py" init
```

### 5.3 Linux Shell

将 PKS 产品仓库路径和 Workspace 路径改成实际值：

```bash
PKS_ROOT="/opt/Project-Knowledge-System"
WORKSPACE="$HOME/work/my-app"

mkdir -p "$WORKSPACE"
cd "$WORKSPACE"

python "$PKS_ROOT/pks.py" doctor
python "$PKS_ROOT/pks.py" init
```

### 5.4 按向导填写

交互式向导会依次询问：

1. 项目名称；
2. Workspace 路径（已经在目标 Workspace 中运行时，可直接回车接受当前目录）；
3. Project PKS Instance 路径（默认 `<Workspace>/project-pks`）；
4. 后端、前端或单仓库 / Monorepo 的 Git URL；
5. 可选附加仓库；
6. Project ID；
7. 最终初始化确认。

可以按需提供一个或多个源码仓库。HTTP Git URL 会提示传输未加密并要求确认；HTTPS / SSH 推荐优先使用。不要把 Token、密码或私钥写进 URL、配置文件或文档。

### 5.5 初始化完成后的目录形态

下面是双仓库项目的典型结构：

```text
my-app/
├── .pks-workspace.yaml
├── AGENTS.md                 # 仅在允许创建 Workspace 薄入口时出现
├── project-pks/              # 项目知识与工程记录，独立 Git 边界
├── backend/                  # 业务源码仓库，保留自己的 Git
└── frontend/                 # 业务源码仓库，保留自己的 Git
```

实际文件会随项目结构和初始化选项变化。PKS 不会为了看起来完整而预先创建所有知识目录。

## 6. 让 Agent 使用 PKS

初始化后，先从 PKS 产品仓库执行一次只读入口检查：

```powershell
python "$PksRoot\pks.py" agent check --workspace "$Workspace"
```

该命令检查 Workspace 指针、Instance 配置 Schema、Instance Agent 入口和固定规则文件，以及 Workspace 级 `AGENTS.md` / `CLAUDE.md` 引用。它不会创建、修改或合并任何入口文件，也不能证明具体 Harness 已在运行时读取这些文件；通过后仍需在目标 Workspace 根目录打开 Agent 做一次真实任务验证。


1. 使用受支持的 Agent / Harness 打开 Workspace，而不是只打开单个源码子目录。
2. 确认 Agent 能发现 Workspace 的 PKS 入口（例如 `AGENTS.md`）并能通过 `.pks-workspace.yaml` 定位 Project PKS Instance。
3. 如果 Workspace 已有自己的 `AGENTS.md` 或 `CLAUDE.md`，不要覆盖原内容；按使用手册的入口合并规则处理。
4. 直接提出一个真实开发任务，例如：“请修复登录接口在无效 Token 下返回错误状态码的问题，并补充回归测试。”

Agent 默认直接理解并处理简单、明确、局部的任务；只有任务边界不清、跨仓库/跨组件协作或需要正式追踪时，才按需执行任务路由。只有出现续作、复发、历史 ID 或可能重复等线索时才查找历史记录或知识。不要把“全量理解项目”“初始化全部知识”作为每个新会话或任务的固定前置步骤。

如果 Agent 没有读取入口，先检查 Agent 是否打开了 Workspace 根目录，以及当前 Harness 是否支持对应入口文件。兼容性证据和已知限制见[实测兼容性记录](AGENT-HARNESS-COMPATIBILITY.md)。

## 7. 日常如何使用

日常工作流也可以统一从产品根目录的 `pks.py` 调用，不必记住每个底层脚本路径：

```powershell
# 查看受控 Runtime 工具目录并检查固定入口
python "$PksRoot\pks.py" runtime list
python "$PksRoot\pks.py" runtime check

# 使用统一 Runtime 执行入口；底层参数保持原样
python "$PksRoot\pks.py" runtime run route --instance "$Workspace\project-pks" --request "任务描述"
python "$PksRoot\pks.py" runtime run bug --help
python "$PksRoot\pks.py" runtime run feature --help
python "$PksRoot\pks.py" runtime run knowledge --help
python "$PksRoot\pks.py" runtime run check all --instance "$Workspace\project-pks"

# 旧 workflow 命令继续兼容
python "$PksRoot\pks.py" workflow bug --help
```

该入口只负责转发参数并返回底层脚本退出码；BUG、Feature、Route、Knowledge 和 Checker 的原有实现、门禁与结果语义保持不变。


日常开发中，通常只需描述真实任务：

- 简单局部修改：Agent 可以按轻量路径处理，不必强制创建完整 Feature。
- 缺陷修复：使用 BUG 工作流记录现象、证据、根因、修复和回归结果。
- 新功能：需要计划、任务拆分和验收时，使用 Feature 工作流。
- 可复用工程知识：任务结束时判断是否值得沉淀；不要求每个任务都生成知识。
- 历史问题或已有功能续作：让 Agent 按历史发现规则查找相关记录，不要另建重复记录。

具体操作见[使用手册第 8–10 章](USER-GUIDE-zh-CN.md)。

## 8. 初始化后检查

先只读检查 Workspace → Instance → Agent 入口定位链：

```powershell
python "$PksRoot\pks.py" agent check --workspace "$Workspace"
```

检查通过只代表本地入口文件、指针和规则文件形成有效定位链；不能证明当前 Agent / Harness 会话已经实际加载。普通提及 `project-pks` 或 `.pks-workspace.yaml` 不算有效接入。若检查提示入口待人工合并，请保留原有 `AGENTS.md` / `CLAUDE.md`，核对后再人工合并，不要直接覆盖。

产品本身的检查从 PKS 产品仓库运行：

```powershell
python "$PksRoot\scripts\pks_check.py" product
```

Project PKS Instance 检查：

```powershell
python "$PksRoot\scripts\pks_check.py" all --instance "$Workspace\project-pks"
```

Linux Shell 请使用前述 `PKS_ROOT` / `WORKSPACE` 变量形式。若实例被放在 Workspace 之外，请传入实际实例路径。其他平台的兼容性以实测记录为准。

检查结果含 `Passed`、`Failed`、`Skipped` 和 `Blocked`。`Skipped` / `Blocked` 不能当作 `Passed`；`--fast` 也不等于完整检查。

## 9. 常见问题

### Workspace 非空，初始化被阻断

这是保护已有文件的安全规则。选择空目录，或先确认该目录是否已经有 PKS 初始化状态；存在未完成初始化状态时使用 `--resume`，不要手动删除状态文件来绕过检查。

### 命令在 PKS 产品仓库根目录运行失败

若没有传入 `--workspace`，Workspace 默认等于当前终端目录。回到空的目标 Workspace，再通过 `PksRoot` / `PKS_ROOT` 中的脚本绝对路径调用 `pks.py`。

### Git Clone 认证失败

先在普通终端确认 Git 本身可以访问目标仓库，再检查 SSH Key、SSH Agent 或 Git Credential Manager。不要把真实凭据写入 Git URL 或 PKS 文件。

### Agent 没有加载 PKS 入口

确认 Agent 打开的是 Workspace 根目录，检查 `AGENTS.md` 和 `.pks-workspace.yaml` 是否存在且路径正确，并确认当前 Harness 支持相应入口格式。不要覆盖已有 Agent 配置。

### 检查出现 Skipped 或 Blocked

查看明细和原因。快速检查会跳过部分项目；前置条件缺失则会 Blocked。应根据报告补齐前置条件或执行完整检查，不能把它们描述为通过。

## 10. 下一步阅读

- [完整使用手册](USER-GUIDE-zh-CN.md)：BUG、Feature、Knowledge、检查、升级和故障处理。
- [CLI 参考](CLI-REFERENCE-zh-CN.md)：命令参数、路径默认值、退出码和 Repository 生命周期命令。
- [Agent / Harness 兼容性记录](AGENT-HARNESS-COMPATIBILITY.md)：查看实际验证过的组合和未验证边界。
- [产品目标与设计原则](PRODUCT-VISION.md)：理解轻量化、Progressive Rigor 和 Knowledge Activation。
