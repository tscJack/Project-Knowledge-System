# -*- coding: utf-8 -*-
"""B09 验收测试：简化项目接入与自动初始化 CLI（pks.py）。

覆盖（任务包 §6 测试矩阵）：
- URL 校验：SSH/HTTPS 合法格式；HTTPS userinfo / 凭据参数拒绝；本地路径拒绝；
- slug / project id 规则（含纯中文稳定哈希后备）；
- 重复 ID / 重复 URL 拒绝；
- 路径预检：位于产品 Git Root / 其他 Git Root 内、目标目录已存在、
  已有运行状态要求 --resume、驱动器根目录拒绝；
- doctor；参数模式（non-interactive 缺 --yes 拒绝）；--dry-run 无写入无网络；
- E2E（本地临时 bare repo，无公共网络）：单后端 / 单前端 / Monorepo / 前后端 /
  多仓库 / 中文空格路径；Clone 部分失败暂停与恢复语义；B0/B1 退出码透传；
  AGENTS.md / CLAUDE.md 独占创建与保留；成功后清理状态目录；再次初始化拒绝；
- 源码中无 shell=True；B0/B1 原有测试不回归（由 tests/bootstrap 独立覆盖）。

运行方式（零第三方测试框架依赖，仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/cli -v
"""
from __future__ import annotations

import argparse
import hashlib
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
SCRIPTS = PRODUCT_ROOT / "scripts"
sys.path.insert(0, str(PRODUCT_ROOT))
import pks  # noqa: E402

PY = sys.executable
GIT_IDENTITY = ["-c", "user.name=pks-test", "-c", "user.email=pks-test@example.com"]

POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>demo-backend</artifactId>
  <version>0.0.1-SNAPSHOT</version>
