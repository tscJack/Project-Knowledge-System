# PKS CLI 参考（pks.py — 简体中文）

本文件是所有面向用户的 pks.py 命令名称、参数、别名、默认值、参数转发、退出码和命令示例的唯一权威来源。正文简体中文；参数、状态枚举、路径与命令保持英文。使用手册解释任务场景，首次使用指南只覆盖首次接入，不重复维护命令参数。

## 执行位置与路径默认值

- `pks.py` 可以通过绝对路径从任意目录调用。
- `pks.py init` 未指定 `--workspace` 时，Workspace 默认取**启动命令时的当前终端目录**。
- 推荐在准备作为 Workspace 的空目录中运行，或显式指定 `--workspace`。不要在 PKS 产品仓库根目录运行不带 `--workspace` 的初始化，否则产品仓库会被当作 Workspace 并触发安全阻断。
- `doctor` 是只读环境检查；`repo` 子命令需要显式提供 `--workspace`。

## 1. 命令总览

| 命令 | 用途 |
|---|---|
| `python /path/to/Project-Knowledge-System/pks.py init` | 交互式初始化：验证远端仓库 → 准备项目代码 → 创建项目知识环境 → 整理项目基础信息 → 最终校验 |
| `python /path/to/Project-Knowledge-System/pks.py repo ...` | Repository 生命周期管理：list / inspect / remove / move / restore / reconcile |
| `python /path/to/Project-Knowledge-System/pks.py doctor` | 检查 Python 3.11+、Git、PyYAML / jsonschema 与产品必要文件（只读，不安装） |
| `python /path/to/Project-Knowledge-System/pks.py safety delete-check ...` | 删除操作只读安全预检；仅评估路径与影响，不执行删除 |
| `python /path/to/Project-Knowledge-System/pks.py init --local-repo ID=PATH ...` | 在统一 init 流程中原地关联已有本地 Git 仓库；不 克隆、不移动源码 |

`pks.py init` 是唯一公开的初始化入口，负责准备项目代码、创建项目知识环境、整理项目基础信息并完成检查。底层实现工具仅供维护者诊断，不是普通使用者需要单独执行的命令（见 [`../tools/README.md`](../tools/README.md)）。

**交互向导返回：** 在第 2 步「代码仓库配置」的任意输入提示中输入 `:back`，可返回第 1 步「项目配置」，修改项目名称、Project ID、代码来源、仓库结构、Workspace 或 PKS Instance 路径。返回时会清空此前本轮仓库输入，修改完成后需要重新录入，避免新旧配置混合。第 3 步计划确认阶段仍可分别选择修改项目配置或仓库配置。返回和编辑过程不会触发网络访问、克隆 或文件写入。

### 1.1 Agent 入口检查与统一工作流入口

```powershell
# 只读检查 Workspace → Instance → 固定规则文件入口链
python /path/to/Project-Knowledge-System/pks.py agent check --workspace "D:\work\my-app"
python /path/to/Project-Knowledge-System/pks.py agent check --workspace "D:\work\my-app" --json

# 统一工作流入口；子命令参数由原有脚本解析
python /path/to/Project-Knowledge-System/pks.py workflow --help
python /path/to/Project-Knowledge-System/pks.py workflow bug --help
python /path/to/Project-Knowledge-System/pks.py workflow feature --help
python /path/to/Project-Knowledge-System/pks.py workflow route --instance "D:\work\my-app\project-pks" --request "任务描述"
python /path/to/Project-Knowledge-System/pks.py workflow knowledge --help
python /path/to/Project-Knowledge-System/pks.py workflow check all --instance "D:\work\my-app\project-pks"
```

`agent check` 只读检查 Workspace 指针、Instance Config Schema、Instance 固定入口文件和 Workspace Agent 入口定位链；Workspace `AGENTS.md` 必须明确说明读取 `.pks-workspace.yaml`、解析 `pks_instance_path` 并读取对应 Instance 的 `AGENTS.md`。仅提到 `project-pks`、指针文件名、注释或代码示例不算接入。Claude Code 的 `CLAUDE.md` 通过有效的 `@AGENTS.md` 委托链，或自身明确包含完整 Workspace 指针 → Instance `AGENTS.md` 定位链，才算接入。不执行修复，不覆盖用户文件。它不能验证某个 Agent / Harness 是否在运行时实际读取了文件，报告会明确标记“未验证”。

`workflow` 是薄转发层：使用当前 Python 解释器、`shell=False` 和产品仓库作为工作目录，调用现有 `tools/` 工具；原参数与退出码原样传递，不复制工作流实现。

### 1.2 Runtime 工具发现、检查与执行

Runtime 第一版只公开静态注册的五个日常工作流工具，不扫描 `tools/` 自动开放脚本，也不接受任意 Python 文件或 Shell 命令：

