# -*- coding: utf-8 -*-
"""Reconfigure CLI 模块边界、兼容入口与安全回归测试。"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_reconfigure  # noqa: E402
import yaml  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class ReconfigureCliModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-reconfigure-module-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace, self.instance = self._make_initialized_workspace()

    def _make_initialized_workspace(self):
        workspace = self.tmp / "workspace"
        instance = workspace / "project-pks"
        (instance / ".pks").mkdir(parents=True)
        shutil.copyfile(
            PRODUCT_ROOT / "examples" / "example-instance" / ".pks" / "config.yaml",
            instance / ".pks" / "config.yaml",
        )
        pointer = {
            "schema_version": 1,
            "workspace_root": ".",
            "pks_instance_path": str(instance.resolve()),
            "agent_entry_status": "created",
            "project_id": "reconfigure-module-test",
        }
        (workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump(pointer, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        return workspace, instance

    def _args(self, **overrides):
        values = {
            "workspace": str(self.workspace),
            "backend": None,
            "frontend": None,
            "app": None,
            "repo": [],
            "repo_branch": [],
            "backend_branch": None,
            "frontend_branch": None,
            "app_branch": None,
            "instance_path": None,
            "dry_run": False,
            "yes": False,
            "non_interactive": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_reconfigure_implementation_lives_outside_pks_entrypoint(self):
        self.assertTrue(callable(pks_reconfigure.cmd_reconfigure))
        self.assertIn("run_cmd_reconfigure", pks.cmd_reconfigure.__code__.co_names)
        self.assertIn("globals", pks.cmd_reconfigure.__code__.co_names)
        self.assertEqual(
            list(inspect.signature(pks.cmd_reconfigure).parameters),
            ["args", "interactive", "deps_missing"],
        )

    def test_compatibility_wrapper_passes_live_cli_context(self):
        args = self._args()
        with mock.patch.object(
            pks_reconfigure, "run_cmd_reconfigure", return_value=pks.EXIT_OK
        ) as run:
            result = pks.cmd_reconfigure(args, interactive=False, deps_missing=[])
        self.assertEqual(result, pks.EXIT_OK)
        run.assert_called_once_with(args, False, [], pks.__dict__)

    def test_context_is_refreshed_and_missing_dependencies_fail_closed(self):
        context = dict(pks.__dict__)
        context["EXIT_OK"] = 73
        try:
            with mock.patch.object(
                pks_reconfigure, "cmd_reconfigure", return_value=19
            ) as command:
                result = pks_reconfigure.run_cmd_reconfigure(
                    self._args(), False, [], context
                )
            self.assertEqual(result, 19)
            self.assertEqual(pks_reconfigure.EXIT_OK, 73)
            command.assert_called_once()
        finally:
            pks_reconfigure._bind_context(pks.__dict__)
        self.assertEqual(pks_reconfigure.EXIT_OK, pks.EXIT_OK)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_reconfigure._bind_context({})

    def test_dry_run_is_read_only_and_keeps_existing_instance_files(self):
        config_path = self.instance / ".pks" / "config.yaml"
        pointer_path = self.workspace / ".pks-workspace.yaml"
        config_before = config_path.read_bytes()
        pointer_before = pointer_path.read_bytes()
        children_before = sorted(item.name for item in self.workspace.iterdir())
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = pks.cmd_reconfigure(
                self._args(dry_run=True), interactive=False, deps_missing=[]
            )
        self.assertEqual(result, pks.EXIT_OK, output.getvalue())
        self.assertIn("Reconfigure 差异计划", output.getvalue())
        self.assertIn("dry-run", output.getvalue())
        self.assertEqual(config_path.read_bytes(), config_before)
        self.assertEqual(pointer_path.read_bytes(), pointer_before)
        self.assertEqual(
            sorted(item.name for item in self.workspace.iterdir()), children_before
        )
        self.assertFalse((self.workspace / pks.STATE_DIRNAME).exists())

    def test_noninteractive_execution_still_requires_explicit_yes(self):
        config_path = self.instance / ".pks" / "config.yaml"
        config_before = config_path.read_bytes()
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            result = pks.cmd_reconfigure(
                self._args(yes=False), interactive=False, deps_missing=[]
            )
        self.assertEqual(result, pks.EXIT_USAGE)
        self.assertIn("必须显式提供 --yes", error.getvalue())
        self.assertEqual(config_path.read_bytes(), config_before)
        self.assertFalse((self.workspace / pks.STATE_DIRNAME).exists())

    def test_retired_repository_id_is_blocked_before_remote_access(self):
        config_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["retired_repositories"] = {"docs": {"status": "retired"}}
        config_before = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
        config_path.write_text(config_before, encoding="utf-8")
        args = self._args(repo=["docs=https://git.example.com/org/docs.git"])
        fake_validation = (
            True, "", "https://git.example.com/org/docs.git",
            {"insecure_http": False},
        )
        output = io.StringIO()
        with mock.patch.object(
            pks, "validate_git_url_detailed", return_value=fake_validation
        ), mock.patch.object(pks, "git_ls_remote") as remote, contextlib.redirect_stdout(output):
            result = pks.cmd_reconfigure(args, interactive=False, deps_missing=[])
        self.assertEqual(result, pks.EXIT_BLOCKED, output.getvalue())
        self.assertIn("Retired Registry 占用", output.getvalue())
        remote.assert_not_called()
        self.assertEqual(config_path.read_text(encoding="utf-8"), config_before)
        self.assertFalse((self.workspace / "docs").exists())

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_reconfigure.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_reconfigure.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_reconfigure.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_reconfigure_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
