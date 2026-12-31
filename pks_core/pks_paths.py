# -*- coding: utf-8 -*-
"""PKS 统一路径解析器（B09 增量增强 v0.2：Workspace / PKS Instance 独立路径）。

路径数据契约（单一事实）：
- `.pks-workspace.yaml`（Workspace 根）：Workspace → PKS Instance 的本机定位指针；
- `.pks/local-paths.yaml`（Instance 内，加入实例 .gitignore）：Instance → Workspace 的
  本机运行时路径（存 Workspace 绝对路径）；
- `.pks/config.yaml`（可版本管理）：
  - `repositories[id].base: workspace` → `path` 以 Workspace Root 为基准的相对路径；
  - `repositories[id].base` 缺失（旧配置）→ `path` 以 Instance Root 为基准（向后兼容）；
  - `workspace.root: "@workspace"` → 逻辑引用，真实路径从 local-paths 解析。

本模块是唯一权威解析入口；禁止各脚本自行拼接 `instance / entry["path"]`。
只依赖 Python 标准库；不读取凭据文件。
"""
from __future__ import annotations

import datetime
import os
import tempfile
from pathlib import Path
from typing import Optional

WORKSPACE_REF = "@workspace"          # config.workspace.root 的逻辑引用值
LOCAL_PATHS_FILENAME = "local-paths.yaml"

# Repository Lifecycle（PKS-REPOSITORY-LIFECYCLE-001）
REPO_STATUS_ACTIVE = "active"
REPO_STATUS_PENDING = "pending_revalidation"
REPO_STATUS_RETIRED = "retired"
REPO_LIFECYCLE_STATUSES = (
    REPO_STATUS_ACTIVE, REPO_STATUS_PENDING, REPO_STATUS_RETIRED)
RETIRED_REPOS_KEY = "retired_repositories"


class PathResolveError(Exception):
    """路径解析失败（配置缺失 / 本机定位缺失 / 非法形态）。调用方转为 Failed / Blocked。"""


def today() -> str:
    return datetime.date.today().isoformat()


def load_local_paths(instance_root: Path) -> dict:
    """读取实例 `.pks/local-paths.yaml`；缺失返回空 dict（调用方按需 fail-closed）。"""
    import yaml  # 延迟导入：与 pks_bootstrap_common 一致的运行依赖约定
    p = Path(instance_root) / ".pks" / LOCAL_PATHS_FILENAME
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as e:  # noqa: BLE001
        raise PathResolveError(f"{p} 无法解析：{e.__class__.__name__}: {e}") from e
    return data if isinstance(data, dict) else {}


def resolve_workspace_root(instance_root: Path, config: dict,
                           local_paths: Optional[dict] = None) -> Path:
    """解析 Workspace Root 真实路径。

    规则：
    - config.workspace.root == "@workspace"（新契约）→ 从 local-paths 的
      workspace_root（绝对路径）解析；缺失或非绝对 → PathResolveError（fail-closed）；
    - 其他值（旧配置，如 ".."）→ 按 Instance Root 相对路径解析（向后兼容）。
    """
    root_value = ((config or {}).get("workspace") or {}).get("root")
    if root_value == WORKSPACE_REF:
        lp = local_paths if local_paths is not None \
            else load_local_paths(instance_root)
        ws = (lp.get("workspace_root") or "").strip()
        if not ws:
            raise PathResolveError(
                "config.workspace.root 为 @workspace，但实例缺少 "
                f".pks/{LOCAL_PATHS_FILENAME} 的 workspace_root（本机定位缺失）；"
                "请在本机重新执行初始化或人工补全该文件")
        p = Path(os.path.expandvars(ws)).expanduser()
        # 绝对性判定兼容跨平台存储值：Windows 盘符路径、POSIX 根路径（/...）、UNC
        if not (p.is_absolute() or str(p).startswith(("/", "\\"))):
            raise PathResolveError(
                f"local-paths.workspace_root 必须是绝对路径：{ws}")
        return _normalize(p)
    # 旧契约：以 Instance Root 为基准的相对/绝对路径
    return _resolve_against(instance_root, str(root_value or "."))


def resolve_repo_path(instance_root: Path, repo_id: str, repo_entry: dict,
                      config: Optional[dict] = None,
                      local_paths: Optional[dict] = None) -> Path:
    """解析单个 Source Repository 的真实路径（唯一权威入口）。

    - repo_entry.base == "workspace" → 以 Workspace Root 为基准；
    - base 缺失（旧配置）→ 以 Instance Root 为基准（向后兼容）；
    - 不做存在性检查：存在性由调用方按各自语义判定（Failed / Paused）。
    """
    entry = repo_entry or {}
    if repo_entry_status(entry) == REPO_STATUS_RETIRED:
        raise PathResolveError(
            f"仓库 {repo_id} 已 retired，不参与正常路径解析")
    return _resolve_entry_path(instance_root, repo_id, entry,
                               entry.get("path"), entry.get("base"),
                               config, local_paths)


