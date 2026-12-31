# -*- coding: utf-8 -*-
"""Regression tests for the extracted Agent Entry Check CLI boundary."""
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
import pks_agent_check
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES


class AgentCheckCliModuleTests(unittest.TestCase):
    def test_command_implementation_lives_outside_the_entrypoint(self):
        self.assertTrue(callable(pks_agent_check.cmd_agent_check))
        self.assertTrue({"pks_agent_check", "run", "globals"}.issubset(
            set(pks.cmd_agent_check.__code__.co_names)
        ))

    def test_entrypoint_delegates_with_live_runtime_context(self):
        args = object()
        with mock.patch.object(pks_agent_check, "run", return_value=37) as run:
            self.assertEqual(pks.cmd_agent_check(args), 37)
        run.assert_called_once_with(args, pks.__dict__)

    def test_runtime_context_is_refreshed_for_each_dispatch(self):
        original = pks.validate_against
        sentinel = object()
        context = dict(pks.__dict__)
        context["validate_against"] = sentinel
        try:
            pks_agent_check._bind_context(context)
            self.assertIs(pks_agent_check.validate_against, sentinel)
        finally:
            pks_agent_check._bind_context(pks.__dict__)
        self.assertIs(pks_agent_check.validate_against, original)

    def test_direct_python_entrypoint_runs_agent_check_without_duplicate_pks_import(self):
        with tempfile.TemporaryDirectory(prefix="pks-agent-check-main-") as workspace:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PRODUCT_ROOT / "pks.py"),
                    "agent",
                    "check",
                    "--workspace",
                    workspace,
                ],
                cwd=PRODUCT_ROOT,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=30,
            )
        self.assertEqual(completed.returncode, pks.EXIT_BLOCKED, completed.stdout + completed.stderr)
        self.assertIn("Agent 入口检查（只读）", completed.stdout)
        self.assertIn("Workspace 指针", completed.stdout)

    def test_incomplete_runtime_context_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_agent_check._bind_context({})

    def test_module_is_declared_as_a_required_product_runtime_file(self):
        self.assertIn("pks_core/pks_agent_check.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_agent_check.py", PRODUCT_RUNTIME_REQUIRED_FILES)


if __name__ == "__main__":
    unittest.main()
