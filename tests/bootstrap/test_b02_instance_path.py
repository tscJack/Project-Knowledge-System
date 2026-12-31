# -*- coding: utf-8 -*-
"""B0 --instance-path 扩展测试（B09 增量增强 v0.2 §4.2）。

覆盖：含糊组合拒绝（非默认 --instance-name / --absolute-paths）、
独立实例路径 E2E（workspace 基准配置 + local-paths + 指针 + .gitignore）、
实例内部仓库阻断、指针指向不一致阻断、旧模式（无 --instance-path）零回归。

运行方式：python -m unittest discover -s tests/bootstrap -v
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
TOOLS = PRODUCT_ROOT / "tools"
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
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

from pks_bootstrap_common import load_yaml  # noqa: E402

PY = sys.executable


def sh(*args, cwd=None, check=False):
    r = subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def run_script(script: str, *args: str):
    return sh(PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args])


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "pom.xml").write_text("<project/>", encoding="utf-8")
    sh("git", "-C", path, "init", "-b", "main")
    sh("git", "-C", path, "add", "-A")
    sh("git", "-C", path, "-c", "user.name=pks-test",
       "-c", "user.email=pks-test@example.com", "commit", "-m", "fixture")
    return path


class B0InstancePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b0ip-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.repo = make_repo(self.tmp / "repo-seed" / "backend")

    def test_combo_with_non_default_instance_name_rejected(self):
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--instance-path", self.tmp / "pks-inst",
                       "--instance-name", "my-pks",
                       "--repo", f"backend={self.repo}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("含糊组合", r.stdout)
        self.assertFalse((self.tmp / "pks-inst").exists())

    def test_combo_with_absolute_paths_rejected(self):
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--instance-path", self.tmp / "pks-inst",
                       "--absolute-paths",
                       "--repo", f"backend={self.repo}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 1)
        self.assertIn("不支持 --absolute-paths", r.stdout)

    def test_external_instance_workspace_base_config(self):
        inst = self.tmp / "pks-inst-外部"
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--instance-path", inst,
                       "--repo", f"backend={self.repo}", "--git", "--entry", "AGENTS.md")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = load_yaml(inst / ".pks" / "config.yaml")
        self.assertEqual(cfg["workspace"]["root"], "@workspace")
        self.assertEqual(cfg["repositories"]["backend"]["base"], "workspace")
        import os
        self.assertEqual(cfg["repositories"]["backend"]["path"],
                         os.path.relpath(self.repo, self.workspace).replace("\\", "/"))
        lp = load_yaml(inst / ".pks" / "local-paths.yaml")
        self.assertEqual(Path(lp["workspace_root"]).resolve(), self.workspace.resolve())
        self.assertEqual(Path(lp["product_root"]).resolve(), PRODUCT_ROOT.resolve())
        installed_core = (inst / "agent-system" / "CORE-RULES.md").read_text(encoding="utf-8")
        self.assertIn("Product Runtime 定位与调用", installed_core)
        # 本机运行时路径不进入实例 Git
        st = sh("git", "-C", inst, "status", "--porcelain").stdout
        self.assertNotIn("local-paths", st)
        gi = (inst / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("local-paths.yaml", gi)
        # Workspace 指针
        ptr = load_yaml(self.workspace / ".pks-workspace.yaml")
        self.assertEqual(Path(ptr["pks_instance_path"]).resolve(), inst.resolve())
        # Agent 入口引用指针，不含硬编码 project-pks/
        entry = (self.workspace / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(".pks-workspace.yaml", entry)
        self.assertNotIn("project-pks/", entry)
        # B1 经 resolver 解析 workspace 基准路径
        r1 = run_script("b1_profile.py", "--instance", inst,
                        "--project-id", "ip-test")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        prof = (inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("value: single-repo", prof)

    def test_repo_inside_instance_blocked(self):
        inst = self.tmp / "pks-inst"
        inst.mkdir()
        inner = inst / "inner-repo"
        make_repo(inner)
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--instance-path", inst,
                       "--repo", f"backend={inner}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 4)
        # 实例目录非空 / 仓库位于实例内部，任一边界规则生效即阻断（fail-closed）
        self.assertTrue("实例内部" in r.stdout or "非空且不是 PKS 实例" in r.stdout,
                        r.stdout)

    def test_pointer_mismatch_blocked(self):
        inst = self.tmp / "pks-inst"
        other = self.tmp / "other-inst"
        other_posix = str(other).replace("\\", "/")
        (self.workspace / ".pks-workspace.yaml").write_text(
            "schema_version: 1\nworkspace_root: .\n"
            f'pks_instance_path: "{other_posix}"\n'
            "agent_entry_status: pending\ncreated_at: \"2026-12-18\"\n",
            encoding="utf-8")
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--instance-path", inst,
                       "--repo", f"backend={self.repo}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 4)
        self.assertIn("不同实例", r.stdout)

    def test_legacy_mode_unchanged(self):
        """无 --instance-path 的旧调用：配置仍为实例根基准、无 base 字段。"""
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={self.repo}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        inst = self.workspace / "project-pks"
        cfg = load_yaml(inst / ".pks" / "config.yaml")
        self.assertNotIn("base", cfg["repositories"]["backend"])
        self.assertNotEqual(cfg["workspace"]["root"], "@workspace")
        self.assertFalse((self.workspace / ".pks-workspace.yaml").exists())


if __name__ == "__main__":
    unittest.main()