def resolve_retired_repo_path(instance_root: Path, repo_id: str,
                              retired_entry: dict, config: Optional[dict] = None,
                              local_paths: Optional[dict] = None) -> Path:
    """解析 Retired Repository 的“最后已知路径”（仅展示 / 诊断用，不参与正常解析）。"""
    entry = retired_entry or {}
    return _resolve_entry_path(instance_root, repo_id, entry,
                               entry.get("last_path"), entry.get("last_base"),
                               config, local_paths)


def resolve_repo_location(instance_root: Path, rel_path: str, base: str,
                          config: Optional[dict] = None,
                          local_paths: Optional[dict] = None) -> Path:
    """按 base 语义解析候选 Repository 相对路径（不检查存在性，不读取 Registry）。"""
    return _resolve_entry_path(instance_root, "<target>", {}, rel_path, base,
                               config, local_paths)


def _resolve_entry_path(instance_root: Path, repo_id: str, entry: dict,
                        rel_value, base_value, config: Optional[dict],
                        local_paths: Optional[dict]) -> Path:
    base = (base_value or "instance").strip().lower()
    rel = str(rel_value or "")
    if not rel:
        raise PathResolveError(f"仓库 {repo_id} 的 path 为空")
    if base == "workspace":
        ws = resolve_workspace_root(instance_root, config or {}, local_paths)
        return _resolve_against(ws, rel)
    if base == "instance":
        return _resolve_against(instance_root, rel)
    raise PathResolveError(
        f"仓库 {repo_id} 的 base 取值不支持：{base}（支持 workspace / instance）")


def repo_entry_status(entry: Optional[dict]) -> str:
    """Config 仓库条目生命周期状态；缺省（旧配置）按 active 兼容。"""
    raw = str((entry or {}).get("status") or REPO_STATUS_ACTIVE).strip().lower()
    return raw or REPO_STATUS_ACTIVE


def profile_repo_status(repo: Optional[dict]) -> str:
    """Profile 仓库条目的 lifecycle_status；缺省（旧 Profile）按 active 兼容。"""
    raw = str((repo or {}).get("lifecycle_status") or REPO_STATUS_ACTIVE).strip().lower()
    return raw or REPO_STATUS_ACTIVE


def config_repo_sets(config: Optional[dict]) -> dict:
    """拆分 Config 中的 Repository 生命周期集合（旧配置 status 缺省 = active）。"""
    repos = (config or {}).get("repositories") or {}
    active: set = set()
    pending: set = set()
    for rid, entry in repos.items():
        if repo_entry_status(entry) == REPO_STATUS_PENDING:
            pending.add(rid)
        else:
            active.add(rid)
    retired = set(((config or {}).get(RETIRED_REPOS_KEY) or {}).keys())
    return {
        "active": active,
        "pending": pending,
        "retired": retired,
        "known": active | pending | retired,
    }


def profile_repo_map(profile: Optional[dict]) -> dict:
    repos = (((profile or {}).get("topology") or {}).get("repositories") or [])
    return {r.get("id"): r for r in repos if isinstance(r, dict) and r.get("id")}


def lifecycle_consistency_errors(config: Optional[dict],
                                 profile: Optional[dict]) -> list[str]:
    """Config 与 Profile Repository 生命周期一致性校验。

    规则：
    - Repository ID 在 config.repositories 与 config.retired_repositories 不得重复；
    - Config Active + Pending IDs == Profile 非 Retired Repository IDs；
    - Config Retired IDs == Profile Retired Repository IDs；
    - 同一 Repository 的 active / pending 状态在 Config 与 Profile 一致；
    - Profile 缺失时只做 Config 内部重复校验（Profile 为可选产物）。
    """
    errs: list[str] = []
    sets = config_repo_sets(config)
    dup = sets["active"] & sets["retired"] | sets["pending"] & sets["retired"]
    if dup:
        errs.append(
            "Repository ID 同时存在于 repositories 与 retired_repositories："
            + ", ".join(sorted(dup)))
    if profile is None:
        return errs
    pmap = profile_repo_map(profile)
    p_non_retired = {rid for rid, r in pmap.items()
                     if profile_repo_status(r) != REPO_STATUS_RETIRED}
    p_retired = {rid for rid, r in pmap.items()
                 if profile_repo_status(r) == REPO_STATUS_RETIRED}
    c_non_retired = sets["active"] | sets["pending"]
    if c_non_retired != p_non_retired:
        errs.append(
            "Config Active/Pending Repository 集合与 Profile 非 Retired 集合不一致："
            f"config={sorted(c_non_retired)} profile={sorted(p_non_retired)}")
    if sets["retired"] != p_retired:
        errs.append(
            "Config Retired Repository 集合与 Profile Retired 集合不一致："
            f"config={sorted(sets['retired'])} profile={sorted(p_retired)}")
    for rid in sorted(c_non_retired & p_non_retired):
        c_status = REPO_STATUS_PENDING if rid in sets["pending"] else REPO_STATUS_ACTIVE
        p_status = profile_repo_status(pmap.get(rid))
        if c_status != p_status:
            errs.append(
                f"Repository {rid} 生命周期状态不一致：config={c_status} "
                f"profile={p_status}")
    return errs


