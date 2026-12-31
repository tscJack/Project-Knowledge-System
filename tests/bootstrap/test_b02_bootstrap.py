# -*- coding: utf-8 -*-
"""B02 验收测试：Instance Config / Profile / Bootstrap B0-B1。

覆盖 B02 验收矩阵：
- 单仓库 / 多仓库 / Monorepo / 空项目 / Profile 不完整场景；
- 相对路径、绝对路径、路径不存在、PKS 与 Source 嵌套冲突；
- 用户拒绝 Git 初始化、用户不确认入口、已有 AGENTS.md；
- B1 有限读取、unknown 保留、Schema 通过；
- 重复执行不重复创建/覆盖文件；
- 源码 Git 工作区在前后对照中无 PKS 写入或非授权改动。

运行方式（零第三方测试框架依赖，仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/bootstrap -v
"""
from __future__ import annotations

import hashlib
import json
import os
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

from pks_bootstrap_common import derive_overall_status  # noqa: E402

PY = sys.executable
GIT_IDENTITY = ["-c", "user.name=pks-test", "-c", "user.email=pks-test@example.com"]
POM_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>demo-backend</artifactId>
  <version>0.0.1-SNAPSHOT</version>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>2.3.4.RELEASE</version>
  </parent>
  <properties>
    <java.version>8</java.version>
  </properties>
  <distributionManagement>
    <repository><id>internal</id><url>https://maven.example.internal</url></repository>
  </distributionManagement>
  <!-- password=PlaceholderOnlyNotRealSecret -->
