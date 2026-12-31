# -*- coding: utf-8 -*-
"""初始化前路径预检模块边界与 CLI 兼容入口回归测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_precheck  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationPrecheckModuleTests(unittest.TestCase):
    def test_precheck_implementations_live_outside_the_cli_entrypoint(self):
        self.assertTrue(callable(pks_init_precheck.precheck_paths))
        self.assertTrue(callable(pks_init_precheck.workspace_quick_check))
        self.assertTrue(callable(pks_init_precheck.instance_quick_check))
        self.assertTrue(callable(pks_init_precheck.decide_agent_entry))
        for wrapper, delegate in (
            (pks.precheck_paths, "run_precheck_paths"),
            (pks.workspace_quick_check, "run_workspace_quick_check"),
            (pks.instance_quick_check, "run_instance_quick_check"),
            (pks.decide_agent_entry, "run_decide_agent_entry"),
        ):
            self.assertIn(delegate, wrapper.__code__.co_names)
            self.assertIn("globals", wrapper.__code__.co_names)

    def test_path_helpers_delegate_without_changing_public_signatures(self):
        child = Path("workspace") / "backend"
        parent = Path("workspace")
        with mock.patch.object(pks_init_precheck, "_is_within", return_value=True) as call:
            self.assertTrue(pks.is_within(child, parent))
        call.assert_called_once_with(child, parent)

        with mock.patch.object(pks_init_precheck, "_same_path", return_value=True) as call:
            self.assertTrue(pks.same_path(child, child))
        call.assert_called_once_with(child, child)

    def test_precheck_wrapper_passes_live_cli_context(self):
        plan = object()
        with mock.patch.object(
            pks_init_precheck, "run_precheck_paths", return_value=[]
        ) as call:
            self.assertEqual(pks.precheck_paths(plan), [])
        call.assert_called_once_with(plan, pks.__dict__)

    def test_workspace_quick_check_wrapper_preserves_keyword_options(self):
        workspace = Path("workspace")
        with mock.patch.object(
            pks_init_precheck, "run_workspace_quick_check", return_value=[]
        ) as call:
            self.assertEqual(
                pks.workspace_quick_check(
                    workspace, require_parent=True, allow_existing_contents=True
                ),
                [],
            )
        call.assert_called_once_with(
            workspace, pks.__dict__,
            require_parent=True, allow_existing_contents=True,
        )

    def test_instance_and_agent_entry_wrappers_delegate(self):
        workspace, instance = Path("workspace"), Path("instance")
        with mock.patch.object(
            pks_init_precheck, "run_instance_quick_check", return_value=[]
        ) as check:
            self.assertEqual(pks.instance_quick_check(workspace, instance), [])
        check.assert_called_once_with(workspace, instance, pks.__dict__)

        with mock.patch.object(
            pks_init_precheck, "run_decide_agent_entry",
            return_value=("AGENTS.md", "will_create"),
        ) as decide:
            self.assertEqual(
                pks.decide_agent_entry(workspace), ("AGENTS.md", "will_create")
            )
        decide.assert_called_once_with(workspace, pks.__dict__)

    def test_interactive_instance_path_wrapper_keeps_relative_path_rules(self):
        workspace = Path("workspace")
        with mock.patch.object(
            pks_init_precheck, "run_interactive_instance_path",
            return_value=workspace / "project-pks",
        ) as convert:
            result = pks.interactive_instance_path(
                "project-pks", workspace, local_mode=True
            )
        self.assertEqual(result, workspace / "project-pks")
        convert.assert_called_once_with(
            "project-pks", workspace, local_mode=True
        )

    def test_runtime_context_is_refreshed_and_incomplete_context_is_rejected(self):
        required = pks_init_precheck._CONTEXT_PATH_NAMES
        self.assertIn("STATE_DIRNAME", required)
        context = dict(pks.__dict__)
        sentinel = object()
        context["state_file"] = sentinel
        try:
            pks_init_precheck._bind_context(context, required)
            self.assertIs(pks_init_precheck.state_file, sentinel)
        finally:
            pks_init_precheck._bind_context(pks.__dict__, required)

        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_precheck._bind_context({}, required)

    def test_precheck_remains_read_only_and_allows_a_clean_new_workspace(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-precheck-") as temp:
            workspace = Path(temp) / "workspace"
            repository = SimpleNamespace(id="backend", target_name="backend")
            plan = SimpleNamespace(
                workspace=str(workspace),
                repositories=[repository],
                instance_dir=lambda: workspace / "project-pks",
                repo_final_dir=lambda item: workspace / item.target_name,
            )
            context = dict(pks.__dict__)
            context["state_file"] = lambda root: Path(root) / ".pks-init" / "state.json"
            context["nearest_existing_git_root"] = lambda _path: None
            context["product_git_root"] = lambda: None
            required = pks_init_precheck._CONTEXT_PATH_NAMES
            try:
                errors = pks_init_precheck.run_precheck_paths(plan, context)
            finally:
                pks_init_precheck._bind_context(pks.__dict__, required)
            self.assertEqual(errors, [])
            self.assertFalse(workspace.exists())

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_precheck.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_precheck.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_precheck.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_precheck_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