```powershell
# 查看已注册工具及用途
python /path/to/Project-Knowledge-System/pks.py runtime list
python /path/to/Project-Knowledge-System/pks.py runtime list --json

# 只读检查注册表与固定脚本入口
python /path/to/Project-Knowledge-System/pks.py runtime check
python /path/to/Project-Knowledge-System/pks.py runtime check --json

# 查询工具能力与参数契约（直接读取底层 argparse 帮助，不维护重复参数表）
python /path/to/Project-Knowledge-System/pks.py runtime describe route --json
python /path/to/Project-Knowledge-System/pks.py runtime describe bug --json
python /path/to/Project-Knowledge-System/pks.py runtime describe bug create --json
python /path/to/Project-Knowledge-System/pks.py runtime describe feature create --json

# 通过统一 Runtime 执行现有工作流
python /path/to/Project-Knowledge-System/pks.py runtime run route --instance "D:/work/my-app/project-pks" --request "任务描述"
python /path/to/Project-Knowledge-System/pks.py runtime run bug --help
python /path/to/Project-Knowledge-System/pks.py runtime run feature --help
python /path/to/Project-Knowledge-System/pks.py runtime run knowledge --help
python /path/to/Project-Knowledge-System/pks.py runtime run check all --instance "D:/work/my-app/project-pks"

# 以 JSON 包装底层执行结果（--json 放在 Tool ID 前）
python /path/to/Project-Knowledge-System/pks.py runtime run --json route --request "任务描述"
```

当前固定 Tool ID：`route`、`bug`、`feature`、`knowledge`、`check`。底层参数由原脚本解析，Runtime 不重写业务规则、不注入 `--yes` 或其他授权参数。非 JSON 模式保持底层标准输出/错误流；JSON 模式返回 Tool ID、固定入口、退出码、stdout 和 stderr，不回显原始命令参数。

`runtime check` 只检查静态注册项、固定脚本文件与产品目录边界；不执行脚本，也不能证明 Agent / Harness 实际加载了规则。初始化、`agent check`、`safety delete-check`、`instance upgrade`、`repo` 和 `runtime bind` 保留各自独立命令，不属于通用工具执行器。原有 `workflow` 命令继续兼容，并与 `runtime run` 共用同一个注册表和执行器。

## 2. `init` 参数

| 参数 | 说明 |
|---|---|
| `--workspace PATH` | Workspace 根目录；交互模式可留空（默认为启动 `init` 命令时的当前终端工作目录） |
| `--instance-path PATH` | Project PKS Instance 独立目录（默认 `<Workspace>/project-pks`；允许 Workspace 外部 / 不同盘符） |
| `--backend URL` | 后端 Git URL（对应仓库 ID `backend`，目录 `backend/`） |
| `--backend-branch BRANCH` | 后端仓库目标代码分支（可选；缺省使用远端默认分支，不推断 `main`/`master`） |
| `--frontend URL` | 前端 Git URL（对应仓库 ID `frontend`，目录 `frontend/`） |
| `--frontend-branch BRANCH` | 前端仓库目标代码分支（可选；缺省使用远端默认分支） |
| `--app URL` | 单仓库 / Monorepo Git URL（对应仓库 ID `app`，目录 `app/`；前后端都为空时必填其一） |
| `--app-branch BRANCH` | 单仓库 / Monorepo 目标代码分支（可选；缺省使用远端默认分支） |
| `--repo ID=URL` | 附加仓库，可重复；`ID` 必须是小写字母 / 数字 / 连字符 slug，目录为 `<ID>/` |
| `--repo-branch ID=BRANCH` | 指定仓库目标代码分支，可重复；初始化恢复时可显式修正尚未 Clone / 放置的仓库分支（例如 `--repo-branch app=develop`） |
| `--project-name NAME` | 项目展示名称；缺省从 Workspace / 仓库名推导 |
| `--project-id SLUG` | 稳定项目 ID；缺省自动推导，纯中文名等无 ASCII slug 时使用 `project-<稳定哈希>` 后备并提示 |
| `--dry-run` | 只做本地输入与路径计划检查；不访问网络、不创建 `.venv`、不安装依赖、不写入任何文件 |
| `--non-interactive` | 非交互模式（IDE / Agent / 自动化）；关闭所有输入提问，必须提供 `--workspace`、仓库来源和 `--yes`；stdin 无 TTY 时也会自动切换到此模式并显示提示 |
| `--yes` | 显式授权计划执行（非交互模式必需；交互模式用于跳过确认提问） |
| `--resume` | 从 `<workspace>/.pks-init/state.json` 恢复未完成的初始化 |
| `--reconfigure` | 对已初始化 Workspace 修改配置：展示差异计划并重新确认（首版仅自动应用新增仓库） |
| `--verbose` | 详细模式：展示逐项校验明细、子脚本完整输出与完整错误/异常信息（正常模式仅展示中文阶段状态与摘要） |

规则：

