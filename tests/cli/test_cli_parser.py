# -*- coding: utf-8 -*-
"""Regression tests for the extracted PKS CLI parser contract."""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402


class CliParserContractTests(unittest.TestCase):
    def setUp(self):
        self.parser = pks.build_parser()

    def test_all_top_level_commands_keep_their_handlers(self):
        cases = [
            (["init"], pks.cmd_init),
            (["doctor"], pks.cmd_doctor),
            (["agent", "check", "--workspace", "D:/workspace"], pks.cmd_agent_check),
            (["workflow", "bug", "intake"], pks.cmd_workflow),
            (["safety", "delete-check", "--instance", "D:/instance",
              "--scope", "D:/repo/src", "--target", "D:/repo/src/a.py"],
             pks.cmd_safety_delete_check),
            (["instance", "upgrade", "--instance", "D:/instance"],
             pks.cmd_instance_upgrade),
            (["runtime", "list"], pks.cmd_runtime_list),
            (["runtime", "check"], pks.cmd_runtime_check),
            (["runtime", "describe", "route"], pks.cmd_runtime_describe),
            (["runtime", "run", "route"], pks.cmd_runtime_run),
            (["runtime", "bind", "--instance", "D:/instance"], pks.cmd_runtime_bind),
            (["repo", "list", "--workspace", "D:/workspace"], pks.cmd_repo),
            (["repo", "inspect", "--workspace", "D:/workspace", "--id", "backend"],
             pks.cmd_repo),
            (["repo", "remove", "--workspace", "D:/workspace", "--id", "backend",
              "--reason", "test", "--confirm-id", "backend"], pks.cmd_repo),
            (["repo", "move", "--workspace", "D:/workspace", "--id", "backend",
              "--path", "backend-new"], pks.cmd_repo),
            (["repo", "restore", "--workspace", "D:/workspace", "--id", "backend",
              "--path", "backend"], pks.cmd_repo),
            (["repo", "reconcile", "--workspace", "D:/workspace"], pks.cmd_repo),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertIs(self.parser.parse_args(argv).func, expected)

    def test_init_arguments_keep_defaults_and_repeatable_values(self):
        args = self.parser.parse_args([
            "init", "--workspace", "D:/workspace",
            "--local-repo", "backend=D:/workspace/backend",
            "--local-repo", "frontend=D:/workspace/frontend",
            "--repo-branch", "backend=develop", "--dry-run",
        ])
        self.assertEqual(args.workspace, "D:/workspace")
        self.assertEqual(args.local_repo, [
            "backend=D:/workspace/backend", "frontend=D:/workspace/frontend"
        ])
        self.assertEqual(args.repo_branch, ["backend=develop"])
        self.assertTrue(args.dry_run)
        self.assertEqual(args.repo, [])

    def test_runtime_run_json_option_and_remainder_are_preserved(self):
        args = self.parser.parse_args([
            "runtime", "run", "--json", "route",
            "--instance", "D:/instance", "--request", "任务描述",
        ])
        self.assertTrue(args.json)
        self.assertEqual(args.runtime_tool, "route")
        self.assertEqual(args.runtime_args, [
            "--instance", "D:/instance", "--request", "任务描述"
        ])

    def test_legacy_workflow_remainder_is_preserved(self):
        args = self.parser.parse_args([
            "workflow", "feature", "create", "--instance", "D:/instance",
            "--title", "demo",
        ])
        self.assertEqual(args.workflow_tool, "feature")
        self.assertEqual(args.workflow_args, [
            "create", "--instance", "D:/instance", "--title", "demo"
        ])

    def test_repository_confirmation_aliases_are_preserved(self):
        args = self.parser.parse_args([
            "repo", "move", "--workspace", "D:/workspace", "--id", "backend",
            "--path", "backend-new", "--confirm-repository-id", "backend",
            "--confirm-same-repository",
        ])
        self.assertEqual(args.confirm_id, "backend")
        self.assertTrue(args.confirm_same_repo)

    def test_runtime_tool_choices_follow_the_static_registry(self):
        args = self.parser.parse_args(["runtime", "describe", "route"])
        self.assertEqual(args.runtime_tool, "route")
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["runtime", "describe", "arbitrary-script"])

    def test_workflow_tool_choices_follow_the_compatibility_registry(self):
        valid = sorted(pks.WORKFLOW_SCRIPT_MAP)
        self.assertTrue(valid)
        args = self.parser.parse_args(["workflow", valid[0]])
        self.assertEqual(args.workflow_tool, valid[0])
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["workflow", "arbitrary-script"])

    def test_runtime_and_repository_help_remain_available(self):
        for argv, expected_text in [
            (["runtime", "--help"], "列出静态注册的 Runtime 工具"),
            (["repo", "--help"], "以稳定 repository_id 管理 Repository"),
            (["init", "--help"], "--local-repo"),
        ]:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                with self.assertRaises(SystemExit) as raised:
                    self.parser.parse_args(argv)
            self.assertEqual(raised.exception.code, 0)
            self.assertIn(expected_text, output.getvalue())


if __name__ == "__main__":
    unittest.main()
