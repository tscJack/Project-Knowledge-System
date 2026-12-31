# -*- coding: utf-8 -*-
"""初始化 CLI 命令协调：依赖自举、首次接入、恢复与已初始化项目识别。

本模块承接 pks.py init 的顶层流程与只服务于该流程的展示/辅助函数。
pks.py 继续保留公开命令处理器和兼容函数签名；工作目录状态仍写回原 CLI 上下文。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional


_CONTEXT_NAMES = (
    "PRODUCT_ROOT",
    "INSTANCE_NAME",
    "RUNTIME_DEPS",
    "VENV_RELAUNCH_MARK",
    "CONFIRMED_MARK",
    "EXIT_OK",
    "EXIT_ERROR",
    "EXIT_USAGE",
    "EXIT_BLOCKED",
    "_status",
    "_section",
    "_banner",
    "out",
    "err",
    "ui",
    "check_product_files",
    "git_executable",
    "dep_status",
    "venv_python",
    "ensure_runtime_imports",
    "prepare_resume_plan",
    "precheck_resume_paths",
    "render_plan",
    "ask_confirm",
    "update_phase",
    "execute_plan",
    "cmd_reconfigure",
    "precheck_paths",
    "wizard_collect",
    "_run_local_repository_init",
    "build_init_plan",
    "decide_agent_entry",
    "ask_plan_review_action",
    "_snapshot_init_wizard_args",
    "_run_with_wizard_navigation",
    "edit_project_settings_interactive",
    "WizardBackToPlan",
    "_restore_init_wizard_args",
    "new_state",
    "read_bootstrap_status",
    "sanitize_git_output",
)
_HOOK_NAMES = (
    "install_deps_and_relaunch",
    "stdin_is_tty",
    "print_noninteractive_mode_notice",
    "print_noninteractive_command_examples",
    "load_pointer",
    "already_initialized_report",
)
_ACTIVE_CONTEXT = None
_HOOKS = {}


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 运行依赖；外部替代函数 / Mock 继续作为 Hook 生效。"""
    global _ACTIVE_CONTEXT, _HOOKS
    required = list(_CONTEXT_NAMES) + list(_HOOK_NAMES)
    missing = [name for name in required if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization command context is incomplete: "
            + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})
    _ACTIVE_CONTEXT = context
    hooks = {}
    for name in _HOOK_NAMES:
        hook = context[name]
        if getattr(hook, "__pks_init_command_compat__", False) is True:
            hook = None
        hooks[name] = hook
    _HOOKS = hooks


def _call_helper(name, implementation, *args, **kwargs):
    hook = _HOOKS.get(name)
    if hook is not None:
        return hook(*args, **kwargs)
    return implementation(*args, **kwargs)


def run_install_deps_and_relaunch(args, plan, entry, entry_status, context):
    _bind_context(context)
    return install_deps_and_relaunch(args, plan, entry, entry_status)


def run_stdin_is_tty(context):
    _bind_context(context)
    return stdin_is_tty()


def run_print_noninteractive_mode_notice(auto_detected, context):
    _bind_context(context)
    return print_noninteractive_mode_notice(auto_detected=auto_detected)


def run_print_noninteractive_command_examples(context):
    _bind_context(context)
    return print_noninteractive_command_examples()


def run_load_pointer(workspace, context):
    _bind_context(context)
    return load_pointer(workspace)


def run_already_initialized_report(workspace, pointer, context):
    _bind_context(context)
    return already_initialized_report(workspace, pointer)


def run_cmd_init(args, context):
    _bind_context(context)
    return cmd_init(args)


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
    relaunch_argv = [str(vpy), str((Path(PRODUCT_ROOT) / "pks.py").resolve()), "init"]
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
        [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "validate_instance.py"),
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



def cmd_init(args) -> int:
    # 将本次终端目录写回 pks.py 运行上下文，保持 init_cwd() 的默认值语义。
    if _ACTIVE_CONTEXT is None:
        raise RuntimeError("Initialization command context is not bound")
    _ACTIVE_CONTEXT["_INIT_CWD"] = Path.cwd()
    verbose = bool(getattr(args, "verbose", False))
    _banner()
    interactive = not args.non_interactive
    auto_noninteractive = False
    if interactive and not _call_helper("stdin_is_tty", stdin_is_tty):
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
        pointer = _call_helper("load_pointer", load_pointer, ws)
        if pointer is not None:
            ensure_runtime_imports()
            return _call_helper("already_initialized_report", already_initialized_report, ws, pointer)

    # ---- --reconfigure：差异计划 + 明确确认（读现有配置，不重新询问既有项）----
    if getattr(args, "reconfigure", False):
        if not args.workspace:
            err("[参数错误] --reconfigure 需要提供 --workspace。")
            return EXIT_USAGE
        return cmd_reconfigure(args, interactive, deps_missing)

    if not interactive:
        _call_helper("print_noninteractive_mode_notice", print_noninteractive_mode_notice, auto_detected=auto_noninteractive)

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
            _call_helper("print_noninteractive_command_examples", print_noninteractive_command_examples)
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
        return _call_helper("install_deps_and_relaunch", install_deps_and_relaunch, args, plan, entry, entry_status)
    ensure_runtime_imports()

    # ---- 执行 ----
    state = new_state(plan, entry_status)
    return execute_plan(plan, entry, state, plan.project_name, verbose=verbose)