def available_profile_commands(profile: Optional[dict],
                               config: Optional[dict]) -> list[dict]:
    """当前可作为可执行命令推荐的 Profile Commands。

    仅 Active Repository Scope 且未被最近 B1 核验标记为 stale 的命令。
    """
    sets = config_repo_sets(config)
    out = []
    for c in ((profile or {}).get("commands") or []):
        if not isinstance(c, dict):
            continue
        if c.get("repository_id") not in sets["active"]:
            continue
        if c.get("revalidation_status") == "stale":
            continue
        out.append(c)
    return out


def available_profile_capabilities(profile: Optional[dict],
                                   config: Optional[dict]) -> dict:
    """当前可用 Capability：Scope 至少包含一个 Active 且未被标记 stale 的 Repository。

    - 多仓库共享 Capability 保留其仍然有效的 Active Scope（单仓库状态变化不影响其他 Scope）；
    - Scope 全部指向 Pending / Retired / stale 的 Capability 不作为当前可用能力；
    - 无 Repository Scope 的旧数据保持兼容（保留）。
    """
    sets = config_repo_sets(config)
    out: dict = {}
    for name, meta in (((profile or {}).get("capabilities") or {}) or {}).items():
        if not isinstance(meta, dict):
            continue
        scope_ids = ((meta.get("scope") or {}).get("repository_ids") or [])
        stale_ids = set(meta.get("stale_repository_ids") or [])
        active_scope = [rid for rid in scope_ids
                        if rid in sets["active"] and rid not in stale_ids]
        if not scope_ids or active_scope:
            out[name] = meta
    return out


def write_yaml_transactional(changes: list[tuple[Path, dict]]) -> None:
    """安全写入多个 YAML 文件：临时文件 + 原字节备份 + 原子替换 + 失败回滚。

    changes 为 [(目标路径, 数据)]。先全部序列化并写入临时文件，再逐个 os.replace；
    任一替换失败时，用内存中的原字节恢复已替换文件，并清理临时文件。
    """
    import yaml  # 延迟导入：与其它解析函数一致的运行依赖约定

    prepared: list[tuple[Path, bytes]] = []
    for path, data in changes:
        p = Path(path)
        payload = yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode("utf-8")
        prepared.append((p, payload))

    temps: list[Path] = []
    backups: list[Optional[bytes]] = []
    replaced: list[int] = []
    try:
        for p, payload in prepared:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            temps.append(Path(tmp_name))
        for p, _ in prepared:
            backups.append(p.read_bytes() if p.exists() else None)
        try:
            for idx, ((p, _), tmp) in enumerate(zip(prepared, temps)):
                os.replace(tmp, p)
                replaced.append(idx)
        except Exception:
            # 回滚已完成的替换；未替换的目标保持原样
            for idx in reversed(replaced):
                p = prepared[idx][0]
                original = backups[idx]
                if original is None:
                    p.unlink(missing_ok=True)
                    continue
                fd, rb_name = tempfile.mkstemp(
                    prefix=f".{p.name}.rollback.", suffix=".tmp", dir=str(p.parent))
                with os.fdopen(fd, "wb") as f:
                    f.write(original)
                    f.flush()
                try:
                    os.replace(Path(rb_name), p)
                finally:
                    rb_path = Path(rb_name)
                    if rb_path.exists():
                        rb_path.unlink(missing_ok=True)
            raise
    finally:
        for tmp in temps:
            if tmp.exists():
                tmp.unlink(missing_ok=True)


