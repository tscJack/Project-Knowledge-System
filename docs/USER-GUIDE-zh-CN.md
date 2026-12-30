# PKS 使用手册（简体中文）

> 产品：Project Knowledge System（PKS）
> 当前版本：`v0.1.0`
> 文档语言：简体中文（`zh-CN`）
> 机器标识：英文（字段、路径、ID、状态枚举、命令保持稳定）
> 适用对象：使用 PKS 的前端、后端和全栈开发者。第一次使用请先阅读[首次使用指南](GETTING-STARTED-zh-CN.md)；参与 PKS 产品开发请阅读[产品开发者指南](DEVELOPER-GUIDE-zh-CN.md)。

本手册是完整操作手册。第一次接触 PKS 时，建议先按[首次使用指南](GETTING-STARTED-zh-CN.md)完成第一次初始化，再按当前任务查阅本手册。内容按任务组织，不需要从头到尾读完：

- 第一次接入项目 → §6（推荐先用 §6.0 的 `python pks.py init`）
- 理解 PKS 在真实项目中如何工作 → §7
- 日常开发中与 Agent 配合 → §8
- 处理 BUG / Feature / 知识 → §8.3 / §8.4 / §9
- 查询命令参数与退出码 → 本手册只讲"怎么做"，完整接口见 [`CLI-REFERENCE-zh-CN.md`](CLI-REFERENCE-zh-CN.md)
- 检查、故障排查 → §10 / §14
- 维护 PKS 产品本身 → 先读[产品开发者指南](DEVELOPER-GUIDE-zh-CN.md)，再查 [`scripts/README.md`](../scripts/README.md)、[`MANAGED-FILES.md`](../MANAGED-FILES.md)

产品目标与设计原则的权威来源是 [`PRODUCT-VISION.md`](PRODUCT-VISION.md)；§1.3 只是便于使用的简要说明。

---

## 1. 先认识 PKS

### 1.1 PKS 解决什么问题

PKS 是面向 AI Coding Agent 的轻量级项目上下文与工程知识连续性框架。它将项目档案、工程约束、任务路由、BUG、Feature、接口契约、技术决策、验证证据和可复用知识组织在一个独立的 Project PKS Instance 中，让 Agent 在新会话中能够以较低的上下文成本恢复必要的工程信息，并沿用已有的事实和交付记录。

PKS 的核心目标不是让 Agent 记住所有聊天内容，而是：

1. 让 Agent 快速掌握开始当前任务所需的项目背景。
2. 让不同会话、不同 Agent 使用同一份项目工程事实。
3. 让 BUG、Feature、API Contract、ADR、Integration 等记录有唯一权威来源。
4. 让重要知识有证据、有适用范围、有 Owner，并能够验证和演进。
5. 让简单任务保持简单，只在任务真正需要时增加调查、记录和验证。

### 1.2 PKS 不是什么

PKS 不是：

- Agent 模型或模型运行平台；
- 自动替代开发者做架构和业务决策的系统；
- 全量源码索引器或强制全仓扫描工具；
- 对话全文存档或通用知识管理平台；
- 必须依赖数据库、向量数据库、RAG、MCP、知识图谱或云服务的系统；
- 对生产环境操作的授权系统。

PKS 可以帮助 Agent 识别风险、记录证据和执行门禁，但不会因为任务被标记为 `L4` 就自动获得生产操作授权。

### 1.3 核心设计原则

- **渐进初始化：** 先建立最小项目档案，达到可开始工作的状态；后续知识由真实任务逐步补充。
- **按需披露：** 每个任务只加载必要角色、工作流和知识，不默认读取全部项目记录。
- **单一事实来源：** 一个事实只有一个权威文件，其他记录通过 ID 和路径引用。
- **证据优先：** 源码、测试、构建配置和真实运行结果优先于 Agent 推测。
- **轻量化：** 默认采用 Markdown、YAML、Git 和必要的本地 Python 脚本。
- **不污染业务仓库：** Project PKS Instance 与业务源码仓库分开存放。
- **中文优先：** 人和 Agent 阅读的规则、说明和记录默认使用简体中文；机器接口保持英文标识。

---

## 2. 必须理解的三个独立目录

PKS 使用时至少涉及三个不同的目录边界。不要把它们合并成一个 Git 仓库。

```text
workspace/
├── pks-product/          # PKS 产品仓库：上游产品本身
├── project-pks/          # 当前项目的 PKS 实例：项目知识与工程记录
├── backend/              # 业务源码仓库（示例）
└── frontend/             # 业务源码仓库（示例）
```

实际路径和名称可以不同，以上只是示例。

| 目录 | 谁维护 | 存放什么 | 是否独立 Git |
|---|---|---|---|
| PKS Product Repository | PKS 产品维护者 | Core、角色模板、Agent Adapter、Schema、脚本、通用模板、测试 | 是 |
| Project PKS Instance | 当前项目开发团队 | `PROFILE.yaml`、BUG、Feature、知识、项目约束、状态索引 | 是，推荐且 B0 要求建立独立边界 |
| Source Repository | 业务开发团队 | 实际业务源码、测试、构建和部署文件 | 保持原有 Git 仓库 |

### 2.1 PKS Product Repository

这是上游 PKS 产品本身。普通业务开发者通常不需要修改它，只需要使用其中的初始化脚本、模板和检查工具。

产品目录说明见本手册第 3 章。

### 2.2 Project PKS Instance

这是某一个具体项目的知识与工程记录仓库。每个项目可以拥有自己的实例。实例可以关联一个或多个源码仓库，但不会把源码仓库放到实例内部。

项目档案、BUG、Feature、Canonical Knowledge 等都存放在实例中，不应写进 `pks-product/`。

### 2.3 Source Repository

这是业务源码的真实来源。PKS 通过 `.pks/config.yaml` 中配置的相对路径关联源码仓库。PKS 初始化和检查过程不得把项目源码复制到实例，也不得在源码仓库中写入 PKS 管理文件。

### 2.4 Git 边界

建议三个目录分别管理 Git：

- `pks-product/`：上游产品 Git；
- `project-pks/`：项目知识实例 Git；
- `backend/`、`frontend/`：各自原有源码 Git。

禁止在业务源码仓库内部创建 `project-pks/`，也不要把 Project PKS Instance 作为 Source Repository 的子目录。

---

## 3. PKS 产品仓库目录说明

本节介绍开发者从产品仓库下载后，会看到哪些目录，以及哪些目录日常需要关注。

| 产品目录 | 内容 | 普通业务开发者 | PKS 产品维护者 |
|---|---|---|---|
| `core/` | 通用 Agent 规则、上下文策略、知识生命周期、任务路由 | 通常不直接修改 | **重点维护** |
| `adapters/` | `AGENTS.md`、`CLAUDE.md` 等薄入口模板 | 仅在接入 Agent 时参考 | 维护适配入口，不复制 Core 规则 |
| `roles/` | Frontend、Backend、Full-stack 角色 Profile | 通常不直接修改 | **重点维护** |
| `schemas/` | YAML/JSON 机器结构契约 | 修改实例记录时无需手工改 Schema | **修改数据结构时必须维护** |
| `templates/` | BUG、Feature、Knowledge 等记录模板及空白实例模板 | 创建记录时作为模板来源 | **重点维护** |
| `scripts/` | 初始化、路由、知识、BUG、Feature、索引和检查脚本 | 按需运行；不必逐个学习 | **重点维护** |
| `tests/` | 路由金标准、工作流验收用例、单元测试 | 通常不直接修改 | 每次规则或脚本变更都要更新/执行 |
| `examples/` | 合成演示项目和示例 PKS 实例 | 用于试用和学习 | 作为回归样本维护 |
| `docs/` | 用户手册、兼容性、许可证、设计基线说明 | **建议重点阅读** | 持续维护 |
| `.github/` | CI、安全报告和贡献模板 | 不需要日常关注 | 发布和协作时维护 |
| `MANAGED-FILES.md` | 产品文件到实例文件的映射及所有权规则 | **升级实例时必须参考** | 维护单一映射 |
| `product-manifest.json` | 产品发行资产清单及元信息 | 不需要手工修改 | 发布前必须检查 |

### 3.1 产品维护者重点关注的目录

如果你正在开发 PKS 产品本身，通常按以下关系工作：

- 修改规则：检查 `core/`，同时确认是否需要同步 `templates/instance/` 对应副本。
- 修改角色：更新 `roles/` 和 `templates/instance/roles/`，并维护角色 Frontmatter Schema / 测试。
- 修改项目数据结构：先更新 `schemas/`，再更新模板、脚本、测试与文档。
- 修改 BUG / Feature 行为：更新 `scripts/`、`templates/`、对应 Schema 和 `tests/`。
- 增加发行文件：更新 `product-manifest.json`，并运行 `pks_check.py product`。
- 修改实例受管文件：同步更新 `MANAGED-FILES.md` 与 `templates/instance/`。

不要只改脚本而不改 Schema / 模板 / 测试，也不要只更新实例模板而遗漏产品 Core 源文件。

### 3.2 `templates/instance/` 与 `examples/example-instance/` 的区别

- `templates/instance/` 是新实例安装时复制的空白产品模板。
- `examples/example-instance/` 是用于演示和测试的实例样本，不是新的权威模板。
- `examples/example-instance/` 当前演示 B0 已完成、B1 尚未开始的状态；其中缺少 `project/PROFILE.yaml`、知识和工作记录是有意设计，不是漏文件。
- `examples/demo-project/` 是合成源码项目，不包含真实客户业务信息。

### 3.3 哪些文件不属于产品仓库

以下内容应放在产品仓库之外：

- 每次实施 Batch 的执行日志和过程报告；
- 模型对话原文、Harness 调试输出和临时提示词；
- 具体客户或业务项目的 `PROFILE.yaml`、BUG、Feature 和业务知识；
- 本地密钥、Token、Cookie、`.env` 等凭据；
- 本机专属路径和个人工作目录信息。

---

## 4. Project PKS Instance 目录：开发人员最需要关注的地方

一个实例不会在初始化时创建全部目录。下列目录在第一次需要时才创建，符合渐进初始化原则。

```text
project-pks/
├── AGENTS.md
├── CLAUDE.md
├── .pks/
│   ├── config.yaml
│   └── bootstrap-state.yaml
├── agent-system/
│   ├── CORE-RULES.md
│   ├── CONTEXT-POLICY.md
│   ├── LANGUAGE-POLICY.md
│   └── KNOWLEDGE-LIFECYCLE.md
├── retrieval/
│   ├── TASK-ROUTING.md
│   └── RETRIEVAL-POLICY.md
├── roles/
│   ├── frontend.md
│   ├── backend.md
│   └── fullstack.md
├── project/
│   └── PROFILE.yaml
├── work/
│   ├── bugs/
│   ├── features/<FEAT-ID>-<slug>/
│   │   ├── FEATURE.md
│   │   ├── TASKS.md
│   │   └── INTEGRATION-*.md（适用时）
│   ├── api-contracts/
│   ├── decisions/
│   ├── integration/
│   └── handoffs/
├── knowledge/
│   ├── INDEX.md
│   ├── domains/<domain-id>/
│   └── candidates/
└── state/
    ├── ACTIVE-BUGS.md
    └── ACTIVE-FEATURES.md
```

上面展示的是可能逐步形成的目录，不表示实例创建时必须全部存在。

### 4.1 开发人员必须了解的目录和文件

