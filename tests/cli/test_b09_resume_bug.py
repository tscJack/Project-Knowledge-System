# -*- coding: utf-8 -*-
"""BUG-B09-RESUME-001 回归测试：Resume 状态识别 / 安全放置 / B0 硬门禁。

使用本地临时 bare repo 与真实 git 子进程模拟 Clone / Checkout 失败与人工恢复；
不依赖内网服务器、真实业务代码或凭据。

运行方式：python -m unittest discover -s tests/cli -v
"""
from __future__ import annotations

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


def sh(*args, cwd=None, check=False):
    r = subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def make_bare(path: Path) -> Path:
    seed = path.parent / (path.name + "-seed")
    seed.mkdir()
    (seed / "README.md").write_text("# fixture\n", encoding="utf-8")
    for d in range(3):
        (seed / f"dir-{d}").mkdir()
        for i in range(12):
            (seed / f"dir-{d}" / f"f{i}.txt").write_text(f"content {d}-{i}\n",
                                                         encoding="utf-8")
    sh("git", "-C", seed, "init", "-b", "main")
    sh("git", "-C", seed, "add", "-A")
    sh("git", "-C", seed, "-c", "user.name=pks-test",
       "-c", "user.email=pks-test@example.com", "commit", "-m", "fixture")
    sh("git", "clone", "--bare", "--", seed, path)
    shutil.rmtree(seed, ignore_errors=True)
    return path


class ResumeBugBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-resume-bug-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bare = make_bare(self.tmp / "origin.git")
        self.ws = self.tmp / "ws"
        self.plan = pks.InitPlan(
            project_name="ws", project_id="ws", workspace=str(self.ws),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(id="backend",
                                             clone_url=str(self.bare),
                                             target_name="backend")])
        self.entry, self.status = pks.decide_agent_entry(self.ws)
        self.state = pks.new_state(self.plan, self.status)

    def staging(self) -> Path:
        return (self.ws / pks.STATE_DIRNAME / "staging" /
                self.state["run_id"] / "backend")

    def clone_into_staging(self) -> Path:
        st = self.staging()
        st.parent.mkdir(parents=True, exist_ok=True)
        r = sh("git", "clone", "--", self.bare, st)
        self.assertEqual(r.returncode, 0, r.stderr)
        return st

    def mark_failed_with_staging(self):
        st = self.clone_into_staging()
        rs = pks.repo_state(self.state, "backend")
        rs.update(status="failed", staging_path=str(st), final_path=None,
                  last_error_code=128)
        self.state["phase"] = "blocked"
        self.state["b0_status"] = "blocked"
        self.state["last_error"] = "B0 blocked (rc=4)"
        pks.save_state(self.ws, self.state)
        return st

    def run_plan(self):
        return pks.execute_plan(self.plan, self.entry, self.state,
                                self.plan.project_name)