- 必须选择一种仓库来源：至少一个远端仓库（`--backend` / `--frontend` / `--app` / `--repo`），或一个/多个已有本地仓库（`--local-repo ID=PATH`）；两种来源不能混用。
- Workspace 与 PKS Instance 是两个独立路径：Workspace 默认为启动 `init` 命令时的当前终端工作目录（不是 PKS 脚本所在目录、用户 Home 目录，也不按 Project ID / 项目名拼接）；PKS Instance 默认为 `<Workspace>/project-pks`，修改 Workspace 后默认 Instance 路径随之重新计算；不允许二者相等、Instance 为 Workspace 祖先、Instance 落入任何源码 Git Root；
- 已初始化项目（存在 `.pks-workspace.yaml`）再次 `init --workspace` → `already_initialized`（只读展示，不重复克隆代码、创建已存在的项目知识环境或覆盖现有项目档案）；
- 仓库 ID 不得重复；相同 Git URL 不得无提示重复注册；
- 默认完整历史 克隆，跟随远端默认分支；空仓库合法（无分支亦可完成接入）；
- 远端仓库（`backend` / `frontend` / `app` / 附加仓库）可独立指定目标分支：交互向导在填写 URL 后询问（留空 = 远端默认分支），非交互使用对应 `--*-branch` / `--repo-branch`；本地仓库保持现有检出分支，不切换分支；分支名先经 `git check-ref-format --branch` 校验，执行前经 `git ls-remote --heads` 确认远端存在；克隆 使用 `--branch <branch>`（不启用 `--single-branch`），并校验实际检出分支与指定一致后才放置；分支不存在时明确失败，不自动回退默认分支；项目档案记录实际检出分支；\n- 初始化因远端分支不存在而暂停时，可使用 `init --resume --repo-branch ID=BRANCH` 显式修正分支；仅允许目标仓库尚未 Clone / 放置且没有临时目录或最终目录的情况，PKS 会更新原运行计划并重新验证，不删除或覆盖现场；已经进入 Clone / 放置阶段的仓库禁止通过此方式更换分支。
- 初始化输出为简体中文（统一 Banner / 计划 / 进度 / 结果 / 失败摘要），状态同时使用中文文字与 `[完成]` 等标签；颜色仅在交互终端启用并遵循 `NO_COLOR`；终端不支持 Unicode 时降级为 ASCII 框线（亦可用 `PKS_ASCII=1` 强制）；
- 首次交互式远端初始化在选择“远端仓库”后，会先选择仓库结构：`单仓库 / Monorepo`（填写 `--app` 对应 URL）、`前后端分离`（Backend / Frontend 均必填）或`自定义多仓库`（按 `ID=URL` 录入一个或多个）；已有本地仓库模式不显示该选择；已经通过命令行提供远端 URL 时沿用参数，不额外询问结构；
- 非交互模式不会询问或等待输入：远端结构分别使用 `--app`、`--backend + --frontend` 或重复 `--repo ID=URL` 表达；本地结构使用重复 `--local-repo ID=PATH`；必须显式提供 `--workspace` 和 `--yes`；
- 当 stdin 不是 TTY 时，CLI 会自动切换到非交互模式并明确提示原因与必填参数；不会自动补齐配置或自动添加 `--yes`；
- 首次在 IDE / Agent / 自动化环境运行，建议先使用 `--dry-run` 检查计划；确认无误后移除 `--dry-run` 再执行；
- 普通流程不询问模型、Harness、Role、用途、生命周期或技术栈；
- 非交互模式缺少任一要素时返回参数错误（退出码 2），并展示远端 / 本地可改写命令模板。

### 2.1 支持的 Git URL 格式（三层验证的第一层）

| 形式 | 示例 | 说明 |
|---|---|---|
| HTTP | `http://192.168.1.100/group/repo.git`、`http://10.10.10.20:8080/group/repo.git`、`http://gitlab.intranet/gitlab/group/subgroup/repo.git` | 内网 Git 服务可用；传输未加密，向导会提示并要求确认（参数模式由 `--yes` 授权） |
| HTTPS | `https://gitlab.company.com/group/subgroup/repo.git`、`https://gitlab.company.com:8443/...` | 保持默认 TLS 证书校验；企业自签名 CA 请导入系统信任，不支持全局关闭 sslVerify |
| SSH URI | `ssh://git@host/group/repo.git`、`ssh://git@host:2222/...` | 复用系统 SSH Key / SSH Agent / `~/.ssh/config` |
| SSH SCP | `git@host:group/repo.git`、`git@192.168.1.100:group/repo.git`、`alias:group/repo.git` | Host Alias 可省略 user@；IPv6 请使用 `ssh://` 标准形式 |

附加规则：`.git` 后缀可选；任意层级 Group / 反向代理子路径均可；合法 URL 编码路径原样保留（不改写、不转大小写）；不限制 Git 服务品牌；`git://` 明文协议默认不支持并给出明确原因；`file://` 与本地路径不是 Git URL（本地已有仓库请使用统一入口 `pks.py init --local-repo ID=PATH`）。

### 2.2 访问错误分类（三层验证的第二层）

语法校验通过后，用 `git ls-remote --heads <url>`（参数数组、shell=False、180 秒超时）验证真实可达性，失败时按 git 输出分类并以中文说明原因，不与"URL 无效"混为一谈：

| 错误类别 | 典型原因 / 建议 |
|---|---|
| `dns_failure` | 无法解析主机名：检查内网 DNS / VPN / 代理 |
| `timeout` | 连接超时：检查网络可达性、防火墙 |
| `connection_refused` | 端口未开放或服务未监听 |
| `tls_error` | TLS 证书校验失败：导入企业 CA（不关闭 sslVerify） |
| `auth_failure` | 认证失败：检查凭据管理器 / SSH Key / Token 权限 |
| `ssh_host_key` | 首次连接请在终端确认 known_hosts |
| `ssh_connect` | SSH 连接中断：检查 SSH 服务与端口 |
| `repo_not_found` | 仓库不存在或无权限（部分服务对无权限仓库同样返回不存在） |
| 空仓库 | rc=0 且无分支输出：合法情况，单独提示后正常接入 |



