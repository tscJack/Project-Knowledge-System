# -*- coding: utf-8 -*-
"""PKS Runtime 的静态工具注册与受控执行层（仅 Python 标准库）。"""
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


# 这是唯一公开工具允许列表。禁止从 scripts/ 自动扫描并开放脚本。
TOOL_REGISTRY: tuple[RuntimeTool, ...] = (
    RuntimeTool(
        "route", "任务路由", "生成最小任务路由与检索计划。",
        "scripts/route_task.py", "Project PKS Instance",
        "默认只读；仅显式传入底层 --out 时持久化 Route Result。",
        "检查固定脚本入口存在且位于产品 scripts 目录。",
        "无需额外授权；持久化必须由调用者显式传入底层 --out。",
    ),
    RuntimeTool(
        "bug", "BUG 工作流", "执行 BUG 记录、证据、状态门禁与收尾。",
        "scripts/bug_workflow.py", "Project PKS Instance",
        "按所选子命令执行；可能写入 BUG 记录或状态。",
        "检查固定脚本入口；具体业务准入由 BUG Workflow 负责。",
        "沿用 BUG Workflow 既有准入、状态和风险门禁；Runtime 不注入确认参数。",
    ),
    RuntimeTool(
        "feature", "Feature 工作流", "执行 Feature、TASKS、AC 与生命周期门禁。",
        "scripts/feature_workflow.py", "Project PKS Instance",
        "按所选子命令执行；可能写入 Feature 与任务记录。",
        "检查固定脚本入口；具体业务门禁由 Feature Workflow 负责。",
        "沿用 Feature Workflow 既有准入、状态和风险门禁；Runtime 不注入确认参数。",
    ),
    RuntimeTool(
        "knowledge", "Knowledge 检查", "校验、查重和搜索 Canonical Knowledge。",
        "scripts/knowledge_check.py", "Project PKS Instance",
        "只读检查与关键词检索。",
        "检查固定脚本入口；实例参数由底层脚本验证。",
        "只读；不创建、不提升、不修改知识记录。",
    ),
    RuntimeTool(
        "check", "实例与产品检查", "运行 PKS 产品资产或 Instance Checker。",
        "scripts/pks_check.py", "Product / Project PKS Instance",
        "只读检查；底层结果区分 Passed、Failed、Skipped 与 Blocked。",
        "检查固定脚本入口；产品或实例参数由底层 Checker 验证。",
        "只读；Runtime 不重写检查状态或结果。",
    ),
)

TOOL_BY_ID = {tool.tool_id: tool for tool in TOOL_REGISTRY}
_TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")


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
    scripts_root = root / "scripts"
    try:
        scripts_is_reparse = _is_reparse_point(scripts_root)
    except FileNotFoundError:
        scripts_is_reparse = False
    except OSError as exc:
        return f"无法安全检查产品 scripts 目录：{exc.__class__.__name__}"
    if scripts_is_reparse:
        return "产品 scripts 目录是符号链接 / Junction / Reparse Point，已阻断"
    try:
        if not scripts_root.is_dir():
            return "产品 scripts 目录不存在或不是目录"
    except OSError as exc:
        return f"无法安全验证产品 scripts 目录：{exc.__class__.__name__}"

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
    if len(rel.parts) != 2 or rel.parts[0] != "scripts":
        return "注册入口必须直接位于产品 scripts 目录下"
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
        resolved_scripts = scripts_root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)
        resolved_candidate.relative_to(resolved_scripts)
    except (OSError, ValueError):
        return "注册脚本解析后越出产品 scripts 目录"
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
        message = f"[阻断] Runtime 工具 {tool_id} 不可用：{entry_problem}"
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
            f"{exc.__class__.__name__}: {exc}"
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
