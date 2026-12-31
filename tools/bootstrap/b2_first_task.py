# -*- coding: utf-8 -*-
"""Bootstrap B2：Task-driven Discovery（首个真实任务的上下文发现）。

实现 Bootstrap 设计 §7 与 Role Router 设计 §6.1 Step 7：
  - B2 只调用统一 Task Router（不另建 Task Type / Role 分类）；
  - 对路由结果执行有限发现：required 知识域是否存在（不创建空目录）、
    精确标识符对应的工作记录是否存在、目标路径是否可解析；
  - 输出发现摘要（AVAILABLE / NOT_FOUND 状态 + 停止条件），Route Result 不持久化；
  - 完成后把 .pks/bootstrap-state.yaml 的 first_task_discovery 记为 completed。

用法：
  python tools/bootstrap/b2_first_task.py --instance <实例根> --request "第一个真实任务描述" \
      [--explicit-role ...] [--evidence "..."] [--target-path repo=path ...]

退出码：0 成功；3 暂停；4 阻断；1 错误。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, EXIT_OK, EXIT_PAUSED, dump_yaml, load_yaml, print_zh, today,
)
from tools.routing.route_task import route  # noqa: E402  B2 只调用统一 Router


def run(args: argparse.Namespace) -> int:
    instance = Path(args.instance).resolve()
    state_path = instance / ".pks" / "bootstrap-state.yaml"
    if not state_path.exists():
        print_zh("[阻断] 未找到 .pks/bootstrap-state.yaml；请先完成 B0/B1。")
        return EXIT_BLOCKED
    state = load_yaml(state_path)
    b1_status = state["bootstrap"]["stages"]["B1"]["status"]
    if b1_status != "completed":
        print_zh(f"[暂停] B1 尚未完成（当前 {b1_status}）；B2 任务发现依赖最小项目档案。")
        return EXIT_PAUSED

    # ---- B2 只调用统一 Router（Step 0–6 委托）----
    result = route(
        request=args.request,
        explicit_role=args.explicit_role,
        evidence=args.evidence,
        target_paths=args.target_path,
        project_id=None,
        instance=instance,
    )
    task_type = result["task"]["type"]
    primary = result["role"]["primary"]
    print_zh("== PKS B2：Task-driven Discovery ==")
    print_zh(f"[B2] 路由（由统一 Task Router 生成）：{task_type} / {primary} / "
             f"{result['workflow']['primary']}")
    for reason in result["reasons"]:
        print_zh(f"       - {reason}")

    # ---- 有限发现（§9：精确优先，不全量扫描）----
    findings: list = []
    for domain in result["retrieval"]["required_domains"]:
        d = instance / "knowledge" / "domains" / domain
        findings.append((f"knowledge:{domain}", "AVAILABLE" if d.is_dir() else "NOT_FOUND"))
        # 不创建空目录（渐进初始化：只有真实 Owner 才建）
    for ident in result["retrieval"]["exact_identifiers"]:
        hit = any(ident.split("-")[0].lower() in ("bug", "api", "adr", "int", "handoff")
                  and list((instance / "work").rglob(f"{ident}*")) or
                  list((instance / "work" / "features").glob(f"{ident}*"))
                  for _ in [0]) if (instance / "work").exists() else False
        findings.append((f"record:{ident}", "AVAILABLE" if hit else "NOT_FOUND"))
    cfg = load_yaml(instance / ".pks" / "config.yaml")
    from pks_paths import (PathResolveError, repo_entry_status,
                           resolve_repo_path)
    for tp in args.target_path or []:
        rid, _, p = tp.partition("=")
        repo_entry = cfg.get("repositories", {}).get(rid)
        if not repo_entry:
            if rid in (cfg.get("retired_repositories") or {}):
                findings.append((f"path:{tp}",
                                 "NOT_FOUND（Repository 状态为 retired，不可作为当前开发目标）"))
            else:
                findings.append((f"path:{tp}", "NOT_FOUND（未在 config 声明）"))
            continue
        if repo_entry_status(repo_entry) != "active":
            findings.append((f"path:{tp}",
                             f"NOT_FOUND（Repository 状态为 {repo_entry_status(repo_entry)}，不可作为当前开发目标）"))
            continue
        try:
            repo_root = resolve_repo_path(instance, rid, repo_entry, cfg)
            ok = (repo_root / p).exists()
        except PathResolveError as e:
            findings.append((f"path:{tp}", f"NOT_FOUND（路径解析失败：{e}）"))
            continue
        findings.append((f"path:{tp}", "AVAILABLE" if ok else "NOT_FOUND"))

    print_zh("[B2] 发现结果（不创建空目录/占位文件）：")
    for name, status in findings:
        print_zh(f"       - {name}: {status}")
    print_zh(f"[B2] 停止条件：{result['retrieval']['stop_when']}")
    print_zh("[B2] Route Result 为本次任务临时计划，不持久化（§8.1）。")

    # ---- 里程碑记录（仅 first_task_discovery，不写逐任务状态）----
    ftd = state["bootstrap"].get("first_task_discovery") or {}
    if ftd.get("status") != "completed":
        state["bootstrap"]["first_task_discovery"] = {"status": "completed", "completed_at": today()}
        state["bootstrap"]["last_updated_at"] = today()
        dump_yaml(state, state_path)
        print_zh("[B2] first_task_discovery → completed（里程碑写入 bootstrap-state.yaml）。")
    else:
        print_zh("[B2] first_task_discovery 已完成（幂等，不重复记录）。")
    print_zh("[B2] 后续任务按 BUG / Feature / Handoff 记录推进；本脚本只负责首个任务发现里程碑。")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS B2：首个真实任务的上下文发现（调用统一 Router）")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--request", required=True, help="第一个真实任务的描述")
    ap.add_argument("--explicit-role", choices=["frontend", "backend", "fullstack"])
    ap.add_argument("--evidence", default="")
    ap.add_argument("--target-path", action="append", default=[], metavar="repo=path")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except ValueError as e:
        print_zh(f"[错误] {e}")
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
