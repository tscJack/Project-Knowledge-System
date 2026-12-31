# -*- coding: utf-8 -*-
"""B09 增量增强 v0.2 测试：Workspace / PKS Instance 独立路径 + 配置持久化复用。

覆盖任务矩阵 7.2（路径与持久化）中可本地自动化项；Git URL 矩阵 7.1 由
test_git_url.py 覆盖；Clone 中断恢复 / 多仓库失败隔离由 test_b09_cli.py 覆盖。

运行方式：python -m unittest discover -s tests/cli -v
"""
from __future__ import annotations

import argparse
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
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
import pks  # noqa: E402
from pks_paths import (  # noqa: E402
    PathResolveError, resolve_product_root, resolve_repo_path, resolve_workspace_root,
)

PY = sys.executable


def sh(*args, cwd=None, check=False):
    r = subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def make_source(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "pom.xml").write_text("<project/>", encoding="utf-8")
    sh("git", "-C", path, "init", "-b", "main")
    sh("git", "-C", path, "add", "-A")
    sh("git", "-C", path, "-c", "user.name=pks-test",
       "-c", "user.email=pks-test@example.com", "commit", "-m", "s")
    return path


def make_bare(path: Path) -> Path:
    work = path.parent / (path.name + "-seed")
    make_source(work)
    r = sh("git", "clone", "--bare", "--", work, path)
    assert r.returncode == 0, r.stderr
    shutil.rmtree(work, ignore_errors=True)
    return path


class B09cBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b09c-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def make_plan(self, ws_name: str, repos, instance_path=None,
                  ws_root: Path = None):
        ws = (ws_root or self.tmp) / ws_name
        plan = pks.InitPlan(
            project_name=ws_name, project_id=ws_name,
            workspace=str(ws), instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(id=i, clone_url=str(u), target_name=i)
                          for i, u in repos],
            instance_path=str(instance_path) if instance_path else "")
        entry, status = pks.decide_agent_entry(ws)
        return plan, entry, pks.new_state(plan, status), ws

    def run_init(self, plan, entry, state):
        return pks.execute_plan(plan, entry, state, plan.project_name)

    def run_cli(self, *args):
        return sh(PY, str(PRODUCT_ROOT / "pks.py"), *args)