### 2.3 初始化失败后的恢复操作

初始化失败摘要会提供下一步操作建议。对于可以安全恢复的远端验证、Clone、项目知识环境创建或项目基础信息整理失败，优先保留 `.pks-init/state.json`，修复原因后使用 `--resume`，不要手动删除临时目录。

远端分支不存在时，先确认 Git 服务上的正确分支名称。若目标仓库尚未 Clone / 放置，可显式修正原计划中的分支：

```powershell
# 示例：将 app 仓库分支修正为 test-nt-nj，并从原初始化状态恢复
python pks.py init --workspace "D:\\Projects\\MyApp" --resume --repo-branch app=test-nt-nj
```

交互模式会要求再次输入与原计划一致的仓库地址；非交互模式还需通过 `--repo ID=URL` 提供与原计划一致的仓库地址。PKS 不会自动选择相近分支，也不会回退到远端默认分支。若仓库已存在 Clone 临时目录或最终放置目录，分支修正会被安全阻断，应先人工检查现场。

其他可恢复阶段失败时，先按失败摘要中的建议修复网络、凭据或本地环境，再执行：

```powershell
python pks.py init --workspace "D:\\Projects\\MyApp" --resume
```

遇到目录冲突、仓库损坏或放置状态不明确时，不要直接删除目录或强行恢复；先保留现场并人工核实。

### 2.4 `init --local-repo`：已有本地项目接入

```powershell
python /path/to/Project-Knowledge-System/pks.py init `
  --workspace "D:\PKSData\MyApp-Workspace" `
  --local-repo "backend=D:\Projects\MyApp\backend" `
  --local-repo "frontend=D:\Projects\MyApp\frontend" `
  --non-interactive --yes --dry-run

# 计划检查无误后执行
python /path/to/Project-Knowledge-System/pks.py init `
  --workspace "D:\PKSData\MyApp-Workspace" `
  --local-repo "backend=D:\Projects\MyApp\backend" `
  --local-repo "frontend=D:\Projects\MyApp\frontend" `
  --non-interactive --yes
```

交互式录入：

通过 `python pks.py init` 选择“已有本地仓库”后，每个仓库单独输入一行，格式为 `仓库ID=本地路径`，例如：

```text
backend=D:\Projects\MyApp\backend
frontend=D:\Projects\MyApp\frontend
```

- 仓库 ID 只能使用小写字母、数字和连字符，例如 `backend`、`frontend`、`api-service`。
- 输入完成后，直接空回车或输入 `n` / `N` 结束录入。
- 只有整行单独输入 `n` 或 `N` 才表示结束；例如 `n=D:\Projects\MyApp\api` 仍会作为仓库 ID 和路径正常处理。
- 同一个 ID 不能重复；不同 ID 也不能指向同一个 Git Root。重复路径会提示已登记的 ID。
- 路径可以包含空格；交互输入时不要额外添加引号。
- 如果误输入格式，按提示修正后重新输入即可；没有成功登记任何仓库时不能结束并继续初始化。

命令行参数模式仍使用 `--local-repo ID=PATH`，本节的结束方式只适用于交互录入。

参数：

| 参数 | 说明 |
|---|---|
| `--workspace PATH` | PKS Workspace 目录；可已存在或在执行时创建，但必须位于所有源码 Git Root 之外 |
| `--local-repo ID=PATH` | 本地 Git 仓库，可重复；相对路径以 Workspace 为基准，也可传绝对路径；必须指向独立 Git Root |
| `--instance-path PATH` | 独立 PKS Instance 目录；相对路径以 Workspace 为基准，默认 `<Workspace>/project-pks` |
| `--project-name NAME` | 项目展示名称（缺省从本地仓库名称推导） |
| `--project-id SLUG` | 稳定 Project ID（缺省自动生成） |
| `--dry-run` | 只读验证路径和 Git Root，不创建文件、不执行初始化写入 |
| `--non-interactive --yes` | 非交互执行时明确授权创建独立项目知识环境并执行完整初始化 |
| `--verbose` | 展示底层工具的详细诊断输出 |

安全边界：

- Workspace 不得位于任何现有 Git Root 内；若项目根本身就是 Git Root，可创建一个独立的 PKS Workspace，再通过 `--local-repo app=D:\Projects\MyApp` 关联原仓库。Workspace 与源码仓库必须位于同一盘符/卷；跨盘符无法生成当前相对路径配置，会在写入前阻断。
- 每个本地仓库路径必须指向独立 Git Root，可以位于 Workspace 内部或外部；不允许指向 Workspace 本身，也不允许仓库彼此嵌套。Monorepo 应关联仓库根目录，不要传普通子目录。
- 不 克隆、不移动源码、不切换分支、不修改源码仓库 Git 配置或文件；执行前后会核对源码仓库 HEAD、分支、工作区状态和 Remote。
- 默认 Instance 目标必须不存在；Workspace 已有 `.pks-workspace.yaml`、初始化状态或目标 Instance 时阻断，不自动接管。
- 已存在的 `AGENTS.md` / `CLAUDE.md` 保留原样。没有 PKS 定位引用时，需人工合并后 Agent 才能从 Workspace 根自动发现实例。