class TestStagingProbe(unittest.TestCase):
    """矩阵 1-6：staging 分类探测（无 HEAD / checkout 失败 / clean / dirty / origin 不匹配）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-probe-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bare = make_bare(self.tmp / "origin.git")
        self.other = make_bare(self.tmp / "other.git")

    def _clone(self, name="st"):
        st = self.tmp / name
        sh("git", "clone", "--", self.bare, st)
        return st

    def test_no_staging(self):
        p = pks.probe_staging({"staging_path": str(self.tmp / "nope")},
                              str(self.bare), self.tmp / "backend")
        self.assertEqual(p["status"], "no_staging")

    def test_clone_failed_no_head(self):
        st = self.tmp / "st"
        st.mkdir()
        sh("git", "-C", st, "init", "-b", "main")
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertIn(p["status"], ("checkout_incomplete", "repository_corrupt"))
        self.assertIsNone(p["head"])

    def test_checkout_failed_head_exists_but_dirty(self):
        st = self._clone()
        (st / "README.md").unlink()  # 模拟 checkout 中断：文件缺失
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_incomplete")
        self.assertIsNotNone(p["head"])

    def test_only_git_dir_not_ready(self):
        st = self._clone()
        for child in list(st.iterdir()):
            if child.name != ".git":
                shutil.rmtree(child, ignore_errors=True) if child.is_dir() \
                    else child.unlink()
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_incomplete")

    def test_clean_staging_is_checkout_ready(self):
        st = self._clone()
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_ready")
        self.assertGreater(p["tracked"], 0)

    def test_dirty_staging_forbidden(self):
        st = self._clone()
        (st / "untracked.txt").write_text("x", encoding="utf-8")
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_incomplete")

    def test_remote_mismatch(self):
        st = self._clone()
        p = pks.probe_staging({"staging_path": str(st)}, str(self.other),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "remote_mismatch")

    def test_placement_conflict_final_exists(self):
        st = self._clone()
        final = self.tmp / "backend"
        final.mkdir()
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare), final)
        self.assertEqual(p["status"], "placement_conflict")

    def test_repository_corrupt(self):
        st = self.tmp / "st"
        st.mkdir()
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "repository_corrupt")

    def test_git_operation_in_progress(self):
        st = self._clone()
        (st / ".git" / "MERGE_HEAD").write_text("abc", encoding="utf-8")
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_incomplete")

    def test_longpaths_config_does_not_block_probe(self):
        """矩阵 19：Windows 深层 staging + core.longpaths=true。"""
        st = self._clone()
        sh("git", "-C", st, "config", "core.longpaths", "true")
        deep = st / "dir-0" / "deep" / "deeper" / "deepest"
        deep.mkdir(parents=True, exist_ok=True)
        # 深层目录含未跟踪文件 → 不干净探测为 checkout_incomplete；清理后 ready
        shutil.rmtree(st / "dir-0" / "deep")
        p = pks.probe_staging({"staging_path": str(st)}, str(self.bare),
                              self.tmp / "backend")
        self.assertEqual(p["status"], "checkout_ready")


class TestResumePlacementAndGate(ResumeBugBase):
    """矩阵 3/4/7-12/20：恢复后放置、B0 门禁、端到端。"""

    def test_user_restored_checkout_resume_e2e(self):
        """最重要场景：HEAD 存在、clean、state=failed、PKS 实例部分创建 → resume 成功。"""
        st = self.mark_failed_with_staging()
        inst = self.ws / pks.INSTANCE_NAME
        inst.mkdir(parents=True)
        sh("git", "-C", inst, "init", "-b", "main")
        head_before = pks.git_head(st)
        from tools.bootstrap.b0_install import TEMPLATE_FILES
        src_root = PRODUCT_ROOT / "templates" / "instance"
        for rel in TEMPLATE_FILES:
            dst = inst / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, dst)
        self.assertEqual(pks.EXIT_OK, self.run_plan())
        final = self.ws / "backend"
        self.assertTrue((final / ".git").exists())
        self.assertEqual(pks.git_head(final), head_before)
        boot = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("ready_for_first_task", boot)
        self.assertIn("B0", boot)
        self.assertFalse((self.ws / pks.STATE_DIRNAME / "staging" /
                          self.state["run_id"] / "backend").exists())

    def test_staging_clean_state_failed_resume_places(self):
        self.mark_failed_with_staging()
        self.assertEqual(pks.EXIT_OK, self.run_plan())
        self.assertEqual(pks.repo_state(self.state, "backend")["status"],
                         "placed")
        self.assertTrue((self.ws / "backend" / ".git").exists())
        self.assertIn("ready_for_first_task",
                      (self.ws / pks.INSTANCE_NAME / ".pks" /
                       "bootstrap-state.yaml").read_text(encoding="utf-8"))

    def test_staging_dirty_blocks_without_placement_or_b0(self):
        st = self.mark_failed_with_staging()
        (st / "dirty.txt").write_text("x", encoding="utf-8")
        with mock.patch.object(pks, "run_b0", side_effect=AssertionError("B0 不得被调用")):
            rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_PAUSED)
        self.assertFalse((self.ws / "backend").exists())
        self.assertTrue(st.exists())

    def test_no_reclone_when_checkout_ready(self):
        self.mark_failed_with_staging()
        with mock.patch.object(pks, "git_clone",
                               side_effect=AssertionError("不得重复 Clone")):
            rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_OK)

    def test_final_exists_reject_placement(self):
        st = self.mark_failed_with_staging()
        (self.ws / "backend").mkdir()
        (self.ws / "backend" / "user.txt").write_text("keep", encoding="utf-8")
        rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_BLOCKED)
        self.assertEqual((self.ws / "backend" / "user.txt").read_text(encoding="utf-8"),
                         "keep")
        self.assertTrue(st.exists())

    def test_placement_failure_keeps_staging(self):
        st = self.mark_failed_with_staging()
        with mock.patch.object(pks.shutil, "move",
                               side_effect=OSError("simulated move failure")):
            rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_BLOCKED)
        self.assertTrue(st.exists())
        self.assertNotIn("placed", pks.repo_state(self.state, "backend").get("status", ""))

    def test_placed_repo_not_recloned(self):
        self.assertEqual(pks.EXIT_OK, self.run_plan())
        # 再次执行同 plan/state：仓库已 placed，staging 已移走，不重复 Clone
        with mock.patch.object(pks, "git_clone",
                               side_effect=AssertionError("不得重复 Clone")):
            rc = pks.execute_plan(self.plan, self.entry, self.state,
                                  self.plan.project_name)
        self.assertEqual(rc, pks.EXIT_OK)


class TestB0Gate(unittest.TestCase):
    """矩阵 10-12：B0 硬门禁（未放置绝不允许调用）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b0gate-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plan = pks.InitPlan(
            project_name="ws", project_id="ws", workspace=str(self.tmp / "ws"),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(id="backend", clone_url="u",
                                             target_name="backend")])
        self.state = pks.new_state(self.plan, "will_create")

    def test_unplaced_repo_blocks_gate(self):
        errs = pks.b0_placement_gate(self.plan, self.state)
        self.assertTrue(any("非 placed" in e for e in errs), errs)

    def test_placed_but_missing_final_blocks_gate(self):
        pks.repo_state(self.state, "backend")["status"] = "placed"
        errs = pks.b0_placement_gate(self.plan, self.state)
        self.assertTrue(any("final_path" in e for e in errs), errs)

    def test_no_b0_call_when_remote_unreachable(self):
        # 远端不可达 → clone_failed → 暂停；B0 绝不被调用
        plan = pks.InitPlan(
            project_name="ws", project_id="ws", workspace=str(self.tmp / "ws"),
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url="http://127.0.0.1:1/none.git",
                target_name="backend")])
        state = pks.new_state(plan, "will_create")
        with mock.patch.object(pks, "run_b0",
                               side_effect=AssertionError("B0 不得被调用")):
            rc = pks.execute_plan(plan, "AGENTS.md", state, "ws")
        self.assertEqual(rc, pks.EXIT_PAUSED)
        self.assertFalse((self.tmp / "ws" / pks.INSTANCE_NAME).exists())

    def test_multi_repo_partial_success_blocks_b0(self):
        bare = make_bare(self.tmp / "origin.git")
        plan = pks.InitPlan(
            project_name="ws", project_id="ws", workspace=str(self.tmp / "ws"),
            instance_name=pks.INSTANCE_NAME,
            repositories=[
                pks.RepositorySpec(id="backend", clone_url=str(bare),
                                   target_name="backend"),
                pks.RepositorySpec(id="frontend",
                                   clone_url="http://127.0.0.1:1/none.git",
                                   target_name="frontend")])
        state = pks.new_state(plan, "will_create")
        with mock.patch.object(pks, "run_b0",
                               side_effect=AssertionError("B0 不得被调用")):
            rc = pks.execute_plan(plan, "AGENTS.md", state, "ws")
        self.assertEqual(rc, pks.EXIT_PAUSED)
        # 远端验证阶段即失败：backend 最多完成 remote_verified，B0 绝不执行
        self.assertIn(pks.repo_state(state, "backend")["status"],
                      ("remote_verified", "checkout_ready", "placed", "clone_started"))
        self.assertFalse((self.tmp / "ws" / "frontend").exists())
        self.assertFalse((self.tmp / "ws" / pks.INSTANCE_NAME).exists())