| 路径 | 所有权 | 开发者需要做什么 | 注意事项 |
|---|---|---|---|
| `AGENTS.md` | Managed | Agent 入口；通常不用修改 | 只负责引用，不应复制规则正文 |
| `CLAUDE.md` | Managed | Claude Code 入口 | 引用 `AGENTS.md`，不要维护第二套规则 |
| `.pks/config.yaml` | User-owned | 配置 Workspace 和源码仓库相对路径，以及 Repository 生命周期注册（`repositories` active/pending；`retired_repositories` 历史身份） | 新配置 `base: workspace` 时相对 Workspace 根解析；旧配置（无 `base`）相对实例根解析；换目录后需重新核对 |
| `.pks/bootstrap-state.yaml` | User-owned / 脚本更新 | 查看 B0/B1 初始化里程碑与 B2 首任务发现里程碑 | 只记录初始化状态，不记录每次任务状态 |
| `agent-system/` | Managed | 阅读通用执行、上下文、语言和知识规则 | 不要直接修改实例副本；应通过产品升级流程更新 |
| `retrieval/` | Managed | 任务路由与检索规则 | 是 Agent 检索入口，实例副本不可独立演进 |
| `roles/` | Managed | Agent 按任务读取对应角色 Profile | 不需要每次同时加载三份角色文件 |
| `project/PROFILE.yaml` | User-owned | **项目开发者最重要的维护文件之一** | 项目身份、仓库、组件、技术、能力、约束和证据的唯一权威 |
| `work/bugs/` | User-owned | **BUG 处理时重点关注** | 一个 BUG 一份正式记录，不在 `docs/` 再建副本 |
| `work/features/` | User-owned | **Feature 开发时重点关注** | 每个 Feature 一份 `FEATURE.md` 和一份 `TASKS.md` |
| `work/api-contracts/` | User-owned | 跨组件 API 行为约定 | 接口改动或联调任务按需读取 |
| `work/decisions/` | User-owned | 存放正式技术决策 ADR | 不把每次讨论都写成 ADR |
| `work/integration/` | User-owned | 跨组件真实联调记录 | 不能用静态阅读冒充运行联调 |
| `work/handoffs/` | User-owned | 独立任务交接或 L2 重构续接 | 不复制 BUG / Feature 的完整正文 |
| `knowledge/domains/` | User-owned | **长期复用的正式知识** | 一个事实一个 Canonical Owner，必须有来源/范围/状态 |
| `knowledge/candidates/` | User-owned | 暂时不能晋升的候选知识 | `proposed` 不是正式知识，不进入默认启动集 |
| `knowledge/INDEX.md` | User-owned / 手工维护 | 导航 Canonical Knowledge（程序化发现以 `knowledge_check.py search` 为准） | 不写第二份知识正文 |
| `state/ACTIVE-BUGS.md` | Generated | 查看活动 BUG 和处置记录索引 | **禁止手工编辑生成区域** |
| `state/ACTIVE-FEATURES.md` | Generated | 查看活动 Feature 索引 | **禁止手工编辑生成区域** |

### 4.2 Managed、User-owned、Generated 的区别

- **Managed：** 上游 PKS 定义的通用文件。实例中只是受管副本。升级时先比较差异，用户确认后替换。
- **User-owned：** 当前项目和开发团队拥有的事实与工作记录。PKS 升级不得覆盖、删除。
- **Generated：** 由索引/检查脚本生成的投影。只通过生成器更新，不手工维护。

完整映射以产品仓库 `MANAGED-FILES.md` 为准。

### 4.3 最值得开发者经常查看的文件

对大多数项目开发者，通常最值得关注的是：

1. `project/PROFILE.yaml`：确认 Agent 是否掌握正确项目事实。
2. 当前 `work/bugs/<BUG-ID>.md`：查看复现、根因、修复和证据。
3. 当前 `work/features/<FEAT-ID>/FEATURE.md`：需求、范围、业务规则和验收标准。
4. 当前 `work/features/<FEAT-ID>/TASKS.md`：任务负责人、依赖、状态和验证结果。
5. `knowledge/INDEX.md` 与具体 Canonical Knowledge：复用稳定经验。
6. `state/ACTIVE-BUGS.md` / `ACTIVE-FEATURES.md`：快速了解当前工作状态。

不需要每次打开所有这些文件。遵循任务路由，只读取与当前任务有关的部分。

---

## 5. 环境准备

### 5.1 必需软件

- Git：实例 Git 边界及产品版本管理。
- Python 3.11 或更新的 Python 3 版本：产品脚本使用 `tomllib` 等标准库能力。
- Python 包 `PyYAML`、`jsonschema`：YAML 读取和 Schema 校验。
- 一个支持项目级指令文件或可读取 PKS 文件的 Agent Harness，例如 Claude Code、Codex、WorkBuddy 等。

PKS 不要求安装数据库、向量服务或常驻后台服务。

### 5.2 安装 Python 依赖

在 PowerShell 中：

```powershell
py -3.11 --version
py -3.11 -m pip install PyYAML jsonschema
```

如果使用其他 Python 3.11+ 版本，将 `py -3.11` 替换为对应解释器命令。

**推荐方式：** 从 `pks.py init` 进入时无需预先手工安装——缺少 `PyYAML` / `jsonschema` 时，CLI 会在你确认初始化计划后，自动在产品仓库内创建隔离 `.venv` 并按 `requirements.txt` 安装，然后用 `.venv` 解释器继续初始化；不写入全局 Python 环境，不修改 PATH。也可以手动执行 `python -m pip install -r requirements.txt`。

### 5.3 验证产品仓库

在 PKS 产品仓库根目录执行：

```powershell
python "$ProductRoot\pks.py" runtime run check product
```

此命令检查产品自身的 Schema、发行 Manifest 资产和角色 Profile，不需要 `--instance`。

---

## 6. 新项目接入：B0 → B1 初始化与 B2 首个任务发现

### 6.0 推荐入口：`python pks.py init`（普通开发者）

普通开发者只需记住 `python pks.py init`。但要注意：**命令应在目标 Workspace 目录中运行**，因为默认 Workspace 就是启动命令时的当前终端目录。不要在 PKS 产品仓库根目录直接运行不带 `--workspace` 的初始化。

PowerShell 示例（先修改两个路径）：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\work\my-project"
New-Item -ItemType Directory -Force $Workspace | Out-Null
Set-Location $Workspace
python "$PksRoot\pks.py" doctor
python "$PksRoot\pks.py" init
```

Bash 示例：

```bash
PKS_ROOT="/opt/Project-Knowledge-System"
WORKSPACE="$HOME/work/my-project"
mkdir -p "$WORKSPACE"
cd "$WORKSPACE"
python "$PKS_ROOT/pks.py" doctor
python "$PKS_ROOT/pks.py" init
```

简体中文向导依次收集：项目名称（先问名称，避免与路径混淆；例如：PKS，留空时根据工作区或仓库名称自动生成）、Workspace 路径（默认为启动 `init` 命令时的当前终端工作目录，回车接受；也可输入自定义绝对路径，相对路径按当前终端工作目录解析）、PKS 实例目录（默认 `<Workspace>/project-pks`，回车接受；也可输入独立绝对路径——允许在 Workspace 外部或不同盘符）、后端 Git 地址（可留空）、前端 Git 地址（可留空）、两端都留空时的单仓库 / Monorepo Git 地址、可选附加仓库（`id=url`）、Project ID（可全部回车自动推导）。确认初始化计划后，CLI 自动完成：

1. `git ls-remote` 验证所有远端可达；
2. Clone 到 Workspace 内隐藏 staging 目录，全部成功后移动到 `backend/`、`frontend/`、`app/` 或 `<id>/` 最终目录；
3. 调用 B0 创建 PKS Instance（含 Config、Bootstrap State、实例 Git 边界、Workspace 指针 `.pks-workspace.yaml` 与本机路径文件 `.pks/local-paths.yaml`）；
4. 调用 B1 生成最小 `project/PROFILE.yaml`（有限只读发现，未知保持 unknown）；
5. 运行 `validate_instance.py` 与 `pks_check.py all` 做最终校验并输出摘要。

**向导返回与错误恢复：** 初始化向导会在每一个交互输入框前显示当前阶段可用的操作，不需要记忆隐藏命令。输入 `back` 或兼容旧写法 `:back` 可返回当前阶段的上一步；输入 `cancel` 或兼容旧写法 `:cancel` 可随时取消本次初始化。第 1 步「项目配置」已经是最前面的步骤，输入 `back` 会提示当前没有更早步骤并重新显示当前输入框，不会将其误当作路径。第 2 步「代码仓库配置」输入 `back` 可返回项目配置；返回后本轮已录入的仓库信息会清空，需要重新录入。第 3 步计划确认菜单输入 `back` 可返回仓库配置重新录入；选择修改仓库配置时，CLI 会先明确提示当前仓库录入将被清空，但不会修改源码目录或 Git 仓库。在计划确认阶段编辑项目或仓库配置时输入 `back`，会放弃本轮尚未完成的修改并回到计划确认，原计划保持不变。取消命令在所有向导输入阶段有效，取消后不会继续 Clone、创建 Instance 或写入项目文件。若需要将 `back` / `cancel` 作为普通字段值（例如项目名称或 Project ID），请在前面加 `=`，例如 `=back` / `=cancel`；若需输入同名 Windows 相对目录，也可使用 `.\back` / `.\cancel`。完整绝对路径不受影响。确认菜单仍支持 `1/2/3/0`，其中 `0` 仅在确认菜单中表示取消。URL、分支、仓库 ID 和路径的格式错误仍优先在当前输入项重试。

**路径与配置契约**：Workspace 与 PKS Instance 是两个独立可配置的路径；`.pks-workspace.yaml`（Workspace 根）是实例定位指针，`.pks/local-paths.yaml`（实例内，已加入实例 .gitignore）保存本机 Workspace 绝对路径，`.pks/config.yaml` 中仓库路径以 Workspace 为基准（`base: workspace`，如 `path: backend`），不含本机绝对路径，可随项目版本管理；旧配置（无 `base` 字段）仍按实例根基准向后兼容。

**默认路径规则（第四轮优化后）：**

- Workspace 默认路径为启动 `python pks.py init` 时的当前终端工作目录。它不是 PKS 脚本所在目录、不是 PKS 安装目录、不是用户 Home 目录，也不根据 Project ID 或项目名称自动拼接。例如在 `D:\Projects\MyWorkspace` 下执行 `python D:\PKS\Project-Knowledge-System\pks.py init`，默认 Workspace 就是 `D:\Projects\MyWorkspace`。
- PKS Instance 默认路径为 Workspace 下的 `project-pks` 子目录（固定名称，不按 Project ID 或项目名称拼接）。修改 Workspace 后，默认 Instance 路径随之重新计算；用户也可以手动指定独立路径。
- 从一个已经存在其他文件的项目目录启动 `init` 时，当前终端目录虽然是默认 Workspace，但 PKS 不会自动接管该目录（见下方安全规则）。

**路径安全规则（向导与最终预检共同执行）：**

- Workspace 已存在且非空时：PKS 不自动接管、不自动覆盖、不自动清理、不自动删除已有文件；请重新选择一个符合安全规则的目录。
- PKS Instance 不能与 Workspace 相等，也不能是 Workspace 的祖先目录；已存在且不允许覆盖的实例目录会被阻断；用户可以指定其他符合规则的目录。
- 仓库目标目录（`backend/`、`frontend/`、`<id>/`）与 PKS Instance 发生真正的路径重叠或嵌套冲突时，PKS 会阻断初始化。
- Workspace 不得位于 PKS 产品仓库或任何源码 Git 仓库内部；Workspace 不能是磁盘根目录或用户主目录本身。

以下布局属于预期的正常形态——三个目录是 Workspace 下彼此平级的独立子目录，不会被误判为冲突：

```text
MyWorkspace/
├── backend/
├── frontend/
└── project-pks/
```

成功时显示 `ready_for_first_task` 与目录布局；随后在 Workspace 中打开受支持的 Agent，直接描述第一个真实任务即可（不需要手工执行 B0/B1/B2 命令）。`pks.py init` 只编排 B0、B1 与最终校验，不会自动调用 B2；日常非平凡任务仍由实例固定启动集与任务路由 `TASK-ROUTING.md` 路由（见 §7.4）。

**安全约定（向导自动遵守）：** 计划确认前不访问网络、不安装依赖、不写入任何文件；支持 HTTP / HTTPS / SSH（`ssh://` 与 `git@host:path`，含 Host Alias、自定义端口、多级 Group、内网 IP / 域名、IPv6 标准形式，`.git` 后缀可选）——检测到 HTTP 时提示传输未加密并需用户明确确认；URL 内嵌密码 / PAT / Token 一律拒绝（认证走系统 SSH Key / SSH Agent / Git Credential Manager）；保持默认 TLS 证书校验（企业 CA 请导入系统信任，不提供全局关闭 sslVerify 的选项）；`git://` 明文协议默认不支持并给出明确原因；不覆盖任何已有目录和文件；不自动安装源码依赖、不运行 Build/Test、不迁移数据库；日志与运行状态脱敏。

