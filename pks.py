#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PKS 简化项目接入与自动初始化 CLI（B09）。

普通开发者入口：

    python pks.py init             # 交互式向导：Git Clone → B0 → B1 → 校验
    python pks.py doctor           # 检查 Python / Git / Python 依赖与产品文件
    python pks.py runtime list     # 查看静态注册的 Runtime 工具
    python pks.py runtime check    # 只读检查 Runtime 固定入口

设计基线：PKS-FD-ONBOARD-001 v0.2（PKS-Simplified-Project-Onboarding-Functional-Design）；
产品需求：PKS-Product-Requirements-v0.5 §16。

本文件是编排层：复用 scripts/b0_install.py（B0）、scripts/b1_profile.py（B1）、
scripts/validate_instance.py、scripts/pks_check.py，不复制其核心业务逻辑。

顶层仅导入 Python 标准库，保证缺少 PyYAML / jsonschema 时仍能进入向导、
展示计划并执行 .venv 依赖自举；两个第三方包只在依赖确认可用后延迟导入。

安全约定（摘要，详见设计文档 §10）：
- 用户最终确认前不执行 pip 安装、远端探测、Clone、Git init 或任何写入；
- 依赖只安装到产品仓库本地 .venv，不写全局环境、不改 PATH；
- 所有外部命令使用参数数组且 shell=False；
- URL 支持 http/https/ssh:// 与 SSH SCP（内网 IP/域名、自定义端口、多级 Group、
  Host Alias、IPv6）；HTTP 需用户确认未加密风险；拒绝 userinfo 凭据与凭据参数；
- 不覆盖任何已有目录 / 文件；运行状态只记录脱敏信息。
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import datetime
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Callable, Optional

# ---------------------------------------------------------------- 常量

EXIT_OK = 0        # 成功
EXIT_ERROR = 1     # 内部错误
EXIT_USAGE = 2     # 参数错误
EXIT_PAUSED = 3    # 可恢复暂停（与 B0/B1 语义一致）
EXIT_BLOCKED = 4   # 安全阻断

PRODUCT_ROOT = Path(__file__).resolve().parent
INSTANCE_NAME = "project-pks"
STATE_DIRNAME = ".pks-init"
RUNTIME_DEPS = [("PyYAML", "yaml"), ("jsonschema", "jsonschema")]
VENV_RELAUNCH_MARK = "PKS_CLI_VENV_RELAUNCH"
CONFIRMED_MARK = "PKS_CLI_PLAN_CONFIRMED"

# 一次 init 调用开始时固定的"当前终端目录"。为保证同一次初始化中默认路径稳定，
# 所有默认 Workspace 计算均以此为准；cmd_init 入口设置，未设置时回退 Path.cwd()。
_INIT_CWD: Optional[Path] = None


def init_cwd() -> Path:
    """返回本次初始化的基准终端目录（绝对路径）。"""
    return _INIT_CWD if _INIT_CWD is not None else Path.cwd()

# 产品文件完整性检查（doctor 与 Phase 0 共用）
REQUIRED_PRODUCT_FILES = [
    "product-manifest.json",
    "requirements.txt",
    "scripts/b0_install.py",
    "scripts/b1_profile.py",
    "scripts/validate_instance.py",
    "scripts/pks_check.py",
    "scripts/pks_bootstrap_common.py",
    "scripts/agent_entry.py",
    "scripts/pks_runtime.py",
    "scripts/pks_delete_guard.py",
    "scripts/pks_instance_upgrade.py",
    "schemas/managed-files-lock.schema.json",
    "schemas/config.schema.json",
    "schemas/project-profile.schema.json",
    "schemas/bootstrap-state.schema.json",
    "schemas/workspace-pointer.schema.json",
    "templates/instance/AGENTS.md",
    "adapters/AGENTS.md",
    "adapters/CLAUDE.md",
]

REPO_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

REPO_STATUS = (
    # 旧字段（兼容未完成的旧运行状态）
    "planned", "validated", "cloning", "staged", "placed", "failed",
    # BUG-B09-RESUME-001：细分真实阶段（Git 对象 / Checkout / 放置 / 失败原因）
    "remote_verified", "clone_started", "clone_failed",
    "checkout_incomplete", "checkout_ready", "placement_started",
    "branch_mismatch",
)
CHECKOUT_READY = "checkout_ready"
UNPLACED_STATUSES = set(REPO_STATUS) - {"placed"}
RUN_PHASES = ("planned", "preparing", "cloning", "placing", "b0_running",
              "b1_running", "validating", "completed", "paused", "blocked", "failed")


def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _ensure_utf8(stream) -> None:
    """管道 / 重定向输出统一 UTF-8；Windows 控制台保留原生宽字符 API（避免 GBK 乱码）。"""
    try:
        if stream is None or stream.isatty():
            return
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass


def out(*args) -> None:
    """以 UTF-8 输出中文信息（Windows 控制台安全）。"""
    _ensure_utf8(sys.stdout)
    print(*args)


def err(*args) -> None:
    _ensure_utf8(sys.stderr)
    print(*args, file=sys.stderr)


# ---------------------------------------------------------------- URL 校验与脱敏
#
# B09 增量修正：URL 语法解析/校验/脱敏/错误分类委托给独立模块 scripts/git_url.py
# （支持 http / https / ssh:// / SSH SCP、内网 IP 与域名、自定义端口、多级 Group、
# 反向代理子路径、URL 编码路径、SSH Host Alias、IPv6 标准形式、.git 可选）。
# 本文件仅保留兼容包装与编排层专用逻辑。

sys.path.insert(0, str(PRODUCT_ROOT / "scripts"))
from agent_entry import (  # noqa: E402
    agent_entry_is_linked,
    claude_entry_delegates_to_agents,
)
from git_url import (  # noqa: E402  标准库实现，无第三方依赖
    classify_git_failure as _git_classify_failure,
    redact_git_url,
    validate_git_url_syntax as _git_validate_syntax,
)
import pks_ui as ui  # noqa: E402  统一终端输出（标准库）
from pks_runtime import (  # noqa: E402
    TOOL_BY_ID, RuntimeExecutionError, check_runtime, describe_tool, execute_tool,
    format_check_report, list_tools,
)


def product_version() -> str:
    """从产品 Manifest 读取版本（Banner 显示用；不硬编码）。"""
    try:
        data = json.loads((PRODUCT_ROOT / "product-manifest.json")
                          .read_text(encoding="utf-8"))
        return str(data.get("product_version") or "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


# ---------------------------------------------------------------- 统一中文输出辅助

def _status(status: str, text: str, detail: str = "") -> None:
    """打印一行中文状态（颜色仅在交互终端启用）。"""
    line = ui.format_status(status, text, sys.stdout)
    out(line + (f" — {detail}" if detail else ""))


def _section(title: str) -> None:
    out("")
    out(ui.section(title, stream=sys.stdout))
    out("")


def _banner() -> None:
    """简洁品牌区 + 欢迎语（替代旧双线大框）。"""
    out(ui.brand_header(product_version(), stream=sys.stdout))
    out("")
    out(ui.welcome_block(stream=sys.stdout))


def _step(current: int) -> None:
    """输出步骤导航（1 项目配置 / 2 仓库配置 / 3 确认初始化）。"""
    out("")
    out(ui.step_nav(current, stream=sys.stdout))
    out("")


def _footer() -> None:
    """底部页脚：PKS 主品牌 + 低调 LHM（全界面仅此一处）。"""
    out("")
    out(ui.footer(stream=sys.stdout))


def validate_against(data, schema_name: str) -> list[str]:
    """按产品 Schema（schemas/<name>）校验数据；返回错误列表（空 = 通过）。

    仅在运行依赖确认可用后调用（jsonschema 延迟导入）。
    """
    import json
    import jsonschema
    schema = json.loads(
        (PRODUCT_ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(data),
        key=lambda e: list(e.absolute_path),
    )
    return ["{}/{}: {}".format(
        "/".join(str(p) for p in e.absolute_path) or "<root>", e.json_path, e.message)
        for e in errors]


def sanitize_url(url: str) -> str:
    """日志脱敏：去除 userinfo、疑似凭据查询参数与 fragment；SCP 形式原样保留。"""
    return redact_git_url(url)


def sanitize_git_output(text: str) -> str:
    """子进程输出脱敏：抹掉嵌入凭据 / userinfo 的 URL（防御性；输入校验已拒绝凭据 URL）。"""
    text = re.sub(r"(https?|ssh)://[^/@\s]+:[^@\s]+@", r"\1://***@", text or "")
    return re.sub(r"(https?|ssh)://[^/@\s]+@", r"\1://***@", text)


def validate_git_url_detailed(raw: str) -> tuple[bool, str, str, dict]:
    """第一层语法校验（无网络）。返回 (ok, 中文错误, clone_url, info)。

    info 含 kind（http/https/ssh_uri/scp）与 insecure_http 标记。
    第二层可达性/认证/仓库存在性由 execute_plan 用 git ls-remote --heads 验证。
    """
    ok, msg, info = _git_validate_syntax(raw)
    if not ok:
        return False, msg, "", {}
    return True, "", info["clone_url"], {"kind": info.get("kind", ""),
                                         "insecure_http": info.get("kind") == "http",
                                         "warnings": info.get("warnings", [])}


def validate_git_url(raw: str) -> tuple[bool, str, str]:
    """兼容包装：返回 (ok, 中文错误说明, 校验通过的 URL)。"""
    ok, msg, clean, _info = validate_git_url_detailed(raw)
    return ok, msg, clean


# ---------------------------------------------------------------- slug / 项目 ID

def ascii_slug(name: str) -> Optional[str]:
    """生成小写 ASCII slug；无可用内容返回 None（由调用方走稳定哈希后备）。"""
    keep = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    while "--" in keep:
        keep = keep.replace("--", "-")
    return keep or None


def make_project_id(seed: str) -> tuple[str, bool]:
    """从种子推导稳定 project id；无 ASCII slug 时用 project-<hash> 后备。

    返回 (project_id, used_hash_fallback)。
    """
    slug = ascii_slug(seed)
    if slug:
        return slug, False
    digest = hashlib.sha256((seed or "").encode("utf-8")).hexdigest()[:8]
    return f"project-{digest}", True


def url_repo_name(url: str) -> str:
    """从 Git URL 提取仓库名（去掉 .git 后缀）。"""
    tail = url.rstrip("/").split("/")[-1] if "/" in url else url.split(":")[-1]
    return re.sub(r"\.git$", "", tail) or "project"


# ---------------------------------------------------------------- 依赖与产品检查

def dep_status() -> dict:
    """检查运行依赖导入可用性；绝不在此触发安装。"""
    import importlib.util
    return {name: importlib.util.find_spec(module) is not None
            for name, module in RUNTIME_DEPS}


def venv_python(product_root: Path = PRODUCT_ROOT) -> Optional[Path]:
    cand = product_root / ".venv" / ("Scripts" if os.name == "nt" else "bin") / (
        "python.exe" if os.name == "nt" else "python3")
    return cand if cand.exists() else None


def ensure_runtime_imports() -> None:
    """执行阶段前置：确认 yaml/jsonschema 可导入，否则给出中文修复指引。"""
    status = dep_status()
    missing = [name for name, module in RUNTIME_DEPS if not status[name]]
    if missing:
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] 当前解释器缺少运行依赖：{', '.join(missing)}。\n"
            "       请运行 python pks.py doctor 查看详情，或在产品仓库执行：\n"
            "       python -m pip install -r requirements.txt")


class SystemExitWithCode(Exception):
    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message


def check_product_files(product_root: Path = PRODUCT_ROOT) -> list[str]:
    return [rel for rel in REQUIRED_PRODUCT_FILES
            if not (product_root / rel).exists()]


def git_executable() -> Optional[str]:
    """返回当前 Python 进程可通过 PATH 找到的 git 可执行文件路径，否则 None。

    所有需要调用 git 的路径都依赖它；初始化前置阶段先检查，避免把
    "git 不在 PATH" 以 FileNotFoundError: [WinError 2] 的形式抛给普通用户。
    """
    return shutil.which("git")


def git_missing_message() -> str:
    """Git 缺失时的用户可读提示（不泄漏 WinError / 输入错误语义）。"""
    return (
        "初始化失败：未检测到 Git 命令。\n"
        "当前初始化需要调用 Git，但系统无法找到 git 可执行程序。\n"
        "请检查：\n"
        "  1. 是否已安装 Git for Windows（或对应平台 Git）。\n"
        "  2. Git 是否已加入 PATH。\n"
        "  3. 重新打开 PowerShell / 终端后再试。\n"
        "可执行 git --version 确认 Git 是否可用。"
    )


def _run_git(args: list[str], *, timeout: int | None = None) -> Optional[subprocess.CompletedProcess]:
    """安全执行 git 只读命令：git 不可用时返回 None，不抛 FileNotFoundError。

    用于初始化前置探测等"git 缺失也应优雅降级"的场景。执行性操作（Clone /
    B0/B1）仍需前置 git 检查保证可用性，不在此处静默吞错。
    """
    if not git_executable():
        return None
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True,
                              shell=False, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except (FileNotFoundError, OSError):
        return None


def product_git_root() -> Optional[str]:
    """产品仓库 Git Root（只读探测）；无 .git 或 git 不可用时返回 None。"""
    r = _run_git(["-C", str(PRODUCT_ROOT), "rev-parse", "--show-toplevel"])
    return r.stdout.strip() or None if (r and r.returncode == 0) else None


def git_root_of(path: Path) -> Optional[str]:
    """任意目录的 Git Root（只读探测）；git 不可用时返回 None。"""
    r = _run_git(["-C", str(path), "rev-parse", "--show-toplevel"])
    return r.stdout.strip() or None if (r and r.returncode == 0) else None


def nearest_existing_git_root(path: Path) -> Optional[Path]:
    """从 path（或其最近存在的祖先）沿父目录向上查找含 .git 的目录。

    用于 Workspace 尚不存在时的祖先 Git Root 检查（设计 Phase 1 第 7 步）。
    """
    probe = path.resolve()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    for cand in (probe, *probe.parents):
        if (cand / ".git").exists():
            return cand
    return None


# ---------------------------------------------------------------- InitPlan

@dataclasses.dataclass
class RepositorySpec:
    id: str
    clone_url: str          # 用户输入的 Git URL（已通过 validate_git_url 校验）
    target_name: str        # workspace 下最终目录名（首版固定 = id）
    insecure_http: bool = False   # HTTP 传输未加密（向导已确认或参数模式 --yes 授权）
    branch: str = ""        # 目标代码分支；空 = 远端默认分支（自动选择）

    def sanitized_url(self) -> str:
        return sanitize_url(self.clone_url)

    def branch_label(self) -> str:
        """计划/摘要展示用分支说明（保留原分支名，不翻译用户数据）。"""
        return self.branch if self.branch else "远端默认分支（自动选择）"


@dataclasses.dataclass
class InitPlan:
    """单一初始化计划：所有执行步骤只消费此结构，不重新推导参数。"""
    project_name: str
    project_id: str
    workspace: str
    instance_name: str
    repositories: list  # list[RepositorySpec]
    instance_path: str = ""   # PKS Instance 独立目录；空 = workspace/instance_name 默认

    def canonical(self) -> dict:
        """计划规范快照（URL 已脱敏，不含任何凭据）。plan_hash 基于此计算。

        branch 仅在显式指定时写入快照：空分支保持与既有状态文件一致的哈希。
        """
        repos = []
        for r in self.repositories:
            item = {"id": r.id, "remote": r.sanitized_url(),
                    "target_name": r.target_name}
            if getattr(r, "branch", ""):
                item["branch"] = r.branch
            repos.append(item)
        return {
            "project_name": self.project_name,
            "project_id": self.project_id,
            "workspace": str(Path(self.workspace).resolve()),
            "instance_name": self.instance_name,
            "instance_path": str(self.instance_dir().resolve()),
            "repositories": repos,
        }

    def plan_hash(self) -> str:
        payload = json.dumps(self.canonical(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def instance_dir(self) -> Path:
        if self.instance_path:
            return Path(self.instance_path)
        return Path(self.workspace) / self.instance_name

    def repo_final_dir(self, repo: RepositorySpec) -> Path:
        return Path(self.workspace) / repo.target_name


# ---------------------------------------------------------------- 运行状态

def state_dir(workspace: Path) -> Path:
    return workspace / STATE_DIRNAME


def state_file(workspace: Path) -> Path:
    return state_dir(workspace) / "state.json"


def load_state(workspace: Path) -> Optional[dict]:
    p = state_file(workspace)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise SystemExitWithCode(
            EXIT_BLOCKED, f"[阻断] {p} 无法解析（不可信状态，不自动接管）：{e.__class__.__name__}: {e}")


def save_state(workspace: Path, state: dict) -> None:
    """原子持久化运行状态：临时文件 → 完整 JSON 校验 → replace（§9）。

    失败时不写正式 state.json；临时文件保留供诊断，不写入 Git 凭据。
    """
    state["updated_at"] = now_iso()
    p = state_file(workspace)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    json.loads(payload)  # 写入前完整校验
    tmp = p.parent / f".state.json.tmp.{uuid.uuid4().hex}"
    try:
        tmp.write_text(payload, encoding="utf-8")
        json.loads(tmp.read_text(encoding="utf-8"))  # 落盘后回读校验
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def transition(workspace: Path, state: dict, phase: str,
               note: str = "") -> None:
    """阶段转换：记录时间 + 阶段（不写凭据），并原子持久化。"""
    state["phase"] = phase
    entries = state.setdefault("transitions", [])
    entries.append({"at": now_iso(), "phase": phase,
                    "note": sanitize_git_output(note)[:300]})
    save_state(workspace, state)


def set_repo_status(workspace: Path, state: dict, rid: str, status: str,
                    **fields) -> None:
    """仓库状态转换：单处写入状态与附加事实，原子持久化 + 时间记录。"""
    rs = repo_state(state, rid)
    rs["status"] = status
    for key, value in fields.items():
        rs[key] = value
    entries = state.setdefault("transitions", [])
    entries.append({"at": now_iso(), "repository": rid, "status": status})
    save_state(workspace, state)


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
            {"id": r.id, "remote": r.sanitized_url(), "target_name": r.target_name,
             "branch": r.branch or None,
             "status": "planned", "staging_path": None, "final_path": None,
             "last_error_code": None}
            for r in plan.repositories
        ],
        "b0_status": "not_started",
        "b1_status": "not_started",
        "agent_entry_status": entry_status,
        "last_error": None,
    }


# ---------------------------------------------------------------- 路径预检（无网络、无写入）

def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def same_path(a: Path, b: Path) -> bool:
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


def precheck_resume_paths(plan: InitPlan, state: dict) -> list[str]:
    """--resume 预检：逐项验证既有路径归属于本 run（Git Root / remote / 状态一致）。"""
    errors: list[str] = []
    ws = Path(plan.workspace).resolve()

    git_root = nearest_existing_git_root(ws)
    prod_root = product_git_root()
    if git_root is not None:
        if prod_root and is_within(git_root, Path(prod_root)):
            errors.append(f"Workspace 位于 PKS 产品仓库内部（{git_root}）")
        else:
            errors.append(f"Workspace 位于现有 Git 仓库内部（{git_root}）")

    for rstate in state["repositories"]:
        rid = rstate["id"]
        final = (ws / rstate["target_name"]).resolve()
        if rstate["status"] == "placed":
            if not final.is_dir():
                errors.append(f"状态记录 placed 但目录缺失：{rid}（{final}）")
                continue
            root = git_root_of(final)
            if root is None or not same_path(root, final):
                errors.append(f"已放置仓库 Git Root 与计划不一致：{rid}（{root}）")
            remote = git_remote_url(final)
            if remote is None or sanitize_url(remote) != rstate["remote"]:
                errors.append(f"已放置仓库 origin remote 与计划不一致：{rid}")
        elif final.exists():
            errors.append(
                f"仓库 {rid} 尚未放置但目标目录已存在（不属于本 run，不接管）：{final}")

    inst = plan.instance_dir()
    if inst.exists():
        boot = read_bootstrap_status(inst)
        b0 = ((boot or {}).get("bootstrap", {}).get("stages", {})
              .get("B0", {}).get("status")) if boot else None
        if b0 is None and not (inst / ".pks").exists():
            # BUG-B09-RESUME-001：部分完成的 B0（git init + 模板，无 config/state）
            # 是合法的恢复现场；仅当模板与产品模板无冲突时允许继续，B0 负责补齐。
            from b0_install import check_partial_instance  # 延迟导入
            partial, conflicts, _missing = check_partial_instance(inst)
            if not partial or conflicts:
                errors.append(
                    f"实例目录已存在但不含 PKS 结构或模板有冲突（不自动接管）：{inst}"
                    + ("；冲突：" + ", ".join(conflicts) if conflicts else ""))
            else:
                _status("info", f"检测到部分完成的 B0 实例（模板无冲突）：{inst}")
    return errors


# ---------------------------------------------------------------- Agent 入口决策（只读）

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


def claude_entry_outlook(workspace: Path, entry_status: str) -> str:
    """计划展示用：CLAUDE.md 处理策略预告（只读判断）。"""
    if entry_status == "needs_manual_merge":
        return "待人工合并后处理（AGENTS.md 需人工合并前不创建 CLAUDE.md）"
    if (workspace / "CLAUDE.md").exists():
        return "已存在（永不覆盖）"
    return "将创建（AGENTS.md 入口有效且 CLAUDE.md 不存在时独占创建）"


REPO_ROLE_LABELS = {
    "backend": "后端仓库",
    "frontend": "前端仓库",
    "app": "单仓库 / Monorepo",
}


def repo_display_label(rid: str) -> str:
    return REPO_ROLE_LABELS.get(rid, "附加仓库")


def entry_status_label(entry_status: str) -> str:
    return {
        "will_create": "将创建",
        "already_linked": "已存在且已包含 PKS 引用",
        "needs_manual_merge": "已存在但需人工合并（不覆盖）",
        "created": "已创建",
    }.get(entry_status, entry_status or "待确认")


# ---------------------------------------------------------------- 计划渲染与确认

def render_plan(plan: InitPlan, entry: str, entry_status: str,
                deps_missing: list[str], resume: bool) -> str:
    ws = Path(plan.workspace).resolve()
    inst = plan.instance_dir().resolve()
    external_inst = not is_within(inst, ws)
    lines = ["", ui.section("三、初始化计划", stream=sys.stdout), ""]
    lines.append(ui.step_nav(3, stream=sys.stdout))
    lines.append("")
    lines += [
        "项目基本信息：",
        f"  项目名称     ：{plan.project_name}",
        f"  Project ID   ：{plan.project_id}",
        f"  Workspace    ：{ws}"
        + ("（将创建）" if not ws.exists() else "（已存在，仅新增本计划目录）"),
        f"  PKS 实例目录 ：{inst}"
        + ("（独立路径，可在 Workspace 外部 / 不同盘符）" if external_inst else ""),
        "",
        "代码仓库：",
        "",
    ]
    for r in plan.repositories:
        lines += [
            f"[{repo_display_label(r.id)} {r.id}]",
            f"  Git 地址    ：{r.sanitized_url()}",
            f"  代码分支    ：{r.branch_label()}",
            f"  放置目录    ：{plan.repo_final_dir(r)}",
            "",
        ]
    http_repos = [r.id for r in plan.repositories if getattr(r, "insecure_http", False)]
    if http_repos:
        lines.append(f"HTTP 警告：{', '.join(http_repos)} 使用 HTTP 明文传输"
                     "（内网 Git 服务可用；传输未加密，建议 SSH / HTTPS）")
        lines.append("")
    lines += [
        "Agent 入口：",
        f"  AGENTS.md   ：{entry_status_label(entry_status)}"
        + (f"（策略：{entry}）" if entry else "（不传入口）"),
        f"  CLAUDE.md   ：{claude_entry_outlook(ws, entry_status)}",
        "",
        "执行范围：",
        "  1. 远端仓库验证",
        "  2. 克隆到临时目录",
        "  3. 仓库安全放置",
        "  4. 创建 PKS 实例（B0）",
        "  5. 生成项目画像（B1）",
        "  6. 完成实例校验",
    ]
    if resume:
        lines.append("  （--resume：从 .pks-init/state.json 恢复；已放置仓库不重复 Clone）")
    if deps_missing:
        lines += [
            f"  依赖安装：当前解释器缺少 {', '.join(deps_missing)}；确认后将在产品仓库创建隔离 "
            f".venv 并按 requirements.txt 安装（{', '.join(deps_missing)}），"
            "随后用 .venv Python 自动继续；不写入全局 Python、不修改 PATH",
        ]
    lines += [
        "",
        "不执行：",
        "  1. 安装源码依赖",
        "  2. 执行项目 Build / Test",
        "  3. 数据库迁移",
        "  4. submodule 初始化",
        "  5. 项目代码运行",
        "  6. 不覆盖任何已有文件",
    ]
    return "\n".join(lines)


def ask_confirm(prompt: str = "确认执行初始化？[y] 确认 / [n] 取消：") -> bool:
    try:
        answer = (
            ask_input(prompt)
            if _WIZARD_NAVIGATION_CONTEXT
            else input(prompt)
        )
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes", "是")


# ---------------------------------------------------------------- Git 操作（参数数组，shell=False）

def git_ls_remote(url: str) -> tuple[int, str, str, bool]:
    """第二层：git ls-remote --heads <url> 验证真实可达性（参数数组，shell=False）。

    使用 --heads 而非 --symref HEAD：空仓库合法且可识别（rc=0、无输出），
    不要求仓库必须已有分支。返回 (rc, stdout, 脱敏 stderr, timed_out)。
    认证走系统 SSH Agent / ~/.ssh/config / Git Credential Manager，PKS 不收集凭据。
    """
    try:
        r = subprocess.run(
            ["git", "ls-remote", "--heads", url],
            capture_output=True, shell=False, encoding="utf-8", errors="replace",
            timeout=180)
    except subprocess.TimeoutExpired:
        return 124, "", "git ls-remote 超时（180 秒无响应）", True
    return r.returncode, r.stdout or "", sanitize_git_output(r.stderr or ""), False


