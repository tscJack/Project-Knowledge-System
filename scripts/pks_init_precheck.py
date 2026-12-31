# -*- coding: utf-8 -*-
"""初始化前的路径安全预检与 Agent 入口判定；只读，不执行初始化。"""
from __future__ import annotations

import os
from pathlib import Path


def _bind_context(context: dict, required: tuple[str, ...]) -> None:
    """绑定当前 CLI 运行时依赖；每次调用刷新，缺项时拒绝继续。"""
    missing = [name for name in required if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization precheck context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in required})


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _same_path(a: Path, b: Path) -> bool:
    """Windows 安全的路径一致性比较（realtime 展开 8.3 短路径 + 大小写归一）。"""
    try:
        return os.path.normcase(os.path.realpath(str(a))) == \
               os.path.normcase(os.path.realpath(str(b)))
    except Exception:  # noqa: BLE001
        return False


def precheck_paths(plan: InitPlan) -> list[str]:
    """本地路径预检（非 resume）；返回中文错误列表（空 = 通过）。不写任何文件。"""
    errors: list[str] = []
    ws = Path(plan.workspace)
    ws_abs = ws.resolve() if ws.exists() else Path(ws.absolute())

    # 1. 危险目标：系统根 / 驱动器根 / 用户主目录本身
    if ws_abs == ws_abs.anchor or ws_abs == Path(ws_abs.anchor):
        errors.append(f"Workspace 不能是磁盘根目录：{ws_abs}")
        return errors
    home = Path.home().resolve()
    if ws_abs == home:
        errors.append(f"Workspace 不能是用户主目录本身：{ws_abs}")
        return errors

    # 2. 祖先 Git Root 检查（含 Workspace 尚不存在的场景）
    git_root = nearest_existing_git_root(ws)
    prod_root = product_git_root()
    if git_root is not None:
        if prod_root and is_within(git_root, Path(prod_root)):
            errors.append(
                f"Workspace 位于 PKS 产品仓库内部（{git_root}）；"
                "必须在产品仓库之外独立存放")
        else:
            errors.append(
                f"Workspace 位于现有 Git 仓库内部（{git_root}）；"
                "不得嵌套在任何源码 Git Root 内")

    # 3. 已存在的 workspace：非空阻断；本工具运行状态存在时要求 --resume，不自动接管
    if ws.exists():
        non_state_children = [p.name for p in ws.iterdir()]
        if non_state_children:
            if state_file(ws).exists():
                errors.append(
                    "检测到本工具的未完成/已完成初始化状态（.pks-init/state.json）；"
                    "请使用 --resume 恢复，或确认后手动删除 .pks-init 再重新初始化")
            else:
                errors.append(
                    f"Workspace 已存在且非空（{len(non_state_children)} 项，如 "
                    f"{', '.join(sorted(non_state_children)[:3])}）；按设计不覆盖、不自动接管")

    # 4. PKS Instance 路径规则（B09 增量增强 v0.2 §4.1）
    inst = plan.instance_dir()
    inst_abs = inst.resolve() if inst.exists() else Path(inst.absolute())
    if inst_abs == ws_abs:
        errors.append(f"PKS Instance 路径不能与 Workspace 相等：{inst_abs}")
    if is_within(ws_abs, inst_abs) and not is_within(inst_abs, ws_abs):
        # Instance 是 Workspace 的祖先（Workspace 会落入实例 Git Root）
        errors.append(f"PKS Instance 不能是 Workspace 的祖先目录：{inst_abs}")
    # 实例自身不得落入任何源码 Git Root / 产品仓库（含实例尚不存在时的祖先检查）
    inst_git_root = nearest_existing_git_root(inst)
    if inst_git_root is not None:
        if prod_root and is_within(inst_git_root, Path(prod_root)):
            errors.append(f"PKS Instance 位于 PKS 产品仓库内部（{inst_git_root}）")
        elif not (is_within(inst_abs, ws_abs) and same_path(inst_git_root, ws_abs)):
            # 默认形态（实例是 Workspace 子目录且 Workspace 非 Git 仓库）不触发；
            # 其余任何"实例处于现有 Git Root 内"的形态一律阻断
            errors.append(
                f"PKS Instance 位于现有 Git 仓库内部（{inst_git_root}）；"
                "不得嵌套在任何源码 Git Root 内")

    # 5. 实例与各目标目录均不得已存在（fail-closed，不覆盖）
    if inst.exists():
        errors.append(f"实例目录已存在，不覆盖：{inst}")
    for r in plan.repositories:
        t = plan.repo_final_dir(r)
        if t.exists():
            errors.append(f"目标目录已存在，不覆盖：{t}")

    # 6. 目标彼此不嵌套、不与实例/状态目录重名（防御性）
    reserved = {STATE_DIRNAME}
    if is_within(inst_abs, ws_abs):
        reserved.add(Path(inst_abs).name)
    names = [r.target_name for r in plan.repositories]
    if len(set(names)) != len(names):
        errors.append(f"目标目录名重复：{names}")
    for n in set(names) & reserved:
        errors.append(f"目标目录名与保留名冲突：{n}")
    for i, a in enumerate(plan.repositories):
        ta = plan.repo_final_dir(a)
        for b in plan.repositories[i + 1:]:
            tb = plan.repo_final_dir(b)
            if is_within(ta, tb) or is_within(tb, ta):
                errors.append(f"目标目录嵌套冲突：{a.target_name} 与 {b.target_name}")
        if is_within(ta, inst) or is_within(inst, ta):
            errors.append(f"目标目录与实例目录嵌套冲突：{a.target_name}")
    return errors


