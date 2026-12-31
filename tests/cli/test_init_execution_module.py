# -*- coding: utf-8 -*-
"""Initialization execution module boundary and compatibility tests."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_execution  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationExecutionModuleTests(unittest.TestCase):
    def test_compatibility_wrappers_preserve_original_signatures(self):
        signatures = {
            "_print_subprocess_output": ["text", "verbose", "stream_name", "label"],
            "run_b0": ["plan", "entry", "verbose"],
            "_print_b1_compact_summary": ["output_text"],
            "run_b1": ["plan", "project_name", "verbose"],
            "final_verification": ["plan", "entry_status", "details"],
            "parse_check_summary": ["summary"],
            "print_failure_summary": [
                "state", "stage", "repo", "command", "reason",
                "suggestion", "raw", "verbose",
            ],
        }
        module_dispatches = {
            "_print_subprocess_output": "run_print_subprocess_output",
            "run_b0": "run_b0",
            "_print_b1_compact_summary": "run_print_b1_compact_summary",
            "run_b1": "run_b1",
            "final_verification": "run_final_verification",
            "parse_check_summary": "run_parse_check_summary",
            "print_failure_summary": "run_print_failure_summary",
        }
        for name, expected in signatures.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_execution, module_dispatches[name])))
                self.assertTrue(callable(getattr(pks, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    expected,
                )
        self.assertTrue(getattr(
            pks._print_subprocess_output, "__pks_init_execution_compat__", False
        ))
        self.assertTrue(getattr(
            pks._print_b1_compact_summary, "__pks_init_execution_compat__", False
        ))

    def test_wrappers_forward_the_live_cli_context(self):
        plan, state, details = object(), {}, []
        cases = (
            ("run_print_subprocess_output",
             ("raw", True, "stderr", "B0 ", pks.__dict__),
             lambda: pks._print_subprocess_output("raw", True, "stderr", "B0 ")),
            ("run_b0", (plan, "AGENTS.md", True, pks.__dict__),
             lambda: pks.run_b0(plan, "AGENTS.md", True)),
            ("run_print_b1_compact_summary", ("summary", pks.__dict__),
             lambda: pks._print_b1_compact_summary("summary")),
            ("run_b1", (plan, "Demo", True, pks.__dict__),
             lambda: pks.run_b1(plan, "Demo", True)),
            ("run_final_verification", (plan, "created", details, pks.__dict__),
             lambda: pks.final_verification(plan, "created", details)),
            ("run_parse_check_summary", ("汇总：通过=2", pks.__dict__),
             lambda: pks.parse_check_summary("汇总：通过=2")),
        )
        for function, expected, invoke in cases:
            with self.subTest(function=function), mock.patch.object(
                pks_init_execution, function, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

        with mock.patch.object(
            pks_init_execution, "run_print_failure_summary"
        ) as dispatch:
            pks.print_failure_summary(
                state, stage="B0", repo="backend", command="install",
                reason="failed", suggestion="resume", raw="trace", verbose=True,
            )
        dispatch.assert_called_once_with(
            state, stage="B0", repo="backend", command="install",
            reason="failed", suggestion="resume", raw="trace", verbose=True,
            context=pks.__dict__,
        )

    def test_runtime_context_refresh_and_incomplete_context_fail_closed(self):
        required = set(pks_init_execution._CONTEXT_NAMES) | set(
            pks_init_execution._HOOK_NAMES
        )
        self.assertEqual(sorted(required - set(pks.__dict__)), [])
        original_out = pks.out
        sentinel = object()
        context = dict(pks.__dict__)
        context["out"] = sentinel
        try:
            pks_init_execution._bind_context(context)
            self.assertIs(pks_init_execution.out, sentinel)
        finally:
            pks_init_execution._bind_context(pks.__dict__)
        self.assertIs(pks_init_execution.out, original_out)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_execution._bind_context({})

    def test_b0_uses_legacy_output_mock_without_recursive_dispatch(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-execution-") as temp:
            class Plan:
                workspace = temp
                repositories = []
                def instance_dir(self):
                    return Path(temp) / "project-pks"

            completed = subprocess.CompletedProcess(
                args=["b0_install.py"], returncode=0, stdout="B0 output", stderr=""
            )
            with mock.patch.object(pks, "_print_subprocess_output") as output_hook, \
                 mock.patch.object(pks.subprocess, "run", return_value=completed):
                result = pks.run_b0(Plan(), "AGENTS.md")
            self.assertEqual(result, (0, "completed"))
            output_hook.assert_called_once_with("B0 output", False, "stdout", "B0 ")

    def test_b1_uses_legacy_output_and_summary_mocks(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-execution-") as temp:
            class Plan:
                project_id = "demo"
                def instance_dir(self):
                    return Path(temp) / "project-pks"

            completed = subprocess.CompletedProcess(
                args=["b1_profile.py"], returncode=0, stdout="B1 summary", stderr=""
            )
            with mock.patch.object(pks, "_print_subprocess_output") as output_hook, \
                 mock.patch.object(pks, "_print_b1_compact_summary") as summary_hook, \
                 mock.patch.object(pks.subprocess, "run", return_value=completed):
                result = pks.run_b1(Plan(), "Demo")
            self.assertEqual(result, 0)
            output_hook.assert_called_once_with("B1 summary", False, "stdout", "B1 ")
            summary_hook.assert_called_once_with("B1 summary")

    def test_check_summary_parser_keeps_chinese_and_english_formats(self):
        self.assertEqual(
            pks.parse_check_summary("汇总：通过=4 失败=1 跳过=2 阻断=3"),
            {"passed": 4, "failed": 1, "skipped": 2, "blocked": 3},
        )
        self.assertEqual(
            pks.parse_check_summary("SUMMARY: Passed=5 Failed=0 Skipped=1 Blocked=0"),
            {"passed": 5, "failed": 0, "skipped": 1, "blocked": 0},
        )

    def test_branch_failure_shows_candidate_and_exact_resume_command(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-recovery-") as temp:
            workspace = Path(temp).resolve()
            state = {
                "workspace": str(workspace),
                "repositories": [{
                    "id": "app",
                    "branch": "test-nt-nb",
                    "last_error_kind": "branch_not_found",
                }],
            }
            with mock.patch.object(pks, "out") as output:
                pks.print_failure_summary(
                    state,
                    stage="远端仓库验证",
                    repo="app",
                    reason="远端仓库不存在指定分支：test-nt-nb",
                    suggestion="请检查仓库地址和分支名称。",
                    raw="prod-jsy-nj\ntest-nt-nj\ntest-nj-kb",
                )

            rendered = "\n".join(
                str(call.args[0]) for call in output.call_args_list
            )
            self.assertIn("test-nt-nj", rendered)
            self.assertIn("--resume --repo-branch \"app=BRANCH_NAME\"", rendered)
            self.assertIn("--repo-branch \"app=test-nt-nj\"", rendered)
            self.assertIn(str((PRODUCT_ROOT / "pks.py").resolve()), rendered)
            self.assertIn("不会删除或覆盖已有目录", rendered)
            self.assertIn("下一步操作", rendered)

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_execution.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_execution.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_execution.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_execution_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