def classify_git_failure(stderr: str, rc: int) -> tuple[str, str]:
    """对 git 访问失败输出分类（DNS/连接/超时/认证/TLS/仓库不存在等），见 git_url 模块。"""
    return _git_classify_failure(stderr, rc)


def parse_remote_heads(stdout: str) -> set[str]:
    """解析 `git ls-remote --heads` 输出，返回远端分支名集合。"""
    heads: set[str] = set()
    for line in (stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            name = parts[1][len("refs/heads/"):].strip()
            if name:
                heads.add(name)
    return heads


def validate_branch_name(branch: str) -> tuple[bool, str]:
    """分支名称格式校验：git check-ref-format --branch（参数数组，shell=False）。"""
    name = (branch or "").strip()
    if not name:
        return True, ""
    if name.startswith("-"):
        return False, f"分支名称不能以 - 开头：{name}"
    try:
        r = subprocess.run(
            ["git", "check-ref-format", "--branch", name],
            capture_output=True, shell=False, encoding="utf-8", errors="replace",
            timeout=30)
    except Exception as e:  # noqa: BLE001
        return False, f"无法校验分支名称（{e.__class__.__name__}）：{name}"
    if r.returncode != 0:
        return False, f"分支名称不合法（git check-ref-format --branch 拒绝）：{name}"
    return True, ""


def git_current_branch(repo: Path) -> Optional[str]:
    """读取仓库实际检出分支（只读）；空仓库 / 分离 HEAD 无法确定时返回 None。"""
    r = subprocess.run(
        ["git", "-C", str(repo), "branch", "--show-current"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    value = (r.stdout or "").strip()
    return value or None


def git_clone(
    url: str,
    target: Path,
    branch: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
) -> tuple[int, str]:
    """流式执行 Git Clone，并将真实 Git 进度交给可选回调。

    返回契约保持为 (退出码, 脱敏后的 stderr)，供现有失败恢复流程继续使用。
    --progress 确保 stderr 被管道捕获时 Git 仍输出进度；不估算或伪造百分比。
    """
    cmd = ["git"]
    if os.name == "nt":
        cmd += ["-c", "core.longpaths=true"]
    cmd += ["clone", "--progress"]
    if branch:
        cmd += ["--branch", branch]
    cmd += ["--", url, str(target)]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        shell=False,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    events: queue.Queue = queue.Queue()
    stderr_lines: list[str] = []

    def pump_stderr() -> None:
        pending: list[str] = []
        try:
            assert proc.stderr is not None
            while True:
                char = proc.stderr.read(1)
                if not char:
                    break
                if char in ("\r", "\n"):
                    if pending:
                        events.put(("line", "".join(pending)))
                        pending.clear()
                else:
                    pending.append(char)
        except Exception as exc:  # noqa: BLE001
            events.put(("reader_error", f"读取 Git Clone 输出失败：{exc.__class__.__name__}"))
        finally:
            if pending:
                events.put(("line", "".join(pending)))
            events.put(("done", ""))

    reader = threading.Thread(target=pump_stderr, name="pks-git-clone-stderr", daemon=True)
    started_at = time.monotonic()
    deadline = started_at + 3600
    reader.start()
    timed_out = False

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            proc.kill()
            break
        try:
            event, value = events.get(timeout=min(0.2, remaining))
        except queue.Empty:
            continue
        if event == "done":
            break
        if event == "reader_error":
            stderr_lines.append(value)
            continue
        stderr_lines.append(value)
        if progress_callback is not None:
            try:
                progress_callback(sanitize_git_output(value))
            except Exception:  # noqa: BLE001
                # 进度展示失败不能中断 Git Clone 或破坏可恢复现场。
                pass

    if timed_out:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        stderr_lines.append("git clone 超过 3600 秒，已终止")
        reader.join(timeout=1)
        return 124, sanitize_git_output("\n".join(stderr_lines))

    try:
        returncode = proc.wait(timeout=max(1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        reader.join(timeout=1)
        stderr_lines.append("git clone 超过 3600 秒，已终止")
        return 124, sanitize_git_output("\n".join(stderr_lines))
    reader.join(timeout=1)

    if returncode == 0 and os.name == "nt" and (target / ".git").is_dir():
        # 仅在本次 staging 仓库本地启用；不写全局 / 系统 Git 配置。
        subprocess.run(
            ["git", "-C", str(target), "config", "core.longpaths", "true"],
            capture_output=True, shell=False, encoding="utf-8", errors="replace")
    return returncode, sanitize_git_output("\n".join(stderr_lines))


class CloneProgressReporter:
    """TTY 使用单行动态进度；日志模式仅输出阶段切换和 25% 节点。"""

    labels = {
        "Enumerating objects": "枚举对象",
        "Counting objects": "统计对象",
        "Compressing objects": "压缩对象",
        "Receiving objects": "接收对象",
        "Resolving deltas": "解析差异",
    }
    pattern = re.compile(
        r"(?:remote:\s*)?(Enumerating objects|Counting objects|Compressing objects|"
        r"Receiving objects|Resolving deltas):\s*(\d+)%"
    )

    def __init__(self, repository_id: str):
        self.repository_id = repository_id
        self.stream = sys.stdout
        try:
            self.tty = bool(self.stream.isatty())
        except Exception:
            self.tty = False
        self.last_phase: Optional[str] = None
        self.last_percent: Optional[int] = None
        self.last_bucket: Optional[int] = None
        self.last_width = 0
        self.line_open = False

    def finish(self) -> None:
        """结束当前动态行，保证后续状态不会接在进度行末尾。"""
        if self.line_open:
            print(file=self.stream, flush=True)
            self.line_open = False
            self.last_width = 0

    def __call__(self, line: str) -> None:
        match = self.pattern.search(line)
        if not match:
            return
        phase, raw_percent = match.groups()
        percent = min(100, max(0, int(raw_percent)))
        if phase != self.last_phase:
            self.finish()
            self.last_phase = phase
            self.last_percent = None
            self.last_bucket = None

        if self.tty:
            if percent == self.last_percent:
                return
            self.last_percent = percent
            rendered = (
                ui.format_status(
                    "running", f"仓库克隆：{self.repository_id}", self.stream
                )
                + f" — {self.labels[phase]} {percent}%"
            )
            padding = " " * max(0, self.last_width - len(rendered))
            print("\r" + rendered + padding, end="", file=self.stream, flush=True)
            self.last_width = len(rendered)
            self.line_open = True
            if percent >= 100:
                self.finish()
            return

        # 管道 / 日志捕获模式不支持原位刷新；每阶段最多输出 0/25/50/75/100 节点。
        bucket = 100 if percent >= 100 else (percent // 25) * 25
        if bucket == self.last_bucket:
            return
        self.last_bucket = bucket
        _status(
            "running",
            f"仓库克隆：{self.repository_id}",
            f"{self.labels[phase]} {percent}%",
        )


def clone_progress_callback(repository_id: str) -> CloneProgressReporter:
    """创建根据终端能力选择展示策略的 Clone 进度回调。"""
    return CloneProgressReporter(repository_id)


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

def b0_exit_meaning(rc: int) -> str:
    return {0: "completed", 3: "paused", 4: "blocked", 1: "error"}.get(
        rc, f"error(rc={rc})")


def read_bootstrap_status(instance: Path) -> Optional[dict]:
    """读取实例 bootstrap-state.yaml；PyYAML 由 ensure_runtime_imports 保证可用。"""
    import yaml  # 延迟导入：仅依赖确认后执行
    p = instance / ".pks" / "bootstrap-state.yaml"
    if not p.exists():
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except Exception:
        return None


def _print_subprocess_output(text: str, verbose: bool, stream_name: str,
                             label: str) -> None:
    """仅在详细模式或失败诊断时打印子脚本原始输出。"""
    body = sanitize_git_output((text or "").strip())
    if not body or not verbose:
        return
    out(f"  {label}原始技术输出（{stream_name}）：")
    for line in body.splitlines():
        out("    " + line)


def run_b0(plan: InitPlan, entry: str, verbose: bool = False) -> tuple[int, str]:
    """调用 scripts/b0_install.py（子进程、参数数组、捕获输出、记录退出码）。

    编排层始终传 --instance-path（启用 workspace 基准路径契约 + 本机定位文件）；
    --instance-name 保持默认 project-pks（逻辑名）。直接调用 B0 的维护者
    仍可使用旧的 --instance-name 方式，行为不变。
    """
    cmd = [sys.executable, str(PRODUCT_ROOT / "scripts" / "b0_install.py"),
           "--workspace", str(Path(plan.workspace).resolve()),
           "--instance-path", str(plan.instance_dir().resolve()),
           "--git", "--entry", entry]
    for r in plan.repositories:
        cmd += ["--repo", f"{r.id}={plan.repo_final_dir(r).resolve()}"]
    proc = subprocess.run(cmd, shell=False, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    _print_subprocess_output(proc.stdout, verbose, "stdout", "B0 ")
    if proc.returncode != 0:
        if proc.stderr:
            _print_subprocess_output(proc.stderr, True, "stderr", "B0 ")
        elif not verbose:
            _print_subprocess_output(proc.stdout, True, "stdout", "B0 ")
    return proc.returncode, b0_exit_meaning(proc.returncode)


def _print_b1_compact_summary(output_text: str) -> None:
    """从 B1 的正式摘要中提取有用画像字段，避免把内部扫描日志全部展开。"""
    values: dict[str, str] = {}
    for raw_line in sanitize_git_output(output_text or "").splitlines():
        line = raw_line.strip()
        for key in (
            "项目形态", "项目用途", "主要语言", "主要框架",
            "项目能力", "未知信息",
        ):
            prefix = key + "："
            if line.startswith(prefix):
                values[key] = line[len(prefix):].strip()

    shape = values.get("项目形态", "").split("（", 1)[0].strip()
    languages = values.get("主要语言", "").strip()
    frameworks = values.get("主要框架", "").strip()
    capabilities = values.get("项目能力", "").strip()
    profile_parts = [
        value for value in (shape, languages, frameworks, capabilities)
        if value and value != "尚未识别"
    ]
    if profile_parts:
        out("  项目画像：" + " · ".join(profile_parts))

    pending = []
    purpose = values.get("项目用途", "")
    if not purpose or purpose in ("待确认", "尚未识别", "unknown", "未知"):
        pending.append("项目用途")
    else:
        purpose_display = purpose if len(purpose) <= 80 else purpose[:80] + "…"
        out("  项目用途：" + purpose_display)
    if frameworks == "尚未识别":
        pending.append("主要框架")
    unknown_match = re.search(r"([0-9]+)[ ]*项", values.get("未知信息", ""))
    unknown_count = int(unknown_match.group(1)) if unknown_match else 0
    if pending or unknown_count:
        detail = "、".join(pending) if pending else "其他信息"
        if unknown_count:
            detail += f"（画像中记录未知项 {unknown_count} 项）"
        out("  待补充：" + detail)


def run_b1(plan: InitPlan, project_name: Optional[str],
           verbose: bool = False) -> int:
    """调用 scripts/b1_profile.py；未确认的 purpose/lifecycle 不传入。"""
    inst = plan.instance_dir().resolve()
    cmd = [sys.executable, str(PRODUCT_ROOT / "scripts" / "b1_profile.py"),
           "--instance", str(inst), "--project-id", plan.project_id]
    if project_name:
        cmd += ["--project-name", project_name]
    proc = subprocess.run(cmd, shell=False, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    _print_subprocess_output(proc.stdout, verbose, "stdout", "B1 ")
    if proc.returncode != 0:
        if proc.stderr:
            _print_subprocess_output(proc.stderr, True, "stderr", "B1 ")
        elif not verbose:
            _print_subprocess_output(proc.stdout, True, "stdout", "B1 ")
    elif not verbose:
        _print_b1_compact_summary(proc.stdout)
    return proc.returncode


# ---------------------------------------------------------------- 最终验证

def final_verification(plan: InitPlan,
                       entry_status: str = "will_create",
                       details: Optional[list[str]] = None
                       ) -> tuple[bool, list[tuple[str, str, str]], str]:
    """逐项验证（设计 Phase 9）。返回 (all_must_pass_ok, rows, pks_check_summary)。

    details 非 None 时收集 validate_instance / pks_check 的逐行输出（--verbose 完整明细）。
    """
    inst = plan.instance_dir().resolve()
    rows: list[tuple[str, str, str]] = []

    def row(label: str, ok: Optional[bool], detail: str = ""):
        status = {True: "Passed", False: "Failed", None: "Skipped"}[ok]
        rows.append((status, label, detail))

    # 1) validate_instance.py（Config / Bootstrap State / Profile Schema + 派生核对）
    r = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "validate_instance.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    vi_ok = r.returncode == 0
    if details is not None:
        details.append("validate_instance.py 输出：")
        details.extend(sanitize_git_output(
            (r.stdout or "") + (r.stderr or "")).strip().splitlines())
    row("实例配置校验（validate_instance.py：Schema 与状态派生）", vi_ok,
        "" if vi_ok else sanitize_git_output((r.stdout or "") + (r.stderr or "")).strip()[-300:])

    # 2) 读取 config 与 Profile，核对 Repository 集合一致
    config_ids: set[str] = set()
    profile_ids: set[str] = set()
    profile_repos: dict[str, dict] = {}
    try:
        import yaml  # 延迟导入
        cfg = yaml.safe_load((inst / ".pks" / "config.yaml").read_text(encoding="utf-8"))
        config_ids = set((cfg.get("repositories") or {}).keys())
        prof = yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))
        profile_ids = {x.get("id") for x in (prof.get("topology", {}).get("repositories") or [])}
        profile_repos = {x.get("id"): x for x in
                         (prof.get("topology", {}).get("repositories") or [])
                         if isinstance(x, dict)}
        plan_ids = {r.id for r in plan.repositories}
        row("Config 仓库集合与计划一致", config_ids == plan_ids,
            f"config={sorted(config_ids)} plan={sorted(plan_ids)}")
        row("Profile 仓库集合与 Config 一致", profile_ids == config_ids,
            f"profile={sorted(profile_ids)} config={sorted(config_ids)}")
        # Profile project.id 稳定
        row("Profile project.id 与计划一致", prof.get("project", {}).get("id") == plan.project_id,
            str(prof.get("project", {}).get("id")))
    except Exception as e:  # noqa: BLE001
        row("Config / Profile 读取核对", False, f"{e.__class__.__name__}: {e}")

    # 3) Git 边界：实例独立 Git Root；各源码仓库 Root 严格等于最终目录；同级不嵌套
    inst_root = git_root_of(inst)
    row("实例独立 Git Root 与实例目录一致", inst_root is not None
        and same_path(inst_root, inst), str(inst_root))
    for repo in plan.repositories:
        final = plan.repo_final_dir(repo).resolve()
        root = git_root_of(final)
        ok = root is not None and same_path(root, final)
        row(f"仓库 Git Root 严格一致：{repo.id}", ok, str(root))
        remote = git_remote_url(final)
        row(f"仓库 origin remote 匹配计划：{repo.id}",
            remote is not None and sanitize_url(remote) == repo.sanitized_url(),
            sanitize_url(remote or ""))
        nesting_bad = is_within(final, inst) or is_within(inst, final)
        row(f"仓库与实例无嵌套：{repo.id}", not nesting_bad)
        actual_branch = git_current_branch(final)
        if repo.branch:
            row(f"仓库实际检出分支与指定一致：{repo.id}", actual_branch == repo.branch,
                f"实际={actual_branch or '（无法确定）'} 指定={repo.branch}")
        row(f"Profile 记录实际检出分支：{repo.id}",
            (profile_repos.get(repo.id) or {}).get("branch") == actual_branch,
            f"profile={(profile_repos.get(repo.id) or {}).get('branch')} "
            f"actual={actual_branch}")

    # 4) Agent 入口：按入口决策核对（needs_manual_merge 表示保留用户文件，属预期结果）
    ag = Path(plan.workspace).resolve() / "AGENTS.md"
    if entry_status == "needs_manual_merge":
        row("Agent 入口保持人工合并（用户 AGENTS.md 未覆盖）", ag.exists() or ag.is_symlink(),
            "如需接入，请将 PKS 指针加入 AGENTS.md 后重跑校验")
    else:
        ok_ag = False
        if ag.is_file() and not ag.is_symlink():
            try:
                text = ag.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            ok_ag = agent_entry_is_linked(text)
        row("Workspace AGENTS.md 引用实例定位（显式定位链）", ok_ag,
            "" if ok_ag else "入口文件不存在或未引用实例")

    # 4.5) Workspace 指针契约：存在、Schema 通过、指向本实例
    pointer_path = Path(plan.workspace).resolve() / ".pks-workspace.yaml"
    try:
        import yaml  # 延迟导入
        pointer = yaml.safe_load(pointer_path.read_text(encoding="utf-8")) \
            if pointer_path.exists() else None
    except Exception as e:  # noqa: BLE001
        pointer = None
        rows.append(("Failed", "Workspace 指针 .pks-workspace.yaml",
                     f"无法解析：{e.__class__.__name__}"))
    if pointer is None:
        rows.append(("Failed", "Workspace 指针 .pks-workspace.yaml",
                     "文件缺失（实例定位单一事实）"))
    else:
        errs = validate_against(pointer, "workspace-pointer.schema.json")
        rows.append(("Failed" if errs else "Passed",
                     "Workspace 指针 -> workspace-pointer.schema.json",
                     "; ".join(errs[:2]) if errs else ""))
        rows.append(("Passed" if same_path(pointer.get("pks_instance_path", ""),
                                           inst) else "Failed",
                     "Workspace 指针 pks_instance_path == 实例目录",
                     str(pointer.get("pks_instance_path"))))

    # 5) pks_check.py all（完整离线检查；如实区分 通过/失败/跳过/阻断）
    r = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "pks_check.py"),
         "all", "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    out_text = sanitize_git_output((r.stdout or "") + (r.stderr or ""))
    if details is not None:
        details.append("pks_check.py all 输出：")
        details.extend(out_text.strip().splitlines())
    summary = ""
    for line in out_text.splitlines():
        if line.startswith("SUMMARY:") or line.startswith("汇总："):
            summary = line.strip()
    if not summary:
        summary = f"pks_check.py all 退出码 {r.returncode}（无汇总输出）"
    for line in out_text.splitlines():
        if line.startswith(("[Failed]", "[Blocked]", "[失败]", "[阻断]")):
            rows.append(("Failed", "pks_check 明细", line.strip()[:200]))
    check_ok = r.returncode == 0
    row("pks_check.py all（实例完整检查）", check_ok, summary)

    must_pass = [x for x in rows if x[0] == "Failed"]
    return (len(must_pass) == 0), rows, summary


def parse_check_summary(summary: str) -> dict:
    """解析 pks_check 汇总行；兼容中文与历史英文格式。"""
    counts = {"passed": 0, "failed": 0, "skipped": 0, "blocked": 0}
    text = summary or ""
    for pattern, key in (
        (r"通过=(\d+)", "passed"), (r"Passed=(\d+)", "passed"),
        (r"失败=(\d+)", "failed"), (r"Failed=(\d+)", "failed"),
        (r"跳过=(\d+)", "skipped"), (r"Skipped=(\d+)", "skipped"),
        (r"阻断=(\d+)", "blocked"), (r"Blocked=(\d+)", "blocked"),
    ):
        m = re.search(pattern, text)
        if m:
            counts[key] = int(m.group(1))
    return counts


# ---------------------------------------------------------------- 执行管线

def update_phase(workspace: Path, state: dict, phase: str) -> None:
    transition(workspace, state, phase)


def repo_state(state: dict, rid: str) -> dict:
    return next(r for r in state["repositories"] if r["id"] == rid)


def print_failure_summary(state: dict, *, stage: str, repo: str = "",
                          command: str = "", reason: str = "",
                          suggestion: str = "", raw: str = "",
                          verbose: bool = False) -> None:
    """失败摘要（§6.3）：阶段 / 仓库 / 命令 / 原因 / 已完成阶段 / 残留 / 恢复建议。"""
    ws = Path(state.get("workspace") or ".")
    out("")
    out(ui.section("初始化失败摘要", stream=sys.stdout))
    out(f"  失败阶段   ：{stage}")
    if repo:
        out(f"  失败仓库   ：{repo}")
    if command:
        out(f"  失败命令   ：{command}")
    out(f"  失败原因   ：{reason or '未知（详见原始技术输出）'}")
    completed: list[str] = []
    placed = [r["id"] for r in state.get("repositories", [])
              if r.get("status") == "placed"]
    if placed:
        completed.append("仓库安全放置：" + ", ".join(placed))
    if state.get("b0_status") == "completed":
        completed.append("创建 PKS 项目实例（B0）")
    if state.get("b1_status") == "completed":
        completed.append("生成项目最小画像（B1）")
    out("  已完成阶段 ：" + ("；".join(completed) if completed else "无"))
    partial: list[str] = []
    for r in state.get("repositories", []):
        sp = r.get("staging_path")
        if sp and Path(sp).exists():
            partial.append(f"staging 目录保留：{sp}")
        fp = r.get("final_path")
        if fp and Path(fp).exists():
            partial.append(f"最终目录存在：{fp}")
    inst = state.get("instance_path")
    if inst and Path(inst).exists():
        partial.append(f"实例目录存在：{inst}")
    out("  部分放置   ：" + ("；".join(partial) if partial else "无"))
    sdir = state_dir(ws)
    out("  清理状态   ：" + (f"尚未清理，现场已保留：{sdir}"
                            if sdir.exists() else "已清理"))
    if suggestion:
        out(f"  恢复建议   ：{suggestion}")
    if raw and raw.strip():
        lines = sanitize_git_output(raw).strip().splitlines()
        if not verbose:
            lines = lines[-10:]
        out(f"  原始技术输出（{'完整' if verbose else '末尾'}）：")
        for line in lines:
            out("    " + line)
    out("")


def execute_plan(plan: InitPlan, entry: str, state: dict,
                 project_name: Optional[str], verbose: bool = False) -> int:
    """按阶段执行：preparing → cloning → placing → B0 → B1 → validating → completed。

    所有阶段都从 state.json 读写推进，保证中断可恢复、幂等。
    """
    workspace = Path(plan.workspace).resolve()
    update_phase(workspace, state, "preparing")
    _section("四、初始化执行进度")
    out("正在初始化 PKS，以下为各阶段真实状态：")
    out("")

    # ---- preparing：创建 workspace 与 staging（确认已取得）----
    workspace.mkdir(parents=True, exist_ok=True)
    staging_root = staging_root_for(workspace, state["run_id"])
    staging_root.mkdir(parents=True, exist_ok=True)

    # ---- staging reconciliation（BUG-B09-RESUME-001）：状态字段不单独作为权威 ----
    update_phase(workspace, state, "cloning")
    spec_by_id = {r.id: r for r in plan.repositories}

    for rstate in state["repositories"]:
        if rstate.get("status") == "placed":
            continue
        spec = spec_by_id[rstate["id"]]
        if spec.branch and not rstate.get("branch"):
            rstate["branch"] = spec.branch
        probe = probe_staging(rstate, spec.clone_url,
                              plan.repo_final_dir(spec),
                              empty_ok=rstate.get("note") == "empty_repository")
        kind = probe["status"]
        if kind == "no_staging":
            continue
        if kind == "checkout_ready":
            set_repo_status(workspace, state, rstate["id"], "checkout_ready",
                            head=probe["head"], tracked_files=probe["tracked"],
                            branch=probe.get("branch"),
                            last_error_code=None, last_error_kind=None)
            _status("done", f"已恢复仓库暂存（staging）：{rstate['id']}",
                    f"{probe['detail']}；不重复 Clone")
            continue
        # 其余分类一律不允许 Clone 覆盖；先保全现场并暂停 / 阻断
        set_repo_status(workspace, state, rstate["id"], kind,
                        last_error_kind=kind)
        state["last_error"] = f"{rstate['id']}: {probe['detail']}"
        rc_code = EXIT_BLOCKED if kind in ("repository_corrupt",
                                            "remote_mismatch",
                                            "placement_conflict") else EXIT_PAUSED
        transition(workspace, state, "blocked" if rc_code == EXIT_BLOCKED
                   else "paused", f"{kind}: {rstate['id']}")
        _status("blocked" if rc_code == EXIT_BLOCKED else "paused",
                f"仓库暂存探测：{rstate['id']}", f"{kind}：{probe['detail']}")
        print_failure_summary(
            state, stage="仓库暂存（staging）探测", repo=rstate["id"],
            reason=probe["detail"],
            suggestion="未执行 Clone / 放置 / B0；现场已保留，修复后运行 "
                       "python pks.py init --resume", verbose=verbose)
        return rc_code

    # ---- 远端验证：仅仍未验证的仓库（checkout_ready 不再访问网络）----
    for rstate in state["repositories"]:
        if rstate.get("status") not in ("planned", "validated", "failed",
                                        "clone_failed"):
            continue
        spec = spec_by_id[rstate["id"]]
        _status("running", f"远端仓库验证：{rstate['id']}",
                f"分支={spec.branch_label()}")
        rc, _so, se, timed_out = git_ls_remote(spec.clone_url)
        if rc != 0:
            if timed_out:
                code = "timeout"
                zh = "连接超时：git ls-remote 180 秒无响应"
            else:
                code, zh = classify_git_failure(se, rc)
            set_repo_status(workspace, state, rstate["id"], "clone_failed",
                            last_error_code=rc, last_error_kind=code)
            transition(workspace, state, "paused", f"ls-remote {code}: {rstate['id']}")
            state["last_error"] = f"ls-remote {code}: {rstate['id']}"
            _status("failed", f"远端仓库验证：{rstate['id']}", zh)
            print_failure_summary(
                state, stage="远端仓库验证", repo=rstate["id"],
                command=f"git ls-remote --heads {spec.sanitized_url()}",
                reason=f"{zh}（分类：{code}）",
                suggestion="已保留运行状态；请检查网络、仓库地址与凭据后运行 "
                           "python pks.py init --resume",
                raw=se, verbose=verbose)
            return EXIT_PAUSED
        heads = parse_remote_heads(_so)
        if spec.branch and spec.branch not in heads:
            code = "branch_not_found"
            zh = f"远端仓库不存在指定分支：{spec.branch}"
            set_repo_status(workspace, state, rstate["id"], "clone_failed",
                            last_error_code=code, last_error_kind=code)
            transition(workspace, state, "paused",
                       f"branch not found: {rstate['id']}")
            state["last_error"] = f"branch not found: {rstate['id']} ({spec.branch})"
            _status("failed", f"远端仓库验证：{rstate['id']}", zh)
            print_failure_summary(
                state, stage="远端仓库验证", repo=rstate["id"],
                command=f"git ls-remote --heads {spec.sanitized_url()}",
                reason=zh,
                suggestion="请检查仓库地址和分支名称，确认目标分支存在后重试；"
                           "不会自动回退到远端默认分支。",
                raw="\n".join(sorted(heads)), verbose=verbose)
            return EXIT_PAUSED
        if not _so.strip():
            rstate["note"] = "empty_repository"
            _status("info", f"{rstate['id']} 是空仓库（尚无分支）",
                    "将按空仓库接入，不影响后续 B0/B1")
        set_repo_status(workspace, state, rstate["id"], "remote_verified")
        _status("done", f"远端仓库验证：{rstate['id']}",
                f"目标分支={spec.branch_label()}")

    # ---- Clone：仅 remote_verified / validated（staging 不存在）----
    for rstate in state["repositories"]:
        if rstate.get("status") not in ("remote_verified", "validated"):
            continue
        spec = spec_by_id[rstate["id"]]
        staging = staging_root / rstate["id"]
        if spec.branch:
            rstate["branch"] = spec.branch
        set_repo_status(workspace, state, rstate["id"], "clone_started",
                        staging_path=str(staging))
        _status("running", f"仓库克隆：{rstate['id']}",
                f"分支={spec.branch_label()}；正在接收 Git 实时进度")
        clone_started_at = time.monotonic()
        progress_reporter = clone_progress_callback(rstate["id"])
        try:
            rc, se = git_clone(
                spec.clone_url, staging, spec.branch,
                progress_callback=progress_reporter,
            )
        finally:
            progress_reporter.finish()
        clone_elapsed = max(0, int(time.monotonic() - clone_started_at))
        if rc != 0:
            set_repo_status(workspace, state, rstate["id"], "clone_failed",
                            last_error_code=rc)
            transition(workspace, state, "paused", f"clone failed: {rstate['id']}")
            _status("failed", f"仓库克隆：{rstate['id']}",
                    f"退出码 {rc}；耗时 {clone_elapsed} 秒")
            clone_cmd = "git clone" + (f" --branch {spec.branch}" if spec.branch else "") \
                + f" -- {spec.sanitized_url()} {staging}"
            print_failure_summary(
                state, stage="仓库克隆", repo=rstate["id"], command=clone_cmd,
                reason=f"git clone 失败（退出码 {rc}）",
                suggestion="staging 与运行状态均已保留；请检查仓库地址、分支名称与"
                           "网络/凭据后运行 python pks.py init --resume",
                raw=se, verbose=verbose)
            return EXIT_PAUSED
        probe = probe_staging(rstate, spec.clone_url,
                              plan.repo_final_dir(spec),
                              empty_ok=rstate.get("note") == "empty_repository")
        if probe["status"] != "checkout_ready":
            set_repo_status(workspace, state, rstate["id"],
                            probe["status"], last_error_kind=probe["status"])
            transition(workspace, state, "paused",
                       f"{probe['status']}: {rstate['id']}")
            _status("failed", f"仓库克隆后校验：{rstate['id']}",
                    f"{probe['status']}：{probe['detail']}")
            suggestion = ("请确认目标分支存在且与指定分支一致后重试；"
                          "不会自动回退到远端默认分支。"
                          if probe["status"] == "branch_mismatch" else
                          "staging 已保留；修复后运行 python pks.py init --resume")
            print_failure_summary(
                state, stage="仓库克隆后校验", repo=rstate["id"],
                reason=f"{probe['status']}：{probe['detail']}",
                suggestion=suggestion, verbose=verbose)
            return EXIT_PAUSED
        if has_gitmodules(staging):
            _status("warning", f"{rstate['id']} 含 .gitmodules",
                    "按设计未初始化 submodule，仅报告")
        set_repo_status(workspace, state, rstate["id"], "checkout_ready",
                        head=probe["head"], tracked_files=probe["tracked"],
                        branch=probe.get("branch"))
        _status("done", f"仓库克隆：{rstate['id']}",
                f"实际分支={probe.get('branch') or '（空仓库）'}；耗时 {clone_elapsed} 秒")

    # ---- placing：安全移动到最终目录（不覆盖、放置后完整校验）----
    update_phase(workspace, state, "placing")
    for rstate in state["repositories"]:
        if rstate.get("status") not in ("staged", "checkout_ready",
                                        "placement_started"):
            continue
        spec = spec_by_id[rstate["id"]]
        ok, detail = place_staging(plan, rstate, spec, workspace)
        if not ok:
            set_repo_status(workspace, state, rstate["id"],
                            "placement_started", last_error=detail[:300])
            transition(workspace, state, "blocked",
                       f"placement failed: {rstate['id']}")
            _status("failed", f"仓库安全放置：{rstate['id']}", detail)
            print_failure_summary(
                state, stage="仓库安全放置", repo=rstate["id"], reason=detail,
                suggestion="未进入 B0；请人工核实目录状态后运行 "
                           "python pks.py init --resume", verbose=verbose)
            return EXIT_BLOCKED
        set_repo_status(workspace, state, rstate["id"], "placed",
                        final_path=str(plan.repo_final_dir(spec).resolve()),
                        last_error=None, last_error_code=None)
        _status("done", f"仓库安全放置：{rstate['id']}",
                f"→ {plan.repo_final_dir(spec).resolve()}")

    # ---- B0 硬门禁（§7）：任何必需仓库未真正放置，绝不调用 B0 ----
    gate_errors = b0_placement_gate(plan, state)
    if gate_errors:
        state["last_error"] = "B0 placement gate: " + "; ".join(gate_errors[:3])
        transition(workspace, state, "blocked", "B0 gate failed")
        for e in gate_errors:
            _status("blocked", "B0 前置门禁", e)
        print_failure_summary(
            state, stage="B0 前置门禁",
            reason="；".join(gate_errors[:3]),
            suggestion="未调用 B0、未创建 / 修改 PKS Instance；运行状态已保留，"
                       "修复后运行 python pks.py init --resume", verbose=verbose)
        return EXIT_BLOCKED
    _status("done", "B0 前置门禁",
            "所有必需仓库均已安全放置（Git Root / HEAD / origin / tracked files 校验通过）")

    # ---- B0：创建 / 恢复 Project PKS Instance（复用现有脚本，严格区分退出码）----
    update_phase(workspace, state, "b0_running")
    if state["b0_status"] != "completed":
        _status("running", "创建 PKS 项目实例（B0）",
                "安装模板、独立 Git 边界、仓库关联、Agent 入口")
        rc, meaning = run_b0(plan, entry, verbose)
        if rc != 0:
            state["b0_status"] = meaning
            state["phase"] = "paused" if rc == 3 else ("blocked" if rc == 4 else "failed")
            state["last_error"] = f"B0 {meaning} (rc={rc})"
            save_state(workspace, state)
            _status("failed", "创建 PKS 项目实例（B0）",
                    f"退出码 {rc}（{meaning}）")
            print_failure_summary(
                state, stage="创建 PKS 项目实例（B0）",
                reason=f"B0 退出码 {rc}（{meaning}）",
                suggestion="未运行 B1；解决原因后运行 python pks.py init --resume",
                verbose=verbose)
            return {3: EXIT_PAUSED, 4: EXIT_BLOCKED}.get(rc, EXIT_ERROR)
        # 不能仅相信 stdout：读取 bootstrap-state.yaml 核对 B0 状态
        boot = read_bootstrap_status(plan.instance_dir())
        b0_file_status = ((boot or {}).get("bootstrap", {}).get("stages", {})
                          .get("B0", {}).get("status"))
        if b0_file_status != "completed":
            state["b0_status"] = f"error(file={b0_file_status})"
            state["phase"] = "failed"
            state["last_error"] = "B0 bootstrap-state not completed"
            save_state(workspace, state)
            _status("failed", "创建 PKS 项目实例（B0）",
                    f"退出码 0 但 bootstrap-state.yaml 中 B0={b0_file_status}")
            print_failure_summary(
                state, stage="创建 PKS 项目实例（B0）",
                reason=f"bootstrap-state.yaml 中 B0={b0_file_status}（以文件为准，不继续 B1）",
                suggestion="检查实例目录 .pks/bootstrap-state.yaml 与 B0 输出后运行 "
                           "python pks.py init --resume", verbose=verbose)
            return EXIT_ERROR
        state["b0_status"] = "completed"
        save_state(workspace, state)
        _status("done", "创建 PKS 项目实例（B0）", "bootstrap-state.yaml 核对通过")

    # ---- B1：最小 Project Profile ----
    update_phase(workspace, state, "b1_running")
    if state["b1_status"] != "completed":
        _status("running", "生成项目最小画像（B1）", "有限只读发现")
        rc = run_b1(plan, project_name, verbose)
        if rc != 0:
            state["b1_status"] = b0_exit_meaning(rc)
            state["phase"] = "paused" if rc == 3 else ("blocked" if rc == 4 else "failed")
            state["last_error"] = f"B1 {state['b1_status']} (rc={rc})"
            save_state(workspace, state)
            _status("failed", "生成项目最小画像（B1）", f"退出码 {rc}")
            print_failure_summary(
                state, stage="生成项目最小画像（B1）",
                reason=f"B1 退出码 {rc}（{state['b1_status']}）",
                suggestion="运行状态已保留（B0 完成状态不受影响）；解决原因后运行 "
                           "python pks.py init --resume", verbose=verbose)
            return {3: EXIT_PAUSED, 4: EXIT_BLOCKED}.get(rc, EXIT_ERROR)
        boot = read_bootstrap_status(plan.instance_dir())
        b1_file_status = ((boot or {}).get("bootstrap", {}).get("stages", {})
                          .get("B1", {}).get("status"))
        if b1_file_status != "completed":
            state["b1_status"] = f"error(file={b1_file_status})"
            state["phase"] = "failed"
            state["last_error"] = "B1 bootstrap-state not completed"
            save_state(workspace, state)
            _status("failed", "生成项目最小画像（B1）",
                    f"退出码 0 但 bootstrap-state.yaml 中 B1={b1_file_status}")
            print_failure_summary(
                state, stage="生成项目最小画像（B1）",
                reason=f"bootstrap-state.yaml 中 B1={b1_file_status}",
                suggestion="检查实例目录 project/PROFILE.yaml 后运行 "
                           "python pks.py init --resume", verbose=verbose)
            return EXIT_ERROR
        state["b1_status"] = "completed"
        save_state(workspace, state)
        _status("done", "生成项目最小画像（B1）", "bootstrap-state.yaml 核对通过")

    # ---- validating：逐项最终验证 ----
    update_phase(workspace, state, "validating")
    _status("running", "实例完整性校验", "validate_instance.py / pks_check.py all")
    verify_details: Optional[list[str]] = [] if verbose else None
    all_ok, rows, check_summary = final_verification(
        plan, state.get("agent_entry_status", "will_create"),
        details=verify_details)
    counts = parse_check_summary(check_summary)
    if sum(counts.values()) == 0:
        for status, _, _ in rows:
            key = {"Passed": "passed", "Failed": "failed",
                   "Skipped": "skipped", "Blocked": "blocked"}.get(status)
            if key:
                counts[key] += 1
    for status, label, detail in rows:
        if verbose or status in ("Failed", "Blocked"):
            out(ui.format_status(status, label, sys.stdout)
                + (f" — {detail}" if detail else ""))
    if verbose and verify_details:
        out("  校验完整明细（--verbose）：")
        for line in verify_details:
            out("    " + line)
    failed = [r for r in rows if r[0] == "Failed"]
    if failed or not all_ok:
        state["phase"] = "failed"
        state["last_error"] = f"final verification failed: {len(failed)} items"
        save_state(workspace, state)
        _status("failed", "实例完整性校验",
                f"通过：{counts['passed']} 失败：{counts['failed']} "
                f"跳过：{counts['skipped']} 阻断：{counts['blocked']}")
        print_failure_summary(
            state, stage="实例完整性校验",
            reason=f"最终验证存在 {len(failed) or counts['failed']} 项失败；"
                   f"{check_summary}",
            suggestion="运行状态已保留（.pks-init/state.json），可诊断后运行 "
                       "python pks.py init --resume", verbose=verbose)
        return EXIT_ERROR
    state["phase"] = "completed"
    save_state(workspace, state)
    _status("done", "实例完整性校验",
            f"通过：{counts['passed']} 失败：{counts['failed']} "
            f"跳过：{counts['skipped']} 阻断：{counts['blocked']}")

    # ---- 收尾：入口处理与状态目录清理（清理前校验 run_id 归属）----
    finalize_agent_entry(plan, state, verbose=verbose)
    cleanup_ok, cleanup_detail = cleanup_run_state(workspace, state)
    _status(
        "done" if cleanup_ok else "warning",
        "临时目录清理" if cleanup_ok else "临时目录保留",
        cleanup_detail,
    )

    # ---- 五、初始化结果：与 Brownfield Attach 共用同一结果页 ----
    boot = read_bootstrap_status(plan.instance_dir())
    overall = ((boot or {}).get("bootstrap", {}).get("overall_status")
               or "unknown")
    result_repositories = []
    for repository in plan.repositories:
        final = plan.repo_final_dir(repository).resolve()
        result_repositories.append({
            "id": repository.id,
            "path": str(final),
            "branch": git_current_branch(final) or "（空仓库/无法确定）",
        })
    render_initialization_result(
        plan,
        entry,
        source_mode="远端仓库 Clone",
        overall_status=overall,
        repositories=result_repositories,
        stage_results={"B0": state.get("b0_status"), "B1": state.get("b1_status")},
        counts=counts,
        validation_ok=all_ok and not failed,
        check_ok=all_ok and not failed,
        source_integrity_ok=True,
        source_integrity_detail="Git Root / HEAD / origin / tracked files 校验通过",
        agent_entry_status=state.get("agent_entry_status") or "unknown",
        claude_entry_status=state.get("claude_entry_status") or "not_applicable",
        check_summary=check_summary,
        success=all_ok and not failed,
    )
    return EXIT_OK


def entry_state_label(status: Optional[str]) -> str:
    return {
        "created": "已创建",
        "already_linked": "已存在且已包含 PKS 引用",
        "needs_manual_merge": "已存在但需人工合并（未覆盖）",
        "linked": "已配置 PKS 定位引用",
        "not_selected": "未选择",
        "not_created": "未创建",
        "will_create": "将创建",
    }.get(status or "", status or "未知")


def claude_state_label(status: Optional[str]) -> str:
    if not status:
        return "未知"
    if status == "created":
        return "已创建"
    if status == "preserved_existing":
        return "已存在（保留，未覆盖）"
    if status == "present":
        return "已存在"
    if status == "not_created":
        return "未创建"
    if status == "not_applicable":
        return "不适用（AGENTS.md 待人工合并前不创建）"
    if status.startswith("error("):
        return "创建失败：" + status[len("error("):-1]
    return status


def initialization_status_label(
    overall_status: str,
    *,
    success: bool,
    agent_entry_status: str,
) -> str:
    """把内部初始化状态转换为用户可理解的结果状态。"""
    status = str(overall_status or "unknown")
    if not success:
        return f"暂不可开始任务（{status}）"
    if agent_entry_status == "needs_manual_merge":
        return f"初始化完成，Agent 入口待人工合并（{status}）"
    if agent_entry_status in ("not_selected", "not_created", "unknown"):
        return f"初始化完成，Agent 入口未配置（{status}）"
    if status == "ready_for_first_task":
        return f"可开始首个真实任务（{status}）"
    if status == "ready":
        return f"已就绪（{status}）"
    return status


def render_initialization_result(
    plan: InitPlan,
    entry: str,
    *,
    source_mode: str,
    overall_status: str,
    repositories: list[dict],
    stage_results: dict,
    counts: dict,
    validation_ok: bool,
    check_ok: bool,
    source_integrity_ok: bool,
    source_integrity_detail: str,
    agent_entry_status: str,
    claude_entry_status: str,
    check_summary: str = "",
    success: bool = True,
) -> None:
    """远端 Clone / 本地仓库接入共用的精简结果页；只负责展示，不改变检查结论。"""
    local_attach = source_mode.startswith("已有本地仓库")
    mode_label = source_mode.replace("（不 Clone）", "")
    title = "初始化完成" if success else "初始化未完成"
    out(ui.completion_banner(f"{title} · {mode_label}"))
    state_label = initialization_status_label(
        overall_status,
        success=success,
        agent_entry_status=agent_entry_status,
    )
    out(f"状态：{state_label}")
    out("")

    out("项目信息")
    out(f"  项目名称：{plan.project_name}")
    project_id = str(plan.project_id or "")
    project_name = str(plan.project_name or "")
    if project_id and project_id.casefold() != project_name.casefold():
        out(f"  Project ID：{project_id}")
    out(f"  Workspace：{Path(plan.workspace).resolve()}")
    out(f"  PKS 实例：{plan.instance_dir().resolve()}")
    out("")

    out("代码仓库")
    if repositories:
        for repository in repositories:
            repo_id = str(repository.get("id") or "repository")
            branch = str(repository.get("branch") or "（未检出分支）")
            out(f"  {repo_id} · {branch}")
            path = str(repository.get("path") or "").strip()
            if path:
                out(f"    {path}")
    else:
        out("  无关联仓库")
    out("")

    out("Agent 入口")
    if agent_entry_status == "needs_manual_merge":
        out(f"  AGENTS.md：{entry_state_label(agent_entry_status)}")
    elif (
        entry
        and str(entry).lower() not in ("none", "not_selected")
        and agent_entry_status != "not_selected"
    ):
        out(f"  {entry}：{entry_state_label(agent_entry_status)}")
    else:
        out("  Workspace 级入口：未启用")
    if claude_entry_status != "not_applicable":
        out(f"  CLAUDE.md：{claude_state_label(claude_entry_status)}")
    if agent_entry_status == "needs_manual_merge":
        out("  注意：原有 AGENTS.md 已保留；请先人工合并 PKS 定位引用。")
    out("")

    out("初始化检查")
    stage_passed = {
        stage: (
            stage_results.get(stage) is True
            or stage_results.get(stage) == "completed"
        )
        for stage in ("B0", "B1")
    }
    checks_passed = (
        stage_passed["B0"] and stage_passed["B1"] and validation_ok and check_ok
    )
    if checks_passed:
        out("  B0 / B1 / 实例校验 / 完整检查均通过")
    else:
        checks = [
            ("B0", stage_passed["B0"]),
            ("B1", stage_passed["B1"]),
            ("实例校验", validation_ok),
            ("完整检查", check_ok),
        ]
        out("  " + " · ".join(
            f"{name}：{'通过' if passed else '未通过'}"
            for name, passed in checks
        ))
    out(
        f"  通过 {counts.get('passed', 0)} · "
        f"失败 {counts.get('failed', 0)} · "
        f"跳过 {counts.get('skipped', 0)} · "
        f"阻断 {counts.get('blocked', 0)}"
    )
    integrity_label = "源码保护" if local_attach else "仓库完整性"
    if source_integrity_ok:
        integrity_detail = (
            "原仓库接入前后 Git 状态一致"
            if local_attach else "Git Root / HEAD / Remote 校验通过"
        )
        out(f"  {integrity_label}：通过（{integrity_detail}）")
    else:
        detail = f"（{source_integrity_detail}）" if source_integrity_detail else ""
        out(f"  {integrity_label}：未通过{detail}")
    if not success and check_summary:
        out(f"  检查摘要：{check_summary}")
    out("")

    out("后续任务")
    if success:
        out("  B2 尚未执行；初始化仅完成有限只读发现，未运行项目构建/测试或安装依赖。")
        out("  首个真实任务将按实例 AGENTS.md 的任务路由与渐进发现规则触发。")
        if agent_entry_status == "needs_manual_merge":
            out("  下一步：先人工合并 Workspace 的 AGENTS.md，再启动 AI Agent。")
        elif agent_entry_status in ("not_selected", "not_created", "unknown"):
            out("  下一步：先配置 Agent 入口，再从 Workspace 启动 AI Agent。")
        else:
            out("  下一步：进入 Workspace，启动 AI Agent，开始首个真实开发任务。")
    else:
        out("  B2 尚未执行；当前初始化未通过最终验收。")
        out("  下一步：先处理上方失败项及诊断信息，再恢复或重新检查。")
    _footer()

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


# ---------------------------------------------------------------- resume 校验

def prepare_resume_plan(args, interactive: bool) -> tuple[InitPlan, dict, str]:
    """加载状态并重建与原计划一致的 InitPlan。返回 (plan, state, entry)。"""
    ws_arg = Path(args.workspace).resolve() if args.workspace else None
    if ws_arg is None:
        raise SystemExitWithCode(EXIT_USAGE, "[参数错误] --resume 需要提供 --workspace "
                                 "（或在交互模式输入 Workspace）")
    state = load_state(ws_arg)
    if state is None:
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] {state_file(ws_arg)} 不存在：没有可恢复的初始化状态。\n"
            "       已有 project-pks 实例时请使用 pks_check.py 诊断，本工具不自动接管。")
    if ws_arg != Path(state["workspace"]).resolve():
        raise SystemExitWithCode(EXIT_BLOCKED,
            f"[阻断] --workspace 与状态记录不一致：{ws_arg} != {state['workspace']}")

    snap = state.get("plan_snapshot") or {}
    specs: list[RepositorySpec] = []
    for r in state["repositories"]:
        rid = r["id"]
        provided = None
        if getattr(args, "repo", None):
            for spec in args.repo:
                pid, _, purl = spec.partition("=")
                if pid.strip() == rid:
                    provided = purl.strip()
        if provided is not None:
            ok, msg, clean = validate_git_url(provided)
            if not ok:
                raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] --repo {rid}：{msg}")
            if sanitize_url(clean) != r["remote"]:
                raise SystemExitWithCode(
                    EXIT_BLOCKED,
                    f"[阻断] 仓库 {rid} 的 URL 与原计划不一致（resume 不复用旧状态执行新计划）")
            clone_url = clean
        elif r["status"] == "placed":
            clone_url = r["remote"]  # 已放置仓库不再 Clone，占位即可
        elif interactive:
            out(f"仓库 {rid} 尚未完成 Clone（脱敏地址：{r['remote']}）。")
            raw = ask_input(f"请输入与原计划一致的 {rid} Git URL: ")
            ok, msg, clean = validate_git_url(raw)
            if not ok:
                raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] {rid}：{msg}")
            if sanitize_url(clean) != r["remote"]:
                raise SystemExitWithCode(
                    EXIT_BLOCKED,
                    f"[阻断] {rid} 输入 URL 与原计划脱敏地址不一致；"
                    "resume 不能改变仓库来源")
            clone_url = clean
        else:
            raise SystemExitWithCode(
                EXIT_USAGE,
                f"[参数错误] 非交互 --resume 缺少仓库 {rid} 的 URL（状态={r['status']}）；"
                f"请提供 --repo {rid}=<与原计划一致的 Git URL>")
        specs.append(RepositorySpec(id=rid, clone_url=clone_url,
                                    target_name=r["target_name"],
                                    branch=r.get("branch") or ""))

    plan = InitPlan(
        project_name=snap.get("project_name") or state["project_name"],
        project_id=state["project_id"],
        workspace=str(ws_arg),
        instance_name=state["instance_name"],
        repositories=specs,
        instance_path=state.get("instance_path")
        or str(ws_arg / state["instance_name"]),
    )
    if plan.plan_hash() != state.get("plan_hash"):
        if snap and "instance_path" not in snap:
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                "[阻断] 运行状态由旧版本 CLI 创建（快照缺少 instance_path），"
                "计划 hash 无法复用；请确认后删除 .pks-init 并重新初始化。")
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            "[阻断] 计划 hash 与运行状态不一致（workspace / 实例路径 / 项目 ID / "
            "仓库集合或顺序发生变化）；resume 拒绝复用旧状态执行新计划。")
    entry, entry_status = decide_agent_entry(ws_arg)
    return plan, state, entry


