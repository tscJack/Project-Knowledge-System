"""Argument parser construction for the PKS command-line interface.

This module owns command names, arguments, aliases and help text only.
Command implementations remain in the compatibility entry point and are
injected as handlers, keeping parser construction independent of runtime logic.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Mapping


def build_parser(
    *,
    handlers: Mapping[str, Callable[..., int]],
    workflow_tool_ids: Iterable[str],
    runtime_tool_ids: Iterable[str],
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pks.py",
        description="PKS 简化项目接入与自动初始化 CLI（普通开发者入口）",
        epilog="示例：python pks.py init   /   python pks.py doctor",
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser(
        "init", help="交互式初始化：验证 Git URL → Clone → 创建 Project PKS Instance → 生成最小 Profile → 校验",
        description="简化项目接入：交互模式先选择代码来源和仓库结构，再填写必要信息；"
                    "非交互模式通过参数明确提供配置。PKS 自动完成 Clone、"
                    "Project PKS Instance 创建（B0）、最小 Project Profile（B1）和最终校验。",
    )
    p_init.add_argument("--workspace", metavar="PATH", help="Workspace 根目录（默认：启动 init 时的当前终端工作目录）")
    p_init.add_argument("--instance-path", metavar="PATH",
                        help="Project PKS Instance 独立目录（默认 <Workspace>/project-pks；"
                             "可位于 Workspace 外部或不同盘符）")
    p_init.add_argument("--backend", metavar="URL", help="后端 Git URL")
    p_init.add_argument("--backend-branch", metavar="BRANCH",
                        help="后端仓库目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--frontend", metavar="URL", help="前端 Git URL")
    p_init.add_argument("--frontend-branch", metavar="BRANCH",
                        help="前端仓库目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--app", metavar="URL", help="单仓库 / Monorepo Git URL（前后端都为空时必填其一）")
    p_init.add_argument("--app-branch", metavar="BRANCH",
                        help="单仓库 / Monorepo 目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--repo", metavar="ID=URL", action="append", default=[],
                        help="附加仓库（可多次，如 --repo docs=https://host/org/docs.git）")
    p_init.add_argument("--local-repo", metavar="ID=PATH", action="append", default=[],
                        help="已有本地 Git 仓库（可多次，如 --local-repo backend=D:\\Projects\\App\\backend）；"
                             "与远端 URL 参数互斥，不 Clone、不移动源码")
    p_init.add_argument("--repo-branch", metavar="ID=BRANCH", action="append", default=[],
                        help="指定仓库目标代码分支（可多次，如 --repo-branch docs=develop）；--resume 时可修正尚未 Clone / 放置的仓库分支")
    p_init.add_argument("--verbose", action="store_true",
                        help="详细模式：展示每项校验详情、子脚本原始技术输出与完整错误信息")
    p_init.add_argument("--project-name", help="项目展示名称（可选，默认从 Workspace / 仓库名推导）")
    p_init.add_argument("--project-id", metavar="SLUG",
                        help="稳定 Project ID（可选，自动生成；纯中文名会用稳定哈希后备并提示）")
    p_init.add_argument("--dry-run", action="store_true",
                        help="只做本地输入与路径计划检查；不访问网络、不创建 .venv、不安装依赖、不写入任何文件")
    p_init.add_argument("--non-interactive", action="store_true",
                        help="非交互模式（IDE / Agent / 自动化）：不询问输入；必须提供 --workspace、仓库来源和 --yes")
    p_init.add_argument("--yes", action="store_true",
                        help="显式授权计划执行（非交互模式必需；交互模式用于跳过确认提问）")
    p_init.add_argument("--resume", action="store_true",
                        help="从 <workspace>/.pks-init/state.json 恢复未完成的初始化")
    p_init.add_argument("--reconfigure", action="store_true",
                        help="对已初始化 Workspace 修改配置：展示差异计划并重新确认"
                             "（首版仅自动应用新增仓库；路径移动仅展示人工计划）")
    p_init.set_defaults(func=handlers["cmd_init"])

    p_doc = sub.add_parser(
        "doctor", help="检查 Python / Git / PyYAML / jsonschema 与产品必要文件（只读，不安装）",
        description="诊断本机环境与产品仓库完整性；不更改任何用户环境。")
    p_doc.set_defaults(func=handlers["cmd_doctor"])

    p_agent = sub.add_parser(
        "agent", help="Agent 入口诊断（只读检查 Workspace 指针与 Instance 规则文件）"
    )
    agent_sub = p_agent.add_subparsers(dest="agent_command")
    p_agent_check = agent_sub.add_parser(
        "check", help="检查 Workspace → Instance → 固定规则文件的入口链；不修改文件"
    )
    p_agent_check.add_argument("--workspace", required=True, metavar="PATH",
                               help="已初始化项目的 Workspace 根目录")
    p_agent_check.add_argument("--json", action="store_true",
                               help="输出机器可读 JSON；Harness 实际加载状态始终标记为未验证")
    p_agent_check.set_defaults(func=handlers["cmd_agent_check"])

    p_workflow = sub.add_parser(
        "workflow", help="统一调用 BUG / Feature / Route / Knowledge / Check 脚本"
    )
    p_workflow.add_argument(
        "workflow_tool", choices=sorted(workflow_tool_ids),
        help="bug / feature / route / knowledge / check"
    )
    p_workflow.add_argument(
        "workflow_args", nargs=argparse.REMAINDER,
        help="传递给对应底层脚本的原始参数；参数说明使用 workflow <工具> --help"
    )
    p_workflow.set_defaults(func=handlers["cmd_workflow"])

    p_safety = sub.add_parser(
        "safety", help="文件删除安全检查（只读预检，不执行删除）"
    )
    safety_sub = p_safety.add_subparsers(dest="safety_command")
    p_delete_check = safety_sub.add_parser(
        "delete-check", help="检查删除路径、任务范围、关键文件、递归内容与 Git 状态"
    )
    p_delete_check.add_argument("--instance", required=True, metavar="PATH",
                                help="Project PKS Instance 绝对路径")
    p_delete_check.add_argument("--scope", required=True, metavar="PATH",
                                help="本次任务允许操作的具体目录，必须位于 Active Source Repository")
    p_delete_check.add_argument("--target", required=True, action="append", metavar="PATH",
                                help="精确删除目标绝对路径；可重复，不接受通配符")
    p_delete_check.add_argument("--recursive", action="store_true",
                                help="明确表示目标包含目录递归删除；仍需用户授权")
    p_delete_check.add_argument("--json", action="store_true",
                                help="输出机器可读 JSON；命令仍然只读")
    p_delete_check.set_defaults(func=handlers["cmd_safety_delete_check"])

    p_instance = sub.add_parser(
        "instance", help="Project PKS Instance 管理（upgrade）"
    )
    instance_sub = p_instance.add_subparsers(dest="instance_command")
    p_upgrade = instance_sub.add_parser(
        "upgrade", help="受控升级 Instance 中的 PKS 受管文件（默认只读预检）"
    )
    p_upgrade.add_argument("--instance", required=True, metavar="PATH",
                           help="Project PKS Instance 绝对或相对路径")
    p_upgrade.add_argument("--yes", action="store_true",
                           help="确认执行升级；不提供时只预览，不写入")
    p_upgrade.add_argument("--accept-managed", action="append", default=[], metavar="PATH",
                           help="逐文件明确接受覆盖本地修改或缺少历史基线的受管文件；可重复")
    p_upgrade.add_argument("--show-diff", action="store_true",
                           help="显示全部受影响受管文件的差异")
    p_upgrade.add_argument("--diff-file", metavar="PATH",
                           help="只显示指定受管文件的差异")
    p_upgrade.add_argument("--details", action="store_true",
                           help="显示完整文件处理清单")
    p_upgrade.set_defaults(func=handlers["cmd_instance_upgrade"])

    p_runtime = sub.add_parser(
        "runtime", help="受控 Runtime 工具发现、检查、执行与本机绑定"
    )
    runtime_sub = p_runtime.add_subparsers(dest="runtime_command")

    p_runtime_list = runtime_sub.add_parser(
        "list", help="列出静态注册的 Runtime 工具（不扫描或执行脚本）"
    )
    p_runtime_list.add_argument("--json", action="store_true",
                                help="输出机器可读工具目录")
    p_runtime_list.set_defaults(func=handlers["cmd_runtime_list"])

    p_runtime_check = runtime_sub.add_parser(
        "check", help="只读检查 Runtime 注册表和固定脚本入口"
    )
    p_runtime_check.add_argument("--json", action="store_true",
                                 help="输出机器可读检查结果")
    p_runtime_check.set_defaults(func=handlers["cmd_runtime_check"])

    p_runtime_describe = runtime_sub.add_parser(
        "describe", help="查询工具能力与底层 CLI 参数契约（不执行工作流）"
    )
    p_runtime_describe.add_argument(
        "runtime_tool", choices=sorted(runtime_tool_ids), help="静态注册的 Tool ID"
    )
    p_runtime_describe.add_argument(
        "subcommand", nargs="?", help="仅 bug / feature 支持子命令级帮助查询"
    )
    p_runtime_describe.add_argument(
        "--json", action="store_true", help="输出机器可读能力与参数契约"
    )
    p_runtime_describe.set_defaults(func=handlers["cmd_runtime_describe"])

    p_runtime_run = runtime_sub.add_parser(
        "run", help="执行静态允许列表中的工具；底层参数原样转发"
    )
    p_runtime_run.add_argument("--json", action="store_true",
                               help="以 JSON 包装本次执行结果（需放在 Tool ID 前）")
    p_runtime_run.add_argument(
        "runtime_tool", choices=sorted(runtime_tool_ids),
        help="工具 ID：bug / check / feature / knowledge / route",
    )
    p_runtime_run.add_argument(
        "runtime_args", nargs=argparse.REMAINDER,
        help="原样传递给底层脚本的参数",
    )
    p_runtime_run.set_defaults(func=handlers["cmd_runtime_run"])

    p_bind = runtime_sub.add_parser(
        "bind", help="绑定当前产品源码库；只更新 Instance 本机 product_root 定位"
    )
    p_bind.add_argument("--instance", required=True, metavar="PATH",
                        help="Project PKS Instance 绝对或相对路径")
    p_bind.add_argument("--workspace", metavar="PATH",
                        help="仅在旧 Instance 缺少 workspace_root 且无法从旧配置推导时提供")
    p_bind.add_argument("--dry-run", action="store_true",
                        help="只展示绑定计划，不写入")
    p_bind.add_argument("--yes", action="store_true",
                        help="显式授权写入；非交互环境必需")
    p_bind.set_defaults(func=handlers["cmd_runtime_bind"])

    p_repo = sub.add_parser(
        "repo", help="Repository 生命周期管理（list / inspect / remove / move / restore / reconcile）",
        description="以稳定 repository_id 管理 Repository 与当前 Project PKS Instance 的关联生命周期；"
                    "Remove 只解除关联，不删除源码目录或 Git 数据。")
    p_repo.set_defaults(func=handlers["cmd_repo"])
    rsub = p_repo.add_subparsers(dest="repo_command")

    p = rsub.add_parser("list", help="只读列出 Active / Pending Revalidation / Retired Repository")
    p.add_argument("--workspace", required=True)

    p = rsub.add_parser("inspect", help="只读查看单个 Repository 的路径、Git、Profile 事实与历史引用")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)

    p = rsub.add_parser("remove", help="解除 Repository 与当前实例的关联（Retired）；不删除源码或 Git")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--reason", default="", help="移除原因（非交互执行必填）")
    p.add_argument("--dry-run", action="store_true", help="仅展示影响分析与变更计划，不写入")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--allow-empty-project", action="store_true",
                   help="显式允许移除最后一个 Active Repository（空项目）")
    p.add_argument("--confirm-unclassified-work", action="store_true",
                   help="显式确认已知晓未归属活动 Feature/BUG（归属无法确定）后继续 Remove")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需，值必须等于 --id）")

    p = rsub.add_parser("move", help="更新 Repository 路径映射（Move / Rebind），保持 Repository ID 不变")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--path", required=True, help="新的相对路径（可移植，不移动源码目录本身）")
    p.add_argument("--base", choices=["workspace", "instance"], default="workspace")
    p.add_argument("--dry-run", action="store_true", help="仅展示计划，不写入、不执行 B1")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需）")
    p.add_argument("--confirm-same-repo", "--confirm-same-repository",
                   dest="confirm_same_repo", action="store_true",
                   help="旧路径不可访问或无法比对 Remote 时，显式确认仍为同一 Repository")

    p = rsub.add_parser("restore", help="恢复已 Retired 的 Repository（保持原 ID，经 B1 重新核验后恢复 Active）")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--path", required=True, help="恢复后的相对路径")
    p.add_argument("--base", choices=["workspace", "instance"], default="workspace")
    p.add_argument("--reason", default="", help="可选：恢复说明")
    p.add_argument("--dry-run", action="store_true", help="仅展示计划，不写入、不执行 B1")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需，确认原 Repository 身份）")
    p.add_argument("--confirm-same-repo", "--confirm-same-repository",
                   dest="confirm_same_repo", action="store_true",
                   help="显式确认目标为原 Repository（身份无法自动比对时）")

    p = rsub.add_parser("reconcile", help="只读检查 Config/Profile 生命周期、路径、Git Root 与历史引用一致性")
    p.add_argument("--workspace", required=True)
    return parser