PRODUCT_RUNTIME_REQUIRED_FILES = (
    "pks.py",
    "product-manifest.json",
    "pks_core/pks_runtime.py",
    "pks_core/pks_paths.py",
    "pks_core/agent_entry.py",
    "pks_core/pks_cli_parser.py",
    "pks_core/pks_bootstrap_common.py",
    "tools/quality/pks_check.py",
    "tools/bootstrap/b0_install.py",
    "tools/bootstrap/b1_profile.py",
    "tools/bootstrap/b2_first_task.py",
    "tools/bootstrap/validate_instance.py",
    "tools/routing/route_task.py",
    "tools/workflows/bug_workflow.py",
    "tools/workflows/feature_workflow.py",
    "tools/knowledge/knowledge_check.py",
    "tools/knowledge/knowledge_closeout.py",
    "tools/knowledge/knowledge_evolve.py",
    "tools/knowledge/promote_candidate.py",
    "tools/knowledge/next_id.py",
    "pks_core/pks_instance_upgrade.py",
    "pks_core/pks_repository_cli.py",
    "pks_core/pks_agent_check.py",
    "pks_core/pks_init_display.py",
    "pks_core/pks_init_precheck.py",
    "pks_core/pks_reconfigure.py",
    "pks_core/pks_init_attach.py",
    "pks_core/pks_init_staging.py",
    "pks_core/pks_init_clone.py",
    "pks_core/pks_init_wizard.py",
    "pks_core/pks_init_execution.py",
    "pks_core/pks_init_orchestrator.py",
    "pks_core/pks_init_finalize.py",
    "pks_core/pks_init_plan.py",
    "pks_core/pks_init_state.py",
    "pks_core/pks_init_command.py",
    "schemas/managed-files-lock.schema.json",
)


def build_local_paths(workspace_root: Path,
                      product_root: Optional[Path] = None) -> dict:
    """构造本机运行时路径；绝对路径仅保存在被 .gitignore 排除的文件中。"""
    data = {
        "schema_version": 1,
        "workspace_root": str(_normalize(Path(workspace_root))),
        "created_at": today(),
    }
    if product_root is not None:
        data["product_root"] = str(_normalize(Path(product_root)))
    return data


def validate_product_root(product_root: Path) -> list[str]:
    """检查指定目录是否为可识别的 PKS Product Runtime，不猜测其他安装位置。"""
    root = _normalize(Path(product_root))
    if not root.is_dir():
        return [f"Product Runtime 目录不存在或不是目录：{root}"]
    missing = [rel for rel in PRODUCT_RUNTIME_REQUIRED_FILES
               if not (root / rel).is_file()]
    return ([f"Product Runtime 缺少必要文件：{', '.join(missing)}"]
            if missing else [])


def resolve_product_root(instance_root: Path,
                         local_paths: Optional[dict] = None) -> Path:
    """从 Instance 本机定位文件读取共享 Product Runtime；缺失或失效时 fail-closed。"""
    data = local_paths if local_paths is not None else load_local_paths(instance_root)
    raw = (data or {}).get("product_root")
    if not isinstance(raw, str) or not raw.strip():
        raise PathResolveError(
            "Instance 未绑定 Product Runtime（缺少 local-paths.yaml 的 product_root）；"
            "请使用当前 PKS 产品源码库执行 pks.py runtime bind --instance <Instance Path>"
        )
    candidate = Path(os.path.expandvars(raw)).expanduser()
    if not candidate.is_absolute():
        raise PathResolveError(f"Product Runtime 路径必须是绝对路径：{raw}")
    root = _normalize(candidate)
    errors = validate_product_root(root)
    if errors:
        raise PathResolveError("; ".join(errors))
    return root


def build_workspace_pointer(workspace_root: Path, pks_instance_path: Path,
                            project_id: Optional[str] = None,
                            agent_entry_status: str = "pending") -> dict:
    """构造 `.pks-workspace.yaml` 内容（Workspace → Instance 本机定位指针）。"""
    data: dict = {
        "schema_version": 1,
        "workspace_root": ".",
        "pks_instance_path": str(_normalize(Path(pks_instance_path))),
        "agent_entry_status": agent_entry_status,
        "created_at": today(),
    }
    if project_id:
        data["project_id"] = project_id
    return data


def _normalize(p: Path) -> Path:
    """规范化：展开 ~ 与环境变量、解析符号链接 / Junction / ..（对存在部分）。"""
    expanded = Path(os.path.expandvars(str(p))).expanduser()
    try:
        return Path(os.path.realpath(str(expanded)))
    except Exception:  # noqa: BLE001
        return Path(os.path.abspath(str(expanded)))


def _resolve_against(base: Path, rel: str) -> Path:
    """把 rel 解析到 base 下；支持 ../ 与绝对 rel（绝对则原样规范化）。"""
    p = Path(rel)
    if p.is_absolute():
        return _normalize(p)
    return _normalize(base / p)
