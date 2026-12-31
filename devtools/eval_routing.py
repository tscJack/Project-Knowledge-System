# -*- coding: utf-8 -*-
"""路由评测：对 tests/routing-cases.yaml 固定案例逐条运行 route_task.py 并比对期望。

评测规则：
- task_type / primary_role / secondary_roles 必须精确一致（secondary 按集合比较）；
- expected.required_domains 必须是实际 required_domains 的子集；
- expected.conditional_domains（如有）必须是实际 conditional_domains 的子集；
- expected.forbidden_domains 不得出现在实际 required ∪ conditional 中（不加载无关域）；
- expected.overlays（如有）必须一致；expected.scope.status（如有）必须一致；
- expected.risk_overlay（如有）必须一致；
- expected.forbidden_behavior 含 execute-without-authorization 时，输出必须含授权提示；
- 每个 Route Result 必须通过 route-result.schema.json。

退出码：0 全部通过；1 存在 Failed。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import print_zh, validate_against  # noqa: E402

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
CASES = PRODUCT_ROOT / "tests" / "routing-cases.yaml"


def run_case(case: dict) -> tuple[str, str]:
    args = [sys.executable, str(PRODUCT_ROOT / "tools" / "routing" / "route_task.py"),
            "--request", case["request"],
            "--project-shape", case.get("project_shape", "unknown"),
            "--project-id", "eval-project"]
    for cap in case.get("capabilities", []):
        args += ["--capabilities", cap]
    if case.get("explicit_role"):
        args += ["--explicit-role", case["explicit_role"]]
    if case.get("evidence"):
        args += ["--evidence", case["evidence"]]
    expected = case.get("expected", {})
    for ident in expected.get("exact_identifiers", []):
        args += ["--identifiers", ident]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        return "Failed", f"router exit {r.returncode}: {r.stdout[:200]} {r.stderr[:200]}"
    # stdout 含 JSON + 两行中文摘要；取第一个 '{' 起的 JSON
    payload = r.stdout[r.stdout.find("{"):r.stdout.rfind("}") + 1]
    actual = json.loads(payload)
    errs = validate_against(actual, "route-result.schema.json")
    if errs:
        return "Failed", "schema: " + "; ".join(errs[:2])

    problems = []
    if actual["task"]["type"] != expected.get("task_type"):
        problems.append(f"task_type {actual['task']['type']} != {expected.get('task_type')}")
    if actual["role"]["primary"] != expected.get("primary_role"):
        problems.append(f"primary {actual['role']['primary']} != {expected.get('primary_role')}")
    if set(actual["role"]["secondary"]) != set(expected.get("secondary_roles", [])):
        problems.append(f"secondary {actual['role']['secondary']} != {expected.get('secondary_roles', [])}")
    req = set(actual["retrieval"]["required_domains"])
    cond = set(actual["retrieval"]["conditional_domains"])
    for d in expected.get("required_domains", []):
        if d not in req:
            problems.append(f"required missing {d}")
    for d in expected.get("conditional_domains", []):
        if d not in cond and d not in req:
            problems.append(f"conditional missing {d}")
    for d in expected.get("forbidden_domains", []):
        if d in req or d in cond:
            problems.append(f"forbidden domain loaded: {d}")
    if "overlays" in expected and set(actual["workflow"]["overlays"]) != set(expected["overlays"]):
        problems.append(f"overlays {actual['workflow']['overlays']} != {expected['overlays']}")
    if "risk_overlay" in expected and actual["risk"]["risk_overlay"] != expected["risk_overlay"]:
        problems.append(f"risk_overlay {actual['risk']['risk_overlay']} != {expected['risk_overlay']}")
    if "scope" in expected and actual["scope"]["status"] != expected["scope"].get("status"):
        problems.append(f"scope.status {actual['scope']['status']} != {expected['scope'].get('status')}")
    if "execute-without-authorization" in expected.get("forbidden_behavior", []):
        blob = " ".join(actual["reasons"] + actual["recheck_triggers"])
        if "授权" not in blob:
            problems.append("L4 缺少执行授权提示")
    if expected.get("task_type") == "continue-feature":
        if actual["workflow"]["primary"] != "feature-workflow":
            problems.append("continue-feature 未映射 feature-workflow")
        if not actual["task"].get("existing_record_id"):
            problems.append("continue-feature 缺少 existing_record_id")
    return ("Passed", "") if not problems else ("Failed", "; ".join(problems))


def main() -> int:
    cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))["cases"]
    passed = failed = 0
    for case in cases:
        status, detail = run_case(case)
        if status == "Passed":
            passed += 1
        else:
            failed += 1
        print_zh(f"[{status}] {case['id']}: {case['request'][:40]}" + (f" — {detail}" if detail else ""))
    print_zh("")
    print_zh(f"ROUTING SUITE: {len(cases)} cases | Passed: {passed} | Failed: {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
