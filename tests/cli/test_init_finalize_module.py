# -*- coding: utf-8 -*-
"""Initialization finalization module boundary and safety regression tests."""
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
import pks_init_finalize  # noqa: E402
import yaml  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES, build_workspace_pointer  # noqa: E402


class InitializationFinalizeModuleTests(unittest.TestCase):
    def test_compatibility_wrappers_preserve_original_signatures(self):
        expected = {
            "finalize_agent_entry": ["plan", "state", "verbose"],
            "update_workspace_pointer": ["workspace", "project_id", "agent_entry_status"],
            "cleanup_run_state": ["workspace", "state"],
        }
        dispatches = {
            "finalize_agent_entry": "run_finalize_agent_entry",
            "update_workspace_pointer": "run_update_workspace_pointer",
            "cleanup_run_state": "run_cleanup_run_state",
        }
        for name, parameters in expected.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_finalize, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    parameters,
                )
                self.assertIn(
                    dispatches[name], getattr(pks, name).__code__.co_names
                )

    def test_wrappers_forward_live_context_and_original_arguments(self):
        plan, state = object(), {"run_id": "run-1"}
        workspace = Path("workspace")
        cases = (
            ("run_finalize_agent_entry", (plan, state, True, pks.__dict__),
             lambda: pks.finalize_agent_entry(plan, state, True)),
            ("run_update_workspace_pointer",
             (workspace, "project", "created", pks.__dict__),
             lambda: pks.update_workspace_pointer(workspace, "project", "created")),
            ("run_cleanup_run_state", (workspace, state, pks.__dict__),
             lambda: pks.cleanup_run_state(workspace, state)),
        )
        for name, expected, invoke in cases:
            with self.subTest(dispatch=name), mock.patch.object(
                pks_init_finalize, name, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_context_binding_refreshes_current_cli_hooks_and_fails_closed(self):
        context = dict(pks.__dict__)
        sentinel = object()
        context["_status"] = sentinel
        pks_init_finalize._bind_context(context)
        self.assertIs(pks_init_finalize._status, sentinel)
        pks_init_finalize._bind_context(pks.__dict__)
        self.assertIs(pks_init_finalize._status, pks._status)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_finalize._bind_context({})

    def test_finalize_preserves_existing_claude_file_and_updates_workspace_pointer(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-finalize-") as temp:
            workspace = Path(temp)
            (workspace / "AGENTS.md").write_text("PKS entry", encoding="utf-8")
            claude = workspace / "CLAUDE.md"
            claude.write_text("user-owned CLAUDE content", encoding="utf-8")
            pointer = build_workspace_pointer(
                workspace, workspace / "project-pks", project_id="old-project"
            )
            (workspace / ".pks-workspace.yaml").write_text(
                yaml.safe_dump(pointer, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )

            class Plan:
                project_id = "new-project"
                def __init__(self, workspace_path):
                    self.workspace = str(workspace_path)

            state = {"run_id": "run-finalize", "agent_entry_status": "already_linked"}
            with mock.patch.object(pks, "agent_entry_is_linked", return_value=True):
                pks.finalize_agent_entry(Plan(workspace), state)

            self.assertEqual(claude.read_text(encoding="utf-8"), "user-owned CLAUDE content")
            self.assertEqual(state["agent_entry_status"], "already_linked")
            self.assertEqual(state["claude_entry_status"], "preserved_existing")
            updated_pointer = yaml.safe_load(
                (workspace / ".pks-workspace.yaml").read_text(encoding="utf-8")
            )
            self.assertEqual(updated_pointer["project_id"], "new-project")
            self.assertEqual(updated_pointer["agent_entry_status"], "already_linked")
            persisted = json.loads(
                (workspace / ".pks-init" / "state.json").read_text(encoding="utf-8")
            )
            self.assertEqual(persisted["run_id"], "run-finalize")

    def test_cleanup_rejects_foreign_run_without_deleting_anything(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-finalize-") as temp:
            workspace = Path(temp)
            state_dir = pks.state_dir(workspace)
            state_dir.mkdir(parents=True)
            state_file = pks.state_file(workspace)
            state_file.write_text(json.dumps({"run_id": "other-run"}), encoding="utf-8")
            staging = pks.staging_root_for(workspace, "requested-run")
            staging.mkdir(parents=True)
            marker = staging / "keep.txt"
            marker.write_text("keep", encoding="utf-8")

            ok, detail = pks.cleanup_run_state(workspace, {"run_id": "requested-run"})

            self.assertFalse(ok)
            self.assertIn("run_id", detail)
            self.assertTrue(state_file.is_file())
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_cleanup_removes_only_current_run_assets_and_preserves_backups(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-finalize-") as temp:
            workspace = Path(temp)
            state_dir = pks.state_dir(workspace)
            state_dir.mkdir(parents=True)
            state_file = pks.state_file(workspace)
            state_file.write_text(json.dumps({"run_id": "current-run"}), encoding="utf-8")
            backup = state_dir / "state-backup.json"
            backup.write_text('{"run_id":"older-run"}', encoding="utf-8")
            staging = pks.staging_root_for(workspace, "current-run")
            staging.mkdir(parents=True)
            (staging / "tracked.txt").write_text("owned", encoding="utf-8")

            ok, detail = pks.cleanup_run_state(workspace, {"run_id": "current-run"})

            self.assertTrue(ok)
            self.assertIn("保留未授权删除", detail)
            self.assertFalse(staging.exists())
            self.assertFalse(state_file.exists())
            self.assertEqual(backup.read_text(encoding="utf-8"), '{"run_id":"older-run"}')
            self.assertTrue(state_dir.is_dir())

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_finalize.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_finalize.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_finalize.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_finalize_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
