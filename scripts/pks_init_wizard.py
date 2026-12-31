# -*- coding: utf-8 -*-
"""初始化向导：项目配置、仓库输入、计划编辑与交互导航。

该模块只承接向导交互和输入采集。InitPlan 最终构建、命令生命周期、
安全预检执行及后续 Clone / B0 / B1 编排仍由 pks.py 负责。
"""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Optional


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

_CONTEXT_NAMES = (
    "EXIT_USAGE",
    "SystemExitWithCode",
    "REPO_ID_RE",
    "INSTANCE_NAME",
    "RepositorySpec",
    "InitPlan",
    "init_cwd",
    "nearest_existing_git_root",
    "validate_git_url_detailed",
    "validate_git_url",
    "validate_branch_name",
    "sanitize_url",
    "_status",
    "out",
    "ui",
    "ask_confirm",
    "workspace_quick_check",
    "same_path",
    "interactive_instance_path",
    "instance_quick_check",
    "_step",
    "_section",
    "collect_local_repository_specs_interactive",
)
_STATE_NAMES = (
    "_WIZARD_NAVIGATION_CONTEXT",
    "_WIZARD_NAVIGATION_HINT_SHOWN",
    "_WIZARD_PATH_HINT_SHOWN",
)
_ACTIVE_CONTEXT = None
_ask_input_hook = None


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 的运行时依赖与可 Mock 输入钩子；缺失时 fail-closed。"""
    required = list(_CONTEXT_NAMES) + ["ask_input"] + list(_STATE_NAMES)
    missing = [name for name in required if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization wizard context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})
    _sync_state_from_context(context)
    input_hook = context["ask_input"]
    # pks.ask_input 是本模块的兼容分发入口；内部调用它会重新进入 run_ask_input。
    # 只把外部 Mock / 替代钩子作为输入 Hook，正常运行则直接读取终端输入。
    if getattr(input_hook, "__pks_wizard_compat__", False):
        input_hook = None
    globals()["_ask_input_hook"] = input_hook
    globals()["_ACTIVE_CONTEXT"] = context


def _sync_state_to_context(context=None) -> None:
    target = context if context is not None else _ACTIVE_CONTEXT
    if target is None:
        return
    for name in _STATE_NAMES:
        target[name] = globals()[name]


def _sync_state_from_context(context=None) -> None:
    target = context if context is not None else _ACTIVE_CONTEXT
    if target is None:
        return
    globals().update({name: target[name] for name in _STATE_NAMES})


def _call_input_hook(prompt: str) -> str:
    context = _ACTIVE_CONTEXT
    hook = _ask_input_hook
    if context is None or not callable(hook):
        return _ask_input_impl(prompt)
    # 向 pks.py 同步导航状态后再调用兼容入口 / 测试 Mock，避免嵌套分发丢失状态。
    _sync_state_to_context(context)
    try:
        return hook(prompt)
    finally:
        _sync_state_from_context(context)


def ask_input(prompt: str) -> str:
    """模块内部输入入口；通过 pks.py 兼容钩子保留既有 Mock 注入行为。"""
    return _call_input_hook(prompt)


def _finish_dispatch(context: dict) -> None:
    _sync_state_to_context(context)


def run_wizard_navigation(context_name, callback, args, kwargs, context):
    _bind_context(context)
    try:
        return _run_with_wizard_navigation(context_name, callback, *args, **kwargs)
    finally:
        _finish_dispatch(context)


def run_snapshot_init_wizard_args(args, context):
    _bind_context(context)
    try:
        return _snapshot_init_wizard_args(args)
    finally:
        _finish_dispatch(context)


def run_restore_init_wizard_args(args, snapshot, context):
    _bind_context(context)
    try:
        return _restore_init_wizard_args(args, snapshot)
    finally:
        _finish_dispatch(context)


def run_show_wizard_navigation_hint(context):
    _bind_context(context)
    try:
        return show_wizard_navigation_hint()
    finally:
        _finish_dispatch(context)


def run_show_wizard_path_hint(prompt, context):
    _bind_context(context)
    try:
        return show_wizard_path_hint(prompt)
    finally:
        _finish_dispatch(context)


def run_ask_input(prompt, context):
    _bind_context(context)
    try:
        return _ask_input_impl(prompt)
    finally:
        _finish_dispatch(context)


def run_collect_repos_from_args(args, context):
    _bind_context(context)
    try:
        return collect_repos_from_args(args)
    finally:
        _finish_dispatch(context)


def run_ask_branch(prompt, rid, context):
    _bind_context(context)
    try:
        return ask_branch(prompt, rid)
    finally:
        _finish_dispatch(context)


def run_wizard_default_paths(args, context):
    _bind_context(context)
    try:
        return wizard_default_paths(args)
    finally:
        _finish_dispatch(context)


def run_local_init_workspace_default(context):
    _bind_context(context)
    try:
        return local_init_workspace_default()
    finally:
        _finish_dispatch(context)


def run_ask_remote_repository_topology(context):
    _bind_context(context)
    try:
        return ask_remote_repository_topology()
    finally:
        _finish_dispatch(context)


def run_ask_required_remote_url(label, repository_id, args, context):
    _bind_context(context)
    try:
        return ask_required_remote_url(label, repository_id, args)
    finally:
        _finish_dispatch(context)


def run_collect_remote_repository_inputs(args, title, prompt, description,
                                         require_at_least_one, context):
    _bind_context(context)
    try:
        return collect_remote_repository_inputs(
            args, title=title, prompt=prompt, description=description,
            require_at_least_one=require_at_least_one
        )
    finally:
        _finish_dispatch(context)


def run_edit_project_settings_before_repository_step(args, prompt_source_mode,
                                                      context):
    _bind_context(context)
    try:
        return edit_project_settings_before_repository_step(
            args, prompt_source_mode=prompt_source_mode
        )
    finally:
        _finish_dispatch(context)


def run_reset_wizard_repository_inputs(args, context):
    _bind_context(context)
    try:
        return reset_wizard_repository_inputs(args)
    finally:
        _finish_dispatch(context)


def run_wizard_collect_impl(args, prompt_source_mode, context):
    _bind_context(context)
    try:
        return _wizard_collect_impl(args, prompt_source_mode=prompt_source_mode)
    finally:
        _finish_dispatch(context)


def run_wizard_collect(args, prompt_source_mode, context):
    _bind_context(context)
    try:
        return wizard_collect(args, prompt_source_mode=prompt_source_mode)
    finally:
        _finish_dispatch(context)


def run_remote_repository_conflict(rid, clean_url, args, context):
    _bind_context(context)
    try:
        return remote_repository_conflict(rid, clean_url, args)
    finally:
        _finish_dispatch(context)


def run_ask_url(prompt, repo_id, args, context):
    _bind_context(context)
    try:
        return ask_url(prompt, repo_id=repo_id, args=args)
    finally:
        _finish_dispatch(context)


def run_ask_plan_review_action_impl(context):
    _bind_context(context)
    try:
        return _ask_plan_review_action_impl()
    finally:
        _finish_dispatch(context)


def run_ask_plan_review_action(context):
    _bind_context(context)
    try:
        return ask_plan_review_action()
    finally:
        _finish_dispatch(context)


def run_pin_plan_values(args, plan, context):
    _bind_context(context)
    try:
        return pin_plan_values(args, plan)
    finally:
        _finish_dispatch(context)


def run_edit_project_settings_interactive(args, plan, local_mode, context):
    _bind_context(context)
    try:
        return edit_project_settings_interactive(args, plan, local_mode=local_mode)
    finally:
        _finish_dispatch(context)


def run_edit_remote_repositories_interactive(args, plan, context):
    _bind_context(context)
    try:
        return edit_remote_repositories_interactive(args, plan)
    finally:
        _finish_dispatch(context)


def run_edit_local_repositories_interactive(args, plan, context):
    _bind_context(context)
    try:
        return edit_local_repositories_interactive(args, plan)
    finally:
        _finish_dispatch(context)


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
    _sync_state_to_context()
    try:
        return callback(*args, **kwargs)
    finally:
        _WIZARD_NAVIGATION_CONTEXT = previous
        _WIZARD_NAVIGATION_HINT_SHOWN = previous_navigation_hint
        _WIZARD_PATH_HINT_SHOWN = previous_path_hint
        _sync_state_to_context()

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

def _ask_input_impl(prompt: str) -> str:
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
        _sync_state_to_context()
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
            _sync_state_to_context()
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
            _sync_state_to_context()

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

