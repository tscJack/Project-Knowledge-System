# -*- coding: utf-8 -*-
"""初始化展示模块边界与 CLI 兼容入口回归测试。"""
from __future__ import annotations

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
import pks_init_display  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationDisplayModuleTests(unittest.TestCase):
    def test_render_implementations_live_outside_the_cli_entrypoint(self):
        self.assertTrue(callable(pks_init_display.render_plan))
        self.assertTrue(callable(pks_init_display.render_initialization_result))
        self.assertTrue({"run_render_plan", "globals"}.issubset(
            set(pks.render_plan.__code__.co_names)
        ))
        self.assertTrue({"run_render_initialization_result", "globals"}.issubset(
            set(pks.render_initialization_result.__code__.co_names)
        ))

    def test_plan_wrapper_delegates_with_live_cli_context(self):
        plan = object()
        with mock.patch.object(
            pks_init_display, "run_render_plan", return_value="rendered plan"
        ) as render:
            result = pks.render_plan(plan, "AGENTS.md", "will_create", [], False)
        self.assertEqual(result, "rendered plan")
        render.assert_called_once_with(
            plan, "AGENTS.md", "will_create", [], False, pks.__dict__
        )

    def test_result_wrapper_delegates_with_live_cli_context(self):
        plan = object()
        with mock.patch.object(
            pks_init_display, "run_render_initialization_result"
        ) as render:
            pks.render_initialization_result(
                plan,
                "none",
                source_mode="远端仓库 Clone",
                overall_status="ready_for_first_task",
                repositories=[],
                stage_results={"B0": "completed", "B1": "completed"},
                counts={"passed": 1, "failed": 0, "skipped": 0, "blocked": 0},
                validation_ok=True,
                check_ok=True,
                source_integrity_ok=True,
                source_integrity_detail="",
                agent_entry_status="created",
                claude_entry_status="created",
            )
        self.assertIs(render.call_args.args[0], plan)
        self.assertEqual(render.call_args.args[1], "none")
        self.assertIs(render.call_args.args[2], pks.__dict__)
        self.assertEqual(render.call_args.kwargs["success"], True)

    def test_runtime_context_is_refreshed_for_each_render_dispatch(self):
        original_out = pks.out
        sentinel = object()
        context = dict(pks.__dict__)
        context["out"] = sentinel
        try:
            pks_init_display._bind_context(context)
            self.assertIs(pks_init_display.out, sentinel)
        finally:
            pks_init_display._bind_context(pks.__dict__)
        self.assertIs(pks_init_display.out, original_out)

    def test_incomplete_runtime_context_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_display._bind_context({})

    def test_direct_cli_dry_run_uses_extracted_plan_renderer(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-display-") as temp:
            workspace = Path(temp) / "workspace"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PRODUCT_ROOT / "pks.py"),
                    "init",
                    "--workspace",
                    str(workspace),
                    "--app",
                    "https://github.com/example/demo.git",
                    "--non-interactive",
                    "--yes",
                    "--dry-run",
                ],
                cwd=PRODUCT_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=30,
            )
        self.assertEqual(completed.returncode, pks.EXIT_OK, completed.stdout + completed.stderr)
        self.assertIn("三、初始化计划", completed.stdout)
        self.assertIn("代码仓库", completed.stdout)
        self.assertIn("dry-run", completed.stdout)
        self.assertFalse(workspace.exists())
        for internal_phase_term in ("B0", "B1", "B2", "staging"):
            self.assertNotIn(internal_phase_term, completed.stdout)

    def test_module_is_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_display.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_display.py", PRODUCT_RUNTIME_REQUIRED_FILES)


if __name__ == "__main__":
    unittest.main()