## 3. 退出码

| 退出码 | 语义 |
|---|---|
| `0` | 成功（`ready_for_first_task` 或 dry-run 完成） |
| `1` | 内部错误（如最终验证失败或初始化步骤错误） |
| `2` | 参数错误 / 用户取消 |
| `3` | 可恢复暂停（远端验证 / 克隆 失败、项目知识环境创建或项目基础信息整理暂停；状态已保留，可用 `--resume`） |
| `4` | 安全阻断（Workspace 位置非法、目标目录已存在、URL 携带凭据、初始化安全检查阻断 等） |

底层初始化工具的原始退出码会映射为 CLI 统一退出码，并以中文说明原因。

## 4. 典型场景

### 4.1 首次交互初始化（前后端分离示例）

以下交互命令应在目标 Workspace 空目录中运行；如果产品仓库位于其他位置，请使用其绝对路径调用 `pks.py`。

```bash
python /path/to/Project-Knowledge-System/pks.py init
# 向导：项目名称回车 → 选择远端仓库 → 选择“前后端分离” →
#       Workspace / PKS Instance 默认路径 → 分别填写 Backend / Frontend URL → 确认
# 结果：workspace/{project-pks/, backend/, frontend/}
```

### 4.2 前后端分离（交互）

```bash
python /path/to/Project-Knowledge-System/pks.py init
# 项目名称 [回车自动生成]: 回车
# 代码来源 [1=远端仓库 / 2=已有本地仓库]: 1
# 仓库结构 [1=单仓库 / 2=前后端分离 / 3=自定义多仓库]: 2
# 请输入工作区路径 [回车使用当前目录]: D:\Projects\MyWorkspace
# 请输入 PKS 实例目录 [回车使用默认路径]: 回车
#   （默认 D:\Projects\MyWorkspace\project-pks）
# 请输入 Backend Git 地址: git@github.com:company/sb-api.git
#   代码分支 [回车使用远端默认分支]: 回车
# 请输入 Frontend Git 地址: git@github.com:company/sb-web.git
#   代码分支 [回车使用远端默认分支]: 回车
# 请输入附加仓库 [回车结束]: 回车
# 请输入项目标识 [回车自动生成]: 回车
# 最终计划确认菜单：1=确认并开始 / 2=修改项目 / 3=修改仓库 / 0=取消
```

### 4.3 单仓库 / Monorepo

```bash
python /path/to/Project-Knowledge-System/pks.py init --workspace "D:\Projects\my-tool" \
  --app "https://github.com/company/my-tool.git" --yes
# 结果：workspace/{project-pks/, app/}
```

### 4.4 多仓库（含附加仓库）

```powershell
$PksRoot = "C:\tools\Project-Knowledge-System"
python "$PksRoot\pks.py" init `
  --workspace "C:\work\platform" `
  --backend "git@github.com:company/platform-api.git" `
  --frontend "https://github.com/company/platform-web.git" `
  --repo "docs=https://github.com/company/platform-docs.git" `
  --non-interactive --yes
```

### 4.5 只看计划（不执行）

```bash
python /path/to/Project-Knowledge-System/pks.py init --workspace "D:\Projects\demo" --backend "git@host:org/api.git" --dry-run
```

### 4.6 失败恢复

```bash
# 克隆 中断或远端临时不可达后（退出码 3）：
python /path/to/Project-Knowledge-System/pks.py init --resume
# 交互模式会重新收集与原计划一致的输入并校验计划 hash；
# 非交互模式需提供 --workspace（及未完成仓库的 --repo id=url）
```



### 4.7 IDE / Agent / 自动化环境（非交互）

非交互模式不会显示输入向导，也不会等待终端输入。先完整提供 Workspace 和仓库来源，用 `--dry-run` 预览：

```powershell
# 单仓库 / Monorepo
python "$PksRoot\pks.py" init --non-interactive --workspace "D:\PKSData\MyApp" --app "https://git.example.com/org/my-app.git" --yes --dry-run

# 前后端分离
python "$PksRoot\pks.py" init --non-interactive --workspace "D:\PKSData\MyApp" --backend "https://git.example.com/org/api.git" --frontend "https://git.example.com/org/web.git" --yes --dry-run

# 自定义多仓库（--repo 可重复）
python "$PksRoot\pks.py" init --non-interactive --workspace "D:\PKSData\MyApp" --repo "backend=https://git.example.com/org/api.git" --repo "frontend=https://git.example.com/org/web.git" --yes --dry-run

