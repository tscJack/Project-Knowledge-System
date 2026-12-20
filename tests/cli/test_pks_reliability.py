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
SCRIPTS = PRODUCT_ROOT / "scripts"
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