class WizardBackToProject(Exception):
    """交互向导在仓库配置阶段请求返回项目配置。"""


class WizardBackToPlan(Exception):
    """编辑项目或仓库配置时请求放弃本轮编辑并返回计划确认。"""


_WIZARD_NAVIGATION_CONTEXT: Optional[str] = None
_WIZARD_NAVIGATION_HINT_SHOWN = False
_WIZARD_PATH_HINT_SHOWN = False


_WIZARD_NAVIGATION_HINTS = {
    "project_setup": "操作：cancel 取消（首步无上一步）；文本值用 =back / =cancel。",
    "repositories": "操作：back 返回项目配置 · cancel 取消；文本值用 =back / =cancel。",
    "plan_review": "操作：back 返回仓库配置 · cancel 取消；文本值用 =back / =cancel。",
    "edit_project": "操作：back 返回计划 · cancel 取消；文本值用 =back / =cancel。",
    "edit_repositories": "操作：back 返回计划 · cancel 取消；文本值用 =back / =cancel。",
}


def _run_with_wizard_navigation(context: str, callback, *args, **kwargs):
    """在指定初始化向导阶段执行回调，并可靠恢复外层导航与提示状态。"""
    global _WIZARD_NAVIGATION_CONTEXT
    global _WIZARD_NAVIGATION_HINT_SHOWN, _WIZARD_PATH_HINT_SHOWN
    previous = _WIZARD_NAVIGATION_CONTEXT
    previous_navigation_hint = _WIZARD_NAVIGATION_HINT_SHOWN
    previous_path_hint = _WIZARD_PATH_HINT_SHOWN
    if context != previous:
        _WIZARD_NAVIGATION_HINT_SHOWN = False
        _WIZARD_PATH_HINT_SHOWN = False
    _WIZARD_NAVIGATION_CONTEXT = context
    try:
        return callback(*args, **kwargs)
    finally:
        _WIZARD_NAVIGATION_CONTEXT = previous
        _WIZARD_NAVIGATION_HINT_SHOWN = previous_navigation_hint
        _WIZARD_PATH_HINT_SHOWN = previous_path_hint


