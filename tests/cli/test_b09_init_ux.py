# -*- coding: utf-8 -*-
"""UX-002 验收测试：初始化输出中文化、统一终端体验、分仓库代码分支选择。

覆盖：
- 共享输出工具：中文状态映射、颜色开关（NO_COLOR / 非 TTY）、Unicode→ASCII 降级、
  CJK 宽度对齐、无颜色仍可读；
- init 输出：Banner、分区（计划/进度/结果）、正常模式简洁、--verbose 详情、
  失败摘要字段、中文警告/错误/恢复建议、技术标识与用户数据保留、凭据脱敏；
- 子脚本输出：B0/B1 阶段标题与 完成/通过/警告/暂停/阻断 状态、摘要中文化，
  validate_instance / pks_check 中文状态行与中文 SUMMARY；
- 分支：backend/frontend/additional 独立分支、交互分支询问（留空默认）、
  分支名格式校验、远端分支存在性校验、失败不回退默认分支、
  Clone 实际分支与指定一致、失败不放置不进入 B0、staging 恢复分支校验、
  B1 Profile 记录实际分支、resume 保留分支与计划哈希；
- 真实隔离环境执行（本地 bare repo，无公共网络）。

运行：python -m unittest tests.cli.test_b09_init_ux -v
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
TOOLS = PRODUCT_ROOT / "tools"
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
import pks  # noqa: E402
import pks_ui as ui  # noqa: E402

import yaml  # noqa: E402

PY = sys.executable
GIT_IDENTITY = ["-c", "user.name=pks-test", "-c", "user.email=pks-test@example.com"]

POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <artifactId>demo-backend</artifactId>
</project>
"""
PKG = json.dumps({"name": "fe", "dependencies": {"vue": "^3.4.0"}})


def sh(*args, cwd=None, check=False):
    r = subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def run_script(name: str, *args):
    script_paths = {
        "b0_install.py": TOOLS / "bootstrap" / "b0_install.py",
        "b1_profile.py": TOOLS / "bootstrap" / "b1_profile.py",
        "b2_first_task.py": TOOLS / "bootstrap" / "b2_first_task.py",
        "validate_instance.py": TOOLS / "bootstrap" / "validate_instance.py",
        "pks_check.py": TOOLS / "quality" / "pks_check.py",
        "route_task.py": TOOLS / "routing" / "route_task.py",
    }
    return sh(PY, script_paths[name], *args)


def make_bare(path: Path, default_files: dict[str, str],
              branches: dict[str, dict[str, str]] | None = None) -> Path:
    """构造本地 bare 仓库：main 默认分支 + 额外分支（各自可含不同文件内容）。"""
    work = path.parent / (path.name + "-seed")
    work.mkdir(parents=True, exist_ok=True)
    for rel, content in default_files.items():
        f = work / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    sh("git", "-C", work, "init", "-b", "main", check=True)
    sh("git", "-C", work, *GIT_IDENTITY, "add", "-A", check=True)
    sh("git", "-C", work, *GIT_IDENTITY, "commit", "-m", "main", check=True)
    for br, files in (branches or {}).items():
        sh("git", "-C", work, "checkout", "-b", br, "main", check=True)
        for rel, content in files.items():
            f = work / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content, encoding="utf-8")
        sh("git", "-C", work, *GIT_IDENTITY, "add", "-A", check=True)
        sh("git", "-C", work, *GIT_IDENTITY, "commit", "-m", br, check=True)
    sh("git", "-C", work, "checkout", "main", check=True)
    sh("git", "clone", "--bare", "--", work, path, check=True)
    shutil.rmtree(work, ignore_errors=True)
    return path


def capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn()
    return result, buf.getvalue()


def make_plan(ws: Path, specs: list[tuple[str, str, str]]):
    """specs: [(repo_id, clone_url, branch)]；返回 (plan, entry, state)。"""
    plan = pks.InitPlan(
        project_name=ws.name,
        project_id=pks.make_project_id(ws.name)[0],
        workspace=str(ws),
        instance_name=pks.INSTANCE_NAME,
        repositories=[pks.RepositorySpec(id=rid, clone_url=url,
                                         target_name=rid, branch=br)
                      for rid, url, br in specs],
    )
    entry, status = pks.decide_agent_entry(ws)
    return plan, entry, pks.new_state(plan, status)


class _FakeStream:
    def __init__(self, encoding: str = "utf-8", tty: bool = False):
        self.encoding = encoding
        self._tty = tty
        self.buf = io.StringIO()

    def isatty(self):
        return self._tty

    def write(self, s):
        self.buf.write(s)

    def getvalue(self):
        return self.buf.getvalue()


