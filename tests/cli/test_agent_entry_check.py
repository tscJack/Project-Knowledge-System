# -*- coding: utf-8 -*-
"""Agent 入口只读诊断与统一工作流 CLI 的回归测试。"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(PRODUCT_ROOT))
import pks  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover - CI 安装该依赖
    yaml = None


class AgentEntryCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-agent-check-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "workspace"
        self.workspace.mkdir()
        self.instance = self.tmp / "project-pks"
        self.instance.mkdir()
        (self.instance / ".pks").mkdir()
        (self.instance / "agent-system").mkdir()
        (self.instance / "retrieval").mkdir()

        shutil.copyfile(
            PRODUCT_ROOT / "examples" / "example-instance" / ".pks" / "config.yaml",
            self.instance / ".pks" / "config.yaml",
        )
        for relative in (
            "AGENTS.md",
            "agent-system/CORE-RULES.md",
            "agent-system/CONTEXT-POLICY.md",
            "retrieval/TASK-ROUTING.md",
        ):
            target = self.instance / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "# PKS entry\n"
                "agent-system/CORE-RULES.md\n"
                "agent-system/CONTEXT-POLICY.md\n"
                "retrieval/TASK-ROUTING.md\n",
                encoding="utf-8",
            )
        self.pointer = {
            "schema_version": 1,
            "workspace_root": ".",
            "pks_instance_path": str(self.instance.resolve()),
            "agent_entry_status": "created",
            "created_at": "2026-12-29",
            "project_id": "agent-check-test",
        }
        (self.workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump(self.pointer, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (self.workspace / "AGENTS.md").write_text(
            (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    def run_check(self, *extra):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = pks.main([
                "agent", "check", "--workspace", str(self.workspace), *extra
            ])
        return code, output.getvalue()

    def test_valid_workspace_and_instance_chain_passes(self):
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("Workspace AGENTS.md → Instance 定位", output)
        self.assertIn("Harness 实际加载状态：未验证", output)

    def test_missing_pointer_is_blocked_and_read_only(self):
        (self.workspace / ".pks-workspace.yaml").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("Workspace 指针", output)
        self.assertTrue((self.workspace / "AGENTS.md").is_file())

    def test_malformed_pointer_is_blocked(self):
        (self.workspace / ".pks-workspace.yaml").write_text("bad: [yaml\n", encoding="utf-8")
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("YAML 无法读取", output)

    def test_missing_instance_is_blocked(self):
        self.pointer["pks_instance_path"] = str(self.tmp / "missing-instance")
        (self.workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump(self.pointer), encoding="utf-8"
        )
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("Instance 目录", output)

    def test_unlinked_existing_agents_file_is_preserved(self):
        original = "# Existing project rules\nDo not overwrite this file.\n"
        (self.workspace / "AGENTS.md").write_text(original, encoding="utf-8")
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("请人工合并", output)
        self.assertEqual((self.workspace / "AGENTS.md").read_text(encoding="utf-8"), original)

    def test_pks_root_mode_does_not_require_workspace_agents(self):
        config_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workspace"]["agent_entry_mode"] = "pks-root"
        config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (self.workspace / "AGENTS.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("不要求 Workspace 根 AGENTS.md", output)
        self.assertIn("Workspace AGENTS.md", output)

    def test_manual_mode_does_not_require_workspace_agents(self):
        config_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workspace"]["agent_entry_mode"] = "manual"
        config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (self.workspace / "AGENTS.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("当前入口模式为 manual", output)

    def test_missing_workspace_agents_is_blocked_for_workspace_root_mode(self):
        (self.workspace / "AGENTS.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("当前入口模式要求 Workspace 根 AGENTS.md", output)

    def test_manual_pointer_status_is_not_reported_as_pending_warning(self):
        self.pointer["agent_entry_status"] = "manual"
        (self.workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump(self.pointer, allow_unicode=True), encoding="utf-8"
        )
        config_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workspace"]["agent_entry_mode"] = "manual"
        config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (self.workspace / "AGENTS.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("用户已选择不接入", output)
        self.assertNotIn("pending；请确认", output)

    def test_pks_root_ignores_workspace_manual_merge_pointer_status(self):
        self.pointer["agent_entry_status"] = "needs_manual_merge"
        (self.workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump(self.pointer, allow_unicode=True), encoding="utf-8"
        )
        config_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workspace"]["agent_entry_mode"] = "pks-root"
        config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (self.workspace / "AGENTS.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("不依赖 Workspace 根入口", output)

    def test_missing_fixed_core_file_is_blocked(self):
        (self.instance / "agent-system" / "CORE-RULES.md").unlink()
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("CORE-RULES.md", output)

    def test_invalid_instance_config_is_blocked(self):
        (self.instance / ".pks" / "config.yaml").write_text("schema_version: 999\n", encoding="utf-8")
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("Instance Config Schema", output)

    def test_json_marks_harness_runtime_as_not_verifiable(self):
        code, output = self.run_check("--json")
        self.assertEqual(code, pks.EXIT_OK)
        report = json.loads(output)
        self.assertEqual(report["harness_runtime_status"], "not_verifiable")
        self.assertIn("无法证明", report["note"])

    def test_cross_drive_relative_path_failure_uses_workspace_pointer(self):
        with mock.patch("pks.os.path.relpath", side_effect=ValueError("different drives")):
            code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("Workspace AGENTS.md → Instance 定位", output)

    def test_claude_reference_is_not_enough_when_workspace_agents_are_unlinked(self):
        (self.workspace / "AGENTS.md").write_text(
            "# Existing project rules\nNo PKS pointer reference.\n", encoding="utf-8"
        )
        (self.workspace / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_BLOCKED)
        self.assertIn("未检测到有效的 PKS Workspace 入口引用", output)

    def test_existing_unlinked_claude_entry_is_reported_as_warning(self):
        (self.workspace / "CLAUDE.md").write_text(
            "# local instructions\nNo PKS link here.\n", encoding="utf-8"
        )
        code, output = self.run_check()
        self.assertEqual(code, pks.EXIT_OK)
        self.assertIn("Claude Code 可能无法进入 PKS", output)


class WorkflowDispatchTests(unittest.TestCase):
    def test_parser_forwards_arguments_after_workflow_name(self):
        args = pks.build_parser().parse_args([
            "workflow", "bug", "intake", "--instance", "D:/demo/project-pks"
        ])
        self.assertEqual(args.workflow_tool, "bug")
        self.assertEqual(
            args.workflow_args,
            ["intake", "--instance", "D:/demo/project-pks"],
        )

    def test_dispatch_uses_existing_script_without_shell(self):
        args = argparse.Namespace(
            workflow_tool="bug",
            workflow_args=["intake", "--instance", "D:/demo/project-pks"],
        )
        completed = mock.Mock(returncode=3)
        with mock.patch.object(pks.subprocess, "run", return_value=completed) as run:
            code = pks.cmd_workflow(args)
        self.assertEqual(code, 3)
        command = run.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(Path(command[1]), PRODUCT_ROOT / "tools" / "workflows" / "bug_workflow.py")
        self.assertEqual(command[2:], args.workflow_args)
        self.assertIs(run.call_args.kwargs["shell"], False)
        self.assertEqual(Path(run.call_args.kwargs["cwd"]), PRODUCT_ROOT)

    def test_dispatch_rejects_missing_script(self):
        args = argparse.Namespace(workflow_tool="not-a-tool", workflow_args=[])
        with self.assertRaises(pks.SystemExitWithCode) as caught:
            pks.cmd_workflow(args)
        self.assertEqual(caught.exception.code, pks.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
