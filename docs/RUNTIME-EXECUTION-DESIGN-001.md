# PKS Runtime 统一执行入口设计

- 设计编号：`PKS-RUNTIME-EXECUTION-DESIGN-001`
- 目标阶段：P1
- 设计状态：实施基线
- 语言：简体中文（机器标识符及专业术语除外）

## 1. 目标

为 PKS 已支持的常用自动化工作流提供统一、可发现、可检查、受控的执行入口。开发者和 Agent 无需记忆底层脚本路径；Runtime 只负责工具注册、入口完整性检查、参数转发和结果封装，不复制工作流业务逻辑。

## 2. 设计原则

1. **轻量**：使用本地 Python 标准库，不引入常驻服务、数据库、插件市场或动态脚本加载。
2. **固定允许列表**：可执行工具由产品代码中的静态注册表明确声明；用户输入只能选择注册表中的 Tool ID，不能提供脚本路径。
3. **复用现有实现**：Runtime 通过参数数组调用原有脚本，保留脚本参数、状态门禁、文件写入及退出码语义。
4. **安全默认**：始终使用 `shell=False`；不拼接命令字符串；不自动补充 `--yes`、确认参数或绕过底层门禁。
5. **兼容**：现有 `pks.py workflow <tool>` 命令继续工作，并复用同一个执行器；既有 `runtime bind` 语义不变。
6. **可验证**：工具清单和运行环境检查均支持机器可读 JSON；检查结果不伪装成 Agent Harness 已实际加载规则的证明。

## 3. 第一版纳入范围

第一版仅将现有五个日常工作流注册为可执行 Runtime 工具：

| Tool ID | 固定入口 | 作用范围 | 副作用说明 |
|---|---|---|---|
| `route` | `tools/routing/route_task.py` | Project PKS Instance / 项目事实 | 默认只读并输出临时路由结果；只有显式传入底层 `--out` 才持久化 |
| `bug` | `tools/workflows/bug_workflow.py` | Project PKS Instance | 按 BUG 子命令执行受控记录写入与状态门禁 |
| `feature` | `tools/workflows/feature_workflow.py` | Project PKS Instance | 按 Feature 子命令执行受控记录写入与状态门禁 |
| `knowledge` | `tools/knowledge/knowledge_check.py` | Project PKS Instance | 只读校验、重复检查和关键词检索 |
| `check` | `tools/quality/pks_check.py` | 产品仓库或 Project PKS Instance | 只读产品/实例检查；底层结果中的 Skipped / Blocked 不得被改写为 Passed |

注册项包含稳定 Tool ID、中文名称、说明、固定入口、作用范围、副作用、执行前置检查及确认责任说明。参数契约继续由底层脚本的 argparse 定义；通过 Runtime 的 `run <tool> --help` 原样查看底层帮助。

## 4. 明确不纳入第一版的入口

以下能力保持现有独立命令，不进入通用 Runtime 执行注册表：

- `init`：项目接入与初始化编排。
- `doctor`：本机 Python / Git / 依赖与产品文件诊断。
- `agent check`：Workspace 到 Instance 的只读入口链诊断。
- `safety delete-check`：高风险删除操作的只读预检。
- `instance upgrade`：带独立预览、备份及授权语义的受控升级。
- `repo`：Repository 生命周期管理。
- `runtime bind`：共享 Product Runtime 本机路径绑定。
- B0 / B1 / B2、索引、ID、知识演进、Candidate 晋升及其他内部维护脚本：继续由现有工作流或维护入口按原设计调用，不因“统一”而开放任意执行。

未来是否扩展注册表必须基于真实使用价值和独立安全审查，不自动扫描 `tools/` 并暴露全部文件。

## 5. CLI 契约

新增：

```powershell
# 查看固定允许列表
python pks.py runtime list
python pks.py runtime list --json

# 查询工具能力与底层 argparse 参数契约（不执行工作流）
python pks.py runtime describe route --json
python pks.py runtime describe bug create --json

# 检查注册表、固定入口文件及路径边界
python pks.py runtime check
python pks.py runtime check --json

# 执行允许列表内的工具；参数原样转发给底层脚本
python pks.py runtime run route --instance "D:/Projects/App/project-pks" --request "任务描述"
python pks.py runtime run bug --help
python pks.py runtime run feature --help
python pks.py runtime run knowledge --help
python pks.py runtime run check all --instance "D:/Projects/App/project-pks"

# 需要单个 JSON 执行结果包装时，将 Runtime 自身的 --json 放在 Tool ID 之前
python pks.py runtime run --json route --instance "D:/Projects/App/project-pks" --request "任务描述"
```

约束：

