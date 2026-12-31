# -*- coding: utf-8 -*-
"""PKS Runtime 的工具注册、CLI 绑定与受控执行能力。"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 4


@dataclass(frozen=True)
class RuntimeTool:
    tool_id: str
    label: str
    description: str
    entry_point: str
    scope: str
    side_effects: str
    preflight: str
    confirmation: str


# 这是唯一公开工具允许列表。禁止从 tools/ 自动扫描并开放脚本。
TOOL_REGISTRY: tuple[RuntimeTool, ...] = (
    RuntimeTool(
        "route", "任务路由", "生成最小任务路由与检索计划。",
        "tools/routing/route_task.py", "Project PKS Instance",
        "默认只读；仅显式传入底层 --out 时持久化 Route Result。",
        "检查固定脚本入口存在且位于产品 tools 目录。",
        "无需额外授权；持久化必须由调用者显式传入底层 --out。",
    ),
    RuntimeTool(
        "bug", "BUG 工作流", "执行 BUG 记录、证据、状态门禁与收尾。",
        "tools/workflows/bug_workflow.py", "Project PKS Instance",
        "按所选子命令执行；可能写入 BUG 记录或状态。",
        "检查固定脚本入口；具体业务准入由 BUG Workflow 负责。",
        "沿用 BUG Workflow 既有准入、状态和风险门禁；Runtime 不注入确认参数。",
    ),
    RuntimeTool(
        "feature", "Feature 工作流", "执行 Feature、TASKS、AC 与生命周期门禁。",
        "tools/workflows/feature_workflow.py", "Project PKS Instance",
        "按所选子命令执行；可能写入 Feature 与任务记录。",
        "检查固定脚本入口；具体业务门禁由 Feature Workflow 负责。",
        "沿用 Feature Workflow 既有准入、状态和风险门禁；Runtime 不注入确认参数。",
    ),
    RuntimeTool(
        "knowledge", "Knowledge 检查", "校验、查重和搜索 Canonical Knowledge。",
        "tools/knowledge/knowledge_check.py", "Project PKS Instance",
        "只读检查与关键词检索。",
        "检查固定脚本入口；实例参数由底层脚本验证。",
        "只读；不创建、不提升、不修改知识记录。",
    ),
    RuntimeTool(
        "check", "实例与产品检查", "运行 PKS 产品资产或 Instance Checker。",
        "tools/quality/pks_check.py", "Product / Project PKS Instance",
        "只读检查；底层结果区分 Passed、Failed、Skipped 与 Blocked。",
        "检查固定脚本入口；产品或实例参数由底层 Checker 验证。",
        "只读；Runtime 不重写检查状态或结果。",
    ),
)

TOOL_BY_ID = {tool.tool_id: tool for tool in TOOL_REGISTRY}
_TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")


_CLI_CONTEXT_NAMES = (
    "PRODUCT_ROOT",
    "_status",
    "ask_confirm",
    "ensure_runtime_imports",
    "git_root_of",
    "out",
    "same_path",
    "stdin_is_tty",
    "ui",
    "validate_against",
    "_today_iso",
)


def _bind_cli_context(context: dict) -> None:
    """绑定当前 pks.py 运行时依赖；每次命令分发刷新以保留测试钩子。"""
    missing = [name for name in _CLI_CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Runtime CLI context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CLI_CONTEXT_NAMES})


class RuntimeExecutionError(RuntimeError):
    """Runtime 无法启动已注册工具。"""


def list_tools() -> list[dict[str, str]]:
    """返回不含本机绝对路径的静态工具目录。"""
    return [asdict(tool) for tool in TOOL_REGISTRY]



def _is_reparse_point(path: Path) -> bool:
    """识别 Symbolic Link / Junction / Windows Reparse Point。

    检查错误由调用方区分处理：只有明确不存在才按缺失路径处理；
    权限或 I/O 错误必须 fail closed，不能误判为普通文件系统对象。
    """
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _entry_error(product_root: Path, tool: RuntimeTool) -> str | None:
    try:
        root = Path(product_root).resolve()
    except OSError as exc:
        return f"无法安全解析产品根目录：{exc.__class__.__name__}"
    tools_root = root / "tools"
    try:
        tools_is_reparse = _is_reparse_point(tools_root)
    except FileNotFoundError:
        tools_is_reparse = False
    except OSError as exc:
        return f"无法安全检查产品 tools 目录：{exc.__class__.__name__}"
    if tools_is_reparse:
        return "产品 tools 目录是符号链接 / Junction / Reparse Point，已阻断"
    try:
        if not tools_root.is_dir():
            return "产品 tools 目录不存在或不是目录"
    except OSError as exc:
        return f"无法安全验证产品 tools 目录：{exc.__class__.__name__}"

    raw = tool.entry_point
    if not isinstance(raw, str) or not raw or "\\" in raw:
        return "注册入口必须是规范的相对 POSIX 路径"
    raw_parts = raw.split("/")
    rel = PurePosixPath(raw)
    if (
        rel.is_absolute()
        or any(part in ("", ".", "..") for part in raw_parts)
        or any(part in ("", ".", "..") for part in rel.parts)
    ):
        return "注册入口包含绝对路径或路径穿越"
    if len(rel.parts) != 3 or rel.parts[0] != "tools":
        return "注册入口必须直接位于产品 tools 目录下"
    if rel.suffix.lower() != ".py":
        return "Runtime 入口只允许 Python 脚本"

    candidate = root.joinpath(*rel.parts)
    try:
        candidate_is_reparse = _is_reparse_point(candidate)
    except FileNotFoundError:
        candidate_is_reparse = False
    except OSError as exc:
        return f"无法安全检查注册脚本：{exc.__class__.__name__}"
    if candidate_is_reparse:
        return "注册脚本是符号链接 / Junction / Reparse Point，已阻断"
    try:
        if not candidate.is_file():
            return "注册脚本不存在或不是普通文件"
    except OSError as exc:
        return f"无法安全验证注册脚本：{exc.__class__.__name__}"
    try:
        resolved_tools = tools_root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)
        resolved_candidate.relative_to(resolved_tools)
    except (OSError, ValueError):
        return "注册脚本解析后越出产品 tools 目录"
    return None


def check_runtime(product_root: Path, registry: Sequence[RuntimeTool] = TOOL_REGISTRY) -> dict:
    """只读校验工具注册表与每个固定入口，不执行任何工具。"""
    checks: list[dict[str, str]] = []
    ids: set[str] = set()
    duplicate_ids: set[str] = set()

    if not registry:
        checks.append({
            "name": "Tool Registry",
            "status": "blocked",
            "detail": "注册表为空；至少需要一个受控工具",
        })

    for tool in registry:
        if not isinstance(tool.tool_id, str) or not _TOOL_ID_RE.fullmatch(tool.tool_id):
            continue
        if tool.tool_id in ids:
            duplicate_ids.add(tool.tool_id)
        ids.add(tool.tool_id)

    if duplicate_ids:
        for tool_id in sorted(duplicate_ids):
            checks.append({
                "name": f"Tool ID {tool_id}",
                "status": "blocked",
                "detail": "注册表存在重复 Tool ID",
            })

    for tool in registry:
        problems = []
        if not isinstance(tool.tool_id, str) or not _TOOL_ID_RE.fullmatch(tool.tool_id):
            problems.append("Tool ID 格式非法")
        text_fields = (
            tool.label, tool.description, tool.scope, tool.side_effects,
            tool.preflight, tool.confirmation,
        )
        if any(not isinstance(value, str) or not value.strip() for value in text_fields):
            problems.append("名称、说明、作用范围或执行约束字段为空")
        entry_problem = _entry_error(product_root, tool)
        if entry_problem:
            problems.append(entry_problem)
        checks.append({
            "name": f"{tool.tool_id} ({tool.entry_point})",
            "status": "blocked" if problems else "passed",
            "detail": "；".join(problems) if problems else "注册项与固定入口有效",
        })

    blocked = any(item["status"] == "blocked" for item in checks)
    return {
        "status": "blocked" if blocked else "passed",
        "tool_count": len(registry),
        "checks": checks,
    }


def _emit_json(payload: dict) -> None:
    # JSON 管道输出固定 UTF-8；交互式 Windows 控制台保留原生 Unicode 行为。
    try:
        if not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):
        pass
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def execute_tool(
    tool_id: str,
    forwarded_args: Sequence[str],
    product_root: Path,
    *,
    json_output: bool = False,
) -> int:
    """通过静态允许列表执行一个底层工作流，保留其退出码与门禁语义。"""
    tool = TOOL_BY_ID.get(tool_id)
    if tool is None:
        raise KeyError(tool_id)

    try:
        root = Path(product_root).resolve()
    except OSError as exc:
        root = None
        entry_problem = f"无法安全解析产品根目录：{exc.__class__.__name__}"
    else:
        entry_problem = _entry_error(root, tool)
    if entry_problem:
        message = (
            f"[阻断] Runtime 工具 {tool_id} 不可用：{entry_problem}\\n"
            "下一步操作：先在产品仓库根目录运行 `python pks.py runtime check`，"
            "按检查结果恢复固定入口文件或目录权限；复核通过后再重试原命令。\\n"
            "安全说明：本次未执行底层工具；不要改用任意脚本路径绕过 Runtime 静态注册表。"
        )
        if json_output:
            _emit_json({
                "tool_id": tool_id,
                "status": "blocked",
                "entry_point": tool.entry_point,
                "exit_code": EXIT_BLOCKED,
                "stdout": "",
                "stderr": message,
            })
        else:
            print(message, file=sys.stderr)
        return EXIT_BLOCKED

    # root 在上方已成功解析；此处仅使用该已验证的规范路径。
    assert root is not None
    args = list(forwarded_args or [])
    if args[:1] == ["--"]:
        args = args[1:]
    script = root.joinpath(*PurePosixPath(tool.entry_point).parts)
    command = [sys.executable, str(script), *args]
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"

    try:
        if json_output:
            result = subprocess.run(
                command,
                cwd=str(root),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=child_env,
            )
            code = int(result.returncode)
            _emit_json({
                "tool_id": tool_id,
                "status": "completed" if code == EXIT_OK else "failed",
                "entry_point": tool.entry_point,
                "exit_code": code,
                "stdout": result.stdout or "",
                "stderr": result.stderr or "",
            })
            return code

        result = subprocess.run(command, cwd=str(root), shell=False, env=child_env)
        return int(result.returncode)
    except OSError as exc:
        message = (
            f"无法启动 Runtime 工具 {tool_id}："
            f"{exc.__class__.__name__}: {exc}\\n"
            "下一步操作：检查当前 Python 解释器、产品目录访问权限和固定工具文件是否可用；"
            "运行 `python pks.py runtime check` 确认 Runtime 状态。修复后重试原命令。\\n"
            "安全说明：未切换到其他脚本或 Shell 命令，原有工具退出码与执行门禁不变。"
        )
        if json_output:
            _emit_json({
                "tool_id": tool_id,
                "status": "error",
                "entry_point": tool.entry_point,
                "exit_code": EXIT_ERROR,
                "stdout": "",
                "stderr": message,
            })
            return EXIT_ERROR
        raise RuntimeExecutionError(message) from exc



def describe_tool(
    product_root: Path,
    tool_id: str,
    subcommand: str | None = None,
) -> dict:
    """从底层 argparse 获取工具帮助；不复制或维护第二份参数定义。"""
    tool = TOOL_BY_ID.get(tool_id)
    if tool is None:
        raise KeyError(tool_id)
    if subcommand is not None:
        if tool_id not in {"bug", "feature"}:
            raise ValueError(f"工具 {tool_id} 不支持子命令级能力查询")
        if not isinstance(subcommand, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", subcommand):
            raise ValueError("子命令只能使用小写字母、数字和连字符")

    try:
        root = Path(product_root).resolve()
    except OSError as exc:
        raise RuntimeExecutionError(
            f"无法安全解析产品根目录：{exc.__class__.__name__}"
        ) from exc
    entry_problem = _entry_error(root, tool)
    if entry_problem:
        return {
            "status": "blocked",
            "tool": asdict(tool),
            "parameter_contract": {
                "source": "argparse --help",
                "format": "text/plain",
                "scope": "subcommand" if subcommand else "tool",
                "subcommand": subcommand,
                "help_text": "",
            },
            "exit_code": EXIT_BLOCKED,
            "detail": entry_problem,
        }

    script = root.joinpath(*PurePosixPath(tool.entry_point).parts)
    command = [sys.executable, str(script)]
    if subcommand is not None:
        command.append(subcommand)
    command.append("--help")
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        result = subprocess.run(
            command,
            cwd=str(root),
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeExecutionError(
            f"无法读取 Runtime 工具 {tool_id} 的参数契约：{exc.__class__.__name__}"
        ) from exc

    help_text = (result.stdout or result.stderr or "").strip()
    return {
        "status": "available" if result.returncode == 0 else "unavailable",
        "tool": asdict(tool),
        "parameter_contract": {
            "source": "argparse --help",
            "source_of_truth": True,
            "format": "text/plain",
            "scope": "subcommand" if subcommand else "tool",
            "subcommand": subcommand,
            "help_text": help_text,
        },
        "exit_code": int(result.returncode),
    }


def format_check_report(report: dict) -> str:
    rows = ["PKS Runtime 检查", "────────────────────────────────────────"]
    for item in report["checks"]:
        rows.append(
            f"[{item['status'].upper()}] {item['name']} — {item['detail']}"
        )
    rows.append(
        f"结果：{report['status']}；注册工具：{report['tool_count']}"
    )
    return "\n".join(rows)


def run_bind_command(args, context: dict) -> int:
    """把当前产品源码库绑定到指定 Instance；只更新本机 local-paths，不修改项目数据。"""
    _bind_cli_context(context)
    ensure_runtime_imports()
    import yaml
    from pks_paths import (
        PathResolveError, resolve_workspace_root, validate_product_root,
        write_yaml_transactional,
    )

    instance = Path(os.path.expandvars(str(args.instance))).expanduser().resolve()
    config_path = instance / ".pks" / "config.yaml"
    local_paths_path = instance / ".pks" / "local-paths.yaml"
    if not instance.is_dir() or not config_path.is_file():
        _status("blocked", "目标不是有效的 Project PKS Instance",
                f"缺少目录或配置：{config_path}")
        return EXIT_BLOCKED

    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(config, dict):
            raise ValueError(".pks/config.yaml 顶层必须是对象")
        if local_paths_path.exists():
            local_paths = yaml.safe_load(local_paths_path.read_text(encoding="utf-8")) or {}
            if not isinstance(local_paths, dict):
                raise ValueError(".pks/local-paths.yaml 顶层必须是对象")
        else:
            local_paths = {}
    except Exception as exc:  # noqa: BLE001
        _status("blocked", "Instance 本机配置无法解析",
                f"{exc.__class__.__name__}: {exc}")
        return EXIT_BLOCKED

    gitignore = instance / ".gitignore"
    try:
        ignore_lines = {
            line.strip().replace("\\\\", "/")
            for line in gitignore.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        } if gitignore.is_file() else set()
    except OSError as exc:
        _status("blocked", "无法读取 Instance .gitignore", str(exc))
        return EXIT_BLOCKED
    if ".pks/local-paths.yaml" not in ignore_lines:
        _status("blocked", "Instance 未排除本机路径文件，拒绝写入绝对路径",
                "请先在 Instance .gitignore 中加入 .pks/local-paths.yaml，再重新执行绑定。")
        return EXIT_BLOCKED

    # 必须是独立 Git Root；不能把本机路径写进上层业务仓库。
    instance_git_root = git_root_of(instance)
    if instance_git_root is None or not same_path(Path(instance_git_root), instance):
        _status("blocked", "目标 Instance 没有独立 Git 边界",
                "请先确认该目录是独立 Project PKS Instance，不要在业务源码仓库内部绑定。")
        return EXIT_BLOCKED

    # .gitignore 不会停止跟踪已经纳入 Git 的文件；Git check-ignore 默认会排除已跟踪文件。
    ignore_check = subprocess.run(
        ["git", "-C", str(instance), "check-ignore", "-q", "--",
         ".pks/local-paths.yaml"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace",
    )
    if ignore_check.returncode != 0:
        _status("blocked", "本机路径文件未被 Git 实际忽略或已处于跟踪状态",
                "拒绝写入绝对路径；请先确认 .gitignore 规则并解除该文件的 Git 跟踪。")
        return EXIT_BLOCKED

    saved_workspace = local_paths.get("workspace_root")
    if saved_workspace:
        saved_path = Path(os.path.expandvars(str(saved_workspace))).expanduser()
        if not saved_path.is_absolute():
            _status("blocked", "local-paths.yaml 的 workspace_root 不是绝对路径",
                    "本命令只绑定 Product Runtime，不会擅自修改 Workspace 定位。")
            return EXIT_BLOCKED
        workspace = saved_path.resolve()
        if args.workspace and not same_path(
            workspace, Path(os.path.expandvars(args.workspace)).expanduser().resolve()
        ):
            _status("blocked", "指定的 Workspace 与 Instance 已保存的路径不一致",
                    "本命令只绑定 Product Runtime；请先修复 Workspace 定位，避免覆盖本机路径事实。")
            return EXIT_BLOCKED
    else:
        try:
            if args.workspace:
                workspace = Path(os.path.expandvars(args.workspace)).expanduser().resolve()
            else:
                workspace = resolve_workspace_root(instance, config, local_paths)
        except (PathResolveError, OSError, ValueError) as exc:
            _status("blocked", "无法安全确定 Instance 对应的 Workspace",
                    f"{exc}；旧配置可通过 --workspace 显式提供 Workspace 路径。")
            return EXIT_BLOCKED

    if not workspace.is_dir():
        _status("blocked", "Workspace 目录不存在", str(workspace))
        return EXIT_BLOCKED
    product_root = PRODUCT_ROOT.resolve()
    product_errors = validate_product_root(product_root)
    if product_errors:
        _status("blocked", "当前目录不是完整的 PKS Product Runtime",
                "; ".join(product_errors))
        return EXIT_BLOCKED

    old_product_root = str(local_paths.get("product_root") or "").strip()
    out(ui.section("Product Runtime 绑定计划", stream=sys.stdout))
    out(f"  Project PKS Instance：{instance}")
    out(f"  Workspace            ：{workspace}")
    out(f"  当前 Product Runtime ：{old_product_root or '（尚未绑定）'}")
    out(f"  本次绑定目标         ：{product_root}")
    out("  变更范围             ：仅更新 .pks/local-paths.yaml 的 product_root")
    out("  保留                 ：Workspace 路径、项目配置、Profile、工作记录与知识")
    out("  不执行               ：复制产品源码、修改业务源码、覆盖其他 Instance 文件")

    if args.dry_run:
        _status("info", "dry-run", "仅展示绑定计划；未写入任何文件")
        return EXIT_OK
    interactive = stdin_is_tty()
    if interactive and not args.yes:
        if not ask_confirm("确认绑定当前 PKS Product Runtime？[y/N]："):
            out("已取消；未修改 Instance。")
            return EXIT_USAGE
    elif not interactive and not args.yes:
        _status("warning", "非交互模式必须显式提供 --yes；本次未写入")
        return EXIT_USAGE

    updated = dict(local_paths)
    updated.setdefault("schema_version", 1)
    updated["workspace_root"] = str(workspace)
    updated.setdefault("created_at", _today_iso())
    updated["product_root"] = str(product_root)
    errors = validate_against(updated, "local-paths.schema.json")
    if errors:
        _status("blocked", "更新后的 local-paths.yaml 未通过 Schema 校验",
                "; ".join(errors[:3]))
        return EXIT_BLOCKED

    try:
        write_yaml_transactional([(local_paths_path, updated)])
        from pks_paths import resolve_product_root
        resolved = resolve_product_root(instance)
    except Exception as exc:  # noqa: BLE001
        _status("failed", "Product Runtime 绑定失败",
                f"{exc.__class__.__name__}: {exc}")
        return EXIT_ERROR
    if not same_path(resolved, product_root):
        _status("failed", "绑定后的 Product Runtime 路径复核失败",
                f"{resolved} != {product_root}")
        return EXIT_ERROR
    _status("done", "Product Runtime 绑定完成", str(resolved))
    return EXIT_OK
