# -*- coding: utf-8 -*-
"""初始化计划构建与恢复：从 CLI 输入构造 InitPlan，或安全重建原计划。

本模块只承接 InitPlan 的创建和 --resume 计划重建。公开数据结构
RepositorySpec / InitPlan、状态持久化和 CLI 命令入口仍由 pks.py 提供。
"""
from __future__ import annotations


_CONTEXT_NAMES = (
    "Path",
    "os",
    "SystemExitWithCode",
    "EXIT_USAGE",
    "EXIT_BLOCKED",
    "REPO_ID_RE",
    "collect_repos_from_args",
    "wizard_collect",
    "make_project_id",
    "url_repo_name",
    "init_cwd",
    "INSTANCE_NAME",
    "InitPlan",
    "RepositorySpec",
    "_status",
    "decide_agent_entry",
    "load_state",
    "state_file",
    "validate_git_url",
    "sanitize_url",
    "out",
    "ask_input",
    "validate_branch_name",
    "now_iso",
)


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 运行时依赖；缺少任何关键依赖时 fail-closed。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization plan context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_prepare_resume_plan(args, interactive, context):
    _bind_context(context)
    return prepare_resume_plan(args, interactive)


def run_build_init_plan(args, interactive, context):
    _bind_context(context)
    return build_init_plan(args, interactive)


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
    branch_overrides: dict[str, str] = {}
    for raw_override in getattr(args, "repo_branch", None) or []:
        rid, sep, branch = str(raw_override).partition("=")
        rid, branch = rid.strip(), branch.strip()
        if not sep or not rid or not branch:
            raise SystemExitWithCode(
                EXIT_USAGE,
                "[参数错误] --repo-branch 需要 ID=BRANCH 形式，例如 --repo-branch app=develop",
            )
        if rid in branch_overrides:
            raise SystemExitWithCode(
                EXIT_USAGE, f"[参数错误] --repo-branch 不得重复指定仓库：{rid}"
            )
        branch_overrides[rid] = branch

    known_ids = {str(r.get("id") or "") for r in state["repositories"]}
    unknown_ids = sorted(set(branch_overrides) - known_ids)
    if unknown_ids:
        raise SystemExitWithCode(
            EXIT_USAGE,
            "[参数错误] --repo-branch 指向原计划中不存在的仓库："
            + ", ".join(unknown_ids),
        )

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
        branch = str(r.get("branch") or "")
        if rid in branch_overrides:
            # 仅允许尚未 Clone / 放置的仓库显式更换分支；不触碰任何已有源码现场。
            if (
                r.get("status") not in ("planned", "validated", "remote_verified", "failed", "clone_failed")
                or r.get("staging_path")
                or r.get("final_path")
            ):
                raise SystemExitWithCode(
                    EXIT_BLOCKED,
                    f"[阻断] 仓库 {rid} 已进入 Clone 或放置阶段，不能通过 --resume 更换分支。\n"
                    "       已保留现有现场；请先人工检查，不要删除或覆盖目录。",
                )
            ok_branch, branch_error = validate_branch_name(branch_overrides[rid])
            if not ok_branch:
                raise SystemExitWithCode(EXIT_USAGE, f"[参数错误] {branch_error}")
            branch = branch_overrides[rid]

        specs.append(RepositorySpec(id=rid, clone_url=clone_url,
                                    target_name=r["target_name"],
                                    branch=branch))

    plan = InitPlan(
        project_name=snap.get("project_name") or state["project_name"],
        project_id=state["project_id"],
        workspace=str(ws_arg),
        instance_name=state["instance_name"],
        repositories=specs,
        instance_path=state.get("instance_path")
        or str(ws_arg / state["instance_name"]),
    )
    if branch_overrides:
        # 显式分支修正形成新的计划快照；只重置被修正且尚未产生目录副作用的仓库。
        for repository in state["repositories"]:
            if repository["id"] in branch_overrides:
                repository["branch"] = branch_overrides[repository["id"]]
                repository["status"] = "planned"
                repository["last_error_code"] = None
                repository["last_error_kind"] = None
                repository["last_error"] = None
        state["plan_snapshot"] = plan.canonical()
        state["plan_hash"] = plan.plan_hash()
        state["phase"] = "planned"
        state["last_error"] = None
        corrected_ids = "、".join(sorted(branch_overrides))
        state.setdefault("transitions", []).append({
            "at": now_iso(),
            "phase": "planned",
            "note": f"用户显式修正仓库分支：{corrected_ids}",
        })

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