**错误分类（不与"URL 无效"混为一谈）：** URL 格式错误、DNS 解析失败、连接被拒绝 / 超时、认证失败、TLS 证书错误、仓库不存在或无权限、空仓库由语法校验与 `git ls-remote --heads` 分层区分；空仓库属合法情况（无分支也能完成接入）；认证失败等访问类错误会给出对应中文修复建议，不会提示"URL 无效"。

**失败与恢复：** 任一仓库验证或 Clone 失败时初始化暂停，已成功的仓库与运行状态保留在 `<workspace>/.pks-init/state.json`；修复网络或凭据后运行 `python pks.py init --resume` 从断点继续（已放置仓库不重复 Clone，B0/B1 已完成阶段不重复执行）。`--resume` 会校验 run_id、计划 hash 与各仓库 Git Root / remote；与原计划不一致时暂停并要求重新确认。

**再次运行与变更：** 对已初始化（存在 `.pks-workspace.yaml`）的 Workspace 再运行 `python pks.py init --workspace <workspace>`，进入已初始化项目模式：展示现有配置与检查结果并返回 `already_initialized`，不再询问路径与 Git URL、不重复 Clone / B0 / B1。如需变更实例路径或仓库，显式使用 `--reconfigure`：展示差异计划并要求重新确认；`--reconfigure` 仅自动应用"新增仓库"（Clone + 放置 + 追加 config 条目 + B1 增量合并）；已移除（Retired）Repository 的 ID 不允许被新增仓库复用，必须走显式 `pks.py repo restore`。Repository 的移除、路径移动/重绑、恢复与只读核对使用 `pks.py repo`（见 §6.6）。

**环境自检：** `python pks.py doctor` 检查 Python 3.11+、Git、`PyYAML` / `jsonschema` 与产品必要文件（只读，不安装）。

**参数模式（脚本化）：** 提供全部输入并用 `--non-interactive --yes` 显式授权；`--dry-run` 只输出计划，不访问网络、不创建 `.venv`、不写入文件。完整参数见 [`CLI-REFERENCE-zh-CN.md`](CLI-REFERENCE-zh-CN.md)。

PowerShell 示例（前后端多仓库）：

```powershell
cd C:\dev\pks-product
python pks.py init `
  --workspace "C:\work\my-project" `
  --backend "git@github.com:company/my-api.git" `
  --frontend "https://github.com/company/my-web.git" `
  --non-interactive --yes
```

单仓库 / Monorepo 示例：

```powershell
python pks.py init `
  --workspace "C:\work\my-tool" `
  --app "https://github.com/company/my-tool.git" `
  --non-interactive --yes
```

B0 / B1 底层脚本仍保留给维护者精细控制与诊断，见以下小节。

### 6.1 初始化前准备

先确定：

- Workspace Root：放置 Project PKS Instance 和源码仓库的共同工作区目录；
- Source Repository：实际业务代码的 Git 仓库路径；
- Instance Name：默认建议 `project-pks`；
- 仓库标识：例如 `backend`、`frontend`、`app`，只能使用小写字母、数字和连字符；
- 是否同意创建实例 Git 仓库；
- 是否同意在 Workspace Root 创建 `AGENTS.md` / `CLAUDE.md` 薄入口。

建议结构：

```text
my-workspace/
├── project-pks/
├── backend/
└── frontend/
```

### 6.2 B0：Install / Attach（内部初始化阶段）

B0 是 `pks.py init` 内部调用的安装与仓库关联阶段，不是普通开发者需要单独执行的入口。开发者统一使用 `pks.py init`：

- 远端仓库：使用 `--backend` / `--frontend` / `--app` / `--repo`，由 PKS Clone。
- 已有本地仓库：使用 `--local-repo ID=PATH`，原地关联已有 Git Root，不 Clone、不移动源码。

**已有本地仓库示例：**

```powershell
$ProductRoot = "C:\dev\Project-Knowledge-System"
$Workspace = "C:\pks-workspaces\my-project"

python "$ProductRoot\pks.py" init `
  --workspace "$Workspace" `
  --local-repo "backend=C:\work\my-project\backend" `
  --local-repo "frontend=C:\work\my-project\frontend" `
  --dry-run

# 检查计划无误后执行
python "$ProductRoot\pks.py" init `
  --workspace "$Workspace" `
  --local-repo "backend=C:\work\my-project\backend" `
  --local-repo "frontend=C:\work\my-project\frontend" `
  --non-interactive --yes
```

无论仓库来源如何，B0 都负责创建独立 Project PKS Instance、建立实例 Git 边界、生成 `.pks/config.yaml` 与 `.pks/bootstrap-state.yaml`，并按选择准备 Workspace 薄入口。源码仓库只会被读取与关联，不会被 PKS 执行 Git init 或修改。

### 6.3 B1：Minimal Project Profile

B1 建立最小 `project/PROFILE.yaml`，让 Agent 知道项目是什么、有哪些仓库和组件、使用什么主要技术、哪些构建命令已声明以及哪些事实还未知。

示例：

```powershell
python "$ProductRoot\scripts\b1_profile.py" `
  --instance "$Workspace\project-pks" `
  --project-id "my-project" `
  --project-name "My Project" `
  --purpose "项目用途说明" `
  --lifecycle brownfield
```

常用参数：

- `--project-id`：项目 slug，会参与 BUG、Feature、Knowledge ID 前缀生成；建立后不要随意改名。
- `--project-name`：项目显示名称。
- `--purpose`：项目用途；业务含义应由开发者确认，不要仅凭目录名推断。
- `--lifecycle`：`brownfield` 或 `greenfield`。
- `--constraint id=category=statement`：添加用户确认的关键约束，可多次传入。
- `--empty-project`：用户明确选择空项目初始化时使用。

B1 的检查范围是有限的：仓库根目录一层、README、明确的构建/包配置 allowlist、CI 入口及明确声明的子项目信息。它不会递归读取整个源码树，不运行 Build/Test，不安装依赖，也不读取 `.env`、私钥等凭据文件内容。

B1 生成后应人工核对 `project/PROFILE.yaml`：

- `project.id` 是否正确；
- `topology.repositories` 是否与 `.pks/config.yaml` 一致；
- 项目形态、技术栈和组件是否有证据；
- 未确认的业务含义是否保留为 `unknown` / `pending`；
- 声明的构建/测试命令是否只是“声明”，而不是被错误标成实际执行通过。

B1 完成后，`.pks/bootstrap-state.yaml` 中 B1 应为 `completed`，`overall_status` 应派生为 `ready_for_first_task`。

### 6.4 B2：首个真实任务发现（独立可选脚本）

B2 是独立脚本 `scripts/b2_first_task.py`，**不是 `pks.py init` 自动执行的步骤，也不是每个任务都要执行的流程**。它要求 B1 已完成，使用首个真实任务调用统一 Router，按角色和任务类型发现相关知识域、记录 ID 和源码路径，并记录 `first_task_discovery` 里程碑；它不生成永久 Route 数据库。日常非平凡任务仍由 `TASK-ROUTING.md` 每次按需路由，与 B2 的首次任务发现不是同一概念。

示例：

```powershell
python "$ProductRoot\scripts\b2_first_task.py" `
  --instance "$Workspace\project-pks" `
  --request "修复用户列表分页后筛选条件丢失的问题" `
  --explicit-role backend
```

`--explicit-role` 可选；不指定时由 Router 根据请求、证据、项目 Capability 推断。若跨端事实尚不明确，不要强行指定 `fullstack`。

可按需提供：

- `--evidence`：已知错误信息、文件、符号或证据线索；
- `--target-path repo=path`：明确提示目标仓库中的相对路径，可多次提供。

B2 是可选的首任务发现步骤：可以执行以记录 `first_task_discovery` 里程碑，也可以跳过直接由 Agent 按任务路由开始工作；无论是否执行 B2，都可以开始真实任务。不要为了“完善 PKS”而先生成所有知识域或完整 API 清单。

### 6.5 B0 / B1 / B2 的边界

| 阶段 | 建立什么 | 不做什么 |
|---|---|---|
| B0 | 实例目录、Git、仓库映射、配置、受管入口文件 | 不分析完整项目，不生成 Profile |
| B1 | 最小 Profile、有限技术事实、未知项 | 不递归扫描源码，不运行测试，不建立所有业务知识 |
| B2（独立可选） | 首个任务的路由与精准发现；记录 `first_task_discovery` 里程碑 | 不是 `pks.py init` 步骤；不预建空知识域，不生成永久 Route 数据库 |
| 日常任务 | 根据 BUG / Feature / Research 等实际工作补充记录 | 不重复执行全量初始化 |

### 6.6 Repository 生命周期管理（`pks.py repo`）

`repository_id` 是稳定身份，`path` 是可变位置。PKS 管理的是项目与 Repository 的关联生命周期，不是接管 Git 仓库：

- **List / Inspect（只读）**：`python pks.py repo list --workspace <workspace>` 展示 Active / Pending Revalidation / Retired；`python pks.py repo inspect --workspace <workspace> --id <id>` 查看路径、Git Root / Branch / 工作区、Profile 事实、历史 Work 引用与待处理 Task。
- **Remove（解除关联，不是删除仓库）**：`python pks.py repo remove --workspace <workspace> --id <id> --reason "<原因>" --confirm-id <id> --yes`。存在未完成 Task 引用时默认 Blocked；影响分析会展示归属无法确定的未归属活动 Feature / BUG（不猜测归属、不修改记录），实际移除需显式 `--confirm-unclassified-work`（交互模式需额外确认）；移除最后一个 Active Repository 需显式 `--allow-empty-project`。Remove 将 Config 条目移入 `retired_repositories`、Profile 标记 `lifecycle_status: retired`，**绝不删除源码目录、Git 仓库/历史、历史 BUG/Feature/Task/Knowledge、实例或其他 Workspace 文件**。
- **Move / Rebind**：用户或外部工具完成目录移动后，执行 `python pks.py repo move --workspace <workspace> --id <id> --path <new-path> --base workspace --confirm-id <id> --yes`。目标必须存在且为有效 Git Root；同时可访问旧/新路径时核对标准化 Remote（不一致则阻断）；旧路径不可访问或无法比对时需显式 `--confirm-same-repo`。Move 不移动目录、不 Clone、不改 Remote、不改变 Repository ID；更新后状态为 `pending_revalidation`，由 B1 重新核验成功后恢复 Active。
- **Restore**：`python pks.py repo restore --workspace <workspace> --id <id> --path <path> --base workspace --confirm-id <id> --yes`。ID 必须在 Retired Registry 中，保留原 ID 重新加入 Config 并置为 `pending_revalidation`；B1 有限只读发现与 Profile 校验成功后才恢复 Active；失败则保持 `pending_revalidation`、说明原因并保留可恢复状态与历史记录。
- **Reconcile（V1 只读）**：`python pks.py repo reconcile --workspace <workspace>` 检查 Config/Profile 生命周期一致性、Active/Pending 路径与 Git Root、重复 Repository ID / 重复 Git Root、Retired 关联未完成任务、未知 Repository ID 引用、Pending 长期未核验；不自动删除、移动或恢复任何 Repository。路径暂时不存在不代表用户想删除仓库。

生命周期与历史数据规则：Retired Repository 仍是有效历史身份，历史 BUG / Feature / Task / Knowledge 引用继续合法；但不得作为新开发任务目标，仅属于 Retired / Pending Repository 的 Commands 与 Capability 不作为当前可执行能力推荐；Pending Revalidation Repository 不得用于正常代码修改、构建和部署。Restore 并执行 B1 后，旧 Commands / Capabilities 若在最近一次 B1 核验中未再被观察到，保留历史记录但标记为失效，不再进入当前可用命令与能力；共享 Capability 保留仍然有效的 Active Scope。Config 为操作依据，Profile 的 `lifecycle_status` 是可读投影；旧 Config 缺 `status`、旧 Profile 缺 `lifecycle_status` 均按 `active` 兼容。详细参数见 [`CLI-REFERENCE-zh-CN.md`](CLI-REFERENCE-zh-CN.md) §9。

---

### 6.7 已有本地项目接入（init 本地仓库模式）

已有代码仓库不需要重新 Clone。普通开发者仍通过唯一入口 `pks.py init`，选择已有本地仓库模式，在已有 Workspace 中创建独立 PKS Instance 并关联本地 Git 仓库。

#### 交互式录入

进入已有本地仓库模式后，按行录入仓库，格式为 `仓库ID=本地路径`：

```text
backend=D:\Projects\MyApp\backend
frontend=D:\Projects\MyApp\frontend
```

- ID 使用小写字母、数字和连字符，例如 `backend`、`frontend`。
- 每个 Git Root 只能登记一次，即使使用不同 ID 或相对路径、绝对路径指向同一个仓库也会被识别为重复。
- 路径包含空格时直接输入即可，不需要额外添加引号。
- 录入完成后，按空回车或输入 `n` / `N` 结束；至少需要成功登记一个仓库。
- 只有整行单独输入 `n` 或 `N` 才会结束；`n=本地路径` 仍是合法仓库录入。
- 格式错误或重复登记会显示原因，修正后可以继续录入，不会因此修改源码仓库。

PowerShell 示例：

```powershell
$PksRoot = "D:\tools\Project-Knowledge-System"
$Workspace = "D:\PKSData\MyApp-Workspace"