</project>
"""


def sh(*args, cwd=None, check=False):
    r = subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def make_source_repo(path: Path, files: dict[str, str]) -> Path:
    """构造可提交的合成源码仓库。"""
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    sh("git", "-C", path, "init", "-b", "main")
    sh("git", "-C", path, *GIT_IDENTITY, "add", "-A")
    sh("git", "-C", path, *GIT_IDENTITY, "commit", "-m", "fixture")
    return path


def make_bare(path: Path, files: dict[str, str]) -> Path:
    """构造本地 bare 仓库（clone 源），返回 bare 路径作为 clone_url。"""
    work = path.parent / (path.name + "-seed")
    make_source_repo(work, files)
    r = sh("git", "clone", "--bare", "--", work, path)
    assert r.returncode == 0, r.stderr
    shutil.rmtree(work, ignore_errors=True)
    return path


def backend_files() -> dict[str, str]:
    return {
        "README.md": "# demo-backend\n\n用于演示的后端服务，提供 REST API。\n",
        "pom.xml": POM,
        "src/main/java/com/example/App.java": "public class App {}\n",
    }


def frontend_files() -> dict[str, str]:
    return {
        "package.json": json.dumps({
            "name": "fe", "dependencies": {"vue": "^3.4.0"},
            "scripts": {"build": "vite build", "test": "vitest run"},
        })
    }


def build_plan(workspace: str, repos: list[tuple[str, str]]) -> pks.InitPlan:
    """直接构造 InitPlan（clone_url 允许本地 bare 路径：执行层 git 本身支持）。"""
    return pks.InitPlan(
        project_name=Path(workspace).name,
        project_id=pks.make_project_id(Path(workspace).name)[0],
        workspace=workspace,
        instance_name=pks.INSTANCE_NAME,
        repositories=[pks.RepositorySpec(id=i, clone_url=u, target_name=i)
                      for i, u in repos],
    )


class B09TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b09-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def make_plan(self, ws_name: str, repos: list[tuple[str, str]]):
        ws = self.tmp / ws_name
        plan = build_plan(str(ws), [(rid, str(url)) for rid, url in repos])
        entry, status = pks.decide_agent_entry(ws)
        state = pks.new_state(plan, status)
        return plan, entry, state, ws

    def run_init(self, plan, entry, state):
        rc = pks.execute_plan(plan, entry, state, plan.project_name)
        return rc

    def run_cli(self, *args):
        return sh(PY, str(PRODUCT_ROOT / "pks.py"), *args)


# ---------------------------------------------------------------- URL 校验

class TestURLValidation(B09TestBase):
    def test_ssh_scp_form_accepted(self):
        ok, msg, clean = pks.validate_git_url("git@github.com:org/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(clean, "git@github.com:org/repo.git")

    def test_ssh_user_is_not_password(self):
        # git@ 是传输用户名；不得误判为凭据
        ok, _, _ = pks.validate_git_url("git@git.example.com:team/app.git")
        self.assertTrue(ok)

    def test_ssh_protocol_form_accepted(self):
        ok, msg, _ = pks.validate_git_url("ssh://git@github.com/org/repo.git")
        self.assertTrue(ok, msg)

    def test_ssh_with_password_rejected(self):
        ok, msg, _ = pks.validate_git_url("ssh://user:secret@github.com/org/repo.git")
        self.assertFalse(ok)
        self.assertIn("密码", msg)

    def test_https_accepted(self):
        ok, msg, clean = pks.validate_git_url("https://github.com/org/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(clean, "https://github.com/org/repo.git")

    def test_https_userinfo_rejected(self):
        for url in ("https://user:pass@github.com/org/repo.git",
                    "https://token@github.com/org/repo.git",
                    "https://user:ghp_pat123@github.com/org/repo.git"):
            ok, msg, _ = pks.validate_git_url(url)
            self.assertFalse(ok, url)
            self.assertIn("userinfo", msg)

    def test_https_credential_query_rejected(self):
        ok, msg, _ = pks.validate_git_url("https://github.com/org/repo.git?token=abc123")
        self.assertFalse(ok)
        self.assertIn("凭据", msg)

    def test_other_schemes_rejected(self):
        # B09 增量：http:// 已受支持（内网 HTTP + 用户确认），不再整体拒绝；
        # git:// 与 file:// 仍拒绝且给出明确原因（详细矩阵见 test_git_url.py）。
        for url in ("git://github.com/org/repo.git",
                    "file:///tmp/repo.git",
                    "ftp://github.com/org/repo.git"):
            ok, msg, _ = pks.validate_git_url(url)
            self.assertFalse(ok, url)

    def test_http_intranet_accepted(self):
        ok, msg, clean = pks.validate_git_url("http://192.168.1.100/group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(clean, "http://192.168.1.100/group/repo.git")

    def test_local_path_rejected(self):
        for url in ("C:\\Users\\me\\repo", "C:/Users/me/repo",
                    "./repo", "/tmp/repo.git", "D:\\repo"):
            ok, _, _ = pks.validate_git_url(url)
            self.assertFalse(ok, url)

    def test_whitespace_rejected(self):
        ok, _, _ = pks.validate_git_url("git@host:or g/repo.git")
        self.assertFalse(ok)

    def test_sanitize_url(self):
        self.assertEqual(pks.sanitize_url("https://u:p@host/org/repo.git?token=x#frag"),
                         "https://host/org/repo.git")
        self.assertEqual(pks.sanitize_url("git@host:org/repo.git"),
                         "git@host:org/repo.git")


# ---------------------------------------------------------------- slug / project id

class TestSlugAndId(B09TestBase):
    def test_ascii_slug(self):
        self.assertEqual(pks.ascii_slug("My Project!"), "my-project")
        self.assertIsNone(pks.ascii_slug("纯中文项目"))

    def test_hash_fallback_for_chinese(self):
        pid, used = pks.make_project_id("智慧业务系统")
        self.assertTrue(used)
        self.assertRegex(pid, r"^project-[0-9a-f]{8}$")
        # 稳定：同输入同输出
        self.assertEqual(pid, pks.make_project_id("智慧业务系统")[0])

    def test_explicit_repo_id_rules(self):
        for bad in ("Backend", "backend_", "-x", "a--b", "a b", "docs/v1"):
            self.assertIsNone(pks.REPO_ID_RE.match(bad), bad)
        for good in ("backend", "docs", "app2", "a-b-c"):
            self.assertIsNotNone(pks.REPO_ID_RE.match(good), good)


# ---------------------------------------------------------------- 参数收集

class TestCollectRepos(B09TestBase):
    def _args(self, **kw):
        base = dict(workspace=None, backend=None, frontend=None, app=None,
                    repo=[], project_name=None, project_id=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_order_and_extra_repos(self):
        specs = pks.collect_repos_from_args(self._args(
            backend="git@h:org/b.git", frontend="git@h:org/f.git",
            app="git@h:org/a.git", repo=["docs=https://h.org/docs.git"]))
        self.assertEqual([s.id for s in specs], ["backend", "frontend", "app", "docs"])

    def test_duplicate_id_rejected(self):
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.collect_repos_from_args(self._args(
                backend="git@h:org/b.git", repo=["backend=git@h:org/b2.git"]))
        self.assertEqual(ctx.exception.code, pks.EXIT_USAGE)

    def test_duplicate_url_rejected(self):
        with self.assertRaises(pks.SystemExitWithCode):
            pks.collect_repos_from_args(self._args(
                backend="git@h:org/b.git", repo=["docs=git@h:org/b.git"]))

    def test_invalid_repo_id_rejected(self):
        with self.assertRaises(pks.SystemExitWithCode):
            pks.collect_repos_from_args(self._args(repo=["Bad_ID=git@h:org/x.git"]))

    def test_malformed_repo_spec_rejected(self):
        with self.assertRaises(pks.SystemExitWithCode):
            pks.collect_repos_from_args(self._args(repo=["just-an-id"]))


# ---------------------------------------------------------------- 路径预检

class TestPrecheckPaths(B09TestBase):
    def _plan_for(self, ws: Path, names=("backend",)):
        return pks.InitPlan(project_name=ws.name, project_id=ws.name or "x",
                            workspace=str(ws), instance_name=pks.INSTANCE_NAME,
                            repositories=[pks.RepositorySpec(id=n, clone_url="u",
                                                              target_name=n)
                                          for n in names])

    def test_workspace_inside_product_repo_rejected(self):
        # 产品 Git Root 内（只构造计划，不创建目录；预检只读）
        ws = PRODUCT_ROOT / "__b09_selftest_ws__"
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("产品仓库" in e for e in errors), errors)

    def test_workspace_inside_other_git_repo_rejected(self):
        host = make_source_repo(self.tmp / "host-repo", {"README.md": "x\n"})
        ws = host / "nested" / "ws"
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("Git 仓库内部" in e for e in errors), errors)

    def test_drive_root_rejected(self):
        ws = Path("C:/") if os.name == "nt" else Path("/")
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("根目录" in e for e in errors), errors)

    def test_home_root_rejected(self):
        errors = pks.precheck_paths(self._plan_for(Path.home()))
        self.assertTrue(any("主目录" in e for e in errors), errors)

    def test_non_empty_workspace_rejected(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        (ws / "user-file.txt").write_text("user data", encoding="utf-8")
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("非空" in e for e in errors), errors)

    def test_existing_state_requires_resume(self):
        ws = self.tmp / "ws"
        (ws / pks.STATE_DIRNAME).mkdir(parents=True)
        pks.save_state(ws, {"schema_version": 1, "run_id": "abc", "phase": "paused"})
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("--resume" in e for e in errors), errors)

    def test_existing_target_dir_rejected(self):
        ws = self.tmp / "ws"
        (ws / "backend").mkdir(parents=True)
        errors = pks.precheck_paths(self._plan_for(ws))
        self.assertTrue(any("已存在" in e for e in errors), errors)

    def test_duplicate_target_names_rejected(self):
        ws = self.tmp / "ws"
        plan = self._plan_for(ws, names=("backend", "backend"))
        errors = pks.precheck_paths(plan)
        self.assertTrue(any("重复" in e for e in errors), errors)


# ---------------------------------------------------------------- doctor / CLI 参数

class TestDoctor(B09TestBase):
    def test_doctor_passes_on_product_repo(self):
        r = self.run_cli("doctor")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SUMMARY: 全部通过", r.stdout)
        self.assertIn("Python 3.11+", r.stdout)


class TestCLIParams(B09TestBase):
    def test_non_interactive_requires_yes(self):
        r = self.run_cli("init", "--workspace", str(self.tmp / "ws"),
                         "--backend", "git@h:org/b.git", "--non-interactive")
        self.assertEqual(r.returncode, pks.EXIT_USAGE)
        self.assertIn("--yes", r.stdout + r.stderr)

    def test_non_interactive_requires_workspace(self):
        r = self.run_cli("init", "--backend", "git@h:org/b.git",
                         "--non-interactive", "--yes")
        self.assertEqual(r.returncode, pks.EXIT_USAGE)

    def test_non_interactive_requires_repo_url(self):
        r = self.run_cli("init", "--workspace", str(self.tmp / "ws"),
                         "--non-interactive", "--yes")
        self.assertEqual(r.returncode, pks.EXIT_USAGE)
        self.assertIn("非交互初始化参数不完整", r.stdout + r.stderr)
        self.assertIn("--app", r.stdout + r.stderr)
        self.assertIn("--repo", r.stdout + r.stderr)
        self.assertIn("--local-repo", r.stdout + r.stderr)
        self.assertIn("--dry-run", r.stdout + r.stderr)

    def test_non_tty_stdin_auto_switches_with_explicit_guidance(self):
        workspace = self.tmp / "non-tty-workspace"
        result = subprocess.run(
            [
                PY, str(PRODUCT_ROOT / "pks.py"), "init",
                "--workspace", str(workspace),
                "--backend", "https://git.example.com/org/backend.git",
                "--yes", "--dry-run",
            ],
            input="",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, pks.EXIT_OK, result.stdout + result.stderr)
        self.assertIn("检测到标准输入不是交互终端", result.stdout)
        self.assertIn("已自动切换为非交互模式", result.stdout)
        self.assertIn("不会自动猜测缺失配置", result.stdout)
        self.assertFalse(workspace.exists())

    def test_dry_run_no_write_no_venv(self):
        ws = self.tmp / "dry ws 中文"
        r = self.run_cli("init", "--workspace", str(ws),
                         "--backend", "git@h:org/b.git",
                         "--frontend", "https://h.org/fe.git",
                         "--non-interactive", "--yes", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dry-run", r.stdout)
        self.assertIn("初始化计划", r.stdout)
        self.assertFalse(ws.exists(), "dry-run 不得创建 Workspace 目录")

    def test_dry_run_rejects_invalid_url(self):
        r = self.run_cli("init", "--workspace", str(self.tmp / "ws"),
                         "--backend", "https://u:p@h.org/b.git",
                         "--non-interactive", "--yes", "--dry-run")
        self.assertEqual(r.returncode, pks.EXIT_USAGE)


# ---------------------------------------------------------------- 交互向导（输入模拟）

class TestWizard(B09TestBase):
    def _args(self):
        return argparse.Namespace(workspace=None, backend=None, frontend=None,
                                  app=None, repo=[], project_name=None,
                                  project_id=None)

    def _run_prompted_remote_wizard(self, answers):
        args = self._args()
        prompts = []

        def fake_ask(prompt, *a, **k):
            prompts.append(prompt)
            return next(answers)

        with mock.patch.object(pks, "init_cwd", return_value=self.tmp):
            with mock.patch.object(pks, "ask_input", side_effect=fake_ask):
                pks.wizard_collect(args, prompt_source_mode=True)
        plan, entry = pks.build_init_plan(args, interactive=False)
        return plan, entry, prompts, args

    def test_wizard_back_from_repository_step_edits_project_and_restarts_repository_input(self):
        answers = iter([
            "", "1", "1", "", "",  # 项目名称、远端、Monorepo、Workspace、Instance
            "https://git.example.com/org/old-mono.git", ":back",  # 在分支提示中返回
            "new-project", "", "2", "", "", "custom-project",  # 修改名称、保留远端、改为前后端分离、保留路径并指定 Project ID
            "https://git.example.com/org/backend.git", "",
            "https://git.example.com/org/frontend.git", "",
            "", "",  # 附加仓库结束、Project ID 自动
        ])
        prompts = []

        def fake_input(prompt):
            prompts.append(prompt)
            return next(answers)

        args = self._args()
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp):
            with mock.patch("builtins.input", side_effect=fake_input):
                pks.wizard_collect(args, prompt_source_mode=True)
        plan, _entry = pks.build_init_plan(args, interactive=False)

        self.assertEqual(plan.project_name, "new-project")
        self.assertEqual(plan.project_id, "custom-project")
        self.assertEqual(args.remote_topology, "split")
        self.assertEqual([repo.id for repo in plan.repositories], ["backend", "frontend"])
        self.assertNotIn("app", [repo.id for repo in plan.repositories])

    def test_wizard_full_flow_backend_frontend(self):
        # B09 增量：向导顺序改为 项目名称 → Workspace → 仓库地址/分支 → 附加仓库 → ID
        answers = iter([
            "",                                            # 项目名称（自动）
            "",                                            # Workspace（自动）
            "",                                            # PKS 实例目录（默认）
            "git@github.com:company/api.git",              # 后端
            "",                                            # 后端代码分支（默认）
            "https://github.com/company/web.git",          # 前端
            "",                                            # 前端代码分支（默认）
            "",                                            # 附加仓库结束
            "",                                            # Project ID（自动）
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            plan, entry = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual([r.id for r in plan.repositories], ["backend", "frontend"])
        self.assertEqual(plan.project_id, "api")
        # Workspace 默认取固定的初始化启动目录；测试中注入隔离临时目录。
        self.assertEqual(Path(plan.workspace).resolve(), self.tmp.resolve())
        self.assertEqual(entry, "AGENTS.md")

    def test_wizard_selects_monorepo_without_empty_backend_frontend_prompts(self):
        answers = iter([
            "",                  # 项目名称
            "1",                 # 远端代码来源
            "1",                 # 单仓库 / Monorepo
            "",                  # Workspace 默认
            "",                  # Instance 默认
            "https://git.example.com/org/mono.git",
            "",                  # Monorepo 分支默认
            "",                  # 附加仓库结束
            "",                  # Project ID 自动
        ])
        plan, _entry, prompts, args = self._run_prompted_remote_wizard(answers)
        self.assertEqual([(r.id, r.clone_url) for r in plan.repositories], [
            ("app", "https://git.example.com/org/mono.git")
        ])
        self.assertEqual(args.remote_topology, "monorepo")
        self.assertFalse(any("请输入 Git 地址 [回车跳过]" in p for p in prompts))
        self.assertTrue(any("请选择仓库结构" in p for p in prompts))
        self.assertTrue(any(p == "请选择代码来源：" for p in prompts))
        self.assertFalse(any("[1/2]" in p for p in prompts))

    def test_wizard_selects_split_and_requires_both_repositories(self):
        backend = "https://git.example.com/org/backend.git"
        frontend = "https://git.example.com/org/frontend.git"
        answers = iter([
            "", "1", "2", "", "",  # 名称、远端来源、前后端分离、默认路径
            "",                     # Backend 首次留空，必须重试
            backend, "",            # Backend URL / branch
            frontend, "",           # Frontend URL / branch
            "",                     # 附加仓库结束
            "",                     # Project ID 自动
        ])
        plan, _entry, prompts, args = self._run_prompted_remote_wizard(answers)
        self.assertEqual([r.id for r in plan.repositories], ["backend", "frontend"])
        self.assertEqual([r.clone_url for r in plan.repositories], [backend, frontend])
        self.assertEqual(args.remote_topology, "split")
        self.assertEqual(sum("请输入 Backend Git 地址" in p for p in prompts), 2)

    def test_wizard_custom_multi_repository_accepts_arbitrary_ids(self):
        backend = "https://git.example.com/org/backend.git"
        docs = "https://git.example.com/org/docs.git"
        answers = iter([
            "", "1", "3", "", "",   # 名称、远端来源、自定义模式、默认路径
            f"service={backend}", "",
            f"docs={docs}", "",
            "",                     # 自定义仓库录入结束
            "",                     # Project ID 自动
        ])
        plan, _entry, prompts, args = self._run_prompted_remote_wizard(answers)
        self.assertEqual([r.id for r in plan.repositories], ["service", "docs"])
        self.assertEqual([r.clone_url for r in plan.repositories], [backend, docs])
        self.assertEqual(args.remote_topology, "custom")
        self.assertTrue(any("请输入仓库 [回车结束]" in p for p in prompts))

    def test_wizard_app_required_when_both_empty(self):
        answers = iter([
            "",                                        # 项目名称
            "",                                        # Workspace
            "",                                        # PKS 实例目录（默认）
            "",                                        # 后端（空）
            "",                                        # 前端（空）
            "git@github.com:company/mono.git",         # Monorepo（必填）
            "",                                        # Monorepo 代码分支（默认）
            "",                                        # 附加仓库结束
            "",                                        # ID
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual([r.id for r in plan.repositories], ["app"])
        self.assertEqual(plan.project_id, "mono")

    def test_wizard_chinese_name_hash_fallback(self):
        # 名称留空时 ID 从第一个仓库 URL 名推导（本例仓库名为中文 → 哈希后备）
        answers = iter([
            "",                                        # 项目名称
            "",                                        # Workspace（自动）
            "",                                        # PKS 实例目录（默认）
            "git@github.com:company/智慧业务系统.git",  # 后端
            "",                                        # 后端代码分支（默认）
            "",                                        # 前端
            "",                                        # 附加仓库
            "",                                        # ID
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertRegex(plan.project_id, r"^project-[0-9a-f]{8}$")
        # Workspace 默认取固定的初始化启动目录；测试中注入隔离临时目录。
        self.assertEqual(Path(plan.workspace).resolve(), self.tmp.resolve())

    def test_wizard_invalid_url_re_asked(self):
        answers = iter([
            "",                                        # 项目名称
            "",                                        # Workspace
            "",                                        # PKS 实例目录（默认）
            "https://u:p@bad.org/x.git",               # 首次非法
            "git@github.com:company/api.git",          # 重问后合法
            "",                                        # 后端代码分支（默认）
            "",                                        # 前端
            "",                                        # 附加仓库
            "",                                        # ID
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(plan.repositories[0].clone_url,
                         "git@github.com:company/api.git")


    def test_wizard_reprompts_when_default_workspace_is_inside_product_repo(self):
        safe_workspace = self.tmp / "safe-workspace"
        answers = iter([
            "", "", str(safe_workspace),     # 名称、默认 Workspace 后改用安全路径
            "",                              # Instance 默认
            "git@github.com:company/api.git", "", "", "", "",
        ])
        output = __import__("io").StringIO()
        with mock.patch.object(pks, "init_cwd", return_value=PRODUCT_ROOT), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)), \
                unittest.mock.patch("sys.stdout", output):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(Path(plan.workspace), safe_workspace)
        self.assertIn("Workspace 路径不可用", output.getvalue())
        self.assertIn("PKS 产品仓库内部", output.getvalue())

    def test_wizard_does_not_accept_existing_default_instance_after_retry(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        (workspace / pks.INSTANCE_NAME).mkdir()
        make_source_repo(workspace / "backend", {"pom.xml": POM})
        alternate_instance = self.tmp / "instance-alt"
        args = self._args()
        args.local_mode = True
        args.local_repo = []
        answers = iter([
            "", str(workspace), "", str(alternate_instance),
            "backend=backend", "", "",
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            pks.wizard_collect(args)
        self.assertEqual(Path(args.instance_path), alternate_instance)
        self.assertNotEqual(Path(args.instance_path), workspace / pks.INSTANCE_NAME)

    def test_wizard_validates_duplicate_ids_urls_and_project_id_in_place(self):
        backend_url = "https://github.com/company/api.git"
        answers = iter([
            "", str(self.tmp / "workspace"), "",
            backend_url, "",                 # backend
            backend_url,                      # duplicate frontend URL
            "https://github.com/company/web.git", "",
            "backend=https://github.com/company/other.git",  # duplicate ID
            f"docs={backend_url}",             # duplicate URL
            "docs=https://github.com/company/docs.git", "",
            "",                                # finish extra repositories
            "Invalid_ID", "my-project",       # Project ID retry
        ])
        with mock.patch.object(pks, "init_cwd", return_value=self.tmp), \
                mock.patch.object(pks, "ask_input",
                                  side_effect=lambda *a, **k: next(answers)):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual([repo.id for repo in plan.repositories],
                         ["backend", "frontend", "docs"])
        self.assertEqual(plan.project_id, "my-project")

    def test_local_workspace_quick_check_allows_registered_source_repositories(self):
        workspace = self.tmp / "brownfield-workspace"
        workspace.mkdir()
        make_source_repo(workspace / "backend", {"pom.xml": POM})
        make_source_repo(workspace / "frontend", {"package.json": "{}"})
        errors = pks.workspace_quick_check(
            workspace, require_parent=True, allow_existing_contents=True
        )
        self.assertEqual(errors, [])

    def test_relative_instance_path_uses_workspace_as_local_mode_base(self):
        workspace = self.tmp / "workspace"
        local_path = pks.interactive_instance_path(
            "pks-data", workspace, local_mode=True
        )
        remote_path = pks.interactive_instance_path(
            "pks-data", workspace, local_mode=False
        )
        self.assertEqual(local_path, workspace / "pks-data")
        self.assertNotEqual(remote_path, local_path)
        self.assertEqual(remote_path, Path.cwd() / "pks-data")

    def test_plan_review_menu_supports_confirm_edit_and_cancel(self):
        choices = iter(["bad", "1", "2", "3", "0"])
        with mock.patch.object(pks, "ask_input", side_effect=lambda *a, **k: next(choices)):
            self.assertEqual(pks.ask_plan_review_action(), "confirm")
            self.assertEqual(pks.ask_plan_review_action(), "edit_project")
            self.assertEqual(pks.ask_plan_review_action(), "edit_repositories")
            self.assertEqual(pks.ask_plan_review_action(), "cancel")

    def test_edit_project_settings_revalidates_project_id_and_paths(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        new_workspace = self.tmp / "workspace-new"
        new_instance = self.tmp / "instance-new"
        plan = pks.InitPlan(
            project_name="old-project",
            project_id="old-project",
            workspace=str(workspace),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec("backend", "https://github.com/acme/api.git", "backend")],
            instance_path=str(workspace / pks.INSTANCE_NAME),
        )
        answers = iter([
            "new-project-name",
            "Bad_ID", "new-project",
            str(new_workspace),
            str(new_instance),
        ])
        args = argparse.Namespace(project_name=None, project_id=None, workspace=None,
                                  instance_path=None)
        with mock.patch.object(pks, "ask_input", side_effect=lambda *a, **k: next(answers)):
            pks.edit_project_settings_interactive(args, plan, local_mode=False)
        self.assertEqual(args.project_name, "new-project-name")
        self.assertEqual(args.project_id, "new-project")
        self.assertEqual(Path(args.workspace), new_workspace)
        self.assertEqual(Path(args.instance_path), new_instance)


# ---------------------------------------------------------------- E2E（本地 bare repo）

class TestE2EExecute(B09TestBase):
    def assert_ready(self, ws: Path, plan: pks.InitPlan):
        inst = ws / pks.INSTANCE_NAME
        state_text = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", state_text)
        self.assertIn("B1", state_text)
        cfg_text = (inst / ".pks" / "config.yaml").read_text(encoding="utf-8")
        for repo in plan.repositories:
            self.assertIn(repo.id, cfg_text)
        prof = (inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn(f"id: {plan.project_id}", prof)
        # Git 边界：实例独立 Git Root，源码仓库独立 Git Root
        self.assertIsNotNone(pks.git_root_of(inst))
        for repo in plan.repositories:
            final = plan.repo_final_dir(repo)
            self.assertTrue((final / ".git").exists(), final)
            self.assertTrue(pks.same_path(pks.git_root_of(final), final))
        # 实例与源码同级（不嵌套）
        for repo in plan.repositories:
            self.assertFalse(pks.is_within(plan.repo_final_dir(repo), inst))
        # 成功后清理 .pks-init
        self.assertFalse((ws / pks.STATE_DIRNAME).exists())

    def test_single_backend(self):
        bare = make_bare(self.tmp / "backend-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-backend", [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)
        # AGENTS.md 薄入口已创建且引用实例定位指针（v0.2 契约）
        ag = (ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(".pks-workspace.yaml", ag)
        # CLAUDE.md 条件创建
        claude = (ws / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("@AGENTS.md", claude)

    def test_single_frontend(self):
        bare = make_bare(self.tmp / "fe-origin.git", frontend_files())
        plan, entry, state, ws = self.make_plan("ws-frontend", [("frontend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)

    def test_single_app_monorepo(self):
        bare = make_bare(self.tmp / "app-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-app", [("app", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)

    def test_backend_frontend_multi_repo(self):
        b = make_bare(self.tmp / "b-origin.git", backend_files())
        f = make_bare(self.tmp / "f-origin.git", frontend_files())
        plan, entry, state, ws = self.make_plan(
            "ws-multi", [("backend", b), ("frontend", f)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)
        prof = ((ws / pks.INSTANCE_NAME) / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("value: multi-repo", prof)

    def test_extra_repos_with_custom_ids(self):
        b = make_bare(self.tmp / "b-origin.git", backend_files())
        d = make_bare(self.tmp / "docs-origin.git", {"README.md": "# docs\n"})
        plan, entry, state, ws = self.make_plan(
            "ws-extra", [("backend", b), ("docs", d)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)
        self.assertTrue((ws / "docs").is_dir())

    def test_chinese_and_space_workspace_path(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("我的 项目", [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assert_ready(ws, plan)

    def test_remote_unreachable_pauses_and_keeps_state(self):
        good = make_bare(self.tmp / "good-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan(
            "ws-pause", [("backend", good), ("frontend", self.tmp / "no-such.git")])
        rc = self.run_init(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED)
        # 运行状态保留
        state_on_disk = pks.load_state(ws)
        self.assertIsNotNone(state_on_disk)
        self.assertEqual(state_on_disk["phase"], "paused")
        by_id = {r["id"]: r for r in state_on_disk["repositories"]}
        self.assertIn(by_id["backend"]["status"], ("validated", "remote_verified"))
        self.assertIn(by_id["frontend"]["status"], ("failed", "clone_failed"))
        self.assertFalse((ws / pks.INSTANCE_NAME).exists(), "B0 不应在 Clone 失败后运行")

    def test_resume_semantics_skip_placed_and_reuse_state(self):
        """恢复语义：已 placed 仓库不重复 Clone；state 推进后从断点继续。"""
        b = make_bare(self.tmp / "b-origin.git", backend_files())
        f = make_bare(self.tmp / "f-origin.git", frontend_files())
        plan, entry, state, ws = self.make_plan(
            "ws-resume", [("backend", b), ("frontend", f)])
        # 模拟上次运行已完成 backend 的放置（Clone → 放置），中断在 frontend
        ws.mkdir(parents=True, exist_ok=True)
        state_dir = ws / pks.STATE_DIRNAME
        state_dir.mkdir(parents=True, exist_ok=True)
        sh("git", "clone", "--", b, ws / "backend")  # 真实 working clone（含 .git）
        r0 = state["repositories"][0]
        r0["status"] = "placed"
        r0["final_path"] = str((ws / "backend").resolve())
        state["repositories"][1]["status"] = "validated"  # 已通过远端验证
        state["phase"] = "cloning"
        pks.save_state(ws, state)
        rc = self.run_init(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_OK)
        self.assert_ready(ws, plan)

    def test_b0_blocked_passthrough(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-b0-block", [("backend", bare)])
        ws.mkdir(parents=True, exist_ok=True)
        (ws / pks.STATE_DIRNAME).mkdir(parents=True, exist_ok=True)
        # 预置一个非 PKS 内容的实例目录 → B0 阻断（rc=4）
        junk = ws / pks.INSTANCE_NAME
        junk.mkdir()
        (junk / "user-stuff.txt").write_text("keep me", encoding="utf-8")
        rc = self.run_init(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_BLOCKED)
        self.assertEqual(state["b0_status"], "blocked")
        self.assertEqual(state["phase"], "blocked")
        self.assertEqual((junk / "user-stuff.txt").read_text(encoding="utf-8"),
                         "keep me")

    def test_b1_paused_passthrough_when_bootstrap_missing(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-b1-pause", [("backend", bare)])
        ws.mkdir(parents=True, exist_ok=True)
        (ws / pks.STATE_DIRNAME).mkdir(parents=True, exist_ok=True)
        inst = ws / pks.INSTANCE_NAME
        (inst / ".pks").mkdir(parents=True)
        # 合法 config 但没有 bootstrap-state.yaml → B1 视为 B0 未完成 → paused(3)
        config = {
            "schema_version": 1,
            "pks": {"product_version": "0.1.0-dev", "instance_name": "project-pks",
                    "instance_root": "."},
            "workspace": {"root": ".", "agent_entry_mode": "manual"},
            "repositories": {"backend": {"path": "../backend", "kind": "source"}},
            "privacy": {"never_store_secrets": True, "never_store_personal_data": True,
                        "inspect_secret_file_contents": False},
        }
        import yaml  # 测试环境已具备
        (inst / ".pks" / "config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
        state["b0_status"] = "completed"  # 恢复语义：B0 已完成不再重复运行
        state["phase"] = "b1_running"
        rc = self.run_init(plan, entry, state)
        self.assertEqual(rc, pks.EXIT_PAUSED)
        self.assertEqual(state["b1_status"], "paused")

    def test_completed_workspace_reinit_blocked(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-done", [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        # 成功后再次通过 CLI 初始化同一 Workspace → 阻断，不重复创建
        r = self.run_cli("init", "--workspace", str(ws),
                         "--backend", "git@example.com:org/b.git",
                         "--non-interactive", "--yes")
        self.assertEqual(r.returncode, pks.EXIT_BLOCKED)
        self.assertIn("已存在", r.stdout)

    def test_source_repos_untouched(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-clean", [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        final = ws / "backend"
        self.assertTrue(sh(PY, "-c",
                           "import sys; sys.exit(0)").returncode == 0)
        # 源码仓库工作区干净（无 PKS 写入）
        self.assertEqual(sh("git", "-C", final, "status", "--porcelain").stdout, "")
        self.assertFalse((final / "AGENTS.md").exists())

    def test_agents_exists_without_pointer_needs_manual_merge(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-agents", [("backend", bare)])
        # 判定发生在计划构建时；先放置用户文件再决策
        entry, status = pks.decide_agent_entry(ws)  # ws 尚不存在 → will_create
        self.assertEqual(entry, "AGENTS.md")
        # 模拟：向导构建计划后、执行前用户文件出现 → 执行前再次决策
        ws.mkdir(parents=True, exist_ok=True)
        (ws / pks.STATE_DIRNAME).mkdir(parents=True, exist_ok=True)
        user_entry = ws / "AGENTS.md"
        user_entry.write_text("# 我的工作区说明\n自定义规则……\n", encoding="utf-8")
        before = user_entry.read_bytes()
        entry, status = pks.decide_agent_entry(ws)
        self.assertEqual(entry, "none")
        self.assertEqual(status, "needs_manual_merge")
        state = pks.new_state(plan, status)
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assertEqual(user_entry.read_bytes(), before)  # 字节级未覆盖
        self.assertFalse((ws / "CLAUDE.md").exists())      # 不引用无效入口
        cfg = ((ws / pks.INSTANCE_NAME) / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("agent_entry_mode: manual", cfg)

    def test_agents_with_pointer_claude_preserved(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, _, _, ws = self.make_plan("ws-agents2", [("backend", bare)])
        ws.mkdir(parents=True, exist_ok=True)
        (ws / pks.STATE_DIRNAME).mkdir(parents=True, exist_ok=True)
        adapter = (pks.PRODUCT_ROOT / "adapters" / "AGENTS.md").read_text(encoding="utf-8")
        (ws / "AGENTS.md").write_text(adapter, encoding="utf-8")
        (ws / "CLAUDE.md").write_text("# 用户已有 CLAUDE 配置\n", encoding="utf-8")
        claude_before = (ws / "CLAUDE.md").read_bytes()
        entry, status = pks.decide_agent_entry(ws)
        self.assertEqual(entry, "AGENTS.md")
        self.assertEqual(status, "already_linked")
        state = pks.new_state(plan, status)
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self.assertEqual((ws / "CLAUDE.md").read_bytes(), claude_before)
        self.assertIn("preserved_existing", json.dumps(state, ensure_ascii=False))


# ---------------------------------------------------------------- resume 校验

class TestResumeChecks(B09TestBase):
    def _ns(self, **kw):
        base = dict(workspace=None, repo=[], non_interactive=True, yes=True,
                    dry_run=False, resume=True)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_resume_without_state_blocked(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.prepare_resume_plan(self._ns(workspace=str(ws)), interactive=False)
        self.assertEqual(ctx.exception.code, pks.EXIT_BLOCKED)

    def test_resume_wrong_workspace_blocked(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-a", [("backend", bare)])
        ws.mkdir(parents=True)
        (ws / pks.STATE_DIRNAME).mkdir()
        pks.save_state(ws, state)
        other = self.tmp / "ws-b"
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.prepare_resume_plan(self._ns(workspace=str(other)), interactive=False)
        self.assertEqual(ctx.exception.code, pks.EXIT_BLOCKED)

    def test_resume_plan_hash_mismatch_blocked(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-h", [("backend", bare)])
        ws.mkdir(parents=True)
        (ws / pks.STATE_DIRNAME).mkdir()
        # remote 与提供的 URL 一致（通过 URL 核对），但计划 hash 被改 → hash 校验拦截
        state["repositories"][0]["remote"] = "git@example.com:org/b.git"
        state["plan_hash"] = "0" * 64
        pks.save_state(ws, state)
        ns = self._ns(workspace=str(ws), repo=["backend=git@example.com:org/b.git"])
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.prepare_resume_plan(ns, interactive=False)
        self.assertEqual(ctx.exception.code, pks.EXIT_BLOCKED)
        self.assertIn("hash", ctx.exception.message)

    def test_resume_url_mismatch_blocked(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-u", [("backend", bare)])
        ws.mkdir(parents=True)
        (ws / pks.STATE_DIRNAME).mkdir()
        pks.save_state(ws, state)
        ns = self._ns(workspace=str(ws),
                      repo=["backend=git@example.com:org/other.git"])
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.prepare_resume_plan(ns, interactive=False)
        self.assertEqual(ctx.exception.code, pks.EXIT_BLOCKED)

    def test_resume_all_placed_no_url_needed(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-p", [("backend", bare)])
        ws.mkdir(parents=True)
        (ws / pks.STATE_DIRNAME).mkdir()
        sh("git", "clone", "--", bare, ws / "backend")
        for r in state["repositories"]:
            r["status"] = "placed"
            r["final_path"] = str((ws / r["target_name"]).resolve())
        pks.save_state(ws, state)
        got_plan, got_state, entry2 = pks.prepare_resume_plan(
            self._ns(workspace=str(ws)), interactive=False)
        self.assertEqual([r.id for r in got_plan.repositories], ["backend"])
        self.assertEqual(got_plan.plan_hash(), state["plan_hash"])

    def test_resume_missing_url_non_interactive_rejected(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-m", [("backend", bare)])
        ws.mkdir(parents=True)
        (ws / pks.STATE_DIRNAME).mkdir()
        pks.save_state(ws, state)  # backend 仍为 planned
        with self.assertRaises(pks.SystemExitWithCode) as ctx:
            pks.prepare_resume_plan(self._ns(workspace=str(ws)), interactive=False)
        self.assertEqual(ctx.exception.code, pks.EXIT_USAGE)


# ---------------------------------------------------------------- 杂项安全检查

class TestSecurityStatics(B09TestBase):
    def test_no_shell_true_in_pks_py(self):
        text = (PRODUCT_ROOT / "pks.py").read_text(encoding="utf-8")
        self.assertNotIn("shell=True", text)

    def test_state_snapshot_records_sanitized_remote_only(self):
        bare = make_bare(self.tmp / "b-origin.git", backend_files())
        plan, entry, state, ws = self.make_plan("ws-s", [("backend", bare)])
        snapshot = state["plan_snapshot"]
        # 只记录仓库 ID / 目标目录 / 脱敏 remote；不含凭据类字段
        self.assertEqual(snapshot["repositories"][0]["remote"], str(bare))
        self.assertEqual(snapshot["repositories"][0]["target_name"], "backend")
        text = json.dumps(snapshot, ensure_ascii=False).lower()
        for bad in ("password", "passwd", "secret", "token=", "pat="):
            self.assertNotIn(bad, text)


class TestWizardNavigationCommandContract(unittest.TestCase):
    """初始化向导导航命令与阶段级提示的统一契约。"""

    def test_back_and_legacy_alias_return_from_repository_stage(self):
        for command in ("back", ":back"):
            with self.subTest(command=command):
                with mock.patch.object(pks, "out"), \
                        mock.patch("builtins.input", return_value=command):
                    with self.assertRaises(pks.WizardBackToProject):
                        pks._run_with_wizard_navigation(
                            "repositories", pks.ask_input, "仓库输入："
                        )

    def test_navigation_and_path_help_are_printed_once_per_stage(self):
        answers = iter(["project", r"D:\work\workspace", r"D:\work\pks-data"])

        def collect():
            return (
                pks.ask_input("项目名称："),
                pks.ask_input("工作区路径："),
                pks.ask_input("PKS Instance 路径："),
            )

        with mock.patch.object(pks, "out") as output, \
                mock.patch("builtins.input", side_effect=lambda _prompt: next(answers)):
            values = pks._run_with_wizard_navigation("project_setup", collect)

        self.assertEqual(values[0], "project")
        messages = [str(call.args[0]) for call in output.call_args_list if call.args]
        self.assertEqual(sum("操作：" in message for message in messages), 1)
        self.assertEqual(sum("目录名为 back/cancel" in message for message in messages), 1)

    def test_navigation_help_is_reset_for_a_new_stage(self):
        answers = iter(["project", "repository"])
        with mock.patch.object(pks, "out") as output, \
                mock.patch("builtins.input", side_effect=lambda _prompt: next(answers)):
            pks._run_with_wizard_navigation(
                "project_setup", pks.ask_input, "项目名称："
            )
            pks._run_with_wizard_navigation(
                "repositories", pks.ask_input, "仓库输入："
            )

        messages = [str(call.args[0]) for call in output.call_args_list if call.args]
        navigation_lines = [message for message in messages if "操作：" in message]
        self.assertEqual(len(navigation_lines), 2)
        self.assertIn("首步无上一步", navigation_lines[0])
        self.assertIn("返回项目配置", navigation_lines[1])

    def test_back_at_first_step_is_not_treated_as_a_path(self):
        answers = iter(["back", r"D:\work\workspace"])
        with mock.patch.object(pks, "out") as output, \
                mock.patch("builtins.input", side_effect=lambda _prompt: next(answers)):
            value = pks._run_with_wizard_navigation(
                "project_setup", pks.ask_input, "请输入 Workspace 路径："
            )
        self.assertEqual(value, r"D:\work\workspace")
        messages = [str(call.args[0]) for call in output.call_args_list if call.args]
        self.assertEqual(sum("操作：" in message for message in messages), 1)
        self.assertTrue(any("当前已是第 1 步" in message for message in messages))
        self.assertTrue(any("目录名为 back/cancel" in message for message in messages))

    def test_equals_prefix_escapes_navigation_words_as_literal_values(self):
        for entered, expected in (
            ("=back", "back"),
            ("=cancel", "cancel"),
            ("=:back", ":back"),
            ("=:cancel", ":cancel"),
        ):
            with self.subTest(entered=entered):
                with mock.patch.object(pks, "out"), \
                        mock.patch("builtins.input", return_value=entered):
                    value = pks._run_with_wizard_navigation(
                        "project_setup", pks.ask_input, "项目名称："
                    )
                self.assertEqual(value, expected)

    def test_explicit_relative_path_named_back_is_preserved(self):
        with mock.patch.object(pks, "out"), \
                mock.patch("builtins.input", return_value=r".\back"):
            value = pks._run_with_wizard_navigation(
                "project_setup", pks.ask_input, "PKS Instance 路径："
            )
        self.assertEqual(value, r".\back")

    def test_back_during_plan_review_returns_to_repository_configuration(self):
        with mock.patch.object(pks, "out"), \
                mock.patch("builtins.input", return_value="back"):
            self.assertEqual(pks.ask_plan_review_action(), "edit_repositories")
        with mock.patch.object(pks, "out"), \
                mock.patch("builtins.input", return_value=":back"):
            self.assertEqual(pks.ask_plan_review_action(), "edit_repositories")

    def test_back_during_an_edit_returns_to_plan_and_discards_partial_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            plan = pks.InitPlan(
                project_name="original-project",
                project_id="original-project",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        "backend", "https://github.com/acme/api.git", "backend"
                    )
                ],
                instance_path=str(workspace / pks.INSTANCE_NAME),
            )
            args = argparse.Namespace(
                project_name=None,
                project_id=None,
                workspace=None,
                instance_path=None,
            )
            before = pks._snapshot_init_wizard_args(args)
            answers = iter(["partially-changed-name", "back"])
            with mock.patch.object(pks, "out"), \
                    mock.patch("builtins.input", side_effect=lambda _prompt: next(answers)):
                with self.assertRaises(pks.WizardBackToPlan):
                    pks._run_with_wizard_navigation(
                        "edit_project",
                        pks.edit_project_settings_interactive,
                        args,
                        plan,
                        local_mode=False,
                    )
            pks._restore_init_wizard_args(args, before)
            self.assertEqual(vars(args), before)

    def test_cancel_and_legacy_alias_abort_the_wizard_from_any_stage(self):
        for context in (
            "project_setup", "repositories", "plan_review",
            "edit_project", "edit_repositories",
        ):
            for command in ("cancel", ":cancel"):
                with self.subTest(context=context, command=command):
                    with mock.patch.object(pks, "out"), \
                            mock.patch("builtins.input", return_value=command):
                        with self.assertRaises(pks.SystemExitWithCode) as raised:
                            pks._run_with_wizard_navigation(
                                context, pks.ask_input, "测试输入："
                            )
                    self.assertEqual(raised.exception.code, pks.EXIT_USAGE)
                    self.assertIn("未执行 Clone", raised.exception.message)

    def test_back_during_edit_aborts_the_uncommitted_edit_context(self):
        for context in ("edit_project", "edit_repositories"):
            with self.subTest(context=context):
                with mock.patch.object(pks, "out"), \
                        mock.patch("builtins.input", return_value=":back"):
                    with self.assertRaises(pks.WizardBackToPlan):
                        pks._run_with_wizard_navigation(
                            context, pks.ask_input, "编辑输入："
                        )


    def test_init_confirmation_prompt_uses_the_same_navigation_commands(self):
        with mock.patch.object(pks, "out"), \
                mock.patch("builtins.input", return_value="cancel"):
            with self.assertRaises(pks.SystemExitWithCode):
                pks._run_with_wizard_navigation(
                    "repositories", pks.ask_confirm, "HTTP 传输风险，是否继续？"
                )


    def test_local_attach_confirm_exits_review_loop_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            repo_path = Path(tmp) / "backend"
            repo_path.mkdir()
            plan = pks.InitPlan(
                project_name="local-confirm-project",
                project_id="local-confirm-project",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        "backend", str(repo_path), "backend"
                    )
                ],
                instance_path=str(workspace / pks.INSTANCE_NAME),
            )
            snapshots = [(
                "backend",
                repo_path,
                {"branch": "main", "status": ""},
            )]
            args = argparse.Namespace(
                entry="AGENTS.md",
                dry_run=False,
                yes=False,
                workspace=str(workspace),
                verbose=False,
            )

            with mock.patch.object(pks, "check_product_files", return_value=[]), \
                    mock.patch.object(pks, "git_executable", return_value="git"), \
                    mock.patch.object(pks, "_resolve_attach_plan", return_value=(plan, snapshots)), \
                    mock.patch.object(pks, "ask_plan_review_action", side_effect=["confirm"]) as review, \
                    mock.patch.object(pks, "out"), \
                    mock.patch.object(pks, "_status"), \
                    mock.patch.dict(os.environ, {pks.VENV_RELAUNCH_MARK: "1"}):
                rc = pks._run_local_repository_init(
                    args, interactive=True, deps_missing=["PyYAML"]
                )

            self.assertEqual(rc, pks.EXIT_BLOCKED)
            review.assert_called_once_with()



if __name__ == "__main__":
    unittest.main()
