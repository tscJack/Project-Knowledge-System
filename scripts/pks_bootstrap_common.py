# -*- coding: utf-8 -*-
"""PKS Bootstrap 共用工具库。

供 b0_install.py / b1_profile.py / validate_instance.py / next_id.py 复用。
只依赖 Python 标准库 + PyYAML + jsonschema。

约定：
- 机器字段、状态枚举、路径、命令使用英文；面向用户的输出正文使用简体中文；
- 所有相对路径以 Project PKS Instance 根目录为基准解析；
- 不读取任何凭据/秘密文件内容；写入一律采用独占创建或"存在即校验"的幂等方式。
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path

import jsonschema
import yaml

# 退出码约定
EXIT_OK = 0        # 完成
EXIT_ERROR = 1     # 参数/内部错误
EXIT_PAUSED = 3    # 初始化暂停（可恢复）
EXIT_BLOCKED = 4   # 初始化被阻断（需用户处理）

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
PRODUCT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = PRODUCT_ROOT / "templates" / "instance"
ADAPTER_DIR = PRODUCT_ROOT / "adapters"

# 凭据/秘密文件：绝不读取内容（显式黑名单）
SECRET_FILE_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
    "id_rsa*", "id_ed25519*", "credentials*", "secrets*", "*.keystore",
    "gradle.properties",  # 常含私服凭据；存在即记录，不读取
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def today() -> str:
    return datetime.date.today().isoformat()


def load_yaml(path: Path):
    """加载 YAML 文件；失败时抛出异常，由调用方转为 blocked。"""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def dump_yaml(data, path: Path) -> None:
    """写 YAML（UTF-8、保留键序、sort_keys=False）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def validate_against(data, schema_name: str) -> list[str]:
    """返回结构错误列表；空列表 = 通过。"""
    schema = load_schema(schema_name)
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(data),
        key=lambda e: list(e.absolute_path),
    )
    return ["{}/{}: {}".format(
        "/".join(str(p) for p in e.absolute_path) or "<root>", e.json_path, e.message
    ) for e in errors]


def is_secret_file(name: str) -> bool:
    """按文件名（含通配）判断是否属于绝不读取内容的凭据文件。"""
    import fnmatch
    lowered = name.lower()
    return any(fnmatch.fnmatch(lowered, pat.lower()) for pat in SECRET_FILE_PATTERNS)


def is_within(child: Path, parent: Path) -> bool:
    """child 是否位于 parent 目录内部（含相等）。"""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def rel_path(base: Path, target: Path, allow_absolute: bool = False) -> str:
    """把 target 表示为相对 base（实例根）的 POSIX 路径。

    支持父/兄弟目录（如 ../backend-service、..）；仅用户显式要求时返回绝对路径。
    """
    import os
    base_r, target_r = base.resolve(), target.resolve()
    if target_r == base_r:
        return "."
    if allow_absolute:
        return str(target_r)
    try:
        return target_r.relative_to(base_r).as_posix()
    except ValueError:
        try:
            return os.path.relpath(target_r, base_r).replace("\\", "/")
        except (ValueError, OSError):
            # 跨盘符（Windows）等无法生成相对路径的场景：必须显式使用绝对路径
            raise ValueError(
                f"{target_r} 与实例根 {base_r} 之间无法生成相对路径（如跨盘符）；"
                f"请显式使用 --absolute-paths，或将实例与仓库放在同一盘符下"
            )


def derive_overall_status(stages: dict, first_task_discovery: dict | None = None) -> str:
    """按 Bootstrap 设计 §4.3 派生 overall_status（枚举见 bootstrap-state.schema.json）。

    规则：blocked > paused > 全部未开始 = not_started > 全部完成 = ready_for_first_task
    > 其余 = in_progress。
    """
    statuses = [v.get("status") for v in stages.values()]
    if "blocked" in statuses:
        return "blocked"
    if "paused" in statuses:
        return "paused"
    if all(s == "not_started" for s in statuses):
        return "not_started"
    if all(s == "completed" for s in statuses):
        return "ready_for_first_task"
    return "in_progress"


def new_stage(status: str, *, started_at: str | None = None,
              completed_at: str | None = None, breakpoint: str | None = None,
              blocked_reason: str | None = None, output_paths: list | None = None) -> dict:
    """构造符合 bootstrap-state.schema.json 的阶段对象。

    约束：status == completed 时必须携带 completed_at（Schema 条件规则）。
    """
    stage: dict = {"status": status}
    if started_at:
        stage["started_at"] = started_at
    if status == "completed":
        stage["completed_at"] = completed_at or today()
    if breakpoint is not None:
        stage["breakpoint"] = breakpoint
    if blocked_reason is not None:
        stage["blocked_reason"] = blocked_reason
    if output_paths is not None:
        stage["output_paths"] = output_paths
    return stage


def new_bootstrap_state(b0: dict, b1: dict, pending_items: list | None = None) -> dict:
    """构造合法的 .pks/bootstrap-state.yaml 内容。"""
    stages = {"B0": b0, "B1": b1}
    return {
        "schema_version": 1,
        "bootstrap": {
            "overall_status": derive_overall_status(stages),
            "current_stage": "B1" if (b0.get("status") == "completed"
                                      and b1.get("status") in ("not_started", "in_progress")) else (
                None if (b0.get("status") == "completed" and b1.get("status") == "completed")
                else ("B0" if b1.get("status") == "not_started" else None)),
            "stages": stages,
            "first_task_discovery": {"status": "not_started"},
            "paused_at": None,
            "blocked_reason": None,
            "pending_items": pending_items or [],
            "last_updated_at": today(),
        },
    }


def read_product_version() -> str:
    manifest = json.loads((PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8"))
    return manifest.get("product_version", "unknown")


def exclusive_write_text(path: Path, text: str) -> bool:
    """文件独占创建（open 'x'）；已存在返回 False，绝不覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return True
    except FileExistsError:
        return False


def exclusive_write_yaml(data, path: Path) -> bool:
    """YAML 数据独占创建；已存在返回 False。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            f.write(payload)
        return True
    except FileExistsError:
        return False


def scan_max_seq(directory: Path, prefix: str) -> int:
    """从目录扫描 <prefix>-<PROJECT-CODE>-### 的最大序号；无记录返回 0。"""
    if not directory.exists():
        return 0
    pat = re.compile(rf"^{re.escape(prefix)}-[A-Z][A-Z0-9]*-(\d{{3,}})")
    max_seq = 0
    for entry in directory.iterdir():
        m = pat.match(entry.name)
        if m:
            max_seq = max(max_seq, int(m.group(1)))
    return max_seq


def print_zh(*args, **kwargs):
    """以 UTF-8 输出中文摘要（Windows 控制台安全）。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    print(*args, **kwargs)