# 先做只读计划；Workspace 与源码 Git Root 分离
python "$PksRoot\pks.py" init --workspace "$Workspace" `
  --local-repo backend="D:\Projects\MyApp\backend" `
  --local-repo frontend="D:\Projects\MyApp\frontend" `
  --non-interactive --yes --dry-run

# 检查无误后执行
python "$PksRoot\pks.py" init --workspace "$Workspace" `
  --local-repo backend="D:\Projects\MyApp\backend" `
  --local-repo frontend="D:\Projects\MyApp\frontend" `
  --non-interactive --yes
```

使用约束：

- Workspace 必须位于所有源码 Git Root 之外。源码仓库可以位于 Workspace 内部，也可以单独存放在 Workspace 外部；使用绝对路径时，Workspace 与源码仓库必须位于同一盘符/卷。若当前项目目录本身就是 Git Root，可在独立产品数据目录创建 PKS Workspace，再通过绝对路径关联原仓库。
- 每个 `--local-repo ID=PATH` 必须指向一个独立 Git Root，可以在 Workspace 内部或外部；相对路径以 Workspace 为基准，也支持绝对路径。一个 Monorepo 只关联其 Git Root，不关联普通子目录；不允许多个注册仓库彼此嵌套。
- 本地仓库模式不 Clone、不移动源码、不切换分支、不改写源码仓库 Git 配置或文件；它会在接入前后核对源码仓库的 HEAD、分支、工作区状态和 Remote。Workspace 与源码仓库跨盘符/卷时，当前路径契约无法生成相对路径，会在写入前阻断。
- 默认在 `<Workspace>/project-pks` 创建独立实例。已有 Instance、Workspace 指针或未完成的 init 状态会被阻断，不会自动覆盖或接管。
- 默认尝试创建 Workspace `AGENTS.md` 薄入口；已有 `AGENTS.md` / `CLAUDE.md` 永不覆盖。已有文件没有 PKS 定位引用时，需要人工合并后 Agent 才能从 Workspace 根自动发现实例。
- 接入完成后应确认初始化状态为 `ready_for_first_task`，并查看 Profile 中的 Repository、技术栈和 Unknown 项。不要为了消除 Unknown 而扩大扫描范围。

`init` 的本地仓库模式复用 B0 / B1，不是第二套初始化或知识治理流程。远端 Clone 与已有本地仓库均使用 `pks.py init`；已有 Instance 的仓库增删、移动和恢复仍使用 `pks.py repo` / `--reconfigure`。

---

## 7. PKS 在实际项目中如何工作

> 本章是整本用户手册的总体运行机制说明：帮助首次使用 PKS 的开发者理解 PKS 在真实项目中由哪些部分组成、Agent 如何加载项目上下文并完成一次任务，以及验证证据和知识如何被保留并跨会话复用。具体操作命令见 §6、§8 及后续章节。

### 7.1 PKS 的整体工作方式

| 组成 | 实际职责 |
|---|---|
| PKS Product Repository | 提供通用规则（`core/`）、角色 Profile、JSON Schema、记录模板、确定性脚本、测试与产品文档（即本仓库） |
| Project PKS Instance | 保存当前项目的 `PROFILE.yaml`、BUG / Feature / API Contract / ADR / Integration / Handoff 记录、Canonical Knowledge / Candidate 及生成的状态投影 |
| Source Repositories | 保存实际业务源码、测试、构建与配置，由 `.pks/config.yaml` 关联 |
| Agent Harness | 提供 Agent 运行环境、工作目录与项目级入口文件（`AGENTS.md` / `CLAUDE.md`）发现机制 |
| Agent | 理解任务，按 PKS 规则加载最小上下文、路由、按需检索、修改代码、执行真实验证并写入记录 |

需要明确以下几点，避免误解 PKS 的自动化能力：

- PKS 不是 Agent 模型，也不是常驻后台服务；它没有自动运行的任务循环，也不依赖数据库、向量服务、RAG、知识图谱或云服务。
- PKS 不会自动全量扫描全部源码，不会自动归档所有聊天内容，也不会代替 Agent 理解任务、修改代码或做架构与业务决策。
- Agent 仍然承担任务理解、代码修改和验证执行；PKS 通过规则、项目事实、可检索知识与确定性工作流工具，为 Agent 提供稳定约束、状态门禁和证据载体。
- 正式工作记录和长期项目知识保存在 Project PKS Instance，业务代码修改留在 Source Repositories；PKS 不把管理文件写入业务源码仓库，也不把聊天历史当作持久化对象。
- `risk_overlay: L4` 等风险标记只用于提醒和门禁，不是生产数据、部署或其他危险操作的执行授权。

### 7.2 一次性项目初始化

普通开发者推荐入口是 `python pks.py init`（见 §6.0）。按当前 `pks.py` 源码，实际编排为：

```text
python pks.py init
    ↓
Git 远端验证 / Clone 到 staging / 安全放置到最终目录
    ↓
B0：创建独立 Project PKS Instance（配置、Git 边界、仓库映射、
     Workspace 指针 .pks-workspace.yaml 与本机路径 .pks/local-paths.yaml）
    ↓
B1：有限只读发现（根目录一层、README、构建/包配置 allowlist、CI 入口、
     显式声明的 Monorepo 子项目清单），生成最小 project/PROFILE.yaml
    ↓
validate_instance.py + pks_check.py all 最终校验
    ↓
