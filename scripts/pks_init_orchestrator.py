# -*- coding: utf-8 -*-
"""初始化主执行编排：恢复、远端验证、Clone、放置、B0/B1 与最终验收。

本模块只承接 execute_plan 的阶段编排实现。pks.py 保留兼容入口；
具体 staging、Clone、B0/B1 子进程及最终验证细节仍委托各自模块。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional


_CONTEXT_NAMES = (
    "update_phase",
    "_section",
    "out",
    "staging_root_for",
    "probe_staging",
    "place_staging",
    "set_repo_status",
    "_status",
    "EXIT_BLOCKED",
    "EXIT_PAUSED",
    "transition",
    "print_failure_summary",
    "git_ls_remote",
    "classify_git_failure",
    "parse_remote_heads",
    "clone_progress_callback",
    "git_clone",
    "has_gitmodules",
    "b0_placement_gate",
    "run_b0",
    "read_bootstrap_status",
    "save_state",
    "EXIT_ERROR",
    "run_b1",
    "b0_exit_meaning",
    "final_verification",
    "parse_check_summary",
    "ui",
    "sys",
    "finalize_agent_entry",
    "cleanup_run_state",
    "render_initialization_result",
    "git_current_branch",
    "EXIT_OK",
)


def _bind_context(context: dict) -> None:
    """绑定当前 pks.py 的实时依赖，保证兼容包装和测试替身仍然有效。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Initialization orchestrator context is incomplete: "
            + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_execute_plan(plan, entry, state, project_name, verbose, context):
    _bind_context(context)
    return execute_plan(plan, entry, state, project_name, verbose)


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

