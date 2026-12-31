# -*- coding: utf-8 -*-
"""PKS 删除操作只读安全预检。

本模块只判断删除目标是否处于允许审查的任务范围，不执行任何删除。
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Optional

from pks_paths import (
    PathResolveError,
    load_local_paths,
    repo_entry_status,
    resolve_repo_path,
    resolve_workspace_root,
)

MAX_SCAN_ENTRIES = 5000
PROTECTED_DIR_NAMES = {
    ".git", ".pks", ".pks-init", ".ssh", ".aws", ".azure",
    ".kube", ".gnupg", ".docker",
    "$recycle.bin", "system volume information", "$windows.~bt",
    "$winreagent", "recovery",
}
PROTECTED_FILE_NAMES = {
    ".pks-workspace.yaml",
    "local-paths.yaml",
    ".gitignore",
    ".envrc",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "auth.json",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "agents.md",
    "claude.md",
    "core-rules.md",
    "core-rules.local.md",
    "context-policy.md",
    "language-policy.md",
    "knowledge-lifecycle.md",
    "task-routing.md",
    "retrieval-policy.md",
}
PRIVATE_FILE_SUFFIXES = {
    ".pem", ".key", ".p12", ".pfx", ".p7b", ".p7c", ".jks", ".keystore",
}


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _same_path(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(left))) == \
            os.path.normcase(os.path.realpath(str(right)))
    except (OSError, RuntimeError, ValueError):
        return False


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _first_reparse_component(path: Path) -> Optional[Path]:
    """找出路径上的第一个 Symbolic Link / Junction / Reparse Point。"""
    parts = path.parts
    if not parts:
        return None
    current = Path(parts[0])
    for part in parts[1:]:
        current = current / part
        if _is_reparse_point(current):
            return current
    return None


def _contains_glob(raw: str) -> bool:
    return any(char in raw for char in ("*", "?", "[", "]"))


def _absolute_path(raw: str, label: str) -> Path:
    value = str(raw or "").strip()
    if not value:
        raise ValueError(f"{label} 不能为空")
    if _contains_glob(value):
        raise ValueError(f"{label} 不接受通配符；必须提供明确的单个绝对路径：{value}")
    path = Path(os.path.expandvars(value)).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{label} 必须是绝对路径：{value}")
    return path


def _protected_name(name: str) -> bool:
    lower = name.casefold()
    if lower in PROTECTED_DIR_NAMES or lower in PROTECTED_FILE_NAMES:
        return True
    if lower == ".env" or lower.startswith(".env."):
        return True
    if lower.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "credentials", "secret")):
        return True
    if lower.endswith(tuple(s.casefold() for s in PRIVATE_FILE_SUFFIXES)):
        return True
    return False


def _system_roots() -> list[Path]:
    values = []
    for key in (
        "SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
        "ProgramData", "ALLUSERSPROFILE", "CommonProgramFiles",
    ):
        raw = os.environ.get(key)
        if raw:
            values.append(Path(os.path.expandvars(raw)).expanduser())
    if os.name != "nt":
        values.extend(Path(p) for p in (
            "/etc", "/usr", "/var", "/bin", "/sbin", "/boot",
            "/dev", "/proc", "/sys", "/root", "/lib", "/lib64", "/run",
            "/System", "/Library", "/Applications", "/private", "/Volumes", "/opt",
        ))
    unique = {}
    for value in values:
        try:
            if value.is_absolute():
                normalized = Path(os.path.realpath(str(value)))
                unique[os.path.normcase(str(normalized))] = normalized
        except (OSError, RuntimeError):
            continue
    return list(unique.values())


def _system_block_reason(target: Path, home: Path) -> Optional[str]:
    try:
        if target == Path(target.anchor):
            return "禁止删除任何磁盘根目录或文件系统根目录"
        if target == home or _is_within(home, target):
            return "禁止删除用户主目录本身或其上级目录"
        for root in _system_roots():
            if _is_within(target, root):
                return f"目标位于受保护的操作系统目录：{root}"
    except (OSError, RuntimeError):
        return "无法可靠判断目标是否属于系统保护路径"
    return None


def _git_root(path: Path) -> Optional[Path]:
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip()).resolve()


def _git_status(repo_root: Path, target: Path) -> list[str]:
    relative = target.relative_to(repo_root).as_posix()
    git_env = os.environ.copy()
    git_env["GIT_OPTIONAL_LOCKS"] = "0"
    result = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain=v1",
         "--untracked-files=all", "--", relative],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        shell=False, timeout=30, env=git_env,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "无法读取目标的 Git 状态：" + (result.stderr.strip() or "git status 失败")
        )
    return [line for line in result.stdout.splitlines() if line.strip()]


def _scan_directory(target: Path) -> dict:
    files = 0
    directories = 0
    total_bytes = 0
    visited = 0
    def fail_closed(exc):
        raise ValueError(f"无法完整读取待检查目录：{exc}") from exc

    for current, dir_names, file_names in os.walk(
        target, topdown=True, followlinks=False, onerror=fail_closed
    ):
        current_path = Path(current)
        next_dirs = []
        for name in dir_names:
            child = current_path / name
            visited += 1
            if visited > MAX_SCAN_ENTRIES:
                raise ValueError(
                    f"目录超过安全预检上限 {MAX_SCAN_ENTRIES} 项；拒绝自动评估，请缩小删除范围"
                )
            if _protected_name(name):
                raise ValueError(f"目录包含受保护目录/关键路径：{child}")
            if _is_reparse_point(child):
                raise ValueError(f"目录包含 Symbolic Link / Junction：{child}")
            directories += 1
            next_dirs.append(name)
        dir_names[:] = next_dirs
        for name in file_names:
            child = current_path / name
            visited += 1
            if visited > MAX_SCAN_ENTRIES:
                raise ValueError(
                    f"目录超过安全预检上限 {MAX_SCAN_ENTRIES} 项；拒绝自动评估，请缩小删除范围"
                )
            if _protected_name(name):
                raise ValueError(f"目录包含受保护文件：{child}")
            if _is_reparse_point(child):
                raise ValueError(f"目录包含 Symbolic Link / Junction：{child}")
            try:
                info = child.stat()
            except OSError as exc:
                raise ValueError(f"无法读取目录项元数据：{child}（{exc}）") from exc
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"目录包含非普通文件系统对象，拒绝递归删除：{child}")
            files += 1
            total_bytes += info.st_size
    return {
        "file_count": files,
        "directory_count": directories,
        "total_bytes": total_bytes,
        "scanned_entries": visited,
    }


def inspect_delete_plan(
    *,
    instance_root: Path,
    scope_raw: str,
    target_raws: list[str],
    recursive: bool = False,
    product_root: Optional[Path] = None,
    home: Optional[Path] = None,
) -> dict:
    """评估删除计划；仅返回检查结果，绝不执行删除。"""
    result = {
        "status": "blocked",
        "deletion_executed": False,
        "approval_required": True,
        "instance": str(instance_root),
        "scope": str(scope_raw),
        "targets": [],
        "errors": [],
        "notice": "此命令只做只读预检，不会删除、移动或修改任何文件。",
    }

    try:
        instance_input = Path(os.path.expandvars(str(instance_root))).expanduser()
        if not instance_input.is_absolute():
            raise ValueError("Project PKS Instance 路径必须是绝对路径")
        instance = instance_input.resolve()
        config_path = instance / ".pks" / "config.yaml"
        if not config_path.is_file():
            raise ValueError(f"不是有效的 Project PKS Instance，缺少 {config_path}")

        import yaml
        try:
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f".pks/config.yaml 无法解析：{exc}") from exc
        if not isinstance(config, dict):
            raise ValueError(".pks/config.yaml 顶层必须是对象")

        local_paths = load_local_paths(instance)
        workspace = resolve_workspace_root(instance, config, local_paths)
        if not workspace.is_dir():
            raise ValueError(f"Workspace 不存在或不是目录：{workspace}")

        if product_root is None:
            product_root = Path(__file__).resolve().parent.parent
        product_root = Path(product_root).resolve()
        home_path = (home or Path.home()).resolve()

        scope_lexical = _absolute_path(scope_raw, "任务范围 --scope")
        scope_reparse = _first_reparse_component(scope_lexical)
        if scope_reparse:
            raise ValueError(f"任务范围路径包含 Symbolic Link / Junction：{scope_reparse}")
        scope = scope_lexical.resolve()
        if not scope.is_dir():
            raise ValueError(f"任务范围必须是已存在的目录：{scope}")

        active_repositories = []
        for repo_id, entry in (config.get("repositories") or {}).items():
            if not isinstance(entry, dict) or entry.get("kind") != "source":
                continue
            if repo_entry_status(entry) != "active":
                continue
            try:
                repo_path = resolve_repo_path(instance, repo_id, entry, config, local_paths)
            except (PathResolveError, OSError, ValueError):
                continue
            if not repo_path.is_dir():
                continue
            root = _git_root(repo_path)
            if root is None or not _same_path(root, repo_path):
                continue
            root_system_reason = _system_block_reason(root, home_path)
            if root_system_reason:
                raise ValueError(
                    f"Active Source Repository 根目录位于系统保护路径，禁止删除预检："
                    f"{repo_id}（{root_system_reason}：{root}）"
                )
            for label, protected in (
                ("Project PKS Instance", instance),
                ("PKS Product Repository", product_root),
            ):
                if _is_within(root, protected) or _is_within(protected, root):
                    raise ValueError(
                        f"Active Source Repository 与 {label} 路径交叠，拒绝删除预检："
                        f"{repo_id}（{root}）"
                    )
            if _is_within(workspace, root):
                raise ValueError(
                    f"Active Source Repository 根目录包含 Workspace 根目录，拒绝删除预检："
                    f"{repo_id}（{root}）"
                )
            active_repositories.append((repo_id, root))

        matches = [
            (repo_id, root) for repo_id, root in active_repositories
            if _is_within(scope, root)
        ]
        if not matches:
            raise ValueError(
                "任务范围不属于当前 Instance 已注册且处于 active 状态的独立 Source Repository；"
                "Pending / Retired 仓库不能作为删除目标"
            )
        matches.sort(key=lambda item: len(item[1].parts), reverse=True)
        repo_id, repo_root = matches[0]
        scope_parts = scope.relative_to(repo_root).parts
        for part in scope_parts:
            if _protected_name(part):
                raise ValueError(f"任务 scope 包含受保护的关键路径：{part}")
        scope_git_root = _git_root(scope)
        if scope_git_root is None or not _same_path(scope_git_root, repo_root):
            raise ValueError(
                f"任务 scope 落在嵌套 Git 仓库或无法确定 Git Root：{scope}"
            )
        if _same_path(scope, repo_root):
            raise ValueError(
                "任务 scope 不能等于整个 Source Repository 根目录；请缩小到本次任务涉及的具体目录"
            )
        scope_label = f"{repo_id}：{scope.relative_to(repo_root).as_posix()}"

        if len(target_raws) == 0:
            raise ValueError("至少需要一个 --target")
        if len(target_raws) > 100:
            raise ValueError("单次预检最多允许 100 个明确目标；请拆分范围")

        target_paths = []
        for raw in target_raws:
            lexical = _absolute_path(raw, "--target")
            reparse = _first_reparse_component(lexical)
            if reparse:
                raise ValueError(f"删除目标路径包含 Symbolic Link / Junction：{reparse}")
            target = lexical.resolve()
            if not target.exists():
                raise ValueError(f"删除目标不存在：{target}")

            # 先判定绝对禁止路径；即使目标不在任务 scope 内，也给出清晰的安全原因。
            system_reason = _system_block_reason(target, home_path)
            if system_reason:
                raise ValueError(f"{system_reason}：{target}")
            protected_roots = [
                ("Project PKS Instance", instance),
                ("PKS Product Repository", product_root),
            ]
            for label, protected in protected_roots:
                if _is_within(target, protected) or _is_within(protected, target):
                    raise ValueError(f"禁止删除或覆盖 {label} 及其上级/内部路径：{target}")
            if _same_path(target, workspace) or _is_within(workspace, target):
                raise ValueError(f"禁止删除 Workspace 根目录或包含 Workspace 的上级目录：{target}")

            if not _is_within(target, repo_root) or _same_path(target, repo_root):
                raise ValueError(f"禁止删除 Source Repository 根目录或仓库外路径：{target}")
            if not _is_within(target, scope) or _same_path(target, scope):
                raise ValueError(f"删除目标必须严格位于任务范围内，不能等于或超出 scope：{target}")

            relative_parts = target.relative_to(repo_root).parts
            for part in relative_parts:
                if _protected_name(part):
                    raise ValueError(f"删除目标包含受保护的关键路径：{part}")

            target_git_probe = target if target.is_dir() else target.parent
            target_git_root = _git_root(target_git_probe)
            if target_git_root is None or not _same_path(target_git_root, repo_root):
                raise ValueError(
                    f"删除目标位于嵌套 Git 仓库或无法确定 Git Root：{target}"
                )
            if not target.is_dir() and not target.is_file():
                raise ValueError(f"目标不是普通文件或目录，拒绝删除：{target}")
            if target.is_dir() and not recursive:
                raise ValueError(f"目标是目录，必须显式提供 --recursive：{target}")

            target_paths.append(target)

        for index, path in enumerate(target_paths):
            for other in target_paths[index + 1:]:
                if _same_path(path, other) or _is_within(path, other) or _is_within(other, path):
                    raise ValueError(
                        f"删除目标重复或存在父子重叠，拒绝批量执行：{path} / {other}"
                    )

        for target in target_paths:
            inventory = {
                "file_count": 1 if target.is_file() else 0,
                "directory_count": 0,
                "total_bytes": target.stat().st_size if target.is_file() else 0,
                "scanned_entries": 1,
            }
            if target.is_dir():
                inventory = _scan_directory(target)
            git_changes = _git_status(repo_root, target)
            result["targets"].append({
                "path": str(target),
                "repository_id": repo_id,
                "task_scope": scope_label,
                "type": "directory" if target.is_dir() else "file",
                **inventory,
                "git_change_count": len(git_changes),
                "git_change_preview": git_changes[:10],
                "decision": "approval_required",
            })

        result["status"] = "approval_required"
        result["repository_root"] = str(repo_root)
        result["repository_id"] = repo_id
        result["message"] = (
            "预检通过，但不代表获得删除授权。执行前必须由用户明确授权这些精确路径；"
            "目录递归删除还必须确认文件数量、大小和 Git 未提交状态。"
        )
    except Exception as exc:  # noqa: BLE001
        result["status"] = "blocked"
        result["errors"].append(f"{exc.__class__.__name__}: {exc}")
        result["message"] = "删除预检被阻断；不要改用其他删除命令绕过检查。"

    return result