class TestPrecheckInstancePaths(B09cBase):
    """矩阵 12-17：路径规则拒绝与接受（纯预检，无写入）。"""

    def _plan(self, ws: Path, inst: Path):
        return pks.InitPlan(
            project_name="x", project_id="x", workspace=str(ws),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(id="backend", clone_url="u",
                                             target_name="backend")],
            instance_path=str(inst))

    def test_equal_paths_rejected(self):
        ws = self.tmp / "same"
        errors = pks.precheck_paths(self._plan(ws, ws))
        self.assertTrue(any("不能与 Workspace 相等" in e for e in errors), errors)

    def test_instance_ancestor_of_workspace_rejected(self):
        inst = self.tmp / "outer"
        errors = pks.precheck_paths(self._plan(inst / "inner", inst))
        self.assertTrue(any("祖先" in e for e in errors), errors)

    def test_instance_inside_source_git_root_rejected(self):
        repo = make_source(self.tmp / "host-repo")
        errors = pks.precheck_paths(self._plan(self.tmp / "ws",
                                               repo / "pks-inst"))
        self.assertTrue(any("Git 仓库内部" in e for e in errors), errors)

    def test_instance_already_exists_rejected(self):
        inst = self.tmp / "pks-exists"
        inst.mkdir()
        (inst / "junk.txt").write_text("x", encoding="utf-8")
        errors = pks.precheck_paths(self._plan(self.tmp / "ws", inst))
        self.assertTrue(any("实例目录已存在" in e for e in errors), errors)

    def test_instance_in_product_repo_rejected(self):
        inst = PRODUCT_ROOT / "__b09c_selftest_inst__"
        errors = pks.precheck_paths(self._plan(self.tmp / "ws", inst))
        self.assertTrue(any("产品仓库内部" in e for e in errors), errors)

    def test_independent_trees_accepted_by_path_logic(self):
        """矩阵 7：两棵互不为祖先的独立路径组合按路径逻辑接受。

        历史夹具曾用 Windows 盘符 C:/ D:/：Linux 上 C:/ 是相对路径段，
        resolve 后落入 CI checkout 仓库内部并触发祖先 Git Root 门禁
        （PKS-CI-FAILURE-DIAGNOSIS-001）。现改为平台无关夹具：临时目录下
        两个不存在的独立子路径（互不为祖先、均不落入任何 Git 仓库），
        Windows / Linux 语义一致。
        """
        ws = self.tmp / "on-x" / "ws"
        inst = self.tmp / "on-y" / "inst"
        errors = [e for e in pks.precheck_paths(self._plan(ws, inst))
                  if ("Git" in e or "相等" in e or "祖先" in e)]
        self.assertEqual(errors, [])

    def test_default_instance_inside_workspace_accepted(self):
        ws = self.tmp / "ws"
        plan, entry, state, _ = self.make_plan("ws", [("backend", "u")])
        errors = pks.precheck_paths(plan)
        self.assertEqual(errors, [])

    def test_unc_path_resolver_unit(self):
        """矩阵 10：UNC 路径在 resolver 层按词法规范化（不触网、不做存在性检查）。"""
        cfg = {"workspace": {"root": "@workspace"}}
        lp = {"workspace_root": "//server/share/pks-ws"}
        got = resolve_workspace_root(Path("D:/inst"), cfg, lp)
        self.assertIn("server", str(got))
        rp = resolve_repo_path(Path("D:/inst"), "backend",
                               {"path": "backend", "base": "workspace"},
                               cfg, lp)
        self.assertIn("backend", str(rp))

    def test_posix_style_paths_resolver_unit(self):
        """矩阵 11：Linux/macOS 形态路径（词法解析；Windows 上 /... 映射到当前盘符，
        因此按尾段断言，两端平台语义一致）。"""
        cfg = {"workspace": {"root": "@workspace"}}
        lp = {"workspace_root": "/home/user/pks-ws"}
        rp = resolve_repo_path(Path("/srv/pks"), "backend",
                               {"path": "backend", "base": "workspace"},
                               cfg, lp)
        self.assertTrue(str(rp).replace("\\", "/").endswith("pks-ws/backend"),
                        str(rp))

    def test_junction_or_symlink_resolution(self):
        """矩阵 16：符号链接 / Junction 指向真实目录时按真实位置判定。"""
        real = self.tmp / "real-ws"
        real.mkdir()
        link = self.tmp / "link-ws"
        try:
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不允许创建目录符号链接（Windows 需开发者模式/管理员）")
        plan = self._plan(link, self.tmp / "inst")
        errors = pks.precheck_paths(plan)
        self.assertEqual([e for e in errors if "Git" in e or "相等" in e], [])