ready_for_first_task
```

必须区分 **B2 首次任务发现** 与 **日常每个非平凡任务的正常路由**：

- `pks.py init` 只编排 B0、B1 和最终校验，**不会调用 `scripts/b2_first_task.py`**，也不会运行 Build/Test 或执行全量源码扫描。
- B2 是独立可选脚本，用于首个真实任务的任务驱动发现：检查 `.pks/bootstrap-state.yaml` 存在且 B1 已完成，调用统一 Router `route_task.route`，有限发现相关 Knowledge Domain 是否存在、精确工作记录 ID 是否有对应记录、目标源码路径是否可解析；不预建空知识域、占位文件或永久 Route 数据库；完成时把 `first_task_discovery` 记录为 `completed`。
- B2 不是必须步骤，不随每个任务重复执行；即使不运行 B2，Agent 仍会在日常任务中按 `TASK-ROUTING.md` 执行正常路由（见 §7.4）。
- B0 / B1 是初始化步骤，后续任务不重复执行。

### 7.3 Agent 启动与最小上下文加载

PKS 将启动阶段读取的上下文划分为三类，定义以实例内 `agent-system/CONTEXT-POLICY.md` §1 为准：

| 概念 | 含义 | 包含内容 |
|---|---|---|
| **固定规则上下文（Fixed Core Context）** | 每次会话进入实例后必须加载的固定规则文件集合，**不超过 4 个文件** | 实例入口 `AGENTS.md`、`agent-system/CORE-RULES.md`、`agent-system/CONTEXT-POLICY.md`、`retrieval/TASK-ROUTING.md` |
| **入口定位开销（Bootstrap / Locator Overhead）** | 为找到正确 Project PKS Instance 而读取的入口指引和定位配置；不计入 4 文件固定规则集，但实际读取有少量 Token 成本 | Workspace Root 薄入口 `AGENTS.md`（及可选的 Workspace Root `CLAUDE.md` 引用）、Workspace Root `.pks-workspace.yaml`、必要的实例入口引用文件（如实例根 `CLAUDE.md`） |
| **按需加载上下文（Progressive Context）** | 进入实例后按任务路由逐步读取的业务上下文 | Role Profile、`project/PROFILE.yaml`、BUG / Feature / Task、API Contract、Canonical Knowledge 与源码等 |

入口文件的实际职责：

- `adapters/AGENTS.md` / `adapters/CLAUDE.md`：Workspace Root 薄入口模板（仅在用户明确同意后由 B0 创建）。`AGENTS.md` 只负责读取 `.pks-workspace.yaml` → 解析 `pks_instance_path` → 指向实例根 `AGENTS.md`，属于入口定位开销；`CLAUDE.md` 仅 `@AGENTS.md` 引用，不含规则正文。
- `templates/instance/AGENTS.md` / `CLAUDE.md`：实例根入口。`AGENTS.md` 是固定规则上下文的实例入口文件，只引用其余 3 个规则文件，不复制规则正文；`CLAUDE.md` 通过 `@AGENTS.md` 引用同一入口。
- `core/agent-system/CONTEXT-POLICY.md`：固定规则上下文与入口定位开销的唯一声明者。

**各启动模式的真实加载链**（按 B0 当前实际安装行为）：

| 启动模式 | 第一个入口文件 | 定位文件 | 固定规则上下文（≤4 文件） | 按需加载与重复读取说明 |
|---|---|---|---|---|
| 直接打开实例根 / `--entry pks-root`（Agent 工作区为实例根，B0 不创建 Workspace 入口） | 实例根 `AGENTS.md` | 无 Workspace 定位文件 | 实例 `AGENTS.md` + `CORE-RULES.md` + `CONTEXT-POLICY.md` + `TASK-ROUTING.md`（4 个 Markdown） | Role Profile、Profile、记录、知识、源码按路由按需读取；规则正文不重复加载 |
| Workspace Root Thin Entry：`--entry AGENTS.md`（`pks.py init` 默认创建方式） | Workspace Root `AGENTS.md`（入口定位） | Workspace Root `.pks-workspace.yaml` | 实例 `AGENTS.md` + 上述 3 个规则文件（4 个 Markdown） | 实际为 4 个固定规则文件 + 2 个定位读取（薄入口 + 定位 YAML）；Workspace 薄入口与实例入口职责不同，规则正文不重复加载 |
| Workspace Root Thin Entry：`--entry CLAUDE.md`（B0 显式选项） | Workspace Root `CLAUDE.md`（内容 `@AGENTS.md`） | Workspace Root `AGENTS.md`（需存在并引用 `.pks-workspace.yaml`）+ `.pks-workspace.yaml` | 实例 `AGENTS.md` + 上述 3 个规则文件（4 个 Markdown） | B0 此选项只创建 `CLAUDE.md`，**不会代建 Workspace `AGENTS.md`**；若 Workspace `AGENTS.md` 不存在，`@AGENTS.md` 无法解析。`pks.py init` 不自动选择此模式，而是在 Workspace `AGENTS.md` 已有效且 `CLAUDE.md` 不存在时自动补建 `CLAUDE.md` |
| `--entry none`（manual） | 无自动入口（需用户指定） | 无自动定位文件 | 用户将 Agent 工作目录指向实例根后，同上 4 个文件 | B0 不创建 Workspace 薄入口；需手动打开实例根或按 Harness 官方方式指定实例入口，否则 Agent 无法自动发现 PKS |

**Token 成本统计口径**：

- 固定规则上下文始终只按 4 个文件统计（实例入口 + 3 个规则文件）；Workspace Root 薄入口与 `.pks-workspace.yaml` 属于**入口定位开销**，单独统计、如实计入启动读取成本，不隐藏为"不存在"，也不混入固定规则集制造"超过 4 个固定规则文件"的结论。
- Workspace 薄入口模式比直接打开实例根多读取 2 个轻量定位文件（薄入口 Markdown + 简短的 `.pks-workspace.yaml`）；若 Claude Code 实际读取 Workspace Root `CLAUDE.md` 的 `@AGENTS.md` 引用文件，还会多一个极短引用读取。这些文件不含 Core 规则正文，Token 成本相对规则正文很小但并非为零；具体实际读取数取决于 Harness 对 `AGENTS.md` / `CLAUDE.md` 的发现与引用解析行为，本手册不假定所有 Harness 一致。
- 定位文件不得复制 Core 规则正文、项目知识或用户确认事实；Agent 不应重复全文读取同一文件。若 Harness 支持项目目录或指令文件配置，请按对应 Harness 的官方方式确保实例入口可被发现（参见 §14.12）。

### 7.4 任务路由与按需检索

Agent 从 Instance 的 `.pks/local-paths.yaml` 读取共享产品目录 `product_root`。日常调用 route / bug / feature / knowledge / check 五类工具时，优先使用 `python <product_root>/pks.py runtime run <Tool ID> ...`；不要直接拼接底层脚本路径。Runtime 不提供任意脚本执行，也不会替 Agent 确认高风险操作。未纳入 Runtime 注册表的专用维护工具继续按对应规则使用独立命令。

开发者描述当前任务后，Agent 按 `retrieval/TASK-ROUTING.md` 使用 Product Runtime 的 `runtime run route` 处理非平凡任务；Runtime 将参数转交给既有 `scripts/route_task.py`，不复制路由业务逻辑：

1. **判断是否需要路由**：每个非平凡任务（修改源码、创建记录、执行验证）开始时执行一次路由；纯咨询、纯阅读且无产出的请求可跳过路由直接回答。
2. **识别 Task Type**：当前源码只支持以下 8 种（不自行扩展）：`quick-change`、`bug-incident`、`new-feature`、`continue-feature`、`refactoring`、`research-decision`、`test-verification`、`build-deploy`。
3. **选择 Primary Workflow**：一个任务只有一个 Primary Workflow（见 §7.5 表）；API Contract、Integration、Documentation 等是条件 Overlay，不是主 Task Type，也不启动重复工作流或重复记录。`runtime run route` 对应的路由器当前实际检测的 Overlay 包括 `api-contract`、`integration`、`documentation` 与 `release`。
4. **选择必要角色**：按“用户显式指定 → 目标文件/模块/错误信息证据 → `project/PROFILE.yaml` 的组件与 Capability 推断 → 置信度不足时向用户提出关键问题”的顺序判定；角色为 `frontend` / `backend` / `fullstack`（或无工程视角时 `null`）。Full-stack 必须有跨端任务证据，不因项目同时存在前后端而自动启用。
5. **生成最小检索计划（Route Result）**：输出符合 `schemas/route-result.schema.json` 的临时 Route Result（包含 Task Type、角色、Primary Workflow、Overlay、检索域、精确标识符和停止条件等）。默认只输出到 stdout，**不默认持久化**、不写入路由数据库；只有用户显式要求时才通过 `--out` 保存文件；B2 同样不持久化 Route Result。
6. **按需检索上下文**：按 `core/retrieval/RETRIEVAL-POLICY.md` 的固定次序局部读取，不默认加载全部知识、工作记录或源码：
   1. 当前请求已给出的精确 ID、路径、错误文本、符号、端点、表名等；
   2. 既有工作记录（`work/` 中按精确 ID 查 BUG、Feature、API Contract、ADR、Integration，先查 Canonical Owner）；
   3. 与任务相关的 Canonical Knowledge：按 Route Result 的检索域与关键词发现；产品仓库可访问时使用 `python <product_root>/pks.py runtime run knowledge search --instance <实例路径> --keyword <关键词>`，不可访问时按 `knowledge/domains/<domain>/` 的文件名、KNOW-ID 与 Frontmatter 有限匹配；`knowledge/candidates/` 不在默认检索范围；
   4. `project/PROFILE.yaml` 中与任务相关的仓库、组件、Capability 与命令条目；
   5. Source Repository 中的目标源码与配置（按 Profile 声明仓库路径做精确文件/符号定位，引用需给出 `repository_id` + 相对路径 + 符号/行）。

**检索触发与豁免**：`bug-incident`、`new-feature`、`continue-feature`、`refactoring`、`research-decision`，以及涉及既有约定或历史结论的 `test-verification` / `build-deploy` 需要检索知识；纯咨询且无产出的任务、源码事实已完全明确且无既有结论可复用的局部 `quick-change` 可跳过 Knowledge 检索。不得为了展示 PKS 功能而强制检索，不得默认加载所有知识、工作记录和源码。满足停止条件（证据齐备、复用明确、边界确认、达到 `stop_when`、知识检索停止）后不再扩展；只有新证据触发 `TASK-ROUTING.md` §6 动态重路由时才允许扩大检索范围。知识命中后按 `RETRIEVAL-POLICY.md` §1.2 做适用性判断（Scope / Status / Verification / Freshness / Caveats / Evidence），结论为采用、偏离或不适用；读取命中不等于激活，只有实际影响任务时才留使用证据（见 §9.6）。

### 7.5 工作流执行与实际开发

路由完成后按 Primary Workflow 执行；不同工作流不是每个任务都要同时执行，代码修改始终在 Source Repository 中由 Agent 实施。日常 Route、BUG、Feature、Knowledge 和 Checker 调用优先经过 `python <product_root>/pks.py runtime run <Tool ID> ...`；具体子命令仍由原有工作流定义：

| Primary Workflow | 对应 Task Type | 实际作用 |
|---|---|---|
| `quick-change` | `quick-change` | 范围明确的局部修改：只读必要上下文、实施最小修改、运行贴近变更的验证；不强制创建正式记录或执行完整收尾 |
| `bug-workflow` | `bug-incident` | 已确认的既有行为缺陷：正式 BUG 记录、回归证据、根因、状态门禁与知识收尾（操作见 §8.3） |
| `feature-workflow` | `new-feature` / `continue-feature` | 新增能力或用户可见行为：维护 Feature、TASKS、AC、Scope Change 与必要的 Contract / Integration（操作见 §8.4） |
| `refactoring-handoff` | `refactoring` | L2 行为保持重构及必要的跨会话 Handoff，必要时形成 ADR |
| `research` | `research-decision` | 调查事实与比较方案；只有需要长期追溯的决策才形成 ADR |
| `test-verification` | `test-verification` | 测试与验收；按真实执行区分 `Passed` / `Failed` / `Not Run` / `Blocked`，失败不自动视为 BUG |
| `build-deploy` | `build-deploy` | 构建、部署、发布与回滚门禁；生产操作必须另行取得明确授权 |

- 确定性工作流脚本负责参数校验、结构检查、状态门禁、记录读写和索引投影；Agent 负责任务理解、方案决策、代码修改与真实验证执行。
- API Contract、Integration、ADR、Handoff、Candidate 是按需创建的支持性记录，不是每次任务的必经步骤。
- 正式工作记录保存在 Project PKS Instance 的 `work/` 与 `knowledge/` 下；不将 PKS 管理文件写入业务源码仓库。具体支持性记录说明见 §8.5。

### 7.6 验证、知识处置与跨会话连续性

一次真实任务结束时的实际工作方式：

1. **执行真实验证**：Agent 修改后运行适当测试或验证命令，记录可追溯的命令、环境、实际结果与时间。静态阅读或源码推测不能替代真实运行回归；结果只使用 `Passed` / `Failed` / `Not Run` / `Blocked`，无真实执行不得记为 `Passed`。
2. **记录证据并执行门禁**：将证据写入适用的 BUG / Feature / TASKS / Integration 记录。BUG 的 `fixed`、`verified`、`closed` 与 Feature 的 `ready`、`verified`、`released`、`archived` 等状态转换必须通过对应脚本门禁，不能手工改 Frontmatter 伪造完成状态；`archived` 不等于 `verified`。
3. **更新正式记录与索引**：需要时更新 `state/ACTIVE-BUGS.md` / `state/ACTIVE-FEATURES.md` 投影（只由索引脚本维护生成区域，不手工编辑）。
4. **知识处置（条件分支）**：任务结束时判断是否产生值得跨任务复用的知识。`scripts/knowledge_closeout.py` 是**决策工具**：按可复用价值、证据、范围、Owner、重复与敏感政策等条件输出处置结论（如 `canonical_updated`、`candidate_proposed`、`no_new_reusable_knowledge` 等）与依据，**它本身不直接写入知识文件**。实际写入由 Agent 按 `agent-system/KNOWLEDGE-LIFECYCLE.md` 规则完成；Candidate 的 merge / promote / reject 由 `scripts/promote_candidate.py` 执行（Canonical 写入成功并提交后才置 `promoted`），Canonical 的 `refine / correct / deprecate / supersede / archive / refresh-review` 由 `scripts/knowledge_evolve.py` 执行，`python <product_root>/pks.py runtime run knowledge ...` 负责调用原有 Knowledge 检查、查重与关键词搜索入口。
5. **不强制制造知识**：没有新增可复用知识时明确记录无需新增，不为了知识数量创建 Candidate。检索命中或读取知识不等于 Knowledge Activation；只有知识实际影响任务决策或执行时，才按 §9.6 在既有工作记录中留下一行 `applied` / `deviated` 证据。
6. **跨会话恢复**：下一次新会话不会继承聊天历史。Agent 重新通过入口读取最小固定启动集，按任务路由和按需检索恢复相关项目事实（`project/PROFILE.yaml`）、既有 BUG / Feature 工作记录、Canonical Knowledge 与验证证据，再在 Source Repository 中继续工作。持久化载体是 Project PKS Instance 中的 Markdown / YAML 记录及其 Git 历史，而不是聊天会话。

### 7.7 端到端流程图

```mermaid
flowchart TD
    subgraph INIT["一次性项目接入"]
        A["python pks.py init"]
        B["Git 远端验证、Clone 与安全放置"]
        C["B0：创建独立 Project PKS Instance"]
        D["B1：有限只读发现，生成最小 Project Profile"]
        E["validate_instance.py 与 pks_check.py all 最终校验"]
        A --> B --> C --> D --> E
    end

    E --> F["首个真实任务（可选单独运行 B2）"]

    subgraph FIRST["首次任务发现（独立脚本 B2）"]
        F --> G["b2_first_task.py 调用统一 Router"]
        G --> H["有限发现 Knowledge Domain、记录 ID 与目标路径"]
        H --> I["bootstrap-state 记录 first_task_discovery 里程碑"]
    end

    I --> J["进入日常开发"]

    subgraph DAILY["日常非平凡开发任务"]
        J --> K["Agent 启动：直接打开实例根，或经 Workspace 薄入口与 .pks-workspace.yaml 定位（入口定位开销）"]
        K --> L["读取固定规则上下文（不超过 4 个文件）：实例入口 AGENTS.md、CORE-RULES、CONTEXT-POLICY、TASK-ROUTING"]
        L --> M["开发者描述当前任务"]
        M --> N{"是否需要任务路由？"}
        N -->|"否：纯咨询或纯阅读"| O["直接回答"]
        N -->|"是"| P["Runtime run route（调用 route_task.py）识别 Task Type、Role 与 Primary Workflow"]
        P --> Q["生成临时 Route Result（默认不持久化）"]
        Q --> R["按需检索：请求信息、工作记录、Canonical Knowledge、Profile、源码"]
        R --> S{"Primary Workflow"}
        S --> T["quick-change"]
        S --> U["bug-workflow"]
        S --> V["feature-workflow"]
        S --> W["refactoring-handoff / research / test-verification / build-deploy"]
        T --> X["Agent 在 Source Repository 执行任务与真实验证"]
        U --> X
        V --> X
        W --> X
        X --> Y["记录验证证据并执行适用门禁"]
        Y --> Z["更新适用的正式工作记录与索引"]
        Z --> AA{"是否有满足条件的可复用知识？"}
        AA -->|"是"| AB["按 Knowledge Closeout 结论更新 Canonical 或创建 Candidate"]
        AA -->|"否"| AC["不新增不必要的知识记录"]
    end

    AB --> AD["Project PKS Instance 保存项目事实、记录与知识"]
    AC --> AD
    AD --> AE["下一次会话按需恢复相关上下文"]
    AE --> K
