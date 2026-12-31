# -*- coding: utf-8 -*-
"""Initialization wizard module boundary and compatibility tests."""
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
import pks_init_wizard  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationWizardModuleTests(unittest.TestCase):
    def test_compatibility_wrappers_preserve_original_signatures(self):
        signatures = {
            "_run_with_wizard_navigation": ["context", "callback", "args", "kwargs"],
            "_snapshot_init_wizard_args": ["args"],
            "_restore_init_wizard_args": ["args", "snapshot"],
            "show_wizard_navigation_hint": [],
            "show_wizard_path_hint": ["prompt"],
            "ask_input": ["prompt"],
            "collect_repos_from_args": ["args"],
            "ask_branch": ["prompt", "rid"],
            "wizard_default_paths": ["args"],
            "local_init_workspace_default": [],
            "ask_remote_repository_topology": [],
            "ask_required_remote_url": ["label", "repository_id", "args"],
            "collect_remote_repository_inputs": [
                "args", "title", "prompt", "description", "require_at_least_one"
            ],
            "edit_project_settings_before_repository_step": ["args", "prompt_source_mode"],
            "reset_wizard_repository_inputs": ["args"],
            "_wizard_collect_impl": ["args", "prompt_source_mode"],
            "wizard_collect": ["args", "prompt_source_mode"],
            "remote_repository_conflict": ["rid", "clean_url", "args"],
            "ask_url": ["prompt", "repo_id", "args"],
            "_ask_plan_review_action_impl": [],
            "ask_plan_review_action": [],
            "pin_plan_values": ["args", "plan"],
            "edit_project_settings_interactive": ["args", "plan", "local_mode"],
            "edit_remote_repositories_interactive": ["args", "plan"],
            "edit_local_repositories_interactive": ["args", "plan"],
        }
        for name, expected in signatures.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_wizard, name)))
                self.assertTrue(callable(getattr(pks, name)))
                actual = list(inspect.signature(getattr(pks, name)).parameters)
                self.assertEqual(actual, expected)
        self.assertIs(pks.WizardBackToProject, pks_init_wizard.WizardBackToProject)
        self.assertIs(pks.WizardBackToPlan, pks_init_wizard.WizardBackToPlan)

    def test_existing_pks_input_mock_hook_is_used_inside_wizard_module(self):
        with mock.patch.object(pks, "ask_input", return_value="2") as ask, \
             mock.patch.object(pks, "out"):
            self.assertEqual(pks.ask_remote_repository_topology(), "split")
        ask.assert_called_once()

    def test_real_input_path_does_not_reenter_compatibility_wrapper(self):
        with mock.patch("builtins.input", return_value="2") as terminal_input, \
             mock.patch.object(pks, "out"):
            self.assertEqual(pks.ask_remote_repository_topology(), "split")
        terminal_input.assert_called_once()

    def test_dispatch_wrappers_forward_the_live_pks_context(self):
        callbacks_args = object()
        callbacks = (
            ("run_ask_remote_repository_topology", (pks.__dict__,),
             lambda: pks.ask_remote_repository_topology()),
            ("run_local_init_workspace_default", (pks.__dict__,),
             lambda: pks.local_init_workspace_default()),
            ("run_collect_repos_from_args", (callbacks_args, pks.__dict__),
             lambda: pks.collect_repos_from_args(callbacks_args)),
        )
        for function, expected, invoke in callbacks:
            with self.subTest(function=function), mock.patch.object(
                pks_init_wizard, function, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_navigation_state_is_restored_after_nested_or_failed_callback(self):
        original = (
            pks._WIZARD_NAVIGATION_CONTEXT,
            pks._WIZARD_NAVIGATION_HINT_SHOWN,
            pks._WIZARD_PATH_HINT_SHOWN,
        )
        pks._WIZARD_NAVIGATION_CONTEXT = "outer"
        pks._WIZARD_NAVIGATION_HINT_SHOWN = True
        pks._WIZARD_PATH_HINT_SHOWN = False
        try:
            def fail():
                self.assertEqual(pks._WIZARD_NAVIGATION_CONTEXT, "repositories")
                raise ValueError("expected test failure")

            with self.assertRaisesRegex(ValueError, "expected test failure"):
                pks._run_with_wizard_navigation("repositories", fail)
            self.assertEqual(
                (
                    pks._WIZARD_NAVIGATION_CONTEXT,
                    pks._WIZARD_NAVIGATION_HINT_SHOWN,
                    pks._WIZARD_PATH_HINT_SHOWN,
                ),
                ("outer", True, False),
            )
        finally:
            (
                pks._WIZARD_NAVIGATION_CONTEXT,
                pks._WIZARD_NAVIGATION_HINT_SHOWN,
                pks._WIZARD_PATH_HINT_SHOWN,
            ) = original
            pks_init_wizard._bind_context(pks.__dict__)

    def test_snapshot_restore_remains_a_deep_copy(self):
        args = type("Args", (), {})()
        args.settings = {"nested": ["before"]}
        snapshot = pks._snapshot_init_wizard_args(args)
        args.settings["nested"].append("mutated")
        pks._restore_init_wizard_args(args, snapshot)
        self.assertEqual(args.settings, {"nested": ["before"]})

    def test_live_context_refresh_and_incomplete_context_fail_closed(self):
        missing = sorted(
            (set(pks_init_wizard._CONTEXT_NAMES) | {"ask_input"})
            - set(pks.__dict__)
        )
        self.assertEqual(missing, [])
        original_status = pks._status
        context = dict(pks.__dict__)
        sentinel = lambda *_args, **_kwargs: None
        context["_status"] = sentinel
        try:
            pks_init_wizard._bind_context(context)
            self.assertIs(pks_init_wizard._status, sentinel)
        finally:
            pks_init_wizard._bind_context(pks.__dict__)
        self.assertIs(pks_init_wizard._status, original_status)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_wizard._bind_context({})

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_wizard.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_wizard.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_wizard.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_wizard_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
