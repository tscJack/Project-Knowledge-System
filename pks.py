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

本文件是编排层：复用 tools/bootstrap/b0_install.py（B0）、tools/bootstrap/b1_profile.py（B1）、
tools/bootstrap/validate_instance.py、tools/quality/pks_check.py，不复制其核心业务逻辑。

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
import re
import shutil
import subprocess
import sys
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
    "tools/bootstrap/b0_install.py",
    "tools/bootstrap/b1_profile.py",
    "tools/bootstrap/validate_instance.py",
    "tools/quality/pks_check.py",
    "pks_core/pks_bootstrap_common.py",
    "pks_core/agent_entry.py",
    "pks_core/pks_cli_parser.py",
    "pks_core/pks_workflow_common.py",
    "pks_core/pks_runtime.py",
    "pks_core/pks_delete_guard.py",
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
# B09 增量修正：URL 语法解析/校验/脱敏/错误分类委托给独立模块 pks_core/git_url.py
# （支持 http / https / ssh:// / SSH SCP、内网 IP 与域名、自定义端口、多级 Group、
# 反向代理子路径、URL 编码路径、SSH Host Alias、IPv6 标准形式、.git 可选）。
# 本文件仅保留兼容包装与编排层专用逻辑。

sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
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
import pks_init_display as _pks_init_display  # noqa: E402
import pks_init_precheck as _pks_init_precheck  # noqa: E402
import pks_reconfigure as _pks_reconfigure  # noqa: E402
import pks_init_attach as _pks_init_attach  # noqa: E402
import pks_init_staging as _pks_init_staging  # noqa: E402
import pks_init_clone as _pks_init_clone  # noqa: E402
import pks_init_wizard as _pks_init_wizard
import pks_init_execution as _pks_init_execution  # noqa: E402
import pks_init_orchestrator as _pks_init_orchestrator  # noqa: E402
import pks_init_finalize as _pks_init_finalize  # noqa: E402
import pks_init_plan as _pks_init_plan  # noqa: E402
import pks_init_state as _pks_init_state  # noqa: E402
import pks_init_command as _pks_init_command  # noqa: E402
from pks_runtime import (  # noqa: E402
    TOOL_BY_ID, RuntimeExecutionError, check_runtime, describe_tool, execute_tool,
    format_check_report, list_tools, run_bind_command,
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
    return _pks_init_state.run_state_dir(workspace, globals())


def state_file(workspace: Path) -> Path:
    return _pks_init_state.run_state_file(workspace, globals())


def load_state(workspace: Path) -> Optional[dict]:
    return _pks_init_state.run_load_state(workspace, globals())


def save_state(workspace: Path, state: dict) -> None:
    return _pks_init_state.run_save_state(workspace, state, globals())


# 标记兼容分发入口；state module 内部不会把该包装重新绑定为持久化 Hook。
save_state.__pks_init_state_compat__ = True


def transition(workspace: Path, state: dict, phase: str,
               note: str = "") -> None:
    return _pks_init_state.run_transition(
        workspace, state, phase, note, globals()
    )


def set_repo_status(workspace: Path, state: dict, rid: str, status: str,
                    **fields) -> None:
    return _pks_init_state.run_set_repo_status(
        workspace, state, rid, status, fields, globals()
    )


def new_state(plan: InitPlan, entry_status: str) -> dict:
    return _pks_init_state.run_new_state(plan, entry_status, globals())

# ---------------------------------------------------------------- 初始化前路径安全预检（只读）

def is_within(child: Path, parent: Path) -> bool:
    return _pks_init_precheck._is_within(child, parent)


def same_path(a: Path, b: Path) -> bool:
    return _pks_init_precheck._same_path(a, b)


def precheck_paths(plan: InitPlan) -> list[str]:
    return _pks_init_precheck.run_precheck_paths(plan, globals())


def workspace_quick_check(
    ws: Path, *, require_parent: bool = False, allow_existing_contents: bool = False
) -> list[str]:
    return _pks_init_precheck.run_workspace_quick_check(
        ws, globals(), require_parent=require_parent,
        allow_existing_contents=allow_existing_contents,
    )


def interactive_instance_path(raw: str, workspace: Path, *, local_mode: bool) -> Path:
    return _pks_init_precheck.run_interactive_instance_path(
        raw, workspace, local_mode=local_mode
    )


def instance_quick_check(ws: Path, inst: Path) -> list[str]:
    return _pks_init_precheck.run_instance_quick_check(ws, inst, globals())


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
            from tools.bootstrap.b0_install import check_partial_instance  # 延迟导入
            partial, conflicts, _missing = check_partial_instance(inst)
            if not partial or conflicts:
                errors.append(
                    f"实例目录已存在但不含 PKS 结构或模板有冲突（不自动接管）：{inst}"
                    + ("；冲突：" + ", ".join(conflicts) if conflicts else ""))
            else:
                _status("info", f"检测到已创建但尚未完成配置的 PKS 实例（模板无冲突）：{inst}")
    return errors


# ---------------------------------------------------------------- Agent 入口决策（只读）

def decide_agent_entry(workspace: Path) -> tuple[str, str]:
    return _pks_init_precheck.run_decide_agent_entry(workspace, globals())


def claude_entry_outlook(workspace: Path, entry_status: str) -> str:
    return _pks_init_display.claude_entry_outlook(workspace, entry_status)


REPO_ROLE_LABELS = _pks_init_display.REPO_ROLE_LABELS


def repo_display_label(rid: str) -> str:
    return _pks_init_display.repo_display_label(rid)


def entry_status_label(entry_status: str) -> str:
    return _pks_init_display.entry_status_label(entry_status)


def render_plan(plan: InitPlan, entry: str, entry_status: str,
                deps_missing: list[str], resume: bool) -> str:
    return _pks_init_display.run_render_plan(
        plan, entry, entry_status, deps_missing, resume, globals()
    )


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

# ---------------------------------------------------------------- 初始化 Git 远端验证与 Clone 执行（独立模块）
def git_ls_remote(url: str) -> tuple[int, str, str, bool]:
    """兼容入口：验证 Git 远端可达性并返回脱敏诊断。"""
    return _pks_init_clone.run_git_ls_remote(url, globals())


def classify_git_failure(stderr: str, rc: int) -> tuple[str, str]:
    """兼容入口：分类 Git 访问失败。"""
    return _pks_init_clone.run_classify_git_failure(stderr, rc, globals())


def parse_remote_heads(stdout: str) -> set[str]:
    """兼容入口：解析远端分支列表。"""
    return _pks_init_clone.run_parse_remote_heads(stdout, globals())


def validate_branch_name(branch: str) -> tuple[bool, str]:
    """兼容入口：校验 Git 分支名称。"""
    return _pks_init_clone.run_validate_branch_name(branch, globals())


def git_current_branch(repo: Path) -> Optional[str]:
    """兼容入口：读取仓库实际检出分支。"""
    return _pks_init_clone.run_git_current_branch(repo, globals())


def git_clone(
    url: str,
    target: Path,
    branch: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
) -> tuple[int, str]:
    """兼容入口：执行流式 Git Clone，保留既有返回契约。"""
    return _pks_init_clone.run_git_clone(
        url, target, branch, progress_callback, globals()
    )


class CloneProgressReporter(_pks_init_clone.CloneProgressReporter):
    """兼容类：实例化时绑定当前 CLI 的实时终端展示上下文。"""

    def __init__(self, repository_id: str):
        _pks_init_clone._bind_context(globals())
        super().__init__(repository_id)


def clone_progress_callback(repository_id: str) -> CloneProgressReporter:
    """创建根据终端能力选择展示策略的 Clone 进度回调。"""
    return CloneProgressReporter(repository_id)


def staging_root_for(workspace: Path, run_id: str) -> Path:
    """兼容入口：返回当前 run 的 staging 根目录。"""
    return _pks_init_staging.run_staging_root_for(workspace, run_id, globals())
def git_remote_url(repo: Path) -> Optional[str]:
    """兼容入口：读取 staging / 仓库 origin URL。"""
    return _pks_init_staging.run_git_remote_url(repo, globals())
def has_gitmodules(repo: Path) -> bool:
    """兼容入口：检查仓库是否含 .gitmodules。"""
    return _pks_init_staging.run_has_gitmodules(repo, globals())
def normalize_remote_for_compare(url: str) -> str:
    """兼容入口：规范化 Git 远端地址（仅用于比较）。"""
    return _pks_init_staging.run_normalize_remote_for_compare(url, globals())
def git_head(repo: Path) -> Optional[str]:
    """兼容入口：读取仓库 HEAD。"""
    return _pks_init_staging.run_git_head(repo, globals())
def git_tracked_count(repo: Path) -> int:
    """兼容入口：读取 Git tracked 文件数量。"""
    return _pks_init_staging.run_git_tracked_count(repo, globals())
def git_operation_in_progress(repo: Path) -> list[str]:
    """兼容入口：读取未完成 Git 操作标记。"""
    return _pks_init_staging.run_git_operation_in_progress(repo, globals())
def probe_staging(rstate: dict, planned_remote: str, final: Path,
                  empty_ok: bool = False) -> dict:
    """兼容入口：探测 staging 的真实 Git 完整性与放置状态。"""
    return _pks_init_staging.run_probe_staging(
        rstate, planned_remote, final, empty_ok, globals()
    )
def place_staging(plan: InitPlan, rstate: dict, spec: RepositorySpec,
                  workspace: Path) -> tuple[bool, str]:
    """兼容入口：安全放置 staging 并核对最终仓库。"""
    return _pks_init_staging.run_place_staging(
        plan, rstate, spec, workspace, globals()
    )
def b0_placement_gate(plan: InitPlan, state: dict) -> list[str]:
    """兼容入口：执行 B0 前仓库放置硬门禁。"""
    return _pks_init_staging.run_b0_placement_gate(plan, state, globals())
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
    return _pks_init_execution.run_print_subprocess_output(
        text, verbose, stream_name, label, globals()
    )


_print_subprocess_output.__pks_init_execution_compat__ = True


def run_b0(plan: InitPlan, entry: str, verbose: bool = False) -> tuple[int, str]:
    return _pks_init_execution.run_b0(plan, entry, verbose, globals())


def _print_b1_compact_summary(output_text: str) -> None:
    return _pks_init_execution.run_print_b1_compact_summary(
        output_text, globals()
    )


_print_b1_compact_summary.__pks_init_execution_compat__ = True


def run_b1(plan: InitPlan, project_name: Optional[str],
           verbose: bool = False) -> int:
    return _pks_init_execution.run_b1(
        plan, project_name, verbose, globals()
    )


def final_verification(plan: InitPlan,
                       entry_status: str = "will_create",
                       details: Optional[list[str]] = None
                       ) -> tuple[bool, list[tuple[str, str, str]], str]:
    return _pks_init_execution.run_final_verification(
        plan, entry_status, details, globals()
    )


def parse_check_summary(summary: str) -> dict:
    return _pks_init_execution.run_parse_check_summary(summary, globals())


# ---------------------------------------------------------------- 执行管线

def update_phase(workspace: Path, state: dict, phase: str) -> None:
    transition(workspace, state, phase)


def repo_state(state: dict, rid: str) -> dict:
    return next(r for r in state["repositories"] if r["id"] == rid)


def print_failure_summary(state: dict, *, stage: str, repo: str = "",
                          command: str = "", reason: str = "",
                          suggestion: str = "", raw: str = "",
                          verbose: bool = False) -> None:
    return _pks_init_execution.run_print_failure_summary(
        state, stage=stage, repo=repo, command=command, reason=reason,
        suggestion=suggestion, raw=raw, verbose=verbose, context=globals()
    )


def execute_plan(plan: InitPlan, entry: str, state: dict,
                 project_name: Optional[str], verbose: bool = False) -> int:
    return _pks_init_orchestrator.run_execute_plan(
        plan, entry, state, project_name, verbose, globals()
    )

def entry_state_label(status: Optional[str]) -> str:
    return _pks_init_display.entry_state_label(status)


def claude_state_label(status: Optional[str]) -> str:
    return _pks_init_display.claude_state_label(status)


def initialization_status_label(
    overall_status: str,
    *,
    success: bool,
    agent_entry_status: str,
) -> str:
    return _pks_init_display.initialization_status_label(
        overall_status,
        success=success,
        agent_entry_status=agent_entry_status,
    )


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
    _pks_init_display.run_render_initialization_result(
        plan,
        entry,
        globals(),
        source_mode=source_mode,
        overall_status=overall_status,
        repositories=repositories,
        stage_results=stage_results,
        counts=counts,
        validation_ok=validation_ok,
        check_ok=check_ok,
        source_integrity_ok=source_integrity_ok,
        source_integrity_detail=source_integrity_detail,
        agent_entry_status=agent_entry_status,
        claude_entry_status=claude_entry_status,
        check_summary=check_summary,
        success=success,
    )


def finalize_agent_entry(plan: InitPlan, state: dict, verbose: bool = False) -> None:
    return _pks_init_finalize.run_finalize_agent_entry(
        plan, state, verbose, globals()
    )


def update_workspace_pointer(workspace: Path, project_id: Optional[str] = None,
                             agent_entry_status: Optional[str] = None) -> None:
    return _pks_init_finalize.run_update_workspace_pointer(
        workspace, project_id, agent_entry_status, globals()
    )


def cleanup_run_state(workspace: Path, state: dict) -> tuple[bool, str]:
    return _pks_init_finalize.run_cleanup_run_state(
        workspace, state, globals()
    )

# ---------------------------------------------------------------- resume 校验

def prepare_resume_plan(args, interactive: bool) -> tuple[InitPlan, dict, str]:
    return _pks_init_plan.run_prepare_resume_plan(args, interactive, globals())

# ---------------------------------------------------------------- 初始化向导（独立模块，保留兼容入口）
WizardBackToProject = _pks_init_wizard.WizardBackToProject
WizardBackToPlan = _pks_init_wizard.WizardBackToPlan
_WIZARD_NAVIGATION_CONTEXT: Optional[str] = None
_WIZARD_NAVIGATION_HINT_SHOWN = False
_WIZARD_PATH_HINT_SHOWN = False
_WIZARD_NAVIGATION_HINTS = _pks_init_wizard._WIZARD_NAVIGATION_HINTS


def _run_with_wizard_navigation(context: str, callback, *args, **kwargs):
    return _pks_init_wizard.run_wizard_navigation(
        context, callback, args, kwargs, globals()
    )


def _snapshot_init_wizard_args(args) -> dict:
    return _pks_init_wizard.run_snapshot_init_wizard_args(args, globals())


def _restore_init_wizard_args(args, snapshot: dict) -> None:
    return _pks_init_wizard.run_restore_init_wizard_args(args, snapshot, globals())


def show_wizard_navigation_hint() -> None:
    return _pks_init_wizard.run_show_wizard_navigation_hint(globals())


def show_wizard_path_hint(prompt: str) -> None:
    return _pks_init_wizard.run_show_wizard_path_hint(prompt, globals())


def ask_input(prompt: str) -> str:
    return _pks_init_wizard.run_ask_input(prompt, globals())


# 标记本模块的兼容分发器；向导内部不能再把它当作外部输入 Hook 调用。
ask_input.__pks_wizard_compat__ = True


def collect_repos_from_args(args) -> list[RepositorySpec]:
    return _pks_init_wizard.run_collect_repos_from_args(args, globals())


def ask_branch(prompt: str, rid: str = "") -> str:
    return _pks_init_wizard.run_ask_branch(prompt, rid, globals())


def wizard_default_paths(args) -> tuple[str, str]:
    return _pks_init_wizard.run_wizard_default_paths(args, globals())


def local_init_workspace_default() -> Path:
    return _pks_init_wizard.run_local_init_workspace_default(globals())


def collect_local_repository_specs_interactive(args) -> None:
    """兼容入口：交互收集已有本地 Git 仓库。"""
    return _pks_init_attach.run_collect_local_repository_specs_interactive(
        args, globals()
    )


def ask_remote_repository_topology() -> str:
    return _pks_init_wizard.run_ask_remote_repository_topology(globals())


def ask_required_remote_url(label: str, repository_id: str, args) -> str:
    return _pks_init_wizard.run_ask_required_remote_url(
        label, repository_id, args, globals()
    )


def collect_remote_repository_inputs(
    args, *, title: str, prompt: str, description: str,
    require_at_least_one: bool = False,
) -> None:
    return _pks_init_wizard.run_collect_remote_repository_inputs(
        args, title, prompt, description, require_at_least_one, globals()
    )


def edit_project_settings_before_repository_step(
    args, *, prompt_source_mode: bool
) -> None:
    return _pks_init_wizard.run_edit_project_settings_before_repository_step(
        args, prompt_source_mode, globals()
    )


def reset_wizard_repository_inputs(args) -> None:
    return _pks_init_wizard.run_reset_wizard_repository_inputs(args, globals())


def _wizard_collect_impl(args, *, prompt_source_mode: bool = False) -> None:
    return _pks_init_wizard.run_wizard_collect_impl(
        args, prompt_source_mode, globals()
    )


def wizard_collect(args, *, prompt_source_mode: bool = False) -> None:
    return _pks_init_wizard.run_wizard_collect(args, prompt_source_mode, globals())


def remote_repository_conflict(rid: str, clean_url: str, args) -> str:
    return _pks_init_wizard.run_remote_repository_conflict(
        rid, clean_url, args, globals()
    )


def ask_url(prompt: str, *, repo_id: str = "", args=None) -> str:
    return _pks_init_wizard.run_ask_url(prompt, repo_id, args, globals())


def _ask_plan_review_action_impl() -> str:
    return _pks_init_wizard.run_ask_plan_review_action_impl(globals())


def ask_plan_review_action() -> str:
    return _pks_init_wizard.run_ask_plan_review_action(globals())


def pin_plan_values(args, plan: InitPlan) -> None:
    return _pks_init_wizard.run_pin_plan_values(args, plan, globals())


def edit_project_settings_interactive(
    args, plan: InitPlan, *, local_mode: bool
) -> None:
    return _pks_init_wizard.run_edit_project_settings_interactive(
        args, plan, local_mode, globals()
    )


def edit_remote_repositories_interactive(args, plan: InitPlan) -> None:
    return _pks_init_wizard.run_edit_remote_repositories_interactive(
        args, plan, globals()
    )


def edit_local_repositories_interactive(args, plan: InitPlan) -> None:
    return _pks_init_wizard.run_edit_local_repositories_interactive(
        args, plan, globals()
    )


def build_init_plan(args, interactive: bool) -> tuple[InitPlan, str]:
    return _pks_init_plan.run_build_init_plan(args, interactive, globals())

# ---------------------------------------------------------------- 依赖自举

def install_deps_and_relaunch(args, plan: InitPlan, entry: str,
                              entry_status: str) -> int:
    return _pks_init_command.run_install_deps_and_relaunch(
        args, plan, entry, entry_status, globals()
    )


install_deps_and_relaunch.__pks_init_command_compat__ = True

def stdin_is_tty() -> bool:
    return _pks_init_command.run_stdin_is_tty(globals())


stdin_is_tty.__pks_init_command_compat__ = True

def print_noninteractive_mode_notice(*, auto_detected: bool) -> None:
    return _pks_init_command.run_print_noninteractive_mode_notice(
        auto_detected, globals()
    )


print_noninteractive_mode_notice.__pks_init_command_compat__ = True

def print_noninteractive_command_examples() -> None:
    return _pks_init_command.run_print_noninteractive_command_examples(globals())


print_noninteractive_command_examples.__pks_init_command_compat__ = True

def load_pointer(workspace: Path) -> Optional[dict]:
    return _pks_init_command.run_load_pointer(workspace, globals())


load_pointer.__pks_init_command_compat__ = True

def already_initialized_report(workspace: Path, pointer: dict) -> int:
    return _pks_init_command.run_already_initialized_report(
        workspace, pointer, globals()
    )


already_initialized_report.__pks_init_command_compat__ = True

def cmd_reconfigure(args, interactive: bool, deps_missing: list[str]) -> int:
    """兼容入口：将 init --reconfigure 分发到独立命令模块。"""
    return _pks_reconfigure.run_cmd_reconfigure(
        args, interactive, deps_missing, globals()
    )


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
    return _pks_init_command.run_cmd_init(args, globals())

# ---------------------------------------------------------------- Brownfield Attach（已有本地项目接入）

def _attach_git_snapshot(repo_path: Path) -> dict:
    """兼容入口：读取本地仓库身份与工作区状态。"""
    return _pks_init_attach.run_attach_git_snapshot(repo_path, globals())
def _resolve_attach_plan(args) -> tuple[InitPlan, list[tuple[str, Path, dict]]]:
    """兼容入口：校验已有 Workspace / 本地 Git 仓库并构造接入计划。"""
    return _pks_init_attach.run_resolve_attach_plan(args, globals())
def _run_local_repository_init(args, interactive: bool, deps_missing: list[str]) -> int:
    """兼容入口：执行 init 内部的 Brownfield Attach 模式。"""
    return _pks_init_attach.run_local_repository_init(
        args, interactive, deps_missing, globals()
    )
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
    """保留 runtime bind 公开 CLI 入口；实现位于 pks_runtime。"""
    return run_bind_command(args, globals())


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
    """兼容 CLI 入口；只读诊断实现由独立模块负责。"""
    from pks_agent_check import run as run_agent_check
    return run_agent_check(args, globals())


# ---------------------------------------------------------------- Runtime 工具注册与统一执行入口
# 兼容 workflow 命令只保留原有 Tool ID；脚本映射由静态 Runtime 注册表派生。
WORKFLOW_SCRIPT_MAP = {
    tool_id: tool.entry_point.removeprefix("tools/")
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

# 日期辅助：Runtime Bind 与 Repository Lifecycle 共用。
def _today_iso() -> str:
    return datetime.date.today().isoformat()


# ---------------------------------------------------------------- repo 生命周期管理（PKS-REPOSITORY-LIFECYCLE-001）

def _run_b1_for_lifecycle(inst: Path) -> int:
    """调用 B1 对当前 Config 中 Active/Pending 仓库重新发现并核验（只读源码）。"""
    proc = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "b1_profile.py"),
         "--instance", str(inst)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    if proc.stdout:
        for line in proc.stdout.rstrip().splitlines():
            out(line)
    if proc.returncode != 0 and proc.stderr:
        err(sanitize_git_output(proc.stderr.strip()))
    return proc.returncode


def cmd_repo(args) -> int:
    """兼容 CLI 入口；具体 Repository Lifecycle 命令由独立模块实现。"""
    from pks_repository_cli import run as run_repository_cli
    return run_repository_cli(args, globals())



def build_parser() -> argparse.ArgumentParser:
    """保持 pks.py 的公开解析器入口；参数定义由独立 CLI Parser 模块维护。"""
    from pks_cli_parser import build_parser as build_cli_parser

    return build_cli_parser(
        handlers={
            "cmd_init": cmd_init,
            "cmd_doctor": cmd_doctor,
            "cmd_agent_check": cmd_agent_check,
            "cmd_workflow": cmd_workflow,
            "cmd_safety_delete_check": cmd_safety_delete_check,
            "cmd_instance_upgrade": cmd_instance_upgrade,
            "cmd_runtime_list": cmd_runtime_list,
            "cmd_runtime_check": cmd_runtime_check,
            "cmd_runtime_describe": cmd_runtime_describe,
            "cmd_runtime_run": cmd_runtime_run,
            "cmd_runtime_bind": cmd_runtime_bind,
            "cmd_repo": cmd_repo,
        },
        workflow_tool_ids=WORKFLOW_SCRIPT_MAP,
        runtime_tool_ids=TOOL_BY_ID,
    )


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

