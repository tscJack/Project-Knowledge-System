# -*- coding: utf-8 -*-
"""受控更新 Project PKS Instance 的产品受管文件。

本模块只处理 product-manifest.json 中声明的 instance_template：
- 不遍历、不覆盖 Instance 的 User-owned / Generated 数据；
- 通过安装基线 SHA-256 判断受管文件是否被本地修改；
- 无法证明文件未被修改时默认保留，必须逐文件显式接受覆盖；
- 写入前备份，写入失败回滚。
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 4

LOCK_REL = Path(".pks") / "managed-files.lock.yaml"
CONFIG_REL = Path(".pks") / "config.yaml"
LOCAL_PATHS_REL = Path(".pks") / "local-paths.yaml"
LOCK_SCHEMA_VERSION = 1
REQUIRED_RUNTIME_FILES = (
    "pks.py",
    "product-manifest.json",
    "scripts/pks_check.py",
    "scripts/pks_instance_upgrade.py",
)


class UpgradeBlocked(Exception):
    """无法安全执行升级。"""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _version(value: Any, label: str) -> tuple:
    """解析 SemVer 优先级；Build metadata 不参与比较。"""
    text = str(value or "").strip()
    match = re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?",
        text,
    )
    if not match:
        raise UpgradeBlocked(f"{label} 不是受支持的 SemVer：{text or '（缺失）'}")
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    prerelease = match.group(4)
    if prerelease is None:
        precedence = (1, ())  # 正式版高于相同 MAJOR.MINOR.PATCH 的任何预发行版
    else:
        identifiers = prerelease.split(".")
        if any(part.isdigit() and len(part) > 1 and part.startswith("0")
               for part in identifiers):
            raise UpgradeBlocked(f"{label} 含有不符合 SemVer 的前导零预发行标识：{text}")
        # SemVer：数字标识低于非数字标识；标识逐项比较，较短前缀优先级较低。
        ordered = tuple(
            (0, int(part)) if part.isdigit() else (1, part)
            for part in identifiers
        )
        precedence = (0, ordered)
    return major, minor, patch, precedence


def _safe_relative(value: Any, label: str) -> Path:
    raw = str(value or "").replace("\\", "/").strip()
    path = Path(raw)
    if (not raw or path.is_absolute() or
            any(part in ("", ".", "..") for part in path.parts) or
            re.match(r"^[A-Za-z]:", raw)):
        raise UpgradeBlocked(f"{label} 不是安全的仓库相对路径：{raw!r}")
    return path


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _is_reparse_point(path: Path) -> bool:
    """兼容 Python 3.11 Windows：识别 Symbolic Link / Junction / Reparse Point。"""
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _assert_no_symlink_components(root: Path, relative: Path, label: str) -> Path:
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if _is_reparse_point(cursor):
            raise UpgradeBlocked(f"{label} 路径包含 Symbolic Link / Junction，拒绝操作：{cursor}")
    resolved = cursor.resolve()
    if not _within(resolved, root):
        raise UpgradeBlocked(f"{label} 解析后超出根目录，拒绝操作：{cursor}")
    return cursor


def _validate_lock_schema(lock: dict) -> None:
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "managed-files-lock.schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        import jsonschema
        errors = sorted(
            jsonschema.Draft202012Validator(schema).iter_errors(lock),
            key=lambda err: list(err.absolute_path),
        )
    except Exception as exc:  # noqa: BLE001
        raise UpgradeBlocked(f"受管文件锁 Schema 无法加载：{exc}") from exc
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "<root>"
        raise UpgradeBlocked(f"{LOCK_REL} Schema 校验失败：{location}: {first.message}")


def _read_yaml(path: Path, label: str) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise UpgradeBlocked(f"{label} 无法解析：{exc.__class__.__name__}: {exc}") from exc
    if not isinstance(value, dict):
        raise UpgradeBlocked(f"{label} 顶层必须是 YAML 对象")
    return value


def _load_product(product_root: Path) -> tuple[dict, list[dict], str]:
    root = product_root.resolve()
    if not root.is_dir():
        raise UpgradeBlocked(f"Product Runtime 目录不存在：{root}")
    missing_runtime = [rel for rel in REQUIRED_RUNTIME_FILES if not (root / rel).is_file()]
    if missing_runtime:
        raise UpgradeBlocked("当前目录不是完整的 PKS Product Runtime，缺少：" +
                             "、".join(missing_runtime))
    try:
        manifest_bytes = (root / "product-manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise UpgradeBlocked(f"product-manifest.json 无法解析：{exc}") from exc
    if not isinstance(manifest, dict):
        raise UpgradeBlocked("product-manifest.json 顶层必须是 JSON 对象")

    compatibility = manifest.get("instance_upgrade")
    if not isinstance(compatibility, dict):
        raise UpgradeBlocked("product-manifest.json 缺少 instance_upgrade 兼容性契约")
    protocol = compatibility.get("protocol_version")
    if not isinstance(protocol, int) or isinstance(protocol, bool) or protocol < 1:
        raise UpgradeBlocked("instance_upgrade.protocol_version 必须是正整数")

    entries = manifest.get("instance_template")
    if not isinstance(entries, list) or not entries:
        raise UpgradeBlocked("product-manifest.json 的 instance_template 必须是非空数组")

    managed: list[dict] = []
    destinations: set[str] = set()
    digest_parts = [manifest_bytes]
    for item in entries:
        source_rel = _safe_relative(item, "instance_template 项")
        prefix = Path("templates") / "instance"
        try:
            destination_rel = source_rel.relative_to(prefix)
        except ValueError as exc:
            raise UpgradeBlocked(
                f"instance_template 项必须位于 templates/instance 下：{item}"
            ) from exc
        source = _assert_no_symlink_components(root, source_rel, "Product Source")
        if not source.is_file():
            raise UpgradeBlocked(f"产品实例模板文件不存在：{source_rel.as_posix()}")
        dest_key = destination_rel.as_posix()
        if dest_key in destinations:
            raise UpgradeBlocked(f"instance_template 存在重复目标路径：{dest_key}")
        destinations.add(dest_key)
        data = source.read_bytes()
        digest = _sha256(data)
        managed.append({
            "source": source_rel.as_posix(),
            "destination": destination_rel.as_posix(),
            "source_path": source,
            "data": data,
            "sha256": digest,
        })
        digest_parts.append(source_rel.as_posix().encode("utf-8"))
        digest_parts.append(data)

    revision = _sha256(b"\0".join(digest_parts))
    return manifest, managed, revision


def _validate_config_schema(config: dict, product_root: Path) -> None:
    schema_path = product_root / "schemas" / "config.schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        import jsonschema
        errors = sorted(
            jsonschema.Draft202012Validator(schema).iter_errors(config),
            key=lambda err: list(err.absolute_path),
        )
    except Exception as exc:  # noqa: BLE001
        raise UpgradeBlocked(f"Instance Config Schema 无法加载或校验：{exc}") from exc
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "<root>"
        raise UpgradeBlocked(f"Instance Config Schema 校验失败：{location}: {first.message}")


def _validate_compatibility(config: dict, manifest: dict, lock: dict | None) -> tuple[str, str]:
    pks_meta = config.get("pks")
    if not isinstance(pks_meta, dict):
        raise UpgradeBlocked(".pks/config.yaml 缺少 pks 对象")
    installed_text = pks_meta.get("product_version")
    target_text = manifest.get("product_version")
    installed = _version(installed_text, "Instance 已安装 product_version")
    target = _version(target_text, "当前 Product Runtime product_version")
    policy = manifest["instance_upgrade"]
    minimum = _version(policy.get("minimum_instance_version"), "minimum_instance_version")
    maximum_raw = policy.get("maximum_instance_version_exclusive")
    maximum = _version(maximum_raw, "maximum_instance_version_exclusive") if maximum_raw else None
    if maximum is not None and maximum <= minimum:
        raise UpgradeBlocked("产品 maximum_instance_version_exclusive 必须高于 minimum_instance_version")

    if config.get("schema_version") != 1:
        raise UpgradeBlocked(
            f"当前升级器仅支持 Instance Config schema_version=1，实际为：{config.get('schema_version')!r}"
        )
    if installed < minimum:
        raise UpgradeBlocked(
            f"Instance 版本 {installed_text} 低于当前产品支持的最低版本 {policy['minimum_instance_version']}；"
            "需要专门迁移路径，不能直接升级"
        )
    if maximum is not None and installed >= maximum:
        raise UpgradeBlocked(
            f"Instance 版本 {installed_text} 超出当前产品兼容范围（小于 {maximum_raw}）；"
            "不能直接升级"
        )
    if target < installed:
        raise UpgradeBlocked(
            f"当前 Product Runtime 版本 {target_text} 低于 Instance 版本 {installed_text}，拒绝降级"
        )
    protocol = int(policy["protocol_version"])
    minimum_protocol_raw = policy.get("minimum_protocol_version", protocol)
    if not isinstance(minimum_protocol_raw, int) or isinstance(minimum_protocol_raw, bool):
        raise UpgradeBlocked("产品 minimum_protocol_version 必须是整数")
    minimum_protocol = minimum_protocol_raw
    if minimum_protocol < 1 or minimum_protocol > protocol:
        raise UpgradeBlocked("产品升级协议兼容范围配置无效")
    if lock:
        old_protocol = lock.get("upgrade_protocol")
        if not isinstance(old_protocol, int):
            raise UpgradeBlocked("Instance 升级基线缺少有效的 upgrade_protocol")
        if old_protocol > protocol:
            raise UpgradeBlocked(
                f"Instance 升级协议版本 {old_protocol} 高于当前产品支持的 {protocol}，拒绝降级协议"
            )
        if old_protocol < minimum_protocol:
            raise UpgradeBlocked(
                f"Instance 升级协议版本 {old_protocol} 低于当前产品支持的最低协议 "
                f"{minimum_protocol}；需要专门迁移路径，不能直接升级"
            )
    return str(installed_text), str(target_text)


def _read_lock(instance: Path) -> dict | None:
    path = _assert_no_symlink_components(instance, LOCK_REL, "Instance Upgrade Lock")
    if not path.exists():
        return None
    lock = _read_yaml(path, str(LOCK_REL))
    if lock.get("schema_version") != LOCK_SCHEMA_VERSION:
        raise UpgradeBlocked(
            f"{LOCK_REL} schema_version 不受支持：{lock.get('schema_version')!r}"
        )
    _validate_lock_schema(lock)
    return lock


def initialize_managed_lock(instance_root: Path, product_root: Path,
                            product_version: str | None = None) -> bool:
    """B0 初始化安装基线；只创建，不覆盖已有锁文件。"""
    instance = Path(instance_root).resolve()
    lock_path = instance / LOCK_REL
    _assert_no_symlink_components(instance, LOCK_REL, "Instance Upgrade Lock")
    if lock_path.exists():
        return False
    manifest, entries, revision = _load_product(Path(product_root))
    config_path = instance / CONFIG_REL
    config = _read_yaml(config_path, str(CONFIG_REL))
    version_text = product_version or str(
        (config.get("pks") or {}).get("product_version") or manifest.get("product_version")
    )
    files: dict[str, dict] = {}
    for item in entries:
        relative = Path(item["destination"])
        destination = _assert_no_symlink_components(instance, relative, "Instance Destination")
        if not destination.is_file():
            continue
        current_hash = _sha256(destination.read_bytes())
        files[item["destination"]] = {
            "source": item["source"],
            "sha256": current_hash,
            "state": "managed" if current_hash == item["sha256"] else "preserved_local",
        }
    payload = {
        "schema_version": LOCK_SCHEMA_VERSION,
        "product_version": version_text,
        "product_revision": revision,
        "upgrade_protocol": int(manifest["instance_upgrade"]["protocol_version"]),
        "managed_files": files,
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    _validate_lock_schema(payload)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock_path.open("x", encoding="utf-8", newline="\n") as stream:
            yaml.safe_dump(payload, stream, allow_unicode=True, sort_keys=False)
        return True
    except FileExistsError:
        return False


def _replace_product_version(config_path: Path, version: str) -> bytes:
    original = config_path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    in_pks = False
    replaced = False
    out: list[str] = []
    for line in lines:
        if re.match(r"^pks\s*:\s*(?:#.*)?(?:\r?\n)?$", line):
            in_pks = True
            out.append(line)
            continue
        if in_pks and re.match(r"^[^\s#]", line):
            in_pks = False
        if in_pks and re.match(r"^\s{2}product_version\s*:", line):
            if replaced:
                raise UpgradeBlocked(".pks/config.yaml 的 pks.product_version 字段重复")
            newline = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
            suffix_match = re.search(r"(\s+#.*)$", line.rstrip("\r\n"))
            suffix = suffix_match.group(1) if suffix_match else ""
            out.append(f"  product_version: {json.dumps(version, ensure_ascii=False)}{suffix}{newline}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        raise UpgradeBlocked(".pks/config.yaml 缺少 pks.product_version，不能安全更新版本字段")
    return "".join(out).encode("utf-8")


def _git_root(path: Path) -> Path | None:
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


def _plan(instance: Path, product_root: Path,
          accept_managed: set[str]) -> dict:
    instance = instance.resolve()
    product_root = product_root.resolve()
    if not instance.is_dir():
        raise UpgradeBlocked(f"Instance 目录不存在：{instance}")
    if not (instance / CONFIG_REL).is_file():
        raise UpgradeBlocked(f"不是有效的 Project PKS Instance，缺少：{CONFIG_REL}")
    if _git_root(instance) != instance:
        raise UpgradeBlocked("Instance 必须拥有独立 Git Root；拒绝在 Workspace / 业务源码仓库边界内升级")
    for ancestor in instance.parents:
        if (ancestor / ".git").exists():
            raise UpgradeBlocked(
                f"Instance 位于上级 Git 仓库内部（{ancestor}）；拒绝在业务仓库或嵌套仓库边界内升级"
            )
    if _within(instance, product_root) or _within(product_root, instance):
        raise UpgradeBlocked("Instance 与 Product Repository 路径重叠，拒绝升级")

    manifest, entries, revision = _load_product(product_root)
    config_path = _assert_no_symlink_components(instance, CONFIG_REL, "Instance Config")
    config = _read_yaml(config_path, str(CONFIG_REL))
    _validate_config_schema(config, product_root)
    lock = _read_lock(instance)
    installed_version, target_version = _validate_compatibility(config, manifest, lock)
    previous_files = (lock or {}).get("managed_files") or {}
    actions: list[dict] = []
    accepted_seen: set[str] = set()
    latest_lock_files: dict[str, dict] = {}

    for item in entries:
        dest_key = item["destination"]
        relative = Path(dest_key)
        target = _assert_no_symlink_components(instance, relative, "Instance Destination")
        baseline = previous_files.get(dest_key)
        if baseline is not None and not isinstance(baseline, dict):
            raise UpgradeBlocked(f"{LOCK_REL} 中 {dest_key} 的记录格式错误")
        if not target.exists():
            actions.append({**item, "action": "add", "reason": "受管文件缺失"})
            latest_lock_files[dest_key] = {
                "source": item["source"], "sha256": item["sha256"], "state": "managed"
            }
            continue
        if not target.is_file():
            raise UpgradeBlocked(f"受管目标不是普通文件，拒绝覆盖：{target}")
        current_hash = _sha256(target.read_bytes())
        baseline_hash = (baseline or {}).get("sha256")
        baseline_state = (baseline or {}).get("state", "managed")
        if baseline_state == "preserved_local":
            # 保留身份优先：内容即使恰好等于当前模板，也不能静默解除保护。
            if dest_key in accept_managed:
                action = "accept"
                reason = "用户显式接受解除本地保留并采用当前产品模板"
                state = "managed"
                recorded_hash = item["sha256"]
                accepted_seen.add(dest_key)
            else:
                action = "preserve"
                reason = "此前已明确保留为 Instance 本地版本；持续保留其保护身份"
                state = "preserved_local"
                recorded_hash = current_hash
        elif current_hash == item["sha256"]:
            action = "current"
            reason = "已经是当前产品版本"
            state = "managed"
            recorded_hash = item["sha256"]
        elif baseline_hash and current_hash == baseline_hash and baseline_state == "managed":
            action = "update"
            reason = "文件未偏离上次安装基线"
            state = "managed"
            recorded_hash = item["sha256"]
        else:
            action = "review"
            reason = "旧 Instance 缺少基线或文件已被本地修改"
            state = "preserved_local"
            recorded_hash = current_hash
            if dest_key in accept_managed:
                action = "accept"
                reason = "用户显式接受覆盖本地文件"
                state = "managed"
                recorded_hash = item["sha256"]
                accepted_seen.add(dest_key)
        latest_lock_files[dest_key] = {
            "source": item["source"], "sha256": recorded_hash, "state": state
        }
        actions.append({**item, "action": action, "reason": reason})

    unknown_accepts = accept_managed - accepted_seen
    if unknown_accepts:
        raise UpgradeBlocked(
            "--accept-managed 指定了无需人工接受或不存在的路径：" +
            "、".join(sorted(unknown_accepts))
        )

    # 已从新 manifest 移除的旧受管文件只报告，不自动删除。
    current_destinations = {item["destination"] for item in entries}
    retired = sorted(set(previous_files) - current_destinations)

    # 若 Instance 已有本机路径文件且确认被 Git 忽略，则将其绑定指向本次正在运行的 Product Runtime。
    local_paths_update: bytes | None = None
    local_path_note = "未发现 local-paths.yaml；未创建本机路径文件"
    local_path = _assert_no_symlink_components(instance, LOCAL_PATHS_REL, "Instance Local Paths")
    if local_path.exists():
        if not local_path.is_file() or local_path.is_symlink():
            raise UpgradeBlocked(f"{LOCAL_PATHS_REL} 不是安全的普通文件")
        try:
            ignore = subprocess.run(
                ["git", "-C", str(instance), "check-ignore", "-q", "--", str(LOCAL_PATHS_REL.as_posix())],
                capture_output=True, shell=False, timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            ignore = None
        if ignore is not None and ignore.returncode == 0:
            local_data = _read_yaml(local_path, str(LOCAL_PATHS_REL))
            workspace_root = local_data.get("workspace_root")
            if not isinstance(workspace_root, str) or not Path(os.path.expandvars(workspace_root)).expanduser().is_absolute():
                raise UpgradeBlocked("local-paths.yaml 的 workspace_root 缺失或不是绝对路径")
            if local_data.get("product_root") != str(product_root):
                local_data["product_root"] = str(product_root)
                local_paths_update = yaml.safe_dump(
                    local_data, allow_unicode=True, sort_keys=False
                ).encode("utf-8")
                local_path_note = "将 product_root 更新为当前 Product Runtime"
            else:
                local_path_note = "Product Runtime 本机定位已是当前路径"
        else:
            local_path_note = "local-paths.yaml 未被 Git 忽略；为避免提交本机绝对路径，本次不改写该文件"

    config_update = _replace_product_version(config_path, target_version)
    lock_payload = {
        "schema_version": LOCK_SCHEMA_VERSION,
        "product_version": target_version,
        "product_revision": revision,
        "upgrade_protocol": int(manifest["instance_upgrade"]["protocol_version"]),
        "managed_files": latest_lock_files,
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    _validate_lock_schema(lock_payload)
    lock_update = yaml.safe_dump(
        lock_payload, allow_unicode=True, sort_keys=False
    ).encode("utf-8")

    return {
        "instance": instance,
        "product_root": product_root,
        "installed_version": installed_version,
        "target_version": target_version,
        "revision": revision,
        "actions": actions,
        "retired": retired,
        "config_update": config_update,
        "lock_update": lock_update,
        "diffs": {},
        "local_paths_update": local_paths_update,
        "local_path_note": local_path_note,
        "needs_update": (
            lock is None
            or installed_version != target_version
            or lock.get("product_revision") != revision
            or local_paths_update is not None
            or any(item["action"] in ("update", "add", "accept", "review") for item in actions)
        ),
    }


def _build_diffs(instance: Path, actions: list[dict]) -> dict[str, str]:
    """生成受管文件差异预览；二进制或非 UTF-8 文件只展示哈希，不猜测文本。"""
    result: dict[str, str] = {}
    for item in actions:
        if item["action"] not in ("update", "add", "accept", "review", "preserve"):
            continue
        destination = instance / item["destination"]
        old_bytes = destination.read_bytes() if destination.is_file() else b""
        new_bytes = item["data"]
        try:
            old_text = old_bytes.decode("utf-8").splitlines(keepends=True)
            new_text = new_bytes.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            result[item["destination"]] = (
                f"二进制/非 UTF-8 内容；旧 SHA-256={_sha256(old_bytes) if old_bytes else '（不存在）'}；"
                f"新 SHA-256={item['sha256']}"
            )
            continue
        diff = list(difflib.unified_diff(
            old_text, new_text,
            fromfile=f"Instance/{item['destination']}",
            tofile=f"Product/{item['source']}",
        ))
        result[item["destination"]] = "".join(diff) or "（文本内容无差异）"
    return result


def _print_plan(
    plan: dict, *, show_diff: bool = False,
    diff_file: str | None = None, details: bool = False,
    apply: bool = False,
) -> None:
    """默认输出升级摘要；完整清单和 Diff 按需展示。"""
    counts = {"current": 0, "update": 0, "add": 0, "accept": 0, "review": 0, "preserve": 0}
    for item in plan["actions"]:
        action = item["action"]
        counts[action] = counts.get(action, 0) + 1

    print("Instance Upgrade 执行计划" if apply else "Instance Upgrade 预检")
    print("──────────────────────────────────────────────")
    print(f"Instance       ：{plan['instance']}")
    print(f"产品版本       ：{plan['installed_version']} → {plan['target_version']}")
    print(f"兼容性         ：通过")
    print(f"升级状态       ：{'需要更新' if plan['needs_update'] else '无需更新'}")
    print(f"旧版遗留文件   ：{len(plan['retired'])} 个（只报告，不自动删除）")
    print(f"本机路径       ：{plan['local_path_note']}")
    print("")
    print("文件处理摘要")
    for key, label in [
        ("current", "当前"), ("update", "待更新"), ("add", "新增"),
        ("accept", "确认覆盖"), ("review", "人工审查"), ("preserve", "本地保留"),
    ]:
        print(f"  {label:<10}：{counts[key]}")

    attention = [
        item for item in plan["actions"]
        if item["action"] in ("update", "add", "accept", "review", "preserve")
    ]
    if attention:
        print("\n需要关注")
        labels = {
            "update": "待更新", "add": "新增", "accept": "确认覆盖",
            "review": "需人工审查", "preserve": "本地保留",
        }
        for item in attention:
            print(f"  [{labels[item['action']]}] {item['destination']}")
            if item["action"] in ("review", "preserve"):
                print(f"    {item['reason']}")
            if item["destination"] == "agent-system/CORE-RULES.md" and item["action"] == "preserve":
                print("    产品规则尚未同步；请先把项目专属规则迁入 CORE-RULES.local.md，审查后再显式接受产品文件更新。")

    if plan["retired"] and details:
        print("\n已从新版本清单移除（仅报告，不自动删除）")
        for path in plan["retired"]:
            print(f"  {path}")

    if details:
        print("\n完整文件清单")
        labels = {
            "current": "当前", "update": "更新", "add": "新增",
            "accept": "确认覆盖", "review": "需人工审查", "preserve": "保留本地",
        }
        for item in plan["actions"]:
            print(f"  [{labels.get(item['action'], item['action'])}] {item['destination']} — {item['reason']}")

    selected_diffs = plan.get("diffs", {})
    if diff_file is not None:
        selected_diffs = {diff_file: selected_diffs[diff_file]}
    elif not show_diff:
        selected_diffs = {}

    if selected_diffs:
        print("\n受管文件差异预览（最多展示 400 行）：")
        remaining = 400
        for path, diff in selected_diffs.items():
            if remaining <= 0:
                print("  ……其余差异已省略；使用 --diff-file 指定文件查看。")
                break
            print(f"\n--- {path} ---")
            rendered = diff.splitlines(keepends=True)
            for line in rendered[:remaining]:
                sys.stdout.write(line if line.endswith("\n") else line + "\n")
            remaining -= min(len(rendered), remaining)
            if len(rendered) > 400:
                print("  ……该文件差异过长，已截断。")
                remaining = 0

    if not apply:
        print("\n下一步")
        print("  查看详细清单：--details")
        print("  查看全部差异：--show-diff")
        print("  执行升级     ：添加 --yes")


def _atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """同目录原子替换；保留现有权限，新受管文件沿用产品模板权限。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".pks-tmp", dir=str(path.parent))
    temp_path = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)


