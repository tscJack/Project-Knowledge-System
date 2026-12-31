# -*- coding: utf-8 -*-
"""Repository Lifecycle command implementation for the PKS CLI.

The public command contract remains in pks_cli_parser.py. pks.py is the
compatibility entry point and passes its runtime helpers to this module so
the implementation can be imported without importing a second copy of pks.py
when the CLI is launched as __main__.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Optional


_CONTEXT_NAMES = [
    "EXIT_BLOCKED",
    "EXIT_ERROR",
    "EXIT_OK",
    "EXIT_PAUSED",
    "EXIT_USAGE",
    "INSTANCE_NAME",
    "PRODUCT_ROOT",
    "SystemExitWithCode",
    "_today_iso",
    "_status",
    "_run_b1_for_lifecycle",
    "ask_confirm",
    "ensure_runtime_imports",
    "err",
    "load_pointer",
    "out",
    "same_path",
    "sanitize_git_output",
    "stdin_is_tty",
    "ui",
    "validate_against"
]


def _bind_context(context: dict) -> None:
    """Bind the active pks.py runtime helpers for one command dispatch."""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Repository Lifecycle CLI context is incomplete: " + ", ".join(missing)
        )
    # Dispatch is synchronous in the CLI process. Rebinding on every call
    # preserves runtime hooks used by compatibility and regression tests.
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run(args, context: dict) -> int:
    """Execute one Repository Lifecycle command using the active CLI context."""
    _bind_context(context)
    return cmd_repo(args)


def _load_workspace_context(workspace_arg: str) -> tuple[Path, Path]:
    """由 Workspace 定位 Project PKS Instance（指针优先，兼容 <ws>/project-pks）。"""
    ws = Path(os.path.expandvars(str(workspace_arg))).expanduser().resolve()
    if not ws.is_dir():
        raise SystemExitWithCode(EXIT_BLOCKED, f"[阻断] Workspace 目录不存在：{ws}")
    pointer = load_pointer(ws)
    inst: Optional[Path] = None
    if pointer and pointer.get("pks_instance_path"):
        raw = str(pointer.get("pks_instance_path"))
        cand = Path(os.path.expandvars(raw)).expanduser()
        if not cand.is_absolute():
            cand = ws / cand
        inst = cand
    else:
        cand = ws / INSTANCE_NAME
        if (cand / ".pks" / "config.yaml").exists() or cand.is_dir():
            inst = cand
    if inst is None or not inst.is_dir():
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] 未找到 Project PKS Instance（Workspace={ws}）；请确认已初始化或 .pks-workspace.yaml 指针正确")
    return ws, inst.resolve()


def _load_config_profile(inst: Path):
    """加载并校验 Config / Profile（只读）。返回 (cfg, profile_or_None, cfg_path, prof_path)。"""
    ensure_runtime_imports()
    import yaml  # 延迟导入
    cfg_path = inst / ".pks" / "config.yaml"
    prof_path = inst / "project" / "PROFILE.yaml"
    if not cfg_path.exists():
        raise SystemExitWithCode(EXIT_BLOCKED, f"[阻断] 缺少 .pks/config.yaml：{cfg_path}")
    try:
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        raise SystemExitWithCode(
            EXIT_BLOCKED, f"[阻断] .pks/config.yaml 无法解析：{e.__class__.__name__}: {e}")
    errs = validate_against(cfg, "config.schema.json")
    if errs:
        raise SystemExitWithCode(
            EXIT_BLOCKED, "[阻断] .pks/config.yaml 未通过 Schema 校验：" + "; ".join(errs[:3]))
    profile = None
    if prof_path.exists():
        try:
            profile = yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {}
        except Exception as e:  # noqa: BLE001
            raise SystemExitWithCode(
                EXIT_BLOCKED, f"[阻断] project/PROFILE.yaml 无法解析：{e.__class__.__name__}: {e}")
        perrs = validate_against(profile, "project-profile.schema.json")
        if perrs:
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                "[阻断] project/PROFILE.yaml 未通过 Schema 校验：" + "; ".join(perrs[:3]))
    return cfg, profile, cfg_path, prof_path


def _git_read(repo: Path, *args: str) -> Optional[str]:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                           text=True, shell=False, encoding="utf-8", errors="replace",
                           timeout=30)
    except Exception:  # noqa: BLE001
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _normalize_remote_url(raw: Optional[str]) -> str:
    """标准化 Remote 用于身份比对（去除凭据、尾斜杠与 .git；不用于存储）。"""
    s = (raw or "").strip()
    if not s:
        return ""
    if "://" in s:
        u = urllib.parse.urlsplit(s)
        host = (u.hostname or "").lower()
        if u.port:
            host = f"{host}:{u.port}"
        path = u.path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        return f"{host}/{path}".rstrip("/")
    m = re.match(r"^[^/@:]+@([^:/]+):(.+)$", s)
    if m:
        host = m.group(1).lower()
        path = m.group(2).strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        return f"{host}/{path}".rstrip("/")
    if os.path.exists(s):
        return os.path.normcase(os.path.realpath(s))
    path = s.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return path


def _remote_identity(old_path: Optional[Path], new_path: Path) -> tuple[str, str]:
    """返回 (matched|mismatch|unconfirmed, 说明)。"""
    new_remote = _git_read(new_path, "remote", "get-url", "origin") if new_path.is_dir() else None
    if old_path is not None and old_path.is_dir():
        old_root = _git_read(old_path, "rev-parse", "--show-toplevel")
        if old_root and same_path(Path(old_root), old_path):
            old_remote = _git_read(old_path, "remote", "get-url", "origin")
            if old_remote and new_remote:
                a = _normalize_remote_url(old_remote)
                b = _normalize_remote_url(new_remote)
                if a and a == b:
                    return "matched", f"标准化 Remote 一致：{a}"
                return "mismatch", f"Remote 不一致：old={a} new={b}"
            return "unconfirmed", "旧路径可访问但缺少可比对的 origin Remote"
        return "unconfirmed", "旧路径存在但不是有效 Git Root"
    return "unconfirmed", "旧路径不可访问"


def _verify_repo_location(inst: Path, rid: str, entry: dict, cfg: dict,
                          status: str) -> tuple[str, str, Optional[Path]]:
    """校验 Repository 路径与 Git Root；Retired 不参与正常路径解析。"""
    from pks_paths import PathResolveError, resolve_repo_path
    if status == "retired":
        return "skipped", "Retired 不参与正常路径解析", None
    try:
        rp = resolve_repo_path(inst, rid, entry, cfg)
    except PathResolveError as e:
        return "failed", f"路径解析失败：{e}", None
    if not rp.is_dir():
        return "failed", f"路径不存在：{rp}", rp
    root = _git_read(rp, "rev-parse", "--show-toplevel")
    if not root:
        return "failed", "不是有效 Git Root（git rev-parse 失败）", rp
    if not same_path(Path(root), rp):
        return "failed", f"Git Root 与路径不一致：root={root}", rp
    return "passed", f"路径存在且 Git Root 一致：{root}", rp


def _iter_feature_task_refs(inst: Path) -> list[dict]:
    refs: list[dict] = []
    try:
        from tools.workflows.feature_workflow import feature_dirs, load_feature, load_tasks
    except Exception:  # noqa: BLE001
        return refs
    for d in feature_dirs(inst):
        try:
            fm, _ = load_feature(d)
            tasks_fm, _ = load_tasks(d)
        except Exception:  # noqa: BLE001
            continue
        fid = fm.get("id") or d.name
        for t in (tasks_fm.get("tasks") or []):
            if isinstance(t, dict) and t.get("repository_id"):
                refs.append({
                    "feature_id": fid,
                    "feature_lifecycle": fm.get("lifecycle_status"),
                    "feature_title": fm.get("title"),
                    "task_id": t.get("task_id"),
                    "task_status": t.get("status"),
                    "task_title": t.get("title"),
                    "repository_id": t.get("repository_id"),
                    "component_id": t.get("component_id"),
                })
    return refs


def _iter_bug_refs(inst: Path, feature_ids: set) -> list[dict]:
    out_refs: list[dict] = []
    try:
        from tools.workflows.bug_workflow import bug_files, load_bug
    except Exception:  # noqa: BLE001
        return out_refs
    for p in bug_files(inst):
        try:
            fm, _ = load_bug(p)
        except Exception:  # noqa: BLE001
            continue
        if fm.get("feature_id") in feature_ids:
            out_refs.append({
                "id": fm.get("id"), "status": fm.get("status"),
                "title": fm.get("title"), "feature_id": fm.get("feature_id"),
                "path": p.relative_to(inst).as_posix(),
            })
    return out_refs


def _iter_knowledge_repo_refs(inst: Path) -> list[dict]:
    refs: list[dict] = []
    try:
        from knowledge_check import iter_canonical, parse_frontmatter
    except Exception:  # noqa: BLE001
        return refs
    for md in iter_canonical(inst):
        try:
            fm, _ = parse_frontmatter(md)
        except Exception:  # noqa: BLE001
            fm = None
        if isinstance(fm, dict):
            for src in (fm.get("source") or []):
                if isinstance(src, dict) and src.get("repository_id"):
                    refs.append({
                        "kind": "canonical", "id": fm.get("id"),
                        "path": md.relative_to(inst).as_posix(),
                        "repository_id": src.get("repository_id"),
                    })
    croot = inst / "knowledge" / "candidates"
    if croot.exists():
        for md in sorted(croot.glob("*.md")):
            try:
                text = md.read_text(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                continue
            for m in re.finditer(r"repository_id\s*[:=]\s*([a-z0-9][a-z0-9-]*)", text):
                refs.append({
                    "kind": "candidate", "id": md.stem,
                    "path": md.relative_to(inst).as_posix(),
                    "repository_id": m.group(1),
                })
    return refs


def _scan_unclassified_work(inst: Path) -> dict:
    """扫描归属无法由结构化字段确定的 Feature / BUG（不按名称/路径/关键词推断）。"""
    features: list[dict] = []
    feature_repos: dict[str, list[str]] = {}
    try:
        from tools.workflows.feature_workflow import feature_dirs, load_feature, load_tasks
    except Exception:  # noqa: BLE001
        feature_dirs = None
    if feature_dirs is not None:
        for d in feature_dirs(inst):
            try:
                fm, _ = load_feature(d)
                tasks_fm, _ = load_tasks(d)
            except Exception:  # noqa: BLE001
                continue
            fid = fm.get("id") or d.name
            repo_ids = sorted({
                t.get("repository_id") for t in (tasks_fm.get("tasks") or [])
                if isinstance(t, dict) and t.get("repository_id")
            })
            lc = fm.get("lifecycle_status") or fm.get("status")
            active = lc not in ("verified", "released", "archived", "cancelled")
            feature_repos[fid] = repo_ids
            features.append({
                "kind": "feature", "id": fid, "title": fm.get("title"),
                "status": lc, "active": active, "repositories": repo_ids,
                "path": d.relative_to(inst).as_posix(),
            })
    bugs: list[dict] = []
    try:
        from tools.workflows.bug_workflow import bug_files, load_bug
    except Exception:  # noqa: BLE001
        bug_files = None
    if bug_files is not None:
        for p in bug_files(inst):
            try:
                fm, _ = load_bug(p)
            except Exception:  # noqa: BLE001
                continue
            status = fm.get("status")
            active = status not in ("verified", "closed", "wont_fix", "duplicate")
            fid = fm.get("feature_id")
            repos = feature_repos.get(fid, []) if fid and fid != "N/A" else []
            bugs.append({
                "kind": "bug", "id": fm.get("id"), "title": fm.get("title"),
                "status": status, "active": active, "repositories": repos,
                "feature_id": fid, "path": p.relative_to(inst).as_posix(),
            })
    records = features + bugs
    return {
        "features": features,
        "bugs": bugs,
        "unclassified_active": [r for r in records
                                if r["active"] and not r["repositories"]],
        "unclassified_historical": [r for r in records
                                    if not r["active"] and not r["repositories"]],
    }


def _profile_repo_facts(profile: Optional[dict], rid: str) -> dict:
    from pks_paths import profile_repo_map
    facts: dict = {"repo": None, "components": [], "commands": [],
                   "languages": [], "frameworks": [], "capabilities": {}}
    if not isinstance(profile, dict):
        return facts
    facts["repo"] = profile_repo_map(profile).get(rid)
    topo = profile.get("topology") or {}
    facts["components"] = [c for c in (topo.get("components") or [])
                           if isinstance(c, dict) and c.get("repository_id") == rid]
    facts["commands"] = [c for c in (profile.get("commands") or [])
                         if isinstance(c, dict) and c.get("repository_id") == rid]
    tech = profile.get("technology") or {}
    for key in ("languages", "frameworks"):
        facts[key] = [e for e in (tech.get(key) or [])
                      if isinstance(e, dict)
                      and (e.get("scope") or {}).get("repository_id") == rid]
    caps = profile.get("capabilities") or {}
    facts["capabilities"] = {
        n: m for n, m in caps.items()
        if isinstance(m, dict) and rid in ((m.get("scope") or {}).get("repository_ids") or [])
    }
    return facts


def _profile_repository_refs(profile: Optional[dict]) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    if not isinstance(profile, dict):
        return refs
    for comp in ((profile.get("topology") or {}).get("components") or []):
        if isinstance(comp, dict) and comp.get("repository_id"):
            refs.append((f"topology.components.{comp.get('id')}", comp["repository_id"]))
    for key in ("languages", "frameworks"):
        for i, e in enumerate(((profile.get("technology") or {}).get(key)) or []):
            if isinstance(e, dict) and (e.get("scope") or {}).get("repository_id"):
                refs.append((f"technology.{key}[{i}]", e["scope"]["repository_id"]))
    for c in (profile.get("commands") or []):
        if isinstance(c, dict) and c.get("repository_id"):
            refs.append((f"commands.{c.get('id')}", c["repository_id"]))
    for name, cap in (profile.get("capabilities") or {}).items():
        if isinstance(cap, dict):
            for rid in ((cap.get("scope") or {}).get("repository_ids") or []):
                refs.append((f"capabilities.{name}", rid))
    return refs


def _scan_repo_references(inst: Path, rid: str, profile: Optional[dict]) -> dict:
    task_refs = [t for t in _iter_feature_task_refs(inst) if t["repository_id"] == rid]
    feature_ids = {t["feature_id"] for t in task_refs}
    features = []
    seen_f = set()
    for t in task_refs:
        if t["feature_id"] not in seen_f:
            seen_f.add(t["feature_id"])
            features.append({
                "id": t["feature_id"], "lifecycle_status": t["feature_lifecycle"],
                "title": t["feature_title"],
                "task_count": sum(1 for x in task_refs if x["feature_id"] == t["feature_id"]),
            })
    knowledge = [k for k in _iter_knowledge_repo_refs(inst) if k["repository_id"] == rid]
    return {
        "tasks": task_refs,
        "features": features,
        "bugs": _iter_bug_refs(inst, feature_ids),
        "knowledge": knowledge,
        "profile": _profile_repo_facts(profile, rid),
    }


def _validate_lifecycle_state(new_cfg: dict, new_prof: Optional[dict]) -> list[str]:
    from pks_paths import lifecycle_consistency_errors
    errs = validate_against(new_cfg, "config.schema.json")
    if errs:
        return ["config.schema.json: " + e for e in errs[:3]]
    if new_prof is not None:
        perrs = validate_against(new_prof, "project-profile.schema.json")
        if perrs:
            return ["project-profile.schema.json: " + e for e in perrs[:3]]
    return lifecycle_consistency_errors(new_cfg, new_prof)


def _apply_lifecycle_changes(cfg_path: Path, prof_path: Path,
                             new_cfg: dict, new_prof: Optional[dict]) -> None:
    from pks_paths import write_yaml_transactional
    changes: list[tuple[Path, dict]] = [(cfg_path, new_cfg)]
    if new_prof is not None:
        changes.append((prof_path, new_prof))
    write_yaml_transactional(changes)


def _post_lifecycle_validation(inst: Path) -> int:
    proc = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "validate_instance.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        _status("passed", "实例配置校验", "validate_instance.py 通过")
        return 0
    detail = sanitize_git_output((proc.stdout or "") + (proc.stderr or "")).strip()
    _status("failed", "实例配置校验未通过", detail[-300:] if detail else f"退出码 {proc.returncode}")
    return proc.returncode or 1



def _confirm_repository_id(args, rid: str, action_label: str) -> bool:
    """非交互必须 --yes + --confirm-id <精确 ID>；交互需确认并精确输入 ID。"""
    if getattr(args, "dry_run", False):
        return True
    interactive = stdin_is_tty()
    if not interactive:
        if not getattr(args, "yes", False):
            err("[参数错误] 非交互模式必须显式提供 --yes（不隐式授权）。")
            return False
        if getattr(args, "confirm_id", None) != rid:
            err(f"[参数错误] 非交互模式必须提供 --confirm-id {rid} 精确确认 Repository ID。")
            return False
        return True
    if not getattr(args, "yes", False):
        if not ask_confirm(f"确认执行 {action_label} Repository {rid}？[y/N]："):
            out("已取消；未做任何修改。")
            return False
    cid = getattr(args, "confirm_id", None)
    if cid != rid:
        if cid is not None:
            err(f"[参数错误] --confirm-id 与目标 Repository ID 不一致：{cid} != {rid}")
            return False
        try:
            typed = input(f"请输入 Repository ID 以确认{action_label}（{rid}）：").strip()
        except EOFError:
            typed = ""
        if typed != rid:
            out("确认 ID 不匹配，已取消；未做任何修改。")
            return False
    return True


def _normalize_rel_repo_path(raw: str) -> tuple[Optional[str], Optional[str]]:
    rel = str(raw or "").strip().replace("\\", "/")
    if not rel:
        return None, "path 不能为空"
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or Path(rel).is_absolute():
        return None, f"path 必须为可移植相对路径（不支持绝对路径）：{rel}"
    import posixpath
    norm = posixpath.normpath(rel)
    if norm in (".", ""):
        return None, "path 不能指向空路径"
    return norm, None


def _resolve_target_location(inst: Path, rel: str, base: str, cfg: dict) -> Path:
    from pks_paths import resolve_repo_location
    return resolve_repo_location(inst, rel, base, cfg)


def _validate_move_target(inst: Path, cfg: dict, rid: str, rel: str,
                          base: str) -> tuple[Optional[Path], Optional[str]]:
    from pks_paths import PathResolveError, repo_entry_status, resolve_repo_path
    try:
        target = _resolve_target_location(inst, rel, base, cfg)
    except PathResolveError as e:
        return None, f"目标路径无法解析：{e}"
    if not target.is_dir():
        return None, f"目标路径不存在或不是目录：{target}"
    root = _git_read(target, "rev-parse", "--show-toplevel")
    if not root:
        return None, f"目标不是有效 Git Root（git rev-parse 失败）：{target}"
    if not same_path(Path(root), target):
        return None, f"目标路径不是 Git Root 本身：target={target} root={root}"
    # 不允许重复注册同一路径 / Git Root
    for other_id, other_entry in (cfg.get("repositories") or {}).items():
        if other_id == rid or repo_entry_status(other_entry) == "retired":
            continue
        try:
            op = resolve_repo_path(inst, other_id, other_entry, cfg)
        except PathResolveError:
            continue
        if same_path(op, target):
            return None, f"目标路径已被 Repository {other_id} 注册：{target}"
        if op.is_dir():
            oroot = _git_read(op, "rev-parse", "--show-toplevel")
            if oroot and same_path(Path(oroot), target):
                return None, f"目标 Git Root 已被 Repository {other_id} 注册：{target}"
    return target, None


def _repo_ctx(args):
    ensure_runtime_imports()
    ws, inst = _load_workspace_context(args.workspace)
    cfg, profile, cfg_path, prof_path = _load_config_profile(inst)
    return ws, inst, cfg, profile, cfg_path, prof_path


def cmd_repo_list(args) -> int:
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           REPO_STATUS_RETIRED, config_repo_sets,
                           profile_repo_map, profile_repo_status,
                           resolve_retired_repo_path)
    _, inst, cfg, profile, _, _ = _repo_ctx(args)
    sets = config_repo_sets(cfg)
    pmap = profile_repo_map(profile) if profile is not None else {}
    out(ui.section("Repository 生命周期清单", stream=sys.stdout))
    out(f"  Workspace  : {args.workspace}")
    out(f"  PKS 实例    : {inst}")

    def show_active(rid: str, pending: bool):
        entry = (cfg.get("repositories") or {}).get(rid) or {}
        status = REPO_STATUS_PENDING if pending else REPO_STATUS_ACTIVE
        pstatus = profile_repo_status(pmap.get(rid)) if pmap else status
        path_txt = ""
        try:
            rp = _resolve_target_location(inst, entry.get("path", ""),
                                          entry.get("base") or "instance", cfg)
            path_txt = str(rp) + ("" if rp.is_dir() else "  [目录缺失]")
        except Exception as e:  # noqa: BLE001
            path_txt = f"<解析失败：{e}>"
        out(f"    - {rid:<14} status={status:<22} profile={pstatus:<22} "
            f"base={entry.get('base', 'instance'):<9} path={path_txt}")

    out("")
    out("  Active:")
    if sets["active"]:
        for rid in sorted(sets["active"]):
            show_active(rid, False)
    else:
        out("    （无）")
    out("  Pending Revalidation:")
    if sets["pending"]:
        for rid in sorted(sets["pending"]):
            show_active(rid, True)
    else:
        out("    （无）")
    out("  Retired:")
    if sets["retired"]:
        for rid in sorted(sets["retired"]):
            rentry = (cfg.get("retired_repositories") or {}).get(rid) or {}
            try:
                lastp = resolve_retired_repo_path(inst, rid, rentry, cfg)
                last_txt = str(lastp)
            except Exception as e:  # noqa: BLE001
                last_txt = f"<解析失败：{e}>"
            pstatus = profile_repo_status(pmap.get(rid)) if pmap else REPO_STATUS_RETIRED
            out(f"    - {rid:<14} status={REPO_STATUS_RETIRED:<22} profile={pstatus:<22} "
                f"last_base={rentry.get('last_base', 'instance'):<9} last_path={last_txt} "
                f"retired_at={rentry.get('retired_at', '?')} reason={rentry.get('reason', '')}")
    else:
        out("    （无）")
    return EXIT_OK


def cmd_repo_inspect(args) -> int:
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           REPO_STATUS_RETIRED, config_repo_sets,
                           profile_repo_map, profile_repo_status,
                           resolve_retired_repo_path)
    _, inst, cfg, profile, _, _ = _repo_ctx(args)
    rid = args.id
    sets = config_repo_sets(cfg)
    if rid not in sets["known"]:
        _status("blocked", f"未找到 Repository ID：{rid}", "请使用 pks.py repo list 查看")
        return EXIT_BLOCKED
    retired = rid in sets["retired"]
    if retired:
        entry = (cfg.get("retired_repositories") or {}).get(rid) or {}
        status = REPO_STATUS_RETIRED
        try:
            rp = resolve_retired_repo_path(inst, rid, entry, cfg)
        except Exception as e:  # noqa: BLE001
            rp = None
            path_detail = f"<last_path 解析失败：{e}>"
        else:
            path_detail = str(rp)
        verify_status, verify_detail, _ = _verify_repo_location(inst, rid, entry, cfg, status)
        path_for_git = rp
    else:
        entry = (cfg.get("repositories") or {}).get(rid) or {}
        status = REPO_STATUS_PENDING if rid in sets["pending"] else REPO_STATUS_ACTIVE
        verify_status, verify_detail, path_for_git = _verify_repo_location(
            inst, rid, entry, cfg, status)
        path_detail = str(path_for_git) if path_for_git else f"<未解析：{entry.get('path')}>"
    pmap = profile_repo_map(profile) if profile is not None else {}
    p_repo = pmap.get(rid)
    refs = _scan_repo_references(inst, rid, profile)
    facts = refs["profile"]

    out(ui.section(f"Repository Inspect：{rid}", stream=sys.stdout))
    out(f"  Repository ID : {rid}")
    out(f"  生命周期状态  : {status}（Config） / "
        f"{profile_repo_status(p_repo) if p_repo else '（Profile 未记录）'}（Profile）")
    out(f"  当前/最后路径 : {path_detail}  (base={entry.get('base') or entry.get('last_base') or 'instance'})")
    if retired:
        out(f"  Retired 信息  : retired_at={entry.get('retired_at', '?')} reason={entry.get('reason', '')}")
    if path_for_git is not None and path_for_git.is_dir():
        root = _git_read(path_for_git, "rev-parse", "--show-toplevel")
        branch = _git_read(path_for_git, "branch", "--show-current") or "（无法确定/空仓库）"
        porcelain = _git_read(path_for_git, "status", "--porcelain")
        wt = "（无法读取）" if porcelain is None else (
            "clean" if porcelain == "" else f"dirty（{len(porcelain.splitlines())} 项变更，未修改）")
        out(f"  Git Root      : {root or '（不可用）'}")
        out(f"  Git Branch    : {branch}")
        out(f"  Git 工作区    : {wt}")
    else:
        out("  Git Root      : （路径不可访问，跳过）")
        out("  Git Branch    : （不可用）")
        out("  Git 工作区    : （不可用）")
    out(f"  最近路径核验  : {verify_status} — {verify_detail}")
    if p_repo:
        resp = p_repo.get("responsibility") or {}
        out(f"  Profile 事实  : structure={p_repo.get('structure')} "
            f"lifecycle={profile_repo_status(p_repo)} branch={p_repo.get('branch')} "
            f"responsibility={resp.get('value') if isinstance(resp, dict) else resp}")
    else:
        out("  Profile 事实  : （Profile 无该 Repository 条目）")
    comp_txt = ", ".join(c.get("id") for c in facts["components"]) or "（无）"
    if facts["components"] and status != REPO_STATUS_ACTIVE:
        comp_txt += "（历史/不可作为当前可用 Component）"
    out(f"  Components    : {comp_txt}")
    out(f"  Commands      : {len(facts['commands'])} 条"
        + ("（Retired/Pending 历史命令不作为当前可执行命令）" if status != REPO_STATUS_ACTIVE else ""))
    for c in facts["commands"]:
        if c.get("revalidation_status") == "stale":
            flag = "历史/已失效（最近 B1 未再观察到）"
        elif status == REPO_STATUS_ACTIVE:
            flag = "当前可执行"
        else:
            flag = "历史/不可用"
        out(f"      - {c.get('id')} [{c.get('purpose')}] {c.get('command')} ({flag})")
    out(f"  Technology    : languages={[l.get('name') for l in facts['languages']] or '（无）'} "
        f"frameworks={[f.get('name') for f in facts['frameworks']] or '（无）'}"
        + ("" if status == REPO_STATUS_ACTIVE else "（历史/不参与当前开发）"))
    if facts["capabilities"]:
        cap_parts = []
        for name, meta in facts["capabilities"].items():
            stale = rid in (meta.get("stale_repository_ids") or [])
            if stale:
                flag = "历史/已失效（最近 B1 未再观察到）"
            elif status == REPO_STATUS_ACTIVE:
                flag = "当前可用"
            else:
                flag = "历史/不可用"
            cap_parts.append(f"{name}[{flag}]")
        out("  Capabilities  : " + ", ".join(cap_parts))
    else:
        out("  Capabilities  : （无）")
    out(f"  历史 Work 引用: features={len(refs['features'])} bugs={len(refs['bugs'])} "
        f"tasks={len(refs['tasks'])} knowledge={len(refs['knowledge'])}")
    for f in refs["features"]:
        out(f"      - Feature {f['id']} lifecycle={f['lifecycle_status']} tasks={f['task_count']}")
    for b in refs["bugs"]:
        out(f"      - BUG {b['id']} status={b['status']}")
    for k in refs["knowledge"]:
        out(f"      - Knowledge {k['kind']}:{k['id']} ({k['path']})")
    unfinished = [t for t in refs["tasks"] if t["task_status"] not in ("done", "not_applicable")]
    if unfinished:
        out(f"  待处理 Task   : 是（{len(unfinished)} 个未完成）")
        for t in unfinished:
            out(f"      - {t['feature_id']} / {t['task_id']} status={t['task_status']} {t['task_title']}")
    else:
        out("  待处理 Task   : 否")
    return EXIT_OK


def cmd_repo_remove(args) -> int:
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           REPO_STATUS_RETIRED, RETIRED_REPOS_KEY,
                           lifecycle_consistency_errors, profile_repo_map,
                           repo_entry_status)
    _, inst, cfg, profile, cfg_path, prof_path = _repo_ctx(args)
    rid = args.id
    repos = cfg.get("repositories") or {}
    retired = cfg.get(RETIRED_REPOS_KEY) or {}
    if rid in retired:
        _status("blocked", f"Repository {rid} 已处于 retired 状态",
                "无需重复移除；如需恢复请使用 pks.py repo restore")
        return EXIT_BLOCKED
    if rid not in repos:
        _status("blocked", f"未找到 Active Repository：{rid}", "请使用 pks.py repo list 查看")
        return EXIT_BLOCKED
    entry = repos[rid]
    if repo_entry_status(entry) != REPO_STATUS_ACTIVE:
        _status("blocked", f"Repository {rid} 当前状态为 {repo_entry_status(entry)}",
                "仅 Active Repository 可 Remove；Pending 请先完成 B1 核验或 Reconcile")
        return EXIT_BLOCKED
    if profile is not None and rid not in profile_repo_map(profile):
        _status("blocked", "Config / Profile 不一致：Profile 缺少该 Repository 条目",
                "请先运行 pks.py repo reconcile 诊断")
        return EXIT_BLOCKED
    refs = _scan_repo_references(inst, rid, profile)
    unfinished = [t for t in refs["tasks"]
                  if t["task_status"] not in ("done", "not_applicable")]
    unclassified = _scan_unclassified_work(inst)
    unclassified_active = unclassified["unclassified_active"]
    unclassified_hist = unclassified["unclassified_historical"]
    remaining = [x for x in repos if x != rid]
    is_last = len(remaining) == 0
    confirm_unclassified = bool(getattr(args, "confirm_unclassified_work", False))

    out(ui.section(f"Repository Remove 影响分析：{rid}", stream=sys.stdout))
    out(f"  目标 Repository : {rid}（status={REPO_STATUS_ACTIVE}）")
    out(f"  当前路径        : {entry.get('path')}（base={entry.get('base', 'instance')}）")
    out(f"  Profile 事实    : components={len(refs['profile']['components'])} "
        f"commands={len(refs['profile']['commands'])} "
        f"languages={len(refs['profile']['languages'])} "
        f"frameworks={len(refs['profile']['frameworks'])} "
        f"capabilities={list(refs['profile']['capabilities'].keys())}")
    out(f"  历史引用        : features={len(refs['features'])} bugs={len(refs['bugs'])} "
        f"tasks={len(refs['tasks'])} knowledge={len(refs['knowledge'])}")
    out(f"  未完成 Task     : {len(unfinished)}")
    out(f"  未归属活动记录  : {len(unclassified_active)} 条"
        "（无明确 repository_id / Task 归属，无法确定所属 Repository；不会自动修改或迁移）")
    for rec in unclassified_active:
        kind = "Feature" if rec["kind"] == "feature" else "BUG"
        out(f"      - {kind} {rec['id']} status={rec['status']} title={rec['title']}"
            "（归属未确定）")
    hist_f = sum(1 for r in unclassified_hist if r["kind"] == "feature")
    hist_b = len(unclassified_hist) - hist_f
    out(f"  未归属历史记录  : Feature {hist_f} / BUG {hist_b}"
        "（已完成/已关闭，不影响 Remove，仅统计）")
    out(f"  是否为最后仓库  : {'是（需要 --allow-empty-project）' if is_last else '否'}")
    out("  变更计划        : Config 条目移入 retired_repositories；Profile 标记 lifecycle_status=retired；")
    out("                    保留全部历史事实与工作记录；不删除源码目录 / Git / 历史记录 / 实例")
    if unfinished:
        for t in unfinished:
            out(f"      - 未完成：{t['feature_id']} / {t['task_id']} status={t['task_status']}")
    if getattr(args, "dry_run", False):
        notes = []
        if unfinished:
            notes.append(f"存在未完成 Task {len(unfinished)} 个，实际执行将 Blocked")
        if unclassified_active and not confirm_unclassified:
            notes.append("存在未归属活动记录，实际执行需 --confirm-unclassified-work 或交互确认")
        if is_last and not getattr(args, "allow_empty_project", False):
            notes.append("最后一个 Active Repository，实际执行需 --allow-empty-project")
        _status("info", "dry-run", "仅展示影响分析与变更计划；未写入任何文件"
                + ("；" + "；".join(notes) if notes else ""))
        return EXIT_OK
    if unfinished:
        _status("blocked", f"存在未完成 Task 引用 Repository {rid}，Remove 已阻断",
                "未修改任何文件；请先完成或调整相关工作记录")
        return EXIT_BLOCKED
    if unclassified_active and not confirm_unclassified:
        if stdin_is_tty():
            if not ask_confirm(
                    f"存在 {len(unclassified_active)} 条未归属活动 Feature/BUG（归属无法确定）；"
                    "确认已知晓并继续 Remove？[y/N]："):
                out("已取消；未做任何修改。")
                return EXIT_USAGE
        else:
            _status("blocked",
                    f"存在 {len(unclassified_active)} 条未归属活动 Feature/BUG，归属无法确定",
                    "请显式提供 --confirm-unclassified-work 确认已知晓；未修改任何文件")
            return EXIT_BLOCKED
    if is_last and not getattr(args, "allow_empty_project", False):
        _status("blocked", f"{rid} 是最后一个 Active Repository，默认阻止空项目",
                "如确需移除，请显式提供 --allow-empty-project")
        out("未修改任何文件。")
        return EXIT_BLOCKED
    reason = str(getattr(args, "reason", "") or "").strip()
    if not reason:
        err("[参数错误] Remove 必须显式提供 --reason \"<原因>\"。")
        return EXIT_USAGE
    if not _confirm_repository_id(args, rid, "Remove"):
        return EXIT_USAGE

    import copy
    new_cfg = copy.deepcopy(cfg)
    new_prof = copy.deepcopy(profile) if profile is not None else None
    moved = new_cfg["repositories"].pop(rid)
    new_cfg.setdefault(RETIRED_REPOS_KEY, {})[rid] = {
        "kind": moved.get("kind", "source"),
        "last_path": moved.get("path"),
        "last_base": moved.get("base") or "instance",
        "retired_at": _today_iso(),
        "reason": reason,
    }
    if new_prof is not None:
        for r in (new_prof.get("topology") or {}).get("repositories") or []:
            if isinstance(r, dict) and r.get("id") == rid:
                r["lifecycle_status"] = REPO_STATUS_RETIRED
                break
    state_errs = _validate_lifecycle_state(new_cfg, new_prof)
    if state_errs:
        _status("failed", "生命周期变更后校验失败（未写入）", "; ".join(state_errs[:3]))
        return EXIT_ERROR
    try:
        _apply_lifecycle_changes(cfg_path, prof_path, new_cfg, new_prof)
    except Exception as e:  # noqa: BLE001
        _status("failed", "写入失败（已回滚）", f"{e.__class__.__name__}: {e}")
        return EXIT_ERROR
    _status("done", f"Repository {rid} 已 Remove（Retired）",
            "Config 已移入 retired_repositories，Profile 已标记 retired；未删除源码/Git/历史记录")
    rc = _post_lifecycle_validation(inst)
    return EXIT_OK if rc == 0 else EXIT_ERROR


def cmd_repo_move(args) -> int:
    import yaml
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           REPO_STATUS_RETIRED, profile_repo_map,
                           repo_entry_status, resolve_repo_path)
    _, inst, cfg, profile, cfg_path, prof_path = _repo_ctx(args)
    rid = args.id
    repos = cfg.get("repositories") or {}
    if rid in (cfg.get("retired_repositories") or {}):
        _status("blocked", f"Repository {rid} 已 retired",
                "Retired Repository 不可 Move；如需恢复请使用 pks.py repo restore")
        return EXIT_BLOCKED
    if rid not in repos:
        _status("blocked", f"未找到 Repository：{rid}", "请使用 pks.py repo list 查看")
        return EXIT_BLOCKED
    entry = repos[rid]
    base = (getattr(args, "base", None) or "workspace").strip().lower()
    if base not in ("workspace", "instance"):
        err("[参数错误] --base 仅支持 workspace / instance。")
        return EXIT_USAGE
    rel, rel_err = _normalize_rel_repo_path(args.path)
    if rel_err:
        _status("blocked", rel_err)
        return EXIT_BLOCKED
    target, target_err = _validate_move_target(inst, cfg, rid, rel, base)
    if target_err:
        _status("blocked", target_err)
        return EXIT_BLOCKED
    if profile is not None and rid not in profile_repo_map(profile):
        _status("blocked", "Config / Profile 不一致：Profile 缺少该 Repository 条目",
                "请先运行 pks.py repo reconcile 诊断")
        return EXIT_BLOCKED
    old_path = None
    try:
        old_path = resolve_repo_path(inst, rid, entry, cfg)
    except Exception:  # noqa: BLE001
        old_path = None
    identity, identity_detail = _remote_identity(old_path, target)
    if identity == "mismatch":
        _status("blocked", f"新旧路径 Remote 不一致，身份无法确认：{identity_detail}",
                "未修改任何文件；请确认目标是否为同一 Repository")
        return EXIT_BLOCKED
    if identity == "unconfirmed" and not getattr(args, "confirm_same_repo", False):
        _status("blocked", f"无法自动确认新旧路径为同一 Repository：{identity_detail}",
                "如确认是同一 Repository，请显式提供 --confirm-same-repo")
        out("未修改任何文件。")
        return EXIT_BLOCKED
    same_location = (entry.get("path") == rel
                     and (entry.get("base") or "instance") == base)
    out(ui.section(f"Repository Move / Rebind 计划：{rid}", stream=sys.stdout))
    out(f"  路径映射      : {entry.get('path')} (base={entry.get('base', 'instance')}) -> "
        f"{rel} (base={base})")
    out(f"  解析后目标    : {target}")
    out(f"  身份核对      : {identity} — {identity_detail}")
    out("  变更计划      : 更新 Config 路径映射并将状态置为 pending_revalidation；")
    out("                    Profile 标记 pending_revalidation；随后调用 B1 有限只读发现；")
    out("                    B1 成功核验后恢复 Active；不移动目录、不 Clone、不修改 Git Remote")
    if getattr(args, "dry_run", False):
        _status("info", "dry-run", "仅展示计划；未写入任何文件、未执行 B1")
        return EXIT_OK
    if same_location and repo_entry_status(entry) == REPO_STATUS_ACTIVE:
        _status("done", f"Repository {rid} 路径映射未变化（保持 Active，无需变更）")
        return EXIT_OK
    if not _confirm_repository_id(args, rid, "Move"):
        return EXIT_USAGE

    import copy
    new_cfg = copy.deepcopy(cfg)
    new_prof = copy.deepcopy(profile) if profile is not None else None
    new_entry = new_cfg["repositories"][rid]
    new_entry["path"] = rel
    new_entry["base"] = base
    new_entry["status"] = REPO_STATUS_PENDING
    if new_prof is not None:
        for r in (new_prof.get("topology") or {}).get("repositories") or []:
            if isinstance(r, dict) and r.get("id") == rid:
                r["lifecycle_status"] = REPO_STATUS_PENDING
                break
    state_errs = _validate_lifecycle_state(new_cfg, new_prof)
    if state_errs:
        _status("failed", "生命周期变更后校验失败（未写入）", "; ".join(state_errs[:3]))
        return EXIT_ERROR
    try:
        _apply_lifecycle_changes(cfg_path, prof_path, new_cfg, new_prof)
    except Exception as e:  # noqa: BLE001
        _status("failed", "写入失败（已回滚）", f"{e.__class__.__name__}: {e}")
        return EXIT_ERROR
    _status("done", f"Repository {rid} 路径映射已更新",
            f"status=pending_revalidation；Repository ID 保持不变；开始 B1 重新核验")
    rc = _run_b1_for_lifecycle(inst)
    try:
        cfg_after = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        after_status = repo_entry_status((cfg_after.get("repositories") or {}).get(rid))
    except Exception:  # noqa: BLE001
        after_status = REPO_STATUS_PENDING
    if rc == 0 and after_status == REPO_STATUS_ACTIVE:
        _status("done", f"Repository {rid} B1 核验通过，状态恢复 Active", "Repository ID 保持不变")
        return EXIT_OK
    _status("paused", f"Repository {rid} 保持 pending_revalidation（B1 退出码 {rc}）",
            "核验未完成；修复后运行 b1_profile.py 或重新执行 repo move 同路径核验")
    return EXIT_PAUSED


def cmd_repo_restore(args) -> int:
    import yaml
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           RETIRED_REPOS_KEY, profile_repo_map,
                           repo_entry_status, resolve_retired_repo_path)
    _, inst, cfg, profile, cfg_path, prof_path = _repo_ctx(args)
    rid = args.id
    retired_map = cfg.get(RETIRED_REPOS_KEY) or {}
    repos = cfg.get("repositories") or {}
    if rid in repos:
        _status("blocked", f"Repository {rid} 当前已在 Config repositories 中"
                           f"（status={repo_entry_status(repos[rid])}）",
                "未处于 Retired 状态，无需 Restore")
        return EXIT_BLOCKED
    if rid not in retired_map:
        _status("blocked", f"Repository {rid} 不在 Retired Registry 中", "请使用 pks.py repo list 查看")
        return EXIT_BLOCKED
    rentry = retired_map[rid]
    base = (getattr(args, "base", None) or "workspace").strip().lower()
    if base not in ("workspace", "instance"):
        err("[参数错误] --base 仅支持 workspace / instance。")
        return EXIT_USAGE
    rel, rel_err = _normalize_rel_repo_path(args.path)
    if rel_err:
        _status("blocked", rel_err)
        return EXIT_BLOCKED
    target, target_err = _validate_move_target(inst, cfg, rid, rel, base)
    if target_err:
        _status("blocked", target_err)
        return EXIT_BLOCKED
    old_path = None
    try:
        old_path = resolve_retired_repo_path(inst, rid, rentry, cfg)
    except Exception:  # noqa: BLE001
        old_path = None
    identity, identity_detail = _remote_identity(old_path, target)
    if identity == "mismatch":
        _status("blocked", f"Restore 目标 Remote 与原 Repository 不一致：{identity_detail}",
                "未修改任何文件；不得把不同仓库恢复为原 Repository ID")
        return EXIT_BLOCKED
    out(ui.section(f"Repository Restore 计划：{rid}", stream=sys.stdout))
    out(f"  Repository ID : {rid}（保持原稳定 ID，不新建 ID）")
    out(f"  原最后路径    : {rentry.get('last_path')} (base={rentry.get('last_base', 'instance')})")
    out(f"  恢复路径      : {rel} (base={base}) -> {target}")
    out(f"  身份确认      : {identity} — {identity_detail}")
    out("  变更计划      : 从 retired_repositories 移回 repositories（status=pending_revalidation）；")
    out("                    Profile 标记 pending_revalidation（保留既有事实）；执行 B1 有限只读发现；")
    out("                    B1 核验成功后才恢复 Active；失败则保持 pending_revalidation")
    if getattr(args, "dry_run", False):
        _status("info", "dry-run", "仅展示计划；未写入任何文件、未执行 B1")
        return EXIT_OK
    if not _confirm_repository_id(args, rid, "Restore"):
        return EXIT_USAGE

    import copy
    new_cfg = copy.deepcopy(cfg)
    new_prof = copy.deepcopy(profile) if profile is not None else None
    removed = new_cfg[RETIRED_REPOS_KEY].pop(rid)
    new_cfg["repositories"][rid] = {
        "path": rel, "kind": removed.get("kind", "source"),
        "base": base, "status": REPO_STATUS_PENDING,
    }
    if new_prof is not None:
        repo = profile_repo_map(new_prof).get(rid)
        if repo is None:
            repo = {
                "id": rid, "kind": "source", "structure": "unknown",
                "responsibility": {"value": None, "status": "unknown", "evidence": []},
                "lifecycle_status": REPO_STATUS_PENDING,
            }
            new_prof.setdefault("topology", {}).setdefault("repositories", []).append(repo)
        else:
            repo["lifecycle_status"] = REPO_STATUS_PENDING
    state_errs = _validate_lifecycle_state(new_cfg, new_prof)
    if state_errs:
        _status("failed", "生命周期变更后校验失败（未写入）", "; ".join(state_errs[:3]))
        return EXIT_ERROR
    try:
        _apply_lifecycle_changes(cfg_path, prof_path, new_cfg, new_prof)
    except Exception as e:  # noqa: BLE001
        _status("failed", "写入失败（已回滚）", f"{e.__class__.__name__}: {e}")
        return EXIT_ERROR
    _status("done", f"Repository {rid} 已重新加入 Config",
            "status=pending_revalidation；开始 B1 有限只读发现")
    rc = _run_b1_for_lifecycle(inst)
    try:
        cfg_after = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        after_status = repo_entry_status((cfg_after.get("repositories") or {}).get(rid))
    except Exception:  # noqa: BLE001
        after_status = REPO_STATUS_PENDING
    if rc == 0 and after_status == REPO_STATUS_ACTIVE:
        _status("done", f"Repository {rid} Restore 完成：B1 核验通过，状态恢复 Active",
                "Repository ID 保持原值；历史记录与 Profile 事实保留")
        return EXIT_OK
    _status("paused", f"Restore 未成功：Repository {rid} 保持 pending_revalidation"
                      f"（B1 退出码 {rc}）",
            "已保留可恢复状态与历史 Profile/工作记录；修复后运行 b1_profile.py 重新核验")
    return EXIT_PAUSED


def cmd_repo_reconcile(args) -> int:
    from pks_paths import (REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
                           REPO_STATUS_RETIRED, config_repo_sets,
                           lifecycle_consistency_errors, profile_repo_map,
                           repo_entry_status, resolve_repo_path)
    _, inst, cfg, profile, cfg_path, _ = _repo_ctx(args)
    findings: list[tuple[str, str, str]] = []

    def add(level: str, label: str, detail: str = ""):
        findings.append((level, label, detail))

    sets = config_repo_sets(cfg)
    dup = sets["active"] & sets["retired"] | sets["pending"] & sets["retired"]
    if dup:
        add("Failed", "Repository ID 重复", f"同时存在于 repositories 与 retired_repositories：{sorted(dup)}")
    else:
        add("Passed", "Repository ID 集合唯一")
    lc_errs = lifecycle_consistency_errors(cfg, profile)
    if lc_errs:
        add("Blocked", "Config / Profile 生命周期不一致", "; ".join(lc_errs[:3]))
        add("Blocked", "恢复建议", "请人工核对 .pks/config.yaml 与 project/PROFILE.yaml 后修复；"
                                  "本命令只读，不自动猜测保留哪一份数据")
    else:
        add("Passed", "Config / Profile 生命周期一致")
    # 路径 / Git Root
    roots: dict[str, list[str]] = {}
    for rid in sorted(sets["active"] | sets["pending"]):
        entry = (cfg.get("repositories") or {}).get(rid) or {}
        status = repo_entry_status(entry)
        try:
            rp = resolve_repo_path(inst, rid, entry, cfg)
        except Exception as e:  # noqa: BLE001
            add("Failed", f"路径不可解析：{rid}", str(e))
            continue
        if not rp.is_dir():
            add("Failed", f"路径不存在：{rid}", f"status={status} path={rp}")
            continue
        root = _git_read(rp, "rev-parse", "--show-toplevel")
        if not root or not same_path(Path(root), rp):
            add("Failed", f"Git Root 不正确：{rid}", f"path={rp} root={root or '（不可用）'}")
        else:
            add("Passed", f"路径与 Git Root 正常：{rid}", f"status={status} path={rp}")
            key = os.path.normcase(os.path.realpath(root))
            roots.setdefault(key, []).append(rid)
        if status == REPO_STATUS_PENDING:
            try:
                mtime = datetime.datetime.fromtimestamp(cfg_path.stat().st_mtime).date()
                age = (datetime.date.today() - mtime).days
                if age > 14:
                    add("Warning", f"Pending 状态长期未核验：{rid}",
                        f"配置最后修改于 {mtime.isoformat()}（{age} 天前）")
            except Exception:  # noqa: BLE001
                pass
    for root, ids in roots.items():
        if len(ids) > 1:
            add("Failed", "重复注册同一 Git Root", f"{root} -> {sorted(ids)}")
    # Retired 与历史引用
    task_refs = _iter_feature_task_refs(inst)
    for t in task_refs:
        rid = t["repository_id"]
        if rid in sets["retired"] and t["task_status"] not in ("done", "not_applicable"):
            add("Blocked", f"Retired Repository 关联未完成 Task：{t['feature_id']} / {t['task_id']}",
                f"repository_id={rid} status={t['task_status']}")
        if sets["known"] and rid not in sets["known"]:
            add("Failed", f"历史记录引用未知 Repository ID：{t['feature_id']} / {t['task_id']}",
                f"repository_id={rid}")
    for k in _iter_knowledge_repo_refs(inst):
        if sets["known"] and k["repository_id"] not in sets["known"]:
            add("Failed", f"Knowledge 引用未知 Repository ID：{k['path']}",
                f"repository_id={k['repository_id']}")
    if profile is not None:
        known = sets["known"]
        for loc, rid in _profile_repository_refs(profile):
            if rid not in known:
                add("Failed", f"Profile 引用未知 Repository ID：{loc}", f"repository_id={rid}")
    out(ui.section("Repository Reconcile（只读）", stream=sys.stdout))
    for level, label, detail in findings:
        _status(level.lower(), label, detail)
    bad = [f for f in findings if f[0] in ("Failed", "Blocked")]
    warn = [f for f in findings if f[0] == "Warning"]
    out("")
    out(f"SUMMARY: 问题={len(bad)} 警告={len(warn)}（只读，未修改任何文件）")
    return EXIT_OK if not bad else EXIT_ERROR


def cmd_repo(args) -> int:
    ensure_runtime_imports()
    sub = getattr(args, "repo_command", None)
    if not sub:
        err("[参数错误] 缺少 repo 子命令（list / inspect / remove / move / restore / reconcile）。")
        return EXIT_USAGE
    handlers = {
        "list": cmd_repo_list, "inspect": cmd_repo_inspect,
        "remove": cmd_repo_remove, "move": cmd_repo_move,
        "restore": cmd_repo_restore, "reconcile": cmd_repo_reconcile,
    }
    return handlers[sub](args)


# ---------------------------------------------------------------- argparse
