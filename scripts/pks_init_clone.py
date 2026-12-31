# -*- coding: utf-8 -*-
"""初始化 Git 远端验证、Clone 执行与真实进度展示。

本模块只承接 Git 访问和 Clone 执行细节。初始化状态、staging 生命周期
及 B0/B1 阶段编排仍由 pks.py 负责。
"""
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional


_CONTEXT_NAMES = (
    "sanitize_git_output",
    "_git_classify_failure",
    "ui",
    "_status",
)


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 的脱敏、错误分类与终端展示能力；不完整时 fail-closed。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization Clone context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_git_ls_remote(url, context):
    _bind_context(context)
    return git_ls_remote(url)


def run_classify_git_failure(stderr, rc, context):
    _bind_context(context)
    return classify_git_failure(stderr, rc)


def run_parse_remote_heads(stdout, context):
    _bind_context(context)
    return parse_remote_heads(stdout)


def run_validate_branch_name(branch, context):
    _bind_context(context)
    return validate_branch_name(branch)


def run_git_current_branch(repo, context):
    _bind_context(context)
    return git_current_branch(repo)


def run_git_clone(url, target, branch, progress_callback, context):
    _bind_context(context)
    return git_clone(url, target, branch, progress_callback)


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


