# -*- coding: utf-8 -*-
"""初始化运行状态：state.json 原子持久化、阶段迁移与仓库状态记录。

本模块只承接初始化运行状态的文件读写和状态对象构造。
pks.py 保留原函数名与签名；状态字段、JSON 格式、原子替换顺序和失败语义不变。
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Optional


_CONTEXT_NAMES = (
    "STATE_DIRNAME",
    "EXIT_BLOCKED",
    "SystemExitWithCode",
    "now_iso",
    "sanitize_git_output",
    "repo_state",
    "InitPlan",
)
_ACTIVE_CONTEXT = None
_save_state_hook = None


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 状态依赖；保存钩子只接受外部替代实现。"""
    global _ACTIVE_CONTEXT, _save_state_hook
    required = list(_CONTEXT_NAMES) + ["save_state"]
    missing = [name for name in required if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization state context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})
    _ACTIVE_CONTEXT = context
    hook = context["save_state"]
    # pks.save_state 是本模块的兼容分发器；把它重新绑定为持久化 Hook
    # 会在 transition -> save_state -> transition 间形成递归。
    if getattr(hook, "__pks_init_state_compat__", False) is True:
        hook = None
    _save_state_hook = hook


def _state_dir(workspace: Path) -> Path:
    return workspace / STATE_DIRNAME


def _state_file(workspace: Path) -> Path:
    return _state_dir(workspace) / "state.json"


def _save_state_impl(workspace: Path, state: dict) -> None:
    """内部原子写入实现；不经兼容分发器，避免递归。"""
    state["updated_at"] = now_iso()
    path = _state_file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    json.loads(payload)  # 写入前完整校验
    temporary = path.parent / f".state.json.tmp.{uuid.uuid4().hex}"
    try:
        temporary.write_text(payload, encoding="utf-8")
        json.loads(temporary.read_text(encoding="utf-8"))  # 落盘后回读校验
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _persist_state(workspace: Path, state: dict) -> None:
    """保留旧版 patch pks.save_state 的能力，同时避免调用自身兼容包装。"""
    if _save_state_hook is not None:
        _save_state_hook(workspace, state)
    else:
        _save_state_impl(workspace, state)


def run_state_dir(workspace, context):
    _bind_context(context)
    return _state_dir(workspace)


def run_state_file(workspace, context):
    _bind_context(context)
    return _state_file(workspace)


def run_load_state(workspace, context):
    _bind_context(context)
    return load_state(workspace)


def run_save_state(workspace, state, context):
    _bind_context(context)
    return _save_state_impl(workspace, state)


def run_transition(workspace, state, phase, note, context):
    _bind_context(context)
    return transition(workspace, state, phase, note)


def run_set_repo_status(workspace, state, rid, status, fields, context):
    _bind_context(context)
    return set_repo_status(workspace, state, rid, status, **fields)


def run_new_state(plan, entry_status, context):
    _bind_context(context)
    return new_state(plan, entry_status)


def state_dir(workspace: Path) -> Path:
    return _state_dir(workspace)


def state_file(workspace: Path) -> Path:
    return _state_file(workspace)


def load_state(workspace: Path) -> Optional[dict]:
    path = _state_file(workspace)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] {path} 无法解析（不可信状态，不自动接管）："
            f"{exc.__class__.__name__}: {exc}",
        )


def save_state(workspace: Path, state: dict) -> None:
    _save_state_impl(workspace, state)


def transition(workspace: Path, state: dict, phase: str,
               note: str = "") -> None:
    """阶段转换：记录时间 + 阶段（不写凭据），并原子持久化。"""
    state["phase"] = phase
    entries = state.setdefault("transitions", [])
    entries.append({
        "at": now_iso(),
        "phase": phase,
        "note": sanitize_git_output(note)[:300],
    })
    _persist_state(workspace, state)


def set_repo_status(workspace: Path, state: dict, rid: str, status: str,
                    **fields) -> None:
    """仓库状态转换：单处写入状态与附加事实，原子持久化 + 时间记录。"""
    repository = repo_state(state, rid)
    repository["status"] = status
    for key, value in fields.items():
        repository[key] = value
    entries = state.setdefault("transitions", [])
    entries.append({
        "at": now_iso(),
        "repository": rid,
        "status": status,
    })
    _persist_state(workspace, state)


def new_state(plan: InitPlan, entry_status: str) -> dict:
    return {
        "schema_version": 1,
        "run_id": uuid.uuid4().hex,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "workspace": str(Path(plan.workspace).resolve()),
        "instance_path": str(plan.instance_dir().resolve()),
        "project_id": plan.project_id,
        "project_name": plan.project_name,
        "instance_name": plan.instance_name,
        "plan_hash": plan.plan_hash(),
        "plan_snapshot": plan.canonical(),
        "phase": "planned",
        "repositories": [
            {
                "id": repository.id,
                "remote": repository.sanitized_url(),
                "target_name": repository.target_name,
                "branch": repository.branch or None,
                "status": "planned",
                "staging_path": None,
                "final_path": None,
                "last_error_code": None,
            }
            for repository in plan.repositories
        ],
        "b0_status": "not_started",
        "b1_status": "not_started",
        "agent_entry_status": entry_status,
        "last_error": None,
    }