# 已有本地仓库（--local-repo 可重复）
python "$PksRoot\pks.py" init --non-interactive --workspace "D:\PKSData\MyApp" --local-repo "backend=D:\Projects\MyApp\backend" --yes --dry-run
```

确认预览计划正确后，移除 `--dry-run` 再执行；必须保留 `--yes` 才会授权实际初始化。若没有显式传入 `--non-interactive`，但 stdin 不支持交互输入，CLI 也会自动切换到非交互模式并提示如何补齐参数。

## 5. 运行状态与恢复语义

- 状态文件：`<workspace>/.pks-init/state.json`（含临时准备目录位置）；只记录脱敏 URL、仓库 ID、目标路径、阶段、错误码、`run_id` 与计划 hash，绝不记录 Token / 密码 / 私钥 / 环境变量值。
- 仓库状态：`planned → validated → cloning → staged → placed`（失败记 `failed`）；整体阶段：`planned / preparing / cloning / placing / b0_running / b1_running / validating / completed / paused / blocked / failed`。
- `--resume` 校验：workspace 标记、`run_id`、计划 hash、各已放置仓库的 Git Root 与 origin remote；任何不一致都会暂停并要求重新确认，不会用旧状态执行新计划。
- 已 `placed` 的仓库不重复 克隆；项目知识环境创建完成后不会重复创建；项目基础信息整理完成后不会覆盖现有 Profile。
- 已存在非空 Workspace、目标目录或 `project-pks` 实例时不得自动接管：无本工具状态 → 阻断（用 `pks_check.py` 诊断）；有本工具状态 → 用 `--resume`。
- 成功并通过最终验证后自动清理 `.pks-init/`（清理前校验 `run_id` 归属）；失败时保留状态与临时准备目录，以便恢复。

## 6. 环境自检（doctor）

```bash
python /path/to/Project-Knowledge-System/pks.py doctor
```

检查项：Python 3.11+；`git` 可用；`PyYAML` / `jsonschema` 可导入；`product-manifest.json`、`requirements.txt`、初始化工具与校验器、三个核心 Schema、实例模板与 Agent 适配入口是否齐全。doctor 只读报告，不安装任何依赖。

缺依赖时的自举：`pks.py init` 在最终确认后自动创建产品仓库隔离 `.venv` 并按 `requirements.txt` 安装（仅 PyYAML / jsonschema），随后用 `.venv` 解释器重启 CLI 继续；不写全局环境、不修改 PATH。`.venv` 建立或安装失败时停止项目 克隆 并给出中文修复命令。

## 7. 初始化过程的安全边界

1. 确认前不执行 pip 安装、远端探测、克隆、Git init 或任何写入；`--dry-run` 完全无副作用。
2. 所有外部命令使用参数数组调用（`shell=False`），不拼接用户输入。
3. 接受 HTTP / HTTPS / SSH（`git@host:path`、`ssh://`、Host Alias）Git URL；HTTP 仅用于内网并需用户明确确认传输未加密；拒绝 `git://`（明文无认证，默认不支持）、`file://` 与其他协议；URL 内嵌密码 / Token（userinfo）、疑似凭据查询参数一律拒绝；SSH 的 `git@` 是传输用户名，不视为凭据；保持默认 TLS 证书校验，不支持全局关闭 sslVerify。
4. 不读取 `.env`、私钥、凭据文件内容；不收集、不保存 Git 凭据（复用系统 SSH Agent / Git Credential Manager）。
5. Workspace 不得位于 PKS 产品仓库或任何源码 Git Root 内（含 Workspace 尚不存在时沿最近存在祖先向上检查）。
6. Project PKS Instance 与所有源码仓库是同 Workspace 下彼此独立的 sibling 目录；不覆盖任何已有目录 / 文件。
7. 不自动安装源码依赖、不运行 Build / Test、不初始化 submodule、不迁移数据库、不运行项目代码。
8. Workspace Root 入口：AGENTS.md 缺失或已引用 `project-pks` 时由初始化流程创建 / 校验；已存在但无 PKS 指针时保留原文件并报告 `needs_manual_merge`；CLAUDE.md 仅在入口有效且文件不存在时创建，已存在永不覆盖。

## 8. 首次任务深入发现的边界

初始化负责创建项目知识环境、整理项目基础信息并完成最终校验。首次任务深入发现不会在没有真实开发请求时自动执行：在 Workspace 中打开受支持的 Agent，直接描述第一个真实任务即可。简单、明确的任务直接开始；只有边界不清、涉及跨仓库/跨组件协作或需要正式追踪时，才按需读取任务路由规则。不要虚构“初始化任务”，也无需手工触发底层发现工具。

## 9. Repository 生命周期管理（`pks.py repo`）

`repository_id` 是稳定身份，`path` 是可变位置；PKS 管理的是项目与 Repository 的关联生命周期，不接管 Git 仓库。Config 为操作依据，Profile `lifecycle_status` 为可读投影，二者必须一致。

### 9.1 命令与示例

```powershell
# List：只读展示 Active / Pending Revalidation / Retired、ID、当前或最后已知路径
python /path/to/Project-Knowledge-System/pks.py repo list --workspace C:\work\platform

# Inspect：只读查看路径、Git Root / Branch / 工作区、Profile 事实、历史引用、待处理 Task
python /path/to/Project-Knowledge-System/pks.py repo inspect --workspace C:\work\platform --id backend

# Remove：解除关联（Retired）；不删除源码目录、Git 数据、历史记录或实例
python /path/to/Project-Knowledge-System/pks.py repo remove --workspace C:\work\platform --id backend `
  --reason "该服务已从当前项目拆分" --confirm-id backend --yes

