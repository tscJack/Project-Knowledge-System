# -*- coding: utf-8 -*-
"""PKS-REPOSITORY-LIFECYCLE-001 自动化测试（Test A–T）。

全部使用独立临时 Workspace / Project PKS Instance / Git Fixture；
不触碰任何真实项目或正式实例。

运行方式：
  python -m unittest discover -s tests/repository -v
"""
from __future__ import annotations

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

import yaml

PRODUCT = Path(__file__).resolve().parents[2]
TOOLS = PRODUCT / "tools"
SCRIPT_PATHS = {
    "b0_install.py": TOOLS / "bootstrap" / "b0_install.py",
    "b1_profile.py": TOOLS / "bootstrap" / "b1_profile.py",
    "validate_instance.py": TOOLS / "bootstrap" / "validate_instance.py",
    "b2_first_task.py": TOOLS / "bootstrap" / "b2_first_task.py",
    "pks_check.py": TOOLS / "quality" / "pks_check.py",
    "next_id.py": TOOLS / "knowledge" / "next_id.py",
    "bug_workflow.py": TOOLS / "workflows" / "bug_workflow.py",
    "feature_workflow.py": TOOLS / "workflows" / "feature_workflow.py",
    "route_task.py": TOOLS / "routing" / "route_task.py",
    "knowledge_check.py": TOOLS / "knowledge" / "knowledge_check.py",
    "knowledge_closeout.py": TOOLS / "knowledge" / "knowledge_closeout.py",
    "knowledge_evolve.py": TOOLS / "knowledge" / "knowledge_evolve.py",
    "promote_candidate.py": TOOLS / "knowledge" / "promote_candidate.py",
    "eval_routing.py": TOOLS.parent / "devtools" / "eval_routing.py",
}
sys.path.insert(0, str(PRODUCT / "pks_core"))
sys.path.insert(0, str(PRODUCT))
sys.path.insert(0, str(PRODUCT / "pks_core"))

PY = sys.executable

BACKEND_FILES = {
    "README.md": "# 后端服务\n\n提供后端 API。\n",
    "pom.xml": "<?xml version=\"1.0\"?>\n<project>\n"
               "  <artifactId>backend-service</artifactId>\n"
               "  <properties><java.version>17</java.version></properties>\n"
               "</project>\n",
    "Makefile": "test:\n\techo testing\n\nbuild:\n\techo building\n",
}
FRONTEND_FILES = {
    "package.json": json.dumps({
        "name": "frontend-web",
        "dependencies": {"vue": "^3.4.0", "quasar": "^2.16.0"},
        "scripts": {"build": "vite build", "test": "vitest run"},
    }),
    "README.md": "# 前端页面\n\n提供前端界面。\n",
}


