# PKS 删除操作安全约束

## 目标

避免 Agent 因误判任务范围、误用递归命令或忽略 Git 未提交内容，删除操作系统文件、PKS 管理文件、项目知识或用户数据。

## 统一执行顺序

1. 明确用户要求删除的精确路径。若用户只说“清理”“整理”“移除无用文件”，先列出候选项，不自行扩大删除范围。
2. 明确本次任务的 `--scope`。它必须是当前 Instance 已注册的 Active Source Repository 内的目录。
3. 对每个删除目标调用 `pks safety delete-check`。使用绝对路径，不使用通配符。
4. 预检通过后，展示目标路径、文件数量、递归范围、总大小和 Git 未提交状态。除用户已经明确要求删除同一精确路径外，必须先取得授权；目录递归或批量删除必须确认具体影响。
5. 用户授权后才执行；执行后检查 Git 状态与目录结果。预检阻断、无法运行或路径不确定时，停止删除。

## 风险分级

| 级别 | 目标类型 | 处理方式 |
|---|---|---|
| 禁止 | 系统盘/文件系统根、操作系统目录、用户主目录本身、Workspace / Instance / Product 根、Source Repository 根、Git / PKS 元数据、Agent 入口、密钥与凭据文件 | 永久阻断，不允许 Agent 覆盖 |
| 高风险 | 目录递归删除、多个文件批量删除、Git 已修改/未跟踪文件 | 必须展示完整影响并取得明确授权 |
| 普通 | Active Source Repository 内、任务 scope 内的单个普通文件 | 精确预检；用户未明确要求时先确认 |

## 必须保护的对象

- 操作系统根目录、任意磁盘根目录、Windows SystemRoot / Program Files / ProgramData 等系统目录。
- 用户主目录本身及其上级目录。
- PKS Product Repository、Project PKS Instance、Workspace Root 和 Source Repository 根目录。
- `.git/`、`.pks/`、`.pks-workspace.yaml`、`.pks-init/`、`.gitignore`、`.ssh/`、`.aws/`、`.azure/`、`.kube/`、`.gnupg/`、`.docker/`。
- `AGENTS.md`、`CLAUDE.md`、`.env` / `.env.*`、SSH 私钥、证书私钥、KeyStore、凭据文件。

目录递归检查会拒绝包含上述受保护对象、Symbolic Link / Junction、FIFO / Socket / 设备文件等非普通对象的目录；超出 5000 个目录项的扫描上限或无法完整读取内容时也会阻断，而不是放宽检查。

## 禁止的绕过方式

不得用 `rm -rf`、PowerShell `Remove-Item -Recurse -Force`、`rmdir /s /q`、`del /f /s /q`、`git clean -fdx`、`git reset --hard` 或宽范围 `git restore` 绕过预检。PKS Repository Lifecycle 的 `repo remove` 只解除关联，不代表授权删除源代码目录或 Git 数据。

## CLI 使用

```powershell
python "$PksRoot/pks.py" safety delete-check --instance "$InstancePath" --scope "$TaskScope" --target "$TargetPath" --json
```

目录递归时另加 `--recursive`。该命令只读：`approval_required` 表示预检通过但仍需用户授权；`blocked` 表示禁止继续。

## 技术边界

PKS CLI 预检与 Core 规则不能替代操作系统级沙箱。Agent 若能绕过 PKS，直接调用任意 Shell 命令，PKS CLI 本身无法从操作系统层面拦截。因此，面向高风险环境还应为 Agent 工具配置最小目录权限、命令审批或容器/沙箱隔离；不得把本预检宣传成绝对防删除机制。
