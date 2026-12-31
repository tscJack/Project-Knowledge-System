# -*- coding: utf-8 -*-
"""Initialization state module boundary, atomic-write, and hook compatibility tests."""
from __future__ import annotations

import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_state  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationStateModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pks-init-state-")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)

    def test_compatibility_wrappers_preserve_original_signatures(self):
        expected = {
            "state_dir": ["workspace"],
            "state_file": ["workspace"],
            "load_state": ["workspace"],
            "save_state": ["workspace", "state"],
            "transition": ["workspace", "state", "phase", "note"],
            "set_repo_status": ["workspace", "state", "rid", "status", "fields"],
            "new_state": ["plan", "entry_status"],
        }
        dispatches = {
            "state_dir": "run_state_dir",
            "state_file": "run_state_file",
            "load_state": "run_load_state",
            "save_state": "run_save_state",
            "transition": "run_transition",
            "set_repo_status": "run_set_repo_status",
            "new_state": "run_new_state",
        }
        for name, parameters in expected.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_state, name)))
                actual = list(inspect.signature(getattr(pks, name)).parameters)
                self.assertEqual(actual, parameters)
                self.assertIn(
                    dispatches[name], getattr(pks, name).__code__.co_names
                )
        self.assertTrue(
            getattr(pks.save_state, "__pks_init_state_compat__", False)
        )

    def test_wrappers_forward_live_context_and_arguments(self):
        state = {"phase": "planned", "repositories": []}
        plan = object()
        cases = (
            ("run_state_dir", (self.workspace, pks.__dict__),
             lambda: pks.state_dir(self.workspace)),
            ("run_state_file", (self.workspace, pks.__dict__),
             lambda: pks.state_file(self.workspace)),
            ("run_load_state", (self.workspace, pks.__dict__),
             lambda: pks.load_state(self.workspace)),
            ("run_save_state", (self.workspace, state, pks.__dict__),
             lambda: pks.save_state(self.workspace, state)),
            ("run_transition", (self.workspace, state, "cloning", "note", pks.__dict__),
             lambda: pks.transition(self.workspace, state, "cloning", "note")),
            ("run_set_repo_status",
             (self.workspace, state, "backend", "placed",
              {"last_error_code": None}, pks.__dict__),
             lambda: pks.set_repo_status(
                 self.workspace, state, "backend", "placed", last_error_code=None
             )),
            ("run_new_state", (plan, "will_create", pks.__dict__),
             lambda: pks.new_state(plan, "will_create")),
        )
        returns = {
            "run_state_dir": self.workspace / pks.STATE_DIRNAME,
            "run_state_file": self.workspace / pks.STATE_DIRNAME / "state.json",
            "run_load_state": None,
            "run_save_state": None,
            "run_transition": None,
            "run_set_repo_status": None,
            "run_new_state": "created",
        }
        for name, expected, invoke in cases:
            with self.subTest(dispatch=name), mock.patch.object(
                pks_init_state, name, return_value=returns[name]
            ) as dispatch:
                self.assertEqual(invoke(), returns[name])
                dispatch.assert_called_once_with(*expected)

    def test_context_refreshes_runtime_hooks_and_rejects_incomplete_context(self):
        context = dict(pks.__dict__)
        sentinel = object()
        context["now_iso"] = sentinel
        pks_init_state._bind_context(context)
        self.assertIs(pks_init_state.now_iso, sentinel)
        pks_init_state._bind_context(pks.__dict__)
        self.assertIs(pks_init_state.now_iso, pks.now_iso)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_state._bind_context({})

    def test_state_paths_and_missing_state_keep_the_existing_contract(self):
        expected_dir = self.workspace / pks.STATE_DIRNAME
        self.assertEqual(pks.state_dir(self.workspace), expected_dir)
        self.assertEqual(pks.state_file(self.workspace), expected_dir / "state.json")
        self.assertIsNone(pks.load_state(self.workspace))

    def test_corrupt_state_is_blocked_and_not_taken_over(self):
        path = pks.state_file(self.workspace)
        path.parent.mkdir(parents=True)
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(pks.SystemExitWithCode) as raised:
            pks.load_state(self.workspace)
        self.assertEqual(raised.exception.code, pks.EXIT_BLOCKED)
        self.assertIn("不可信状态", raised.exception.message)
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_atomic_replace_failure_keeps_previous_state_unchanged(self):
        state = {
            "schema_version": 1, "run_id": "run-atomic",
            "phase": "planned", "repositories": [], "transitions": [],
        }
        pks.save_state(self.workspace, state)
        path = pks.state_file(self.workspace)
        before = path.read_text(encoding="utf-8")

        with mock.patch.object(pks.os, "replace", side_effect=OSError("disk full")):
            state["phase"] = "completed"
            with self.assertRaisesRegex(OSError, "disk full"):
                pks.save_state(self.workspace, state)

        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(list(path.parent.glob(".state.json.tmp.*")), [])

    def test_transition_and_repository_status_preserve_save_state_mock_hook(self):
        state = {
            "schema_version": 1,
            "run_id": "run-hook",
            "phase": "planned",
            "repositories": [{"id": "backend", "status": "planned"}],
            "transitions": [],
        }
        with mock.patch.object(pks, "save_state") as save_hook:
            pks.transition(self.workspace, state, "cloning", "transition note")
            save_hook.assert_called_once_with(self.workspace, state)
            save_hook.reset_mock()

            pks.set_repo_status(
                self.workspace, state, "backend", "placed",
                final_path="backend", last_error_code=None,
            )
            save_hook.assert_called_once_with(self.workspace, state)

        self.assertEqual(state["phase"], "cloning")
        self.assertEqual(state["repositories"][0]["status"], "placed")
        self.assertEqual(state["repositories"][0]["final_path"], "backend")
        self.assertEqual(len(state["transitions"]), 2)

    def test_transition_persists_sanitized_note_and_state_timestamp(self):
        state = {
            "schema_version": 1, "run_id": "run-transition",
            "phase": "planned", "repositories": [], "transitions": [],
        }
        with mock.patch.object(pks, "now_iso", return_value="2026-12-31T00:00:00"), \
             mock.patch.object(pks, "sanitize_git_output", return_value="sanitized"):
            pks.transition(self.workspace, state, "cloning", "sensitive note")

        stored = pks.load_state(self.workspace)
        self.assertEqual(stored["phase"], "cloning")
        self.assertEqual(stored["transitions"][0]["note"], "sanitized")
        self.assertEqual(stored["transitions"][0]["at"], "2026-12-31T00:00:00")
        self.assertEqual(stored["updated_at"], "2026-12-31T00:00:00")

    def test_new_state_preserves_schema_plan_snapshot_and_repository_defaults(self):
        plan = pks.InitPlan(
            project_name="Demo",
            project_id="demo",
            workspace=str(self.workspace),
            instance_name=pks.INSTANCE_NAME,
            repositories=[
                pks.RepositorySpec(
                    id="backend",
                    clone_url="https://user:secret@example.com/acme/backend.git",
                    target_name="backend",
                    branch="release",
                ),
                pks.RepositorySpec(
                    id="frontend",
                    clone_url="https://example.com/acme/frontend.git",
                    target_name="frontend",
                ),
            ],
            instance_path=str(self.workspace / "external-instance"),
        )
        with mock.patch.object(pks, "now_iso", return_value="2026-12-31T00:00:00"):
            state = pks.new_state(plan, "will_create")

        self.assertEqual(state["schema_version"], 1)
        self.assertEqual(state["phase"], "planned")
        self.assertEqual(state["plan_hash"], plan.plan_hash())
        self.assertEqual(state["plan_snapshot"], plan.canonical())
        self.assertEqual(state["workspace"], str(self.workspace.resolve()))
        self.assertEqual(state["instance_path"], str(plan.instance_dir().resolve()))
        self.assertEqual(state["created_at"], "2026-12-31T00:00:00")
        self.assertEqual(
            [repo["id"] for repo in state["repositories"]], ["backend", "frontend"]
        )
        self.assertEqual(state["repositories"][0]["branch"], "release")
        self.assertIsNone(state["repositories"][1]["branch"])
        self.assertNotIn("secret", json.dumps(state, ensure_ascii=False))
        self.assertEqual(state["b0_status"], "not_started")
        self.assertEqual(state["b1_status"], "not_started")
        self.assertEqual(state["agent_entry_status"], "will_create")

    def test_module_is_registered_as_required_product_and_runtime_asset(self):
        self.assertIn("pks_core/pks_init_state.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_state.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_state.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_state_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
