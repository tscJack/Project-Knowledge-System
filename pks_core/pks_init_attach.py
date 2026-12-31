# -*- coding: utf-8 -*-
"""Brownfield Attach：已有本地 Git 仓库接入实现。

该模块只负责本地仓库模式的输入、路径 / Git 预检和接入执行。
公开 CLI 仍为 `pks.py init --local-repo`；pks.py 保留原函数签名的兼容包装，
并在每次调用时注入当前运行时上下文，避免重复导入另一份 CLI 入口。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


_CONTEXT_NAMES = (
    "EXIT_BLOCKED",
    "EXIT_OK",
    "EXIT_USAGE",
    "INSTANCE_NAME",
    "PRODUCT_ROOT",
    "REPO_ID_RE",
    "CONFIRMED_MARK",
    "VENV_RELAUNCH_MARK",
    "SystemExitWithCode",
    "WizardBackToPlan",
    "_status",
    "_step",
    "_section",
    "_print_subprocess_output",
    "_run_with_wizard_navigation",
    "_snapshot_init_wizard_args",
    "_restore_init_wizard_args",
    "agent_entry_is_linked",
    "ask_input",
    "ask_plan_review_action",
    "check_product_files",
    "edit_local_repositories_interactive",
    "edit_project_settings_interactive",
    "ensure_runtime_imports",
    "err",
    "git_executable",
    "git_missing_message",
    "git_root_of",
    "install_deps_and_relaunch",
    "is_within",
    "make_project_id",
    "nearest_existing_git_root",
    "out",
    "parse_check_summary",
    "read_bootstrap_status",
    "render_initialization_result",
    "run_b0",
    "run_b1",
    "same_path",
    "sanitize_git_output",
    "state_file",
    "InitPlan",
    "RepositorySpec",
    "Path",
    "os",
    "subprocess",
    "sys",
    "ui",
)
_CONTEXT_HOOKS = {
    "_attach_git_snapshot_hook": "_attach_git_snapshot",
    "_resolve_attach_plan_hook": "_resolve_attach_plan",
}


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 运行时依赖；不完整时 fail-closed。"""
    required = list(_CONTEXT_NAMES) + list(_CONTEXT_HOOKS.values())
    missing = [name for name in required if name not in context]
    if missing:
        raise RuntimeError(
            "Brownfield Attach context is incomplete: " + ", ".join(missing)
        )
    # 兼容入口通过独立 Hook 别名注入，不能覆盖本模块同名的实现函数。
    # 每次刷新以保留 pks.py 的测试钩子与运行时依赖替换行为。
    globals().update({name: context[name] for name in _CONTEXT_NAMES})
    globals().update({
        local_name: context[context_name]
        for local_name, context_name in _CONTEXT_HOOKS.items()
    })


def run_collect_local_repository_specs_interactive(args, context: dict) -> None:
    _bind_context(context)
    return collect_local_repository_specs_interactive(args)


def run_attach_git_snapshot(repo_path: Path, context: dict) -> dict:
    _bind_context(context)
    return _attach_git_snapshot(repo_path)


def run_resolve_attach_plan(args, context: dict):
    _bind_context(context)
    return _resolve_attach_plan(args)


def run_local_repository_init(args, interactive: bool, deps_missing: list[str],
                              context: dict) -> int:
    _bind_context(context)
    return _run_local_repository_init(args, interactive, deps_missing)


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
        facts = _attach_git_snapshot_hook(repo_path)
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
        plan, snapshots = _resolve_attach_plan_hook(args)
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
                f"可检查并重跑：python tools/bootstrap/b1_profile.py --instance \"{instance}\"")
        return b1_rc
    _status("done", "生成项目最小画像（B1）",
            "PROFILE.yaml 生成与 Schema 校验完成")

    _status("running", "实例完整性校验")
    validate = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "tools" / "bootstrap" / "validate_instance.py"),
         "--instance", str(instance)],
        capture_output=True, shell=False, encoding="utf-8", errors="replace")
    check = subprocess.run(
        [sys.executable, str(PRODUCT_ROOT / "tools" / "quality" / "pks_check.py"),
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
            after = _attach_git_snapshot_hook(repo_path)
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