</project>
"""


def sh(*args, cwd=None, check=False):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"command failed: {args}\n{r.stdout}\n{r.stderr}")
    return r


def run_script(script: str, *args: str):
    return sh(PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args])


def make_repo(path: Path, files: dict[str, str], commit: bool = True) -> Path:
    """构造合成 Source Repository（git init + 提交，便于 dirty 对照）。"""
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    if commit:
        sh("git", "-C", str(path), "init", "-b", "main")
        sh("git", "-C", str(path), *GIT_IDENTITY, "add", "-A")
        r = sh("git", "-C", str(path), *GIT_IDENTITY, "commit", "-m", "fixture")
        if r.returncode != 0:
            # 环境无 Git 身份时的兜底；不影响后续只读探测
            pass
    return path


def snapshot(root: Path) -> dict[str, str]:
    out = {}
    for f in sorted(root.rglob("*")):
        if f.is_file() and ".git" not in f.parts:
            out[f.relative_to(root).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


class B02TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b02-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()

    def make_backend_repo(self, name="backend-service", with_secrets=True):
        files = {
            "README.md": "# demo-backend\n\n用于演示的后端服务，提供 REST API。\n",
            "pom.xml": POM_TEMPLATE,
            ".github/workflows/ci.yml": "name: ci\njobs:\n  build:\n    steps:\n      - run: mvn -B test\n",
            "src/main/java/com/example/App.java": "public class App {}\n",
            "src/main/java/com/example/deep/Deep.java": "// DEEPMARKER123 internal-only\n",
        }
        if with_secrets:
            files[".env"] = "DB_PASSWORD=SUPERSECRET123\n"
        return make_repo(self.workspace / name, files)


class TestB0Install(B02TestBase):
    def test_single_repo_completed(self):
        repo = self.make_backend_repo()
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={repo}", "--git", "--entry", "AGENTS.md")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        inst = self.workspace / "project-pks"
        self.assertTrue((inst / ".pks" / "config.yaml").exists())
        self.assertTrue((inst / "agent-system" / "CORE-RULES.md").exists())
        self.assertTrue((inst / "roles" / "backend.md").exists())
        state_file = inst / ".pks" / "bootstrap-state.yaml"
        self.assertIn("overall_status: in_progress", state_file.read_text(encoding="utf-8"))
        self.assertIn("current_stage: B1", state_file.read_text(encoding="utf-8"))
        # Git Root == 实例根
        gt = sh("git", "-C", str(inst), "rev-parse", "--show-toplevel").stdout.strip()
        self.assertEqual(Path(gt).resolve(), inst.resolve())
        # 薄入口已创建（用户同意）且不含 Core 正文
        # B09 增量增强 v0.2：入口引用 Workspace 指针，不再硬编码 project-pks/
        entry = (self.workspace / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(".pks-workspace.yaml", entry)
        self.assertNotIn("单一事实来源", entry)
        # 仓库路径为相对路径
        cfg = (inst / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("path: ../backend-service", cfg)

    def test_multi_repo(self):
        b = self.make_backend_repo("backend-service")
        f = make_repo(self.workspace / "frontend-web", {
            "package.json": json.dumps({
                "name": "fe", "dependencies": {"vue": "^3.4.0"},
                "devDependencies": {"typescript": "^5.0.0"},
                "scripts": {"build": "vite build", "test": "vitest run"},
            })
        })
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={b}", "--repo", f"frontend={f}",
                       "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r1 = run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        prof = (self.workspace / "project-pks" / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("value: multi-repo", prof)
        self.assertIn("name: vue", prof)
        self.assertIn("command: npm run test", prof)
        self.assertIn("backend", prof)
        self.assertIn("frontend", prof)

    def test_monorepo_declared_subprojects_only(self):
        repo = make_repo(self.workspace / "mono-repo", {
            "package.json": json.dumps({
                "name": "mono", "workspaces": ["packages/*"],
                "scripts": {"test": "npm test --workspaces"},
            }),
            "packages/app-a/package.json": json.dumps({
                "name": "app-a", "dependencies": {"vue": "^3.4.0"},
            }),
            "packages/app-a/src/index.ts": "export const DEEPMARKER123 = 1;\n",
        })
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"mono={repo}", "--git", "--entry", "none")
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof = (self.workspace / "project-pks" / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("value: monorepo", prof)
        self.assertIn("structure: monorepo", prof)
        self.assertIn("name: vue", prof)
        self.assertNotIn("DEEPMARKER123", prof)  # 未打开子项目源码

    def test_empty_project_defer_repos(self):
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--defer-repos", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        inst = self.workspace / "project-pks"
        self.assertEqual(sh("git", "-C", str(inst), "rev-parse", "--show-toplevel").returncode, 0)
        r1 = run_script("b1_profile.py", "--instance", inst, "--empty-project")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        state = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", state)
        prof = (inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("status: unknown", prof)

    def test_profile_incomplete_unknowns(self):
        repo = make_repo(self.workspace / "mystery", {"notes.txt": "没有 README 和构建文件\n"})
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"mystery={repo}", "--git", "--entry", "none")
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof = (self.workspace / "project-pks" / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("UNKNOWN-001", prof)
        self.assertIn("blocks_first_task: false", prof)
        state = (self.workspace / "project-pks" / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", state)

    def test_nesting_conflict_blocked(self):
        repo = self.make_backend_repo("source-repo")
        r = run_script("b0_install.py", "--workspace", repo,
                       "--instance-name", "project-pks", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 4)  # EXIT_BLOCKED
        # 必须在写入模板前阻断；不能只检查 .pks 不存在（旧实现可能已复制其他模板文件）。
        self.assertFalse((repo / "project-pks").exists())

    def test_git_declined_paused_then_resume(self):
        repo = self.make_backend_repo()
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={repo}", "--no-git", "--entry", "none")
        self.assertEqual(r.returncode, 3)  # EXIT_PAUSED
        inst = self.workspace / "project-pks"
        state = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("status: paused", state)
        self.assertNotIn("overall_status: completed", state)
        # B1 拒绝在 B0 未完成时执行（config 未建 → 阻断）
        r1 = run_script("b1_profile.py", "--instance", inst)
        self.assertEqual(r1.returncode, 4)
        # 断点恢复：用户同意 Git 后重跑
        r2 = run_script("b0_install.py", "--workspace", self.workspace,
                        "--repo", f"backend={repo}", "--git", "--entry", "none")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        state = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("status: completed", state)
        self.assertEqual(sh("git", "-C", str(inst), "rev-parse", "--show-toplevel").returncode, 0)

    def test_entry_exists_merge_suggestion_no_overwrite(self):
        repo = self.make_backend_repo()
        entry = self.workspace / "AGENTS.md"
        entry.write_text("# 我的工作区说明（用户内容）\n自定义规则……\n", encoding="utf-8")
        before = entry.read_bytes()
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={repo}", "--git", "--entry", "AGENTS.md")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(entry.read_bytes(), before)  # 字节级未覆盖
        self.assertIn("未做任何修改", r.stdout)
        # B09 增量增强 v0.2：入口建议不再硬编码 project-pks/，改为指向 Workspace 指针
        self.assertIn(".pks-workspace.yaml", r.stdout)

    def test_entry_declined(self):
        repo = self.make_backend_repo()
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"backend={repo}", "--git", "--entry", "none")
        self.assertFalse((self.workspace / "AGENTS.md").exists())
        self.assertFalse((self.workspace / "CLAUDE.md").exists())

    def test_repo_path_not_exist(self):
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", "backend=/nonexistent/path/xyz", "--git", "--entry", "none")
        # 无有效仓库且未选择稍后关联 → blocked
        # （单独再测：一个有效 + 一个不存在 → completed + pending）
        cfg = self.workspace / "project-pks" / ".pks" / "config.yaml"
        self.assertFalse(cfg.exists())

    def test_repo_one_valid_one_missing(self):
        repo = self.make_backend_repo()
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={repo}", "--repo", "ghost=/nonexistent/xyz",
                       "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = (self.workspace / "project-pks" / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("ghost=", state)  # pending_items 记录，不生成虚假仓库记录
        cfg = (self.workspace / "project-pks" / ".pks" / "config.yaml").read_text(encoding="utf-8")
        self.assertNotIn("ghost", cfg)

    def test_absolute_paths_opt_in(self):
        repo = self.make_backend_repo()
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"backend={repo}", "--git", "--entry", "none",
                   "--absolute-paths")
        import yaml
        cfg = yaml.safe_load((self.workspace / "project-pks" / ".pks" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(Path(cfg["repositories"]["backend"]["path"]).resolve(), repo.resolve())

    def test_idempotent_b0_rerun(self):
        repo = self.make_backend_repo()
        r1 = run_script("b0_install.py", "--workspace", self.workspace,
                        "--repo", f"backend={repo}", "--git", "--entry", "AGENTS.md")
        self.assertEqual(r1.returncode, 0)
        inst = self.workspace / "project-pks"
        before = snapshot(inst)
        r2 = run_script("b0_install.py", "--workspace", self.workspace,
                        "--repo", f"backend={repo}", "--git", "--entry", "AGENTS.md")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(snapshot(inst), before)  # 无重复创建/覆盖
        self.assertIn("验证模式", r2.stdout)

    def test_source_repo_untouched(self):
        repo = self.make_backend_repo()
        before = snapshot(repo)
        dirty_before = sh("git", "-C", str(repo), "status", "--porcelain").stdout
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"backend={repo}", "--git", "--entry", "AGENTS.md")
        run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        self.assertEqual(snapshot(repo), before)
        self.assertEqual(sh("git", "-C", str(repo), "status", "--porcelain").stdout, dirty_before)


class TestB1Profile(B02TestBase):
    def setUp(self):
        super().setUp()
        self.repo = self.make_backend_repo()
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"backend={self.repo}", "--git", "--entry", "none")

    def test_b1_ready_and_schema(self):
        inst = self.workspace / "project-pks"
        r = run_script("b1_profile.py", "--instance", inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = (inst / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", state)
        self.assertIn("current_stage: null", state)
        self.assertIn("status: completed", state)
        r2 = run_script("validate_instance.py", "--instance", inst)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_no_secrets_and_limited_read(self):
        inst = self.workspace / "project-pks"
        r = run_script("b1_profile.py", "--instance", inst)
        all_out = r.stdout + r.stderr + (inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertNotIn("SUPERSECRET123", all_out)      # .env 值未读取
        self.assertNotIn("DEEPMARKER123", all_out)       # 深层源码未读取
        self.assertIn("存在敏感配置引用", all_out)        # pom.xml 敏感键只记录存在
        self.assertIn("（值未记录）", all_out)
        self.assertIn(".env（存在，内容未读取）", all_out)

    def test_declared_commands_not_executed(self):
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks",
                       "--purpose", "演示用后端服务")
        self.assertEqual(r.returncode, 0)
        prof = (self.workspace / "project-pks" / "project" / "PROFILE.yaml").read_text(encoding="utf-8")
        self.assertIn("declaration_status: declared", prof)
        self.assertIn("status: user_confirmed", prof)  # purpose 来自用户确认
        self.assertNotIn("verified", prof)  # B1 不产生 verified 事实

    def test_idempotent_b1_rerun(self):
        inst = self.workspace / "project-pks"
        run_script("b1_profile.py", "--instance", inst, "--purpose", "演示用后端服务")
        import yaml
        first = yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))
        r2 = run_script("b1_profile.py", "--instance", inst, "--purpose", "演示用后端服务")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        second = yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))
        self.assertEqual(first, second)  # 重复执行不产生变化

    def test_b1_refuses_when_b0_incomplete(self):
        # 未经过 B0 的空目录 → 阻断
        empty = self.workspace / "fresh-pks"
        empty.mkdir()
        r = run_script("b1_profile.py", "--instance", empty)
        self.assertEqual(r.returncode, 4)

    def test_config_schema_negative_rejected(self):
        inst = self.workspace / "project-pks"
        import yaml
        cfg_path = inst / ".pks" / "config.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg["repositories"]["backend"]["kind"] = "other"  # 非法 kind
        cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        r = run_script("b1_profile.py", "--instance", inst)
        self.assertEqual(r.returncode, 4)  # Schema 校验失败 → 阻断
        v = run_script("validate_instance.py", "--instance", inst)
        self.assertEqual(v.returncode, 1)
        self.assertIn("[失败]", v.stdout)


class TestIdHelper(B02TestBase):
    def test_next_id_sequence_and_exclusive_create(self):
        repo = self.make_backend_repo()
        run_script("b0_install.py", "--workspace", self.workspace,
                   "--repo", f"backend={repo}", "--git", "--entry", "none")
        inst = self.workspace / "project-pks"
        run_script("b1_profile.py", "--instance", inst, "--project-id", "my-app")
        r1 = run_script("next_id.py", "--instance", inst, "--type", "bug", "--slug", "first-bug")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertIn("BUG-MYAPP-001", r1.stdout)
        r2 = run_script("next_id.py", "--instance", inst, "--type", "bug", "--slug", "second-bug")
        self.assertIn("BUG-MYAPP-002", r2.stdout)
        bug = (inst / "work" / "bugs" / "BUG-MYAPP-001-first-bug.md").read_text(encoding="utf-8")
        self.assertIn("id: BUG-MYAPP-001", bug)
        self.assertIn("既有已确认行为未按预期工作", bug)  # 模板正文保留
        r3 = run_script("next_id.py", "--instance", inst, "--type", "feature", "--slug", "new-panel")
        self.assertIn("FEAT-MYAPP-001", r3.stdout)
        self.assertTrue((inst / "work" / "features" / "FEAT-MYAPP-001-new-panel" / "FEATURE.md").exists())
        self.assertTrue((inst / "work" / "features" / "FEAT-MYAPP-001-new-panel" / "TASKS.md").exists())
        tasks = (inst / "work" / "features" / "FEAT-MYAPP-001-new-panel" / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("feature_id: FEAT-MYAPP-001", tasks)


class TestStateDerivation(unittest.TestCase):
    def test_derive_rules(self):
        s = lambda st: {"status": st}
        self.assertEqual(derive_overall_status({"B0": s("not_started"), "B1": s("not_started")}), "not_started")
        self.assertEqual(derive_overall_status({"B0": s("in_progress"), "B1": s("not_started")}), "in_progress")
        self.assertEqual(derive_overall_status({"B0": s("completed"), "B1": s("not_started")}), "in_progress")
        self.assertEqual(derive_overall_status({"B0": s("completed"), "B1": s("completed")}), "ready_for_first_task")
        self.assertEqual(derive_overall_status({"B0": s("paused"), "B1": s("not_started")}), "paused")
        self.assertEqual(derive_overall_status({"B0": s("completed"), "B1": s("blocked")}), "blocked")


if __name__ == "__main__":
    unittest.main()
