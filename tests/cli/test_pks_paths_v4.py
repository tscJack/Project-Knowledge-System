# -*- coding: utf-8 -*-
"""第四轮：工作区默认路径、PKS 实例目录与路径安全测试。

覆盖：
- Workspace 默认 = 当前终端目录（Path.cwd），非 Home/Projects/脚本目录；
- 一次 init 内默认路径稳定（init_cwd 固定）；
- PKS Instance 默认 = <最终工作区>/project-pks，随 Workspace 变化；
- Workspace / Instance 即时只读校验（非空目录、相等、祖先、已存在）；
- 仓库目标与实例平级布局不误判；真正的嵌套冲突仍阻断；
- Windows 路径比较（大小写、..、正斜杠、不同盘符）；
- 项目名称示例改为 PKS；
- 非交互 / dry-run 默认路径兼容。

运行：python -m unittest tests.cli.test_pks_paths_v4 -v
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pks  # noqa: E402

from test_b09_init_ux import make_bare  # noqa: E402


def _args(**kw):
    base = dict(workspace=None, backend=None, backend_branch=None,
                frontend=None, frontend_branch=None, app=None, app_branch=None,
                repo=[], repo_branch=[], project_name=None, project_id=None,
                instance_path=None)
    base.update(kw)
    return argparse.Namespace(**base)


class TestWorkspaceDefault(unittest.TestCase):
    def test_default_is_current_cwd_not_home(self):
        tmp = Path(tempfile.mkdtemp(prefix="pks-v4-cwd-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        old = pks._INIT_CWD
        try:
            pks._INIT_CWD = tmp
            ws, inst = pks.wizard_default_paths(_args())
        finally:
            pks._INIT_CWD = old
        self.assertEqual(ws, str(tmp))
        self.assertEqual(inst, str(tmp / "project-pks"))
        self.assertNotIn("Projects", ws)

    def test_default_stable_within_one_init(self):
        tmp1 = Path(tempfile.mkdtemp(prefix="pks-v4-a-"))
        tmp2 = Path(tempfile.mkdtemp(prefix="pks-v4-b-"))
        self.addCleanup(shutil.rmtree, tmp1, ignore_errors=True)
        self.addCleanup(shutil.rmtree, tmp2, ignore_errors=True)
        old = pks._INIT_CWD
        try:
            pks._INIT_CWD = tmp1
            first = pks.wizard_default_paths(_args())[0]
            os.chdir(tmp2)  # 模拟运行中目录变化
            second = pks.wizard_default_paths(_args())[0]
        finally:
            os.chdir(PRODUCT_ROOT)
            pks._INIT_CWD = old
        self.assertEqual(first, second)

    def test_build_plan_uses_cwd(self):
        tmp = Path(tempfile.mkdtemp(prefix="pks-v4-plan-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        old = pks._INIT_CWD
        try:
            pks._INIT_CWD = tmp
            with mock.patch.object(pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")):
                plan, _ = pks.build_init_plan(
                    _args(project_name="项目示例", app="https://git.example.com/o/r.git"),
                    interactive=False)
        finally:
            pks._INIT_CWD = old
        self.assertEqual(plan.workspace, str(tmp))
        self.assertEqual(plan.instance_dir(), tmp / "project-pks")

    def test_explicit_workspace_overrides(self):
        custom = Path(tempfile.mkdtemp(prefix="pks-v4-custom-"))
        self.addCleanup(shutil.rmtree, custom, ignore_errors=True)
        ws, inst = pks.wizard_default_paths(_args(workspace=str(custom)))
        self.assertTrue(Path(ws).is_absolute())
        # Windows may spell the same directory with an 8.3 short path or its long path.
        # Compare filesystem identity, not the textual representation of the path.
        self.assertTrue(Path(ws).samefile(custom))
        self.assertEqual(Path(inst).name, pks.INSTANCE_NAME)
        self.assertTrue(Path(inst).parent.samefile(custom))

    def test_relative_workspace_resolved_against_cwd(self):
        rel = "relative-ws"
        ws, inst = pks.wizard_default_paths(_args(workspace=rel))
        self.assertTrue(Path(ws).is_absolute())
        self.assertEqual(inst, str(Path(ws) / "project-pks"))


class TestInstanceDefault(unittest.TestCase):
    def test_instance_follows_workspace_change(self):
        ws1 = Path(tempfile.mkdtemp(prefix="pks-v4-w1-"))
        ws2 = Path(tempfile.mkdtemp(prefix="pks-v4-w2-"))
        self.addCleanup(shutil.rmtree, ws1, ignore_errors=True)
        self.addCleanup(shutil.rmtree, ws2, ignore_errors=True)
        _, i1 = pks.wizard_default_paths(_args(workspace=str(ws1)))
        _, i2 = pks.wizard_default_paths(_args(workspace=str(ws2)))
        # The instance directory need not exist yet; its existing parent must identify
        # the selected Workspace even when Windows uses an 8.3 path alias.
        self.assertEqual(Path(i1).name, pks.INSTANCE_NAME)
        self.assertEqual(Path(i2).name, pks.INSTANCE_NAME)
        self.assertTrue(Path(i1).parent.samefile(ws1))
        self.assertTrue(Path(i2).parent.samefile(ws2))
        self.assertNotEqual(i1, i2)

    def test_instance_name_fixed_lowercase(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-inst-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        _, inst = pks.wizard_default_paths(_args(workspace=str(ws)))
        self.assertEqual(Path(inst).name, "project-pks")


class TestPathChecks(unittest.TestCase):
    def test_workspace_nonempty_blocked(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-nonempty-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        (ws / "existing.txt").write_text("keep", encoding="utf-8")
        errors = pks.workspace_quick_check(ws)
        self.assertTrue(any("非空" in e or "已存在" in e for e in errors))
        self.assertTrue((ws / "existing.txt").exists())  # 未清理

    def test_workspace_empty_ok(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-empty-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        self.assertEqual(pks.workspace_quick_check(ws), [])

    def test_instance_equal_to_workspace_blocked(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-eq-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        errors = pks.instance_quick_check(ws, ws)
        self.assertTrue(any("不能与工作区目录相同" in e for e in errors))

    def test_instance_ancestor_blocked(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-anc-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        parent = ws.parent
        errors = pks.instance_quick_check(ws, parent)
        self.assertTrue(any("祖先" in e for e in errors))

    def test_instance_default_not_blocked(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-ok-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        errors = pks.instance_quick_check(ws, ws / "project-pks")
        self.assertEqual(errors, [])

    def test_windows_case_and_dotdot_compare(self):
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-win-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        if os.name == "nt":
            # 大小写 + .. + 正斜杠混合，same_path 应判为相同
            a = ws / "sub"
            b = Path(str(ws).upper() + "/sub/..") / "sub"
            self.assertTrue(pks.same_path(a, b))

    def test_sibling_layout_no_false_conflict(self):
        """backend/frontend 与 project-pks 平级：不应误判嵌套冲突。"""
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-sibling-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        plan = pks.InitPlan(
            project_name="demo", project_id="demo", workspace=str(ws),
            instance_name=pks.INSTANCE_NAME,
            repositories=[
                pks.RepositorySpec(id="backend", clone_url="https://git.example.com/a/b.git", target_name="backend"),
                pks.RepositorySpec(id="frontend", clone_url="https://git.example.com/a/f.git", target_name="frontend"),
            ],
            instance_path=str(ws / "project-pks"))
        errors = pks.precheck_paths(plan)
        nest = [e for e in errors if "嵌套冲突" in e]
        self.assertEqual(nest, [])

    def test_real_nesting_conflict_detected(self):
        """实例设为 workspace 时，backend 落入实例内部 → 真冲突仍阻断。"""
        ws = Path(tempfile.mkdtemp(prefix="pks-v4-realconflict-"))
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        plan = pks.InitPlan(
            project_name="demo", project_id="demo", workspace=str(ws),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url="https://git.example.com/a/b.git", target_name="backend")],
            instance_path=str(ws))  # 实例=workspace
        errors = pks.precheck_paths(plan)
        self.assertTrue(any("嵌套冲突" in e for e in errors))
        self.assertTrue(any("不能与 Workspace 相等" in e for e in errors))


class TestUIExamples(unittest.TestCase):
    def test_project_name_example_is_pks(self):
        """向导输出中项目名称示例为 PKS，不再出现 BJRAEE AMS。"""
        import argparse as ap
        args = _args()
        # 项目名称、工作区(回车)、实例(回车)、后端(空)、前端(空)、
        # 单仓库(填一个合法 URL)、分支(回车)、附加(回车)、ID(回车)
        answers = iter(["", "", "", "", "", "https://git.example.com/o/r.git", "", "", ""])
        prompts = []
        with mock.patch.object(pks, "ask_input", side_effect=lambda p, *a, **k: (prompts.append(p), next(answers))[1]), \
                mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
                mock.patch.object(pks, "instance_quick_check", return_value=[]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                pks.wizard_collect(args)
        out = buf.getvalue()
        self.assertIn("例如：PKS", out)
        self.assertNotIn("BJRAEE AMS", out)


class TestEndToEndV4(unittest.TestCase):
    """当前目录作为 Workspace 的完整初始化。"""

    def test_full_init_with_cwd_workspace(self):
        tmp = Path(tempfile.mkdtemp(prefix="pks-v4-e2e-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bare = make_bare(tmp / "origin.git", {"README.md": "# demo\n", "pom.xml": "<p/>\n"})
        ws = tmp / "workspace"   # 空目录，模拟用户当前终端目录
        ws.mkdir()
        old = pks._INIT_CWD
        try:
            pks._INIT_CWD = ws
            plan = pks.InitPlan(
                project_name="项目示例", project_id=pks.make_project_id("项目示例")[0],
                workspace=str(ws), instance_name=pks.INSTANCE_NAME,
                repositories=[pks.RepositorySpec(
                    id="backend", clone_url=str(bare), target_name="backend", branch="")],
                instance_path=str(ws / "project-pks"))
            self.assertEqual(pks.precheck_paths(plan), [])
            entry, status = pks.decide_agent_entry(ws)
            state = pks.new_state(plan, status)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = pks.execute_plan(plan, entry, state, plan.project_name)
        finally:
            pks._INIT_CWD = old
        self.assertEqual(rc, pks.EXIT_OK, buf.getvalue())
        self.assertTrue((ws / "project-pks").exists())
        self.assertTrue((ws / "backend").exists())
        self.assertTrue((ws / "project-pks" / "project" / "PROFILE.yaml").exists())


if __name__ == "__main__":
    unittest.main()
