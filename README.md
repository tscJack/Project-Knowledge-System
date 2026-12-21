# PKS — Project Knowledge System

面向 AI Coding Agent 的轻量级项目上下文与工程知识连续性框架。帮助开发者把项目背景、工程约束、决策、历史问题与可复用经验组织为可检索、可验证、可持续演进的项目知识，使不同会话、不同 Agent 能恢复当前任务需要的工程上下文。

> **版本：** `0.1.0-dev`（预发行开发版）
> **默认语言：** 简体中文（`zh-CN`）；机器标识、字段、状态、ID 和命令使用英文。
> **许可证：** 尚未确定，当前不应作为已授权开源版本再分发。详见 [`docs/LICENSE-NOTE.md`](docs/LICENSE-NOTE.md)。

## 核心价值

1. 新项目通过 B0/B1 最小初始化即可准备开始真实任务；
2. 知识随 BUG、Feature 和其他真实工作逐步建立，不要求接入前全量扫描；
3. 每次任务只读取必要的角色视角、工作流和项目知识；
4. BUG / Feature / API Contract / ADR / Integration / Knowledge 各有单一权威来源；
5. 通过 Candidate、Validation、Promotion 和 Evolution 控制知识可信度；
6. 简体中文规则 + 稳定英文机器标识，避免维护模型专属的重复规则；
7. Project PKS Instance 独立存放，不污染业务源码仓库。

## 先读使用手册

**首次使用建议完整阅读：** [`docs/USER-GUIDE-zh-CN.md`](docs/USER-GUIDE-zh-CN.md)

手册包括：产品与仓库边界、产品目录和实例目录逐项说明、开发者需要关注的文件、B0/B1/B2 初始化、日常 Agent 使用、BUG / Feature / Knowledge 工作流、脚本命令、检查维护、安全、升级和故障排查。

## 产品仓库结构

| 目录 | 内容 |
|---|---|
| `core/` | Agent 通用规则、上下文策略、知识生命周期、检索和任务路由唯一源 |
| `adapters/` | Agent 薄入口模板；只引用，不复制 Core 正文 |
| `roles/` | Frontend / Backend / Full-stack 角色 Profile |
| `schemas/` | 9 个机器结构契约 |
| `templates/` | BUG / Feature / Knowledge 等记录模板及空白实例模板 |
| `scripts/` | B0/B1/B2、路由、Knowledge、BUG、Feature、索引与 Checker 脚本 |
| `tests/` | 路由金标准、工作流验收用例和自动化测试（含 CLI 测试 `tests/cli/`） |
| `pks.py` | 简化项目接入 CLI：`python pks.py init` / `python pks.py doctor` |
| `requirements.txt` | Python 运行依赖清单（仅 PyYAML / jsonschema） |
| `examples/` | 空白阶段示例实例及合成演示项目 |
| `docs/` | 中文使用手册、Harness 兼容性、许可证和设计基线说明 |
| `MANAGED-FILES.md` | 产品源文件到实例文件的唯一映射及文件所有权规则 |
| `product-manifest.json` | 发行资产完整清单和产品元信息 |

## 快速开始

### 1. 一条命令初始化项目（推荐）

Clone 本仓库后，在仓库根目录执行：

```bash
python pks.py init
```

按简体中文向导依次填写项目名称、Workspace 路径（默认为启动 `init` 命令时的当前终端工作目录，回车接受）、PKS 实例目录（默认 `<Workspace>/project-pks`，可独立自定义——允许在 Workspace 外部或不同盘符）和一个或多个源码 Git URL，确认初始化计划后，PKS 自动完成：远端验证 → 源码 Clone → Project PKS Instance 创建（B0）→ 最小 Project Profile 生成（B1）→ 实例校验。Workspace 已存在且非空时 PKS 不会自动接管；仓库目标目录与 PKS 实例保持 Workspace 下彼此平级的独立子目录。

**支持的 Git URL 格式**：`http(s)://host[:port]/group/subgroup/repo.git`（HTTP 会提示传输未加密并需确认，适合内网 GitLab）、`ssh://git@host[:port]/path`、`git@host:path`（SSH SCP，支持 `~/.ssh/config` Host Alias）、IPv6 标准形式；`.git` 后缀可选，多级 Group 与反向代理子路径均可。认证使用系统 SSH Key / SSH Agent / Git Credential Manager，凭据不进入 PKS 配置与日志。缺少 `PyYAML` / `jsonschema` 时，确认后自动在产品仓库创建隔离 `.venv` 安装依赖并继续；不写入全局环境。