class TestSharedUi(unittest.TestCase):
    def test_status_labels_are_chinese(self):
        expected = {
            "running": "执行中", "done": "完成", "warning": "警告",
            "failed": "失败", "skipped": "跳过", "pending": "待确认",
        }
        for key, label in expected.items():
            self.assertEqual(ui.status_label(key), label)
        self.assertEqual(ui.status_label("Passed"), "通过")
        self.assertEqual(ui.status_label("Failed"), "失败")
        self.assertEqual(ui.status_label("Blocked"), "阻断")

    def test_banner_and_version_from_manifest(self):
        manifest = json.loads((PRODUCT_ROOT / "product-manifest.json")
                              .read_text(encoding="utf-8"))
        text = ui.product_banner(manifest["product_version"], stream=_FakeStream())
        self.assertIn("PKS  项目知识系统", text)
        self.assertIn("PROJECT KNOWLEDGE SYSTEM", text)
        self.assertIn("项目初始化", text)
        self.assertIn(f"产品版本：{manifest['product_version']}", text)
        self.assertEqual(pks.product_version(), manifest["product_version"])

    def test_banner_ascii_fallback_when_unicode_unsupported(self):
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            stream = _FakeStream()
            self.assertFalse(ui.supports_unicode(stream))
            text = ui.product_banner("1.0", stream=stream)
        for ch in "╔╗╚╝═║":
            self.assertNotIn(ch, text)
        self.assertIn("+", text)
        self.assertIn("|", text)
        self.assertIn("PKS  项目知识系统", text)

    def test_encoding_fallback_detects_ascii_stream(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PKS_ASCII", None)
            self.assertFalse(ui.supports_unicode(_FakeStream(encoding="ascii")))
            self.assertTrue(ui.supports_unicode(_FakeStream(encoding="utf-8")))

    def test_box_display_width_consistent(self):
        lines = ui.product_banner("0.1.0-dev", stream=_FakeStream())
        widths = {ui.display_width(line) for line in lines.splitlines()}
        self.assertEqual(len(widths), 1, lines)
        self.assertEqual(len(lines.splitlines()[0]) - 2, ui.BOX_WIDTH + 2)

    def test_color_only_when_tty_and_no_color_respected(self):
        tty = _FakeStream(tty=True)
        # Windows 上颜色需真实控制台 VT 支持；FakeStream 无控制台句柄，
        # 这里 mock VT 检测为可用，以验证"VT 可用时输出颜色"分支。
        with mock.patch.object(ui, "_windows_vt_enabled", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NO_COLOR", None)
            os.environ.pop("PKS_NO_COLOR", None)
            os.environ.pop("TERM", None)
            colored = ui.format_status("done", "仓库克隆", stream=tty)
            self.assertIn("\033[", colored)
            import re
            plain_colored = re.sub(r"\x1b\[[0-9;]*m", "", colored)
            self.assertIn("[完成] 仓库克隆", plain_colored)
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                plain = ui.format_status("done", "仓库克隆", stream=tty)
            self.assertNotIn("\033[", plain)
            self.assertIn("[完成] 仓库克隆", plain)
        non_tty = _FakeStream(tty=False)
        self.assertNotIn("\033[", ui.format_status("done", "x", stream=non_tty))

    def test_status_is_not_expressed_only_by_icon(self):
        text = ui.format_status("failed", "远端仓库验证", stream=_FakeStream())
        self.assertIn("[失败] 远端仓库验证", text)


class TestWizardVisualEmphasis(unittest.TestCase):
    """关键字段、默认值和当前输入提示具有明确层级，且纯文本降级一致。"""

    def _color_env(self):
        return (
            mock.patch.dict(os.environ, {"TERM": "xterm"}, clear=True),
            mock.patch.object(ui, "_windows_vt_enabled", return_value=True),
        )

    def test_field_block_highlights_label_required_mark_and_default(self):
        env, vt = self._color_env()
        with env, vt:
            rendered = ui.field_block(
                "代码来源", "选择远端或本地仓库。",
                required=True, mark="必选",
                default="远端仓库（选项 1）",
                stream=_FakeStream(tty=True),
            )
        self.assertIn("\033[1;36m代码来源", rendered)
        self.assertIn("\033[1;33m必选", rendered)
        self.assertIn("\033[1;32m远端仓库", rendered)

    def test_prompt_highlights_question_and_options(self):
        env, vt = self._color_env()
        with env, vt:
            rendered = ui.format_prompt(
                "请选择代码来源 [1=远端仓库（默认） / 2=已有本地仓库]：",
                stream=_FakeStream(tty=True),
            )
        self.assertIn("\033[1;36m请选择代码来源 ", rendered)
        self.assertIn("\033[1;33m[1=远端仓库（默认） / 2=已有本地仓库]", rendered)

    def test_navigation_commands_are_highlighted(self):
        env, vt = self._color_env()
        with env, vt:
            rendered = ui.format_navigation_hint(
                "可用操作：:back=返回；:cancel=取消。",
                stream=_FakeStream(tty=True),
            )
        self.assertIn("\033[1;36m可用操作：", rendered)
        self.assertIn(":\033[1;33mback", rendered)
        self.assertIn(":\033[1;33mcancel", rendered)

    def test_no_color_environment_keeps_readable_plain_text(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=True):
            stream = _FakeStream(tty=True)
            field = ui.field_block(
                "项目名称", "留空时自动生成。", stream=stream
            )
            prompt = ui.format_prompt(
                "请输入项目名称 [回车自动生成]：", stream=stream
            )
            nav = ui.format_navigation_hint(
                "可用操作：back=返回；cancel=取消。", stream=stream
            )
        for rendered in (field, prompt, nav):
            self.assertNotIn("\033[", rendered)
        self.assertIn("项目名称（选填）", field)
        self.assertIn("回车自动生成", prompt)
        self.assertIn("back=返回", nav)
        self.assertIn("cancel=取消", nav)


class TestWizardPromptsZhAndBranches(unittest.TestCase):
    def _args(self):
        return argparse.Namespace(workspace=None, backend=None, frontend=None,
                                  app=None, repo=[], project_name=None,
                                  project_id=None)

    def test_prompts_chinese_and_independent_branches(self):
        answers = iter([
            "演示项目", "", "",                       # 名称/Workspace/实例目录
            "https://git.example.com/org/api.git", "feature/login",   # 后端+分支
            "https://git.example.com/org/web.git", "develop",         # 前端+分支
            "docs=https://git.example.com/org/docs.git", "release/docs",  # 附加+分支
            "",                                                     # 附加仓库结束
            "",                                                     # Project ID
        ])
        prompts: list[str] = []

        def fake_ask(prompt, *a, **k):
            prompts.append(prompt)
            return next(answers)

        with mock.patch.object(pks, "ask_input", side_effect=fake_ask), \
                mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
                mock.patch.object(pks, "instance_quick_check", return_value=[]):
            _, out = capture(lambda: pks.build_init_plan(self._args(), interactive=True))
        joined = "\n".join(prompts)
        for phrase in ("项目名称", "工作区路径", "PKS 实例目录", "Git 地址", "代码分支"):
            self.assertIn(phrase, joined)
        # 内容标题与步骤导航职责分离，不再重复「一、项目初始化配置」
        self.assertIn("项目基本信息", out)
        self.assertIn("代码仓库配置", out)
        self.assertTrue(any(p == "请输入工作区路径：" for p in prompts))
        self.assertTrue(any(p == "请输入 PKS 实例目录路径：" for p in prompts))
        self.assertIn("[后端仓库]", out)
        self.assertIn("[前端仓库]", out)
        self.assertIn("[附加仓库]", out)

    def test_branch_not_asked_when_url_empty(self):
        prompts: list[str] = []
        answers = iter(["", "", "", "https://git.example.com/org/api.git",
                        "", "", "", ""])

        def fake_ask(prompt, *a, **k):
            prompts.append(prompt)
            return next(answers)

        with mock.patch.object(pks, "ask_input", side_effect=fake_ask), \
                mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
                mock.patch.object(pks, "instance_quick_check", return_value=[]):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(sum("代码分支" in p for p in prompts), 1)
        self.assertEqual(plan.repositories[0].branch, "")

    def test_invalid_branch_re_asks(self):
        answers = iter([
            "", "", "",
            "https://git.example.com/org/api.git", "bad branch", "feature/ok",
            "", "", "", "",
        ])
        with mock.patch.object(pks, "ask_input",
                               side_effect=lambda *a, **k: next(answers)), \
                mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
                mock.patch.object(pks, "instance_quick_check", return_value=[]):
            with mock.patch("sys.stdout", new_callable=io.StringIO) as buf:
                plan, _ = pks.build_init_plan(self._args(), interactive=True)
        out = buf.getvalue()
        self.assertIn("分支名称无效", out)
        self.assertEqual(plan.repositories[0].branch, "feature/ok")


class TestBranchArgumentValidation(unittest.TestCase):
    def _args(self, **kw):
        base = dict(workspace=None, backend=None, backend_branch=None,
                    frontend=None, frontend_branch=None, app=None,
                    app_branch=None, repo=[], repo_branch=[],
                    project_name=None, project_id=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_validate_branch_name(self):
        for ok_name in ("", "develop", "feature/login", "release/v1.2"):
            ok, msg = pks.validate_branch_name(ok_name)
            self.assertTrue(ok, (ok_name, msg))
        for bad in ("bad branch", "-leading", "a..b"):
            ok, msg = pks.validate_branch_name(bad)
            self.assertFalse(ok, bad)
            self.assertIn("分支", msg)

    def test_collect_repos_with_independent_branches(self):
        args = self._args(
            backend="https://git.example.com/org/api.git", backend_branch="feature/a",
            frontend="https://git.example.com/org/web.git", frontend_branch="feature/b",
            repo=["docs=https://git.example.com/org/docs.git"],
            repo_branch=["docs=develop"],
        )
        specs = pks.collect_repos_from_args(args)
        got = {s.id: s.branch for s in specs}
        self.assertEqual(got, {"backend": "feature/a", "frontend": "feature/b",
                               "docs": "develop"})

    def test_invalid_branch_rejected_as_usage_error(self):
        args = self._args(backend="https://git.example.com/org/api.git",
                          backend_branch="bad branch")
        with self.assertRaises(pks.SystemExitWithCode) as cm:
            pks.collect_repos_from_args(args)
        self.assertEqual(cm.exception.code, pks.EXIT_USAGE)
        self.assertIn("分支", cm.exception.message)

    def test_plan_hash_includes_selected_branch(self):
        def make(branch):
            return pks.InitPlan(
                project_name="demo", project_id="demo", workspace="/tmp/demo",
                instance_name=pks.INSTANCE_NAME,
                repositories=[pks.RepositorySpec(
                    id="backend", clone_url="https://git.example.com/a/b.git",
                    target_name="backend", branch=branch)])
        default_plan = make("")
        branch_plan = make("develop")
        other_plan = make("feature/x")
        self.assertNotIn("branch", default_plan.canonical()["repositories"][0])
        self.assertEqual(branch_plan.canonical()["repositories"][0]["branch"], "develop")
        self.assertNotEqual(default_plan.plan_hash(), branch_plan.plan_hash())
        self.assertNotEqual(branch_plan.plan_hash(), other_plan.plan_hash())
        self.assertEqual(branch_plan.plan_hash(), make("develop").plan_hash())

    def test_branch_without_url_rejected(self):
        args = self._args(backend_branch="develop")
        with self.assertRaises(pks.SystemExitWithCode) as cm:
            pks.collect_repos_from_args(args)
        self.assertEqual(cm.exception.code, pks.EXIT_USAGE)
        self.assertIn("--backend-branch", cm.exception.message)

    def test_unknown_repo_branch_target_rejected(self):
        args = self._args(backend="https://git.example.com/org/api.git",
                          repo_branch=["nope=develop"])
        with self.assertRaises(pks.SystemExitWithCode) as cm:
            pks.collect_repos_from_args(args)
        self.assertEqual(cm.exception.code, pks.EXIT_USAGE)
        self.assertIn("nope", cm.exception.message)

    def test_plan_renders_chinese_branch_and_redacts_credentials(self):
        plan = pks.InitPlan(
            project_name="演示", project_id="demo", workspace="/tmp/demo",
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url="https://user:super-secret@git.example.com/a/b.git",
                target_name="backend", branch="feature/login", insecure_http=False)])
        # render_plan 对 URL 脱敏展示
        text = pks.render_plan(plan, "AGENTS.md", "will_create", [], resume=False)
        self.assertNotIn("super-secret", text)
        self.assertIn("代码分支    ：feature/login", text)
        self.assertIn("三、初始化计划", text)


class BranchExecutionBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-ux002-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def backend_bare(self, name: str = "backend-bare",
                     branches: dict[str, dict[str, str]] | None = None) -> Path:
        default = {"README.md": "# demo-backend\n演示后端。\n", "pom.xml": POM,
                   "branch.txt": "main\n"}
        return make_bare(self.tmp / f"{name}.git", default, branches or {
            "develop": {"branch.txt": "develop\n"},
            "feature/login": {"branch.txt": "feature/login\n"},
            "feature/ui": {"branch.txt": "feature/ui\n"},
        })

    def frontend_bare(self) -> Path:
        return make_bare(self.tmp / "frontend-bare.git",
                         {"package.json": PKG, "branch.txt": "main\n"},
                         {"feature/ui": {"branch.txt": "feature/ui\n"},
                          "develop": {"branch.txt": "develop\n"}})

    def run_plan(self, plan, entry, state, verbose=False):
        return capture(lambda: pks.execute_plan(
            plan, entry, state, plan.project_name, verbose=verbose))

    def profile(self, ws: Path) -> dict:
        return yaml.safe_load((ws / pks.INSTANCE_NAME / "project" / "PROFILE.yaml")
                              .read_text(encoding="utf-8"))

    def current_branch(self, path: Path) -> str:
        return sh("git", "-C", path, "branch", "--show-current").stdout.strip()


class TestBranchExecution(BranchExecutionBase):
    def test_default_branch_when_unspecified(self):
        ws = self.tmp / "ws-default"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "")])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertEqual(self.current_branch(ws / "backend"), "main")
        repos = self.profile(ws)["topology"]["repositories"]
        self.assertEqual(repos[0]["branch"], "main")
        self.assertIn("  代码分支    ：远端默认分支（自动选择）", pks.render_plan(
            plan, entry, "will_create", [], resume=False))

    def test_backend_custom_branch_real_clone(self):
        ws = self.tmp / "ws-feature"
        bare = self.backend_bare()
        plan, entry, state = make_plan(
            ws, [("backend", str(bare), "feature/login")])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertEqual(self.current_branch(ws / "backend"), "feature/login")
        self.assertEqual((ws / "backend" / "branch.txt")
                         .read_text(encoding="utf-8").strip(), "feature/login")
        repos = self.profile(ws)["topology"]["repositories"]
        self.assertEqual(repos[0]["branch"], "feature/login")
        self.assertIn("backend · feature/login", out)
        self.assertIn(str((ws / "backend").resolve()), out)
        self.assertIn("代码分支    ：feature/login", pks.render_plan(
            plan, entry, "will_create", [], resume=False))

    def test_frontend_and_backend_different_branches(self):
        ws = self.tmp / "ws-two"
        be = self.backend_bare()
        fe = self.frontend_bare()
        plan, entry, state = make_plan(ws, [
            ("backend", str(be), "develop"),
            ("frontend", str(fe), "feature/ui"),
        ])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertEqual(self.current_branch(ws / "backend"), "develop")
        self.assertEqual(self.current_branch(ws / "frontend"), "feature/ui")
        repos = {r["id"]: r for r in self.profile(ws)["topology"]["repositories"]}
        self.assertEqual(repos["backend"]["branch"], "develop")
        self.assertEqual(repos["frontend"]["branch"], "feature/ui")
        self.assertIn("backend · develop", out)
        self.assertIn(str((ws / "backend").resolve()), out)
        self.assertIn("frontend · feature/ui", out)
        self.assertIn(str((ws / "frontend").resolve()), out)

    def test_additional_repo_own_branch(self):
        ws = self.tmp / "ws-extra"
        be = self.backend_bare()
        docs = make_bare(self.tmp / "docs.git",
                         {"README.md": "# docs\n", "branch.txt": "main\n"},
                         {"release/docs": {"branch.txt": "release/docs\n"}})
        plan, entry, state = make_plan(ws, [
            ("backend", str(be), "develop"),
            ("docs", str(docs), "release/docs"),
        ])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertEqual(self.current_branch(ws / "docs"), "release/docs")
        repos = {r["id"]: r for r in self.profile(ws)["topology"]["repositories"]}
        self.assertEqual(repos["docs"]["branch"], "release/docs")
        self.assertIn("backend · develop", out)
        self.assertIn(str((ws / "backend").resolve()), out)
        self.assertIn("docs · release/docs", out)
        self.assertIn(str((ws / "docs").resolve()), out)

    def test_nonexistent_branch_fails_explicitly_without_fallback(self):
        ws = self.tmp / "ws-missing"
        bare = self.backend_bare()
        plan, entry, state = make_plan(
            ws, [("backend", str(bare), "no-such-branch")])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        self.assertIn("远端仓库不存在指定分支：no-such-branch", out)
        self.assertIn("不会自动回退到远端默认分支", out)
        self.assertIn("初始化失败摘要", out)
        self.assertIn("失败阶段   ：远端仓库验证", out)
        self.assertIn("失败仓库   ：backend", out)
        self.assertFalse((ws / "backend").exists())
        self.assertFalse((ws / pks.INSTANCE_NAME).exists())
        self.assertEqual(state["phase"], "paused")
        st = pks.load_state(ws)
        self.assertEqual(st["repositories"][0]["status"], "clone_failed")
        self.assertEqual(st["repositories"][0]["last_error_kind"], "branch_not_found")

    def test_actual_branch_mismatch_after_clone_blocks_placement(self):
        ws = self.tmp / "ws-mismatch"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "develop")])
        with mock.patch.object(pks, "git_current_branch", return_value="main"):
            rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        self.assertIn("branch_mismatch", out)
        self.assertIn("实际检出分支 main 与指定分支 develop 不一致", out)
        self.assertFalse((ws / "backend").exists())
        self.assertFalse((ws / pks.INSTANCE_NAME).exists())
        st = pks.load_state(ws)
        self.assertEqual(st["repositories"][0]["status"], "branch_mismatch")
        self.assertEqual(st["phase"], "paused")

    def test_resume_preserves_branch_and_plan_hash(self):
        ws = self.tmp / "ws-resume"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "develop")])
        with mock.patch.object(pks, "git_clone",
                               return_value=(128, "fatal: simulated network failure")):
            rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        st = pks.load_state(ws)
        self.assertEqual(st["plan_hash"], plan.plan_hash())
        self.assertEqual(st["repositories"][0]["branch"], "develop")
        # 重建计划（模拟 --resume 的哈希校验）并继续执行：分支不丢失
        restored = pks.InitPlan(
            project_name=plan.project_name, project_id=plan.project_id,
            workspace=plan.workspace, instance_name=plan.instance_name,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url=str(bare), target_name="backend",
                branch=st["repositories"][0]["branch"])])
        self.assertEqual(restored.plan_hash(), st["plan_hash"])
        rc2, out2 = self.run_plan(restored, entry, st)
        self.assertEqual(rc2, pks.EXIT_OK, out2)
        self.assertEqual(self.current_branch(ws / "backend"), "develop")

    def test_resume_staging_actual_branch_mismatch_pauses(self):
        ws = self.tmp / "ws-stage"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "develop")])
        run_id = state["run_id"]
        staging = pks.staging_root_for(ws, run_id) / "backend"
        staging.parent.mkdir(parents=True, exist_ok=True)
        sh("git", "clone", "--", str(bare), str(staging), check=True)
        # 人为模拟上次 Clone 实际落到 main（与指定分支不一致）但状态未放置
        state["repositories"][0]["status"] = "clone_failed"
        state["repositories"][0]["staging_path"] = str(staging)
        pks.save_state(ws, state)
        st = pks.load_state(ws)
        rc, out = self.run_plan(plan, entry, st)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        self.assertIn("branch_mismatch", out)
        self.assertFalse((ws / "backend").exists())
        self.assertEqual(st["repositories"][0]["status"], "branch_mismatch")

    def test_profile_merge_updates_observed_branch(self):
        from tools.bootstrap import b1_profile
        existing = {
            "topology": {"repositories": [
                {"id": "backend", "kind": "source", "branch": "main"}]},
            "project": {"shape": {"value": "single-repo", "status": "observed"}},
        }
        fresh = {
            "topology": {"repositories": [
                {"id": "backend", "kind": "source", "branch": "develop"}]},
            "project": {"shape": {"value": "single-repo", "status": "observed"}},
        }
        merged, _skipped = b1_profile.merge_profile(existing, fresh)
        self.assertEqual(merged["topology"]["repositories"][0]["branch"], "develop")