# 先看影响分析（不写入）
python /path/to/Project-Knowledge-System/pks.py repo remove --workspace C:\work\platform --id backend --dry-run

# 最后一个 Active Repository 需显式允许空项目
python /path/to/Project-Knowledge-System/pks.py repo remove --workspace C:\work\platform --id backend `
  --reason "项目结束" --confirm-id backend --yes --allow-empty-project

# Move / Rebind：用户/外部工具已完成目录移动后，更新路径映射并重新核验
python /path/to/Project-Knowledge-System/pks.py repo move --workspace C:\work\platform --id backend `
  --path services/backend --base workspace --confirm-id backend --yes

# 旧路径不可访问或无法比对 Remote 时，必须显式确认仍是同一 Repository
python /path/to/Project-Knowledge-System/pks.py repo move --workspace C:\work\platform --id backend `
  --path services/backend --base workspace --confirm-id backend `
  --confirm-same-repo --yes

# Restore：使用原 Repository ID 重新加入，先 pending_revalidation，项目基础信息重新核验通过后恢复 Active
python /path/to/Project-Knowledge-System/pks.py repo restore --workspace C:\work\platform --id backend `
  --path backend --base workspace --confirm-id backend --yes

# Reconcile：只读检查 Config/Profile 生命周期、路径、Git Root、重复注册与历史引用
python /path/to/Project-Knowledge-System/pks.py repo reconcile --workspace C:\work\platform
```

### 9.2 规则摘要

- `remove`：仅 Active Repository 可移除；存在未完成 Task 引用时默认 Blocked；影响分析会展示归属无法确定的未归属活动 Feature / BUG（不自动推断归属、不修改记录），实际移除需显式 `--confirm-unclassified-work`（交互模式需额外确认）；移除最后一个 Active Repository 需 `--allow-empty-project`；非交互模式必须同时提供 `--yes`、`--reason`、`--confirm-id <精确 ID>`；不删除任何源码目录、Git 内容或历史工作记录。`--dry-run` 只展示影响分析与风险提示，不写入。
- `move`：目标必须存在且 `git rev-parse --show-toplevel` 与目标路径一致；同时可访问旧/新路径时核对标准化 Remote（不一致则阻断）；旧路径不可访问或无法比对时需 `--confirm-same-repo`；不移动目录、不 克隆、不改 Git Remote、不改变 Repository ID；更新后状态为 `pending_revalidation`，经项目基础信息重新核验通过后恢复 Active。
- `restore`：Repository ID 必须在 `retired_repositories` 中；验证目标 Git Root 并确认原身份；先置为 `pending_revalidation` 并执行项目基础信息重新核验；核验通过后才恢复 Active，失败则保持 `pending_revalidation` 并明确报告未成功，不删除历史 Profile 与工作记录。
- `reconcile`：V1 只读，不删除、移动或恢复任何 Repository；发现 Config/Profile 不一致、路径/Git Root 异常、重复 ID / 重复 Git Root、Retired 关联未完成任务、未知 Repository ID 引用、Pending 长期未核验等问题；路径暂时不存在不代表用户想删除仓库。
- 旧 Config 缺少 `status` 按 `active` 兼容；旧 Profile 缺少 `lifecycle_status` 按 `active` 兼容；`retired_repositories` 可缺省。
- Retired Repository 仍为有效历史身份：历史 BUG / Feature / Task / Knowledge 引用继续有效；但不得作为新开发任务目标；Retired 命令 / Capability 不作为当前可用能力推荐。
- Restore 并完成项目基础信息重新核验后，旧 Commands / Capabilities 若在最近一次项目基础信息核验中未再被观察到，保留历史记录但标记为失效（`revalidation_status: stale` / `stale_repository_ids`），不再进入当前可用命令与能力；共享 Capability 保留仍然有效的 Active Scope。

 
## 删除操作安全预检

`safety delete-check` 用于在 Agent 执行删除前检查任务范围、Active Source Repository、受保护路径、递归目录内容及 Git 未提交状态。**它只读，不会删除文件，也不授予删除权限。**

```powershell
python "$PksRoot/pks.py" safety delete-check --instance "$InstancePath" --scope "$TaskScope" --target "$TargetFile" --json
```

目录目标必须额外提供 `--recursive`。可重复提供 `--target`，但每个目标都必须是绝对路径且不能使用通配符。

参数规则：

- `--instance`：有效 Project PKS Instance 的绝对路径。
- `--scope`：本次任务允许操作的具体目录，必须位于当前 Instance 中处于 `active` 状态的独立 Source Repository 内部（不能等于仓库根），且不能落入未单独注册的嵌套 Git 仓库。
- `--target`：明确的绝对路径，可重复；目标必须严格位于 `--scope` 内，不允许删除 scope 本身或整个仓库根目录。
- `--recursive`：目录删除必须显式提供；预检会扫描目录项（最多 5000 项），但不会跟随 Symbolic Link / Junction；遇到 FIFO、Socket、设备文件等非普通文件系统对象会阻断。
- `--json`：输出机器可读结果。退出码 `0` 表示预检未发现阻断项，但仍需用户授权；退出码 `4` 表示阻断。