class TestPartialB0Recovery(ResumeBugBase):
    """矩阵 13-17：部分 B0（指针 / 模板 / git init）安全恢复，不覆盖、B0 后才 B1。"""

    def test_b0_then_b1_order(self):
        self.mark_failed_with_staging()
        calls = []
        orig_b0, orig_b1 = pks.run_b0, pks.run_b1
        with mock.patch.object(pks, "run_b0",
                               side_effect=lambda *a, **k: (
                                   calls.append("B0"), orig_b0(*a, **k))[1]), \
             mock.patch.object(pks, "run_b1",
                               side_effect=lambda *a, **k: (
                                   calls.append("B1"), orig_b1(*a, **k))[1]):
            rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_OK)
        self.assertEqual(calls, ["B0", "B1"])

    def test_partial_instance_templates_not_overwritten(self):
        self.mark_failed_with_staging()
        inst = self.ws / pks.INSTANCE_NAME
        inst.mkdir(parents=True)
        sh("git", "-C", inst, "init", "-b", "main")
        from tools.bootstrap.b0_install import TEMPLATE_FILES
        src_root = PRODUCT_ROOT / "templates" / "instance"
        for rel in TEMPLATE_FILES:
            dst = inst / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, dst)
        marker = inst / "AGENTS.md"
        marker.write_text("# 用户修改后的实例入口\n", encoding="utf-8")
        rc = self.run_plan()
        self.assertEqual(rc, pks.EXIT_BLOCKED)  # 模板冲突 → 停止，不覆盖
        self.assertIn("用户修改后的实例入口", marker.read_text(encoding="utf-8"))
        self.assertFalse((inst / ".pks" / "config.yaml").exists())

    def test_precheck_allows_partial_instance(self):
        self.mark_failed_with_staging()
        inst = self.ws / pks.INSTANCE_NAME
        inst.mkdir(parents=True)
        sh("git", "-C", inst, "init", "-b", "main")
        from tools.bootstrap.b0_install import TEMPLATE_FILES
        src_root = PRODUCT_ROOT / "templates" / "instance"
        for rel in TEMPLATE_FILES:
            dst = inst / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / rel, dst)
        errors = pks.precheck_resume_paths(self.plan, self.state)
        self.assertEqual([e for e in errors if "不自动接管" in e], [], errors)