def _apply(plan: dict) -> str:
    instance: Path = plan["instance"]
    changes: list[tuple[Path, bytes, int | None]] = []
    for item in plan["actions"]:
        if item["action"] in ("update", "add", "accept"):
            target = instance / item["destination"]
            target_mode = (
                stat.S_IMODE(target.stat().st_mode) if target.exists()
                else stat.S_IMODE(item["source_path"].stat().st_mode)
            )
            changes.append((target, item["data"], target_mode))
    changes.append((instance / CONFIG_REL, plan["config_update"], None))
    changes.append((instance / LOCK_REL, plan["lock_update"], None))
    if plan["local_paths_update"] is not None:
        changes.append((instance / LOCAL_PATHS_REL, plan["local_paths_update"], None))

    backup_root = Path(tempfile.mkdtemp(prefix="pks-instance-upgrade-backup-"))
    backup_index: list[dict] = []
    snapshots: list[tuple[Path, bytes | None, int | None]] = []
    try:
        for target, _payload, _mode in changes:
            original = target.read_bytes() if target.is_file() else None
            original_mode = stat.S_IMODE(target.stat().st_mode) if original is not None else None
            snapshots.append((target, original, original_mode))
            if original is not None:
                backup = backup_root / target.relative_to(instance)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
                backup_index.append({
                    "instance_path": target.relative_to(instance).as_posix(),
                    "backup_path": backup.relative_to(backup_root).as_posix(),
                    "sha256": _sha256(original),
                })
        metadata = {
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "instance": str(instance),
            "from_product_version": plan["installed_version"],
            "to_product_version": plan["target_version"],
            "product_revision": plan["revision"],
            "files": backup_index,
        }
        # 任何 Instance 写入前先逐项验证备份副本。
        for entry in backup_index:
            backup_file = backup_root / entry["backup_path"]
            if not backup_file.is_file() or _sha256(backup_file.read_bytes()) != entry["sha256"]:
                raise OSError(f"升级前备份完整性校验失败：{entry['instance_path']}")
        metadata["backup_integrity"] = "passed"
        (backup_root / "BACKUP-MANIFEST.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        written: list[Path] = []
        try:
            for target, payload, mode in changes:
                _atomic_write(target, payload, mode)
                written.append(target)
            # Post-write integrity check; on any mismatch restore every touched path.
            for item in plan["actions"]:
                target = instance / item["destination"]
                if item["action"] in ("update", "add", "accept"):
                    if _sha256(target.read_bytes()) != item["sha256"]:
                        raise OSError(f"升级后文件哈希不匹配：{item['destination']}")
            config = _read_yaml(instance / CONFIG_REL, str(CONFIG_REL))
            if (config.get("pks") or {}).get("product_version") != plan["target_version"]:
                raise OSError("升级后 config.yaml product_version 复核失败")
            _validate_config_schema(config, plan["product_root"])
            lock = _read_yaml(instance / LOCK_REL, str(LOCK_REL))
            _validate_lock_schema(lock)
            if lock.get("product_revision") != plan["revision"]:
                raise OSError("升级后 managed-files.lock.yaml product_revision 复核失败")
            if lock.get("product_version") != plan["target_version"]:
                raise OSError("升级后 managed-files.lock.yaml product_version 复核失败")
            lock_files = lock.get("managed_files") or {}
            for item in plan["actions"]:
                target = instance / item["destination"]
                if not target.is_file():
                    raise OSError(f"升级后受管文件缺失：{item['destination']}")
                actual_hash = _sha256(target.read_bytes())
                recorded = lock_files.get(item["destination"]) or {}
                if recorded.get("sha256") != actual_hash:
                    raise OSError(f"升级后受管文件锁哈希不匹配：{item['destination']}")
                if item["action"] in ("update", "add", "accept") and actual_hash != item["sha256"]:
                    raise OSError(f"升级后产品模板哈希不匹配：{item['destination']}")
                if item["action"] == "preserve" and recorded.get("state") != "preserved_local":
                    raise OSError(f"本地保留状态丢失：{item['destination']}")
        except Exception:
            for target, original, original_mode in reversed(snapshots):
                if original is None:
                    target.unlink(missing_ok=True)
                else:
                    _atomic_write(target, original, original_mode)
            raise
        report_lines = [
            "# PKS Instance Upgrade 执行报告", "",
            f"- 执行时间（UTC）：{metadata['created_at']}",
            f"- Instance：{instance}",
            f"- 产品版本：{plan['installed_version']} -> {plan['target_version']}",
            f"- Product Revision：{plan['revision']}",
            f"- 备份完整性：{metadata['backup_integrity']}",
            "- 升级后完整性：通过（受管文件哈希、Lock Schema、Lock 哈希、Config Schema 与产品版本均已复核）",
            "", "## 文件处理结果", "",
            "| Instance 相对路径 | 处理结果 | 原因 | 最终 SHA-256 |",
            "|---|---|---|---|",
        ]
        for item in plan["actions"]:
            target = instance / item["destination"]
            final_hash = _sha256(target.read_bytes()) if target.is_file() else "MISSING"
            reason = item["reason"].replace("|", "\\\\|")
            report_lines.append(
                f"| {item['destination']} | {item['action']} | {reason} | {final_hash} |"
            )
        report_lines.extend(["", "## 未自动删除的旧受管文件", ""])
        report_lines.extend(f"- {path}" for path in plan["retired"])
        if not plan["retired"]:
            report_lines.append("- 无")
        report_lines.extend([
            "", "## 备份证据", "",
            "- BACKUP-MANIFEST.json 记录备份文件路径与 SHA-256；备份副本在 Instance 写入前已逐项校验。",
            "- 本报告与备份清单位于同一备份目录。请保留整个目录，直到升级验收完成。",
            "", "## 保护边界", "",
            "- 未删除旧受管文件；未覆盖项目自有数据。",
            "- 本报告仅覆盖本次升级器实际处理的受管文件、配置版本字段和本机运行时定位。",
            "",
        ])
        (backup_root / "UPGRADE-REPORT.md").write_text("\n".join(report_lines), encoding="utf-8")
    except Exception:
        # Keep the backup directory for diagnosis/recovery even if the write rolled back.
        raise
    return str(backup_root)


def run_instance_upgrade(
    instance_root: Path, product_root: Path, *,
    apply: bool = False, accept_managed: list[str] | None = None,
    show_diff: bool = False, diff_file: str | None = None,
    details: bool = False,
) -> int:
    """执行只读预检或受控升级；只有 apply=True 才会写入。"""
    try:
        accepts = {
            _safe_relative(item, "--accept-managed").as_posix()
            for item in (accept_managed or [])
        }
        plan = _plan(Path(instance_root), Path(product_root), accepts)
        selected_diff = None
        if show_diff or diff_file is not None:
            plan["diffs"] = _build_diffs(plan["instance"], plan["actions"])
        if diff_file is not None:
            selected_diff = _safe_relative(diff_file, "--diff-file").as_posix()
            if selected_diff not in plan.get("diffs", {}):
                raise UpgradeBlocked(
                    f"--diff-file 指定的路径不属于本次可查看差异的受管文件：{selected_diff}"
                )
        _print_plan(
            plan, show_diff=show_diff, diff_file=selected_diff,
            details=details, apply=apply,
        )
        if not apply:
            print("\n本次为只读预检；未写入 Instance 文件。")
        review = [item for item in plan["actions"] if item["action"] == "review"]
        if not apply:
            print("")
            if plan["needs_update"]:
                print("[只读预检] 检测到 Instance 需要同步受管文件、安装基线或 Product Runtime 定位；本次未写入任何文件。检查差异后使用 --yes 执行升级。")
            else:
                print("[通过] Instance 已与当前 Product Runtime 一致，无需升级。")
            if review:
                print("[注意] 本地修改/缺少历史基线的文件默认保留；检查差异后可逐个使用 --accept-managed <相对路径> 明确接受覆盖。")
            return EXIT_OK
        if not plan["needs_update"]:
            print("")
            print("[通过] Instance 已是当前 Product Runtime 版本，无需写入或创建备份。")
            return EXIT_OK
        backup = _apply(plan)
        print("")
        print("[完成] Instance Upgrade 已完成。")
        print(f"[备份] 升级前文件备份：{backup}")
        print("[报告] Instance Upgrade 执行报告：" + str(Path(backup) / "UPGRADE-REPORT.md"))
        if review:
            print("[保留] 有本地修改或缺少基线的文件未覆盖；已记录为 preserved_local。")
        print("[说明] 未删除文件；未修改项目画像、仓库配置、工作记录、知识和 Skill。")
        return EXIT_OK
    except UpgradeBlocked as exc:
        print(f"[阻断] {exc}", file=sys.stderr)
        return EXIT_BLOCKED
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] Instance Upgrade 失败：{exc.__class__.__name__}: {exc}", file=sys.stderr)
        print("[说明] 若失败发生在写入阶段，升级器已尝试回滚全部已写文件。", file=sys.stderr)
        return EXIT_ERROR


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PKS Instance Upgrade（受控升级，不覆盖项目自有数据）")
    parser.add_argument("--instance", required=True, help="Project PKS Instance 绝对或相对路径")
    parser.add_argument("--yes", action="store_true", help="执行升级；不提供时仅做只读预检")
    parser.add_argument("--accept-managed", action="append", default=[], metavar="PATH",
                        help="显式接受覆盖一个本地修改或缺少历史基线的受管文件；可重复")
    parser.add_argument("--show-diff", action="store_true",
                        help="显示全部受影响受管文件的差异")
    parser.add_argument("--diff-file", metavar="PATH",
                        help="只显示指定受管文件的差异")
    parser.add_argument("--details", action="store_true",
                        help="显示完整文件处理清单")
    args = parser.parse_args(argv)
    product_root = Path(__file__).resolve().parents[1]
    return run_instance_upgrade(
        Path(args.instance), product_root,
        apply=bool(args.yes), accept_managed=args.accept_managed,
        show_diff=bool(args.show_diff), diff_file=args.diff_file,
        details=bool(args.details),
    )


if __name__ == "__main__":
    raise SystemExit(main())