```

流程说明：

- 初始化与日常任务分离；`python pks.py init` 不调用 B2，也不随每次任务执行 B0 / B1 / B2。
- B2 只是首个真实任务的可选发现步骤；后续每个非平凡任务仍按 `TASK-ROUTING.md` 路由。
- Route Result 默认是临时对象；只有用户显式要求时才用 `--out` 保存。
- 知识处置是条件分支：`knowledge_closeout.py` 只给结论，不自动写知识；只有有可复用价值时才按规则更新 Canonical 或创建 Candidate。
- API Contract、Integration、ADR、Handoff、Candidate 等按实际需要创建或更新，不是每次任务都必经。
- Agent、Router 与工作流脚本都不是常驻后台服务。

---

## 8. 日常使用方式：开发者如何与 Agent 配合

### 8.1 每个新会话开始时

1. 在 Agent 工作区打开包含 Project PKS Instance 的 Workspace，或按 Harness 要求指定实例根。
2. 确认 Agent 能发现实例根的 `AGENTS.md` / `CLAUDE.md`。
3. 用自然语言说明当前任务目标、已知现象和相关线索。
4. Agent 应读取固定启动集，执行任务路由，然后按需检索。

不需要开发者每次手工把整个 `PROFILE.yaml`、所有 BUG、所有知识文件贴给 Agent。

固定规则上下文（Fixed Core Context）最多包含 **4 个文件**：实例入口 `AGENTS.md`、`CORE-RULES.md`、`CONTEXT-POLICY.md`、`TASK-ROUTING.md`。Workspace Root 薄入口与 `.pks-workspace.yaml` 属于入口定位开销，不计入这 4 个文件，但实际读取有少量 Token 成本；Role Profile、项目档案、工作记录和知识内容属于按需加载上下文，由路由决定是否读取。各启动模式的实际加载链与 Token 统计口径见 §7.3。

### 8.2 简单修改

例如：

> 将用户详情页标题改成“账户详情”，仅调整页面文案。修改后运行相关前端检查。

Agent 应识别为 `quick-change`。例如标题、文案、提示语、标签等局部文字调整，即使使用“改成 / 改为”的自然表达，也应识别为轻量修改。轻量路径只需：

1. 定位目标文件及直接相关依赖，不做全量源码、Profile、工作记录或知识库扫描；
2. 只在请求明确涉及历史任务 / 既有约定，或代码证据确有需要时检索历史记录与 Knowledge；
3. 实施最小范围修改，不创建 Feature、BUG、Handoff、ADR、Integration、Candidate 或额外说明文档；
4. 运行最贴近变更的必要验证；只有影响范围或风险证据要求时才扩大验证；
5. 简要报告改动和真实验证结果。没有可复用知识时，不执行 Knowledge Closeout、全量 Checker、索引重建等完整收尾。

发现业务行为、API / Schema / 数据结构、安全权限或跨仓库边界变化，或确认属于既有行为缺陷时，必须升级到对应完整工作流。Route Result 的 `recheck_triggers` 非空时，先复核并升级，不得直接进入轻量收尾。详细边界见实例 `retrieval/TASK-ROUTING.md` §2.2。

### 8.3 BUG 处理

适用于：已有行为与预期行为不一致、已有契约或规格未被实现、可确认的缺陷。

不适用于：尚未确认的疑点、新需求、纯文档修改、内部重构。

典型过程：

1. `intake` 判定是否确实为既有行为缺陷；
2. 创建 BUG 正式记录；
3. 复现、记录影响范围和证据；
4. 登记一个或多个根因（confirmed / inferred / pending）；
5. 形成调查/修复计划，按状态机推进；
6. 修复后登记真实运行回归证据；
7. 满足复核与知识/契约处置门禁后推进 `verified`；
8. 未决 follow-up 处理后才能 `closed`；
9. 重建活动索引并运行完整检查。

**常用命令：**

```powershell
# 1. 分流：确认是既有行为缺陷时
python "$ProductRoot\pks.py" runtime run bug intake `
  --request "用户列表在翻页后筛选条件丢失" `
  --confirmed-deviation

# 2. 创建 BUG（示例值需替换为真实信息）
python "$ProductRoot\pks.py" runtime run bug create `
  --instance "$Instance" `
  --title "分页后筛选条件丢失" `
  --slug "filter-lost-after-pagination" `
  --severity P2 `
  --expected "翻页后保留筛选条件" `
  --actual "翻页后筛选条件被清空" `
  --impact "影响用户列表筛选体验" `
  --repro "设置筛选条件并切换到第二页" `
  --reporter "开发者" `
  --owner "后端负责人" `
  --confirmed-deviation

# 3. 分诊：补充可靠证据、Owner 和下一步
python "$ProductRoot\pks.py" runtime run bug transition `
  --instance "$Instance" --bug-id "BUG-MYPROJECT-001" `
  --to triaged --evidence-note "复现步骤和响应参数已核对" `
  --owner "后端负责人" --next-action "追踪分页参数处理链路"
```

上例中的 `BUG-MYPROJECT-001` 仅为演示 ID。实际创建后必须使用脚本返回的 ID 和路径。

**BUG 核心状态路径：**

`reported → triaged → in_fix → fixed → verified → closed`

特殊状态包括 `reopened`、`wont_fix`、`duplicate`。状态跳转必须经过脚本门禁，不能手工改 Frontmatter 伪造完成状态。

重要门禁：

- `fixed` 至少需要一个 `confirmed` 根因和真实运行回归 `Passed`；仅静态阅读不能证明修复。
- P0/P1 的 `verified` 需要非提交者复核；单人模式需要符合冷却期的等价自查。
- `verified` 需要知识处置；关联 API Contract 时还需要契约处置。
- `closed` 需要未决 follow-up 已转出或被正式接受。
- `risk_overlay: L4` 只表示额外风险，不授权生产操作。

其他 BUG 子命令包括：

- `evidence`：记录回归证据；
- `root-cause`：追加根因；
- `closeout`：做知识收尾决策；
- `index`：更新 `state/ACTIVE-BUGS.md`；
- `integrity`：检查引用、ID 与敏感信息。

运行 `python "$ProductRoot\pks.py" runtime run bug <子命令> --help` 查看完整参数。

### 8.4 Feature 开发

适用于新增能力、新的用户可见行为、扩展业务场景等。已存在功能的缺陷应走 BUG；不改变用户行为的内部重构通常走 L2/Handoff，而不是创建 Feature。

典型过程：

1. `intake` 分流；
2. 创建 Feature；
3. Discovery 明确需求、业务规则和开放问题；
4. Design 确认设计、验收标准和共享 Contract；
5. Planning 拆任务，明确依赖、Owner、完成和验证方式；
6. Ready Gate 通过后进入开发；
7. 跨组件场景按需要先确认 Contract，再并行实施；
8. 真实 Integration（如适用）；
9. 强制 AC 全部 `Passed` 后才能 `verified`；
10. 按发布和关闭门禁进入 `released` / `archived`。

**创建 Feature 示例：**

```powershell
python "$ProductRoot\pks.py" runtime run feature create `
  --instance "$Instance" `
  --title "用户列表增加批量导出" `
  --slug "user-list-batch-export" `
  --owner "产品开发负责人" `
  --path single
```

跨组件项目可按实际情况选择 `--path cross-component`；Monorepo 使用 `--path monorepo`。不要仅因为项目同时有前端和后端就把每个 Feature 都定义成跨端。

创建后脚本会返回 `FEAT-...` 和目录路径。每个 Feature 目录必须有：

- `FEATURE.md`：需求、范围、业务规则、风险、验收标准的唯一权威来源；
- `TASKS.md`：任务和依赖的唯一机器数据源。

**添加任务示例：**

```powershell
python "$ProductRoot\pks.py" runtime run feature task-add `
  --instance "$Instance" `
  --feature-id "FEAT-MYPROJECT-001" `
  --task-id "TASK-01" `
  --title "实现后端导出接口" `
  --workstream backend `
  --owner "后端开发者" `
  --scope "导出接口与权限检查" `
  --done-when "接口返回符合 Contract 的文件流" `
  --verify-method "执行相关接口测试并记录实际结果" `
  --repo backend
```

任务更新示例：

```powershell
python "$ProductRoot\pks.py" runtime run feature task-update `
  --instance "$Instance" `
  --feature-id "FEAT-MYPROJECT-001" `
  --task-id "TASK-01" `
  --status done `
  --result Passed `
  --evidence "测试报告路径或命令输出位置"
```

`done` 必须同时有真实验证结果 `Passed` 和可追溯证据；`Not Run`、`Blocked`、`Skipped` 均不能当成通过。

**Feature 生命周期：**

`draft → discovery → designed → ready → in_development → (integrating) → acceptance_testing → verified → released → archived`

也允许在规则规定的条件下回退或进入 `cancelled`。`archived` 不等于 `verified`；历史 Feature 可以归档但仍保留 `verification: pending`。

常用其他命令：

- `ac-set`：记录验收项结果；
- `contract`：记录 Feature 关联的共享 API Contract 是 `confirmed` 还是 `pending`。它更新的是 `FEATURE.md` 内的 `## API 接口约定`（历史英文 `## API contracts`）表格以及 Frontmatter 的 `api_ids`，目标行不存在时在该表格追加新声明；**不会自动创建 `work/api-contracts/` 下的独立 API Contract 文件**（见 §8.5 说明）；
- `integration`：记录真实跨组件联调；`--static` 只表示静态核对，不能标成真实 Passed；
- `advance`：推进生命周期并执行门禁；
- `scope-change`：范围变化时提升规格版本并重新确认；
- `closeout`：知识收尾；
- `index`：更新活动 Feature 投影；
- `check`：检查 Schema、依赖环、状态和索引一致性。

运行 `python "$ProductRoot\pks.py" runtime run feature <子命令> --help` 查看完整参数。

### 8.5 API Contract、ADR、Integration 与 Handoff

这些是按需创建的支持性记录，不是每个任务都要创建：

