# -*- coding: utf-8 -*-
"""Initialization Clone module boundary and compatibility tests."""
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
import pks_init_clone  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationCloneModuleTests(unittest.TestCase):
    def test_clone_implementations_live_outside_cli_and_signatures_are_preserved(self):
        signatures = {
            "git_ls_remote": ["url"],
            "classify_git_failure": ["stderr", "rc"],
            "parse_remote_heads": ["stdout"],
            "validate_branch_name": ["branch"],
            "git_current_branch": ["repo"],
            "git_clone": ["url", "target", "branch", "progress_callback"],
        }
        for name, expected_parameters in signatures.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_clone, name)))
                self.assertTrue(callable(getattr(pks, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    expected_parameters,
                )
                self.assertIn(
                    f"run_{name}",
                    getattr(pks, name).__code__.co_names,
                )
        self.assertIs(
            pks.CloneProgressReporter.__mro__[1],
            pks_init_clone.CloneProgressReporter,
        )

    def test_wrappers_forward_current_runtime_context(self):
        repo = Path("sample-repo")
        target = Path("sample-target")
        callback = lambda _line: None
        calls = (
            ("run_git_ls_remote", ("https://host/repo.git", pks.__dict__),
             lambda: pks.git_ls_remote("https://host/repo.git")),
            ("run_classify_git_failure", ("network error", 128, pks.__dict__),
             lambda: pks.classify_git_failure("network error", 128)),
            ("run_parse_remote_heads", ("", pks.__dict__),
             lambda: pks.parse_remote_heads("")),
            ("run_validate_branch_name", ("feature/test", pks.__dict__),
             lambda: pks.validate_branch_name("feature/test")),
            ("run_git_current_branch", (repo, pks.__dict__),
             lambda: pks.git_current_branch(repo)),
            ("run_git_clone", ("https://host/repo.git", target, "main",
                               callback, pks.__dict__),
             lambda: pks.git_clone("https://host/repo.git", target, "main", callback)),
        )
        for function, expected, invoke in calls:
            with self.subTest(function=function), mock.patch.object(
                pks_init_clone, function, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_progress_reporter_binds_the_live_cli_context(self):
        with mock.patch.object(pks_init_clone, "_bind_context") as bind:
            reporter = pks.CloneProgressReporter("backend")
            self.assertIsInstance(reporter, pks_init_clone.CloneProgressReporter)
            bind.assert_called_once_with(pks.__dict__)

        reporter = pks.clone_progress_callback("frontend")
        self.assertIsInstance(reporter, pks.CloneProgressReporter)

    def test_context_refresh_and_incomplete_context_fail_closed(self):
        missing = sorted(
            set(pks_init_clone._CONTEXT_NAMES) - set(pks.__dict__)
        )
        self.assertEqual(missing, [])
        original_status = pks._status
        context = dict(pks.__dict__)
        sentinel = lambda *_args, **_kwargs: None
        context["_status"] = sentinel
        try:
            pks_init_clone._bind_context(context)
            self.assertIs(pks_init_clone._status, sentinel)
        finally:
            pks_init_clone._bind_context(pks.__dict__)
        self.assertIs(pks_init_clone._status, original_status)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_clone._bind_context({})

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_clone.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_clone.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_clone.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_clone_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