class TestAtomicState(unittest.TestCase):
    """矩阵 18：state.json 原子写入与中断恢复。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-atomic-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_atomic_replace_keeps_old_state_on_failure(self):
        state = {"schema_version": 1, "run_id": "r", "phase": "planned",
                 "repositories": [], "transitions": []}
        pks.save_state(self.tmp, state)
        before = pks.state_file(self.tmp).read_text(encoding="utf-8")
        with mock.patch.object(pks.os, "replace", side_effect=OSError("disk full")):
            state["phase"] = "completed"
            with self.assertRaises(OSError):
                pks.save_state(self.tmp, state)
        self.assertEqual(pks.state_file(self.tmp).read_text(encoding="utf-8"),
                         before)

    def test_transitions_recorded(self):
        state = {"schema_version": 1, "run_id": "r", "phase": "planned",
                 "repositories": [{"id": "backend", "status": "planned"}],
                 "transitions": []}
        pks.transition(self.tmp, state, "cloning", "note")
        pks.set_repo_status(self.tmp, state, "backend", "placed")
        data = pks.load_state(self.tmp)
        self.assertEqual(len(data["transitions"]), 2)
        self.assertTrue(all("at" in t for t in data["transitions"]))

    def test_backup_preserved_on_success_cleanup(self):
        """§11 / B09F-3：成功后清理不得删除任何用户备份 / 历史备份 / 取证文件。"""
        ws = self.tmp / "ws-clean"
        sdir = ws / pks.STATE_DIRNAME
        sdir.mkdir(parents=True)
        state = {"schema_version": 1, "run_id": "r-clean", "phase": "completed",
                 "repositories": [], "transitions": []}
        pks.save_state(ws, state)
        backups = ["state.json.bak-before-resume-fix", "state.json.bak",
                   "state.json.backup-2026-12-18", "state-forensic-2026-12-18.json",
                   "notes.bak", "state.json.history.v1"]
        for name in backups:
            (sdir / name).write_text("{}", encoding="utf-8")
        # 其他 run 的 staging 也保留（不属于本 run）
        other = sdir / "staging" / "other-run-id"
        other.mkdir(parents=True)
        (other / "keep.txt").write_text("keep", encoding="utf-8")
        pks.cleanup_run_state(ws, state)
        for name in backups:
            self.assertTrue((sdir / name).exists(), name)
        self.assertTrue((other / "keep.txt").exists())
        self.assertFalse(pks.state_file(ws).exists())


if __name__ == "__main__":
    unittest.main()
