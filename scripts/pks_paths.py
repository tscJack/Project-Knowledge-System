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
from pathlib import Path
from typing import Optional

WORKSPACE_REF = "@workspace"          # config.workspace.root 的逻辑引用值
LOCAL_PATHS_FILENAME = "local-paths.yaml"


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
    base = (entry.get("base") or "instance").strip().lower()
    rel = str(entry.get("path") or "")
    if not rel:
        raise PathResolveError(f"仓库 {repo_id} 的 path 为空")
    if base == "workspace":
        ws = resolve_workspace_root(instance_root, config or {}, local_paths)
        return _resolve_against(ws, rel)
    if base == "instance":
        return _resolve_against(instance_root, rel)
    raise PathResolveError(
        f"仓库 {repo_id} 的 base 取值不支持：{base}（支持 workspace / instance）")


def build_local_paths(workspace_root: Path) -> dict:
    """构造 `.pks/local-paths.yaml` 内容（绝对路径，仅本机运行时事实）。"""
    return {
        "schema_version": 1,
        "workspace_root": str(_normalize(Path(workspace_root))),
        "created_at": today(),
    }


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