def run_script(script: str, *args):
    return subprocess.run(
        [PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)


def git(*args: str, cwd: Path | None = None, check: bool = True):
    cmd = ["git"] + (["-C", str(cwd)] if cwd else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, shell=False)
    if check:
        assert r.returncode == 0, f"git {args}: {r.stderr}"
    return r


def make_repo(path: Path, files: dict, origin: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    git("init", "-b", "main", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fixture", cwd=path)
    if origin:
        git("remote", "add", "origin", origin, cwd=path)
    return path


class LifecycleBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-repolife-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.backend = make_repo(self.ws / "backend", BACKEND_FILES,
                                 origin="https://example.com/team/backend.git")
        self.frontend = make_repo(self.ws / "frontend", FRONTEND_FILES,
                                  origin="https://example.com/team/frontend.git")
        self.inst = self.tmp / "pks-inst"
        self.cfg_path = self.inst / ".pks" / "config.yaml"
        self.prof_path = self.inst / "project" / "PROFILE.yaml"
        r = run_script("b0_install.py", "--workspace", self.ws,
                       "--instance-path", self.inst,
                       "--repo", f"backend={self.backend}",
                       "--repo", f"frontend={self.frontend}",
                       "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("b1_profile.py", "--instance", self.inst, "--project-id", "demo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ---- helpers ----
    def cli(self, *args, input_text=""):
        return subprocess.run(
            [PY, str(PRODUCT / "pks.py"), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False, input=input_text)

    def run_main(self, argv: list[str]):
        """进程内调用 pks.main（用于 mock B1 / 写入失败注入）。"""
        import pks
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = pks.main(argv)
        return rc, buf_out.getvalue(), buf_err.getvalue()

    def load_cfg(self) -> dict:
        return yaml.safe_load(self.cfg_path.read_text(encoding="utf-8"))

    def load_prof(self) -> dict:
        return yaml.safe_load(self.prof_path.read_text(encoding="utf-8"))

    def save_cfg(self, cfg: dict):
        self.cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")

    def save_prof(self, prof: dict):
        self.prof_path.write_text(yaml.safe_dump(prof, allow_unicode=True, sort_keys=False),
                                  encoding="utf-8")

    def snapshots(self) -> tuple[bytes, bytes]:
        return self.cfg_path.read_bytes(), self.prof_path.read_bytes()

    def remove(self, rid="backend", *extra):
        return self.cli("repo", "remove", "--workspace", self.ws, "--id", rid,
                        "--reason", "测试移除", "--yes", "--confirm-id", rid, *extra)

    def restore(self, rid="backend", path="backend", base="workspace", *extra):
        return self.cli("repo", "restore", "--workspace", self.ws, "--id", rid,
                        "--path", path, "--base", base, "--yes",
                        "--confirm-id", rid, *extra)

    def move(self, rid="backend", path="services/backend", base="workspace", *extra):
        return self.cli("repo", "move", "--workspace", self.ws, "--id", rid,
                        "--path", path, "--base", base, "--yes",
                        "--confirm-id", rid, *extra)

    def check(self, *names):
        return run_script("pks_check.py", "all", "--instance", self.inst,
                          "--only", ",".join(names))

    def validate(self):
        return run_script("validate_instance.py", "--instance", self.inst)

    def create_feature_task(self, repo_id="backend", task_id="BE-01",
                            done=False, slug="f1"):
        r = run_script("feature_workflow.py", "create", "--instance", self.inst,
                       "--title", "生命周期测试功能", "--slug", slug, "--owner", "owner-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        feat_dirs = sorted((self.inst / "work" / "features").glob("FEAT-*-*"))
        fid = "-".join(feat_dirs[-1].name.split("-")[:3])
        r = run_script("feature_workflow.py", "task-add", "--instance", self.inst,
                       "--feature-id", fid, "--task-id", task_id,
                       "--title", "任务", "--workstream", "backend",
                       "--owner", "owner-a", "--scope", "范围", "--repo", repo_id,
                       "--done-when", "任务完成且验证通过")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        if done:
            r = run_script("feature_workflow.py", "task-update", "--instance", self.inst,
                           "--feature-id", fid, "--task-id", task_id,
                           "--status", "done", "--result", "Passed",
                           "--evidence", "python -m unittest: OK")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return fid

    def create_bug(self, feature_id="FEAT-DEMO-001", slug="bug1"):
        r = run_script("bug_workflow.py", "create", "--instance", self.inst,
                       "--title", "生命周期测试缺陷", "--slug", slug,
                       "--symptom", "x", "--reporter", "dev-a",
                       "--confirmed-deviation", "--feature-id", feature_id)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return "BUG-DEMO-001"

    def create_knowledge(self, repo_id="backend"):
        kdir = self.inst / "knowledge" / "domains" / "demo"
        kdir.mkdir(parents=True, exist_ok=True)
        (kdir / "KNOW-DEMO-001-backend.md").write_text(
            "---\n"
            "schema_version: 1\n"
            "id: KNOW-DEMO-001\n"
            "title: 后端构建事实\n"
            "type: reference\n"
            "domain: demo\n"
            "scope:\n"
            f"  repository_ids: [{repo_id}]\n"
            "  component_ids: []\n"
            "  modules: []\n"
            "status: active\n"
            "verification: pending\n"
            "confidence: medium\n"
            "owner: owner-a\n"
            "source:\n"
            "  - kind: source_code\n"
            f"    repository_id: {repo_id}\n"
            "    path: README.md\n"
            "    note: 后端说明\n"
            'created_at: "2026-12-01"\n'
            'updated_at: "2026-12-01"\n'
            "---\n\n正文。\n", encoding="utf-8")
        return "KNOW-DEMO-001"


class TestRepositoryLifecycle(LifecycleBase):
    # A 正常 Remove
    def test_A_remove_marks_retired_and_keeps_source(self):
        head_before = git("rev-parse", "HEAD", cwd=self.backend).stdout.strip()
        r = self.remove("backend")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = self.load_cfg()
        self.assertNotIn("backend", cfg["repositories"])
        self.assertIn("frontend", cfg["repositories"])
        ret = cfg["retired_repositories"]["backend"]
        self.assertEqual(ret["last_path"], "backend")
        self.assertEqual(ret["last_base"], "workspace")
        self.assertEqual(ret["reason"], "测试移除")
        self.assertTrue(ret.get("retired_at"))
        prof = self.load_prof()
        pmap = {x["id"]: x for x in prof["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "retired")
        self.assertEqual(pmap["frontend"]["lifecycle_status"], "active")
        # Remove 不删除源码 / Git / 历史
        self.assertTrue(self.backend.is_dir())
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.backend).stdout.strip(), head_before)
        self.assertEqual(git("status", "--porcelain", cwd=self.backend).stdout.strip(), "")
        self.assertEqual(self.validate().returncode, 0)
        self.assertEqual(self.check("config", "profile").returncode, 0)

    # B 存在未完成 Task 时 Remove -> Blocked，文件不变
    def test_B_remove_blocked_by_unfinished_task(self):
        self.create_feature_task(repo_id="backend", task_id="BE-01", done=False)
        before = self.snapshots()
        r = self.remove("backend")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("未完成 Task", r.stdout)
        self.assertEqual(self.snapshots(), before)

    # C Remove 后历史 Feature / BUG / Task 引用保持合法
    def test_C_historical_references_remain_valid(self):
        self.create_feature_task(repo_id="backend", task_id="BE-01", done=True)
        self.create_bug()
        self.create_knowledge("backend")
        r = self.remove("backend")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(list((self.inst / "work" / "features").glob("FEAT-DEMO-001-*")))
        self.assertTrue(list((self.inst / "work" / "bugs").glob("BUG-DEMO-001-*")))
        self.assertTrue((self.inst / "knowledge" / "domains" / "demo" /
                         "KNOW-DEMO-001-backend.md").exists())
        ck = self.check("config", "profile", "links", "bugs", "features",
                        "tasks", "knowledge", "ids")
        self.assertEqual(ck.returncode, 0, ck.stdout + ck.stderr)
        self.assertIn("历史 Task 引用 Retired Repository 合法", ck.stdout)
        self.assertIn("Knowledge 历史来源引用 Retired Repository 合法", ck.stdout)
        # 未完成工作指向 Retired 时必须 Blocked
        self.create_feature_task(repo_id="backend", task_id="BE-02",
                                 done=False, slug="f2")
        ck2 = self.check("links")
        self.assertNotEqual(ck2.returncode, 0)
        self.assertIn("活动 Task 指向 Retired Repository", ck2.stdout)

    # D Retired 命令不作为当前可执行命令推荐
    def test_D_retired_commands_not_recommended_current(self):
        from pks_paths import available_profile_commands
        self.assertEqual(self.remove("backend").returncode, 0)
        cfg, prof = self.load_cfg(), self.load_prof()
        cmds = available_profile_commands(prof, cfg)
        self.assertTrue(cmds)
        self.assertTrue(all(c["repository_id"] != "backend" for c in cmds))
        self.assertTrue(all(c["repository_id"] == "frontend" for c in cmds))
        ins = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "backend")
        self.assertEqual(ins.returncode, 0, ins.stdout + ins.stderr)
        self.assertIn("历史/不可用", ins.stdout)
        self.assertNotIn("make test (当前可执行)", ins.stdout)

    # E Remove 后 Checker 正确区分 Active / Retired
    def test_E_checker_distinguishes_active_and_retired(self):
        self.create_feature_task(repo_id="backend", task_id="BE-01", done=True)
        self.assertEqual(self.remove("backend").returncode, 0)
        # Retired last_path 不存在也不得 Failed
        hidden = self.tmp / "backend-moved-away"
        self.backend.rename(hidden)
        try:
            ck = self.check("config")
            self.assertEqual(ck.returncode, 0, ck.stdout + ck.stderr)
            self.assertIn("Retired 仓库跳过路径解析：backend", ck.stdout)
            self.assertIn("仓库路径可解析：frontend", ck.stdout)
            self.assertEqual(self.check("profile", "links").returncode, 0)
        finally:
            hidden.rename(self.backend)
        # Active 路径缺失必须 Failed
        self.frontend.rename(self.tmp / "frontend-moved-away")
        try:
            ck2 = self.check("config")
            self.assertNotEqual(ck2.returncode, 0)
            self.assertIn("仓库路径可解析：frontend", ck2.stdout)
        finally:
            (self.tmp / "frontend-moved-away").rename(self.frontend)

    # F Move 到有效 Git Root -> ID 不变，Pending 后核验
    def test_F_move_valid_git_root_keeps_id_and_revalidates(self):
        target = self.ws / "services" / "backend"
        target.parent.mkdir(parents=True)
        head_before = git("rev-parse", "HEAD", cwd=self.backend).stdout.strip()
        shutil.move(str(self.backend), str(target))
        r = self.move("backend", "services/backend", "workspace", "--confirm-same-repo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pending_revalidation", r.stdout)
        self.assertIn("恢复 Active", r.stdout)
        cfg = self.load_cfg()
        self.assertIn("backend", cfg["repositories"])
        self.assertEqual(cfg["repositories"]["backend"]["path"], "services/backend")
        self.assertEqual(cfg["repositories"]["backend"]["status"], "active")
        prof = self.load_prof()
        pmap = {x["id"]: x for x in prof["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "active")
        self.assertEqual(pmap["backend"]["id"], "backend")
        # PKS 未移动目录；源码与 Git 内容完好
        self.assertTrue(target.is_dir())
        self.assertFalse(self.backend.exists())
        self.assertEqual(git("rev-parse", "HEAD", cwd=target).stdout.strip(), head_before)
        self.assertEqual(self.validate().returncode, 0)

    # G Move 到错误 Git Root -> Blocked
    def test_G_move_wrong_git_root_blocked(self):
        not_git = self.ws / "not-a-repo"
        not_git.mkdir()
        before = self.snapshots()
        r = self.cli("repo", "move", "--workspace", self.ws, "--id", "backend",
                     "--path", "not-a-repo", "--base", "workspace",
                     "--yes", "--confirm-id", "backend", "--confirm-same-repo")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.snapshots(), before)
        # 子目录不是 Git Root
        parent_git = make_repo(self.ws / "parent-git", {"a.txt": "x\n"})
        (parent_git / "sub").mkdir()
        r2 = self.cli("repo", "move", "--workspace", self.ws, "--id", "backend",
                      "--path", "parent-git/sub", "--base", "workspace",
                      "--yes", "--confirm-id", "backend", "--confirm-same-repo")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("Git Root", r2.stdout)
        self.assertEqual(self.snapshots(), before)

    # H Move 身份无法确认 -> 要求显式确认，不自动变更
    def test_H_move_unconfirmed_identity_requires_explicit_confirm(self):
        # Remote 不一致（新旧路径同时可访问）：即使显式确认也阻断
        other = make_repo(self.ws / "other-backend", BACKEND_FILES,
                          origin="https://example.com/other/backend.git")
        before2 = self.snapshots()
        r2 = self.cli("repo", "move", "--workspace", self.ws, "--id", "backend",
                      "--path", "other-backend", "--base", "workspace",
                      "--yes", "--confirm-id", "backend", "--confirm-same-repo")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("Remote 不一致", r2.stdout)
        self.assertEqual(self.snapshots(), before2)
        self.assertTrue(other.is_dir())
        # 旧路径不可访问 -> 身份无法自动确认，未显式确认时阻断且不自动变更
        target = self.ws / "services" / "backend"
        target.parent.mkdir(parents=True)
        shutil.move(str(self.backend), str(target))
        before = self.snapshots()
        r = self.cli("repo", "move", "--workspace", self.ws, "--id", "backend",
                     "--path", "services/backend", "--base", "workspace",
                     "--yes", "--confirm-id", "backend")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--confirm-same-repo", r.stdout)
        self.assertEqual(self.snapshots(), before)

    # I Restore 已移除 Repository -> Pending Revalidation
    def test_I_restore_sets_pending_before_b1(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        seen = {}

        def fake_b1(inst):
            seen["cfg"] = self.load_cfg()
            seen["prof"] = self.load_prof()
            return 3

        with mock.patch("pks._run_b1_for_lifecycle", side_effect=fake_b1):
            rc, out, err = self.run_main([
                "repo", "restore", "--workspace", str(self.ws), "--id", "backend",
                "--path", "backend", "--base", "workspace",
                "--yes", "--confirm-id", "backend"])
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(seen["cfg"]["repositories"]["backend"]["status"], "pending_revalidation")
        pmap = {x["id"]: x for x in seen["prof"]["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "pending_revalidation")
        self.assertNotIn("backend", seen["cfg"].get("retired_repositories") or {})
        self.assertIn("保持 pending_revalidation", out)
        # 历史 Profile 事实保留
        self.assertTrue(pmap["backend"].get("structure"))

    # J Restore 后 B1 成功 -> 恢复 Active
    def test_J_restore_then_b1_success_restores_active(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        r = self.restore("backend", "backend", "workspace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = self.load_cfg()
        self.assertEqual(cfg["repositories"]["backend"]["status"], "active")
        self.assertNotIn("backend", cfg.get("retired_repositories") or {})
        prof = self.load_prof()
        pmap = {x["id"]: x for x in prof["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "active")
        self.assertEqual(self.validate().returncode, 0)

    # K Restore 后 B1 失败 -> 保持 Pending，不报告成功
    def test_K_restore_b1_failure_stays_pending(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        with mock.patch("pks._run_b1_for_lifecycle", return_value=3):
            rc, out, err = self.run_main([
                "repo", "restore", "--workspace", str(self.ws), "--id", "backend",
                "--path", "backend", "--base", "workspace",
                "--yes", "--confirm-id", "backend"])
        self.assertEqual(rc, 3, out + err)
        self.assertIn("Restore 未成功", out)
        cfg = self.load_cfg()
        self.assertEqual(cfg["repositories"]["backend"]["status"], "pending_revalidation")
        prof = self.load_prof()
        pmap = {x["id"]: x for x in prof["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "pending_revalidation")
        self.assertTrue((self.inst / "project" / "PROFILE.yaml").exists())
        self.assertTrue(self.backend.is_dir())

    # L Add 与 Retired ID 冲突 -> 阻止复用，引导 Restore
    def test_L_add_retired_id_conflict_blocked_with_restore_guidance(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        before = self.snapshots()
        r = self.cli("init", "--workspace", self.ws, "--reconfigure",
                     "--backend", "https://example.com/team/backend-new.git",
                     "--dry-run", "--yes")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("Retired Registry", r.stdout)
        self.assertIn("repo restore", r.stdout)
        self.assertEqual(self.snapshots(), before)

    # M 最后一个 Repository Remove -> 默认阻止，显式允许空项目后可执行
    def test_M_last_repository_requires_allow_empty_project(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        before = self.snapshots()
        r = self.remove("frontend")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--allow-empty-project", r.stdout)
        self.assertEqual(self.snapshots(), before)
        r2 = self.remove("frontend", "--allow-empty-project")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        cfg = self.load_cfg()
        self.assertEqual(cfg["repositories"], {})
        self.assertIn("frontend", cfg["retired_repositories"])
        self.assertEqual(self.validate().returncode, 0)
        self.assertEqual(self.check("config", "profile").returncode, 0)

    # N Reconcile 只读，不产生写入
    def test_N_reconcile_read_only(self):
        cfg_before, prof_before = self.snapshots()
        r = self.cli("repo", "reconcile", "--workspace", self.ws)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("只读", r.stdout)
        self.assertEqual(self.snapshots(), (cfg_before, prof_before))
        # 制造 Config/Profile 不一致：Reconcile 报告且仍不写入
        cfg = self.load_cfg()
        cfg["repositories"]["backend"]["status"] = "pending_revalidation"
        self.save_cfg(cfg)
        snap = self.snapshots()
        r2 = self.cli("repo", "reconcile", "--workspace", self.ws)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("生命周期不一致", r2.stdout)
        self.assertIn("恢复建议", r2.stdout)
        self.assertEqual(self.snapshots(), snap)
        # Checker 必须发现并 Blocked
        ck = self.check("config")
        self.assertNotEqual(ck.returncode, 0)
        self.assertIn("阻断", ck.stdout)

    # O 旧版 Config / Profile 向后兼容
    def test_O_legacy_config_and_profile_compatible(self):
        cfg = self.load_cfg()
        for entry in cfg["repositories"].values():
            entry.pop("status", None)
        cfg.pop("retired_repositories", None)
        self.save_cfg(cfg)
        prof = self.load_prof()
        for repo in prof["topology"]["repositories"]:
            repo.pop("lifecycle_status", None)
        self.save_prof(prof)
        self.assertEqual(self.validate().returncode, 0)
        ck = self.check("config", "profile")
        self.assertEqual(ck.returncode, 0, ck.stdout + ck.stderr)
        lst = self.cli("repo", "list", "--workspace", self.ws)
        self.assertEqual(lst.returncode, 0, lst.stdout + lst.stderr)
        self.assertIn("status=active", lst.stdout)
        # B1 对旧数据保持兼容且幂等
        before = self.snapshots()
        r = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.load_cfg(), cfg)

    # P 重复执行 Remove / Move / Restore -> 幂等或明确状态错误
    def test_P_repeat_operations_idempotent_or_clear_error(self):
        self.assertEqual(self.remove("backend").returncode, 0)
        snap = self.snapshots()
        r = self.remove("backend")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("已处于 retired", r.stdout)
        self.assertEqual(self.snapshots(), snap)
        # 重复 Move 到相同路径（Active 状态）：幂等无变化
        target = self.ws / "services" / "frontend"
        target.parent.mkdir(parents=True)
        shutil.move(str(self.frontend), str(target))
        r_move = self.move("frontend", "services/frontend", "workspace",
                           "--confirm-same-repo")
        self.assertEqual(r_move.returncode, 0, r_move.stdout + r_move.stderr)
        snap2 = self.snapshots()
        r_move2 = self.move("frontend", "services/frontend", "workspace",
                            "--confirm-same-repo")
        self.assertEqual(r_move2.returncode, 0, r_move2.stdout + r_move2.stderr)
        self.assertIn("未变化", r_move2.stdout)
        self.assertEqual(self.snapshots(), snap2)
        # 重复 Restore：明确状态错误
        self.assertEqual(self.restore("backend").returncode, 0)
        snap3 = self.snapshots()
        r_restore2 = self.restore("backend")
        self.assertNotEqual(r_restore2.returncode, 0)
        self.assertIn("无需 Restore", r_restore2.stdout)
        self.assertEqual(self.snapshots(), snap3)

    # Q Profile 的用户确认数据不被自动覆盖
    def test_Q_user_confirmed_profile_data_preserved(self):
        prof = self.load_prof()
        prof["project"]["purpose"] = {
            "value": "用户确认的项目用途", "status": "user_confirmed", "evidence": []}
        for repo in prof["topology"]["repositories"]:
            if repo["id"] == "backend":
                repo["responsibility"] = {
                    "value": ["后端核心服务"], "status": "user_confirmed", "evidence": []}
        for cmd in prof["commands"]:
            if cmd["repository_id"] == "backend":
                cmd["declaration_status"] = "user_confirmed"
        prof["capabilities"]["backend"]["status"] = "user_confirmed"
        self.save_prof(prof)
        self.assertEqual(self.remove("backend").returncode, 0)
        after_remove = self.load_prof()
        self.assertEqual(after_remove["project"]["purpose"]["value"], "用户确认的项目用途")
        bmap = {x["id"]: x for x in after_remove["topology"]["repositories"]}
        self.assertEqual(bmap["backend"]["responsibility"]["value"], ["后端核心服务"])
        self.assertEqual(bmap["backend"]["responsibility"]["status"], "user_confirmed")
        # 再执行 B1 不覆盖用户确认数据
        r = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after_b1 = self.load_prof()
        self.assertEqual(after_b1["project"]["purpose"]["value"], "用户确认的项目用途")
        self.assertEqual(after_b1["project"]["purpose"]["status"], "user_confirmed")
        bmap2 = {x["id"]: x for x in after_b1["topology"]["repositories"]}
        self.assertEqual(bmap2["backend"]["responsibility"]["value"], ["后端核心服务"])
        self.assertEqual(bmap2["backend"]["responsibility"]["status"], "user_confirmed")
        bcmd = next(c for c in after_b1["commands"]
                    if c["repository_id"] == "backend")
        self.assertEqual(bcmd["declaration_status"], "user_confirmed")
        self.assertEqual(after_b1["capabilities"]["backend"]["status"], "user_confirmed")
        # Restore 并 B1 后仍保留
        self.assertEqual(self.restore("backend").returncode, 0)
        final = self.load_prof()
        self.assertEqual(final["project"]["purpose"]["value"], "用户确认的项目用途")
        self.assertEqual(final["project"]["purpose"]["status"], "user_confirmed")

    # R 写入中途失败 -> 回滚
    def test_R_write_failure_rolls_back(self):
        before = self.snapshots()
        real_replace = os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated write failure on second file")
            return real_replace(src, dst)

        with mock.patch("pks_paths.os.replace", side_effect=flaky):
            rc, out, err = self.run_main([
                "repo", "remove", "--workspace", str(self.ws), "--id", "backend",
                "--reason", "模拟失败", "--yes", "--confirm-id", "backend"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("已回滚", out)
        self.assertEqual(self.snapshots(), before)
        self.assertEqual(self.validate().returncode, 0)
        # 不残留临时文件
        self.assertEqual(list(self.inst.rglob("*.tmp")), [])

    # S 多仓库共享 Technology / Capability 不产生连带删除
    def test_S_shared_capability_survives_remove(self):
        prof = self.load_prof()
        prof["capabilities"]["shared-platform"] = {
            "status": "observed",
            "evidence": [],
            "scope": {"repository_ids": ["backend", "frontend"]},
        }
        self.save_prof(prof)
        self.assertEqual(self.remove("backend").returncode, 0)
        after = self.load_prof()
        self.assertIn("shared-platform", after["capabilities"])
        self.assertEqual(after["capabilities"]["shared-platform"]["scope"]["repository_ids"],
                         ["backend", "frontend"])
        # frontend 的 Technology / Commands 保留
        langs = {(l["name"], l["scope"]["repository_id"])
                 for l in after["technology"]["languages"]}
        self.assertIn(("javascript", "frontend"), langs)
        self.assertTrue(any(c["repository_id"] == "frontend" for c in after["commands"]))
        # 再次 B1 也不连带删除共享事实
        r = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after2 = self.load_prof()
        self.assertIn("shared-platform", after2["capabilities"])
        self.assertTrue(any(c["repository_id"] == "frontend" for c in after2["commands"]))
        self.assertEqual(self.check("profile", "config").returncode, 0)

    # T 不同 Repository 的历史引用相互隔离
    def test_T_references_isolated_between_repositories(self):
        self.create_feature_task(repo_id="backend", task_id="BE-01", done=True, slug="f1")
        self.create_feature_task(repo_id="frontend", task_id="FE-02", done=False, slug="f2")
        # backend 的历史任务不影响 frontend 的未完成任务，反之亦然
        r = self.remove("backend")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = self.snapshots()
        r2 = self.remove("frontend")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("未完成 Task", r2.stdout)
        self.assertEqual(self.snapshots(), before)
        ck = self.check("config", "profile", "links", "tasks")
        self.assertEqual(ck.returncode, 0, ck.stdout + ck.stderr)
        # Inspect 各自只展示对应 Repository 的引用
        ib = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "backend")
        if_ = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "frontend")
        self.assertIn("tasks=1", ib.stdout)
        self.assertIn("tasks=1", if_.stdout)
        self.assertIn("FEAT-DEMO-001", ib.stdout)
        self.assertIn("FEAT-DEMO-002", if_.stdout)


if __name__ == "__main__":
    unittest.main()