- `runtime list` 仅展示静态注册项，不自动扫描目录或执行工具。
- `runtime check` 只检查注册表完整性、脚本普通文件属性、固定目录边界；不执行工作流，不声称检查 Agent Harness。
- `runtime run` 仅接受注册表中的 Tool ID；底层参数不被 Runtime 重新解释。
- 未指定 Runtime `--json` 时，底层标准输入/输出/错误流保持继承，交互体验和历史命令一致。
- 指定 Runtime `--json` 时，Runtime 捕获底层 stdout / stderr，并输出统一 JSON 封装；不改变底层退出码。
- JSON 结果不回显原始参数，避免把可能包含本机路径或敏感值的参数重复写入日志。

## 6. 工具注册与执行契约

注册表是静态、只读的产品代码常量。每项至少描述：

- `tool_id`：稳定唯一 ID；
- `label` / `description`：面向用户的名称和说明；
- `entry_point`：相对于 Product Root 的固定脚本路径；
- `scope`：Workspace、Instance 或 Product；
- `side_effects`：只读或按子命令受控写入；
- `preflight`：执行前检查责任；
- `confirmation`：用户授权由哪个既有底层门禁负责。

执行流程：

1. 通过 Tool ID 查找静态注册项；未知 ID 以参数错误退出，不执行任何程序。
2. 验证入口路径是注册表允许的相对路径，不含绝对路径或 `..`；入口文件必须存在、是普通文件、不是符号链接，解析后仍位于产品 `tools/` 目录内。
3. 以参数数组执行：`[sys.executable, absolute_script_path, *forwarded_args]`，`cwd=Product Root`，`shell=False`。
4. 不自动安装依赖，不自动确认，不重试其他脚本，不执行用户提供的路径。
5. 原样返回底层非零退出码。启动失败返回产品统一内部错误退出码。
6. Runtime JSON 包装只描述本次调用的 Tool ID、入口、完成状态、退出码及底层输出，不更改底层工具业务结果。

## 7. 退出码与结果

- 工具发现/检查：成功为 `0`，工具 ID / 参数错误为 `2`，注册表或入口异常为安全阻断 `4`。
- 工具执行：原样返回底层脚本退出码；Runtime 无权重新解释 BUG / Feature / Checker 的业务状态。
- JSON 执行包装保留数字 `exit_code`；仅描述进程是否以 0 退出，不把底层业务状态合并或美化。

## 8. 向后兼容

- `pks.py workflow bug|feature|route|knowledge|check ...` 参数和行为保持兼容。
- 旧 `workflow` 命令内部调用与 `runtime run` 相同的固定工具注册表和执行函数，避免两套分发逻辑。
- `runtime bind` 的参数、写入边界和输出语义不变。
- 所有原有底层脚本可继续由维护者直接运行；Runtime 不强制修改底层脚本入口。

## 9. Agent 侧实际采用与受管规则同步

Runtime 的目标使用者包括 Agent，不能只在 CLI 和开发者文档中提供命令。实例固定规则必须同步约定五个注册工具的调用方式：

- 更新 `core/agent-system/CORE-RULES.md` 与 `templates/instance/agent-system/CORE-RULES.md`，明确读取本机 `product_root` 后，通过 `pks.py runtime run <Tool ID>` 调用五个注册工具。
- 更新 `core/retrieval/TASK-ROUTING.md` 与 `templates/instance/retrieval/TASK-ROUTING.md`，路由通过 `runtime run route`，BUG 工作流通过 `runtime run bug`；其余已注册工具使用相同契约。
- Core 源文件与 Instance 安装模板必须保持字节级一致；现有底层工作流参数、准入、状态门禁、授权和退出码语义不变。
- 非注册工具（例如候选知识晋升、知识演进、专用初始化或生命周期操作）继续使用各自规则明确指定的独立命令，不允许通过 Runtime 任意执行。

## 10. 第一版验收标准

1. Runtime 仅公开五个明确批准的 Tool ID；未知 ID 和路径穿越不能执行。
2. 注册表重复 ID、入口文件缺失、符号链接、Junction / Reparse Point、越界路径均被检测并安全阻断。
3. `list` 与 `check` 的 JSON 结构稳定、可解析。
4. `run` 使用参数数组和 `shell=False`，工作目录固定为 Product Root；不注入用户确认或自动重试。
5. `runtime run --json` 输出包含退出码和 stdout / stderr，且不泄漏原始 argv。
6. 旧 `workflow` 命令完整兼容并复用相同执行器。
7. Agent 侧 CORE-RULES / TASK-ROUTING 与各自 Instance 模板保持一致，并指导五个注册工具通过 Runtime 调用。
8. 原有初始化、Agent 入口、删除安全、Instance Upgrade、Repository 生命周期和五类工作流的回归测试全部通过。
9. Product self-check、Linux 全量 CI、Windows Runtime 专项 Runner 与 Windows 路径 / CLI 回归通过；中文文档与产品发行清单同步更新。

## 11. 非目标

第一版不提供常驻 Runtime 服务、任意 Shell/Python 命令执行、动态插件加载、远程执行、任务队列、并发调度、自动授权、自动重试或独立业务逻辑实现。
