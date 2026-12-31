# -*- coding: utf-8 -*-
"""初始化计划、状态标签与结果页展示；不执行初始化或改变验收结论。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import pks_ui as ui


_CONTEXT_NAMES = ("_footer", "is_within", "out")


def _bind_context(context: dict) -> None:
    """绑定当前 CLI 输出与路径辅助依赖，保持 pks.py 的测试钩子可用。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization display context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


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

def render_plan(plan, entry: str, entry_status: str,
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
        "  2. 准备项目代码（先克隆到临时目录）",
        "  3. 放置项目代码",
        "  4. 创建项目知识环境",
        "  5. 整理项目基础信息",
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
    plan,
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
    mode_label = source_mode.replace("（不 Clone）", "").replace("远端仓库 Clone", "远端仓库接入")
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
        out("  项目知识环境创建、项目基础信息整理、实例校验与完整检查均通过")
    else:
        checks = [
            ("项目知识环境创建", stage_passed["B0"]),
            ("项目基础信息整理", stage_passed["B1"]),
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
        out("  尚未进行首次任务深入发现；初始化仅整理了有限的项目基础信息，未运行项目构建/测试或安装依赖。")
        out("  首个真实任务将按实例 AGENTS.md 的任务路由与渐进发现规则触发。")
        if agent_entry_status == "needs_manual_merge":
            out("  下一步：先人工合并 Workspace 的 AGENTS.md，再启动 AI Agent。")
        elif agent_entry_status in ("not_selected", "not_created", "unknown"):
            out("  下一步：先配置 Agent 入口，再从 Workspace 启动 AI Agent。")
        else:
            out("  下一步：进入 Workspace，启动 AI Agent，开始首个真实开发任务。")
    else:
        out("  尚未进行首次任务深入发现；当前初始化未通过最终验收。")
        out("  下一步：先处理上方失败项及诊断信息，再恢复或重新检查。")
    _footer()

def run_render_plan(plan, entry: str, entry_status: str,
                    deps_missing: list[str], resume: bool,
                    context: dict) -> str:
    """使用当前 CLI 上下文渲染初始化计划；不执行任何操作。"""
    _bind_context(context)
    return render_plan(plan, entry, entry_status, deps_missing, resume)


def run_render_initialization_result(plan, entry: str, context: dict,
                                     **kwargs) -> None:
    """使用当前 CLI 上下文渲染初始化结果；不改变状态或检查结论。"""
    _bind_context(context)
    render_initialization_result(plan, entry, **kwargs)
