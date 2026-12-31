"""Regression tests for the extracted Repository Lifecycle CLI boundary."""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

import pks
import pks_repository_cli


class RepositoryLifecycleCliModuleTests(unittest.TestCase):
    def test_command_implementations_live_outside_the_entrypoint(self):
        for name in (
            "cmd_repo_list", "cmd_repo_inspect", "cmd_repo_remove",
            "cmd_repo_move", "cmd_repo_restore", "cmd_repo_reconcile",
        ):
            with self.subTest(handler=name):
                self.assertTrue(callable(getattr(pks_repository_cli, name, None)))
                self.assertFalse(hasattr(pks, name))

    def test_entrypoint_delegates_with_live_runtime_context(self):
        args = object()
        with mock.patch.object(pks_repository_cli, "run", return_value=37) as run:
            self.assertEqual(pks.cmd_repo(args), 37)
        run.assert_called_once_with(args, pks.__dict__)

    def test_runtime_context_is_refreshed_for_each_dispatch(self):
        original = pks_repository_cli._run_b1_for_lifecycle
        sentinel = object()
        context = dict(pks.__dict__)
        context["_run_b1_for_lifecycle"] = sentinel
        context["_today_iso"] = sentinel
        original_today = pks_repository_cli._today_iso
        try:
            pks_repository_cli._bind_context(context)
            self.assertIs(pks_repository_cli._run_b1_for_lifecycle, sentinel)
            self.assertIs(pks_repository_cli._today_iso, sentinel)
        finally:
            pks_repository_cli._run_b1_for_lifecycle = original
            pks_repository_cli._today_iso = original_today

    def test_missing_subcommand_keeps_usage_error(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            result = pks.main(["repo"])
        self.assertEqual(result, pks.EXIT_USAGE)
        self.assertIn("缺少 repo 子命令", output.getvalue())


if __name__ == "__main__":
    unittest.main()
