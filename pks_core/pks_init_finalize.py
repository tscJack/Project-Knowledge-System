# -*- coding: utf-8 -*-
"""初始化最终收尾：Agent 入口归档、Workspace 指针更新与运行状态清理。

本模块只承接初始化完成后的收尾操作。pks.py 保留原函数签名兼容入口；
状态文件格式、入口识别规则、写入边界和清理归属校验保持不变。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional


_CONTEXT_NAMES = (
    "agent_entry_is_linked",
    "PRODUCT_ROOT",
    "save_state",
    "_status",
    "out",
    "validate_against",
    "state_dir",
    "state_file",
    "staging_root_for",
)


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 运行时依赖；缺失依赖时 fail-closed。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization finalization context is incomplete: "
            + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_finalize_agent_entry(plan, state, verbose, context):
    _bind_context(context)
    return finalize_agent_entry(plan, state, verbose)


def run_update_workspace_pointer(workspace, project_id, agent_entry_status, context):
    _bind_context(context)
    return update_workspace_pointer(workspace, project_id, agent_entry_status)


def run_cleanup_run_state(workspace, state, context):
    _bind_context(context)
    return cleanup_run_state(workspace, state)


def finalize_agent_entry(plan: InitPlan, state: dict, verbose: bool = False) -> None:
    """B0 之后的 CLAUDE.md 条件创建（设计 Phase 8）、入口状态归档与指针更新。"""
    workspace = Path(plan.workspace).resolve()
    entry_status = state.get("agent_entry_status") or "unknown"
    ag = workspace / "AGENTS.md"
    if ag.is_symlink() or (ag.exists() and not ag.is_file()):
        # 不跟随 Workspace 入口符号链接，也不把目录等特殊对象当作入口。
        entry_status = "needs_manual_merge"
    elif ag.is_file():
        text = ag.read_text(encoding="utf-8", errors="replace")
        linked = agent_entry_is_linked(text)
        if linked:
            if entry_status == "will_create":
                entry_status = "created"
            elif entry_status != "created":
                entry_status = "already_linked"
        else:
            entry_status = "needs_manual_merge"
    else:
        entry_status = "needs_manual_merge"

    claude_status = "not_applicable"
    if entry_status in ("created", "already_linked"):
        claude = workspace / "CLAUDE.md"
        if claude.exists():
            claude_status = "preserved_existing"
        else:
            adapter = PRODUCT_ROOT / "adapters" / "CLAUDE.md"
            try:
                text = adapter.read_text(encoding="utf-8")
                claude.parent.mkdir(parents=True, exist_ok=True)
                with open(claude, "x", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                claude_status = "created"
            except FileExistsError:
                claude_status = "preserved_existing"
            except Exception as e:  # noqa: BLE001
                claude_status = f"error({e.__class__.__name__})"
    state["agent_entry_status"] = entry_status
    state["claude_entry_status"] = claude_status
    if entry_status == "needs_manual_merge":
        state.setdefault("pending_items", []).append(
            "agent_entry: Workspace AGENTS.md 已存在且无 PKS 指针，需人工合并"
            "（加入一行：PKS 实例位置见本目录 .pks-workspace.yaml 的 pks_instance_path）")
    update_workspace_pointer(workspace, project_id=plan.project_id,
                             agent_entry_status=entry_status)
    save_state(workspace, state)
    if entry_status == "needs_manual_merge":
        _status(
            "warning", "Agent 入口待人工合并",
            "原有 AGENTS.md 已保留；具体处理说明见初始化结果",
        )
    elif entry_status in ("not_selected", "not_created", "unknown"):
        _status("info", "Agent 入口未配置", "具体状态见初始化结果")
    elif str(claude_status).startswith("error("):
        _status("warning", "Agent 入口配置需检查", "CLAUDE.md 状态见初始化结果")
    else:
        _status("done", "Agent 入口配置", "具体文件状态见初始化结果")
    if verbose:
        out(f"    （内部状态：agent_entry_status={entry_status}；"
            f"claude_entry_status={claude_status}）")


def update_workspace_pointer(workspace: Path, project_id: Optional[str] = None,
                             agent_entry_status: Optional[str] = None) -> None:
    """更新 Workspace 指针的 project_id / agent_entry_status（读-改-写，Schema 校验）。"""
    pointer_path = Path(workspace) / ".pks-workspace.yaml"
    if not pointer_path.exists():
        return
    try:
        import yaml  # 延迟导入
        pointer = yaml.safe_load(pointer_path.read_text(encoding="utf-8")) or {}
        if project_id:
            pointer["project_id"] = project_id
        if agent_entry_status:
            pointer["agent_entry_status"] = agent_entry_status
        errs = validate_against(pointer, "workspace-pointer.schema.json")
        if errs:
            _status("warning", "Workspace 指针更新未通过 Schema 校验（保留原文件）",
                    "; ".join(errs[:2]))
            return
        with open(pointer_path, "w", encoding="utf-8", newline="\n") as f:
            yaml.safe_dump(pointer, f, allow_unicode=True, sort_keys=False)
    except Exception as e:  # noqa: BLE001
        _status("warning", "Workspace 指针更新失败（不影响初始化结果）",
                f"{e.__class__.__name__}: {e}")


def cleanup_run_state(workspace: Path, state: dict) -> tuple[bool, str]:
    """清理本次 run 拥有的暂存和状态文件；返回真实清理结果与用户说明。"""
    sdir = state_dir(workspace)
    try:
        on_disk = json.loads(state_file(workspace).read_text(encoding="utf-8"))
    except Exception as exc:
        return False, (
            "状态文件无法读取，已保留 .pks-init 供人工检查；未删除未知内容"
            f"（{exc.__class__.__name__}）"
        )
    if on_disk.get("run_id") != state["run_id"]:
        return False, "磁盘状态 run_id 与本次执行不一致，已保留 .pks-init（未删除）"

    try:
        # 仅清理明确由本 run 创建的 staging：短 run 目录（Windows）+ 完整 run 目录（旧版）；
        # 不递归删除 staging 父目录，避免误删其他 run / reconf 的临时内容
        for staging_dir in {
            staging_root_for(workspace, state["run_id"]),
            sdir / "staging" / state["run_id"],
        }:
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
        staging_parent = sdir / "staging"
        if staging_parent.is_dir() and not any(staging_parent.iterdir()):
            staging_parent.rmdir()

        # 只删除本 run 明确拥有的状态文件；用户备份 / 历史备份 / 取证文件均保留。
        for item in sorted(sdir.iterdir()):
            if item.is_file() and (
                item.name == "state.json" or item.name.startswith("state.json.tmp.")
            ):
                item.unlink(missing_ok=True)

        leftovers = [item.name for item in sdir.iterdir()] if sdir.exists() else []
        if leftovers:
            return True, (
                "本次暂存与状态文件已清理；保留未授权删除的备份/其他文件："
                + "、".join(leftovers[:5])
            )
        if sdir.exists():
            shutil.rmtree(sdir)
        return True, "本次暂存与状态目录已清理"
    except OSError as exc:
        return False, (
            "清理未完全完成，.pks-init 可能存在残留；请人工检查 .pks-init"
            f"（{exc.__class__.__name__}）"
        )

