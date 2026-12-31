# -*- coding: utf-8 -*-
"""初始化 Clone staging 生命周期：探测、恢复放置与 B0 前置门禁。

本模块仅负责临时 Clone 仓库的状态判定与安全放置。远端 Clone 执行、
进度展示和 execute_plan 阶段编排仍由 pks.py 负责。
"""
from __future__ import annotations

import os
import re
import subprocess
import urllib.parse
from pathlib import Path


_CONTEXT_NAMES = (
    "state_dir",
    "same_path",
    "git_root_of",
    "is_within",
    "git_current_branch",
    "sanitize_url",
    "shutil",
)


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 的路径与 Git 边界辅助函数，不完整时 fail-closed。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization staging context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_staging_root_for(workspace, run_id, context):
    _bind_context(context)
    return staging_root_for(workspace, run_id)

def run_git_remote_url(repo, context):
    _bind_context(context)
    return git_remote_url(repo)

def run_has_gitmodules(repo, context):
    _bind_context(context)
    return has_gitmodules(repo)

def run_normalize_remote_for_compare(url, context):
    _bind_context(context)
    return normalize_remote_for_compare(url)

def run_git_head(repo, context):
    _bind_context(context)
    return git_head(repo)

def run_git_tracked_count(repo, context):
    _bind_context(context)
    return git_tracked_count(repo)

def run_git_operation_in_progress(repo, context):
    _bind_context(context)
    return git_operation_in_progress(repo)

def run_probe_staging(rstate, planned_remote, final, empty_ok, context):
    _bind_context(context)
    return probe_staging(rstate, planned_remote, final, empty_ok)

def run_place_staging(plan, rstate, spec, workspace, context):
    _bind_context(context)
    return place_staging(plan, rstate, spec, workspace)

def run_b0_placement_gate(plan, state, context):
    _bind_context(context)
    return b0_placement_gate(plan, state)


def staging_root_for(workspace: Path, run_id: str) -> Path:
    """隐藏 staging 根：Windows 上用最短目录名（wp）降低 MAX_PATH 风险。

    形如 `<workspace>/.pks-init/staging/<短 run>/<repo_id>`；
    run_id 保留前 12 位（仍足够区分本次 run，且完整 run_id 记在 state.json）。
    """
    folder = run_id[:12] if os.name == "nt" else run_id
    return state_dir(workspace) / "staging" / folder



def git_remote_url(repo: Path) -> Optional[str]:
    r = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", "origin"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    return r.stdout.strip() or None if r.returncode == 0 else None



def has_gitmodules(repo: Path) -> bool:
    return (repo / ".gitmodules").exists()


# ---------------------------------------------------------------- Resume：staging 状态探测与放置门禁


def normalize_remote_for_compare(url: str) -> str:
    """远端地址规范化（仅用于比较）：脱敏 + 去空白/尾部斜杠；保留路径大小写。

    规范化规则：scheme/host 转小写、默认端口省略、SCP 形式保持原样；
    不做路径大小写转换（Git 路径可能区分大小写）。
    """
    value = sanitize_url((url or "").strip())
    if "://" in value:
        sp = urllib.parse.urlsplit(value)
        host = (sp.hostname or "").lower()
        scheme = sp.scheme.lower()
        try:
            port = sp.port
        except ValueError:
            port = None
        netloc = host
        if port and not ((scheme == "http" and port == 80)
                         or (scheme == "https" and port == 443)
                         or (scheme == "ssh" and port == 22)):
            netloc = f"{host}:{port}"
        return urllib.parse.urlunsplit((scheme, netloc, sp.path.rstrip("/"), "", ""))
    return value.rstrip("/")



def git_head(repo: Path) -> Optional[str]:
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    value = (r.stdout or "").strip() if r.returncode == 0 else ""
    return value if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", value) else None