- **API Contract：** 前后端或多个组件之间需要明确请求/响应、错误语义、兼容性和责任边界时创建。独立 API Contract 文件（`work/api-contracts/`）保存完整的接口行为约定；Feature 的 `## API 接口约定`（历史英文 `## API contracts`）表格只记录该 Feature 关联的 Contract 与确认状态并同步 Frontmatter `api_ids`。两者有关联，但职责不同；`feature_workflow.py contract` 子命令只更新 Feature 内的关联表格，不负责自动创建独立 Contract 文件。
- **ADR：** 存在需要长期追溯的架构/技术决策时创建；一般讨论不自动成为 ADR。
- **Integration：** 需要跨组件真实运行验证时记录命令、环境、预期、实际结果和证据。
- **Handoff：** 独立任务中断、L2 重构续接或需要显式交接时使用；BUG 和 Feature 本身已具有状态与上下文，不要无意义复制一份完整 Handoff。

---

## 9. Knowledge Lifecycle：如何沉淀和维护知识

### 9.1 三种基本处置结果

任务结束时只需判断：

1. **直接更新 Canonical Knowledge：** 已有唯一知识 Owner，事实和证据充分、范围明确，不引入新政策时优先直接更新。
2. **创建 Candidate：** 主张清楚、跨任务可复用、暂时不能进入正式知识、并且不是重复记录；四项条件必须同时成立。
3. **无需新增知识：** 没有值得跨任务复用的内容时，明确记录 `not needed` 即可。

Candidate 不是正式知识，默认不进入 Agent 启动集。它只有 `proposed`、`promoted`、`rejected` 三态；审批是授权事件，不是新的状态。

### 9.2 Canonical Knowledge 与 Candidate 存放位置

- 正式知识：`knowledge/domains/<domain-id>/<KNOW-ID>-<slug>.md`
- 候选知识：`knowledge/candidates/<KC-ID>-<slug>.md`
- 索引：`knowledge/INDEX.md`

正式知识必须明确 Owner、适用范围、证据、验证状态和复审信息。`verified` 不能只凭 Agent 自述。

### 9.3 常用检查命令

```powershell
# 检查正式知识
python "$ProductRoot\pks.py" runtime run knowledge canonical --instance "$Instance"

# 检查候选知识
python "$ProductRoot\pks.py" runtime run knowledge candidates --instance "$Instance"

# 查重
python "$ProductRoot\pks.py" runtime run knowledge duplicates --instance "$Instance"

# 按关键词查找知识
python "$ProductRoot\pks.py" runtime run knowledge search --instance "$Instance" --keyword "分页"
```

需要确认来源锚点对应的源码是否发生变化时：

```powershell
python "$ProductRoot\pks.py" runtime run knowledge canonical --instance "$Instance" --check-anchor
```

### 9.4 Candidate 处置

Candidate 在证据完整、适用范围清楚并取得必要授权后，可以：

- `merge`：合并到已有 Canonical Knowledge；
- `promote`：晋升为新的 Canonical Knowledge；
- `reject`：拒绝并保留拒绝理由。

工具会校验敏感类型、来源冲突和必要授权。只有 Canonical 写入成功后 Candidate 才变成 `promoted`。不要直接手工改 Candidate 状态。

示例（仅展示命令形状，ID 和目标需替换为真实记录）：

```powershell
python scripts/promote_candidate.py `
  --instance "$Instance" `
  --candidate "KC-MYPROJECT-001-observed-pattern.md" `
  --action merge `
  --target "KNOW-MYPROJECT-001"
```

对于新知识的 `promote`，还需提供 `--domain`、`--slug`、`--title`、`--kind`。敏感业务规则、安全、数据、部署或契约知识需要明确 `--authorized`，不能以脚本参数替代真实授权过程。

### 9.5 Canonical Knowledge 演进

支持以下操作：

- `refine`：补充或细化；
- `correct`：纠正事实；
- `deprecate`：标记不再推荐使用；
- `supersede`：由新知识替代；
- `archive`：归档；
- `refresh-review`：完成复审并更新复审证据。

示例：

```powershell
python scripts/knowledge_evolve.py `
  --instance "$Instance" `
  --id "KNOW-MYPROJECT-001" `
  --action refresh-review `
  --evidence "已重新核查源码、测试和当前版本行为"
```

不要为了“知识数量增长”而创建 Candidate；知识治理要减少重复调查，而不是增加维护任务。

### 9.6 知识使用与证据

知识被检索命中后，Agent 依据 `retrieval/RETRIEVAL-POLICY.md` §1.2 判断适用性（Scope / Status / Verification / Freshness / Caveats / Evidence 六项）——“知识本身可信”与“知识适用于当前任务”是两个独立判断，`verified` 不等于无条件适用。

只有知识实际影响任务的决策或执行时，才在既有工作记录中留**一行**使用证据（`applied` / `deviated` + KNOW-ID + 一句影响说明或偏离理由）：BUG 写入 `## 知识更新`（历史英文 `## Knowledge update`），Feature 写入 `## 证据与知识关联`（历史英文 `## Evidence and knowledge links`），Handoff 写入 `## 关联记录`（历史英文 `## Related`）表格。检索命中与读取不要求记录；偏离不自动修改知识，确需修订走 §9.5 的演进操作。使用证据不改变 Canonical 的验证状态。

---

## 10. 检查、索引与日常维护

### 10.1 产品自身检查

在 PKS Product Repository 根目录执行：

```powershell
python "$ProductRoot\pks.py" runtime run check product
```

### 10.2 Project PKS Instance 全量检查

```powershell
python "$ProductRoot\pks.py" runtime run check all --instance "$Instance"
```

快速模式：

```powershell
python "$ProductRoot\pks.py" runtime run check all --instance "$Instance" --fast
```

`--fast` 会跳过部分较重检查，并明确标记 `Skipped`；它不是完整验收，不可将快速检查结果描述为全部 Passed。

只检查特定项目：

```powershell
python "$ProductRoot\pks.py" runtime run check all `
  --instance "$Instance" `
  --only config,profile,bootstrap,bugs,features,tasks,acceptance,knowledge,candidates,integration,links,ids,index
```

注意：实际可选项以 `python "$ProductRoot\pks.py" runtime run check --help` 显示为准。

### 10.3 专项检查

可使用以下命令：

```powershell
python "$ProductRoot\pks.py" runtime run check config --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check profile --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check bootstrap --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check bugs --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check features --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check tasks --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check acceptance --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check knowledge --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check candidates --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check integration --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check links --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check ids --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check secrets --instance "$Instance"
python "$ProductRoot\pks.py" runtime run check index --instance "$Instance"
```

### 10.4 索引更新

BUG 和 Feature 工作流的写入命令通常会同步更新索引。需要人工重新构建时：

```powershell
python "$ProductRoot\pks.py" runtime run bug index --instance "$Instance"
python "$ProductRoot\pks.py" runtime run feature index --instance "$Instance"
```

`state/ACTIVE-BUGS.md` 和 `state/ACTIVE-FEATURES.md` 是生成投影。只能由索引脚本更新生成区域，用户维护区域按标记保留。

### 10.5 如何阅读检查结果

统一检查结果包含：

- `Passed`：该项实际检查通过；
- `Failed`：发现可复现的结构或规则问题；
- `Skipped`：按规则未执行或不适用；
- `Blocked`：缺少前置条件，无法完成检查。

**Skipped 不等于 Passed，Blocked 也不能算成功。**

`pks_check.py` 在没有 `Failed` 和 `Blocked` 时返回成功退出码，但报告中仍可能包含 Skipped。必须同时阅读数量汇总和具体检查项。

示例实例当前只演示 B0 完成、B1 未完成，所以对该示例执行全部检查时，部分依赖 B1、BUG、Feature、Integration 的项目出现 `Skipped` 是预期行为，不代表所有新实例都已经完成初始化。

---

## 11. Agent、模型与语言使用建议

### 11.1 语言规范

- 面向开发者的文档、项目事实、工作记录、知识正文：简体中文优先。
- 面向 Agent 的规则和工作流：简体中文优先，明确描述触发条件、输入、动作、分支、输出和停止条件。
- JSON/YAML 字段名、ID、状态枚举、Task Type、Role ID、文件路径、命令：保持英文。
- 不维护同一事实的中英文双份权威文件；必要时可以在中文正文中保留英文技术术语。

### 11.2 DeepSeek、GLM 与其他模型

PKS Core 规则不按模型复制多套。更换模型或 Harness 时，应先运行固定路由用例和核心工作流测试，再记录实际验证的组合。

模型供应商余额、限流、模型下线、Harness 版本或工具调用链路失败，应标记为 `Blocked` / 环境限制；不得把环境问题说成产品已通过，也不得未经复测就认定产品规则不兼容。

当前已验证组合和限制见 `docs/AGENT-HARNESS-COMPATIBILITY.md`。未列入矩阵的 Agent / 模型组合均视为未验证。

### 11.3 给 Agent 的任务描述

为提高路由准确性，任务描述尽量包括：

- 要达到的结果；
- 已观察到的现象（若为 BUG）；
- 预期与实际行为；
- 相关页面、接口、类、方法、错误信息或记录 ID；
- 影响组件或仓库（已知时）；
- 验收方式或验证要求（已知时）。

不确定的事实明确说“未知/待确认”，不要引导 Agent 猜测。

---

## 12. 安全、隐私与授权

1. 不把 `.env`、私钥、Token、Cookie、密码、个人敏感信息或未脱敏生产数据写入 PKS。
2. B1 只记录敏感文件/配置引用是否存在，不读取凭据内容；开发者也不要要求 Agent 为了初始化而读取凭据。
3. 生产数据变更、生产部署、不可逆操作、外部系统写入必须取得明确授权。
4. `risk_overlay: L4` 只是风险标记，不代表已经获得执行许可。
5. 在 PKS Instance 中记录证据时，使用脱敏后的路径、命令和结果；不要粘贴完整生产数据。
6. Git 提交前检查暂存区、历史和 diff，防止凭据进入仓库。
7. 如果怀疑密钥泄露，先吊销/轮换凭据，再处理仓库历史；仅删除当前文件并不足够。
8. License 尚未决定前，不要把当前开发版作为已获开源授权的产品公开再分发。

---

## 13. 产品升级与项目实例维护

PKS 使用共享 Product Runtime 提供产品脚本，并通过 **Instance Upgrade（受控升级）** 更新已有 Instance 中的 PKS 受管规则和模板。升级不重新初始化 Instance，也不覆盖整个实例。

### 13.1 升级前先预检

从当前 PKS 产品源码库执行：

```powershell
python pks.py instance upgrade --instance <Instance Path>
```

该命令默认只读，不修改 Instance。它会检查：

1. 当前 Instance 的产品版本、Config Schema 与升级协议是否处于兼容范围；
2. 上次安装基线和当前产品受管文件的 SHA-256 是否一致；
3. 哪些受管文件可安全更新、需要新增、已被人工修改或缺少历史基线；
4. 当前产品是否已移除旧受管文件（只报告，不自动删除）；
5. 本机 Product Runtime 路径是否需要更新。

默认只显示升级摘要和需要关注的文件。需要查看完整清单或差异时，按需使用：

```powershell
# 查看完整文件处理清单
python pks.py instance upgrade --instance <Instance Path> --details

# 查看全部受影响文件差异
python pks.py instance upgrade --instance <Instance Path> --show-diff

# 只查看指定文件差异
python pks.py instance upgrade --instance <Instance Path> --diff-file "agent-system/CORE-RULES.md"
```

不要跳过兼容性阻断，也不要把“文件存在”误认为“文件可以安全覆盖”。

### 13.2 确认后执行升级

检查预检结果后，明确授权才执行：

```powershell
python pks.py instance upgrade --instance <Instance Path> --yes
```

有可信安装基线且 Instance 文件未被人工修改的受管文件，才会自动更新。缺少基线或文件内容偏离安装基线时，默认保留 Instance 现有文件，并将其记录为本地保留状态。

确认要用产品版本替换某个本地文件时，必须逐文件明确接受，路径相对于 Instance 根目录：

```powershell
python pks.py instance upgrade --instance <Instance Path> --yes --accept-managed "agent-system/CORE-RULES.md"
```

可重复提供 `--accept-managed`，但只应接受已经检查过差异的文件。旧 Instance 没有安装基线时，第一次升级不会猜测历史文件是否被修改：现有文件默认全部保留，缺失的受管文件可以安全新增。

