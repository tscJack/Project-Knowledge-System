# -*- coding: utf-8 -*-
"""初始化 B0 / B1 子进程执行、最终验证与失败诊断。

本模块承接初始化执行阶段的确定性辅助能力；初始化阶段顺序、状态转换、
断点恢复与 execute_plan() 主编排仍由 pks.py 负责。
"""
from __future__ import annotations

import difflib
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pks_ui as ui


_CONTEXT_NAMES = (
    "sanitize_git_output",
    "out",
    "PRODUCT_ROOT",
    "b0_exit_meaning",
    "git_root_of",
    "same_path",
    "git_remote_url",
    "sanitize_url",
    "is_within",
    "git_current_branch",
    "agent_entry_is_linked",
    "validate_against",
    "state_dir",
    "ui",
)
_HOOK_NAMES = {
    "_print_subprocess_output": "__pks_init_execution_compat__",
    "_print_b1_compact_summary": "__pks_init_execution_compat__",
}
_print_subprocess_output_hook = None
_print_b1_compact_summary_hook = None


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 实时依赖，并保留可注入的历史展示 Mock。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    missing.extend(name for name in _HOOK_NAMES if name not in context)
    if missing:
        raise RuntimeError(
            "Initialization execution context is incomplete: "
            + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})
    for name, marker in _HOOK_NAMES.items():
        hook = context[name]
        if getattr(hook, marker, False):
            hook = None
        globals()[name + "_hook"] = hook


def _emit_subprocess_output(*args) -> None:
    hook = _print_subprocess_output_hook
    if hook is not None:
        return hook(*args)
    return _print_subprocess_output_impl(*args)


def _emit_b1_compact_summary(*args) -> None:
    hook = _print_b1_compact_summary_hook
    if hook is not None:
        return hook(*args)
    return _print_b1_compact_summary_impl(*args)


def _print_subprocess_output_impl(text: str, verbose: bool, stream_name: str,
                             label: str) -> None:
    """仅在详细模式或失败诊断时打印子脚本原始输出。"""
    body = sanitize_git_output((text or "").strip())
    if not body or not verbose:
        return
    out(f"  {label}原始技术输出（{stream_name}）：")
    for line in body.splitlines():
        out("    " + line)


