# -*- coding: utf-8 -*-
"""只读检查 Workspace → Instance → 固定规则文件的 Agent 入口链。

命令契约仍由 pks.py / pks_cli_parser.py 维护。本模块通过显式运行时上下文
复用 CLI 的依赖，避免 CLI 以 __main__ 启动时再次导入第二份 pks.py。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


_CONTEXT_NAMES = (
    "EXIT_BLOCKED",
    "EXIT_OK",
    "agent_entry_is_linked",
    "claude_entry_delegates_to_agents",
    "ensure_runtime_imports",
    "out",
    "ui",
    "validate_against",
)


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 运行时依赖；每次分发刷新以保留测试钩子。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Agent Entry Check CLI context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run(args, context: dict) -> int:
    """使用当前 pks.py 运行时上下文执行只读 Agent 入口诊断。"""
    _bind_context(context)
    return cmd_agent_check(args)


# ---------------------------------------------------------------- Agent 入口诊断（只读）
def cmd_agent_check(args) -> int:
    """只读检查 Workspace → Instance → 固定规则文件的 Agent 入口链。"""
    import json

    ensure_runtime_imports()
    import yaml
    workspace = Path(os.path.expandvars(str(args.workspace))).expanduser().resolve()
    checks: list[dict[str, str]] = []
    instance_path = ""

    def add(name: str, status: str, detail: str = "") -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    def finish() -> int:
        blocked = any(item["status"] == "blocked" for item in checks)
        report = {
            "status": "blocked" if blocked else "passed",
            "workspace": str(workspace),
            "instance": instance_path,
            "harness_runtime_status": "not_verifiable",
            "checks": checks,
            "note": (
                "本命令只读检查磁盘上的入口、指针、配置与规则文件；"
                "无法证明当前 Agent / Harness 已实际读取这些文件。"
            ),
        }
        if getattr(args, "json", False):
            out(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            out(ui.section("Agent 入口检查（只读）", stream=sys.stdout))
            out(f"  Workspace：{workspace}")
            out(f"  PKS 实例 ：{instance_path or '（无法定位）'}")
            out("")
            labels = {
                "passed": "[通过]",
                "warning": "[提示]",
                "blocked": "[阻断]",
                "not_configured": "[未配置]",
            }
            for item in checks:
                suffix = f" — {item['detail']}" if item["detail"] else ""
                out(f"  {labels.get(item['status'], '[信息]')} {item['name']}{suffix}")
            out("")
            out("  Harness 实际加载状态：未验证")
            out("  本检查不能证明当前 Agent / Harness 已读取上述文件。")
            out("  如结果通过，请在目标 Workspace 根目录重新打开 Agent，"
                "再用一个真实任务确认入口已被加载。")
            out("")
        return EXIT_BLOCKED if blocked else EXIT_OK

    if not workspace.is_dir():
        add("Workspace 目录", "blocked", "目录不存在或不可访问")
        return finish()
    add("Workspace 目录", "passed", str(workspace))

    pointer_path = workspace / ".pks-workspace.yaml"
    if pointer_path.is_symlink() or not pointer_path.is_file():
        add("Workspace 指针", "blocked",
            "缺少普通文件 .pks-workspace.yaml，或该文件是符号链接")
        return finish()
    try:
        pointer = yaml.safe_load(pointer_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        add("Workspace 指针", "blocked",
            f"YAML 无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    if not isinstance(pointer, dict):
        add("Workspace 指针", "blocked", "内容必须是 YAML Mapping")
        return finish()

    pointer_errors = validate_against(pointer, "workspace-pointer.schema.json")
    if pointer_errors:
        add("Workspace 指针 Schema", "blocked", "; ".join(pointer_errors[:3]))
        return finish()
    add("Workspace 指针 Schema", "passed")

    raw_instance = str(pointer.get("pks_instance_path") or "").strip()
    candidate = Path(os.path.expandvars(raw_instance)).expanduser()
    if not candidate.is_absolute():
        add("Instance 路径", "blocked", "指针路径不是当前平台可解析的绝对路径")
        return finish()
    instance = candidate.resolve()
    instance_path = str(instance)
    if not instance.is_dir():
        add("Instance 目录", "blocked", f"指针目标不存在或不可访问：{instance}")
        return finish()
    add("Instance 目录", "passed", instance_path)

    config_path = instance / ".pks" / "config.yaml"
    if config_path.is_symlink() or not config_path.is_file():
        add("Instance Config", "blocked", "缺少普通文件 .pks/config.yaml")
        return finish()
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        add("Instance Config", "blocked",
            f"YAML 无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    if not isinstance(config, dict):
        add("Instance Config", "blocked", "内容必须是 YAML Mapping")
        return finish()
    config_errors = validate_against(config, "config.schema.json")
    if config_errors:
        add("Instance Config Schema", "blocked", "; ".join(config_errors[:3]))
        return finish()
    add("Instance Config Schema", "passed")

    required_instance_files = (
        ("Instance AGENTS.md", Path("AGENTS.md")),
        ("CORE-RULES.md", Path("agent-system/CORE-RULES.md")),
        ("CONTEXT-POLICY.md", Path("agent-system/CONTEXT-POLICY.md")),
        ("TASK-ROUTING.md", Path("retrieval/TASK-ROUTING.md")),
    )
    for label, relative in required_instance_files:
        target = instance / relative
        if target.is_symlink() or not target.is_file():
            add(label, "blocked", f"缺少普通文件：{target}")
        else:
            add(label, "passed")

    instance_agent_path = instance / "AGENTS.md"
    if not instance_agent_path.is_file() or instance_agent_path.is_symlink():
        return finish()
    try:
        instance_agent_text = instance_agent_path.read_text(
            encoding="utf-8").replace("\\", "/").casefold()
    except Exception as exc:  # noqa: BLE001
        add("Instance AGENTS.md 可读性", "blocked",
            f"无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    required_refs = (
        "agent-system/core-rules.md",
        "agent-system/context-policy.md",
        "retrieval/task-routing.md",
    )
    missing_refs = [item for item in required_refs if item not in instance_agent_text]
    if missing_refs:
        add("Instance 固定规则引用", "blocked",
            "入口未引用：" + "、".join(missing_refs))
    else:
        add("Instance 固定规则引用", "passed")

    entry_mode = (config.get("workspace") or {}).get(
        "agent_entry_mode", "workspace-root")
    expects_workspace_entry = entry_mode == "workspace-root"
    workspace_agents = workspace / "AGENTS.md"
    workspace_agent_text = ""
    workspace_entry_linked = False
    if workspace_agents.is_symlink() or not workspace_agents.is_file():
        if expects_workspace_entry:
            add("Workspace AGENTS.md", "blocked",
                "当前入口模式要求 Workspace 根 AGENTS.md，但文件缺失或不是普通文件")
        else:
            add("Workspace AGENTS.md", "not_configured",
                f"当前入口模式为 {entry_mode}，不要求 Workspace 根 AGENTS.md")
    else:
        try:
            workspace_agent_text = workspace_agents.read_text(
                encoding="utf-8").replace("\\", "/")
        except Exception as exc:  # noqa: BLE001
            status = "blocked" if expects_workspace_entry else "warning"
            add("Workspace AGENTS.md", status,
                f"无法读取：{exc.__class__.__name__}: {exc}")

    if workspace_agent_text:
        linked = agent_entry_is_linked(workspace_agent_text)
        if linked:
            workspace_entry_linked = True
            add(
                "Workspace AGENTS.md → Instance 定位",
                "passed",
                "检测到明确的 Workspace 指针 → Instance AGENTS.md 定位链",
            )
        elif expects_workspace_entry:
            add(
                "Workspace AGENTS.md → Instance 定位",
                "blocked",
                "文件已保留，但未检测到可执行的完整定位链；仅提到目录名、指针文件名、注释或代码示例不算接入。请人工合并，不要覆盖原文件",
            )
        else:
            add(
                "Workspace AGENTS.md → Instance 定位",
                "warning",
                f"当前入口模式为 {entry_mode}；Workspace 文件未包含有效定位链，已保留且不作为入口",
            )

    claude_path = workspace / "CLAUDE.md"
    if claude_path.is_symlink():
        add("Workspace CLAUDE.md", "warning", "是符号链接，未跟随读取")
    elif not claude_path.exists():
        add("Workspace CLAUDE.md", "not_configured",
            "可选；仅在使用 Claude Code 时需要 Workspace 级入口")
    elif not claude_path.is_file():
        add("Workspace CLAUDE.md", "warning", "不是普通文件，未能验证")
    else:
        try:
            claude_text = claude_path.read_text(
                encoding="utf-8").replace("\\", "/").casefold()
            claude_linked = (
                (claude_entry_delegates_to_agents(claude_text) and workspace_entry_linked)
                or agent_entry_is_linked(claude_text)
            )
            add("Workspace CLAUDE.md",
                "passed" if claude_linked else "warning",
                "已引用 AGENTS.md / Instance" if claude_linked
                else "未检测到有效的 PKS Workspace 入口引用；Claude Code 可能无法进入 PKS")
        except Exception as exc:  # noqa: BLE001
            add("Workspace CLAUDE.md", "warning",
                f"无法读取：{exc.__class__.__name__}: {exc}")

    pointer_entry_status = pointer.get("agent_entry_status")
    if (pointer_entry_status in ("created", "already_linked")
            and expects_workspace_entry and not workspace_entry_linked):
        add(
            "指针记录的入口状态",
            "blocked",
            "指针声称 Agent 入口已接入，但 Workspace AGENTS.md 未形成有效定位链",
        )
    elif pointer_entry_status == "pending":
        add("指针记录的入口状态", "warning",
            "Workspace 指针仍处于 pending；请确认初始化是否完整结束")
    elif pointer_entry_status == "needs_manual_merge":
        if expects_workspace_entry:
            add("指针记录的入口状态", "warning",
                "Workspace 入口需要人工合并；请结合上面的文件检查结果确认")
        else:
            add("指针记录的入口状态", "not_configured",
                f"当前入口模式为 {entry_mode}，不依赖 Workspace 根入口")
    elif pointer_entry_status == "manual":
        add("指针记录的入口状态", "not_configured",
            "用户已选择不接入 Workspace 级 Agent 入口")
    return finish()