以下情况直接阻断：系统/磁盘根目录、操作系统目录、用户主目录本身、Workspace / Instance / Product Repository、Source Repository 根、Git 元数据、PKS 元数据、Agent 入口、环境变量文件、SSH / Cloud 凭据目录、私钥/凭据文件、嵌套 Git 仓库、Symbolic Link / Junction、FIFO / Socket / 设备文件、目标超出任务范围，以及无法可靠核验的路径。

若结果为 `approval_required`，Agent 必须展示精确目标、文件数量、总大小和 Git 未提交状态，并取得用户授权后才可执行删除。结果为 `blocked` 或命令不可用时，不得换用 `rm -rf`、PowerShell `Remove-Item -Recurse -Force`、`rmdir /s /q`、`git clean`、`git reset --hard` 等方式绕过。

**技术边界：** 该命令提供 PKS 规则与路径预检，不是操作系统级文件系统沙箱，不能拦截绕过 PKS 直接调用的外部 Shell 命令。真正的系统级防护仍需由 Agent Harness 工具权限、容器/沙箱或操作系统权限共同提供。


## 10. 共享 Product Runtime 定位与绑定

每个开发环境建议维护一份 PKS Product Repository，供多个 Project PKS Instance 共用。新 Instance 初始化时自动把当前产品目录写入 .pks/local-paths.yaml 的 product_root；该文件已由 Instance .gitignore 排除，不会提交本机绝对路径。

旧 Instance（尚无 product_root）或产品源码库移动后，需要从新的、当前正在使用的产品源码库执行显式绑定：

```powershell
# 先预览；不会写入
python "$PksRoot\pks.py" runtime bind --instance "$InstancePath" --dry-run

# 确认后绑定当前产品源码库
python "$PksRoot\pks.py" runtime bind --instance "$InstancePath" --yes
```

命令只更新目标 Instance 的 .pks/local-paths.yaml，保留 workspace_root 和项目数据；会检查目标实例、Workspace 与当前产品目录，并要求目标是独立 Git Root、local-paths 已被实例 .gitignore 忽略且当前未被 Git 跟踪。任一条件不满足都会阻断写入。非交互执行必须提供 --yes。如果旧配置使用 @workspace 但缺少本机 Workspace 路径，可通过 --workspace <PATH> 显式补充；不会自动扫描磁盘寻找产品仓库。

Agent 只有在确实需要执行 PKS 自动化脚本或 Checker 时，才读取 product_root 并调用共享产品目录中的工具。普通任务仍以 Instance 规则和项目知识为主，不要求每次会话读取产品源码库。

`runtime bind` 只负责建立共享 Product Runtime 的本机路径，不执行 Instance 升级；受控升级使用下方的 `instance upgrade`。


## 11. Instance Upgrade（受控升级）

Instance Upgrade 用于把已有 Project PKS Instance 中的 PKS 受管规则和模板升级到当前 Product Runtime。它不重新初始化 Instance，也不复制/覆盖整个实例。

### 只读预检

默认不写入文件：

```powershell
python "$PksRoot\pks.py" instance upgrade --instance "$InstancePath"
```

预检内容包括：

- Instance Config Schema 与产品声明的最低/最高兼容版本；
- Instance 升级协议版本；
- 受管文件当前内容、安装基线 SHA-256 与产品版本差异；
- 缺失文件、已被本地修改的文件及新版已移除的旧文件；
- 可读取并且已被 Git 忽略的 local-paths 中的 Product Runtime 定位。

### 确认执行

检查预检报告和差异后，明确授权才写入：

```powershell
python "$PksRoot\pks.py" instance upgrade --instance "$InstancePath" --yes
```

缺少安装基线或与基线不一致的文件默认保留。确认要接受某个本地版本被产品版本替换时，必须逐文件指定 Instance 相对路径；可以重复指定：

```powershell
python "$PksRoot\pks.py" instance upgrade --instance "$InstancePath" --yes --accept-managed "agent-system/CORE-RULES.md" --accept-managed "retrieval/TASK-ROUTING.md"
```

### 数据保护与结果

- 仅处理 `product-manifest.json` 中声明的 `instance_template`；缺失受管文件可新增，未修改且有可信基线的文件可自动更新。
- 用户修改过或缺少基线的文件默认保留；已从新版清单移除的旧文件仅报告，不自动删除。
- 不改写 `project/PROFILE.yaml`、业务 Repository 配置、BUG、Feature、Task、Knowledge、Skill 或业务源码；`.pks/config.yaml` 仅更新 `pks.product_version`。
- 升级前在系统临时目录创建备份并打印位置；升级后校验受管文件哈希、Config 版本和锁文件。写入或验证失败时自动回滚。
- `.pks/managed-files.lock.yaml` 由初始化流程自动创建并随 Instance Git 管理，保存受管文件安装基线与协议版本，不包含绝对路径或业务数据。
- 若旧 Instance 缺少基线，首次升级只会自动新增缺失文件；已有文件若无法证明未被修改，全部默认保留，需逐文件检查并显式接受。
- 产品版本低于最低支持版本、升级协议不兼容、Config Schema 不通过或 Instance Git 边界无效时阻断升级，不提供强制绕过选项。

本命令不是完整产品仓库升级器，也不更新 Agent Harness 本身；Product Runtime 仍由共享产品仓库统一提供。