对于此前被保留为本地版本的 `agent-system/CORE-RULES.md`，先审查旧文件与当前产品规则的差异：只把项目专属约束、项目事实和本地偏好迁入 `agent-system/CORE-RULES.local.md`，不要把整份旧产品规则重复复制到本地扩展。确认本地扩展已纳入 Instance Git 并由入口加载后，再逐文件显式接受产品规则更新：

```powershell
python pks.py instance upgrade --instance <Instance Path> --yes --accept-managed "agent-system/CORE-RULES.md"
```

若无法确认旧文件的可信基线，或差异中存在无法判断归属的规则，先保留原文件并人工核对；不得自动删除或覆盖。

### 13.3 备份、回滚与数据保护

- B0 初始化新 Instance 时会创建 `.pks/managed-files.lock.yaml`，记录受管文件的安装哈希、产品版本、内容修订号和升级协议；它不保存绝对路径或项目知识，并应随 Instance Git 管理。
- 升级前会在系统临时目录创建备份，并在结果中显示备份位置。
- 升级后会复核受管文件哈希、Config 产品版本和安装锁；写入或复核失败时自动回滚本次修改。
- 只更新产品 Manifest 声明的 Instance Managed 文件，并仅更新 `.pks/config.yaml` 中的 `pks.product_version`。Repository 配置、Workspace 路径和其他 Config 字段不会被重建。
- 不覆盖 `project/PROFILE.yaml`、BUG、Feature、Task、Knowledge、Skill、业务源码或其他项目自有内容。
- 新版本移除的旧 Managed 文件只报告，不自动删除；Generated 数据不通过文件覆盖升级。

如果产品版本低于当前版本声明的最低支持版本、升级协议不兼容、Config Schema 校验失败或 Instance Git/路径边界不安全，升级会阻断。此时应先处理报告的问题或使用专门的迁移版本，不得手动绕过保护继续覆盖。

### 13.4 三类文件升级规则

| 类型 | 示例 | 升级动作 |
|---|---|---|
| Managed | `agent-system/`、`retrieval/`、`roles/`、实例入口 | 根据安装基线判断；无冲突自动更新，有本地差异先保留并由用户逐文件确认 |
| User-owned | `PROFILE.yaml`、BUG、Feature、Knowledge、`agent-system/CORE-RULES.local.md`、`.pks/config.yaml` 中的项目配置 | 永不整体覆盖或删除；只更新受控的产品版本字段 |
| Generated | `state/ACTIVE-*.md` 的生成区域 | 不复制覆盖；由对应生成器重建，保留用户维护区域 |

不要将整个新版 `templates/instance/` 直接复制覆盖已有实例。升级应始终从当前 Product Runtime 执行 `instance upgrade`，而不是重新运行初始化来替代升级。

## 14. 常见问题与故障处理

### 14.1 B0 提示目标目录非空

B0 不会清空或覆盖已有目录。检查目标目录是否已经含其他文件，选择一个空目录或正确的实例目录名。不要手工删除后重试，除非已确认备份且目录确实不含用户资料。

### 14.2 B0 提示 Source Repository 位于 Instance 内部

说明实例目录放进了业务源码仓库，违反隔离规则。把实例放到源码仓库外的 Workspace Root 同级位置，再重新执行 B0。

### 14.3 B0 因 Git 未授权而暂停

B0 需要 Project PKS Instance 自己的 Git 边界。用户确认后重新执行并添加 `--git`，或手动在实例目录初始化 Git 后再运行验证。该操作不应修改源码仓库 Git。

### 14.4 B1 生成了大量 `unknown` / `pending`

这通常不是失败。B1 只建立有证据的最小档案。业务规则、模块职责、接口含义和复杂架构关系应在真实任务需要时再确认，不应为了消除 unknown 而推测或全量扫描。

### 14.5 B2 提示 B1 未完成

先检查 `.pks/bootstrap-state.yaml` 和 `project/PROFILE.yaml`，修复 B1 未完成的原因。B2 依赖最小项目档案，不能跳过。

### 14.6 Router 选择的角色不符合预期

提供明确任务目标、目标文件/组件、仓库和证据；必要时通过 CLI 的 `--explicit-role` 明确指定。若新证据改变任务范围，允许局部重路由。不要仅因项目同时包含前后端就强制 Full-stack。

### 14.7 BUG 无法推进到 `fixed`

检查是否已有 `confirmed` 根因，以及是否登记了真实运行回归 `Passed`。静态代码阅读、静态分析或“代码看起来修好了”不能替代运行验证。

### 14.8 Feature 无法进入 `ready`

检查验收标准是否与需求方确认、Task 是否包含必要字段、依赖是否有环、共享 Contract 是否确认。缺少条件时修复记录，不要绕过门禁。

### 14.9 Feature 无法进入 `verified`

检查强制 AC 是否全部真实 `Passed`，适用的 Integration 最新结果是否 `Passed`，是否存在未关闭 P0/P1 BUG，Contract/数据/知识处置是否完成。不可把 `archived` 当作 `verified`。

### 14.10 Checker 有 Skipped

阅读每条 Skipped 的原因。示例实例 B1 尚未完成时，Profile 后续任务出现 Skipped 是预期的。若是真实使用中的实例，应补齐对应前置条件或说明为何不适用，而不是将 Skipped 改成 Passed。

### 14.11 脚本报缺少 PyYAML 或 jsonschema

使用与运行脚本相同的 Python 解释器安装依赖：

```powershell
py -3.11 -m pip install PyYAML jsonschema
```

多个 Python 版本并存时，确认 `python` 与 `pip` 指向同一环境。

### 14.12 Agent 不读取 PKS 入口

确认 Agent 的工作目录覆盖实例根，确认 Harness 支持并发现 `AGENTS.md` / `CLAUDE.md`。若初始化时选择了 `--entry none`，B0 不会创建 Workspace Root 薄入口：需将 Agent 工作目录直接指向实例根，或按对应 Harness 的官方方式指定实例入口。必要时按官方方式指定项目目录或指令文件；不要因此把全部规则复制进提示词、污染源码仓库，也不要在 `.pks-workspace.yaml` 中写入规则正文。入口定位开销与固定规则上下文的区分见 §7.3。

### 14.13 为什么默认 Workspace 是当前终端目录？

这是 PKS 当前的默认路径规则：Workspace 默认为启动 `python pks.py init` 时的当前终端工作目录。这样可以用 `cd` 到目标目录后直接回车完成配置。如果希望使用其他目录，在向导的"工作区路径"一步输入自定义绝对路径，或在参数模式使用 `--workspace`；相对路径按当前终端工作目录解析。

### 14.14 为什么当前终端目录无法通过初始化？

当前目录可能已经存在其他文件或项目。PKS 为避免覆盖用户数据，不会自动接管非空目录：不覆盖、不清理、不删除已有文件。解决办法是输入一个符合安全规则的空目录（或在参数模式显式提供 `--workspace` 指向空目录）。如果该目录中已有本工具的初始化状态（`.pks-init/state.json`），请使用 `--resume` 恢复。

### 14.15 为什么 PKS Instance 默认在 Workspace 下？

默认采用 `Workspace/project-pks`，目的是让项目代码仓库和项目知识实例在同一工作区中形成清晰的平级目录结构（见 6.0 节的正常布局示例）。修改 Workspace 后，默认 Instance 路径随之重新计算。

### 14.16 可以把 PKS Instance 放在其他盘符吗？

可以。向导的"PKS 实例目录"一步输入独立绝对路径，或参数模式使用 `--instance-path`。通用示例：

```text
E:\PKSData\MyProject
```

该目录不能与 Workspace 相等、不能是 Workspace 的祖先目录，且不得已存在（PKS 不覆盖已有实例）。

### 14.17 为什么 backend 与 project-pks 不能重叠？

两者承担不同职责：`backend/` 是业务源码仓库（保持原有 Git），`project-pks/` 是项目知识与工程记录仓库（独立 Git 边界）。保持独立目录可以避免仓库 Clone、放置等操作影响 PKS 知识数据。`MyWorkspace/` 下三者平级（`backend/`、`frontend/`、`project-pks/`）是预期的正常布局；发生真正的路径重叠或嵌套冲突时，PKS 会阻断初始化。

---

## 15. 命令速查表

以下命令从 PKS Product Repository 根目录执行；`$Instance` 指 Project PKS Instance 根路径。

| 目的 | 命令 |
|---|---|
| 产品检查 | `python "$ProductRoot\pks.py" runtime run check product` |
| 实例全量检查 | `python "$ProductRoot\pks.py" runtime run check all --instance "$Instance"` |
| 实例快速检查 | `python "$ProductRoot\pks.py" runtime run check all --instance "$Instance" --fast` |
| B0 安装 | `python scripts/b0_install.py --help` 查看完整参数 |
| B1 Profile | `python scripts/b1_profile.py --instance "$Instance"` |
| B2 首任务发现 | `python scripts/b2_first_task.py --instance "$Instance" --request "任务说明"` |
| 单独预览路由 | `python "$ProductRoot\pks.py" runtime run route --instance "$Instance" --request "任务说明"` |
| BUG 工作流 | `python "$ProductRoot\pks.py" runtime run bug --help` |
| Feature 工作流 | `python "$ProductRoot\pks.py" runtime run feature --help` |
| Knowledge 检查 | `python "$ProductRoot\pks.py" runtime run knowledge --help` |
| Candidate 处置 | `python scripts/promote_candidate.py --help` |
| Knowledge 演进 | `python scripts/knowledge_evolve.py --help` |
| ID 生成辅助 | `python scripts/next_id.py --instance "$Instance" --type bug --slug "short-title"` |

任何写入操作前，建议先通过对应命令的 `--help` 确认参数，并检查实例 Git 状态。

---

## 16. 产品状态与已验证范围

当前产品状态为 `0.1.0`，属于预发行开发版本。当前已具备并经静态/真实项目检查的核心能力包括：

- 独立 Project PKS Instance 创建及 Git 边界；
- B0 / B1 渐进初始化与独立的 B2 首任务发现；
- Project Profile Schema 和有限只读发现；
- 任务路由和三种角色 Profile；
- Knowledge Candidate / Validation / Promotion / Evolution 工具链；
- BUG 工作流、证据与状态门禁；
- Feature 工作流、TASKS、Contract、Integration 和验收门禁；
- 索引生成和离线统一 Checker。

模型 / Harness 兼容性尚未全面验证：GLM 测试受供应商端点资源限制阻断，部分扩展探针和同 Harness A/B 未完成，部分角色的真实代码任务覆盖也不完整。具体情况见 `docs/AGENT-HARNESS-COMPATIBILITY.md`。

模型版本、Harness 版本和供应商服务状态可能变化。未列入兼容矩阵的组合视为未验证，不代表不兼容，也不代表已兼容。

当前版本采用 Apache License 2.0，许可证正文见产品仓库根目录 `LICENSE`。本版本仍属于预发行阶段，Agent / 模型兼容性不应超出[实测记录](AGENT-HARNESS-COMPATIBILITY.md)所覆盖的范围。

---

## 17. 延伸阅读

- `README.md`：产品概览和快速入口；
- `MANAGED-FILES.md`：产品源文件与实例受管文件映射；
- `core/agent-system/CORE-RULES.md`：实例级核心执行边界；
- `core/agent-system/CONTEXT-POLICY.md`：固定启动集和按需加载规则；
- `core/retrieval/TASK-ROUTING.md`：任务与角色路由；
- `core/retrieval/RETRIEVAL-POLICY.md`：检索顺序与停止规则；
- `docs/AGENT-HARNESS-COMPATIBILITY.md`：真实 Agent / 模型兼容性记录；
- `docs/LICENSE-NOTE.md`：许可证决策状态；
- `scripts/README.md`：脚本职责和运行约束；
- `product-manifest.json`：正式产品发行资产清单。