class TestInitUxEndToEnd(BranchExecutionBase):
    def test_progress_summary_and_subs_scripts_chinese(self):
        ws = self.tmp / "ws-ux"
        bare = self.backend_bare()
        plan, entry, state = make_plan(
            ws, [("backend", str(bare), "feature/login")])
        rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK, out)
        # 分区（Banner 由 cmd_init 展示，CLI 用例覆盖；execute_plan 展示进度与结果）
        self.assertIn("四、初始化执行进度", out)
        self.assertIn("初始化完成 · 远端仓库接入", out)
        # 状态标签与阶段顺序
        for phrase in ("[完成] 远端仓库验证：backend",
                       "[完成] 项目代码准备：backend",
                       "[完成] 项目代码放置：backend",
                       "[完成] 创建项目知识环境",
                       "[完成] 整理项目基础信息",
                       "[完成] 实例完整性校验",
                       "[完成] 临时目录清理",
                       "[完成] Agent 入口配置"):
            self.assertIn(phrase, out)
        self.assertEqual(out.count("临时目录清理"), 1)
        self.assertNotIn("已清理本次初始化过程目录", out)
        self.assertNotIn("AGENTS.md=已创建；CLAUDE.md=已创建", out)
        self.assertIn("[执行中]", out)
        # 正常模式只显示阶段级进度，不输出 B0 / B1 子脚本内部明细。
        for phrase in (
            "[执行中] 创建项目知识环境",
            "[完成] 创建项目知识环境",
            "[执行中] 整理项目基础信息",
            "[完成] 整理项目基础信息",
        ):
            self.assertIn(phrase, out)
        for hidden_detail in (
            "== PKS 初始化阶段：B0 项目安装与关联 ==",
            "已创建 Workspace 定位指针",
            "已安装 PKS 实例模板",
            "== PKS 初始化阶段：B1 最小项目画像 ==",
            "已完成仓库有限只读发现",
            "已生成项目画像 PROFILE.yaml",
            "[通过] Profile Schema 校验",
            "== PKS 初始化阶段摘要：B1 最小项目画像 ==",
            "项目形态：单仓库",
            "主要语言：Java",
            "阶段状态：B1=completed",
        ):
            self.assertNotIn(hidden_detail, out)
        # B1 的用户价值结果应保留为压缩画像，而不是随内部日志一起隐藏。
        self.assertIn("项目画像：单仓库 · Java · 后端开发", out)
        self.assertIn("项目用途：演示后端。", out)
        self.assertIn("待补充：主要框架", out)
        # 最终结果页：成功状态简洁、重复字段隐藏、关键边界保留。
        result = out.split("初始化完成 · 远端仓库接入", 1)[1]
        for phrase in (
            "状态：可开始首个真实任务（ready_for_first_task）",
            "项目名称", "Workspace", "PKS 实例",
            "代码仓库", "backend · feature/login",
            "Agent 入口", "AGENTS.md：已创建", "CLAUDE.md：已创建",
            "初始化检查", "项目知识环境创建、项目基础信息整理、实例校验与完整检查均通过",
            "通过 ", "失败 0", "跳过 ", "阻断 0",
            "仓库完整性：通过", "后续任务",
            "尚未进行首次任务深入发现；初始化仅整理了有限的项目基础信息，未运行项目构建/测试或安装依赖。",
            "下一步：",
        ):
            self.assertIn(phrase, result)
        self.assertNotIn("Project ID", result)
        self.assertNotIn("CLAUDE.md：不适用", result)
        self.assertNotIn("五、初始化结果", result)
        self.assertNotIn("接入方式：", result)
        self.assertNotIn("检查结果：[通过]", result)
        self.assertNotIn("SUMMARY:", result)
        # 正常模式隐藏重复校验明细与原始子脚本输出
        self.assertNotIn("原始技术输出", out)
        self.assertNotIn("仓库路径可解析：backend", out)
        for internal_phase_term in ("B0", "B1", "B2", "staging"):
            self.assertNotIn(internal_phase_term, out)
        # 子脚本输出不再使用英文状态标签
        for bad in ("[Passed]", "[Failed]", "[Skipped]", "[Blocked]",
                    "== PKS B0", "== PKS B1", "Profile Schema 校验：Passed",
                    "SUMMARY: Passed=", "SUMMARY: ALL Passed"):
            self.assertNotIn(bad, out)

        # validate_instance.py 中文输出
        v = run_script("validate_instance.py", "--instance", str(ws / pks.INSTANCE_NAME))
        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)
        self.assertIn("[通过]", v.stdout)
        self.assertIn("实例配置校验摘要：通过=", v.stdout)
        self.assertNotIn("Passed", v.stdout)

        # 模拟 Windows 系统代码页（GBK/CP936）：即使父进程按 UTF-8 捕获，
        # pks_check.py 在管道模式下也必须主动输出 UTF-8，避免中文 SUMMARY 乱码。
        cp936_env = dict(os.environ)
        cp936_env["PYTHONIOENCODING"] = "cp936"
        c = subprocess.run(
            [PY, str(TOOLS / "quality" / "pks_check.py"), "all",
             "--instance", str(ws / pks.INSTANCE_NAME)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=cp936_env,
        )
        self.assertEqual(c.returncode, 0, c.stdout[-600:] + c.stderr)
        self.assertIn("[通过] config.yaml -> config.schema.json", c.stdout)
        self.assertRegex(c.stdout, r"SUMMARY: 通过=\d+ 失败=0 跳过=\d+ 阻断=0")
        self.assertNotIn("ͨ��", c.stdout)
        self.assertNotIn("ʧ��", c.stdout)
        self.assertNotIn("Passed=", c.stdout)
        self.assertNotIn("[Passed]", c.stdout)

    def test_git_clone_streams_actual_progress_to_callback(self):
        class FakeProcess:
            def __init__(self):
                self.stderr = io.StringIO(
                    "Receiving objects:  10% (1/10), 1.00 KiB | 1.00 MiB/s\r"
                    "Receiving objects: 100% (10/10), 8.00 KiB | 2.00 MiB/s\n"
                )
                self.returncode = 0

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                self.returncode = -9

        fake = FakeProcess()
        progress = []
        target = self.tmp / "streamed-clone"
        with mock.patch.object(pks.subprocess, "Popen", return_value=fake) as popen:
            rc, stderr = pks.git_clone(
                "https://git.example.com/org/backend.git",
                target,
                progress_callback=progress.append,
            )

        self.assertEqual(rc, 0)
        self.assertEqual(len(progress), 2)
        self.assertIn("Receiving objects:  10%", progress[0])
        self.assertIn("Receiving objects: 100%", progress[1])
        self.assertIn("--progress", popen.call_args.args[0])
        self.assertIn("Receiving objects: 100%", stderr)

    def test_clone_progress_callback_reports_real_phases_without_excessive_noise(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            report = pks.clone_progress_callback("backend")
            report("Receiving objects:  10% (1/10)")
            report("Receiving objects:  19% (2/10)")
            report("Receiving objects:  20% (3/10)")
            report("Receiving objects:  24% (4/10)")
            report("Receiving objects:  25% (5/10)")
            report("Receiving objects:  50% (6/10)")
            report("Receiving objects:  75% (8/10)")
            report("Receiving objects: 100% (10/10)")
            report("Resolving deltas: 100% (10/10)")

        rendered = output.getvalue()
        self.assertIn("接收对象 10%", rendered)
        self.assertNotIn("接收对象 19%", rendered)
        self.assertNotIn("接收对象 20%", rendered)
        self.assertIn("接收对象 25%", rendered)
        self.assertIn("接收对象 50%", rendered)
        self.assertIn("接收对象 75%", rendered)
        self.assertIn("接收对象 100%", rendered)
        self.assertIn("解析差异 100%", rendered)

    def test_clone_progress_callback_uses_single_dynamic_line_on_tty(self):
        class TTYBuffer(io.StringIO):
            def isatty(self):
                return True

        output = TTYBuffer()
        with mock.patch.object(pks.sys, "stdout", output):
            report = pks.clone_progress_callback("backend")
            report("Receiving objects:  10% (1/10)")
            report("Receiving objects:  20% (2/10)")
            report("Receiving objects:  60% (6/10)")
            report("Resolving deltas:  40% (4/10)")
            report("Resolving deltas: 100% (10/10)")
            report.finish()

        rendered = output.getvalue()
        self.assertIn("\r", rendered)
        self.assertIn("接收对象 10%", rendered)
        self.assertIn("接收对象 60%", rendered)
        self.assertIn("解析差异 100%", rendered)
        # 两个阶段各占一行，阶段内部百分比通过回车原位更新。
        self.assertEqual(rendered.count("\n"), 2)

    def test_cleanup_run_state_reports_real_result_and_preserves_unowned_files(self):
        workspace = self.tmp / "cleanup-preserve"
        state = {"run_id": "cleanup-run-001"}
        state_path = pks.state_file(workspace)
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        staging = pks.staging_root_for(workspace, state["run_id"])
        staging.mkdir(parents=True)
        (staging / "temporary.txt").write_text("owned by this run", encoding="utf-8")
        backup = state_path.with_name("state.json.bak")
        backup.write_text("preserve", encoding="utf-8")

        cleaned, detail = pks.cleanup_run_state(workspace, state)
        self.assertTrue(cleaned)
        self.assertIn("保留未授权删除的备份/其他文件", detail)
        self.assertIn("state.json.bak", detail)
        self.assertFalse(staging.exists())
        self.assertTrue(backup.is_file())
        self.assertTrue(state_path.parent.is_dir())

        mismatch_workspace = self.tmp / "cleanup-mismatch"
        mismatch_state = {"run_id": "current-run"}
        mismatch_path = pks.state_file(mismatch_workspace)
        mismatch_path.parent.mkdir(parents=True)
        mismatch_path.write_text(
            json.dumps({"run_id": "different-run"}), encoding="utf-8"
        )
        mismatch_staging = pks.staging_root_for(
            mismatch_workspace, mismatch_state["run_id"]
        )
        mismatch_staging.mkdir(parents=True)
        (mismatch_staging / "keep.txt").write_text("keep", encoding="utf-8")

        cleaned, detail = pks.cleanup_run_state(mismatch_workspace, mismatch_state)
        self.assertFalse(cleaned)
        self.assertIn("run_id 与本次执行不一致", detail)
        self.assertTrue(mismatch_staging.is_dir())
        self.assertTrue(mismatch_path.is_file())

    def test_cleanup_run_state_keeps_malformed_state_for_diagnosis(self):
        workspace = self.tmp / "cleanup-malformed"
        state = {"run_id": "malformed-run"}
        state_path = pks.state_file(workspace)
        state_path.parent.mkdir(parents=True)
        state_path.write_text("{not-json", encoding="utf-8")
        staging = pks.staging_root_for(workspace, state["run_id"])
        staging.mkdir(parents=True)

        cleaned, detail = pks.cleanup_run_state(workspace, state)
        self.assertFalse(cleaned)
        self.assertIn("状态文件无法读取", detail)
        self.assertTrue(staging.is_dir())
        self.assertTrue(state_path.is_file())

    def test_agent_entry_progress_warns_when_manual_merge_is_required(self):
        workspace = self.tmp / "agent-entry-manual-merge"
        workspace.mkdir()
        (workspace / "AGENTS.md").write_text(
            "# Existing instructions\nKeep this file unchanged.\n",
            encoding="utf-8",
        )
        plan = pks.InitPlan(
            project_name="manual-merge",
            project_id="manual-merge",
            workspace=str(workspace),
            instance_name=pks.INSTANCE_NAME,
            repositories=[],
        )
        state = {
            "agent_entry_status": "will_create",
            "pending_items": [],
        }

        with mock.patch.object(pks, "update_workspace_pointer"), \
             mock.patch.object(pks, "save_state"):
            _value, rendered = capture(
                lambda: pks.finalize_agent_entry(plan, state, verbose=False)
            )

        self.assertEqual(state["agent_entry_status"], "needs_manual_merge")
        self.assertIn("[警告] Agent 入口待人工合并", rendered)
        self.assertNotIn("[完成] Agent 入口配置", rendered)
        self.assertNotIn("AGENTS.md=已存在但需人工合并", rendered)
        self.assertIn("原有 AGENTS.md 已保留", rendered)

    def test_verbose_shows_details_and_raw_output(self):
        ws = self.tmp / "ws-verbose"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "")])
        rc, out = self.run_plan(plan, entry, state, verbose=True)
        self.assertEqual(rc, pks.EXIT_OK, out)
        self.assertIn("原始技术输出（stdout）：", out)
        self.assertIn("[通过] 实例配置校验（validate_instance.py", out)
        self.assertIn("仓库路径可解析：backend", out)
        self.assertIn("内部状态：agent_entry_status=", out)
        # 详细模式仍可查看 B0 / B1 子脚本的完整成功输出。
        for phrase in (
            "== PKS 初始化阶段：B0 项目安装与关联 ==",
            "已创建 Workspace 定位指针",
            "== PKS 初始化阶段：B1 最小项目画像 ==",
            "已完成仓库有限只读发现",
            "已生成项目画像 PROFILE.yaml",
            "[通过] Profile Schema 校验",
            "== PKS 初始化阶段摘要：B1 最小项目画像 ==",
        ):
            self.assertIn(phrase, out)

    def test_b1_compact_summary_separates_pending_fields_from_profile_unknown_count(self):
        summary = (
            "项目形态：单仓库（single-repo）\n"
            "项目用途：待确认\n"
            "主要语言：Java\n"
            "主要框架：尚未识别\n"
            "项目能力：后端开发\n"
            "未知信息：1 项（见 PROFILE.yaml unknowns）\n"
        )
        _value, rendered = capture(
            lambda: pks._print_b1_compact_summary(summary)
        )
        self.assertIn("待补充：项目用途、主要框架（画像中记录未知项 1 项）", rendered)
        self.assertNotIn("共 1 项未知信息", rendered)

    def test_bootstrap_subprocess_output_is_compact_by_default_and_detailed_on_demand(self):
        ws = self.tmp / "ws-subprocess-output"
        bare = self.backend_bare()
        plan, entry, _state = make_plan(ws, [("backend", str(bare), "")])

        runners = (
            ("B0", lambda verbose: pks.run_b0(plan, entry, verbose=verbose)),
            ("B1", lambda verbose: pks.run_b1(
                plan, plan.project_name, verbose=verbose
            )),
        )
        for label, invoke in runners:
            stdout = (
                f"== PKS 初始化阶段：{label} 内部执行 ==\n"
                f"{label} internal success detail\n"
            )
            if label == "B1":
                stdout += (
                    "== PKS 初始化阶段摘要：B1 最小项目画像 ==\n"
                    "项目形态：单仓库（single-repo）\n"
                    "项目用途：待确认\n"
                    "主要语言：Java\n"
                    "主要框架：Spring Boot\n"
                    "项目能力：后端开发\n"
                    "未知信息：1 项（见 PROFILE.yaml unknowns）\n"
                )
            success = type("Process", (), {
                "returncode": 0, "stdout": stdout, "stderr": ""
            })()
            with self.subTest(stage=label, mode="normal"):
                with mock.patch.object(pks.subprocess, "run", return_value=success):
                    _value, normal_output = capture(lambda: invoke(False))
                if label == "B1":
                    self.assertIn(
                        "项目画像：单仓库 · Java · Spring Boot · 后端开发",
                        normal_output,
                    )
                    self.assertIn(
                        "待补充：项目用途（画像中记录未知项 1 项）", normal_output
                    )
                    self.assertNotIn("B1 internal success detail", normal_output)
                else:
                    self.assertEqual(normal_output, "")

            with self.subTest(stage=label, mode="verbose"):
                with mock.patch.object(pks.subprocess, "run", return_value=success):
                    _value, verbose_output = capture(lambda: invoke(True))
                self.assertIn(f"{label} 原始技术输出（stdout）：", verbose_output)
                self.assertIn(f"{label} internal success detail", verbose_output)

            failure = type("Process", (), {
                "returncode": 1,
                "stdout": f"{label} normal stdout",
                "stderr": f"{label} failure diagnostic",
            })()
            with self.subTest(stage=label, mode="failure"):
                with mock.patch.object(pks.subprocess, "run", return_value=failure):
                    _value, failure_output = capture(lambda: invoke(False))
                self.assertIn(f"{label} 原始技术输出（stderr）：", failure_output)
                self.assertIn(f"{label} failure diagnostic", failure_output)
                self.assertNotIn(f"{label} normal stdout", failure_output)

            stdout_only_failure = type("Process", (), {
                "returncode": 1,
                "stdout": f"{label} stdout-only failure diagnostic",
                "stderr": "",
            })()
            with self.subTest(stage=label, mode="failure-stdout-fallback"):
                with mock.patch.object(
                    pks.subprocess, "run", return_value=stdout_only_failure
                ):
                    _value, fallback_output = capture(lambda: invoke(False))
                self.assertIn(
                    f"{label} 原始技术输出（stdout）：", fallback_output
                )
                self.assertIn(
                    f"{label} stdout-only failure diagnostic", fallback_output
                )

    def test_failure_summary_normal_vs_verbose(self):
        ws = self.tmp / "ws-fail"
        bare = self.backend_bare()
        lines = "\n".join(f"fatal-line-{i}" for i in range(15))
        plan, entry, state = make_plan(ws, [("backend", str(bare), "develop")])
        with mock.patch.object(pks, "git_clone", return_value=(128, lines)):
            rc, out = self.run_plan(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        self.assertIn("初始化失败摘要", out)
        for field in ("失败阶段   ：项目代码准备", "失败仓库   ：backend",
                      "失败命令   ：git clone --branch develop",
                      "失败原因", "已完成阶段 ：", "部分放置   ：",
                      "清理状态   ：尚未清理", "恢复建议   ："):
            self.assertIn(field, out)
        self.assertIn("fatal-line-14", out)
        self.assertNotIn("fatal-line-0", out)

        ws2 = self.tmp / "ws-fail-verbose"
        plan2, entry2, state2 = make_plan(ws2, [("backend", str(bare), "develop")])
        with mock.patch.object(pks, "git_clone", return_value=(128, lines)):
            rc2, out2 = self.run_plan(plan2, entry2, state2, verbose=True)
        self.assertEqual(rc2, pks.EXIT_PAUSED, out2)
        self.assertIn("完整", out2)
        self.assertIn("fatal-line-0", out2)
        self.assertIn("fatal-line-14", out2)

    def test_cli_dry_run_chinese_and_no_ansi_when_no_color(self):
        ws = self.tmp / "cli-dry"
        env = dict(os.environ, NO_COLOR="1")
        r = subprocess.run(
            [PY, str(PRODUCT_ROOT / "pks.py"), "init", "--non-interactive",
             "--yes", "--dry-run", "--project-name", "演示",
             "--project-id", "demo", "--workspace", str(ws),
             "--backend", "https://git.example.com/org/api.git",
             "--backend-branch", "feature/login"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("\033[", r.stdout)
        for phrase in ("PKS  项目知识系统", "三、初始化计划", "演示",
                       "feature/login", "Project ID", "不执行", "[提示] dry-run"):
            self.assertIn(phrase, r.stdout)
        self.assertFalse(ws.exists())

    def test_failure_raw_output_redacts_credentials(self):
        ws = self.tmp / "ws-redact"
        bare = self.backend_bare()
        plan, entry, state = make_plan(ws, [("backend", str(bare), "develop")])
        leak = ("fatal: unable to access "
                "'https://user:topsecret@git.example.com/org/api.git/': 403")
        with mock.patch.object(pks, "git_clone", return_value=(128, leak)):
            rc, out = self.run_plan(plan, entry, state, verbose=True)
        self.assertEqual(rc, pks.EXIT_PAUSED, out)
        self.assertNotIn("topsecret", out)
        self.assertIn("https://***@git.example.com/org/api.git", out)

    def test_cli_branch_credentials_not_leaked(self):
        ws = self.tmp / "cli-cred"
        r = subprocess.run(
            [PY, str(PRODUCT_ROOT / "pks.py"), "init", "--non-interactive",
             "--yes", "--dry-run", "--workspace", str(ws),
             "--backend", "https://user:topsecret@git.example.com/org/api.git"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("topsecret", r.stdout + r.stderr)
        self.assertIn("不允许", r.stdout + r.stderr)

    def test_unexpected_error_chinese_and_verbose_traceback(self):
        with mock.patch.object(pks, "cmd_init", side_effect=RuntimeError("boom")):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = pks.main(["init", "--verbose"])
            self.assertEqual(rc, pks.EXIT_ERROR)
            self.assertIn("发生未预期错误", err_buf.getvalue())
            self.assertIn("RuntimeError: boom", err_buf.getvalue())
            self.assertIn("Traceback", err_buf.getvalue())

        with mock.patch.object(pks, "cmd_init", side_effect=RuntimeError("boom")):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = pks.main(["init"])
            self.assertEqual(rc, pks.EXIT_ERROR)
            self.assertIn("发生未预期错误", err_buf.getvalue())
            self.assertNotIn("Traceback", err_buf.getvalue())

    def test_doctor_chinese(self):
        r = subprocess.run([PY, str(PRODUCT_ROOT / "pks.py"), "doctor"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PKS doctor：本机与产品检查", r.stdout)
        self.assertIn("[通过] Python 3.11+", r.stdout)
        self.assertIn("SUMMARY: 全部通过", r.stdout)
        self.assertNotIn("[Passed]", r.stdout)
        self.assertNotIn("[Info]", r.stdout)



class TestInitializationResultSummary(unittest.TestCase):
    def test_failed_result_keeps_failure_details_and_pending_entry_actions(self):
        plan = pks.InitPlan(
            project_name="demo",
            project_id="demo-id",
            workspace="/tmp/demo-workspace",
            instance_name=pks.INSTANCE_NAME,
            repositories=[],
        )
        _result, output = capture(lambda: pks.render_initialization_result(
            plan,
            "none",
            source_mode="已有本地仓库接入（不 Clone）",
            overall_status="ready_for_first_task",
            repositories=[{
                "id": "backend",
                "branch": "main",
                "path": "/tmp/demo-workspace/backend",
            }],
            stage_results={"B0": "completed", "B1": False},
            counts={"passed": 3, "failed": 1, "skipped": 0, "blocked": 1},
            validation_ok=False,
            check_ok=False,
            source_integrity_ok=False,
            source_integrity_detail="接入前后快照不一致，需人工核对",
            agent_entry_status="needs_manual_merge",
            claude_entry_status="error(PermissionError)",
            check_summary="SUMMARY: 通过=3 失败=1 跳过=0 阻断=1",
            success=False,
        ))
        for phrase in (
            "初始化未完成 · 已有本地仓库接入",
            "状态：暂不可开始任务（ready_for_first_task）",
            "Project ID：demo-id",
            "项目知识环境创建：通过", "项目基础信息整理：未通过", "实例校验：未通过", "完整检查：未通过",
            "通过 3 · 失败 1 · 跳过 0 · 阻断 1",
            "源码保护：未通过（接入前后快照不一致，需人工核对）",
            "AGENTS.md：已存在但需人工合并（未覆盖）",
            "CLAUDE.md：创建失败：PermissionError",
            "检查摘要：SUMMARY: 通过=3 失败=1 跳过=0 阻断=1",
            "尚未进行首次任务深入发现",
        ):
            self.assertIn(phrase, output)
        self.assertNotIn("下一步：进入 Workspace", output)


class TestBrownfieldAttach(BranchExecutionBase):
    def make_local_repo(self, path: Path, files: dict[str, str]) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            target = path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        sh("git", "-C", path, "init", "-b", "main", check=True)
        sh("git", "-C", path, *GIT_IDENTITY, "add", "-A", check=True)
        sh("git", "-C", path, *GIT_IDENTITY, "commit", "-m", "initial", check=True)
        return path

    def run_attach(self, *args: str):
        # Compatibility name in the test class only; the public command is unified as init.
        normalized = ["--local-repo" if str(a) == "--repo" else str(a) for a in args]
        if "--non-interactive" not in normalized:
            normalized.append("--non-interactive")
        return capture(lambda: pks.main(["init", *normalized]))

    def test_local_repository_option_is_under_init_only(self):
        parser = pks.build_parser()
        subparsers = next(action for action in parser._actions
                          if isinstance(action, __import__("argparse")._SubParsersAction))
        self.assertIn("init", subparsers.choices)
        self.assertNotIn("attach", subparsers.choices)
        init_parser = subparsers.choices["init"]
        option_strings = {
            option for action in init_parser._actions for option in action.option_strings
        }
        self.assertIn("--local-repo", option_strings)

    def test_attach_existing_multi_repo_workspace_without_touching_sources(self):
        ws = self.tmp / "existing-workspace"
        ws.mkdir()
        (ws / "README.md").write_text("# Existing application\n", encoding="utf-8")
        agents = (
            "# Existing Agent instructions\n"
            "The project-pks directory stores PKS metadata only.\n"
            "Do not replace this file.\n"
        )
        (ws / "AGENTS.md").write_text(agents, encoding="utf-8")
        backend = self.make_local_repo(ws / "backend", {
            "pom.xml": POM,
            "src/main/java/App.java": "public class App {}\n",
        })
        frontend = self.make_local_repo(ws / "frontend", {
            "package.json": PKG,
            "src/main.ts": "export const ready = true;\n",
        })
        # Brownfield means the existing worktree may be dirty; Attach must preserve it.
        (backend / "src/main/java/App.java").write_text(
            "public class App { // local uncommitted edit\n}\n", encoding="utf-8")
        (backend / "local-notes.txt").write_text("keep me\n", encoding="utf-8")
        before = {
            "backend": pks._attach_git_snapshot(backend),
            "frontend": pks._attach_git_snapshot(frontend),
        }
        readme_before = (ws / "README.md").read_bytes()
        agents_before = (ws / "AGENTS.md").read_bytes()

        rc, output = self.run_attach(
            "--workspace", ws,
            "--repo", "backend=backend",
            "--repo", "frontend=frontend",
            "--yes",
        )
        self.assertEqual(rc, pks.EXIT_OK, output)
        instance = ws / pks.INSTANCE_NAME
        self.assertTrue((instance / ".pks" / "config.yaml").is_file())
        self.assertTrue((instance / "project" / "PROFILE.yaml").is_file())
        self.assertTrue((ws / ".pks-workspace.yaml").is_file())
        self.assertEqual((ws / "README.md").read_bytes(), readme_before)
        self.assertEqual((ws / "AGENTS.md").read_bytes(), agents_before)
        self.assertEqual(pks._attach_git_snapshot(backend), before["backend"])
        self.assertEqual(pks._attach_git_snapshot(frontend), before["frontend"])
        self.assertIn("有未提交变化（保留）", output)
        # 本地接入同样只显示阶段进度；B0 / B1 成功明细默认隐藏。
        for phrase in (
            "[执行中] 创建项目知识环境",
            "[完成] 创建项目知识环境",
            "[执行中] 整理项目基础信息",
            "[完成] 整理项目基础信息",
            "[执行中] 实例完整性校验",
            "[完成] 实例完整性校验",
        ):
            self.assertIn(phrase, output)
        for hidden_detail in (
            "== PKS 初始化阶段：B0 项目安装与关联 ==",
            "已创建 Workspace 定位指针",
            "== PKS 初始化阶段：B1 最小项目画像 ==",
            "已完成仓库有限只读发现",
            "已生成项目画像 PROFILE.yaml",
        ):
            self.assertNotIn(hidden_detail, output)
        # 与远端 Clone 共用精简结果页；本地入口人工合并提醒和源码保护结论必须保留。
        result = output.split("初始化完成 · 已有本地仓库接入", 1)[1]
        for phrase in (
            "Workspace",
            "PKS 实例",
            "代码仓库",
            "backend · main",
            "frontend · main",
            "Agent 入口",
            "AGENTS.md：已存在但需人工合并（未覆盖）",
            "注意：原有 AGENTS.md 已保留",
            "初始化检查",
            "项目知识环境创建、项目基础信息整理、实例校验与完整检查均通过",
            "源码保护：通过（原仓库接入前后 Git 状态一致）",
            "后续任务",
            "尚未进行首次任务深入发现；初始化仅整理了有限的项目基础信息，未运行项目构建/测试或安装依赖。",
            "下一步：先人工合并 Workspace 的 AGENTS.md",
        ):
            self.assertIn(phrase, result)
        self.assertNotIn("Project ID", result)
        self.assertNotIn("CLAUDE.md", result)
        self.assertNotIn("五、初始化结果", result)
        self.assertNotIn("接入方式：", result)
        self.assertNotIn("已有项目接入完成", result)
        self.assertNotIn("后续：在 Workspace 中打开 Agent", result)

        config = yaml.safe_load((instance / ".pks" / "config.yaml").read_text(encoding="utf-8"))
        profile = yaml.safe_load((instance / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))
        self.assertEqual(set(config["repositories"]), {"backend", "frontend"})
        self.assertEqual(
            {item["id"] for item in profile["topology"]["repositories"]},
            {"backend", "frontend"},
        )
        self.assertEqual(config["repositories"]["backend"]["path"], "backend")
        self.assertEqual(config["repositories"]["frontend"]["path"], "frontend")

    def test_attach_dry_run_does_not_create_or_modify_anything(self):
        ws = self.tmp / "dry-run-workspace"
        ws.mkdir()
        repo = self.make_local_repo(ws / "backend", {"pom.xml": POM})
        before = pks._attach_git_snapshot(repo)
        rc, output = self.run_attach(
            "--workspace", ws, "--repo", "backend=backend", "--dry-run", "--yes")
        self.assertEqual(rc, pks.EXIT_OK, output)
        self.assertIn("dry-run", output)
        self.assertIn("Git Clone", output)
        self.assertFalse((ws / pks.INSTANCE_NAME).exists())
        self.assertFalse((ws / ".pks-workspace.yaml").exists())
        self.assertEqual(pks._attach_git_snapshot(repo), before)

    def test_interactive_local_init_shows_confirmation_step_before_plan_and_prompt(self):
        ws = self.tmp / "confirmation-workspace"
        source = self.make_local_repo(self.tmp / "confirmation-source", {
            "pom.xml": POM,
            "src/main/java/App.java": "public class App {}\\n",
        })
        instance = self.tmp / "confirmation-instance"
        args = argparse.Namespace(
            workspace=str(ws),
            instance_path=str(instance),
            local_repo=[f"backend={source}"],
            project_name="confirmation-project",
            project_id="confirmation-project",
            entry="AGENTS.md",
            dry_run=False,
            yes=False,
            verbose=False,
        )
        before = pks._attach_git_snapshot(source)

        def cancel_plan(prompt: str) -> str:
            # input(prompt) 会先输出菜单提示；Mock 保留这一行为以验证真实交互顺序。
            print(prompt, end="")
            return "0"

        with mock.patch.object(pks, "ask_input", side_effect=cancel_plan):
            rc, output = capture(
                lambda: pks._run_local_repository_init(
                    args, interactive=True, deps_missing=[]
                )
            )

        self.assertEqual(rc, pks.EXIT_USAGE)
        self.assertIn("▶ 3 确认初始化", output)
        self.assertLess(
            output.index("▶ 3 确认初始化"),
            output.index("已有项目接入计划（Brownfield Attach）"),
        )
        self.assertLess(
            output.index("已有项目接入计划（Brownfield Attach）"),
            output.index("1=确认并开始初始化"),
        )
        self.assertFalse(instance.exists())
        self.assertFalse((ws / ".pks-workspace.yaml").exists())
        self.assertEqual(pks._attach_git_snapshot(source), before)

    def test_attach_supports_source_repo_outside_workspace_on_same_volume(self):
        ws = self.tmp / "separate-pks-workspace"
        ws.mkdir()
        source = self.make_local_repo(self.tmp / "existing-source", {
            "pom.xml": POM,
            "src/main/java/App.java": "public class App {}\n",
        })
        before = pks._attach_git_snapshot(source)
        rc, output = self.run_attach(
            "--workspace", ws, "--repo", f"backend={source}", "--yes")
        self.assertEqual(rc, pks.EXIT_OK, output)
        instance = ws / pks.INSTANCE_NAME
        config = yaml.safe_load((instance / ".pks" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(config["repositories"]["backend"]["path"], "../existing-source")
        self.assertEqual(pks._attach_git_snapshot(source), before)

    def test_attach_blocks_workspace_inside_source_git_root_before_writes(self):
        source = self.make_local_repo(self.tmp / "source-root", {"pom.xml": POM})
        rc, output = self.run_attach(
            "--workspace", source, "--repo", "backend=.", "--yes")
        self.assertEqual(rc, pks.EXIT_BLOCKED, output)
        self.assertFalse((source / ".pks-workspace.yaml").exists())
        self.assertFalse((source / pks.INSTANCE_NAME).exists())

    def test_attach_rejects_non_git_local_directory_before_writes(self):
        ws = self.tmp / "invalid-workspace"
        ws.mkdir()
        not_repo = ws / "backend"
        not_repo.mkdir()
        (not_repo / "pom.xml").write_text(POM, encoding="utf-8")
        rc, output = self.run_attach(
            "--workspace", ws, "--repo", "backend=backend", "--yes")
        self.assertEqual(rc, pks.EXIT_BLOCKED, output)
        self.assertFalse((ws / ".pks-workspace.yaml").exists())
        self.assertFalse((ws / pks.INSTANCE_NAME).exists())


    def _collect_local_repo_input(self, workspace: Path, answers: list[str]):
        args = argparse.Namespace(workspace=str(workspace), local_repo=[])
        prompts: list[str] = []
        answer_iter = iter(answers)

        def fake_ask(prompt, *a, **k):
            prompts.append(prompt)
            return next(answer_iter)

        with mock.patch.object(pks, "ask_input", side_effect=fake_ask):
            _, output = capture(
                lambda: pks.collect_local_repository_specs_interactive(args)
            )
        return args.local_repo, output, prompts

    def test_local_repo_wizard_accepts_multiple_repositories_and_paths_with_spaces(self):
        workspace = self.tmp / "local input workspace"
        workspace.mkdir()
        backend = self.make_local_repo(workspace / "backend", {"pom.xml": POM})
        frontend = self.make_local_repo(
            workspace / "frontend service", {"package.json": PKG}
        )
        before = {
            "backend": pks._attach_git_snapshot(backend),
            "frontend": pks._attach_git_snapshot(frontend),
        }

        specs, output, prompts = self._collect_local_repo_input(
            workspace,
            ["backend=backend", "frontend=frontend service", ""],
        )

        self.assertEqual(specs, [
            "backend=backend",
            "frontend=frontend service",
        ])
        self.assertIn("仓库 ID=本地路径", output)
        self.assertIn(r"backend=D:\Projects\MyApp\backend", output)
        self.assertIn("输入完成后，直接回车或输入 n/N 结束", output)
        self.assertIn("当前已登记：1 个仓库", output)
        self.assertIn("当前已登记：2 个仓库", output)
        self.assertEqual(prompts.count("请输入本地仓库 [回车或 n/N 结束]："), 3)
        self.assertEqual(pks._attach_git_snapshot(backend), before["backend"])
        self.assertEqual(pks._attach_git_snapshot(frontend), before["frontend"])

    def test_local_repo_wizard_accepts_lowercase_and_uppercase_n_as_terminators(self):
        for label, terminator in (("lowercase", "n"), ("uppercase", "N")):
            with self.subTest(terminator=terminator):
                # Windows 文件系统通常大小写不敏感，测试目录名必须使用不同词根。
                workspace = self.tmp / f"workspace-{label}"
                workspace.mkdir()
                repo = self.make_local_repo(
                    workspace / "backend", {"pom.xml": POM}
                )
                specs, output, _ = self._collect_local_repo_input(
                    workspace, [f"backend={repo.name}", terminator]
                )
                self.assertEqual(specs, [f"backend={repo.name}"])
                self.assertIn("已添加本地仓库：backend", output)

    def test_local_repo_wizard_allows_n_as_a_repository_id(self):
        workspace = self.tmp / "workspace-id-n"
        workspace.mkdir()
        repo = self.make_local_repo(workspace / "service", {"pom.xml": POM})
        specs, output, _ = self._collect_local_repo_input(
            workspace, [f"n={repo.name}", ""]
        )
        self.assertEqual(specs, [f"n={repo.name}"])
        self.assertIn("已添加本地仓库：n", output)

    def test_local_repo_wizard_explains_format_id_and_path_errors(self):
        workspace = self.tmp / "workspace-input-errors"
        workspace.mkdir()
        backend = self.make_local_repo(workspace / "backend", {"pom.xml": POM})
        frontend = self.make_local_repo(workspace / "frontend", {"package.json": PKG})

        specs, output, _ = self._collect_local_repo_input(
            workspace,
            [
                str(backend),                 # Missing ID= prefix
                f"ID={backend}",              # Uppercase ID
                "backend=",                  # Empty path
                "backend=backend",           # First valid repository
                "backend=frontend",          # Duplicate ID, different Git Root
                f"other={backend}",           # Same Git Root via absolute path
                "frontend=frontend",         # Second valid repository
                "",
            ],
        )

        self.assertEqual(specs, ["backend=backend", "frontend=frontend"])
        self.assertIn("输入格式不完整：缺少仓库 ID 和等号", output)
        self.assertIn(r"正确示例：backend=D:\Projects\MyApp\backend", output)
        self.assertIn("仓库 ID 不符合命名规则：ID", output)
        self.assertIn("只能使用小写字母、数字和连字符", output)
        self.assertIn("仓库路径不能为空", output)
        self.assertIn("仓库 ID 重复：backend", output)
        self.assertIn("该 Git 仓库已经登记", output)
        self.assertIn("已有 ID：backend", output)

    def test_local_repo_wizard_detects_relative_and_absolute_paths_to_same_git_root(self):
        workspace = self.tmp / "workspace-path-alias"
        workspace.mkdir()
        repo = self.make_local_repo(workspace / "backend", {"pom.xml": POM})

        specs, output, _ = self._collect_local_repo_input(
            workspace,
            ["backend=backend", f"service={repo}", ""],
        )

        # 第一次登记使用相对路径；之后使用绝对路径指向同一 Git Root，应被拦截。
        self.assertEqual(specs, ["backend=backend"])
        self.assertEqual(output.count("该 Git 仓库已经登记"), 1)
        self.assertIn("已有 ID：backend", output)

    def test_local_repo_wizard_requires_at_least_one_repository(self):
        workspace = self.tmp / "workspace-no-repository"
        workspace.mkdir()
        args = argparse.Namespace(workspace=str(workspace), local_repo=[])
        with mock.patch.object(pks, "ask_input", return_value="N"):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(pks.SystemExitWithCode) as cm:
                    pks.collect_local_repository_specs_interactive(args)
        self.assertEqual(cm.exception.code, pks.EXIT_USAGE)
        self.assertIn("至少需要关联一个 Git 仓库", cm.exception.message)


if __name__ == "__main__":
    unittest.main()
