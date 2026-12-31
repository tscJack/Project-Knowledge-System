# -*- coding: utf-8 -*-
"""Initialization orchestrator module boundary and compatibility tests."""
from __future__ import annotations

import inspect
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_orchestrator  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationOrchestratorModuleTests(unittest.TestCase):
    def test_execute_plan_compatibility_signature_and_dispatch_are_preserved(self):
        expected = ["plan", "entry", "state", "project_name", "verbose"]
        self.assertTrue(callable(pks_init_orchestrator.execute_plan))
        self.assertEqual(
            list(inspect.signature(pks.execute_plan).parameters), expected
        )
        self.assertIn(
            "run_execute_plan", pks.execute_plan.__code__.co_names
        )

    def test_wrapper_forwards_live_context_and_arguments(self):
        plan, state = object(), {"phase": "planned"}
        with mock.patch.object(
            pks_init_orchestrator, "run_execute_plan", return_value=37
        ) as dispatch:
            result = pks.execute_plan(plan, "AGENTS.md", state, "Demo", True)
        self.assertEqual(result, 37)
        dispatch.assert_called_once_with(
            plan, "AGENTS.md", state, "Demo", True, pks.__dict__
        )

    def test_context_binding_refreshes_live_compatibility_hooks(self):
        context = dict(pks.__dict__)
        sentinel = object()
        context["_status"] = sentinel
        pks_init_orchestrator._bind_context(context)
        self.assertIs(pks_init_orchestrator._status, sentinel)
        pks_init_orchestrator._bind_context(pks.__dict__)
        self.assertIs(pks_init_orchestrator._status, pks._status)

    def test_incomplete_context_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_orchestrator._bind_context({})

    def test_orchestrator_is_registered_as_a_runtime_asset(self):
        self.assertIn(
            "pks_core/pks_init_orchestrator.py", pks.REQUIRED_PRODUCT_FILES
        )
        self.assertIn(
            "pks_core/pks_init_orchestrator.py", PRODUCT_RUNTIME_REQUIRED_FILES
        )
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn(
            "pks_core/pks_init_orchestrator.py", manifest["runtime_scripts"]
        )
        self.assertIn(
            "tests/cli/test_init_orchestrator_module.py", manifest["tests"]
        )


if __name__ == "__main__":
    unittest.main()