def _snapshot_init_wizard_args(args) -> dict:
    """为可中断的计划编辑创建完整快照，避免半成品设置污染后续计划。"""
    return copy.deepcopy(vars(args))


def _restore_init_wizard_args(args, snapshot: dict) -> None:
    """恢复计划编辑前的全部参数状态。"""
    vars(args).clear()
    vars(args).update(copy.deepcopy(snapshot))


def show_wizard_navigation_hint() -> None:
    """每个向导阶段集中显示一次返回 / 取消说明，避免逐字段重复。"""
    global _WIZARD_NAVIGATION_HINT_SHOWN
    context = _WIZARD_NAVIGATION_CONTEXT
    if context not in _WIZARD_NAVIGATION_HINTS or _WIZARD_NAVIGATION_HINT_SHOWN:
        return
    out(ui.format_navigation_hint(
        _WIZARD_NAVIGATION_HINTS[context], stream=sys.stdout
    ))
    _WIZARD_NAVIGATION_HINT_SHOWN = True


def show_wizard_path_hint(prompt: str) -> None:
    """路径特殊输入规则仅在本阶段首次出现路径字段时显示一次。"""
    global _WIZARD_PATH_HINT_SHOWN
    if (
        _WIZARD_NAVIGATION_CONTEXT not in _WIZARD_NAVIGATION_HINTS
        or "路径" not in prompt
        or _WIZARD_PATH_HINT_SHOWN
    ):
        return
    out(ui.format_note(
        r"目录名为 back/cancel 时，使用 .\back / .\cancel。",
        stream=sys.stdout,
    ))
    _WIZARD_PATH_HINT_SHOWN = True


def ask_input(prompt: str) -> str:
    """读取输入并统一处理向导导航命令；普通 CLI 输入不受影响。"""
    while True:
        context = _WIZARD_NAVIGATION_CONTEXT
        show_wizard_navigation_hint()
        show_wizard_path_hint(prompt)

        try:
            value = input(ui.format_prompt(prompt, stream=sys.stdout))
        except EOFError:
            raise SystemExitWithCode(
                EXIT_USAGE,
                "[取消] 无法读取输入（EOF）；本次初始化已安全终止，未执行后续写入。",
            )

        literal = value.strip()
        command = literal.casefold()
        if context and command in ("=back", "=:back", "=cancel", "=:cancel"):
            return literal[1:]

        if context and command in ("cancel", ":cancel"):
            raise SystemExitWithCode(
                EXIT_USAGE,
                "[取消] 用户取消初始化；本次未执行 Clone、Instance 创建或项目文件写入。",
            )

        if context and command in ("back", ":back"):
            if context == "project_setup":
                _status(
                    "info",
                    "当前已是第 1 步",
                    "没有更早的配置步骤；可继续填写，或输入 cancel 取消本次初始化。",
                )
                continue
            if context == "repositories":
                raise WizardBackToProject()
            if context == "plan_review":
                return "back"
            if context in ("edit_project", "edit_repositories"):
                raise WizardBackToPlan()

        return value


# ---------------------------------------------------------------- 输入收集与 InitPlan 构建

def collect_repos_from_args(args) -> list[RepositorySpec]:
    specs: list[RepositorySpec] = []
    seen_ids: dict[str, str] = {}
    seen_urls: dict[str, str] = {}
    branch_map: dict[str, str] = {}

    for spec in getattr(args, "repo_branch", None) or []:
        rid, sep, br = str(spec).partition("=")
        rid = rid.strip()
        if not sep or not rid:
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] --repo-branch 需要 id=branch 形式：{spec}")
        branch_map[rid] = br.strip()

    def add(rid: str, raw_url: str, *, interactive: bool, branch: str = "") -> None:
        ok, msg, clean, info = validate_git_url_detailed(raw_url)
        if not ok:
            raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] 仓库 {rid}：{msg}")
        if rid in seen_ids:
            raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] 仓库 ID 重复：{rid}")
        if not REPO_ID_RE.match(rid):
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] 仓库 ID 必须是小写字母/数字/连字符 slug：{rid}")
        branch = (branch or "").strip()
        if branch:
            ok_b, msg_b = validate_branch_name(branch)
            if not ok_b:
                raise SystemExitWithCode(
                    EXIT_USAGE, f"[参数错误] 仓库 {rid} 的代码分支无效：{msg_b}")
        sanitized = sanitize_url(clean)
        if sanitized in seen_urls:
            raise SystemExitWithCode(
                EXIT_USAGE,
                f"[参数错误] 相同 Git URL 已注册为 {seen_urls[sanitized]}，"
                f"不得无提示重复注册（{rid}）")
        seen_ids[rid] = raw_url
        seen_urls[sanitized] = rid
        specs.append(RepositorySpec(id=rid, clone_url=clean, target_name=rid,
                                    insecure_http=bool(info.get("insecure_http")),
                                    branch=branch))

    def branch_for(rid: str) -> str:
        return str(getattr(args, f"{rid}_branch", None) or branch_map.get(rid, "") or "")

    used_branch_ids = set()
    if args.backend:
        add("backend", args.backend, interactive=True, branch=branch_for("backend"))
        used_branch_ids.add("backend")
    elif getattr(args, "backend_branch", None):
        raise SystemExitWithCode(
            EXIT_USAGE, "[参数错误] 已指定 --backend-branch，但未提供 --backend Git 地址。")
    if args.frontend:
        add("frontend", args.frontend, interactive=True, branch=branch_for("frontend"))
        used_branch_ids.add("frontend")
    elif getattr(args, "frontend_branch", None):
        raise SystemExitWithCode(
            EXIT_USAGE, "[参数错误] 已指定 --frontend-branch，但未提供 --frontend Git 地址。")
    if args.app:
        add("app", args.app, interactive=True, branch=branch_for("app"))
        used_branch_ids.add("app")
    elif getattr(args, "app_branch", None):
        raise SystemExitWithCode(
            EXIT_USAGE, "[参数错误] 已指定 --app-branch，但未提供 --app Git 地址。")
    for spec in args.repo or []:
        rid, sep, raw = spec.partition("=")
        rid = rid.strip()
        if not sep or not raw.strip():
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] --repo 需要 id=url 形式：{spec}")
        add(rid, raw.strip(), interactive=True, branch=branch_map.get(rid, ""))
        used_branch_ids.add(rid)
    unknown = sorted(set(branch_map) - used_branch_ids)
    if unknown:
        raise SystemExitWithCode(
            EXIT_USAGE,
            f"[参数错误] --repo-branch 指向未注册的仓库 ID：{', '.join(unknown)}")
    return specs


def ask_branch(prompt: str, rid: str = "") -> str:
    """向导收集代码分支：留空 = 远端默认分支；非空先做 git 分支名格式校验。"""
    while True:
        raw = ask_input(prompt).strip()
        if not raw:
            return ""
        ok, msg = validate_branch_name(raw)
        if not ok:
            _status("warning", f"分支名称无效：{msg}")
            continue
        return raw


def wizard_default_paths(args) -> tuple[str, str]:
    """计算向导阶段展示的默认路径（只读，与 build_init_plan 使用同一规则）。

    新规则（第四轮）：
    - 工作区默认 = 本次初始化的当前终端目录（init_cwd()），绝对路径；
    - PKS 实例默认 = <最终工作区>/project-pks。
    若用户已显式给出 workspace，则实例默认基于该 workspace 计算，保证两者一致。
    """
    explicit_ws = getattr(args, "workspace", None)
    if explicit_ws:
        ws = Path(os.path.expandvars(str(explicit_ws))).expanduser()
        ws_abs = str(Path(os.path.abspath(str(ws))))
    else:
        ws_abs = str(init_cwd().absolute())
    return ws_abs, str(Path(ws_abs) / INSTANCE_NAME)


def local_init_workspace_default() -> Path:
    """为已有本地仓库提供源码 Git Root 外的 Workspace 默认目录。"""
    current = init_cwd().resolve()
    root = nearest_existing_git_root(current)
    if root is None:
        return current
    root = root.resolve()
    return root.parent / f".{root.name}-pks-workspace"


def collect_local_repository_specs_interactive(args) -> None:
    """交互收集本地仓库；只读校验输入，不修改源码仓库。"""
    args.local_repo = list(getattr(args, "local_repo", None) or [])
    if args.local_repo:
        return

    out(ui.field_block(
        "本地代码仓库",
        "关联已有本地 Git 仓库；不 Clone、不移动源码、不切换分支。",
        required=True,
        mark="至少关联 1 个仓库",
        stream=sys.stdout,
    ))
    out("请输入仓库 ID=本地路径，每个仓库单独输入一行。")
    out("示例：")
    out(r"  backend=D:\Projects\MyApp\backend")
    out(r"  frontend=D:\Projects\MyApp\frontend")
    out("ID 只能使用小写字母、数字和连字符；backend、frontend 是示例 ID。")
    out("输入完成后，直接回车或输入 n/N 结束。")

    base = Path(os.path.expandvars(str(args.workspace))).expanduser().resolve()
    while True:
        raw = ask_input("请输入本地仓库 [回车或 n/N 结束]：").strip()
        if not raw or raw.lower() == "n":
            break

        rid, sep, repo_path = raw.partition("=")
        rid, repo_path = rid.strip(), repo_path.strip()
        example = r"正确示例：backend=D:\Projects\MyApp\backend"

        if not sep:
            _status("warning", "输入格式不完整：缺少仓库 ID 和等号", example)
            continue
        if not rid:
            _status("warning", "仓库 ID 不能为空", example)
            continue
        if not repo_path:
            _status("warning", "仓库路径不能为空", example)
            continue
        if not REPO_ID_RE.fullmatch(rid):
            _status(
                "warning",
                f"仓库 ID 不符合命名规则：{rid}",
                "只能使用小写字母、数字和连字符；示例：backend、frontend、api-service",
            )
            continue
        if any(x.partition("=")[0].strip() == rid for x in args.local_repo):
            _status("warning", f"仓库 ID 重复：{rid}", "请为不同仓库使用不同 ID。")
            continue

        candidate = Path(os.path.expandvars(repo_path)).expanduser()
        candidate = (candidate if candidate.is_absolute() else base / candidate).resolve()
        root = git_root_of(candidate) if candidate.is_dir() else None
        if root is None or not same_path(Path(root), candidate):
            _status(
                "warning",
                f"该路径不是独立 Git Root：{candidate}",
                "请填写包含 .git 的仓库根目录，不要填写普通子目录。",
            )
            continue

        duplicate = None
        for existing_spec in args.local_repo:
            existing_id, existing_sep, existing_path = existing_spec.partition("=")
            if not existing_sep or not existing_path.strip():
                continue
            existing_candidate = Path(
                os.path.expandvars(existing_path.strip())
            ).expanduser()
            existing_candidate = (
                existing_candidate if existing_candidate.is_absolute()
                else base / existing_candidate
            ).resolve()
            existing_root = (
                git_root_of(existing_candidate) if existing_candidate.is_dir() else None
            )
            if existing_root and same_path(Path(existing_root), Path(root)):
                duplicate = (existing_id.strip(), Path(existing_root))
                break

        if duplicate:
            existing_id, existing_root = duplicate
            _status(
                "warning",
                "该 Git 仓库已经登记",
                f"已有 ID：{existing_id}；仓库路径：{existing_root}。无需重复录入。",
            )
            continue

        args.local_repo.append(f"{rid}={repo_path}")
        _status(
            "done",
            f"已添加本地仓库：{rid}",
            f"路径：{candidate}；当前已登记：{len(args.local_repo)} 个仓库",
        )

    if not args.local_repo:
        raise SystemExitWithCode(
            EXIT_USAGE,
            "[参数错误] 本地模式至少需要关联一个 Git 仓库；请先录入仓库，再按回车或 n/N 结束。",
        )



def ask_remote_repository_topology() -> str:
    """交互式远端仓库结构选择；返回 monorepo / split / custom。"""
    out("")
    out(ui.field_block(
        "仓库结构",
        "先选择项目代码的组织方式，PKS 只询问该结构需要的信息。",
        required=True,
        mark="必选",
        stream=sys.stdout,
    ))
    out(
        f"  {ui.highlight('1. 单仓库 / Monorepo', '33', stream=sys.stdout)}"
        "：一个 Git 仓库包含完整项目代码。"
    )
    out(
        f"  {ui.highlight('2. 前后端分离', '33', stream=sys.stdout)}"
        "：分别接入 Backend 和 Frontend 两个 Git 仓库。"
    )
    out(
        f"  {ui.highlight('3. 自定义多仓库', '33', stream=sys.stdout)}"
        "：按仓库 ID=Git URL 录入一个或多个仓库。"
    )
    while True:
        choice = ask_input(
            "请选择仓库结构 [1=单仓库 / 2=前后端分离 / 3=自定义多仓库]："
        ).strip()
        if choice == "1":
            return "monorepo"
        if choice == "2":
            return "split"
        if choice == "3":
            return "custom"
        _status("warning", "请输入 1、2 或 3")


def ask_required_remote_url(label: str, repository_id: str, args) -> str:
    """所选仓库结构中的必填 Git URL；留空时在当前字段重试。"""
    out(ui.field_block(
        f"{label} Git 地址",
        "当前仓库结构需要此 Git 地址才能继续初始化。",
        required=True,
        stream=sys.stdout,
    ))
    while True:
        value = ask_url(
            f"请输入 {label} Git 地址：",
            repo_id=repository_id,
            args=args,
        )
        if value:
            return value
        _status("warning", f"{label} Git 地址为必填项，请输入有效 URL。")


def collect_remote_repository_inputs(
    args,
    *,
    title: str,
    prompt: str,
    description: str,
    require_at_least_one: bool = False,
) -> None:
    """按 ID=URL 收集自定义 / 附加远端仓库，复用即时验证和分支输入。"""
    args.repo = list(getattr(args, "repo", None) or [])
    args.repo_branch = list(getattr(args, "repo_branch", None) or [])
    initial_count = len(args.repo)
    out(f"[{title}]")
    out(ui.field_block(
        title,
        description,
        required=require_at_least_one,
        stream=sys.stdout,
    ))
    while True:
        raw = ask_input(prompt).strip()
        if not raw:
            if require_at_least_one and len(args.repo) == initial_count:
                _status("warning", "至少需要录入一个自定义仓库。")
                continue
            break
        rid, sep, url = raw.partition("=")
        rid, url = rid.strip(), url.strip()
        if not sep or not rid or not url:
            _status(
                "warning",
                "格式错误：需要 id=url 形式",
                "示例：docs=https://git.example.com/org/docs.git",
            )
            continue
        if not REPO_ID_RE.fullmatch(rid):
            _status(
                "warning",
                f"仓库 ID 不符合命名规则：{rid}",
                "只能使用小写字母、数字和连字符，例如 docs、api-service。",
            )
            continue
        ok, msg, clean, _info = validate_git_url_detailed(url)
        if not ok:
            _status("warning", f"URL 无效：{msg}")
            continue
        conflict = remote_repository_conflict(rid, clean, args)
        if conflict:
            _status(
                "warning",
                conflict,
                "请修正当前输入；无需重新填写已通过校验的仓库。",
            )
            continue
        branch = ask_branch(
            "代码分支 [回车使用远端默认分支]：",
            rid=rid,
        )
        args.repo.append(f"{rid}={clean}")
        if branch:
            args.repo_branch.append(f"{rid}={branch}")


def edit_project_settings_before_repository_step(
    args, *, prompt_source_mode: bool
) -> None:
    """从仓库配置返回项目配置；回车保留当前值，所有路径重新执行安全校验。"""
    out("")
    out(ui.section("返回项目配置", stream=sys.stdout))
    out("回车保留当前值；修改代码来源或仓库结构后，下一步需要重新录入仓库。")

    current_name = str(getattr(args, "project_name", None) or "")
    name_label = current_name or "自动生成"
    raw = ask_input(f"项目名称 [回车保持：{name_label}]：").strip()
    if raw:
        args.project_name = raw

    was_local_mode = bool(getattr(args, "local_mode", False))
    if prompt_source_mode:
        current_source = "已有本地仓库" if was_local_mode else "远端仓库"
        choice = ask_input(
            f"代码来源 [回车保持：{current_source} / 1=远端仓库 / 2=已有本地仓库]："
        ).strip()
        while choice and choice not in ("1", "2"):
            _status("warning", "代码来源选项无效", "请输入 1、2 或回车保持当前选择。")
            choice = ask_input(
                f"代码来源 [回车保持：{current_source} / 1=远端仓库 / 2=已有本地仓库]："
            ).strip()
        if choice:
            args.local_mode = choice == "2"

    topology = getattr(args, "remote_topology", None)
    if not args.local_mode:
        topology_labels = {
            "monorepo": "单仓库 / Monorepo",
            "split": "前后端分离",
            "custom": "自定义多仓库",
        }
        if was_local_mode or topology not in topology_labels:
            args.remote_topology = ask_remote_repository_topology()
        else:
            current_topology = topology_labels[topology]
            choice = ask_input(
                f"仓库结构 [回车保持：{current_topology} / "
                "1=单仓库 / 2=前后端分离 / 3=自定义多仓库]："
            ).strip()
            choices = {"1": "monorepo", "2": "split", "3": "custom"}
            while choice and choice not in choices:
                _status("warning", "仓库结构选项无效", "请输入 1、2、3 或回车保持当前选择。")
                choice = ask_input(
                    f"仓库结构 [回车保持：{current_topology} / "
                    "1=单仓库 / 2=前后端分离 / 3=自定义多仓库]："
                ).strip()
            if choice:
                args.remote_topology = choices[choice]
    else:
        args.remote_topology = None

    old_workspace = Path(args.workspace).expanduser().resolve()
    old_workspace_was_default = bool(getattr(args, "_workspace_was_default", False))
    raw = ask_input(f"Workspace 路径 [回车保持：{old_workspace}]：").strip()
    workspace = (
        Path(os.path.expandvars(raw)).expanduser().absolute()
        if raw else old_workspace
    )
    while True:
        errors = workspace_quick_check(
            workspace,
            require_parent=bool(args.local_mode),
            allow_existing_contents=bool(args.local_mode),
        )
        if not errors:
            break
        _status("warning", "Workspace 路径不可用")
        for error in errors:
            out(f"  {error}")
        raw = ask_input(
            "请输入其他 Workspace 路径 [回车恢复原路径；输入 :cancel 取消初始化]："
        ).strip()
        if raw.lower() in (":cancel", "cancel", "取消"):
            raise SystemExitWithCode(EXIT_USAGE, "[取消] 用户取消初始化。")
        workspace = (
            Path(os.path.expandvars(raw)).expanduser().absolute()
            if raw else old_workspace
        )
    args.workspace = str(workspace)
    args._workspace_was_default = (
        old_workspace_was_default if same_path(workspace, old_workspace) else False
    )

    old_instance = Path(args.instance_path).expanduser().resolve()
    instance_was_default = same_path(old_instance, old_workspace / INSTANCE_NAME)
    workspace_changed = not same_path(workspace, old_workspace)
    suggested_instance = (
        workspace / INSTANCE_NAME
        if workspace_changed and instance_was_default else old_instance
    )
    raw = ask_input(
        f"PKS Instance 路径 [回车使用建议值：{suggested_instance}]："
    ).strip()
    instance = (
        interactive_instance_path(raw, workspace, local_mode=bool(args.local_mode))
        if raw else suggested_instance
    )
    while True:
        errors = instance_quick_check(workspace, instance)
        if not errors:
            break
        _status("warning", "PKS Instance 路径不可用")
        for error in errors:
            out(f"  {error}")
        raw = ask_input(
            "请输入其他 PKS Instance 路径 [输入 :cancel 取消初始化]："
        ).strip()
        if raw.lower() in (":cancel", "cancel", "取消"):
            raise SystemExitWithCode(EXIT_USAGE, "[取消] 用户取消初始化。")
        if not raw:
            raise SystemExitWithCode(
                EXIT_USAGE,
                "[取消] PKS Instance 路径仍不可用；请重新运行 init 并选择有效路径。",
            )
        instance = interactive_instance_path(
            raw, workspace, local_mode=bool(args.local_mode)
        )
    args.instance_path = str(instance)

    current_project_id = str(getattr(args, "project_id", None) or "")
    project_id_label = current_project_id or "自动生成"
    while True:
        raw = ask_input(
            f"Project ID [回车保持：{project_id_label}]："
        ).strip()
        if not raw:
            break
        if REPO_ID_RE.fullmatch(raw):
            args.project_id = raw
            break
        _status(
            "warning",
            f"Project ID 不符合命名规则：{raw}",
            "只能使用小写字母、数字和连字符，例如 my-project。",
        )


def reset_wizard_repository_inputs(args) -> None:
    """返回项目配置后清空旧仓库输入，防止与新来源/结构混合。"""
    for name in (
        "backend", "frontend", "app",
        "backend_branch", "frontend_branch", "app_branch",
    ):
        setattr(args, name, None)
    args.repo = []
    args.repo_branch = []
    args.local_repo = []