def run_b0_impl(plan: InitPlan, entry: str, verbose: bool = False) -> tuple[int, str]:
    """调用 tools/bootstrap/b0_install.py（子进程、参数数组、捕获输出、记录退出码）。

    编排层始终传 --instance-path（启用 workspace 基准路径契约 + 本机定位文件）；
    --instance-name 保持默认 project-pks（逻辑名）。直接调用 B0 的维护者
    仍可使用旧的 --instance-name 方式，行为不变。
    """
    cmd = [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "b0_install.py"),
           "--workspace", str(Path(plan.workspace).resolve()),
           "--instance-path", str(plan.instance_dir().resolve()),
           "--git", "--entry", entry]
    for r in plan.repositories:
        cmd += ["--repo", f"{r.id}={plan.repo_final_dir(r).resolve()}"]
    proc = subprocess.run(cmd, shell=False, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    _emit_subprocess_output(proc.stdout, verbose, "stdout", "B0 ")
    if proc.returncode != 0:
        if proc.stderr:
            _emit_subprocess_output(proc.stderr, True, "stderr", "B0 ")
        elif not verbose:
            _emit_subprocess_output(proc.stdout, True, "stdout", "B0 ")
    return proc.returncode, b0_exit_meaning(proc.returncode)


def _print_b1_compact_summary_impl(output_text: str) -> None:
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


def run_b1_impl(plan: InitPlan, project_name: Optional[str],
           verbose: bool = False) -> int:
    """调用 tools/bootstrap/b1_profile.py；未确认的 purpose/lifecycle 不传入。"""
    inst = plan.instance_dir().resolve()
    cmd = [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "b1_profile.py"),
           "--instance", str(inst), "--project-id", plan.project_id]
    if project_name:
        cmd += ["--project-name", project_name]
    proc = subprocess.run(cmd, shell=False, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    _emit_subprocess_output(proc.stdout, verbose, "stdout", "B1 ")
    if proc.returncode != 0:
        if proc.stderr:
            _emit_subprocess_output(proc.stderr, True, "stderr", "B1 ")
        elif not verbose:
            _emit_subprocess_output(proc.stdout, True, "stdout", "B1 ")
    elif not verbose:
        _emit_b1_compact_summary(proc.stdout)
    return proc.returncode


# ---------------------------------------------------------------- 最终验证

def final_verification_impl(plan: InitPlan,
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
        [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "validate_instance.py"),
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
        [sys.executable, str(PRODUCT_ROOT / "tools" / "quality" / "pks_check.py"),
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


def parse_check_summary_impl(summary: str) -> dict:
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




def _print_failure_summary_impl(state: dict, *, stage: str, repo: str = "",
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
        completed.append("项目代码放置：" + ", ".join(placed))
    if state.get("b0_status") == "completed":
        completed.append("创建项目知识环境")
    if state.get("b1_status") == "completed":
        completed.append("整理项目基础信息")
    out("  已完成阶段 ：" + ("；".join(completed) if completed else "无"))
    partial: list[str] = []
    for r in state.get("repositories", []):
        sp = r.get("staging_path")
        if sp and Path(sp).exists():
            partial.append(f"临时准备目录保留：{sp}")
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
        out(f"  下一步操作 ：{suggestion}")

    failed_repo = next(
        (item for item in state.get("repositories", [])
         if repo and item.get("id") == repo),
        None,
    )
    if (
        stage == "远端仓库验证"
        and failed_repo
        and failed_repo.get("last_error_kind") == "branch_not_found"
    ):
        requested_branch = str(failed_repo.get("branch") or "")
        remote_branches = [
            line.strip() for line in (raw or "").splitlines()
            if line.strip() and not line.strip().startswith("原始技术输出")
        ]
        candidates = difflib.get_close_matches(
            requested_branch, remote_branches, n=3, cutoff=0.55
        )
        cli_entry = (PRODUCT_ROOT / "pks.py").resolve()
        if candidates:
            out("  远端相近分支（仅供确认，不会自动切换）："
                + "、".join(candidates))
            out("  如确认第一候选就是目标分支，可直接执行：")
            out(f'    python "{cli_entry}" init --workspace "{ws}" --resume '
                f'--repo-branch "{repo}={candidates[0]}"')
        else:
            out("  请先在 Git 服务页面确认正确的分支名称；PKS 不会猜测或自动切换分支。")
            out("  确认后执行：")
            out(f'    python "{cli_entry}" init --workspace "{ws}" --resume '
                f'--repo-branch "{repo}=BRANCH_NAME"')
            out("    将 BRANCH_NAME 替换为你确认存在的分支名称。")
        out("    交互模式会再次要求输入与原计划一致的仓库地址；"
            "非交互模式还需提供 --repo ID=原仓库地址。")
        out("  安全说明：本次尚未 Clone 或放置该仓库；修正命令只重置该仓库的验证状态，"
            "不会删除或覆盖已有目录。")
    elif suggestion and "python pks.py init --resume" in suggestion:
        out("  恢复命令：")
        cli_entry = (PRODUCT_ROOT / "pks.py").resolve()
        out(f'    python "{cli_entry}" init --workspace "{ws}" --resume')
        out("    如为远端仓库，按提示提供与原计划一致的仓库地址；"
            "如为其他阶段失败，先按上方建议处理后再恢复。")

    if raw and raw.strip():
        lines = sanitize_git_output(raw).strip().splitlines()
        if not verbose:
            lines = lines[-10:]
        out(f"  原始技术输出（{'完整' if verbose else '末尾'}）：")
        for line in lines:
            out("    " + line)
    out("")


def run_print_subprocess_output(text, verbose, stream_name, label, context):
    _bind_context(context)
    return _print_subprocess_output_impl(text, verbose, stream_name, label)


def run_b0(plan, entry, verbose, context):
    _bind_context(context)
    return run_b0_impl(plan, entry, verbose)


def run_print_b1_compact_summary(output_text, context):
    _bind_context(context)
    return _print_b1_compact_summary_impl(output_text)


def run_b1(plan, project_name, verbose, context):
    _bind_context(context)
    return run_b1_impl(plan, project_name, verbose)


def run_final_verification(plan, entry_status, details, context):
    _bind_context(context)
    return final_verification_impl(plan, entry_status, details)


def run_parse_check_summary(summary, context):
    _bind_context(context)
    return parse_check_summary_impl(summary)


def run_print_failure_summary(
    state, *, stage, repo, command, reason, suggestion, raw, verbose, context
):
    _bind_context(context)
    return _print_failure_summary_impl(
        state, stage=stage, repo=repo, command=command, reason=reason,
        suggestion=suggestion, raw=raw, verbose=verbose
    )
