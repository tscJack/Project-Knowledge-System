# -*- coding: utf-8 -*-
"""PKS-REPOSITORY-LIFECYCLE-BOUNDARY-VALIDATION-001 验证测试（B / C / D）。

全部使用独立临时 Workspace / Instance / Git Fixture；
不触碰任何真实项目或正式实例。

运行方式：
  python -m unittest discover -s tests/repository -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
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
        "dependencies": {"vue": "^3.4.0"},
        "scripts": {"build": "vite build"},
    }),
    "README.md": "# 前端页面\n\n提供前端界面。\n",
}


def run_script(script: str, *args):
    return subprocess.run(
        [PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)


def git(*args: str, cwd: Path | None = None):
    r = subprocess.run(["git", *(["-C", str(cwd)] if cwd else []), *args],
                       capture_output=True, text=True, shell=False)
    assert r.returncode == 0, f"git {args}: {r.stderr}"
    return r


def rmtree_force(path: Path):
    def onerr(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:  # noqa: BLE001
            pass
    shutil.rmtree(path, onerror=onerr)


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    git("init", "-b", "main", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fixture", cwd=path)
    return path


def edit_frontmatter(path: Path, updater):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    assert m, f"no frontmatter: {path}"
    fm = yaml.safe_load(m.group(1))
    updater(fm)
    path.write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)
                    + "---\n" + text[m.end():], encoding="utf-8")


class BoundaryBase(unittest.TestCase):
    REPOS = ("backend", "frontend")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-boundary-"))
        self.addCleanup(rmtree_force, self.tmp)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.inst = self.tmp / "pks-inst"
        self.cfg_path = self.inst / ".pks" / "config.yaml"
        self.prof_path = self.inst / "project" / "PROFILE.yaml"
        self.repos = {}
        repo_specs = []
        for rid in self.REPOS:
            files = BACKEND_FILES if rid.startswith("backend") else FRONTEND_FILES
            p = make_repo(self.ws / rid, files)
            self.repos[rid] = p
            repo_specs += ["--repo", f"{rid}={p}"]
        r = run_script("b0_install.py", "--workspace", self.ws,
                       "--instance-path", self.inst, *repo_specs,
                       "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("b1_profile.py", "--instance", self.inst, "--project-id", "demo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def cli(self, *args):
        return subprocess.run(
            [PY, str(PRODUCT / "pks.py"), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False, input="")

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
                        "--reason", "边界验证", "--yes", "--confirm-id", rid, *extra)

    def restore(self, rid="backend", path="backend-v2", base="workspace", *extra):
        return self.cli("repo", "restore", "--workspace", self.ws, "--id", rid,
                        "--path", path, "--base", base, "--yes",
                        "--confirm-id", rid, *extra)

    def set_lifecycle(self, rid: str, status: str):
        cfg = self.load_cfg()
        if status == "retired":
            entry = cfg["repositories"].pop(rid)
            cfg.setdefault("retired_repositories", {})[rid] = {
                "kind": "source", "last_path": entry["path"],
                "last_base": entry.get("base", "workspace"),
                "retired_at": "2026-12-25", "reason": "test",
            }
        else:
            cfg["repositories"][rid]["status"] = status
        self.save_cfg(cfg)
        prof = self.load_prof()
        for r in prof["topology"]["repositories"]:
            if r["id"] == rid:
                r["lifecycle_status"] = status
        self.save_prof(prof)

    def create_feature(self, slug: str, repo_task: str | None = None) -> str:
        r = run_script("feature_workflow.py", "create", "--instance", self.inst,
                       "--title", "边界验证功能", "--slug", slug, "--owner", "owner-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fdir = sorted((self.inst / "work" / "features").glob("FEAT-*-*"))[-1]
        fid = "-".join(fdir.name.split("-")[:3])
        if repo_task:
            r = run_script("feature_workflow.py", "task-add", "--instance", self.inst,
                           "--feature-id", fid, "--task-id", "BE-01",
                           "--title", "任务", "--workstream", "backend",
                           "--owner", "owner-a", "--scope", "范围", "--repo", repo_task,
                           "--done-when", "完成")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return fid

    def create_bug(self, slug: str, feature_id: str = "N/A") -> str:
        r = run_script("bug_workflow.py", "create", "--instance", self.inst,
                       "--title", "边界验证缺陷", "--slug", slug,
                       "--symptom", "x", "--reporter", "dev-a",
                       "--confirmed-deviation", "--feature-id", feature_id)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return "-".join(sorted((self.inst / "work" / "bugs").glob("BUG-*-*"))[-1]
                         .name.split("-")[:3])


class TestTaskB_ProfileConsumers(BoundaryBase):
    """Task B：Commands / Capabilities / Components 生命周期过滤消费者审计。"""

    def test_B_active_pending_retired_consumers(self):
        from pks_paths import (available_profile_capabilities,
                               available_profile_commands)
        from tools.routing.route_task import route
        prof = self.load_prof()
        prof["topology"]["components"] = [
            {"id": "backend-api", "type": "service",
             "repository_id": "backend", "path": "."},
            {"id": "frontend-web", "type": "web-app",
             "repository_id": "frontend", "path": "."},
        ]
        self.save_prof(prof)
        # Active：全部可用
        cfg, prof = self.load_cfg(), self.load_prof()
        self.assertEqual({c["repository_id"] for c in available_profile_commands(prof, cfg)},
                         {"backend", "frontend"})
        self.assertEqual(set(available_profile_capabilities(prof, cfg)),
                         {"backend", "frontend"})
        r_active = route("整体分析当前项目", instance=self.inst)
        self.assertEqual(r_active["scope"]["repository_ids"], ["backend", "frontend"])
        self.assertEqual(sorted(r_active["scope"]["component_ids"]),
                         ["backend-api", "frontend-web"])
        self.assertIsNone(r_active["role"]["primary"])
        self.assertEqual(r_active["role"]["confidence"], "low")
        self.assertEqual(r_active["role"]["source"], "fallback")
        # Pending frontend：不进入当前命令/能力/组件
        self.set_lifecycle("frontend", "pending_revalidation")
        cfg, prof = self.load_cfg(), self.load_prof()
        self.assertEqual({c["repository_id"] for c in available_profile_commands(prof, cfg)},
                         {"backend"})
        self.assertEqual(set(available_profile_capabilities(prof, cfg)), {"backend"})
        r_pending = route("整体分析当前项目", instance=self.inst)
        self.assertEqual(r_pending["scope"]["repository_ids"], ["backend"])
        self.assertEqual(r_pending["scope"]["component_ids"], ["backend-api"])
        self.assertEqual(r_pending["role"]["primary"], "backend")
        ins_pending = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "frontend")
        self.assertIn("历史/不可作为当前可用 Component", ins_pending.stdout)
        self.assertIn("历史/不可用", ins_pending.stdout)
        # B2 消费者：Pending 目标路径不可作为当前开发目标
        b2_pending = run_script("b2_first_task.py", "--instance", self.inst,
                                "--request", "整体分析当前项目",
                                "--target-path", "frontend=README.md")
        self.assertIn("NOT_FOUND（Repository 状态为 pending_revalidation", b2_pending.stdout)
        # Retired backend：历史展示保留但当前不可用
        self.set_lifecycle("frontend", "active")
        r = self.remove("backend")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg, prof = self.load_cfg(), self.load_prof()
        self.assertEqual({c["repository_id"] for c in available_profile_commands(prof, cfg)},
                         {"frontend"})
        self.assertEqual(set(available_profile_capabilities(prof, cfg)), {"frontend"})
        r_retired = route("整体分析当前项目", instance=self.inst)
        self.assertEqual(r_retired["scope"]["repository_ids"], ["frontend"])
        self.assertEqual(r_retired["scope"]["component_ids"], ["frontend-web"])
        self.assertEqual(r_retired["role"]["primary"], "frontend")
        # 历史展示仍保留 Retired 命令与能力，并清楚标记
        self.assertTrue(any(c["repository_id"] == "backend" for c in prof["commands"]))
        self.assertIn("backend", prof["capabilities"])
        ins_retired = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "backend")
        self.assertIn("历史/不可用", ins_retired.stdout)
        self.assertNotIn("make test (当前可执行)", ins_retired.stdout)
        # B1 摘要不把 Retired 能力列为当前项目能力
        b1 = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(b1.returncode, 0, b1.stdout + b1.stderr)
        self.assertNotIn("项目能力：后端开发", b1.stdout)
        self.assertIn("项目能力：前端开发", b1.stdout)
        # B2 消费者：Retired 目标路径不可用
        b2_retired = run_script("b2_first_task.py", "--instance", self.inst,
                                "--request", "整体分析当前项目",
                                "--target-path", "backend=README.md")
        self.assertIn("NOT_FOUND（Repository 状态为 retired", b2_retired.stdout)

    def test_B_shared_capability_keeps_active_scope(self):
        from pks_paths import available_profile_capabilities
        prof = self.load_prof()
        prof["capabilities"]["shared-platform"] = {
            "status": "observed", "evidence": [],
            "scope": {"repository_ids": ["backend", "frontend"]},
        }
        self.save_prof(prof)
        self.assertEqual(self.remove("backend").returncode, 0)
        cfg, prof = self.load_cfg(), self.load_prof()
        self.assertIn("shared-platform", available_profile_capabilities(prof, cfg))
        self.assertEqual(prof["capabilities"]["shared-platform"]["scope"]["repository_ids"],
                         ["backend", "frontend"])


class TestTaskC_RestoreStaleFacts(BoundaryBase):
    """Task C：Restore + B1 后陈旧 Commands / Capabilities 不再进入当前可用。"""

    def test_C1_stale_command_and_reexpose(self):
        from pks_paths import available_profile_commands
        before = {c["command"] for c in available_profile_commands(
            self.load_prof(), self.load_cfg())}
        self.assertIn("make test", before)
        self.assertIn("make build", before)
        self.assertEqual(self.remove("backend").returncode, 0)
        v2 = make_repo(self.ws / "backend-v2", {"README.md": "# docs only\n"})
        r = self.restore("backend", "backend-v2", "workspace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof, cfg = self.load_prof(), self.load_cfg()
        old_cmds = [c for c in prof["commands"] if c["repository_id"] == "backend"]
        self.assertTrue(old_cmds, "历史命令记录不应被删除")
        self.assertTrue(all(c.get("revalidation_status") == "stale" for c in old_cmds))
        avail = available_profile_commands(prof, cfg)
        self.assertFalse(any(c["repository_id"] == "backend" for c in avail),
                         "陈旧命令仍被当作当前可执行命令")
        ins = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "backend")
        self.assertIn("历史/已失效", ins.stdout)
        self.assertNotIn("make test (当前可执行)", ins.stdout)
        # 重复 B1 幂等，stale 标记稳定
        snap = self.snapshots()
        r_b1 = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r_b1.returncode, 0, r_b1.stdout + r_b1.stderr)
        self.assertEqual(self.load_prof(), yaml.safe_load(snap[1].decode("utf-8")))
        # 代码重新出现同来源命令入口 → 原记录恢复为当前有效并清除 stale
        (v2 / "Makefile").write_text("test:\n\techo v2\n", encoding="utf-8")
        git("add", "-A", cwd=v2)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "v2", cwd=v2)
        r_b1b = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r_b1b.returncode, 0, r_b1b.stdout + r_b1b.stderr)
        prof2, cfg2 = self.load_prof(), self.load_cfg()
        avail2 = available_profile_commands(prof2, cfg2)
        backend_cmds = [c for c in avail2 if c["repository_id"] == "backend"]
        self.assertEqual([c["command"] for c in backend_cmds], ["make test"])
        self.assertTrue(all(c.get("revalidation_status") != "stale" for c in backend_cmds))
        # build 命令仍未被观察到 → 保持 stale 且不进入当前可用
        build_cmd = next(c for c in prof2["commands"]
                         if c["repository_id"] == "backend" and c["purpose"] == "build")
        self.assertEqual(build_cmd.get("revalidation_status"), "stale")

    def test_C2_stale_capability_not_selected(self):
        from pks_paths import available_profile_capabilities
        from tools.routing.route_task import route
        self.assertIn("backend", available_profile_capabilities(
            self.load_prof(), self.load_cfg()))
        r_active = route("整体分析当前项目", instance=self.inst)
        self.assertIsNone(r_active["role"]["primary"])
        self.assertEqual(r_active["role"]["confidence"], "low")
        self.assertEqual(r_active["role"]["source"], "fallback")  # 双能力时保持未决
        # 单仓库隔离验证 backend capability 失效后不再驱动角色选择
        self.assertEqual(self.remove("backend").returncode, 0)
        make_repo(self.ws / "backend-v2", {"README.md": "# docs only\n"})
        r = self.restore("backend", "backend-v2", "workspace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof, cfg = self.load_prof(), self.load_cfg()
        self.assertIn("backend", prof["capabilities"], "历史 Capability 记录不应被删除")
        self.assertIn("backend", prof["capabilities"]["backend"].get("stale_repository_ids", []))
        self.assertNotIn("backend", available_profile_capabilities(prof, cfg))
        ins = self.cli("repo", "inspect", "--workspace", self.ws, "--id", "backend")
        self.assertIn("backend[历史/已失效", ins.stdout)
        # 移除 frontend 后，无任何可用能力驱动 backend 角色
        self.assertEqual(self.remove("frontend").returncode, 0)
        r_after = route("整体分析当前项目", instance=self.inst)
        self.assertNotEqual(r_after["role"]["primary"], "backend")

    def test_C3_shared_capability_restore_isolation(self):
        from pks_paths import available_profile_capabilities
        # 两个 backend 仓库共享 B1 生成的 backend capability
        b2 = make_repo(self.ws / "backend-b", BACKEND_FILES)
        cfg = self.load_cfg()
        cfg["repositories"]["backend-b"] = {"path": "backend-b", "kind": "source",
                                            "base": "workspace"}
        self.save_cfg(cfg)
        r = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof, cfg = self.load_prof(), self.load_cfg()
        cap = prof["capabilities"]["backend"]
        self.assertEqual(sorted(cap["scope"]["repository_ids"]), ["backend", "backend-b"])
        # 移除 backend-b：共享能力通过 backend 的 Active Scope 保留
        self.assertEqual(self.remove("backend-b").returncode, 0)
        r = run_script("b1_profile.py", "--instance", self.inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof, cfg = self.load_prof(), self.load_cfg()
        self.assertIn("backend", available_profile_capabilities(prof, cfg))
        # Restore backend-b 为不再具备 backend 能力的新版本：只 stale 该 Scope
        make_repo(self.ws / "backend-b-v2", {"README.md": "# docs only\n"})
        r = self.restore("backend-b", "backend-b-v2", "workspace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof, cfg = self.load_prof(), self.load_cfg()
        cap = prof["capabilities"]["backend"]
        self.assertEqual(sorted(cap["scope"]["repository_ids"]), ["backend", "backend-b"])
        self.assertIn("backend-b", cap.get("stale_repository_ids", []))
        self.assertIn("backend", available_profile_capabilities(prof, cfg))
        # 移除仍具备能力的 backend 后，仅剩 stale Scope → 能力不再当前可用
        self.assertEqual(self.remove("backend").returncode, 0)
        prof, cfg = self.load_prof(), self.load_cfg()
        self.assertNotIn("backend", available_profile_capabilities(prof, cfg))
        self.assertIn("backend", prof["capabilities"])


class TestTaskD_UnclassifiedWork(BoundaryBase):
    """Task D：Remove 对未明确归属的活动 Feature / BUG 的展示与确认保护。"""

    def _make_mixed_records(self):
        f1 = self.create_feature("f1")
        f2 = self.create_feature("f2")
        f3 = self.create_feature("f3")  # 历史
        fdir3 = next((self.inst / "work" / "features").glob(f"{f3}-*"))
        edit_frontmatter(fdir3 / "FEATURE.md", lambda fm: fm.update(
            {"lifecycle_status": "archived", "status": "archived"}))
        b1 = self.create_bug("b1")
        b2 = self.create_bug("b2")
        b3 = self.create_bug("b3")      # 历史
        bug3 = next((self.inst / "work" / "bugs").glob(f"{b3}-*"))
        edit_frontmatter(bug3, lambda fm: fm.update({"status": "wont_fix"}))
        return f1, f2, f3, b1, b2, b3

    def test_D_dry_run_shows_all_and_blocks_without_confirmation(self):
        f1, f2, f3, b1, b2, b3 = self._make_mixed_records()
        before = self.snapshots()
        r = self.cli("repo", "remove", "--workspace", self.ws, "--id", "backend",
                     "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for ident in (f1, f2, b1, b2):
            self.assertIn(ident, r.stdout, f"dry-run 未展示未归属活动记录 {ident}")
        self.assertIn("未归属活动记录  : 4 条", r.stdout)
        self.assertIn("归属未确定", r.stdout)
        self.assertIn("不会自动修改或迁移", r.stdout)
        self.assertIn("未归属历史记录  : Feature 1 / BUG 1", r.stdout)
        self.assertIn("--confirm-unclassified-work", r.stdout)
        self.assertEqual(self.snapshots(), before, "dry-run 修改了文件")
        # 未确认（非交互）→ Blocked，文件不变
        r2 = self.remove("backend")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("未归属活动", r2.stdout)
        self.assertIn("--confirm-unclassified-work", r2.stdout)
        self.assertEqual(self.snapshots(), before)
        # 记录文件内容不被修改
        self.assertTrue(list((self.inst / "work" / "features").glob(f"{f1}-*")))
        self.assertTrue(list((self.inst / "work" / "bugs").glob(f"{b1}-*")))

    def test_D_confirm_allows_remove_without_touching_records(self):
        f1, f2, f3, b1, b2, b3 = self._make_mixed_records()
        feature_files = {p: p.read_bytes() for p in (self.inst / "work" / "features").rglob("*")
                         if p.is_file()}
        bug_files = {p: p.read_bytes() for p in (self.inst / "work" / "bugs").glob("*")
                     if p.is_file()}
        r = self.remove("backend", "--confirm-unclassified-work")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg, prof = self.load_cfg(), self.load_prof()
        self.assertNotIn("backend", cfg["repositories"])
        self.assertIn("backend", cfg["retired_repositories"])
        pmap = {x["id"]: x for x in prof["topology"]["repositories"]}
        self.assertEqual(pmap["backend"]["lifecycle_status"], "retired")
        for p, data in feature_files.items():
            self.assertEqual(p.read_bytes(), data, f"Remove 修改了 Feature 文件：{p}")
        for p, data in bug_files.items():
            self.assertEqual(p.read_bytes(), data, f"Remove 修改了 BUG 文件：{p}")

    def test_D_only_historical_unclassified_does_not_block(self):
        f = self.create_feature("hist")
        fdir = next((self.inst / "work" / "features").glob(f"{f}-*"))
        edit_frontmatter(fdir / "FEATURE.md", lambda fm: fm.update(
            {"lifecycle_status": "archived", "status": "archived"}))
        b = self.create_bug("hist")
        bug = next((self.inst / "work" / "bugs").glob(f"{b}-*"))
        edit_frontmatter(bug, lambda fm: fm.update({"status": "wont_fix"}))
        r = self.remove("backend")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("未归属历史记录  : Feature 1 / BUG 1", r.stdout)

    def test_D_classified_records_are_not_unclassified(self):
        fid = self.create_feature("classified", repo_task="backend")
        self.create_bug("linked", feature_id=fid)
        r = self.cli("repo", "remove", "--workspace", self.ws, "--id", "backend",
                     "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("未归属活动记录  : 0 条", r.stdout)

    def test_D_interactive_cancel_keeps_files(self):
        self._make_mixed_records()
        before = self.snapshots()
        import pks
        import contextlib
        import io
        buf = io.StringIO()
        with mock.patch.object(pks, "stdin_is_tty", return_value=True), \
                mock.patch.object(pks, "ask_confirm", return_value=False):
            with contextlib.redirect_stdout(buf):
                rc = pks.main([
                    "repo", "remove", "--workspace", str(self.ws), "--id", "backend",
                    "--reason", "test", "--yes", "--confirm-id", "backend"])
        self.assertEqual(rc, 2, buf.getvalue())
        self.assertEqual(self.snapshots(), before)


if __name__ == "__main__":
    unittest.main()