def _wizard_collect_impl(args, *, prompt_source_mode: bool = False) -> None:
    """交互向导：就地填充 args 的项目名称 / 路径 / 仓库 / 分支 / Project ID 字段。

    顺序（B09 增量修正）：先问项目名称，再显示 Workspace 默认路径（回车接受默认
    或输入自定义绝对路径）——避免把项目中文名称误当作完整路径处理。
    每个仓库填写地址后再询问代码分支；地址留空则不询问该仓库分支。
    普通流程不询问模型、Harness、Role、用途、生命周期或技术栈。
    """
    _step(1)  # 步骤导航：项目配置（当前）；内容标题只说明"填什么"，不与流程重复
    _section("项目基本信息")

    # 1) 项目名称（纯名称，不是路径；中文名称合法，Project ID 会自动推导）
    if not getattr(args, "project_name", None):
        show_wizard_navigation_hint()
        out(ui.field_block("项目名称", "例如：PKS；留空时按工作区或仓库名称生成。",
                           stream=sys.stdout))
        name_raw = ask_input("请输入项目名称：").strip()
        if name_raw:
            args.project_name = name_raw

    # 1.5) 统一初始化入口：选择远端 Clone 或已有本地仓库。
    has_remote_input = bool(args.backend or args.frontend or args.app or args.repo)
    args.local_repo = list(getattr(args, "local_repo", None) or [])
    args.local_mode = bool(args.local_repo or getattr(args, "local_mode", False))
    if prompt_source_mode and not has_remote_input and not args.local_mode:
        out("")
        show_wizard_navigation_hint()
        out(ui.field_block(
            "代码来源",
            "",
            required=True,
            mark="必选",
            stream=sys.stdout,
        ))
        out(f"  {ui.highlight('1. 远端仓库 Clone（默认）', '32', stream=sys.stdout)}")
        out(f"  {ui.highlight('2. 已有本地仓库（原地关联）', '36', stream=sys.stdout)}")
        while True:
            choice = ask_input("请选择代码来源：").strip()
            if choice in ("", "1"):
                args.local_mode = False
                break
            if choice == "2":
                args.local_mode = True
                break
            _status("warning", "请输入 1 或 2")
        if not args.local_mode:
            args.remote_topology = ask_remote_repository_topology()

    # 2) Workspace：默认路径也必须通过与显式输入相同的安全检查。
    ws_default = (local_init_workspace_default() if args.local_mode
                  else Path(wizard_default_paths(args)[0]))
    workspace_was_default = False
    if args.workspace:
        chosen_ws = Path(os.path.expandvars(str(args.workspace))).expanduser().absolute()
    else:
        out("")
        ws_description = ("PKS 独立工作区；必须位于所有源码 Git Root 之外。"
                          if args.local_mode else "用于存放新 Clone 的项目代码仓库。")
        ws_prompt = "请输入工作区路径："
        show_wizard_navigation_hint()
        show_wizard_path_hint(ws_prompt)
        out(ui.field_block("工作区路径", ws_description,
                           default=str(ws_default), mark="可直接回车",
                           stream=sys.stdout))
        ws_raw = ask_input(ws_prompt).strip()
        workspace_was_default = not bool(ws_raw)
        chosen_ws = (Path(os.path.expandvars(ws_raw)).expanduser().absolute()
                     if ws_raw else ws_default.absolute())

    while True:
        ws_errors = workspace_quick_check(
            chosen_ws, require_parent=args.local_mode,
            allow_existing_contents=args.local_mode
        )
        if not ws_errors:
            break
        out("")
        out(ui.format_status("warning", "Workspace 路径不可用", sys.stdout))
        for e in ws_errors:
            out(f"  {e}")
        out("PKS 不会自动接管或覆盖非空工作区；请提供其他安全路径。")
        ws_raw = ask_input("请输入其他 Workspace 路径 [回车取消]：").strip()
        if not ws_raw:
            raise SystemExitWithCode(EXIT_USAGE, "[取消] Workspace 路径未通过安全检查。")
        workspace_was_default = False
        chosen_ws = Path(os.path.expandvars(ws_raw)).expanduser().absolute()
    args.workspace = str(chosen_ws)
    args._workspace_was_default = workspace_was_default

    # 3) PKS Instance：默认路径同样必须通过完整的只读安全检查。
    _, inst_default = wizard_default_paths(args)
    if getattr(args, "instance_path", None):
        chosen_inst = interactive_instance_path(
            str(args.instance_path), Path(args.workspace), local_mode=args.local_mode
        )
    else:
        out("")
        show_wizard_navigation_hint()
        show_wizard_path_hint("请输入 PKS 实例目录路径：")
        out(ui.field_block("PKS 实例目录", "用于保存当前项目的 PKS 数据与项目知识。",
                           default=inst_default, mark="可直接回车", stream=sys.stdout))
        inst_raw = ask_input("请输入 PKS 实例目录路径：").strip()
        chosen_inst = (interactive_instance_path(
            inst_raw, Path(args.workspace), local_mode=args.local_mode
        ) if inst_raw else Path(inst_default).absolute())

    while True:
        inst_errors = instance_quick_check(Path(args.workspace), chosen_inst)
        if not inst_errors:
            break
        out("")
        out(ui.format_status("warning", "PKS Instance 路径不可用", sys.stdout))
        for e in inst_errors:
            out(f"  {e}")
        out(f"  默认建议：{Path(args.workspace) / INSTANCE_NAME}")
        inst_raw = ask_input("请输入其他 PKS Instance 路径 [回车取消]：").strip()
        if not inst_raw:
            raise SystemExitWithCode(EXIT_USAGE, "[取消] PKS Instance 路径未通过安全检查。")
        chosen_inst = Path(os.path.expandvars(inst_raw)).expanduser().absolute()
    args.instance_path = str(chosen_inst)

    global _WIZARD_NAVIGATION_CONTEXT
    outer_context = _WIZARD_NAVIGATION_CONTEXT
    repository_context = (
        "edit_repositories" if outer_context == "edit_repositories" else "repositories"
    )
    while True:
        _WIZARD_NAVIGATION_CONTEXT = repository_context
        try:
            # 4) 按已选来源收集仓库：本地路径 / 远端 Git URL，互斥。
            _step(2)
            _section("代码仓库配置")
            if args.local_mode:
                collect_local_repository_specs_interactive(args)
            else:
                args.repo_branch = list(getattr(args, "repo_branch", None) or [])
                topology = getattr(args, "remote_topology", None)
                if topology == "monorepo":
                    out("[单仓库 / Monorepo]")
                    out("一个仓库包含完整项目代码，例如前后端位于同一仓库。")
                    args.app = ask_required_remote_url("单仓库 / Monorepo", "app", args)
                    args.app_branch = ask_branch(
                        "代码分支 [回车使用远端默认分支]：", rid="app"
                    )
                elif topology == "split":
                    out("[前后端分离]")
                    out("需要分别提供 Backend 和 Frontend 两个 Git 仓库。")
                    args.backend = ask_required_remote_url("Backend", "backend", args)
                    args.backend_branch = ask_branch(
                        "Backend 代码分支 [回车使用远端默认分支]：", rid="backend"
                    )
                    args.frontend = ask_required_remote_url("Frontend", "frontend", args)
                    args.frontend_branch = ask_branch(
                        "Frontend 代码分支 [回车使用远端默认分支]：", rid="frontend"
                    )
                elif topology == "custom":
                    collect_remote_repository_inputs(
                        args,
                        title="自定义多仓库",
                        description=(
                            "按需录入一个或多个仓库；格式：<仓库ID>=<Git地址>。"
                            "例如 backend=https://git.example.com/org/api.git。"
                        ),
                        prompt="请输入仓库 [回车结束]：",
                        require_at_least_one=True,
                    )
                else:
                    # 已通过命令行提供部分 URL，或兼容未经过新结构选择器的内部调用。
                    out("可以分别配置后端和前端仓库；两者都不配置时，需要提供一个完整的项目仓库。")
                    if not args.backend:
                        out("[后端仓库]")
                        out(ui.field_block("Git 地址", "后端仓库地址（HTTPS / SSH / 内网 HTTP）。",
                                           stream=sys.stdout))
                        args.backend = ask_url(
                            "请输入 Git 地址 [回车跳过]：",
                            repo_id="backend",
                            args=args,
                        )
                        if args.backend:
                            args.backend_branch = ask_branch(
                                "代码分支 [回车使用远端默认分支]：", rid="backend"
                            )
                        out("")
                    if not args.frontend:
                        out("[前端仓库]")
                        out(ui.field_block("Git 地址", "前端仓库地址（HTTPS / SSH / 内网 HTTP）。",
                                           stream=sys.stdout))
                        args.frontend = ask_url(
                            "请输入 Git 地址 [回车跳过]：",
                            repo_id="frontend",
                            args=args,
                        )
                        if args.frontend:
                            args.frontend_branch = ask_branch(
                                "代码分支 [回车使用远端默认分支]：", rid="frontend"
                            )
                        out("")
                    if not (args.backend or args.frontend or args.app):
                        out("[单仓库 / Monorepo]")
                        out(ui.field_block(
                            "Git 地址", "前后端均为空时必填。",
                            required=True, stream=sys.stdout
                        ))
                        args.app = ask_required_remote_url(
                            "单仓库 / Monorepo", "app", args
                        )
                        args.app_branch = ask_branch(
                            "代码分支 [回车使用远端默认分支]：", rid="app"
                        )
                        out("")
    
                if topology != "custom":
                    collect_remote_repository_inputs(
                        args,
                        title="附加仓库",
                        description=(
                            "可选。格式：<仓库ID>=<Git地址>，"
                            "例如 docs=https://git.example.com/org/docs.git；可输入多个。"
                        ),
                        prompt="请输入附加仓库 [回车结束]：",
                    )
    
            # 项目标识（Project ID）：默认推导依赖仓库名，故保留在仓库配置之后询问；
            # 仅优化中文标题与说明，不改变输入顺序与生成逻辑。
            if getattr(args, "project_id", None) and not REPO_ID_RE.fullmatch(str(args.project_id)):
                _status("warning", f"Project ID 不符合命名规则：{args.project_id}",
                        "只能使用小写字母、数字和连字符；请输入合法值或留空自动生成。")
                args.project_id = None
            if not getattr(args, "project_id", None):
                out("")
                out(ui.field_block("项目标识", "用于唯一识别当前项目；留空时由 PKS 自动生成。",
                                   auto="技术字段名：Project ID。", stream=sys.stdout))
                while True:
                    id_raw = ask_input("请输入项目标识 [回车自动生成]：").strip()
                    if not id_raw:
                        break
                    if not REPO_ID_RE.fullmatch(id_raw):
                        _status("warning", f"Project ID 不符合命名规则：{id_raw}",
                                "只能使用小写字母、数字和连字符，例如 my-project。")
                        continue
                    args.project_id = id_raw
                    break
        except WizardBackToProject:
            _WIZARD_NAVIGATION_CONTEXT = "project_setup"
            _status(
                "info",
                "返回项目配置",
                "此前本轮仓库录入将清空，修改完成后请重新录入，避免新旧配置混合。",
            )
            edit_project_settings_before_repository_step(
                args, prompt_source_mode=prompt_source_mode
            )
            reset_wizard_repository_inputs(args)
            continue
        else:
            break
        finally:
            _WIZARD_NAVIGATION_CONTEXT = outer_context


def wizard_collect(args, *, prompt_source_mode: bool = False) -> None:
    """交互向导入口；首次进入从项目配置开始，重新录入仓库时保留编辑上下文。"""
    context = _WIZARD_NAVIGATION_CONTEXT or "project_setup"
    return _run_with_wizard_navigation(
        context,
        _wizard_collect_impl,
        args,
        prompt_source_mode=prompt_source_mode,
    )


def remote_repository_conflict(rid: str, clean_url: str, args) -> str:
    """在录入当前仓库时检查 ID / Git URL 是否与已登记仓库重复。"""
    existing: list[tuple[str, str]] = []
    for key, fixed_id in (("backend", "backend"), ("frontend", "frontend"), ("app", "app")):
        value = getattr(args, key, None)
        if value:
            existing.append((fixed_id, str(value)))
    for item in getattr(args, "repo", None) or []:
        existing_id, sep, existing_url = str(item).partition("=")
        if sep and existing_id.strip() and existing_url.strip():
            existing.append((existing_id.strip(), existing_url.strip()))
    clean_identity = sanitize_url(clean_url)
    for existing_id, existing_url in existing:
        if existing_id == rid:
            return f"Repository ID 重复：{rid}"
        ok, _msg, existing_clean = validate_git_url(existing_url)
        if ok and sanitize_url(existing_clean) == clean_identity:
            return f"该 Git URL 已登记为 {existing_id}，不能重复添加（当前 ID：{rid}）"
    return ""


def ask_url(prompt: str, *, repo_id: str = "", args=None) -> str:
    """向导收集 Git URL：语法、重复身份与 HTTP 风险均在当前输入框内处理。"""
    while True:
        raw = ask_input(prompt).strip()
        if not raw:
            return ""
        ok, msg, clean, info = validate_git_url_detailed(raw)
        if not ok:
            _status("warning", f"URL 无效：{msg}")
            continue
        if repo_id and args is not None:
            conflict = remote_repository_conflict(repo_id, clean, args)
            if conflict:
                _status("warning", conflict, "请重新输入当前仓库地址。")
                continue
        if info.get("insecure_http"):
            _status("warning", "检测到 HTTP Git 地址",
                    "该地址可以用于内网 Git 服务，但传输未加密；建议优先使用 SSH 或 HTTPS")
            if not ask_confirm("是否继续使用此地址？[y/N]："):
                continue
        return clean



def _ask_plan_review_action_impl() -> str:
    """初始化计划确认菜单：先确认，再开始执行；编辑不会触发任何写入。"""
    while True:
        choice = ask_input(
            "请选择 [1=确认并开始初始化 / 2=修改项目配置 / 3=修改仓库配置 / 0=取消]："
        ).strip().lower()
        if choice in ("1", "y", "yes", "是"):
            return "confirm"
        if choice in ("back", ":back"):
            return "edit_repositories"
        if choice == "2":
            return "edit_project"
        if choice == "3":
            return "edit_repositories"
        if choice in ("", "0", "n", "no", "取消"):
            return "cancel"
        _status("warning", "选项无效", "请输入 1、2、3 或 0。")


def ask_plan_review_action() -> str:
    """在计划确认阶段启用统一导航命令与逐输入提示。"""
    return _run_with_wizard_navigation("plan_review", _ask_plan_review_action_impl)


def pin_plan_values(args, plan: InitPlan) -> None:
    """编辑后重新生成计划时，保留当前计划中已经推导出的稳定值。"""
    args.project_name = plan.project_name
    args.project_id = plan.project_id
    args.workspace = str(Path(plan.workspace).resolve())
    args.instance_path = str(plan.instance_dir().resolve())


def edit_project_settings_interactive(args, plan: InitPlan, *, local_mode: bool) -> None:
    """在计划确认阶段编辑项目名称、Project ID、Workspace 与 Instance 路径。"""
    pin_plan_values(args, plan)

    raw = ask_input(f"项目名称 [回车保持：{plan.project_name}]：").strip()
    if raw:
        args.project_name = raw

    while True:
        raw = ask_input(f"Project ID [回车保持：{plan.project_id}]：").strip()
        if not raw:
            break
        if REPO_ID_RE.fullmatch(raw):
            args.project_id = raw
            break
        _status("warning", f"Project ID 不符合命名规则：{raw}",
                "只能使用小写字母、数字和连字符，例如 my-project。")

    raw = ask_input(f"Workspace 路径 [回车保持：{plan.workspace}]：").strip()
    while raw:
        candidate = Path(os.path.expandvars(raw)).expanduser().absolute()
        errors = workspace_quick_check(
            candidate, require_parent=local_mode, allow_existing_contents=local_mode
        )
        if not errors:
            args.workspace = str(candidate)
            break
        _status("warning", "Workspace 路径不可用")
        for error in errors:
            out(f"  {error}")
        raw = ask_input("请重新输入 Workspace 路径 [回车保持原值]：").strip()

    original_workspace = Path(plan.workspace).resolve()
    current_instance = Path(plan.instance_dir()).resolve()
    instance_was_default = same_path(
        current_instance, original_workspace / INSTANCE_NAME
    )
    workspace_changed = not same_path(Path(args.workspace), original_workspace)
    suggested_instance = (Path(args.workspace) / INSTANCE_NAME
                          if workspace_changed and instance_was_default
                          else current_instance)
    raw = ask_input(f"PKS Instance 路径 [回车使用建议值：{suggested_instance}]：").strip()
    candidate = (interactive_instance_path(
        raw, Path(args.workspace), local_mode=local_mode
    ) if raw else suggested_instance)
    while True:
        errors = instance_quick_check(Path(args.workspace), candidate)
        if not errors:
            args.instance_path = str(candidate)
            break
        _status("warning", "PKS Instance 路径不可用")
        for error in errors:
            out(f"  {error}")
        raw = ask_input("请重新输入 PKS Instance 路径 [回车恢复原 Workspace 与 Instance 路径]：").strip()
        if not raw:
            # 原计划在进入编辑前已通过完整预检；恢复原路径是安全且可预期的退出方式。
            args.workspace = str(original_workspace)
            args.instance_path = str(current_instance)
            candidate = current_instance
            break
        candidate = interactive_instance_path(
            raw, Path(args.workspace), local_mode=local_mode
        )


def edit_remote_repositories_interactive(args, plan: InitPlan) -> None:
    """重新录入当前远端模式的仓库；项目与路径设置保持不变。"""
    out("即将重新录入仓库配置；当前仓库录入将清空，但不会修改源码目录或 Git 仓库。")
    pin_plan_values(args, plan)
    args.backend = None
    args.frontend = None
    args.app = None
    args.backend_branch = None
    args.frontend_branch = None
    args.app_branch = None
    args.repo = []
    args.repo_branch = []
    args.local_repo = []
    args.local_mode = False
    wizard_collect(args, prompt_source_mode=False)


def edit_local_repositories_interactive(args, plan: InitPlan) -> None:
    """重新录入当前本地接入模式的仓库；项目与路径设置保持不变。"""
    out("即将重新录入仓库配置；当前仓库录入将清空，但不会修改源码目录或 Git 仓库。")
    pin_plan_values(args, plan)
    args.local_repo = []
    args.local_mode = True
    _step(2)
    _section("代码仓库配置")
    collect_local_repository_specs_interactive(args)

def build_init_plan(args, interactive: bool) -> tuple[InitPlan, str]:
    """构建唯一 InitPlan（设计 §5.1 / §7）。返回 (plan, entry)。"""
    if interactive:
        wizard_collect(args)

    specs = collect_repos_from_args(args)
    if not specs:
        raise SystemExitWithCode(
            EXIT_USAGE, "[参数错误] 至少提供一个仓库（--backend/--frontend/--app/--repo）。")

    workspace_value = getattr(args, "workspace", None)
    workspace_was_default = bool(getattr(args, "_workspace_was_default", False))
    explicit_ws = None if workspace_was_default else workspace_value
    explicit_id = getattr(args, "project_id", None)
    explicit_name = getattr(args, "project_name", None)

    if explicit_id and not REPO_ID_RE.match(explicit_id):
        raise SystemExitWithCode(
            EXIT_USAGE,
            f"[参数错误] --project-id 必须匹配 slug 规则（小写字母/数字/连字符）：{explicit_id}")

    # 种子推导（B09 增量：项目名称优先，中文名称走稳定哈希后备，不误当作路径）：
    #   显式项目名称 > 自定义 Workspace 文件夹名 > 第一个仓库 URL 名
    used_hash = False
    if explicit_name:
        seed_source = explicit_name
    elif explicit_ws:
        ws = Path(explicit_ws).expanduser()
        seed_source = Path(ws).name or Path(ws).anchor
    else:
        seed_source = url_repo_name(specs[0].clone_url)

    project_id, used_hash = make_project_id(seed_source)
    if explicit_id:
        project_id, used_hash = explicit_id, False

    if explicit_ws:
        ws = Path(os.path.expandvars(str(explicit_ws))).expanduser()
        ws_abs = str(Path(os.path.abspath(str(ws))))
    elif workspace_value:
        # 用户接受了安全默认目录：实际路径用于执行，但不改变 Project ID 的仓库名推导规则。
        ws_abs = str(Path(os.path.expandvars(str(workspace_value))).expanduser().absolute())
    else:
        # 非向导调用的默认 Workspace = 本次初始化启动时的当前终端目录。
        ws_abs = str(init_cwd().absolute())

    project_name = explicit_name or seed_source

    # PKS Instance 独立路径（B09 增量增强 v0.2 §4）：默认 workspace/project-pks；
    # 显式 --instance-path / 向导输入优先；支持 Workspace 外部 / 不同盘符。
    inst_raw = getattr(args, "instance_path", None)
    if inst_raw:
        inst_p = Path(os.path.expandvars(str(inst_raw))).expanduser()
        inst_abs = str(Path(os.path.abspath(str(inst_p))))
    else:
        inst_abs = str(Path(ws_abs) / INSTANCE_NAME)

    plan = InitPlan(project_name=project_name, project_id=project_id,
                    workspace=ws_abs, instance_name=INSTANCE_NAME,
                    repositories=specs, instance_path=inst_abs)
    if used_hash:
        _status("info", "项目名称包含中文，无法直接生成英文项目标识。",
                f"已自动生成项目标识：{plan.project_id}"
                "（可用 --project-id 覆盖）")
    entry, entry_status = decide_agent_entry(Path(plan.workspace))
    return plan, entry


# ---------------------------------------------------------------- 依赖自举

def install_deps_and_relaunch(args, plan: InitPlan, entry: str,
                              entry_status: str) -> int:
    """创建产品仓库隔离 .venv 并安装 requirements.txt，然后用 .venv 重启 CLI。

    仅在用户最终确认后调用（确认已覆盖依赖安装 + 远端验证 + Clone + 写入）。
    """
    venv_dir = PRODUCT_ROOT / ".venv"
    _status("running", "依赖自举",
            f"正在创建产品仓库隔离虚拟环境：{venv_dir}")
    r = subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], shell=False)
    if r.returncode != 0:
        _status("failed", "依赖自举",
                ".venv 创建失败；已停止项目 Clone，未写入任何项目目录")
        out("       修复建议（任选其一）：")
        out("       1) python -m pip install -r requirements.txt   # 安装到当前环境")
        out(f"       2) 手动创建 {venv_dir} 后重新运行 python pks.py init")
        return EXIT_ERROR
    vpy = venv_python(PRODUCT_ROOT)
    if vpy is None:
        _status("failed", "依赖自举",
                ".venv 已创建但未找到解释器；已停止项目 Clone")
        return EXIT_ERROR
    _status("running", "依赖自举",
            f"正在安装 requirements.txt（仅写入 {venv_dir}，不改全局环境/PATH）")
    r = subprocess.run([str(vpy), "-m", "pip", "install", "-r",
                        str(PRODUCT_ROOT / "requirements.txt")], shell=False)
    if r.returncode != 0:
        _status("failed", "依赖自举",
                "依赖安装失败；已停止项目 Clone，未写入任何项目目录")
        out("       修复建议：检查网络后重试，或手动执行：")
        out(f"       {vpy} -m pip install -r requirements.txt")
        return EXIT_ERROR

    env = dict(os.environ)
    env[VENV_RELAUNCH_MARK] = "1"
    if not args.non_interactive:
        env[CONFIRMED_MARK] = "1"
    relaunch_argv = [str(vpy), str(Path(__file__).resolve()), "init"]
    for key in ("workspace", "instance_path", "app", "app_branch",
                "backend", "backend_branch", "frontend", "frontend_branch",
                "project_name", "project_id"):
        v = getattr(args, key, None)
        if v:
            flag = "--" + key.replace("_", "-")
            relaunch_argv += [flag, str(v)]
    for spec in args.repo or []:
        relaunch_argv += ["--repo", spec]
    for spec in getattr(args, "local_repo", None) or []:
        relaunch_argv += ["--local-repo", spec]
    for spec in getattr(args, "repo_branch", None) or []:
        relaunch_argv += ["--repo-branch", spec]
    if args.non_interactive or (getattr(args, "local_repo", None) and not args.non_interactive):
        # 本地模式的确认已在原始 init 计划中完成；依赖安装后使用同一组参数无交互续跑。
        relaunch_argv += ["--non-interactive", "--yes"]
    if args.dry_run:
        relaunch_argv += ["--dry-run"]
    if args.resume:
        relaunch_argv += ["--resume"]
    if getattr(args, "reconfigure", False):
        relaunch_argv += ["--reconfigure"]
    if getattr(args, "verbose", False):
        relaunch_argv += ["--verbose"]
    _status("done", "依赖自举", "安装完成；使用 .venv Python 重新启动初始化 CLI")
    proc = subprocess.run(relaunch_argv, env=env, shell=False)
    return proc.returncode


# ---------------------------------------------------------------- init 主命令

def stdin_is_tty() -> bool:
    """当前 stdin 是否为交互终端（管道 / CI 中向导不可用，按非交互 fail-closed）。"""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:  # noqa: BLE001
        return False



def print_noninteractive_mode_notice(*, auto_detected: bool) -> None:
    """解释非交互执行模式与所需参数，避免 IDE / Agent 环境静默降级。"""
    if auto_detected:
        _status(
            "info",
            "检测到标准输入不是交互终端，已自动切换为非交互模式",
            "本次不会启动交互向导；如需交互操作，请在 PowerShell / Terminal 中运行。",
        )
    else:
        _status(
            "info",
            "已启用非交互模式（--non-interactive）",
            "本次不会弹出输入问题，也不会等待人工确认。",
        )
    out("非交互模式不会自动猜测缺失配置，也不会自动添加 --yes。")
    out("必需参数：--workspace + 至少一个仓库来源 + --yes。")
    out("远端仓库可使用 --backend / --frontend / --app / --repo ID=URL；")
    out("已有本地仓库可重复使用 --local-repo ID=PATH。")
    out("建议先使用 --dry-run 检查计划，再移除 --dry-run 执行。")


def print_noninteractive_command_examples() -> None:
    """缺参时展示可直接改写的远端 / 本地命令模板。"""
    _section("非交互命令示例（先预览）")
    out("单仓库 / Monorepo：")
    out('  python pks.py init --non-interactive --workspace "<Workspace>" '
        '--app "<Git URL>" --yes --dry-run')
    out("前后端分离：")
    out('  python pks.py init --non-interactive --workspace "<Workspace>" '
        '--backend "<Backend Git URL>" --frontend "<Frontend Git URL>" --yes --dry-run')
    out("自定义多仓库：")
    out('  python pks.py init --non-interactive --workspace "<Workspace>" '
        '--repo "backend=<Backend Git URL>" --repo "frontend=<Frontend Git URL>" '
        '--yes --dry-run')
    out("已有本地仓库：")
    out('  python pks.py init --non-interactive --workspace "<Workspace>" '
        '--local-repo "backend=<Local Git Path>" --yes --dry-run')
    out("确认预览计划无误后，移除 --dry-run 再执行；保留 --yes 表示明确授权。")


def load_pointer(workspace: Path) -> Optional[dict]:
    """读取 Workspace 指针 `.pks-workspace.yaml`；缺失 / 无法解析返回 None。"""
    p = Path(workspace) / ".pks-workspace.yaml"
    if not p.exists():
        return None
    try:
        import yaml  # 延迟导入
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def already_initialized_report(workspace: Path, pointer: dict) -> int:
    """已初始化项目模式：展示现有配置与检查结果，不再询问 / Clone / B0 / B1。"""
    inst_raw = str(pointer.get("pks_instance_path") or "")
    inst = Path(inst_raw) if inst_raw else workspace / INSTANCE_NAME
    out(ui.section("已初始化项目", stream=sys.stdout))
    out("")
    out(f"  Workspace  ：{workspace}")
    out(f"  PKS 实例    ：{inst}（来源：.pks-workspace.yaml）")
    if pointer.get("project_id"):
        out(f"  Project ID ：{pointer['project_id']}")
    if not inst.is_dir():
        _status("blocked", "指针指向的实例目录不存在（可能被移动或删除）",
                "请人工确认后修正 .pks-workspace.yaml，本工具不自动接管")
        return EXIT_BLOCKED

    # 读取 Bootstrap 状态与 Profile（只读展示）
    boot = read_bootstrap_status(inst)
    overall = ((boot or {}).get("bootstrap", {}).get("overall_status")) or "unknown"
    cfg_path = inst / ".pks" / "config.yaml"
    try:
        import yaml  # 延迟导入
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    except Exception as e:  # noqa: BLE001
        _status("blocked", "实例 config.yaml 无法解析",
                f"{e.__class__.__name__}: {e}")
        return EXIT_BLOCKED
    from pks_paths import PathResolveError, resolve_repo_path
    repos = cfg.get("repositories") or {}
    out("  仓库映射：")
    for rid, entry in repos.items():
        try:
            rp = resolve_repo_path(inst, rid, entry, cfg)
            shown = str(rp) + ("" if rp.is_dir() else "  [目录缺失]")
        except PathResolveError as e:
            shown = f"<解析失败：{e}>"
        out(f"    - {rid:<10} base={entry.get('base', 'instance'):<9} -> {shown}")
    retired_repos = cfg.get("retired_repositories") or {}
    if retired_repos:
        out("  Retired 仓库（历史身份，不参与正常解析）：")
        for rid, rentry in retired_repos.items():
            out(f"    - {rid:<10} last_path={rentry.get('last_path')} "
                f"last_base={rentry.get('last_base', 'instance')} "
                f"retired_at={rentry.get('retired_at', '?')}")
    out(f"  初始化状态：overall_status={overall}")

    # 只读校验：validate_instance.py（不改任何文件）
    r = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "validate_instance.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    ok = r.returncode == 0
    out("  配置校验：" + ui.format_status("passed" if ok else "failed",
                                         "validate_instance.py 实例配置校验", sys.stdout))
    if not ok:
        for line in sanitize_git_output((r.stdout or "")).splitlines():
            if line.startswith(("[Failed]", "[失败]")):
                out("    " + line.strip()[:200])

    label = ("already_initialized / " + overall) if ok else "already_initialized（配置校验未通过）"
    out(f"  结论：{label}")
    out("  说明：检测到 .pks-workspace.yaml，已进入已初始化项目模式；"
        "未重新询问、未 Clone、未执行后续初始化。")
    out("  更改配置：如需变更路径或仓库，请显式使用 --reconfigure（展示差异计划并重新确认）。")
    return EXIT_OK if ok else EXIT_ERROR


