#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproducible PKS brownfield integration probe against pinned Spring PetClinic.

This is a deterministic product/workflow evaluation, not an LLM-agent benchmark.
It verifies initialization, routing, BUG record creation, cross-session historical
discovery, instance checks, and the read-only boundary of the attached source repo.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml
from typing import Any

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_REPO = Path(os.environ.get("PETCLINIC_REPOSITORY", ".")).resolve()
EVAL_ROOT = Path(os.environ.get("PKS_EVAL_ROOT", ".")).resolve()
WORKSPACE = EVAL_ROOT / "workspace"
INSTANCE = WORKSPACE / "project-pks"
RESULT_PATH = EVAL_ROOT / "result.json"

FIRST_TASK = (
    "修复 Spring PetClinic 后端 Controller 在 Owner 或 Pet 不存在时返回 500 的错误；"
    "检查 PetController、VisitController、OwnerController 的查找入口，"
    "并补充缺失资源返回 HTTP 404 的回归测试。"
)
FOLLOW_UP_TASK = (
    "之前的 Owner Pet 缺失资源问题再次发生：Controller 对不存在的 Owner 或 Pet "
    "返回 HTTP 500 而不是 HTTP 404，请继续调查并复用已有结论。"
)


def run(command: list[str], *, cwd: Path = PRODUCT_ROOT, timeout: int = 240) -> str:
    print("$ " + subprocess.list2cmdline(command), flush=True)
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        shell=False,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr, end="" if completed.stderr.endswith("\n") else "\n", flush=True)
    if completed.returncode != 0:
        raise RuntimeError(
            f"Command failed with exit code {completed.returncode}: "
            f"{subprocess.list2cmdline(command)}"
        )
    return completed.stdout


