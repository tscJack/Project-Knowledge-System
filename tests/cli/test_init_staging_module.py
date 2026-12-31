# -*- coding: utf-8 -*-
"""Initialization staging module boundary and compatibility tests."""
from __future__ import annotations

import inspect
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "scripts"))

import pks  # noqa: E402
import pks_init_staging  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationStagingModuleTests(unittest.TestCase):
    def test_staging_implementations_live_outside_cli_and_signatures_are_preserved(self):
        signatures = {
            "staging_root_for": ["workspace", "run_id"],
            "git_remote_url": ["repo"],
            "has_gitmodules": ["repo"],
            "normalize_remote_for_compare": ["url"],
            "git_head": ["repo"],
            "git_tracked_count": ["repo"],
            "git_operation_in_progress": ["repo"],
            "probe_staging": ["rstate", "planned_remote", "final", "empty_ok"],
            "place_staging": ["plan", "rstate", "spec", "workspace"],
            "b0_placement_gate": ["plan", "state"],
        }
        for name, expected_parameters in signatures.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_staging, name)))
                self.assertTrue(callable(getattr(pks, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    expected_parameters,
                )
                self.assertIn(
                    f"run_{name}",
                    getattr(pks, name).__code__.co_names,
                )

    def test_wrappers_forward_current_runtime_context(self):
        repo = Path("sample-repo")
        workspace = Path("sample-workspace")
        final = Path("sample-final")
        plan, state, rstate, spec = object(), {}, {}, object()
        calls = (
            ("run_staging_root_for", (workspace, "run-123", pks.__dict__),
             lambda: pks.staging_root_for(workspace, "run-123")),
            ("run_git_remote_url", (repo, pks.__dict__),
             lambda: pks.git_remote_url(repo)),
            ("run_has_gitmodules", (repo, pks.__dict__),
             lambda: pks.has_gitmodules(repo)),
            ("run_normalize_remote_for_compare", ("https://host/repo.git", pks.__dict__),
             lambda: pks.normalize_remote_for_compare("https://host/repo.git")),
            ("run_git_head", (repo, pks.__dict__), lambda: pks.git_head(repo)),
            ("run_git_tracked_count", (repo, pks.__dict__),
             lambda: pks.git_tracked_count(repo)),
            ("run_git_operation_in_progress", (repo, pks.__dict__),
             lambda: pks.git_operation_in_progress(repo)),
            ("run_probe_staging", (rstate, "remote", final, False, pks.__dict__),
             lambda: pks.probe_staging(rstate, "remote", final)),
            ("run_place_staging", (plan, rstate, spec, workspace, pks.__dict__),
             lambda: pks.place_staging(plan, rstate, spec, workspace)),
            ("run_b0_placement_gate", (plan, state, pks.__dict__),
             lambda: pks.b0_placement_gate(plan, state)),
        )
        for function, expected, invoke in calls:
            with self.subTest(function=function), mock.patch.object(
                pks_init_staging, function, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_context_refresh_and_incomplete_context_fail_closed(self):
        missing = sorted(
            set(pks_init_staging._CONTEXT_NAMES) - set(pks.__dict__)
        )
        self.assertEqual(missing, [])
        original_state_dir = pks_init_staging.state_dir
        context = dict(pks.__dict__)
        sentinel = lambda _workspace: Path("sentinel-state-dir")
        context["state_dir"] = sentinel
        try:
            pks_init_staging._bind_context(context)
            self.assertIs(pks_init_staging.state_dir, sentinel)
        finally:
            pks_init_staging._bind_context(pks.__dict__)
        self.assertIs(pks_init_staging.state_dir, original_state_dir)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_staging._bind_context({})

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("scripts/pks_init_staging.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("scripts/pks_init_staging.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("scripts/pks_init_staging.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_staging_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