def cmd_reconfigure(args, interactive: bool, deps_missing: list[str]) -> int:
    """--reconfigure：读取现有配置 → 展示差异计划 → 明确确认 → 安全应用。

    首版可安全应用：新增仓库（Clone + 放置 + 追加 config 条目 + B1 增量合并）。
    路径移动 / 删除仅展示人工操作计划，不自动执行（§5 首版不得自动移动）。
    """
    ws = Path(args.workspace).expanduser().resolve()
    pointer = load_pointer(ws)
    if pointer is None:
        err("[参数错误] --reconfigure 需要 --workspace 指向已初始化项目"
            "（存在 .pks-workspace.yaml）。")
        return EXIT_USAGE
    inst = Path(str(pointer.get("pks_instance_path") or ws / INSTANCE_NAME))
    ensure_runtime_imports()
    try:
        import yaml  # 延迟导入
        cfg = yaml.safe_load((inst / ".pks" / "config.yaml").read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        _status("blocked", "实例 config.yaml 无法解析",
                f"{e.__class__.__name__}: {e}")
        return EXIT_BLOCKED
    from pks_paths import build_local_paths, resolve_repo_path

    existing_repos = cfg.get("repositories") or {}
    retired_repos = cfg.get("retired_repositories") or {}
    specs = collect_repos_from_args(args)
    # 稳定身份：Retired Repository ID 不允许被其他 Repository 复用；必须走显式 Restore
    conflicts = [s for s in specs if s.id in retired_repos]
    if conflicts:
        for s in conflicts:
            _status("blocked", f"Repository ID 已被 Retired Registry 占用：{s.id}",
                    "不允许复用已移除 Repository 的 ID；如需恢复原仓库，请使用 "
                    f"pks.py repo restore --workspace {ws} --id {s.id} --path <path> --base workspace")
        out("未写入 config、未 Clone、未修改任何文件。")
        return EXIT_BLOCKED
    to_add = [s for s in specs if s.id not in existing_repos]
    unchanged = [s for s in specs if s.id in existing_repos]
    inst_changed = bool(getattr(args, "instance_path", None)) \
        and not same_path(inst, Path(args.instance_path))

    lines = [ui.section("Reconfigure 差异计划", stream=sys.stdout),
             f"  Workspace  ：{ws}",
             f"  PKS 实例    ：{inst}" + ("（请求变更 → 仅展示人工迁移计划，不自动移动）"
                                         if inst_changed else "（不变）")]
    if to_add:
        lines.append("  将新增仓库：")
        for s in to_add:
            lines.append(f"    - {s.id:<10} {s.sanitized_url()} -> {ws / s.target_name}"
                         + ("（HTTP 明文，已确认）" if s.insecure_http else "")
                         + f"；代码分支：{s.branch_label()}")
    else:
        lines.append("  将新增仓库：无")
    if unchanged:
        lines.append("  请求但已存在（不重复注册）：" + ", ".join(s.id for s in unchanged))
    lines += [
        "  将执行     : 新增仓库远端验证 → staging Clone → 放置 → "
        "追加 config 条目（base: workspace）→ B1 增量合并 → 实例校验",
        "  不会执行   : 移动或删除既有源码仓库 / PKS Instance / Agent 入口；"
        "不覆盖任何已有目录",
    ]
    if inst_changed:
        lines += ["  人工迁移计划（如确认更换实例路径，请手工执行，本工具不自动移动）：",
                  f"    1) 停止使用旧实例 {inst}",
                  f"    2) 将实例目录整体移动到新路径（保留 .pks 与 Git 历史）",
                  f"    3) 更新 {ws / '.pks-workspace.yaml'} 的 pks_instance_path",
                  f"    4) 更新实例 .pks/local-paths.yaml 的 workspace_root（若 Workspace 同时移动）"]
    out("\n".join(lines))
    if args.dry_run:
        out("")
        _status("info", "dry-run", "仅展示差异计划；未访问网络、未写入任何文件")
        return EXIT_OK
    if interactive and not args.yes:
        if not ask_confirm("确认执行上述变更？[y/N]："):
            out("已取消；未做任何修改。")
            return EXIT_USAGE
    elif not interactive and not args.yes:
        err("[参数错误] 非交互模式必须显式提供 --yes（不隐式授权）。")
        return EXIT_USAGE

    if not to_add:
        _status("done", "无可安全自动应用的新增仓库；差异计划已展示（未做任何修改）")
        return EXIT_OK

    # 逐个新增：验证 → staging clone → 放置 → 追加 config
    added: list[RepositorySpec] = []
    reconf_token = uuid.uuid4().hex
    reconf_folder = ("rc-" + reconf_token[:10]) if os.name == "nt" \
        else ("reconf-" + reconf_token)
    staging_root = ws / STATE_DIRNAME / "staging" / reconf_folder
    staging_root.mkdir(parents=True, exist_ok=True)
    for s in to_add:
        target = ws / s.target_name
        if target.exists():
            _status("blocked", f"目标目录已存在，不覆盖：{target}；已中止（未写入 config）")
            return EXIT_BLOCKED
        _status("running", f"远端仓库验证：{s.id}", f"分支={s.branch_label()}")
        rc, _so, se, timed_out = git_ls_remote(s.clone_url)
        if rc != 0:
            code = "timeout" if timed_out else classify_git_failure(se, rc)[0]
            zh = "连接超时" if timed_out else classify_git_failure(se, rc)[1]
            _status("failed", f"远端仓库验证：{s.id}", f"{code}：{zh}")
            out("       未写入 config，可修复后重跑 --reconfigure。")
            return EXIT_PAUSED
        if s.branch and s.branch not in parse_remote_heads(_so):
            _status("failed", f"远端仓库验证：{s.id}",
                    f"远端仓库不存在指定分支：{s.branch}")
            out("       未写入 config，可修复后重跑 --reconfigure（不自动回退到远端默认分支）。")
            return EXIT_PAUSED
        staging = staging_root / s.id
        _status("running", f"仓库克隆：{s.id}", f"分支={s.branch_label()}")
        rc, se = git_clone(s.clone_url, staging, s.branch)
        if rc != 0:
            _status("failed", f"仓库克隆：{s.id}", f"退出码 {rc}；staging 已保留")
            return EXIT_PAUSED
        root = git_root_of(staging)
        if root is None or not same_path(root, staging):
            _status("blocked", f"staging Git Root 校验失败：{s.id}")
            return EXIT_BLOCKED
        if s.branch and git_current_branch(staging) != s.branch:
            _status("blocked", f"仓库分支校验失败：{s.id}",
                    f"实际 {git_current_branch(staging) or '（无法确定）'} != 指定 {s.branch}")
            return EXIT_BLOCKED
        shutil.move(str(staging), str(target))
        _status("done", f"仓库安全放置：{s.id}", f"→ {target}")
        added.append(s)

    # 追加 config 条目（base: workspace；读-校验-原子写）
    cfg["repositories"] = cfg.get("repositories") or {}
    for s in added:
        cfg["repositories"][s.id] = {
            "path": s.target_name, "kind": "source", "base": "workspace"}
    errs = validate_against(cfg, "config.schema.json")
    if errs:
        _status("failed", "更新后的 config.yaml 未通过 Schema 校验（保留原文件）",
                "; ".join(errs[:3]))
        return EXIT_ERROR
    cfg_path = inst / ".pks" / "config.yaml"
    tmp = cfg_path.with_suffix(".yaml.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        yaml_dump(f, cfg)
    os.replace(tmp, cfg_path)
    _status("done", f"config.yaml 已更新（+{len(added)} 个仓库，base: workspace）")

    # 本机定位文件补全（缺失时写入，保证 resolver 可解析）
    lp = inst / ".pks" / "local-paths.yaml"
    if not lp.exists():
        if exclusive_yaml_dump(lp, build_local_paths(ws, PRODUCT_ROOT)):
            _status("done", f".pks/local-paths.yaml 已补全（workspace_root={ws}）")

    # B1 增量合并 + 校验
    rc = run_b1(ReconfigurePlanAdapter(ws, inst, pointer), None)
    if rc != 0:
        _status("paused", f"B1 增量合并退出码 {rc}；仓库已 Clone 且 config 已更新",
                "可稍后手动运行 b1_profile.py 合并 Profile")
        return {3: EXIT_PAUSED, 4: EXIT_BLOCKED}.get(rc, EXIT_ERROR)
    shutil.rmtree(staging_root, ignore_errors=True)
    _status("done", "Reconfigure 完成；建议运行 pks_check.py all 做全量检查")
    return EXIT_OK


class ReconfigurePlanAdapter:
    """给 run_b1 提供最小接口（instance_dir / project_id / project_name）。"""

    def __init__(self, workspace: Path, instance: Path, pointer: dict):
        self._workspace = workspace
        self._instance = instance
        self.project_id = str(pointer.get("project_id") or "project")
        self.project_name = None

    def instance_dir(self) -> Path:
        return self._instance

    @property
    def workspace(self) -> str:
        return str(self._workspace)


def yaml_dump(f, data) -> None:
    import yaml  # 延迟导入
    yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def exclusive_yaml_dump(path: Path, data) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            yaml_dump(f, data)
        return True
    except FileExistsError:
        return False


def cmd_init(args) -> int:
    global _INIT_CWD
    # 固定本次初始化的基准终端目录：默认 Workspace 与实例路径全程以它为准，
    # 避免多次读取 cwd 导致同一次初始化出现不同默认值。
    _INIT_CWD = Path.cwd()
    verbose = bool(getattr(args, "verbose", False))
    _banner()
    interactive = not args.non_interactive
    auto_noninteractive = False
    if interactive and not stdin_is_tty():
        # 无 TTY（管道 / 计划任务 / IDE 集成）：交互向导无法工作，
        # 按非交互模式校验（要求显式 --yes），不静默读取 EOF。
        interactive = False
        auto_noninteractive = True
    # ---- Phase 0：产品完整性（缺文件 → blocked，不进入任何写操作）----
    missing = check_product_files()
    if missing:
        _status("blocked", "产品仓库缺少必要文件：" + ", ".join(missing),
                "请确认在 PKS 产品仓库根目录运行本命令")
        return EXIT_BLOCKED

    # ---- Phase 0b：Git 可用性（初始化全流程依赖 git；缺失时给出明确提示）----
    # 在路径预检 / Clone / B0 / B1 之前检查，避免以 FileNotFoundError: WinError 2
    # 中断。不自动安装 Git，不把 Git 缺失伪装为普通输入错误。
    if not git_executable():
        err("[失败] 初始化失败：未检测到 Git 命令。")
        err("当前初始化需要调用 Git，但系统无法找到 git 可执行程序。")
        err("请检查：")
        err("  1. 是否已安装 Git for Windows（或对应平台 Git）。")
        err("  2. Git 是否已加入 PATH。")
        err("  3. 重新打开 PowerShell / 终端后再试。")
        err("可执行 git --version 确认 Git 是否可用。")
        return EXIT_BLOCKED

    deps = dep_status()
    deps_missing = [name for name, module in RUNTIME_DEPS if not deps[name]]

    if getattr(args, "local_repo", None) and (args.resume or getattr(args, "reconfigure", False)):
        _status("failed", "参数组合无效",
                "--local-repo 仅用于首次接入；恢复请使用 --resume，已初始化项目请使用现有仓库生命周期命令。")
        return EXIT_USAGE

    # ---- resume 分支 ----
    if args.resume:
        plan, state, entry = prepare_resume_plan(args, interactive)
        ensure_runtime_imports()
        errors = precheck_resume_paths(plan, state)
        if errors:
            for e in errors:
                _status("blocked", "恢复预检失败", e)
            return EXIT_BLOCKED
        if interactive and not args.yes:
            out(render_plan(plan, entry, state.get("agent_entry_status", "unknown"),
                            [], resume=True))
            if not ask_confirm("确认按上述状态恢复？[y/N]："):
                out("已取消。")
                return EXIT_USAGE
        ws = Path(plan.workspace).resolve()
        update_phase(ws, state, state.get("phase") or "planned")
        return execute_plan(plan, entry, state, plan.project_name, verbose=verbose)

    # ---- 已初始化项目模式：发现 .pks-workspace.yaml → 不再询问 / Clone / B0 / B1 ----
    if getattr(args, "workspace", None) and not getattr(args, "reconfigure", False) \
            and not (args.backend or args.frontend or args.app or args.repo
                     or getattr(args, "local_repo", None)):
        ws = Path(args.workspace).expanduser()
        pointer = load_pointer(ws)
        if pointer is not None:
            ensure_runtime_imports()
            return already_initialized_report(ws, pointer)

    # ---- --reconfigure：差异计划 + 明确确认（读现有配置，不重新询问既有项）----
    if getattr(args, "reconfigure", False):
        if not args.workspace:
            err("[参数错误] --reconfigure 需要提供 --workspace。")
            return EXIT_USAGE
        return cmd_reconfigure(args, interactive, deps_missing)

    if not interactive:
        print_noninteractive_mode_notice(auto_detected=auto_noninteractive)

    # ---- 非交互完整性：Workspace + 至少一个 URL + --yes ----
    if not interactive:
        problems = []
        if not args.workspace:
            problems.append("缺少 --workspace")
        if not (args.backend or args.frontend or args.app or args.repo
                or getattr(args, "local_repo", None)):
            problems.append("缺少仓库来源（远端 URL 或 --local-repo ID=PATH）")
        if not args.yes:
            problems.append("非交互模式必须显式提供 --yes（不隐式授权）")
        if problems:
            err("[参数错误] 非交互初始化参数不完整：")
            for problem in problems:
                err("  - " + problem)
            print_noninteractive_command_examples()
            return EXIT_USAGE
        if args.dry_run and args.yes:
            pass  # dry-run 不执行任何写操作，--yes 无副作用

    # ---- 统一向导收集输入；本地仓库模式与远端 Clone 模式共用 init 入口 ----
    if interactive:
        wizard_collect(args, prompt_source_mode=True)

    local_repos = list(getattr(args, "local_repo", None) or [])
    remote_repos = bool(args.backend or args.frontend or args.app or args.repo)
    if local_repos or getattr(args, "local_mode", False):
        if remote_repos:
            _status("failed", "仓库来源冲突",
                    "一次 init 只能选择远端 Clone 或已有本地仓库；请移除其中一组参数。")
            return EXIT_USAGE
        return _run_local_repository_init(args, interactive, deps_missing)

    # ---- 计划预检、展示与确认；允许在任何写入前返回修改 ----
    while True:
        plan, entry = build_init_plan(args, interactive=False)
        entry_status = decide_agent_entry(Path(plan.workspace))[1]
        errors = precheck_paths(plan)
        if errors:
            for e in errors:
                _status("blocked", "本地路径预检未通过", e)
            return EXIT_BLOCKED

        out(render_plan(plan, entry, entry_status, deps_missing, resume=False))
        out("")
        if args.dry_run:
            _status("info", "dry-run",
                    "仅完成本地输入与路径计划检查；未访问网络、未创建 .venv、"
                    "未安装依赖、未写入任何文件")
            return EXIT_OK

        needs_review = (interactive and not args.yes
                        and os.environ.get(CONFIRMED_MARK) != "1")
        if not needs_review:
            break
        action = ask_plan_review_action()
        if action == "confirm":
            break
        if action == "cancel":
            out("已取消；本次未执行任何安装、网络访问、Clone 或写入。")
            return EXIT_USAGE
        snapshot = _snapshot_init_wizard_args(args)
        try:
            if action == "edit_project":
                _run_with_wizard_navigation(
                    "edit_project",
                    edit_project_settings_interactive,
                    args,
                    plan,
                    local_mode=False,
                )
            else:
                _run_with_wizard_navigation(
                    "edit_repositories",
                    edit_remote_repositories_interactive,
                    args,
                    plan,
                )
        except WizardBackToPlan:
            _restore_init_wizard_args(args, snapshot)
            _status(
                "info",
                "返回初始化计划",
                "本轮未完成的修改已放弃，原计划保持不变。",
            )
        continue

    if os.environ.get(CONFIRMED_MARK) == "1":
        _status("info", "本次计划已在上次确认中授权（依赖安装后自动继续）")

    # ---- 依赖自举：缺依赖 → .venv → 重启 CLI ----
    if deps_missing:
        if os.environ.get(VENV_RELAUNCH_MARK) == "1":
            _status("blocked", ".venv 环境仍缺少依赖：" + ", ".join(deps_missing))
            out("       不再递归重试；请检查 .venv 与 requirements.txt 后手动安装：")
            out("       python -m pip install -r requirements.txt")
            return EXIT_BLOCKED
        return install_deps_and_relaunch(args, plan, entry, entry_status)
    ensure_runtime_imports()

    # ---- 执行 ----
    state = new_state(plan, entry_status)
    return execute_plan(plan, entry, state, plan.project_name, verbose=verbose)



# ---------------------------------------------------------------- Brownfield Attach（已有本地项目接入）

def _attach_git_snapshot(repo_path: Path) -> dict:
    """读取本地仓库身份与工作区状态；不改变 Git 配置、分支或文件。"""
    def read(*args: str, allow_empty: bool = False) -> str:
        r = subprocess.run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True, shell=False, encoding="utf-8", errors="replace",
            timeout=30)
        if r.returncode != 0 and not allow_empty:
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                f"[阻断] 无法读取本地仓库状态：{repo_path}（git {' '.join(args)}）")
        return (r.stdout or "").strip()

    return {
        "root": read("rev-parse", "--show-toplevel"),
        "head": read("rev-parse", "--verify", "HEAD", allow_empty=True),
        "branch": read("branch", "--show-current", allow_empty=True),
        "status": read("status", "--porcelain=v1", "--untracked-files=all"),
        "remotes": read("remote", "-v", allow_empty=True),
    }


def _resolve_attach_plan(args) -> tuple[InitPlan, list[tuple[str, Path, dict]]]:
    """校验已有 Workspace / 本地 Git 仓库并构造 B0/B1 复用计划。"""
    if not getattr(args, "workspace", None):
        raise SystemExitWithCode(EXIT_USAGE, "[参数错误] attach 必须提供 --workspace。")
    workspace = Path(os.path.expandvars(str(args.workspace))).expanduser().resolve()
    if workspace.exists() and not workspace.is_dir():
        raise SystemExitWithCode(EXIT_BLOCKED, f"[阻断] Workspace 路径已存在但不是目录：{workspace}")
    if not workspace.parent.exists():
        raise SystemExitWithCode(
            EXIT_BLOCKED, f"[阻断] Workspace 的父目录不存在：{workspace.parent}；请先确认目标路径。")
    if workspace == Path(workspace.anchor) or workspace == Path.home().resolve():
        raise SystemExitWithCode(EXIT_BLOCKED, "[阻断] Workspace 不能是磁盘根目录或用户主目录本身。")
    product_root = PRODUCT_ROOT.resolve()
    if is_within(workspace, product_root):
        raise SystemExitWithCode(
            EXIT_BLOCKED, "[阻断] Workspace 位于 PKS 产品仓库内部；请在产品仓库之外选择项目工作区。")
    workspace_git = nearest_existing_git_root(workspace)
    if workspace_git is not None:
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] Workspace 位于现有 Git 仓库内部：{workspace_git}；"
            "为避免向业务源码仓库写入 PKS 文件，请选择源码仓库之外的共同父目录作为 Workspace。")

    pointer = workspace / ".pks-workspace.yaml"
    if pointer.exists():
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] Workspace 已存在定位文件：{pointer}；请先确认是否已经接入 PKS，"
            "不要通过 attach 覆盖或替换现有实例。")
    if state_file(workspace).exists():
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] Workspace 存在初始化恢复状态：{state_file(workspace)}；"
            "请先检查原 init 任务，不要与 attach 混用。")

    instance_raw = getattr(args, "instance_path", None)
    if instance_raw:
        inst_input = Path(os.path.expandvars(str(instance_raw))).expanduser()
        instance = (inst_input if inst_input.is_absolute() else workspace / inst_input).resolve()
    else:
        instance = (workspace / INSTANCE_NAME).resolve()
    if same_path(instance, workspace):
        raise SystemExitWithCode(EXIT_BLOCKED, "[阻断] PKS Instance 不能与 Workspace 相同。")
    if is_within(workspace, instance) and not is_within(instance, workspace):
        raise SystemExitWithCode(EXIT_BLOCKED, "[阻断] PKS Instance 不能是 Workspace 的祖先目录。")
    if instance.exists():
        raise SystemExitWithCode(
            EXIT_BLOCKED, f"[阻断] PKS Instance 目标已存在，不覆盖已有目录：{instance}")
    if is_within(instance, product_root) or is_within(product_root, instance):
        raise SystemExitWithCode(
            EXIT_BLOCKED, "[阻断] PKS Instance 不能与 PKS 产品仓库重叠或包含 PKS 产品仓库。")
    instance_git = nearest_existing_git_root(instance)
    if instance_git is not None:
        raise SystemExitWithCode(
            EXIT_BLOCKED,
            f"[阻断] PKS Instance 位于现有 Git 仓库内部：{instance_git}；"
            "请将实例放在所有源码 Git Root 之外。")

    raw_specs = list(getattr(args, "local_repo", None) or [])
    if not raw_specs:
        raise SystemExitWithCode(
            EXIT_USAGE,
            "[参数错误] 至少提供一个本地仓库：--repo <ID>=<路径>（可重复）。")
    seen_ids: set[str] = set()
    seen_paths: list[Path] = []
    repositories: list[RepositorySpec] = []
    snapshots: list[tuple[str, Path, dict]] = []
    for raw in raw_specs:
        rid, sep, raw_path = str(raw).partition("=")
        rid, raw_path = rid.strip(), raw_path.strip()
        if not sep or not rid or not raw_path:
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] 本地仓库格式必须为 ID=PATH：{raw}")
        if not REPO_ID_RE.fullmatch(rid):
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] Repository ID 必须是小写字母/数字/连字符 slug：{rid}")
        if rid in seen_ids:
            raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] Repository ID 重复：{rid}")
        seen_ids.add(rid)

        raw_repo_path = Path(os.path.expandvars(raw_path)).expanduser()
        repo_path = (raw_repo_path if raw_repo_path.is_absolute()
                     else workspace / raw_repo_path).resolve()
        if not repo_path.is_dir():
            raise SystemExitWithCode(
                EXIT_BLOCKED, f"[阻断] 本地仓库目录不存在：{rid}={repo_path}")
        if same_path(repo_path, workspace):
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                f"[阻断] 本地源码仓库不能与 Workspace 相同：{rid}={repo_path}；"
                "请选择 Workspace 之外的目录作为共同工作区。")
        root = git_root_of(repo_path)
        if root is None or not same_path(Path(root), repo_path):
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                f"[阻断] 路径不是独立 Git Root：{rid}={repo_path}（检测到 Git Root：{root or '无'}）。"
                "Monorepo 请关联仓库根目录，不要关联普通子目录。")
        if is_within(repo_path, instance) or is_within(instance, repo_path):
            raise SystemExitWithCode(
                EXIT_BLOCKED, f"[阻断] 本地仓库与 PKS Instance 路径重叠：{rid}={repo_path}")
        for previous in seen_paths:
            if is_within(repo_path, previous) or is_within(previous, repo_path):
                raise SystemExitWithCode(
                    EXIT_BLOCKED, f"[阻断] 本地仓库目录彼此嵌套：{previous} / {repo_path}")
        facts = _attach_git_snapshot(repo_path)
        if not same_path(Path(facts["root"]), repo_path):
            raise SystemExitWithCode(
                EXIT_BLOCKED, f"[阻断] Git Root 与指定本地目录不一致：{rid}={repo_path}")
        try:
            # 路径契约允许 Workspace 外部的同卷源码仓库（例如 ../MyApp）；
            # 跨盘符无法生成可移植相对路径，必须在写入前阻断。
            relative_path = os.path.relpath(repo_path, workspace).replace(os.sep, "/")
        except (ValueError, OSError) as e:
            raise SystemExitWithCode(
                EXIT_BLOCKED,
                f"[阻断] 本地仓库与 Workspace 之间无法生成相对路径（可能位于不同盘符）："
                f"{rid}={repo_path}；请将 Workspace 与源码仓库放在同一盘符，避免写入绝对本机路径。") from e
        repositories.append(RepositorySpec(
            id=rid, clone_url=str(repo_path), target_name=relative_path))
        snapshots.append((rid, repo_path, facts))
        seen_paths.append(repo_path)

    if getattr(args, "project_name", None):
        project_name = str(args.project_name).strip()
    elif len(snapshots) == 1:
        project_name = snapshots[0][1].name
    else:
        try:
            common = Path(os.path.commonpath([str(item[1]) for item in snapshots]))
            if any(same_path(common, item[1]) for item in snapshots):
                common = common.parent
            project_name = common.name or workspace.name
        except (ValueError, OSError):
            project_name = workspace.name
    project_name = project_name or workspace.name or "project"
    project_id = getattr(args, "project_id", None) or make_project_id(project_name)[0]
    if not REPO_ID_RE.fullmatch(project_id):
        raise SystemExitWithCode(
            EXIT_USAGE,
            f"[参数错误] Project ID 必须匹配小写字母/数字/连字符 slug：{project_id}")

    plan = InitPlan(
        project_name=project_name,
        project_id=project_id,
        workspace=str(workspace),
        instance_name=INSTANCE_NAME,
        repositories=repositories,
        instance_path=str(instance),
    )
    return plan, snapshots