def workspace_quick_check(
    ws: Path, *, require_parent: bool = False, allow_existing_contents: bool = False
) -> list[str]:
    """向导中 Workspace 输入后的即时只读安全检查；不接管受保护的 PKS 状态。"""
    errors: list[str] = []
    ws_abs = ws.resolve() if ws.exists() else Path(ws.absolute())
    if ws_abs == ws_abs.anchor or ws_abs == Path(ws_abs.anchor):
        return ["Workspace 不能是磁盘根目录"]
    if ws_abs == Path.home().resolve():
        return ["Workspace 不能是用户主目录本身"]
    if ws.exists() and not ws.is_dir():
        errors.append("Workspace 路径已存在但不是目录")
    if require_parent and (not ws.parent.exists() or not ws.parent.is_dir()):
        errors.append(f"Workspace 的父目录不存在或不是目录：{ws.parent}")
    git_root = nearest_existing_git_root(ws)
    prod_root = product_git_root()
    if git_root is not None:
        if prod_root and is_within(git_root, Path(prod_root)):
            errors.append("该目录位于 PKS 产品仓库内部，必须在产品仓库之外独立存放")
        else:
            errors.append("该目录位于现有 Git 仓库内部，不得嵌套在任何源码 Git Root 内")
    if ws.exists() and ws.is_dir():
        if (ws / ".pks-workspace.yaml").exists():
            errors.append("该目录已存在 .pks-workspace.yaml，可能已经接入 PKS；请先检查现有实例")
        if state_file(ws).exists():
            errors.append("检测到本工具的初始化状态，请使用 --resume 恢复或先检查原初始化任务")
        if not allow_existing_contents:
            children = [p.name for p in ws.iterdir()]
            if children:
                errors.append(
                    f"该目录已存在且包含其他内容（{len(children)} 项，如 "
                    f"{', '.join(sorted(children)[:3])}）；PKS 不会自动接管或覆盖非空工作区")
    return errors


def interactive_instance_path(raw: str, workspace: Path, *, local_mode: bool) -> Path:
    """统一交互式 Instance 相对路径基准：本地接入相对 Workspace，远端模式相对当前目录。"""
    candidate = Path(os.path.expandvars(str(raw))).expanduser()
    if not candidate.is_absolute() and local_mode:
        candidate = workspace / candidate
    return candidate.absolute()


def instance_quick_check(ws: Path, inst: Path) -> list[str]:
    """向导中 PKS 实例目录输入后的即时只读校验；与最终路径安全边界保持一致。"""
    errors: list[str] = []
    ws_abs = ws.resolve() if ws.exists() else Path(ws.absolute())
    inst_abs = inst.resolve() if inst.exists() else Path(inst.absolute())
    if same_path(inst_abs, ws_abs):
        errors.append("PKS 实例目录不能与工作区目录相同")
    if is_within(ws_abs, inst_abs) and not is_within(inst_abs, ws_abs):
        errors.append("PKS 实例目录不能是工作区的祖先目录")
    if inst.exists():
        errors.append("PKS 实例目录目标已存在，不覆盖已有目录")
    inst_git_root = nearest_existing_git_root(inst)
    prod_root = product_git_root()
    if inst_git_root is not None:
        if prod_root and is_within(inst_git_root, Path(prod_root)):
            errors.append("PKS 实例目录位于 PKS 产品仓库内部")
        elif not (is_within(inst_abs, ws_abs) and same_path(inst_git_root, ws_abs)):
            errors.append("PKS 实例目录位于现有 Git 仓库内部，不得嵌套在源码 Git Root 内")
    return errors


def is_within(child: Path, parent: Path) -> bool:
    return _is_within(child, parent)


def same_path(a: Path, b: Path) -> bool:
    return _same_path(a, b)


def decide_agent_entry(workspace: Path) -> tuple[str, str]:
    """决定 B0 --entry 与入口状态。只读取必要文本判断 PKS 指针，不修改文件。

    返回 (entry, status)：status ∈ will_create / already_linked / needs_manual_merge。
    """
    ag = workspace / "AGENTS.md"
    if ag.is_symlink():
        return "none", "needs_manual_merge"
    if not ag.exists():
        return "AGENTS.md", "will_create"
    if not ag.is_file():
        return "none", "needs_manual_merge"
    try:
        text = ag.read_text(encoding="utf-8", errors="replace")
    except Exception:
        text = ""
    if agent_entry_is_linked(text):
        return "AGENTS.md", "already_linked"
    return "none", "needs_manual_merge"


_CONTEXT_PATH_NAMES = (
    "STATE_DIRNAME", "state_file", "nearest_existing_git_root", "product_git_root",
    "is_within", "same_path",
)


def run_precheck_paths(plan, context: dict) -> list[str]:
    _bind_context(context, _CONTEXT_PATH_NAMES)
    return precheck_paths(plan)


def run_workspace_quick_check(
    ws: Path, context: dict, *, require_parent: bool = False,
    allow_existing_contents: bool = False,
) -> list[str]:
    _bind_context(context, _CONTEXT_PATH_NAMES)
    return workspace_quick_check(
        ws, require_parent=require_parent,
        allow_existing_contents=allow_existing_contents,
    )


def run_interactive_instance_path(raw: str, workspace: Path, *, local_mode: bool) -> Path:
    return interactive_instance_path(raw, workspace, local_mode=local_mode)


def run_instance_quick_check(ws: Path, inst: Path, context: dict) -> list[str]:
    _bind_context(context, _CONTEXT_PATH_NAMES)
    return instance_quick_check(ws, inst)


def run_decide_agent_entry(workspace: Path, context: dict) -> tuple[str, str]:
    _bind_context(context, ("agent_entry_is_linked",))
    return decide_agent_entry(workspace)