def git_tracked_count(repo: Path) -> int:
    r = subprocess.run(
        ["git", "-C", str(repo), "ls-files"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    return len([line for line in (r.stdout or "").splitlines() if line.strip()])



def git_operation_in_progress(repo: Path) -> list[str]:
    git_dir = repo / ".git"
    markers = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
               "rebase-apply", "rebase-merge", "sequencer")
    return [m for m in markers if (git_dir / m).exists()]



def probe_staging(rstate: dict, planned_remote: str, final: Path,
                  empty_ok: bool = False) -> dict:
    """基于真实文件系统与 Git 状态探测 staging（BUG-B09-RESUME-001 §4）。

    返回 {"status", "detail", "head", "tracked", "remote"}；status ∈
    checkout_ready / checkout_incomplete / repository_corrupt /
    remote_mismatch / placement_conflict / no_staging。
    """
    staging_raw = rstate.get("staging_path")
    staging = Path(staging_raw) if staging_raw else None
    base = {"status": "no_staging", "detail": "未记录 staging 路径",
            "head": None, "tracked": 0, "remote": None}
    if staging is None or not staging.is_dir():
        return base

    root = git_root_of(staging)
    if root is None or not same_path(root, staging):
        return {**base, "status": "repository_corrupt",
                "detail": f"staging Git Root 不合法：{root}"}

    # staging 不得落入其他业务 Git 仓库（ ancestor .git 检查 ）
    ancestor = next((p for p in staging.parents if (p / ".git").exists()), None)
    if ancestor is not None and not same_path(ancestor, staging):
        return {**base, "status": "repository_corrupt",
                "detail": f"staging 位于其他 Git 仓库内部：{ancestor}"}

    # HEAD / Git 对象完整性优先于远端比较：仅有 .git 的空 staging 属 checkout 未完成，
    # 不得因缺少 origin 被误判为 remote_mismatch（BUG-B09-RESUME-001 §4）。
    # 例外：原计划明确记录的空仓库（B09a 合法场景）无 HEAD / tracked files。
    head = git_head(staging)
    if head is None:
        if empty_ok:
            r = subprocess.run(
                ["git", "-C", str(staging), "status", "--porcelain"],
                capture_output=True, shell=False, encoding="utf-8", errors="replace")
            if r.returncode == 0 and not (r.stdout or "").strip() \
                    and not git_operation_in_progress(staging):
                return {"status": "checkout_ready",
                        "detail": "空仓库 staging 已就绪（无 HEAD / tracked files，"
                                  "符合原计划的空仓库标记）",
                        "head": None, "tracked": 0, "remote": git_remote_url(staging)}
        return {**base, "status": "checkout_incomplete",
                "detail": "staging 无有效 HEAD（Git 对象可能未下载完成）",
                "remote": git_remote_url(staging)}

    remote = git_remote_url(staging)
    if remote is None or normalize_remote_for_compare(remote) != \
            normalize_remote_for_compare(planned_remote):
        return {**base, "status": "remote_mismatch",
                "detail": "staging origin 与原计划不匹配（已脱敏）",
                "head": head}

    # 目标目录冲突 / 非法嵌套：final 已存在，或 final 与 staging 互相包含
    final_abs = final.resolve() if final.exists() else Path(final.absolute())
    if final.exists() or is_within(final_abs, staging) or is_within(staging, final_abs):
        return {**base, "status": "placement_conflict",
                "detail": f"目标已存在或与 staging 非法嵌套：{final_abs}",
                "head": head, "remote": remote}

    ops = git_operation_in_progress(staging)
    if ops:
        return {**base, "status": "checkout_incomplete",
                "detail": f"存在未完成的 Git 操作：{', '.join(ops)}",
                "head": head, "remote": remote}

    tracked = git_tracked_count(staging)
    if tracked == 0:
        return {**base, "status": "checkout_incomplete",
                "detail": "staging 无 tracked files（不能把仅有 .git 判定为 Clone 完成）",
                "head": head, "remote": remote}

    r = subprocess.run(
        ["git", "-C", str(staging), "status", "--porcelain"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return {**base, "status": "repository_corrupt",
                "detail": "git status 无法执行", "head": head,
                "tracked": tracked, "remote": remote}
    if (r.stdout or "").strip():
        return {**base, "status": "checkout_incomplete",
                "detail": "staging 工作区不干净（git status --porcelain 非空）",
                "head": head, "tracked": tracked, "remote": remote}

    actual_branch = git_current_branch(staging)
    requested = rstate.get("branch") or rstate.get("requested_branch")
    if requested and actual_branch != requested:
        return {**base, "status": "branch_mismatch",
                "detail": f"实际检出分支 {actual_branch or '（无法确定）'} "
                          f"与指定分支 {requested} 不一致",
                "head": head, "tracked": tracked, "remote": remote,
                "branch": actual_branch}

    return {"status": "checkout_ready",
            "detail": f"staging 已恢复：HEAD={head[:12]}，tracked={tracked}，"
                      f"分支={actual_branch or '（无法确定）'}，工作区 clean",
            "head": head, "tracked": tracked, "remote": remote,
            "branch": actual_branch}



def place_staging(plan: InitPlan, rstate: dict, spec: RepositorySpec,
                  workspace: Path) -> tuple[bool, str]:
    """把 checkout_ready 的 staging 安全放置到最终目录（不覆盖、放置后校验）。"""
    staging = Path(rstate["staging_path"])
    final = plan.repo_final_dir(spec).resolve()
    if final.exists():
        return False, f"目标目录已存在，拒绝覆盖：{final}"
    if is_within(final, staging) or is_within(staging, final):
        return False, f"staging 与最终目录非法嵌套：{staging} / {final}"
    try:
        shutil.move(str(staging), str(final))
    except Exception as e:  # noqa: BLE001
        return False, f"目录迁移失败（staging 保留）：{e.__class__.__name__}: {e}"
    root = git_root_of(final)
    head = git_head(final)
    empty_repo = rstate.get("note") == "empty_repository"
    remote = git_remote_url(final)
    if root is None or not same_path(root, final) or \
            (head is None and not empty_repo) or remote is None or \
            normalize_remote_for_compare(remote) != \
            normalize_remote_for_compare(spec.clone_url):
        return False, (f"放置后校验失败（Git Root / HEAD / origin）：{final}；"
                       "staging 已移动，未写成功状态，请人工核实")
    if spec.branch:
        actual_branch = git_current_branch(final)
        if actual_branch != spec.branch:
            return False, (f"放置后分支校验失败：实际 {actual_branch or '（无法确定）'} "
                           f"!= 指定 {spec.branch}：{final}；请人工核实")
    return True, f"placed: {final}"



def b0_placement_gate(plan: InitPlan, state: dict) -> list[str]:
    """B0 硬门禁（§7）：任何必需仓库未真正放置 → 阻断，绝不调用 B0。"""
    errors: list[str] = []
    inst = plan.instance_dir().resolve()
    for rstate in state["repositories"]:
        rid = rstate["id"]
        spec = next(r for r in plan.repositories if r.id == rid)
        if rstate.get("status") not in ("placed",):
            errors.append(f"仓库 {rid} 状态为 {rstate.get('status')}（非 placed）")
            continue
        final_raw = rstate.get("final_path")
        final = Path(final_raw).resolve() if final_raw else None
        if final is None or not final.is_dir():
            errors.append(f"仓库 {rid} final_path 不存在：{final_raw}")
            continue
        expected = plan.repo_final_dir(spec).resolve()
        if not same_path(final, expected):
            errors.append(f"仓库 {rid} 最终目录与计划不符：{final} != {expected}")
            continue
        root = git_root_of(final)
        if root is None or not same_path(root, final):
            errors.append(f"仓库 {rid} Git Root 不合法：{root}")
        empty_repo = rstate.get("note") == "empty_repository"
        if git_head(final) is None and not empty_repo:
            errors.append(f"仓库 {rid} HEAD 缺失（可能是空 staging 目录）")
        remote = git_remote_url(final)
        if remote is None or normalize_remote_for_compare(remote) != \
                normalize_remote_for_compare(spec.clone_url):
            errors.append(f"仓库 {rid} origin 与原计划不匹配")
        if git_tracked_count(final) == 0 and not empty_repo:
            errors.append(f"仓库 {rid} 没有 tracked files（不是有效源码仓库）")
        staging_raw = rstate.get("staging_path")
        if staging_raw and (is_within(final, Path(staging_raw))
                            or is_within(Path(staging_raw), final)):
            errors.append(f"仓库 {rid} 仍处于 staging 非法嵌套关系中")
        if is_within(final, inst) or is_within(inst, final):
            errors.append(f"仓库 {rid} 与 PKS Instance 非法嵌套")
        if spec.branch and git_current_branch(final) != spec.branch:
            errors.append(
                f"仓库 {rid} 实际检出分支 {git_current_branch(final) or '（无法确定）'} "
                f"与指定分支 {spec.branch} 不一致")
    return errors


# ---------------------------------------------------------------- B0 / B1 编排（复用现有脚本）