def _run_local_repository_init(args, interactive: bool, deps_missing: list[str]) -> int:
    """统一 init 内部的本地仓库模式；不是独立用户命令。"""
    missing = check_product_files()
    if missing:
        _status("blocked", "产品仓库缺少必要文件：" + ", ".join(missing))
        return EXIT_BLOCKED
    if not git_executable():
        err(git_missing_message())
        return EXIT_BLOCKED

    entry = getattr(args, "entry", "AGENTS.md")
    if entry not in ("AGENTS.md", "CLAUDE.md", "pks-root", "none"):
        raise SystemExitWithCode(EXIT_USAGE, "[参数错误] --entry 值无效。")

    while True:
        plan, snapshots = _resolve_attach_plan(args)
        workspace = Path(plan.workspace).resolve()
        instance = plan.instance_dir().resolve()

        if interactive:
            _step(3)
        out(ui.section("已有项目接入计划（Brownfield Attach）", stream=sys.stdout))
        out(f"  项目名称     ：{plan.project_name}")
        out(f"  Project ID   ：{plan.project_id}")
        out(f"  Workspace    ：{workspace}（仅新增 PKS 文件；其他内容不覆盖）")
        out(f"  PKS Instance ：{instance}（将独立创建）")
        out("  本地源码仓库：")
        for rid, repo_path, facts in snapshots:
            branch = facts["branch"] or "（未检出分支）"
            dirty = "有未提交变化（保留）" if facts["status"] else "工作区 clean"
            out(f"    - {rid:<12} {repo_path}  branch={branch}  {dirty}")
        out(f"  Agent 入口   ：{entry}（已有文件只检查、不覆盖）")
        out("")
        out("  将执行：创建独立 Project PKS Instance → 原地关联本地仓库 → B1 最小画像 → 实例检查")
        out("  不执行：Git Clone / 源码移动 / 源码 Git init / 源码分支切换 / 源码文件写入")
        out("")

        if getattr(args, "dry_run", False):
            _status("info", "dry-run", "仅完成本地路径与 Git 身份检查；未写入任何文件")
            return EXIT_OK
        if interactive and not getattr(args, "yes", False) \
                and os.environ.get(CONFIRMED_MARK) != "1":
            action = ask_plan_review_action()
            if action == "cancel":
                out("已取消；本次未执行任何写入。")
                return EXIT_USAGE
            if action == "confirm":
                break
            snapshot = _snapshot_init_wizard_args(args)
            try:
                if action == "edit_project":
                    _run_with_wizard_navigation(
                        "edit_project",
                        edit_project_settings_interactive,
                        args,
                        plan,
                        local_mode=True,
                    )
                if action == "edit_repositories":
                    _run_with_wizard_navigation(
                        "edit_repositories",
                        edit_local_repositories_interactive,
                        args,
                        plan,
                    )
            except WizardBackToPlan:
                _restore_init_wizard_args(args, snapshot)
                _status(
                    "info",
                    "返回初始化计划",
                    "本轮未完成的修改已放弃，原计划保持不变。",
                )
            continue
        elif not interactive and not getattr(args, "yes", False):
            _status("warning", "非交互模式必须显式提供 --yes；本次未写入。")
            return EXIT_USAGE
        break

    if deps_missing:
        if os.environ.get(VENV_RELAUNCH_MARK) == "1":
            _status("blocked", ".venv 环境仍缺少依赖：" + ", ".join(deps_missing))
            return EXIT_BLOCKED
        # 本地模式确认已覆盖依赖安装与实例创建；依赖安装后使用相同 init 参数继续。
        return install_deps_and_relaunch(
            args, plan, entry, "will_create")

    ensure_runtime_imports()
    before = {rid: facts for rid, _path, facts in snapshots}

    _section("执行已有项目接入")
    _status("running", "创建独立 Project PKS Instance（B0）")
    b0_rc, b0_status = run_b0(plan, entry, verbose=bool(getattr(args, "verbose", False)))
    if b0_rc != EXIT_OK:
        _status("blocked" if b0_rc == EXIT_BLOCKED else "failed",
                f"B0 未完成（{b0_status}）",
                "已保留 B0 实际创建的文件；请按上方错误修复，不要删除源码仓库或实例现场")
        return b0_rc
    _status("done", "创建独立 Project PKS Instance（B0）",
            "独立实例与已有本地仓库关联完成")

    _status("running", "生成项目最小画像（B1）")
    b1_rc = run_b1(plan, plan.project_name, verbose=bool(getattr(args, "verbose", False)))
    if b1_rc != EXIT_OK:
        _status("failed", f"B1 未完成（退出码 {b1_rc}）",
                f"可检查并重跑：python scripts/b1_profile.py --instance \"{instance}\"")
        return b1_rc
    _status("done", "生成项目最小画像（B1）",
            "PROFILE.yaml 生成与 Schema 校验完成")

    _status("running", "实例完整性校验")
    validate = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "validate_instance.py"),
         "--instance", str(instance)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    check = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "pks_check.py"),
         "all", "--instance", str(instance)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    verbose = bool(getattr(args, "verbose", False))
    for process, label in ((validate, "实例校验 "), (check, "完整检查 ")):
        for stream_name in ("stdout", "stderr"):
            output_text = getattr(process, stream_name, "") or ""
            if output_text and (verbose or process.returncode != 0):
                _print_subprocess_output(
                    output_text, True, stream_name, label
                )
    check_text = sanitize_git_output((check.stdout or "") + (check.stderr or ""))
    summary = next((line.strip() for line in check_text.splitlines()
                    if line.startswith("SUMMARY:") or line.startswith("汇总：")), "")
    if not summary:
        summary = f"pks_check.py all 退出码 {check.returncode}（无汇总输出）"

    verify_errors: list[str] = []
    import yaml
    from pks_paths import resolve_repo_path
    try:
        cfg = yaml.safe_load((instance / ".pks" / "config.yaml").read_text(encoding="utf-8")) or {}
        profile = yaml.safe_load((instance / "project" / "PROFILE.yaml").read_text(encoding="utf-8")) or {}
        configured = set((cfg.get("repositories") or {}).keys())
        profiled = {item.get("id") for item in
                    (profile.get("topology", {}).get("repositories") or [])
                    if isinstance(item, dict)}
        expected = {rid for rid, _path, _facts in snapshots}
        if configured != expected:
            verify_errors.append(f"Config 仓库集合不一致：{sorted(configured)} != {sorted(expected)}")
        if profiled != expected:
            verify_errors.append(f"Profile 仓库集合不一致：{sorted(profiled)} != {sorted(expected)}")
        if profile.get("project", {}).get("id") != plan.project_id:
            verify_errors.append("Profile Project ID 与接入计划不一致")
        for rid, repo_path, _facts in snapshots:
            entry_data = (cfg.get("repositories") or {}).get(rid) or {}
            resolved = resolve_repo_path(instance, rid, entry_data, cfg)
            root = git_root_of(resolved) if resolved.is_dir() else None
            if not same_path(resolved, repo_path) or root is None or not same_path(Path(root), repo_path):
                verify_errors.append(f"仓库路径 / Git Root 校验失败：{rid} -> {resolved}（Git Root={root}）")
    except Exception as e:  # noqa: BLE001
        verify_errors.append(f"Config / Profile 读取或路径校验异常：{e.__class__.__name__}: {e}")

    pointer_path = workspace / ".pks-workspace.yaml"
    try:
        pointer = yaml.safe_load(pointer_path.read_text(encoding="utf-8")) or {}
        if not same_path(Path(str(pointer.get("pks_instance_path") or "")), instance):
            verify_errors.append("Workspace 指针未指向本次创建的 PKS Instance")
    except Exception as e:  # noqa: BLE001
        verify_errors.append(f"Workspace 指针校验失败：{e.__class__.__name__}: {e}")

    unchanged = True
    for rid, repo_path, facts in snapshots:
        try:
            after = _attach_git_snapshot(repo_path)
            if after != facts:
                unchanged = False
                verify_errors.append(
                    f"源码仓库状态在接入前后发生变化，请人工核对（不自动回滚）：{rid}")
        except Exception as e:  # noqa: BLE001
            unchanged = False
            verify_errors.append(f"无法复核源码仓库状态：{rid}（{e.__class__.__name__}）")

    counts = parse_check_summary(summary)
    try:
        boot = read_bootstrap_status(instance) or {}
        overall = (boot.get("bootstrap", {}).get("overall_status") or "unknown")
    except Exception:
        overall = "unknown"

    local_agent_file = workspace / "AGENTS.md"
    if local_agent_file.is_symlink() or (
        local_agent_file.exists() and not local_agent_file.is_file()
    ):
        local_agent_status = "needs_manual_merge"
    elif local_agent_file.is_file():
        local_agent_text = local_agent_file.read_text(
            encoding="utf-8", errors="replace")
        local_agent_status = (
            "linked" if agent_entry_is_linked(local_agent_text)
            else "needs_manual_merge"
        )
    else:
        local_agent_status = "not_created" if entry == "AGENTS.md" else "not_selected"

    local_claude_file = workspace / "CLAUDE.md"
    if local_claude_file.exists():
        local_claude_status = "present"
    else:
        local_claude_status = (
            "not_created" if entry == "CLAUDE.md" else "not_applicable"
        )

    result_repositories = [
        {
            "id": rid,
            "path": str(repo_path),
            "branch": facts["branch"] or "（未检出分支）",
        }
        for rid, repo_path, facts in snapshots
    ]
    result_ok = (
        validate.returncode == 0 and check.returncode == 0 and not verify_errors
    )
    if not result_ok:
        for issue in verify_errors:
            _status("failed", issue)
        _status("failed", "已有项目接入未通过最终验收",
                f"实例现场保留：{instance}；请先修复检查项，不要重新创建第二个实例")
    else:
        _status(
            "done",
            "实例完整性校验",
            f"通过：{counts.get('passed', 0)} 失败：{counts.get('failed', 0)} "
            f"跳过：{counts.get('skipped', 0)} 阻断：{counts.get('blocked', 0)}",
        )
    render_initialization_result(
        plan,
        entry,
        source_mode="已有本地仓库接入（不 Clone）",
        overall_status=overall,
        repositories=result_repositories,
        stage_results={"B0": b0_rc == EXIT_OK, "B1": b1_rc == EXIT_OK},
        counts=counts,
        validation_ok=validate.returncode == 0,
        check_ok=check.returncode == 0 and not verify_errors,
        source_integrity_ok=unchanged,
        source_integrity_detail=(
            "接入前后快照一致" if unchanged else "接入前后快照不一致，需人工核对"
        ),
        agent_entry_status=local_agent_status,
        claude_entry_status=local_claude_status,
        check_summary=summary,
        success=result_ok,
    )
    return EXIT_OK if result_ok else EXIT_ERROR


# ---------------------------------------------------------------- Instance Upgrade

def cmd_instance_upgrade(args) -> int:
    """预览或执行受控 Instance Upgrade。"""
    ensure_runtime_imports()
    from pks_instance_upgrade import run_instance_upgrade
    return run_instance_upgrade(
        Path(os.path.expandvars(str(args.instance))).expanduser(),
        PRODUCT_ROOT,
        apply=bool(args.yes),
        accept_managed=list(args.accept_managed or []),
        show_diff=bool(getattr(args, "show_diff", False)),
        diff_file=getattr(args, "diff_file", None),
        details=bool(getattr(args, "details", False)),
    )


# ---------------------------------------------------------------- Product Runtime 定位与绑定

def cmd_runtime_bind(args) -> int:
    """把当前产品源码库绑定到指定 Instance；只更新本机 local-paths，不修改项目数据。"""
    ensure_runtime_imports()
    import yaml
    from pks_paths import (
        PathResolveError, resolve_workspace_root, validate_product_root,
        write_yaml_transactional,
    )

    instance = Path(os.path.expandvars(str(args.instance))).expanduser().resolve()
    config_path = instance / ".pks" / "config.yaml"
    local_paths_path = instance / ".pks" / "local-paths.yaml"
    if not instance.is_dir() or not config_path.is_file():
        _status("blocked", "目标不是有效的 Project PKS Instance",
                f"缺少目录或配置：{config_path}")
        return EXIT_BLOCKED

    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(config, dict):
            raise ValueError(".pks/config.yaml 顶层必须是对象")
        if local_paths_path.exists():
            local_paths = yaml.safe_load(local_paths_path.read_text(encoding="utf-8")) or {}
            if not isinstance(local_paths, dict):
                raise ValueError(".pks/local-paths.yaml 顶层必须是对象")
        else:
            local_paths = {}
    except Exception as exc:  # noqa: BLE001
        _status("blocked", "Instance 本机配置无法解析",
                f"{exc.__class__.__name__}: {exc}")
        return EXIT_BLOCKED

    gitignore = instance / ".gitignore"
    try:
        ignore_lines = {
            line.strip().replace("\\\\", "/")
            for line in gitignore.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        } if gitignore.is_file() else set()
    except OSError as exc:
        _status("blocked", "无法读取 Instance .gitignore", str(exc))
        return EXIT_BLOCKED
    if ".pks/local-paths.yaml" not in ignore_lines:
        _status("blocked", "Instance 未排除本机路径文件，拒绝写入绝对路径",
                "请先在 Instance .gitignore 中加入 .pks/local-paths.yaml，再重新执行绑定。")
        return EXIT_BLOCKED

    # 必须是独立 Git Root；不能把本机路径写进上层业务仓库。
    instance_git_root = git_root_of(instance)
    if instance_git_root is None or not same_path(Path(instance_git_root), instance):
        _status("blocked", "目标 Instance 没有独立 Git 边界",
                "请先确认该目录是独立 Project PKS Instance，不要在业务源码仓库内部绑定。")
        return EXIT_BLOCKED

    # .gitignore 不会停止跟踪已经纳入 Git 的文件；Git check-ignore 默认会排除已跟踪文件。
    ignore_check = subprocess.run(
        ["git", "-C", str(instance), "check-ignore", "-q", "--",
         ".pks/local-paths.yaml"],
        capture_output=True, shell=False, encoding="utf-8", errors="replace",
    )
    if ignore_check.returncode != 0:
        _status("blocked", "本机路径文件未被 Git 实际忽略或已处于跟踪状态",
                "拒绝写入绝对路径；请先确认 .gitignore 规则并解除该文件的 Git 跟踪。")
        return EXIT_BLOCKED

    saved_workspace = local_paths.get("workspace_root")
    if saved_workspace:
        saved_path = Path(os.path.expandvars(str(saved_workspace))).expanduser()
        if not saved_path.is_absolute():
            _status("blocked", "local-paths.yaml 的 workspace_root 不是绝对路径",
                    "本命令只绑定 Product Runtime，不会擅自修改 Workspace 定位。")
            return EXIT_BLOCKED
        workspace = saved_path.resolve()
        if args.workspace and not same_path(
            workspace, Path(os.path.expandvars(args.workspace)).expanduser().resolve()
        ):
            _status("blocked", "指定的 Workspace 与 Instance 已保存的路径不一致",
                    "本命令只绑定 Product Runtime；请先修复 Workspace 定位，避免覆盖本机路径事实。")
            return EXIT_BLOCKED
    else:
        try:
            if args.workspace:
                workspace = Path(os.path.expandvars(args.workspace)).expanduser().resolve()
            else:
                workspace = resolve_workspace_root(instance, config, local_paths)
        except (PathResolveError, OSError, ValueError) as exc:
            _status("blocked", "无法安全确定 Instance 对应的 Workspace",
                    f"{exc}；旧配置可通过 --workspace 显式提供 Workspace 路径。")
            return EXIT_BLOCKED

    if not workspace.is_dir():
        _status("blocked", "Workspace 目录不存在", str(workspace))
        return EXIT_BLOCKED
    product_root = PRODUCT_ROOT.resolve()
    product_errors = validate_product_root(product_root)
    if product_errors:
        _status("blocked", "当前目录不是完整的 PKS Product Runtime",
                "; ".join(product_errors))
        return EXIT_BLOCKED

    old_product_root = str(local_paths.get("product_root") or "").strip()
    out(ui.section("Product Runtime 绑定计划", stream=sys.stdout))
    out(f"  Project PKS Instance：{instance}")
    out(f"  Workspace            ：{workspace}")
    out(f"  当前 Product Runtime ：{old_product_root or '（尚未绑定）'}")
    out(f"  本次绑定目标         ：{product_root}")
    out("  变更范围             ：仅更新 .pks/local-paths.yaml 的 product_root")
    out("  保留                 ：Workspace 路径、项目配置、Profile、工作记录与知识")
    out("  不执行               ：复制产品源码、修改业务源码、覆盖其他 Instance 文件")

    if args.dry_run:
        _status("info", "dry-run", "仅展示绑定计划；未写入任何文件")
        return EXIT_OK
    interactive = stdin_is_tty()
    if interactive and not args.yes:
        if not ask_confirm("确认绑定当前 PKS Product Runtime？[y/N]："):
            out("已取消；未修改 Instance。")
            return EXIT_USAGE
    elif not interactive and not args.yes:
        _status("warning", "非交互模式必须显式提供 --yes；本次未写入")
        return EXIT_USAGE

    updated = dict(local_paths)
    updated.setdefault("schema_version", 1)
    updated["workspace_root"] = str(workspace)
    updated.setdefault("created_at", _today_iso())
    updated["product_root"] = str(product_root)
    errors = validate_against(updated, "local-paths.schema.json")
    if errors:
        _status("blocked", "更新后的 local-paths.yaml 未通过 Schema 校验",
                "; ".join(errors[:3]))
        return EXIT_BLOCKED

    try:
        write_yaml_transactional([(local_paths_path, updated)])
        from pks_paths import resolve_product_root
        resolved = resolve_product_root(instance)
    except Exception as exc:  # noqa: BLE001
        _status("failed", "Product Runtime 绑定失败",
                f"{exc.__class__.__name__}: {exc}")
        return EXIT_ERROR
    if not same_path(resolved, product_root):
        _status("failed", "绑定后的 Product Runtime 路径复核失败",
                f"{resolved} != {product_root}")
        return EXIT_ERROR
    _status("done", "Product Runtime 绑定完成", str(resolved))
    return EXIT_OK


# ---------------------------------------------------------------- doctor


# ---------------------------------------------------------------- 删除操作安全预检