**已初始化项目自动识别**：对已存在 `.pks-workspace.yaml` 的 Workspace 再次运行 `python pks.py init --workspace <workspace>`，直接展示现有配置与检查结果（`already_initialized`），不再询问、不重复 Clone / B0 / B1；需要变更时显式使用 `--reconfigure`（展示差异计划并重新确认）。

也可以直接用参数模式（需要显式 `--yes` 授权）：

```powershell
python pks.py init `
  --workspace "C:\work\my-project" `
  --backend "git@github.com:company/my-api.git" `
  --frontend "https://github.com/company/my-web.git" `
  --non-interactive --yes
```

单仓库 / Monorepo 用 `--app`，额外仓库用可重复的 `--repo id=url`。完整参数、失败恢复（`--resume`）与环境检查见 [`docs/CLI-REFERENCE-zh-CN.md`](docs/CLI-REFERENCE-zh-CN.md)。

先检查环境：

```bash
python pks.py doctor
```

### 2. 检查产品仓库（维护者）

在本仓库根目录执行：

```bash
python scripts/pks_check.py product
```

### 3. 底层初始化（维护者 / 高级用法）

`pks.py init` 内部复用并编排以下脚本；只有需要精细控制或诊断时才手动执行。

将源码仓库和实例放在同一个 Workspace 下、彼此独立：

```text
workspace/
├── project-pks/
├── backend/
└── frontend/
```

PowerShell 示例：

```powershell
python scripts/b0_install.py `
  --workspace "C:\work\my-project" `
  --instance-name "project-pks" `
  --repo "backend=C:\work\my-project\backend" `
  --repo "frontend=C:\work\my-project\frontend" `
  --git --entry none
```

随后运行 B1：

```powershell
python scripts/b1_profile.py `
  --instance "C:\work\my-project\project-pks" `
  --project-id "my-project" `
  --project-name "My Project" `
  --purpose "项目用途" `
  --lifecycle brownfield
```

完成 B1 后，用第一个真实任务完成 B2：

```powershell
python scripts/b2_first_task.py `
  --instance "C:\work\my-project\project-pks" `
  --request "修复用户列表分页后筛选条件丢失的问题"
```

以上只是最小示例。参数含义、空项目、延后关联仓库、入口文件授权和安全边界，请阅读完整使用手册。

环境要求：Git 与 Python 3.11+；`PyYAML`、`jsonschema` 可由 `python pks.py init` 自动安装到产品仓库隔离 `.venv`，或手动执行 `python -m pip install -r requirements.txt`。

## 产品检查与实例检查

```bash
# 检查 PKS 产品资产、Schema、Manifest 和 Role Profile
python scripts/pks_check.py product

# 检查某个 Project PKS Instance
python scripts/pks_check.py all --instance /path/to/project-pks
```

`--fast` 会显式跳过较重检查，不等于完整检查。结果中的 `Skipped` / `Blocked` 不可当作 `Passed`。

## 当前能力状态

目前产品仓库已包含 B0–B7 的核心脚本和测试资产，并完成 B08 的跨项目、Agent / 模型验证工作。已在真实 Brownfield Spring Boot 项目上验证完整 B0/B1/B2 接入和一次 BUG 修复、回归与知识收尾；前端项目完成接入和路由/门禁验证。

**B08 Gate 8 未完全通过。** GLM 组合受供应商资源限制阻断，部分扩展模型探针、同 Harness A/B 和不同角色的端到端代码任务覆盖未完成。具体组合及范围见 [`docs/AGENT-HARNESS-COMPATIBILITY.md`](docs/AGENT-HARNESS-COMPATIBILITY.md)。不得宣称全 Agent / 全模型兼容。

当前版本为预发行开发版，不代表已正式开源发布。许可证待决定，详见 [`docs/LICENSE-NOTE.md`](docs/LICENSE-NOTE.md)。

## 更多文档

- [产品愿景与设计原则（唯一权威产品目标，功能取舍与设计评审的上层依据）](docs/PRODUCT-VISION.md)
- [完整使用手册（简体中文）](docs/USER-GUIDE-zh-CN.md)
- [CLI 参考（pks.py init / doctor）](docs/CLI-REFERENCE-zh-CN.md)
- [脚本职责与运行约束](scripts/README.md)
- [Managed / User-owned / Generated 文件映射](MANAGED-FILES.md)
- [Agent / Harness 兼容性实测](docs/AGENT-HARNESS-COMPATIBILITY.md)
- [设计基线说明](docs/DESIGN-BASELINE.md)
- [许可证待决说明](docs/LICENSE-NOTE.md)
- [贡献说明](CONTRIBUTING.md)
- [安全问题报告](.github/SECURITY.md)