def git_snapshot(repo: Path) -> dict[str, str]:
    head = run(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip()
    status = run(["git", "-C", str(repo), "status", "--porcelain=v1", "--untracked-files=all"]).strip()
    return {"head": head, "status": status}


def parse_route(stdout: str) -> dict[str, Any]:
    start = stdout.find("{")
    if start < 0:
        raise AssertionError("Runtime route output did not contain a JSON Route Result.")
    payload, _ = json.JSONDecoder().raw_decode(stdout[start:])
    if not isinstance(payload, dict):
        raise AssertionError("Route Result must be a JSON object.")
    return payload


def runtime_route(request: str, instance: Path | None) -> dict[str, Any]:
    command = [sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "run", "route"]
    if instance is not None:
        command += ["--instance", str(instance)]
    command += ["--request", request]
    return parse_route(run(command))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    require("PETCLINIC_REPOSITORY" in os.environ, "PETCLINIC_REPOSITORY must be set for the explicit P0 evaluation run.")
    require("PKS_EVAL_ROOT" in os.environ, "PKS_EVAL_ROOT must be set for the explicit P0 evaluation run.")
    require(SOURCE_REPO.is_dir(), f"Spring PetClinic checkout not found: {SOURCE_REPO}")
    require((SOURCE_REPO / "pom.xml").is_file(), "Pinned project checkout has no pom.xml.")
    EVAL_ROOT.mkdir(parents=True, exist_ok=True)

    source_before = git_snapshot(SOURCE_REPO)
    require(not source_before["status"], "PetClinic source checkout must start clean.")

    # B0/B1 Brownfield attach: the source repository remains outside Workspace/Instance.
    run([
        sys.executable, str(PRODUCT_ROOT / "pks.py"), "init",
        "--workspace", str(WORKSPACE),
        "--local-repo", f"app={SOURCE_REPO}",
        "--project-name", "Spring PetClinic",
        "--project-id", "spring-petclinic",
        "--non-interactive", "--yes",
    ], timeout=360)

    require((INSTANCE / ".pks" / "config.yaml").is_file(), "B0 did not create instance config.")
    require((INSTANCE / "project" / "PROFILE.yaml").is_file(), "B1 did not create project profile.")
    require((WORKSPACE / ".pks-workspace.yaml").is_file(), "Workspace pointer was not created.")
    require((WORKSPACE / "AGENTS.md").is_file(), "Workspace Agent entry was not created.")

    # Verify that B1 captured real project facts rather than only creating files.
    profile = yaml.safe_load((INSTANCE / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))
    languages = sorted({item.get("name") for item in profile["technology"]["languages"]})
    frameworks = sorted({item.get("name") for item in profile["technology"]["frameworks"]})
    backend_capability = profile["capabilities"].get("backend", {})
    require("java" in languages, f"B1 missed Java from the Maven manifest: {languages}")
    require("spring boot" in frameworks, f"B1 missed Spring Boot from the Maven manifest: {frameworks}")
    require(backend_capability.get("status") == "observed",
            f"B1 did not observe the backend capability: {backend_capability}")

    # Fixed entry diagnosis and product Runtime registration.
    run([sys.executable, str(PRODUCT_ROOT / "pks.py"), "agent", "check", "--workspace", str(WORKSPACE)])
    run([sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "check"])

    # This task deliberately omits backend/controller/API terms. Backend routing
    # must come from the B1 capability observed in the attached Spring project.
    profile_route = runtime_route(
        "修复 Owner / Pet 缺失资源错误：HTTP 500 应为 HTTP 404。",
        INSTANCE,
    )
    require(profile_route["role"]["primary"] == "backend",
            f"Project Profile backend capability was not used for routing: {profile_route['role']}")
    require(profile_route["role"]["source"] == "fallback",
            f"Profile-derived route should identify its source as capability fallback: {profile_route['role']}")

    first_route = runtime_route(FIRST_TASK, INSTANCE)
    require(first_route["task"]["type"] == "bug-incident", "P0 task was not classified as bug-incident.")
    require(first_route["role"]["primary"] == "backend", "P0 task was not routed to the backend role.")
    require(first_route["workflow"]["primary"] == "bug-workflow", "P0 task was not routed to BUG Workflow.")
    required = set(first_route["retrieval"]["required_domains"])
    require("backend" in required and "bugs-incidents" in required,
            f"Route omitted required backend/bug domains: {sorted(required)}")
    require(first_route["historical_discovery"]["bugs"]["status"] == "not_checked",
            "A first-time task without history intent should not trigger broad historical discovery.")

    # No-PKS-history control: same follow-up request, with no Instance available.
    control_route = runtime_route(FOLLOW_UP_TASK, None)
    control_history = control_route["historical_discovery"]["bugs"]
    require(control_history["status"] == "not_checked" and not control_history["candidates"],
            "No-Instance control unexpectedly returned PKS historical BUG records.")

    # With an initialized Instance but no matching record, history discovery
    # must run and return none (distinct from the no-Instance not_checked state).
    history_miss_route = runtime_route(FOLLOW_UP_TASK, INSTANCE)
    history_miss = history_miss_route["historical_discovery"]["bugs"]
    require(history_miss["status"] == "none" and not history_miss["candidates"],
            f"Fresh initialized Instance should return no historical BUG: {history_miss}")

    # Treatment: persist the reported issue as a first-class BUG, then start a fresh
    # Runtime invocation and ask the same follow-up question.
    run([
        sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "run", "bug", "intake",
        "--request", FIRST_TASK, "--confirmed-deviation",
    ])
    create_output = run([
        sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "run", "bug", "create",
        "--instance", str(INSTANCE),
        "--title", "Owner Pet Missing Resource Returns 500",
        "--slug", "owner-pet-missing-resource-500",
        "--severity", "P2",
        "--symptom", "Issue #2718 reports missing Owner or Pet lookups returning HTTP 500.",
        "--expected", "A missing Owner or Pet resource returns HTTP 404.",
        "--actual", "The current lookup paths can raise IllegalArgumentException or return null.",
        "--impact", "Invalid resource URLs are reported as server errors instead of not found.",
        "--repro", "GET /owners/{ownerId}/pets/new and GET /owners/{ownerId}/pets/{petId}/edit with missing IDs.",
        "--owner", "PKS P0 Evaluation",
        "--reporter", "Automated real-project evaluation",
        "--next-action", "Review all Owner and Pet lookup entry points and add not-found regression tests.",
        "--confirmed-deviation",
    ])
    match = re.search(r"BUG-[A-Z][A-Z0-9]*-\d{3,}", create_output)
    require(match is not None, "BUG Workflow did not report the created BUG ID.")
    bug_id = match.group(0)

    treatment_route = runtime_route(FOLLOW_UP_TASK, INSTANCE)
    treatment_history = treatment_route["historical_discovery"]["bugs"]
    require(treatment_history["status"] == "unique",
            f"PKS did not identify one historical BUG: {treatment_history}")
    require(treatment_history["candidates"][0]["id"] == bug_id,
            "PKS historical discovery returned a different BUG than the one created.")
    require(treatment_route["task"]["type"] == "bug-incident",
            "Follow-up issue was not routed as a recurring BUG.")

    # Create a second similar record in this isolated evaluation Instance. A
    # genuinely ambiguous history must not be silently reduced to an arbitrary ID.
    second_create_output = run([
        sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "run", "bug", "create",
        "--instance", str(INSTANCE),
        "--title", "Owner Pet Missing Resource Returns 500 - Alternate Candidate",
        "--slug", "owner-pet-missing-resource-500-alternate",
        "--severity", "P2",
        "--symptom", "Controlled second candidate for ambiguous historical discovery.",
        "--expected", "A missing Owner or Pet resource returns HTTP 404.",
        "--actual", "A similar missing-resource path returns HTTP 500.",
        "--impact", "The same missing-resource symptom may be tracked by more than one BUG.",
        "--repro", "GET a missing Owner or Pet resource.",
        "--owner", "PKS P0 Evaluation",
        "--reporter", "Automated real-project evaluation",
        "--next-action", "Compare both similar BUG records before choosing one.",
        "--confirmed-deviation",
    ])
    second_match = re.search(r"BUG-[A-Z][A-Z0-9]*-\\d{3,}", second_create_output)
    require(second_match is not None, "Second BUG candidate was not created.")
    second_bug_id = second_match.group(0)

    ambiguous_route = runtime_route(FOLLOW_UP_TASK, INSTANCE)
    ambiguous_history = ambiguous_route["historical_discovery"]["bugs"]
    ambiguous_ids = {item["id"] for item in ambiguous_history["candidates"]}
    require(ambiguous_history["status"] == "ambiguous" and len(ambiguous_ids) == 2,
            f"Multiple similar BUGs should remain ambiguous: {ambiguous_history}")
    require({bug_id, second_bug_id}.issubset(ambiguous_ids),
            f"Ambiguous discovery did not retain both BUG identities: {ambiguous_ids}")
    require(not ({bug_id, second_bug_id} & set(ambiguous_route["retrieval"]["exact_identifiers"])),
            "Ambiguous BUG discovery must not silently promote either ID to an exact identifier.")

    # Workflow integrity and complete Instance checks.
    run([
        sys.executable, str(PRODUCT_ROOT / "pks.py"), "runtime", "run", "bug", "integrity",
        "--instance", str(INSTANCE),
    ])
    run([
        sys.executable, str(PRODUCT_ROOT / "tools" / "quality" / "pks_check.py"),
        "all", "--instance", str(INSTANCE),
    ], timeout=360)

    source_after = git_snapshot(SOURCE_REPO)
    require(source_after == source_before,
            f"PKS changed the attached source repository: before={source_before}, after={source_after}")

    result = {
        "experiment": "PKS real-project P0 brownfield integration probe",
        "project": "spring-projects/spring-petclinic",
        "project_commit": source_before["head"],
        "workspace": str(WORKSPACE),
        "instance": str(INSTANCE),
        "scenario": "Issue #2718 missing Owner/Pet resource handling",
        "project_profile": {
            "languages": languages,
            "frameworks": frameworks,
            "backend_capability_status": backend_capability.get("status"),
        },
        "profile_only_routing": {
            "role": profile_route["role"]["primary"],
            "role_source": profile_route["role"]["source"],
        },
        "pks_initial_route": {
            "task_type": first_route["task"]["type"],
            "role": first_route["role"]["primary"],
            "workflow": first_route["workflow"]["primary"],
            "required_domains": first_route["retrieval"]["required_domains"],
            "fresh_history": first_route["historical_discovery"]["bugs"]["status"],
        },
        "no_pks_history_control": {
            "historical_discovery": control_history["status"],
            "candidate_count": len(control_history["candidates"]),
        },
        "initialized_instance_no_match_control": {
            "historical_discovery": history_miss["status"],
            "candidate_count": len(history_miss["candidates"]),
        },
        "pks_history_treatment": {
            "historical_discovery": treatment_history["status"],
            "candidate_count": len(treatment_history["candidates"]),
            "recovered_bug_id": bug_id,
            "recovered_path": treatment_history["candidates"][0]["path"],
        },
        "ambiguous_history_safety": {
            "status": ambiguous_history["status"],
            "candidate_ids": sorted(ambiguous_ids),
            "no_arbitrary_selection": not bool({bug_id, second_bug_id} & set(ambiguous_route["retrieval"]["exact_identifiers"])),
        },
        "source_repository_unchanged": source_before == source_after,
        "source_head_before": source_before["head"],
        "source_head_after": source_after["head"],
        "source_git_status_before": source_before["status"],
        "source_git_status_after": source_after["status"],
        "agent_harness_behavior": "NOT MEASURED: no WorkBuddy/Claude Code/Codex harness is available in this CI job.",
        "llm_tokens_and_wall_clock": "NOT MEASURED: this deterministic probe does not invoke an LLM.",
    }
    RESULT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("P0_RESULT=" + json.dumps(result, ensure_ascii=False), flush=True)
    print(f"Evaluation result written to: {RESULT_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"P0 evaluation FAILED: {exc}", file=sys.stderr, flush=True)
        raise