def cmd_safety_delete_check(args) -> int:
    """只读评估删除目标；绝不执行删除。"""
    try:
        from pks_delete_guard import inspect_delete_plan
        result = inspect_delete_plan(
            instance_root=Path(args.instance),
            scope_raw=args.scope,
            target_raws=list(args.target or []),
            recursive=bool(args.recursive),
            product_root=PRODUCT_ROOT,
        )
    except Exception as exc:  # noqa: BLE001
        result = {
            "status": "blocked",
            "deletion_executed": False,
            "approval_required": True,
            "targets": [],
            "errors": [f"{exc.__class__.__name__}: {exc}"],
            "message": "删除预检无法完成；不要改用其他删除命令绕过检查。",
            "notice": "此命令只做只读预检，不会删除、移动或修改任何文件。",
        }

    if args.json:
        out(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        out(ui.section("删除操作安全预检", stream=sys.stdout))
        out(result.get("message", ""))
        for error in result.get("errors", []):
            _status("blocked", error)
        for item in result.get("targets", []):
            _status(
                "warning",
                f"{item['type']}：{item['path']}",
                f"{item['file_count']} 个文件，{item['directory_count']} 个目录，"
                f"{item['total_bytes']} 字节；Git 未提交状态 {item['git_change_count']} 项",
            )
        out(result.get("notice", ""))
        if result.get("status") == "approval_required":
            out("注意：预检通过不等于授权。必须先取得用户对这些精确路径的明确授权。")

    return EXIT_BLOCKED if result.get("status") == "blocked" else EXIT_OK



# ---------------------------------------------------------------- Agent 入口诊断（只读）
def cmd_agent_check(args) -> int:
    """只读检查 Workspace → Instance → 固定规则文件的 Agent 入口链。"""
    import json

    ensure_runtime_imports()
    import yaml
    workspace = Path(os.path.expandvars(str(args.workspace))).expanduser().resolve()
    checks: list[dict[str, str]] = []
    instance_path = ""

    def add(name: str, status: str, detail: str = "") -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    def finish() -> int:
        blocked = any(item["status"] == "blocked" for item in checks)
        report = {
            "status": "blocked" if blocked else "passed",
            "workspace": str(workspace),
            "instance": instance_path,
            "harness_runtime_status": "not_verifiable",
            "checks": checks,
            "note": (
                "本命令只读检查磁盘上的入口、指针、配置与规则文件；"
                "无法证明当前 Agent / Harness 已实际读取这些文件。"
            ),
        }
        if getattr(args, "json", False):
            out(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            out(ui.section("Agent 入口检查（只读）", stream=sys.stdout))
            out(f"  Workspace：{workspace}")
            out(f"  PKS 实例 ：{instance_path or '（无法定位）'}")
            out("")
            labels = {
                "passed": "[通过]",
                "warning": "[提示]",
                "blocked": "[阻断]",
                "not_configured": "[未配置]",
            }
            for item in checks:
                suffix = f" — {item['detail']}" if item["detail"] else ""
                out(f"  {labels.get(item['status'], '[信息]')} {item['name']}{suffix}")
            out("")
            out("  Harness 实际加载状态：未验证")
            out("  本检查不能证明当前 Agent / Harness 已读取上述文件。")
            out("  如结果通过，请在目标 Workspace 根目录重新打开 Agent，"
                "再用一个真实任务确认入口已被加载。")
            out("")
        return EXIT_BLOCKED if blocked else EXIT_OK

    if not workspace.is_dir():
        add("Workspace 目录", "blocked", "目录不存在或不可访问")
        return finish()
    add("Workspace 目录", "passed", str(workspace))

    pointer_path = workspace / ".pks-workspace.yaml"
    if pointer_path.is_symlink() or not pointer_path.is_file():
        add("Workspace 指针", "blocked",
            "缺少普通文件 .pks-workspace.yaml，或该文件是符号链接")
        return finish()
    try:
        pointer = yaml.safe_load(pointer_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        add("Workspace 指针", "blocked",
            f"YAML 无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    if not isinstance(pointer, dict):
        add("Workspace 指针", "blocked", "内容必须是 YAML Mapping")
        return finish()

    pointer_errors = validate_against(pointer, "workspace-pointer.schema.json")
    if pointer_errors:
        add("Workspace 指针 Schema", "blocked", "; ".join(pointer_errors[:3]))
        return finish()
    add("Workspace 指针 Schema", "passed")

    raw_instance = str(pointer.get("pks_instance_path") or "").strip()
    candidate = Path(os.path.expandvars(raw_instance)).expanduser()
    if not candidate.is_absolute():
        add("Instance 路径", "blocked", "指针路径不是当前平台可解析的绝对路径")
        return finish()
    instance = candidate.resolve()
    instance_path = str(instance)
    if not instance.is_dir():
        add("Instance 目录", "blocked", f"指针目标不存在或不可访问：{instance}")
        return finish()
    add("Instance 目录", "passed", instance_path)

    config_path = instance / ".pks" / "config.yaml"
    if config_path.is_symlink() or not config_path.is_file():
        add("Instance Config", "blocked", "缺少普通文件 .pks/config.yaml")
        return finish()
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        add("Instance Config", "blocked",
            f"YAML 无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    if not isinstance(config, dict):
        add("Instance Config", "blocked", "内容必须是 YAML Mapping")
        return finish()
    config_errors = validate_against(config, "config.schema.json")
    if config_errors:
        add("Instance Config Schema", "blocked", "; ".join(config_errors[:3]))
        return finish()
    add("Instance Config Schema", "passed")

    required_instance_files = (
        ("Instance AGENTS.md", Path("AGENTS.md")),
        ("CORE-RULES.md", Path("agent-system/CORE-RULES.md")),
        ("CONTEXT-POLICY.md", Path("agent-system/CONTEXT-POLICY.md")),
        ("TASK-ROUTING.md", Path("retrieval/TASK-ROUTING.md")),
    )
    for label, relative in required_instance_files:
        target = instance / relative
        if target.is_symlink() or not target.is_file():
            add(label, "blocked", f"缺少普通文件：{target}")
        else:
            add(label, "passed")

    instance_agent_path = instance / "AGENTS.md"
    if not instance_agent_path.is_file() or instance_agent_path.is_symlink():
        return finish()
    try:
        instance_agent_text = instance_agent_path.read_text(
            encoding="utf-8").replace("\\", "/").casefold()
    except Exception as exc:  # noqa: BLE001
        add("Instance AGENTS.md 可读性", "blocked",
            f"无法读取：{exc.__class__.__name__}: {exc}")
        return finish()
    required_refs = (
        "agent-system/core-rules.md",
        "agent-system/context-policy.md",
        "retrieval/task-routing.md",
    )
    missing_refs = [item for item in required_refs if item not in instance_agent_text]
    if missing_refs:
        add("Instance 固定规则引用", "blocked",
            "入口未引用：" + "、".join(missing_refs))
    else:
        add("Instance 固定规则引用", "passed")

    entry_mode = (config.get("workspace") or {}).get(
        "agent_entry_mode", "workspace-root")
    expects_workspace_entry = entry_mode == "workspace-root"
    workspace_agents = workspace / "AGENTS.md"
    workspace_agent_text = ""
    workspace_entry_linked = False
    if workspace_agents.is_symlink() or not workspace_agents.is_file():
        if expects_workspace_entry:
            add("Workspace AGENTS.md", "blocked",
                "当前入口模式要求 Workspace 根 AGENTS.md，但文件缺失或不是普通文件")
        else:
            add("Workspace AGENTS.md", "not_configured",
                f"当前入口模式为 {entry_mode}，不要求 Workspace 根 AGENTS.md")
    else:
        try:
            workspace_agent_text = workspace_agents.read_text(
                encoding="utf-8").replace("\\", "/")
        except Exception as exc:  # noqa: BLE001
            status = "blocked" if expects_workspace_entry else "warning"
            add("Workspace AGENTS.md", status,
                f"无法读取：{exc.__class__.__name__}: {exc}")

    if workspace_agent_text:
        linked = agent_entry_is_linked(workspace_agent_text)
        if linked:
            workspace_entry_linked = True
            add(
                "Workspace AGENTS.md → Instance 定位",
                "passed",
                "检测到明确的 Workspace 指针 → Instance AGENTS.md 定位链",
            )
        elif expects_workspace_entry:
            add(
                "Workspace AGENTS.md → Instance 定位",
                "blocked",
                "文件已保留，但未检测到可执行的完整定位链；仅提到目录名、指针文件名、注释或代码示例不算接入。请人工合并，不要覆盖原文件",
            )
        else:
            add(
                "Workspace AGENTS.md → Instance 定位",
                "warning",
                f"当前入口模式为 {entry_mode}；Workspace 文件未包含有效定位链，已保留且不作为入口",
            )

    claude_path = workspace / "CLAUDE.md"
    if claude_path.is_symlink():
        add("Workspace CLAUDE.md", "warning", "是符号链接，未跟随读取")
    elif not claude_path.exists():
        add("Workspace CLAUDE.md", "not_configured",
            "可选；仅在使用 Claude Code 时需要 Workspace 级入口")
    elif not claude_path.is_file():
        add("Workspace CLAUDE.md", "warning", "不是普通文件，未能验证")
    else:
        try:
            claude_text = claude_path.read_text(
                encoding="utf-8").replace("\\", "/").casefold()
            claude_linked = (
                (claude_entry_delegates_to_agents(claude_text) and workspace_entry_linked)
                or agent_entry_is_linked(claude_text)
            )
            add("Workspace CLAUDE.md",
                "passed" if claude_linked else "warning",
                "已引用 AGENTS.md / Instance" if claude_linked
                else "未检测到有效的 PKS Workspace 入口引用；Claude Code 可能无法进入 PKS")
        except Exception as exc:  # noqa: BLE001
            add("Workspace CLAUDE.md", "warning",
                f"无法读取：{exc.__class__.__name__}: {exc}")

    pointer_entry_status = pointer.get("agent_entry_status")
    if (pointer_entry_status in ("created", "already_linked")
            and expects_workspace_entry and not workspace_entry_linked):
        add(
            "指针记录的入口状态",
            "blocked",
            "指针声称 Agent 入口已接入，但 Workspace AGENTS.md 未形成有效定位链",
        )
    elif pointer_entry_status == "pending":
        add("指针记录的入口状态", "warning",
            "Workspace 指针仍处于 pending；请确认初始化是否完整结束")
    elif pointer_entry_status == "needs_manual_merge":
        if expects_workspace_entry:
            add("指针记录的入口状态", "warning",
                "Workspace 入口需要人工合并；请结合上面的文件检查结果确认")
        else:
            add("指针记录的入口状态", "not_configured",
                f"当前入口模式为 {entry_mode}，不依赖 Workspace 根入口")
    elif pointer_entry_status == "manual":
        add("指针记录的入口状态", "not_configured",
            "用户已选择不接入 Workspace 级 Agent 入口")
    return finish()


# ---------------------------------------------------------------- Runtime 工具注册与统一执行入口
# 兼容 workflow 命令只保留原有 Tool ID；脚本映射由静态 Runtime 注册表派生。
WORKFLOW_SCRIPT_MAP = {
    tool_id: tool.entry_point.removeprefix("scripts/")
    for tool_id, tool in TOOL_BY_ID.items()
}


def cmd_runtime_list(args) -> int:
    """列出静态允许列表；不扫描目录、不加载或执行脚本。"""
    items = list_tools()
    if getattr(args, "json", False):
        out(json.dumps({"tools": items}, ensure_ascii=False, sort_keys=True))
        return EXIT_OK
    out("PKS Runtime 可用工具")
    out("────────────────────────────────────────────────────────────")
    for item in items:
        out(f"{item['tool_id']:<10} {item['label']} — {item['description']}")
        out(f"           入口：{item['entry_point']}；范围：{item['scope']}")
        out(f"           副作用：{item['side_effects']}")
    out(f"共 {len(items)} 个受控工具。")
    return EXIT_OK


def cmd_runtime_check(args) -> int:
    """只读检查 Runtime 注册表和固定脚本入口。"""
    report = check_runtime(PRODUCT_ROOT)
    if getattr(args, "json", False):
        out(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        out(format_check_report(report))
    return EXIT_OK if report["status"] == "passed" else EXIT_BLOCKED


def cmd_runtime_describe(args) -> int:
    """从底层 CLI 帮助读取工具能力与参数契约。"""
    try:
        report = describe_tool(
            PRODUCT_ROOT,
            args.runtime_tool,
            getattr(args, "subcommand", None),
        )
    except KeyError as exc:
        raise SystemExitWithCode(EXIT_USAGE, "未知 Runtime 工具") from exc
    except ValueError as exc:
        raise SystemExitWithCode(EXIT_USAGE, str(exc)) from exc
    except RuntimeExecutionError as exc:
        raise SystemExitWithCode(EXIT_ERROR, str(exc)) from exc

    if getattr(args, "json", False):
        out(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        tool = report["tool"]
        out(f"{tool['label']}（{tool['tool_id']}）")
        out(f"用途：{tool['description']}")
        out(f"作用范围：{tool['scope']}")
        out(f"副作用：{tool['side_effects']}")
        out(f"前置检查：{tool['preflight']}")
        out(f"授权约束：{tool['confirmation']}")
        out("参数契约来源：底层 argparse --help（唯一事实来源）")
        out(report["parameter_contract"]["help_text"] or report.get("detail", "未能获取帮助信息"))
    return int(report["exit_code"])


def cmd_runtime_run(args) -> int:
    """执行静态注册表中的工具，不接受任意脚本路径。"""
    try:
        return execute_tool(
            args.runtime_tool,
            getattr(args, "runtime_args", []) or [],
            PRODUCT_ROOT,
            json_output=bool(getattr(args, "json", False)),
        )
    except KeyError as exc:
        raise SystemExitWithCode(
            EXIT_USAGE,
            "未知 Runtime 工具；请运行 python pks.py runtime list 查看允许列表",
        ) from exc
    except RuntimeExecutionError as exc:
        raise SystemExitWithCode(EXIT_ERROR, str(exc)) from exc


def cmd_workflow(args) -> int:
    """兼容入口：与 runtime run 共用同一静态注册表和执行器。"""
    try:
        return execute_tool(
            args.workflow_tool,
            getattr(args, "workflow_args", []) or [],
            PRODUCT_ROOT,
        )
    except KeyError as exc:
        raise SystemExitWithCode(
            EXIT_USAGE, "未知工作流入口；请运行 python pks.py workflow --help"
        ) from exc
    except RuntimeExecutionError as exc:
        raise SystemExitWithCode(EXIT_ERROR, str(exc)) from exc



def cmd_doctor(args) -> int:
    out(ui.section("PKS doctor：本机与产品检查", stream=sys.stdout))
    failures = 0

    def row(label: str, ok: bool, detail: str = ""):
        nonlocal failures
        out(ui.format_status("passed" if ok else "failed", label, sys.stdout)
            + (f" — {detail}" if detail else ""))
        if not ok:
            failures += 1

    ok_py = sys.version_info >= (3, 11)
    row("Python 3.11+", ok_py, sys.version.split()[0])
    try:
        r = subprocess.run(["git", "--version"], capture_output=True, shell=False,
                           encoding="utf-8", errors="replace", timeout=30)
        row("git 可用", r.returncode == 0, (r.stdout or "").strip() or "git 未找到")
    except Exception as e:  # noqa: BLE001
        row("git 可用", False, f"{e.__class__.__name__}: {e}")
    deps = dep_status()
    for name, module in RUNTIME_DEPS:
        row(f"Python 包 {name}", deps[name],
            "可导入" if deps[name] else "缺失；可运行 python -m pip install -r requirements.txt")
    missing_files = check_product_files()
    row("产品 Manifest 与必要文件", not missing_files,
        "全部存在" if not missing_files else "缺失: " + ", ".join(missing_files))
    vpy = venv_python()
    out(ui.format_status("info", "产品本地 .venv："
                         + ('存在（' + str(vpy) + '）' if vpy
                            else '不存在（首次 init 缺依赖时自动创建）'), sys.stdout))
    pg = product_git_root()
    out(ui.format_status("info", f"产品 Git Root：{pg or '（未检测到 .git）'}", sys.stdout))

    out("")
    out("SUMMARY: " + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return EXIT_OK if failures == 0 else EXIT_ERROR


# ---------------------------------------------------------------- repo 生命周期管理（PKS-REPOSITORY-LIFECYCLE-001）

def _today_iso() -> str:
    return datetime.date.today().isoformat()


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
        from feature_workflow import feature_dirs, load_feature, load_tasks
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
        from bug_workflow import bug_files, load_bug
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
        from feature_workflow import feature_dirs, load_feature, load_tasks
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
        from bug_workflow import bug_files, load_bug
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
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "validate_instance.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        _status("passed", "实例配置校验", "validate_instance.py 通过")
        return 0
    detail = sanitize_git_output((proc.stdout or "") + (proc.stderr or "")).strip()
    _status("failed", "实例配置校验未通过", detail[-300:] if detail else f"退出码 {proc.returncode}")
    return proc.returncode or 1


def _run_b1_for_lifecycle(inst: Path) -> int:
    """调用 B1 对当前 Config 中 Active/Pending 仓库重新发现并核验（只读源码）。"""
    proc = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "scripts" / "b1_profile.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if proc.stdout:
        for line in proc.stdout.rstrip().splitlines():
            out(line)
    if proc.returncode != 0 and proc.stderr:
        err(sanitize_git_output(proc.stderr.strip()))
    return proc.returncode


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

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pks.py",
        description="PKS 简化项目接入与自动初始化 CLI（普通开发者入口）",
        epilog="示例：python pks.py init   /   python pks.py doctor",
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser(
        "init", help="交互式初始化：验证 Git URL → Clone → 创建 Project PKS Instance → 生成最小 Profile → 校验",
        description="简化项目接入：交互模式先选择代码来源和仓库结构，再填写必要信息；"
                    "非交互模式通过参数明确提供配置。PKS 自动完成 Clone、"
                    "Project PKS Instance 创建（B0）、最小 Project Profile（B1）和最终校验。",
    )
    p_init.add_argument("--workspace", metavar="PATH", help="Workspace 根目录（默认：启动 init 时的当前终端工作目录）")
    p_init.add_argument("--instance-path", metavar="PATH",
                        help="Project PKS Instance 独立目录（默认 <Workspace>/project-pks；"
                             "可位于 Workspace 外部或不同盘符）")
    p_init.add_argument("--backend", metavar="URL", help="后端 Git URL")
    p_init.add_argument("--backend-branch", metavar="BRANCH",
                        help="后端仓库目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--frontend", metavar="URL", help="前端 Git URL")
    p_init.add_argument("--frontend-branch", metavar="BRANCH",
                        help="前端仓库目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--app", metavar="URL", help="单仓库 / Monorepo Git URL（前后端都为空时必填其一）")
    p_init.add_argument("--app-branch", metavar="BRANCH",
                        help="单仓库 / Monorepo 目标代码分支（默认：远端默认分支）")
    p_init.add_argument("--repo", metavar="ID=URL", action="append", default=[],
                        help="附加仓库（可多次，如 --repo docs=https://host/org/docs.git）")
    p_init.add_argument("--local-repo", metavar="ID=PATH", action="append", default=[],
                        help="已有本地 Git 仓库（可多次，如 --local-repo backend=D:\\Projects\\App\\backend）；"
                             "与远端 URL 参数互斥，不 Clone、不移动源码")
    p_init.add_argument("--repo-branch", metavar="ID=BRANCH", action="append", default=[],
                        help="附加仓库目标代码分支（可多次，如 --repo-branch docs=develop）")
    p_init.add_argument("--verbose", action="store_true",
                        help="详细模式：展示每项校验详情、子脚本原始技术输出与完整错误信息")
    p_init.add_argument("--project-name", help="项目展示名称（可选，默认从 Workspace / 仓库名推导）")
    p_init.add_argument("--project-id", metavar="SLUG",
                        help="稳定 Project ID（可选，自动生成；纯中文名会用稳定哈希后备并提示）")
    p_init.add_argument("--dry-run", action="store_true",
                        help="只做本地输入与路径计划检查；不访问网络、不创建 .venv、不安装依赖、不写入任何文件")
    p_init.add_argument("--non-interactive", action="store_true",
                        help="非交互模式（IDE / Agent / 自动化）：不询问输入；必须提供 --workspace、仓库来源和 --yes")
    p_init.add_argument("--yes", action="store_true",
                        help="显式授权计划执行（非交互模式必需；交互模式用于跳过确认提问）")
    p_init.add_argument("--resume", action="store_true",
                        help="从 <workspace>/.pks-init/state.json 恢复未完成的初始化")
    p_init.add_argument("--reconfigure", action="store_true",
                        help="对已初始化 Workspace 修改配置：展示差异计划并重新确认"
                             "（首版仅自动应用新增仓库；路径移动仅展示人工计划）")
    p_init.set_defaults(func=cmd_init)

    p_doc = sub.add_parser(
        "doctor", help="检查 Python / Git / PyYAML / jsonschema 与产品必要文件（只读，不安装）",
        description="诊断本机环境与产品仓库完整性；不更改任何用户环境。")
    p_doc.set_defaults(func=cmd_doctor)

    p_agent = sub.add_parser(
        "agent", help="Agent 入口诊断（只读检查 Workspace 指针与 Instance 规则文件）"
    )
    agent_sub = p_agent.add_subparsers(dest="agent_command")
    p_agent_check = agent_sub.add_parser(
        "check", help="检查 Workspace → Instance → 固定规则文件的入口链；不修改文件"
    )
    p_agent_check.add_argument("--workspace", required=True, metavar="PATH",
                               help="已初始化项目的 Workspace 根目录")
    p_agent_check.add_argument("--json", action="store_true",
                               help="输出机器可读 JSON；Harness 实际加载状态始终标记为未验证")
    p_agent_check.set_defaults(func=cmd_agent_check)

    p_workflow = sub.add_parser(
        "workflow", help="统一调用 BUG / Feature / Route / Knowledge / Check 脚本"
    )
    p_workflow.add_argument(
        "workflow_tool", choices=sorted(WORKFLOW_SCRIPT_MAP),
        help="bug / feature / route / knowledge / check"
    )
    p_workflow.add_argument(
        "workflow_args", nargs=argparse.REMAINDER,
        help="传递给对应底层脚本的原始参数；参数说明使用 workflow <工具> --help"
    )
    p_workflow.set_defaults(func=cmd_workflow)

    p_safety = sub.add_parser(
        "safety", help="文件删除安全检查（只读预检，不执行删除）"
    )
    safety_sub = p_safety.add_subparsers(dest="safety_command")
    p_delete_check = safety_sub.add_parser(
        "delete-check", help="检查删除路径、任务范围、关键文件、递归内容与 Git 状态"
    )
    p_delete_check.add_argument("--instance", required=True, metavar="PATH",
                                help="Project PKS Instance 绝对路径")
    p_delete_check.add_argument("--scope", required=True, metavar="PATH",
                                help="本次任务允许操作的具体目录，必须位于 Active Source Repository")
    p_delete_check.add_argument("--target", required=True, action="append", metavar="PATH",
                                help="精确删除目标绝对路径；可重复，不接受通配符")
    p_delete_check.add_argument("--recursive", action="store_true",
                                help="明确表示目标包含目录递归删除；仍需用户授权")
    p_delete_check.add_argument("--json", action="store_true",
                                help="输出机器可读 JSON；命令仍然只读")
    p_delete_check.set_defaults(func=cmd_safety_delete_check)

    p_instance = sub.add_parser(
        "instance", help="Project PKS Instance 管理（upgrade）"
    )
    instance_sub = p_instance.add_subparsers(dest="instance_command")
    p_upgrade = instance_sub.add_parser(
        "upgrade", help="受控升级 Instance 中的 PKS 受管文件（默认只读预检）"
    )
    p_upgrade.add_argument("--instance", required=True, metavar="PATH",
                           help="Project PKS Instance 绝对或相对路径")
    p_upgrade.add_argument("--yes", action="store_true",
                           help="确认执行升级；不提供时只预览，不写入")
    p_upgrade.add_argument("--accept-managed", action="append", default=[], metavar="PATH",
                           help="逐文件明确接受覆盖本地修改或缺少历史基线的受管文件；可重复")
    p_upgrade.add_argument("--show-diff", action="store_true",
                           help="显示全部受影响受管文件的差异")
    p_upgrade.add_argument("--diff-file", metavar="PATH",
                           help="只显示指定受管文件的差异")
    p_upgrade.add_argument("--details", action="store_true",
                           help="显示完整文件处理清单")
    p_upgrade.set_defaults(func=cmd_instance_upgrade)

    p_runtime = sub.add_parser(
        "runtime", help="受控 Runtime 工具发现、检查、执行与本机绑定"
    )
    runtime_sub = p_runtime.add_subparsers(dest="runtime_command")

    p_runtime_list = runtime_sub.add_parser(
        "list", help="列出静态注册的 Runtime 工具（不扫描或执行脚本）"
    )
    p_runtime_list.add_argument("--json", action="store_true",
                                help="输出机器可读工具目录")
    p_runtime_list.set_defaults(func=cmd_runtime_list)

    p_runtime_check = runtime_sub.add_parser(
        "check", help="只读检查 Runtime 注册表和固定脚本入口"
    )
    p_runtime_check.add_argument("--json", action="store_true",
                                 help="输出机器可读检查结果")
    p_runtime_check.set_defaults(func=cmd_runtime_check)

    p_runtime_describe = runtime_sub.add_parser(
        "describe", help="查询工具能力与底层 CLI 参数契约（不执行工作流）"
    )
    p_runtime_describe.add_argument(
        "runtime_tool", choices=sorted(TOOL_BY_ID), help="静态注册的 Tool ID"
    )
    p_runtime_describe.add_argument(
        "subcommand", nargs="?", help="仅 bug / feature 支持子命令级帮助查询"
    )
    p_runtime_describe.add_argument(
        "--json", action="store_true", help="输出机器可读能力与参数契约"
    )
    p_runtime_describe.set_defaults(func=cmd_runtime_describe)

    p_runtime_run = runtime_sub.add_parser(
        "run", help="执行静态允许列表中的工具；底层参数原样转发"
    )
    p_runtime_run.add_argument("--json", action="store_true",
                               help="以 JSON 包装本次执行结果（需放在 Tool ID 前）")
    p_runtime_run.add_argument(
        "runtime_tool", choices=sorted(TOOL_BY_ID),
        help="工具 ID：bug / check / feature / knowledge / route",
    )
    p_runtime_run.add_argument(
        "runtime_args", nargs=argparse.REMAINDER,
        help="原样传递给底层脚本的参数",
    )
    p_runtime_run.set_defaults(func=cmd_runtime_run)

    p_bind = runtime_sub.add_parser(
        "bind", help="绑定当前产品源码库；只更新 Instance 本机 product_root 定位"
    )
    p_bind.add_argument("--instance", required=True, metavar="PATH",
                        help="Project PKS Instance 绝对或相对路径")
    p_bind.add_argument("--workspace", metavar="PATH",
                        help="仅在旧 Instance 缺少 workspace_root 且无法从旧配置推导时提供")
    p_bind.add_argument("--dry-run", action="store_true",
                        help="只展示绑定计划，不写入")
    p_bind.add_argument("--yes", action="store_true",
                        help="显式授权写入；非交互环境必需")
    p_bind.set_defaults(func=cmd_runtime_bind)

    p_repo = sub.add_parser(
        "repo", help="Repository 生命周期管理（list / inspect / remove / move / restore / reconcile）",
        description="以稳定 repository_id 管理 Repository 与当前 Project PKS Instance 的关联生命周期；"
                    "Remove 只解除关联，不删除源码目录或 Git 数据。")
    p_repo.set_defaults(func=cmd_repo)
    rsub = p_repo.add_subparsers(dest="repo_command")

    p = rsub.add_parser("list", help="只读列出 Active / Pending Revalidation / Retired Repository")
    p.add_argument("--workspace", required=True)

    p = rsub.add_parser("inspect", help="只读查看单个 Repository 的路径、Git、Profile 事实与历史引用")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)

    p = rsub.add_parser("remove", help="解除 Repository 与当前实例的关联（Retired）；不删除源码或 Git")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--reason", default="", help="移除原因（非交互执行必填）")
    p.add_argument("--dry-run", action="store_true", help="仅展示影响分析与变更计划，不写入")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--allow-empty-project", action="store_true",
                   help="显式允许移除最后一个 Active Repository（空项目）")
    p.add_argument("--confirm-unclassified-work", action="store_true",
                   help="显式确认已知晓未归属活动 Feature/BUG（归属无法确定）后继续 Remove")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需，值必须等于 --id）")

    p = rsub.add_parser("move", help="更新 Repository 路径映射（Move / Rebind），保持 Repository ID 不变")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--path", required=True, help="新的相对路径（可移植，不移动源码目录本身）")
    p.add_argument("--base", choices=["workspace", "instance"], default="workspace")
    p.add_argument("--dry-run", action="store_true", help="仅展示计划，不写入、不执行 B1")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需）")
    p.add_argument("--confirm-same-repo", "--confirm-same-repository",
                   dest="confirm_same_repo", action="store_true",
                   help="旧路径不可访问或无法比对 Remote 时，显式确认仍为同一 Repository")

    p = rsub.add_parser("restore", help="恢复已 Retired 的 Repository（保持原 ID，经 B1 重新核验后恢复 Active）")
    p.add_argument("--workspace", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--path", required=True, help="恢复后的相对路径")
    p.add_argument("--base", choices=["workspace", "instance"], default="workspace")
    p.add_argument("--reason", default="", help="可选：恢复说明")
    p.add_argument("--dry-run", action="store_true", help="仅展示计划，不写入、不执行 B1")
    p.add_argument("--yes", action="store_true", help="显式授权执行（非交互必需）")
    p.add_argument("--confirm-id", "--confirm-repository-id", dest="confirm_id", default=None,
                   help="Repository ID 精确确认（非交互必需，确认原 Repository 身份）")
    p.add_argument("--confirm-same-repo", "--confirm-same-repository",
                   dest="confirm_same_repo", action="store_true",
                   help="显式确认目标为原 Repository（身份无法自动比对时）")

    p = rsub.add_parser("reconcile", help="只读检查 Config/Profile 生命周期、路径、Git Root 与历史引用一致性")
    p.add_argument("--workspace", required=True)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        return args.func(args)
    except SystemExitWithCode as e:
        err(e.message)
        return e.code
    except KeyboardInterrupt:
        err("\n[取消] 用户中断；本次未产生新的写入（已确认执行的步骤保留运行状态）。")
        return EXIT_ERROR
    except FileNotFoundError as e:
        # 外部程序或文件缺失；区分 git 与其他，避免一律解释为 Git 缺失。
        missing = getattr(e, "filename", None) or ""
        if missing and os.path.basename(str(missing)).lower() in ("git", "git.exe"):
            err("[失败] 初始化失败：未检测到 Git 命令。")
            err("当前操作需要调用 Git，但系统无法找到 git 可执行程序。")
            err("请检查：1. 是否已安装 Git for Windows；2. Git 是否加入 PATH；"
                "3. 重新打开终端后重试。可执行 git --version 确认。")
        else:
            err(f"[失败] 初始化失败：找不到需要的文件或程序。")
            err(f"       缺失目标：{missing or '未知（见 verbose 详情）'}")
            err("       请检查相关程序是否已安装、路径是否正确；"
                "若为初始化中断，可用 --resume 恢复。")
        err("       如需完整异常信息，请加 --verbose 重新执行。")
        if getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001
        err(f"[失败] 发生未预期错误：{e.__class__.__name__}: {e}")
        err("       恢复建议：检查输入与运行状态；必要时使用 --verbose 查看完整异常信息。")
        if getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())

