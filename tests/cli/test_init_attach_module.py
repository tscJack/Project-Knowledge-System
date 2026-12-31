# -*- coding: utf-8 -*-
"""Brownfield Attach 模块边界、兼容入口与运行时上下文回归测试。"""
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
import pks_init_attach  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class BrownfieldAttachModuleTests(unittest.TestCase):
    def test_implementations_live_outside_cli_and_public_signatures_are_preserved(self):
        for name in (
            "collect_local_repository_specs_interactive",
            "_attach_git_snapshot",
            "_resolve_attach_plan",
            "_run_local_repository_init",
        ):
            self.assertTrue(callable(getattr(pks_init_attach, name)))
            self.assertTrue(callable(getattr(pks, name)))
        self.assertIn(
            "run_collect_local_repository_specs_interactive",
            pks.collect_local_repository_specs_interactive.__code__.co_names,
        )
        self.assertIn("run_attach_git_snapshot", pks._attach_git_snapshot.__code__.co_names)
        self.assertIn("run_resolve_attach_plan", pks._resolve_attach_plan.__code__.co_names)
        self.assertIn("run_local_repository_init", pks._run_local_repository_init.__code__.co_names)

        self.assertEqual(
            list(inspect.signature(pks.collect_local_repository_specs_interactive).parameters),
            ["args"],
        )
        self.assertEqual(list(inspect.signature(pks._attach_git_snapshot).parameters), ["repo_path"])
        self.assertEqual(list(inspect.signature(pks._resolve_attach_plan).parameters), ["args"])
        self.assertEqual(
            list(inspect.signature(pks._run_local_repository_init).parameters),
            ["args", "interactive", "deps_missing"],
        )

    def test_compatibility_wrappers_pass_live_pks_context(self):
        args, repo_path = object(), Path("existing-repository")
        with mock.patch.object(
            pks_init_attach, "run_collect_local_repository_specs_interactive",
            return_value=None,
        ) as collect:
            result = pks.collect_local_repository_specs_interactive(args)
            self.assertIsNone(result)
            collect.assert_called_once_with(args, pks.__dict__)
        with mock.patch.object(
            pks_init_attach, "run_attach_git_snapshot", return_value={"head": "abc"}
        ) as snapshot:
            self.assertEqual(pks._attach_git_snapshot(repo_path), {"head": "abc"})
            snapshot.assert_called_once_with(repo_path, pks.__dict__)
        with mock.patch.object(
            pks_init_attach, "run_resolve_attach_plan", return_value=("plan", [])
        ) as resolve:
            self.assertEqual(pks._resolve_attach_plan(args), ("plan", []))
            resolve.assert_called_once_with(args, pks.__dict__)
        with mock.patch.object(
            pks_init_attach, "run_local_repository_init", return_value=pks.EXIT_OK
        ) as run:
            self.assertEqual(
                pks._run_local_repository_init(args, True, []), pks.EXIT_OK
            )
            run.assert_called_once_with(args, True, [], pks.__dict__)

    def test_runtime_context_refresh_and_incomplete_context_fail_closed(self):
        missing = sorted(set(pks_init_attach._CONTEXT_NAMES) - set(pks.__dict__))
        self.assertEqual(missing, [])
        context = dict(pks.__dict__)
        context["EXIT_OK"] = 73
        try:
            pks_init_attach._bind_context(context)
            self.assertEqual(pks_init_attach.EXIT_OK, 73)
        finally:
            pks_init_attach._bind_context(pks.__dict__)
        self.assertEqual(pks_init_attach.EXIT_OK, pks.EXIT_OK)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_attach._bind_context({})

    def test_module_is_registered_as_required_runtime_asset(self):
        self.assertIn("scripts/pks_init_attach.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("scripts/pks_init_attach.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("scripts/pks_init_attach.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_attach_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