class TestPathMatrixE2E(B09cBase):
    """矩阵 1-9 / 18-24：路径组合 E2E 与持久化契约。"""

    def _bare(self, name):
        return make_bare(self.tmp / name)

    def _assert_persisted(self, ws: Path, inst: Path, project_id: str):
        # 18: 指针存在且指向实例
        ptr = ws / ".pks-workspace.yaml"
        self.assertTrue(ptr.exists())
        import yaml  # 测试环境具备
        pointer = yaml.safe_load(ptr.read_text(encoding="utf-8"))
        self.assertTrue(pks.same_path(pointer["pks_instance_path"], inst))
        self.assertEqual(pointer["project_id"], project_id)
        self.assertIn(pointer["agent_entry_status"],
                      ("created", "already_linked"))
        # 19: local-paths 不被实例 Git 跟踪
        st = sh("git", "-C", inst, "status", "--porcelain").stdout
        self.assertNotIn("local-paths", st)
        # 20: config 不含本机绝对路径
        cfg_text = (inst / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertNotIn(str(ws), cfg_text)
        self.assertIn("base: workspace", cfg_text)
        self.assertIn("@workspace", cfg_text)
        # 23/24: 外部实例下 AGENTS 指向指针；CLAUDE 只引用 @AGENTS.md
        entry = (ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(".pks-workspace.yaml", entry)
        claude = (ws / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("@AGENTS.md", claude)
        # ready
        boot = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", boot)
        self.assertFalse((ws / pks.STATE_DIRNAME).exists())

    def test_default_paths_e2e(self):
        """矩阵 1：均默认 → workspace/project-pks。"""
        bare = self._bare("b1.git")
        plan, entry, state, ws = self.make_plan("ws1", [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self._assert_persisted(ws, ws / "project-pks", "ws1")

    def test_custom_workspace_only_e2e(self):
        """矩阵 2：只自定义 Workspace（中文 + 空格）。"""
        bare = self._bare("b2.git")
        ws = self.tmp / "我的 项目"
        plan, entry, state, _ = self.make_plan("unused", [("backend", bare)],
                                               ws_root=self.tmp.parent)
        plan.workspace = str(ws)
        plan.project_id = pks.make_project_id(ws.name)[0]
        state = pks.new_state(plan, entry and status_or_default(entry))
        self.assertEqual(self.run_init(plan, pks.decide_agent_entry(ws)[0], state),
                         pks.EXIT_OK)
        self._assert_persisted(ws, ws / "project-pks", plan.project_id)

    def test_custom_instance_only_same_drive_e2e(self):
        """矩阵 3/6：只自定义 Instance（Workspace 外同盘）。"""
        bare = self._bare("b3.git")
        ws = self.tmp / "ws3"
        inst = self.tmp / "inst3-独立"
        plan, entry, state, _ = self.make_plan("ws3", [("backend", bare)],
                                               instance_path=inst)
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self._assert_persisted(ws, inst, "ws3")
        # 实例不在 Workspace 内
        self.assertFalse(pks.is_within(inst, ws))

    def test_instance_inside_workspace_subdir_e2e(self):
        """矩阵 5：Instance 为 Workspace 自定义子目录。"""
        bare = self._bare("b5.git")
        ws = self.tmp / "ws5"
        inst = ws / "pks-dir"
        plan, entry, state, _ = self.make_plan("ws5", [("backend", bare)],
                                               instance_path=inst)
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        self._assert_persisted(ws, inst, "ws5")

    def test_both_custom_chinese_space_e2e(self):
        """矩阵 4/8/9：两者均自定义 + 中文 + 空格。"""
        bare = self._bare("b9.git")
        ws = self.tmp / "业务 系统"
        inst = self.tmp / "PKS 实例"
        plan, entry, state, _ = self.make_plan("unused", [("backend", bare)],
                                               instance_path=inst,
                                               ws_root=self.tmp.parent)
        plan.workspace = str(ws)
        plan.project_id = pks.make_project_id(ws.name)[0]
        state = pks.new_state(plan, pks.decide_agent_entry(ws)[1])
        self.assertEqual(self.run_init(plan, pks.decide_agent_entry(ws)[0], state),
                         pks.EXIT_OK)
        self._assert_persisted(ws, inst, plan.project_id)


def status_or_default(entry):
    return "will_create"


class TestResolverAndLegacyConfig(B09cBase):
    """矩阵 21/22：旧配置向后兼容；消费者经统一 resolver 解析。"""

    def test_legacy_config_without_base_resolves_from_instance(self):
        inst = self.tmp / "inst"
        ws = self.tmp / "ws"
        (inst / ".pks").mkdir(parents=True)
        (inst / ".pks" / "config.yaml").write_text(
            "schema_version: 1\n"
            "pks: {product_version: x, instance_name: project-pks, instance_root: .}\n"
            "workspace: {root: .., agent_entry_mode: manual}\n"
            "repositories:\n  backend:\n    path: ../ws-backend\n    kind: source\n"
            "privacy: {never_store_secrets: true, never_store_personal_data: true,"
            " inspect_secret_file_contents: false}\n",
            encoding="utf-8")
        cfg = pks.__dict__  # noqa: F841  （占位，实际用 load_yaml）
        import yaml  # 测试环境具备
        config = yaml.safe_load((inst / ".pks" / "config.yaml").read_text(encoding="utf-8"))
        rp = resolve_repo_path(inst, "backend",
                               config["repositories"]["backend"], config)
        self.assertTrue(pks.same_path(rp, ws.parent / "ws-backend") or
                        rp.name == "ws-backend")

    def test_workspace_base_without_local_paths_fails_closed(self):
        inst = self.tmp / "inst2"
        inst.mkdir(parents=True)
        cfg = {"workspace": {"root": "@workspace"}}
        with self.assertRaises(PathResolveError):
            resolve_workspace_root(inst, cfg, {})

    def test_checker_resolves_workspace_base_paths(self):
        """矩阵 22：pks_check config 检查经 resolver 解析（workspace 基准）。"""
        bare = make_bare(self.tmp / "cb.git")
        ws = self.tmp / "ws-cb"
        inst = self.tmp / "inst-cb"
        plan, entry, state, _ = self.make_plan("ws-cb", [("backend", bare)],
                                               instance_path=inst)
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        r = sh(PY, str(PRODUCT_ROOT / "tools" / "quality" / "pks_check.py"),
               "config", "--instance", inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[通过] 仓库路径可解析：backend", r.stdout)



def _allow_local_url_patch():
    """测试夹具：让 pks 层 URL 校验放行本地 bare 路径（仅 reconfigure 机制测试使用；
    产品对真实用户的 URL 门禁保持不变——远程仓库仅接受 http/https/ssh）。"""
    def fake_validate(raw):
        clean = (raw or "").strip()
        if "://" in clean:
            ok, msg, clean2, info = pks.validate_git_url_detailed(raw)
            return ok, msg, clean2, info
        return True, "", clean, {"kind": "local", "insecure_http": False,
                                 "warnings": []}
    return mock.patch.object(pks, "validate_git_url_detailed", fake_validate)


class TestReinitAndReconfigure(B09cBase):
    """矩阵 25/26/27：再次 init 不重复；--reconfigure 差异确认；失败不覆盖。"""

    def _init_project(self, ws_name):
        bare = make_bare(self.tmp / f"{ws_name}-origin.git")
        ws = self.tmp / ws_name
        plan, entry, state, _ = self.make_plan(ws_name, [("backend", bare)])
        self.assertEqual(self.run_init(plan, entry, state), pks.EXIT_OK)
        return ws, ws / "project-pks", bare

    def test_reinit_no_reask_no_clone_no_b0(self):
        """矩阵 25：再次 init --workspace → already_initialized，不重复执行。"""
        ws, inst, _ = self._init_project("ws-re")
        before = pks.__dict__  # noqa: F841
        snapshot = sorted(p.name for p in ws.iterdir())
        r = self.run_cli("init", "--workspace", ws)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已初始化项目", r.stdout)
        self.assertIn("already_initialized", r.stdout)
        self.assertIn("ready_for_first_task", r.stdout)
        self.assertNotIn("B0", r.stdout.split("已初始化项目")[1])
        self.assertEqual(sorted(p.name for p in ws.iterdir()), snapshot)

    def _reconfigure(self, ws: Path, repo_specs: list[str], *, yes=True,
                     dry_run=False):
        """进程内调用 cmd_reconfigure（URL 门禁在模块边界放行本地 bare 夹具；
        产品对真实用户的远程 URL 门禁保持不变）。返回 (rc, 捕获的 stdout)。"""
        import contextlib
        import io
        args = argparse.Namespace(
            workspace=str(ws), repo=list(repo_specs), backend=None,
            frontend=None, app=None, instance_path=None, yes=yes,
            dry_run=dry_run, non_interactive=True)
        buf = io.StringIO()
        with _allow_local_url_patch(), \
                contextlib.redirect_stdout(buf):
            rc = pks.cmd_reconfigure(args, interactive=False, deps_missing=[])
        return rc, buf.getvalue()

    def test_reconfigure_requires_confirmation(self):
        """矩阵 26：--reconfigure 展示差异并要求确认。"""
        ws, inst, _ = self._init_project("ws-rf")
        bare2 = make_bare(self.tmp / "docs-origin.git")
        # 非交互缺 --yes → 拒绝
        rc0, _ = self._reconfigure(ws, [f"docs={bare2}"], yes=False)
        self.assertEqual(rc0, pks.EXIT_USAGE)
        # dry-run 只展示计划，不写入
        rc1, out1 = self._reconfigure(ws, [f"docs={bare2}"], dry_run=True)
        self.assertEqual(rc1, pks.EXIT_OK, out1)
        self.assertIn("Reconfigure 差异计划", out1)
        self.assertIn("docs", out1)
        cfg_before = (inst / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertNotIn("docs:", cfg_before)
        # 正式执行
        rc2, out2 = self._reconfigure(ws, [f"docs={bare2}"])
        self.assertEqual(rc2, pks.EXIT_OK, out2)
        cfg_after = (inst / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("docs:", cfg_after)
        self.assertIn("base: workspace", cfg_after)
        self.assertTrue((ws / "docs").is_dir())
        prof = (inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("docs", prof)  # B1 增量合并
        # 再次执行：已存在 → 不重复注册
        rc3, out3 = self._reconfigure(ws, [f"docs={bare2}"])
        self.assertEqual(rc3, pks.EXIT_OK, out3)
        self.assertIn("已存在", out3)
        # CLI 接线（无新增仓库 → 无可自动应用项，不触 URL 门禁）
        r = self.run_cli("init", "--workspace", ws, "--reconfigure",
                         "--non-interactive", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("无可安全自动应用", r.stdout)
        # CLI 缺 --workspace → 参数错误；非交互缺 --yes → 拒绝
        r2 = self.run_cli("init", "--reconfigure", "--non-interactive")
        self.assertEqual(r2.returncode, pks.EXIT_USAGE)
        r3 = self.run_cli("init", "--workspace", ws, "--reconfigure",
                          "--non-interactive")
        self.assertEqual(r3.returncode, pks.EXIT_USAGE)

    def test_reconfigure_target_exists_blocked(self):
        """矩阵 27：目标已存在 → 阻断，config 不被污染。"""
        ws, inst, _ = self._init_project("ws-rb")
        (ws / "docs").mkdir()
        bare2 = make_bare(self.tmp / "docs2-origin.git")
        rc, _ = self._reconfigure(ws, [f"docs={bare2}"])
        self.assertEqual(rc, pks.EXIT_BLOCKED)
        self.assertNotIn("docs:", (inst / ".pks" / "config.yaml")
                         .read_text(encoding="utf-8"))

    def test_reinit_without_pointer_still_fail_closed(self):
        """无指针的非空 Workspace 依旧阻断（不自动接管）。"""
        ws = self.tmp / "ws-plain"
        ws.mkdir()
        (ws / "user.txt").write_text("data", encoding="utf-8")
        r = self.run_cli("init", "--workspace", ws,
                         "--backend", "git@host:org/b.git",
                         "--non-interactive", "--yes")
        self.assertEqual(r.returncode, pks.EXIT_BLOCKED)


class ProductRuntimeLocatorTest(B09cBase):
    """共享 Product Runtime 定位：自动登记、旧实例补绑、dry-run 与 fail-closed。"""

    def make_legacy_instance(self, name="runtime-ws", *, workspace_root="..",
                             ignore_runtime_path=True):
        import yaml
        workspace = self.tmp / name
        instance = workspace / "project-pks"
        (instance / ".pks").mkdir(parents=True)
        (instance / ".gitignore").write_text(
            (".pks/local-paths.yaml\n" if ignore_runtime_path else ".venv/\n"),
            encoding="utf-8",
        )
        config = {
            "schema_version": 1,
            "pks": {"product_version": "0.1.0", "instance_name": "project-pks",
                    "instance_root": "."},
            "workspace": {"root": workspace_root},
            "repositories": {},
            "privacy": {"never_store_secrets": True,
                        "never_store_personal_data": True,
                        "inspect_secret_file_contents": False},
        }
        (instance / ".pks" / "config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        sh("git", "-C", instance, "init", "-b", "main", check=True)
        sh("git", "-C", instance, "add", "-A", check=True)
        sh("git", "-C", instance, "-c", "user.name=pks-test",
           "-c", "user.email=pks-test@example.com", "commit", "-m", "fixture",
           check=True)
        return workspace, instance

    def test_runtime_bind_adds_product_root_and_preserves_workspace(self):
        workspace, instance = self.make_legacy_instance()
        result = self.run_cli("runtime", "bind", "--instance", instance, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        import yaml
        local_paths = yaml.safe_load(
            (instance / ".pks" / "local-paths.yaml").read_text(encoding="utf-8"))
        self.assertEqual(Path(local_paths["workspace_root"]).resolve(), workspace.resolve())
        self.assertEqual(Path(local_paths["product_root"]).resolve(), PRODUCT_ROOT.resolve())
        self.assertEqual(resolve_product_root(instance), PRODUCT_ROOT.resolve())

    def test_runtime_bind_dry_run_does_not_write(self):
        _workspace, instance = self.make_legacy_instance("runtime-dry-run")
        result = self.run_cli("runtime", "bind", "--instance", instance,
                              "--dry-run", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("dry-run", result.stdout)
        self.assertFalse((instance / ".pks" / "local-paths.yaml").exists())

    def test_runtime_bind_noninteractive_requires_explicit_yes(self):
        _workspace, instance = self.make_legacy_instance("runtime-no-yes")
        result = subprocess.run(
            [PY, str(PRODUCT_ROOT / "pks.py"), "runtime", "bind",
             "--instance", str(instance)],
            input="", capture_output=True, text=True, encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, pks.EXIT_USAGE,
                         result.stdout + result.stderr)
        self.assertFalse((instance / ".pks" / "local-paths.yaml").exists())

    def test_runtime_bind_refuses_to_write_unignored_local_paths(self):
        _workspace, instance = self.make_legacy_instance(
            "runtime-not-ignored", ignore_runtime_path=False)
        result = self.run_cli("runtime", "bind", "--instance", instance, "--yes")
        self.assertEqual(result.returncode, pks.EXIT_BLOCKED,
                         result.stdout + result.stderr)
        self.assertFalse((instance / ".pks" / "local-paths.yaml").exists())


    def test_runtime_bind_refuses_instance_without_own_git_root(self):
        _workspace, instance = self.make_legacy_instance("runtime-no-own-git")
        shutil.rmtree(instance / ".git")
        result = self.run_cli("runtime", "bind", "--instance", instance, "--yes")
        self.assertEqual(result.returncode, pks.EXIT_BLOCKED,
                         result.stdout + result.stderr)
        self.assertFalse((instance / ".pks" / "local-paths.yaml").exists())

    def test_runtime_bind_refuses_tracked_local_paths_file(self):
        _workspace, instance = self.make_legacy_instance("runtime-tracked")
        local_paths = instance / ".pks" / "local-paths.yaml"
        local_paths.write_text(
            """schema_version: 1
workspace_root: ..
created_at: 2026-12-29
""",
            encoding="utf-8",
        )
        sh("git", "-C", instance, "add", "-f", ".pks/local-paths.yaml", check=True)
        sh("git", "-C", instance, "-c", "user.name=pks-test",
           "-c", "user.email=pks-test@example.com", "commit", "-m", "track local paths",
           check=True)
        original = local_paths.read_text(encoding="utf-8")
        result = self.run_cli("runtime", "bind", "--instance", instance, "--yes")
        self.assertEqual(result.returncode, pks.EXIT_BLOCKED,
                         result.stdout + result.stderr)
        self.assertEqual(local_paths.read_text(encoding="utf-8"), original)

    def test_product_root_schema_rejects_relative_paths(self):
        import json
        import jsonschema
        schema = json.loads(
            (PRODUCT_ROOT / "schemas" / "local-paths.schema.json").read_text(
                encoding="utf-8"
            )
        )
        valid = {
            "schema_version": 1,
            "workspace_root": str(self.tmp.resolve()),
            "product_root": str(PRODUCT_ROOT.resolve()),
            "created_at": "2026-12-29",
        }
        jsonschema.validate(valid, schema)
        invalid = dict(valid, product_root="tools/Project-Knowledge-System")
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(invalid, schema)

    def test_product_root_resolution_fails_closed_when_unbound_or_invalid(self):
        with self.assertRaises(PathResolveError):
            resolve_product_root(self.tmp / "not-used",
                                 {"workspace_root": str(self.tmp)})
        invalid_root = self.tmp / "not-a-product"
        invalid_root.mkdir()
        with self.assertRaises(PathResolveError):
            resolve_product_root(self.tmp / "not-used",
                                 {"workspace_root": str(self.tmp),
                                  "product_root": str(invalid_root)})



if __name__ == "__main__":
    unittest.main()
