# -*- coding: utf-8 -*-
"""PKS 第三轮整改：初始化可靠性 + 交互体验测试。

覆盖：
- Git 缺失前置检查（普通模式明确提示 / 退出码 / 无 WinError）；
- 只读 Git 探测在 git 缺失时优雅降级（不抛 FileNotFoundError）；
- 全局异常处理区分 Git 缺失与其他程序 / 文件缺失，verbose 保留堆栈；
- 端到端：中文项目名 + 本地 Git 仓库完整初始化（不依赖公网）；
- 项目标识（Project ID）中文哈希后备 / 自定义 / ASCII slug；
- 默认路径展示为实际计算路径。

运行方式（标准库 unittest，无第三方依赖）：
  python -m unittest tests.cli.test_pks_reliability -v
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = PRODUCT_ROOT / "tools" / "bootstrap"
import sys
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pks  # noqa: E402

PY = sys.executable
GIT_IDENTITY = ["-c", "user.name=pks-test", "-c", "user.email=pks-test@example.com"]

# 复用同目录测试工具（本地 bare 仓库构造）
from test_b09_init_ux import make_bare, make_plan, capture  # noqa: E402


def _sh(*args, check=False):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", shell=False, check=check)


class TestGitMissing(unittest.TestCase):
    def test_git_executable_returns_none_when_missing(self):
        with mock.patch.object(pks.shutil, "which", return_value=None):
            self.assertIsNone(pks.git_executable())

    def test_git_missing_message_is_clear(self):
        msg = pks.git_missing_message()
        for phrase in ("Git", "PATH", "git --version", "Git for Windows"):
            self.assertIn(phrase, msg)
        self.assertNotIn("WinError", msg)

    def test_readonly_git_probe_degrades_when_git_missing(self):
        with mock.patch.object(pks, "git_executable", return_value=None):
            self.assertIsNone(pks.product_git_root())
            self.assertIsNone(pks.git_root_of(Path(tempfile.gettempdir())))

    def test_readonly_git_probe_degrades_when_subprocess_raises(self):
        with mock.patch.object(pks, "git_executable", return_value="git"), \
                mock.patch.object(pks.subprocess, "run",
                                  side_effect=FileNotFoundError("git")):
            self.assertIsNone(pks.product_git_root())
            self.assertIsNone(pks.git_root_of(Path(tempfile.gettempdir())))

    def test_cmd_init_git_missing_returns_blocked_with_clear_message(self):
        err_buf = io.StringIO()
        out_buf = io.StringIO()
        with mock.patch.object(pks, "git_executable", return_value=None), \
                contextlib.redirect_stderr(err_buf), \
                contextlib.redirect_stdout(out_buf):
            rc = pks.main(["init", "--non-interactive", "--yes",
                           "--workspace", str(Path(tempfile.gettempdir()) / "pks-no-git"),
                           "--app", "https://git.example.com/org/repo.git"])
        self.assertEqual(rc, pks.EXIT_BLOCKED)
        text = err_buf.getvalue()
        self.assertIn("未检测到 Git 命令", text)
        self.assertIn("PATH", text)
        self.assertNotIn("WinError", text)
        self.assertNotIn("Traceback", text)


class TestExceptionHandling(unittest.TestCase):
    def test_git_filenotfound_git_specific_message(self):
        exc = FileNotFoundError(2, "系统找不到指定的文件", "git")
        with mock.patch.object(pks, "cmd_init", side_effect=exc):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = pks.main(["init"])
        self.assertEqual(rc, pks.EXIT_ERROR)
        text = err_buf.getvalue()
        self.assertIn("未检测到 Git 命令", text)
        self.assertNotIn("WinError", text)

    def test_other_program_missing_not_reported_as_git(self):
        exc = FileNotFoundError(2, "系统找不到指定的文件", "some-other-tool.exe")
        with mock.patch.object(pks, "cmd_init", side_effect=exc):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = pks.main(["init"])
        self.assertEqual(rc, pks.EXIT_ERROR)
        text = err_buf.getvalue()
        self.assertIn("some-other-tool.exe", text)
        self.assertNotIn("未检测到 Git 命令", text)

    def test_filenotfound_verbose_keeps_traceback(self):
        exc = FileNotFoundError(2, "系统找不到指定的文件", "git")
        with mock.patch.object(pks, "cmd_init", side_effect=exc):
            err_buf = io.StringIO()
            with mock.patch("sys.stderr", err_buf):
                rc = pks.main(["init", "--verbose"])
        self.assertEqual(rc, pks.EXIT_ERROR)
        self.assertIn("Traceback", err_buf.getvalue())



class TestAgentEntryReliability(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-agent-entry-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _make_workspace_fixture(self, linked=True):
        import yaml
        workspace = self.tmp / ("workspace-linked" if linked else "workspace-unlinked")
        instance = self.tmp / ("instance-linked" if linked else "instance-unlinked")
        workspace.mkdir()
        instance.mkdir()
        if linked:
            agent_text = (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8")
        else:
            agent_text = (
                "# Existing instructions\n"
                "The project-pks directory is data only.\n"
                "The .pks-workspace.yaml file may be used by a separate tool.\n"
            )
        (workspace / "AGENTS.md").write_text(agent_text, encoding="utf-8")
        (workspace / ".pks-workspace.yaml").write_text(
            yaml.safe_dump({
                "schema_version": 1,
                "workspace_root": ".",
                "pks_instance_path": str(instance.resolve()),
                "agent_entry_status": "created",
                "created_at": "2026-12-30",
            }, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (instance / ".pks").mkdir()
        config = {
            "schema_version": 1,
            "pks": {
                "product_version": "0.1.0",
                "instance_name": "project-pks",
                "instance_root": ".",
            },
            "workspace": {
                "root": "..",
                "agent_entry_mode": "workspace-root",
            },
            "repositories": {},
            "privacy": {
                "never_store_secrets": True,
                "never_store_personal_data": True,
                "inspect_secret_file_contents": False,
            },
        }
        (instance / ".pks" / "config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (instance / "AGENTS.md").write_text(
            "- agent-system/CORE-RULES.md\n"
            "- agent-system/CONTEXT-POLICY.md\n"
            "- retrieval/TASK-ROUTING.md\n",
            encoding="utf-8",
        )
        for relative in (
            "agent-system/CORE-RULES.md",
            "agent-system/CONTEXT-POLICY.md",
            "retrieval/TASK-ROUTING.md",
        ):
            target = instance / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# fixture\n", encoding="utf-8")
        return workspace, instance

    def test_classifier_requires_explicit_active_locator_chain(self):
        adapter = (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(pks.agent_entry_is_linked(adapter))
        self.assertTrue(pks.claude_entry_delegates_to_agents("@AGENTS.md\n"))
        fence = chr(96) * 3
        self.assertFalse(pks.claude_entry_delegates_to_agents(fence + "md\n@AGENTS.md\n" + fence + "\n"))

        false_positives = (
            "The project-pks directory stores PKS data.\n",
            "The .pks-workspace.yaml file may exist here.\n",
            "<!-- 读取 .pks-workspace.yaml 并解析 pks_instance_path -->\n",
            fence + "md\n"
            "- 读取 .pks-workspace.yaml 并解析 pks_instance_path；\n"
            "- 进入实例根后读取实例 AGENTS.md；\n"
            + fence + "\n",
            "~" * 3 + "md\n"
            "- 读取 .pks-workspace.yaml 并解析 pks_instance_path；\n"
            "- 进入实例根后读取实例 AGENTS.md；\n"
            + "~" * 3 + "\n",
            chr(96) * 4 + "md\n"
            "- 读取 .pks-workspace.yaml 并解析 pks_instance_path；\n"
            "- 进入实例根后读取实例 AGENTS.md；\n"
            + chr(96) * 4 + "\n",
            "不要读取 .pks-workspace.yaml，也不要进入 project-pks/AGENTS.md。\n",
            "不要读取 .pks-workspace.yaml；请读取 README 并解析 pks_instance_path，再读取 AGENTS.md。\n",
            "读取 .pks-workspace.yaml，但不要解析 pks_instance_path；随后读取 README 和 AGENTS.md。\n",
            "不要加载 project-pks/AGENTS.md；请先读取 README.md。\n",
            "请读取 README；然后检查 .pks-workspace.yaml 并解析 pks_instance_path；再读取该路径的 AGENTS.md。\n",
        )
        for text in false_positives:
            with self.subTest(text=text):
                self.assertFalse(pks.agent_entry_is_linked(text))

        self.assertTrue(pks.agent_entry_is_linked(
            "启动时读取 project-pks/AGENTS.md 作为项目入口。\n"
        ))

    def test_init_decision_does_not_accept_plain_directory_mention(self):
        workspace = self.tmp / "decision-workspace"
        workspace.mkdir()
        entry = workspace / "AGENTS.md"
        entry.write_text(
            "# User rules\nThe project-pks directory stores PKS metadata.\n",
            encoding="utf-8",
        )
        before = entry.read_bytes()
        self.assertEqual(pks.decide_agent_entry(workspace), ("none", "needs_manual_merge"))
        self.assertEqual(entry.read_bytes(), before)

        entry.write_text(
            (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        self.assertEqual(pks.decide_agent_entry(workspace), ("AGENTS.md", "already_linked"))

    def test_b0_preserves_existing_unlinked_agent_file(self):
        from tools.bootstrap import b0_install
        workspace = self.tmp / "b0-workspace"
        workspace.mkdir()
        entry = workspace / "AGENTS.md"
        content = "# Existing rules\nThe project-pks folder stores metadata only.\n"
        entry.write_text(content, encoding="utf-8")
        before = entry.read_bytes()

        status, note = b0_install.check_entry(workspace, "AGENTS.md")

        self.assertEqual(status, "exists_suggestion")
        self.assertIn("未做任何修改", note)
        self.assertEqual(entry.read_bytes(), before)

    def test_entry_decision_and_b0_do_not_follow_symlinks(self):
        import b0_install

        workspace = self.tmp / "symlink-workspace"
        workspace.mkdir()
        target = self.tmp / "external-agent-instructions.md"
        target.write_text(
            (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        link = workspace / "AGENTS.md"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")

        before = target.read_bytes()
        self.assertEqual(
            pks.decide_agent_entry(workspace),
            ("none", "needs_manual_merge"),
        )
        status, note = b0_install.check_entry(workspace, "AGENTS.md")
        self.assertEqual(status, "exists_suggestion")
        self.assertIn("未读取、未覆盖", note)
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(link.is_symlink())

    def test_finalize_does_not_follow_workspace_agent_symlink(self):
        workspace = self.tmp / "finalize-symlink-workspace"
        workspace.mkdir()
        target = self.tmp / "external-agent-entry.md"
        target.write_text(
            (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        link = workspace / "AGENTS.md"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        plan = pks.InitPlan(
            project_name="entry-symlink-test",
            project_id="entry-symlink-test",
            workspace=str(workspace),
            instance_name=pks.INSTANCE_NAME,
            repositories=[],
        )
        state = {"agent_entry_status": "will_create", "pending_items": []}
        with mock.patch.object(pks, "update_workspace_pointer"), mock.patch.object(pks, "save_state"):
            _value, rendered = capture(
                lambda: pks.finalize_agent_entry(plan, state, verbose=False)
            )
        self.assertEqual(state["agent_entry_status"], "needs_manual_merge")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_bytes())
        self.assertIn("[警告] Agent 入口待人工合并", rendered)

    def test_b0_accepts_claude_delegate_only_when_agents_target_is_linked(self):
        import b0_install
        workspace = self.tmp / "claude-workspace"
        workspace.mkdir()
        (workspace / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        agents = workspace / "AGENTS.md"
        agents.write_text(
            (PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        status, note = b0_install.check_entry(workspace, "CLAUDE.md")
        self.assertEqual(status, "exists_ok", note)

        agents.write_text(
            "# Existing rules\nThe project-pks folder is only a data directory.\n",
            encoding="utf-8",
        )
        before = (workspace / "CLAUDE.md").read_bytes()
        status, note = b0_install.check_entry(workspace, "CLAUDE.md")
        self.assertEqual(status, "exists_suggestion")
        self.assertIn("未做任何修改", note)
        self.assertEqual((workspace / "CLAUDE.md").read_bytes(), before)

    def test_agent_check_accepts_real_locator_chain(self):
        import json
        workspace, _instance = self._make_workspace_fixture(linked=True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = pks.main(["agent", "check", "--workspace", str(workspace), "--json"])
        self.assertEqual(rc, pks.EXIT_OK, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["harness_runtime_status"], "not_verifiable")
        entry_check = next(
            item for item in report["checks"]
            if item["name"] == "Workspace AGENTS.md → Instance 定位"
        )
        self.assertEqual(entry_check["status"], "passed")

    def test_agent_check_blocks_plain_mentions_even_when_pointer_claims_created(self):
        import json
        workspace, _instance = self._make_workspace_fixture(linked=False)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = pks.main(["agent", "check", "--workspace", str(workspace), "--json"])
        self.assertEqual(rc, pks.EXIT_BLOCKED, output.getvalue())
        report = json.loads(output.getvalue())
        entry_check = next(
            item for item in report["checks"]
            if item["name"] == "Workspace AGENTS.md → Instance 定位"
        )
        self.assertEqual(entry_check["status"], "blocked")
        self.assertTrue(any(
            item["status"] == "blocked"
            and item["name"] == "指针记录的入口状态"
            for item in report["checks"]
        ))

    def test_agent_check_reports_dangling_claude_symlink_as_warning(self):
        import json
        workspace, _instance = self._make_workspace_fixture(linked=True)
        link = workspace / "CLAUDE.md"
        try:
            link.symlink_to(self.tmp / "missing-claude-target.md")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = pks.main(["agent", "check", "--workspace", str(workspace), "--json"])
        self.assertEqual(rc, pks.EXIT_OK, output.getvalue())
        report = json.loads(output.getvalue())
        claude_check = next(
            item for item in report["checks"]
            if item["name"] == "Workspace CLAUDE.md"
        )
        self.assertEqual(claude_check["status"], "warning")
        self.assertIn("符号链接", claude_check["detail"])

    def test_agent_check_validates_claude_delegate_through_agents_target(self):
        import json
        workspace, _instance = self._make_workspace_fixture(linked=True)
        (workspace / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = pks.main(["agent", "check", "--workspace", str(workspace), "--json"])
        self.assertEqual(rc, pks.EXIT_OK, output.getvalue())
        report = json.loads(output.getvalue())
        claude_check = next(
            item for item in report["checks"]
            if item["name"] == "Workspace CLAUDE.md"
        )
        self.assertEqual(claude_check["status"], "passed")

    def test_finalize_does_not_promote_false_positive_to_linked(self):
        workspace = self.tmp / "finalize-workspace"
        workspace.mkdir()
        (workspace / "AGENTS.md").write_text(
            "The project-pks directory stores data only.\n",
            encoding="utf-8",
        )
        plan = pks.InitPlan(
            project_name="entry-test",
            project_id="entry-test",
            workspace=str(workspace),
            instance_name=pks.INSTANCE_NAME,
            repositories=[],
        )
        state = {"agent_entry_status": "already_linked", "pending_items": []}
        with mock.patch.object(pks, "update_workspace_pointer"), mock.patch.object(pks, "save_state"):
            _value, rendered = capture(
                lambda: pks.finalize_agent_entry(plan, state, verbose=False)
            )
        self.assertEqual(state["agent_entry_status"], "needs_manual_merge")
        self.assertIn("[警告] Agent 入口待人工合并", rendered)


class TestProjectIdAndPrompts(unittest.TestCase):
    def test_chinese_name_hash_fallback(self):
        pid, used_hash = pks.make_project_id("测试项目")
        self.assertTrue(pid.startswith("project-"))
        self.assertTrue(used_hash)

    def test_ascii_slug_stable(self):
        pid, used_hash = pks.make_project_id("BJRAEE AMS")
        self.assertEqual(pid, "bjraee-ams")
        self.assertFalse(used_hash)

    def _args(self, **kw):
        base = dict(workspace=None, backend=None, backend_branch=None,
                    frontend=None, frontend_branch=None, app=None, app_branch=None,
                    repo=[], repo_branch=[], project_name=None, project_id=None,
                    instance_path=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_explicit_project_id_respected(self):
        with mock.patch.object(pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")):
            args = self._args(app="https://git.example.com/org/repo.git",
                              project_name="测试", project_id="my-custom-id")
            plan, _ = pks.build_init_plan(args, interactive=False)
        self.assertEqual(plan.project_id, "my-custom-id")

    def test_default_paths_are_resolved(self):
        with mock.patch.object(pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")):
            args = self._args(app="https://git.example.com/org/repo.git",
                              project_name="测试项目")
            plan, _ = pks.build_init_plan(args, interactive=False)
        self.assertTrue(Path(plan.workspace).is_absolute())
        self.assertTrue(plan.instance_dir().is_absolute())
        self.assertEqual(plan.instance_dir().name, "project-pks")


class TestEndToEndLocalGit(unittest.TestCase):
    """端到端：中文项目名 + 本地 bare 仓库完整初始化（隔离临时目录）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-r3-e2e-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _run_init(self, project_name, project_id=None):
        """用本地 bare 仓库走真实 Clone/B0/B1（绕过 argparse 的公网 URL 校验）。"""
        ws = self.tmp / f"ws-{project_name}"
        bare = make_bare(self.tmp / "origin.git", {
            "README.md": "# demo\n演示项目。\n",
            "pom.xml": "<project></project>\n",
        })
        pid = project_id or pks.make_project_id(project_name)[0]
        plan = pks.InitPlan(
            project_name=project_name,
            project_id=pid,
            workspace=str(ws),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url=str(bare), target_name="backend", branch="")])
        entry, status = pks.decide_agent_entry(ws)
        state = pks.new_state(plan, status)
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = pks.execute_plan(plan, entry, state, project_name)
        return rc, out_buf.getvalue(), ws

    def test_chinese_project_full_init(self):
        rc, out, ws = self._run_init("测试项目")
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertIn("初始化完成", out)
        self.assertTrue((ws / "project-pks").exists())
        self.assertTrue((ws / "backend").exists())
        self.assertTrue((ws / ".pks-workspace.yaml").exists())
        profile = (ws / "project-pks" / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("测试项目", profile)

    def test_english_project_full_init(self):
        rc, out, ws = self._run_init("Demo Project")
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertTrue((ws / "project-pks").exists())

    def test_custom_project_id_full_init(self):
        rc, out, ws = self._run_init("测试项目", project_id="custom-id")
        self.assertEqual(rc, pks.EXIT_OK, out)
        pointer = (ws / ".pks-workspace.yaml").read_text(encoding="utf-8")
        self.assertIn("custom-id", pointer)


if __name__ == "__main__":
    unittest.main()
