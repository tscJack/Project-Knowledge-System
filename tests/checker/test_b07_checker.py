# -*- coding: utf-8 -*-
"""B07 验收测试：跨领域检查器、索引与质量工具。

覆盖 B07 验收标准（Gate 7）：
  - 全实例无重复 ID；
  - 修改 Frontmatter 可重建两个 Index；手工改生成文件会被发现；生成器只改生成区不碰用户区；
  - Schema 和正文门禁分别报告；失效链接和不存在关联被准确指出；
  - Secret / PII 样例可重复结果（Passed/Failed/Skipped/Blocked 区分，Skipped 不计 Passed）；
  - 脚本运行失败有退出码和可读原因（不崩溃）；
  - 快速模式 / --only / 产品自检 / CI 配置离线可用。

运行方式（仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/checker -v
"""
from __future__ import annotations

import json
import re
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
sys.path.insert(0, str(TOOLS / "quality"))

PY = sys.executable


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True)


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "init", "-b", "main"], capture_output=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t",
                    "add", "-A"], capture_output=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-qm", "fixture"], capture_output=True)
    return path


def parse_summary(stdout: str) -> dict:
    m = re.search(r"SUMMARY: 通过=(\d+) 失败=(\d+) 跳过=(\d+) 阻断=(\d+)", stdout)
    assert m, f"no SUMMARY in: {stdout[-400:]}"
    return {"Passed": int(m.group(1)), "Failed": int(m.group(2)),
            "Skipped": int(m.group(3)), "Blocked": int(m.group(4))}


def line_counts(stdout: str) -> dict:
    c = {"Passed": 0, "Failed": 0, "Skipped": 0, "Blocked": 0}
    label_map = {"[通过]": "Passed", "[失败]": "Failed",
                 "[跳过]": "Skipped", "[阻断]": "Blocked"}
    for line in stdout.splitlines():
        for prefix, key in label_map.items():
            if line.startswith(prefix):
                c[key] += 1
    return c


class B07TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b07-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.repo = make_repo(self.workspace / "backend-service", {
            "README.md": "# demo-backend\n演示后端。\n",
            "pom.xml": "<project><artifactId>demo</artifactId></project>",
            "src/main/java/App.java": "class App {}\n",
        })
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"backend={self.repo}", "--git", "--entry", "none")
        assert r.returncode == 0, r.stdout + r.stderr
        self.instance = self.workspace / "project-pks"

    def with_b1(self):
        r = run_script("b1_profile.py", "--instance", self.instance, "--project-id", "demo")
        assert r.returncode == 0, r.stdout + r.stderr
        return self.instance

    def check(self, *args, instance=True):
        a = ["--instance", self.instance, *args] if instance else list(args)
        return run_script("pks_check.py", *a)

    def assert_summary_matches_lines(self, r):
        s = parse_summary(r.stdout)
        lc = line_counts(r.stdout)
        self.assertEqual(s, lc, f"SUMMARY 与行数不一致\n{r.stdout[-800:]}")


class TestStructuralChecks(B07TestBase):
    def test_config_positive_and_negative(self):
        r = self.check("config")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[通过] config.yaml -> config.schema.json", r.stdout)
        cfg = self.instance / ".pks" / "config.yaml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("kind: source", "kind: other"),
                       encoding="utf-8")
        r2 = self.check("config")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("[失败] config.yaml -> config.schema.json", r2.stdout)

    def test_config_missing_blocked_readable(self):
        bad = self.tmp / "no-such-instance"
        bad.mkdir()
        r = run_script("pks_check.py", "config", "--instance", bad)
        self.assertEqual(r.returncode, 1)
        self.assertIn("[阻断] .pks/config.yaml 缺失", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_profile_skipped_not_counted_as_passed(self):
        r = self.check("profile")  # B1 未完成
        s = parse_summary(r.stdout)
        self.assertGreaterEqual(s["Skipped"], 1)
        self.assertEqual(s["Passed"], 0)  # Skipped 不计 Passed
        self.assertIn("[跳过]", r.stdout)

    def test_profile_negative(self):
        self.with_b1()
        p = self.instance / "project" / "PROFILE.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("schema_version: 1", "schema_version: 9"),
                     encoding="utf-8")
        r = self.check("profile")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[失败] PROFILE.yaml -> project-profile.schema.json", r.stdout)

    def test_bootstrap_overall_mismatch(self):
        st = self.instance / ".pks" / "bootstrap-state.yaml"
        st.write_text(st.read_text(encoding="utf-8").replace("overall_status: in_progress",
                                                             "overall_status: not_started"),
                      encoding="utf-8")
        r = self.check("bootstrap")
        self.assertEqual(r.returncode, 1)
        self.assertIn("overall_status == derived(stages)", r.stdout)
        self.assertIn("[失败]", r.stdout)


class TestDomainCheckers(B07TestBase):
    def setUp(self):
        super().setUp()
        self.with_b1()

    def create_feature(self, *extra, slug="f1", title="检查器测试功能"):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--owner", "owner-a", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return "FEAT-DEMO-001", self.instance / "work" / "features" / f"FEAT-DEMO-001-{slug}"

    def create_bug(self, slug="b1", title="检查器测试缺陷"):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--symptom", "x",
                       "--reporter", "dev-a", "--confirmed-deviation")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.instance / "work" / "bugs" / f"BUG-DEMO-001-{slug}.md"

    def test_bug_status_verification_sync(self):
        p = self.create_bug()
        text = p.read_text(encoding="utf-8")
        p.write_text(text.replace("status: reported", "status: verified"), encoding="utf-8")
        r = self.check("bugs")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[失败] BUG Schema：work/bugs/BUG-DEMO-001-b1.md", r.stdout)  # Schema 报告
        self.assertIn("verification", r.stdout)
        r2 = self.check("status")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("状态同步", r2.stdout)
        self.assertIn("verified/closed 但 verification!=verified", r2.stdout)  # 状态门禁单独报告

    def test_tasks_cycle_and_done_sync(self):
        fid, fdir = self.create_feature()
        import yaml
        p = fdir / "TASKS.md"
        text = p.read_text(encoding="utf-8")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        fm = yaml.safe_load(m.group(1))
        for t in fm["tasks"]:
            if t["task_id"] == "FE-01":
                t["depends_on"] = ["QA-01"]
                t["status"] = "done"  # result Not Run → 状态同步失败
            if t["task_id"] == "QA-01":
                t["depends_on"] = ["FE-01"]
        p.write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)
                     + "---\n" + text[m.end():], encoding="utf-8")
        r = self.check("tasks")
        self.assertEqual(r.returncode, 1)
        self.assertIn("任务依赖环", r.stdout)
        self.assertIn("TASKS Schema", r.stdout)  # Schema 报告与正文门禁分别报告
        r2 = self.check("status")
        self.assertIn("done 但 result!=Passed", r2.stdout)

    def test_acceptance_gate_detects_tampered_ac(self):
        fid, fdir = self.create_feature()
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "discovery")
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "designed", "--rules-confirmed", "--design-note", "设计")
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "ready", "--ac-confirmed")
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "in_development")
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "acceptance_testing")
        run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                   "--feature-id", fid, "--ac-id", "AC-01", "--result", "Passed", "--evidence", "报告")
        run_script("feature_workflow.py", "advance", "--instance", self.instance,
                   "--feature-id", fid, "--to", "verified", "--knowledge-disposition", "not-needed: 测试")
        fm_path = fdir / "FEATURE.md"
        fm_path.write_text(fm_path.read_text(encoding="utf-8").replace(
            "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed | 报告 |",
            "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Not Run | — |"), encoding="utf-8")
        r = self.check("acceptance")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Acceptance Gate", r.stdout)
        self.assertIn("AC-01", r.stdout)
        self.assertIn("Not Run", r.stdout)

    def test_knowledge_and_candidates_negative(self):
        d = self.instance / "knowledge" / "domains" / "backend"
        d.mkdir(parents=True)
        (d / "KNOW-DEMO-001-bad.md").write_text(
            "---\nschema_version: 1\nid: KNOW-DEMO-001\ntitle: \"坏知识\"\ntype: implementation\n"
            "domain: backend\nscope: {repository_ids: [backend], component_ids: [], modules: []}\n"
            "status: 已验证\nverification: pending\nowner: Backend\nsource: []\n"
            "created_at: \"2026-12-17\"\nupdated_at: \"2026-12-17\"\n---\n# 坏知识\n",
            encoding="utf-8")
        (self.instance / "knowledge" / "candidates").mkdir(parents=True)
        (self.instance / "knowledge" / "candidates" / "KC-DEMO-001-bad.md").write_text(
            "# KC-DEMO-001\n\n| 字段 | 值 |\n|---|---|\n| Status | approved |\n"
            "| Related | BUG-DEMO-001 |\n| Source | pom.xml |\n", encoding="utf-8")
        r1 = self.check("knowledge")
        self.assertEqual(r1.returncode, 1)
        r2 = self.check("candidates")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("仅允许", r2.stdout)

    def test_integration_passed_without_evidence_fails(self):
        fid, fdir = self.create_feature()
        (fdir / f"INTEGRATION-{fid}.md").write_text(
            f"# INTEGRATION-{fid}\n\n## Round 1 — 2026-12-17\n\n"
            "| Scenario | Request / Fixture | Expected | Actual | Result | Evidence |\n"
            "|---|---|---|---|---|---|\n"
            "| 正常流程 | — | 200 | 200 | Passed | — |\n"
            "| 静态核对 | — | — | — | Passed | — |\n",
            encoding="utf-8")
        r = self.check("integration")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Integration Passed 证据", r.stdout)


class TestLinksAndIds(B07TestBase):
    def setUp(self):
        super().setUp()
        self.with_b1()

    def test_broken_local_link_and_associations(self):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", "关联检查功能", "--slug", "assoc", "--owner", "owner-a",
                       "--api-id", "API-DEMO-001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        note = self.instance / "work" / "notes.md"
        note.write_text("见 [不存在的文档](missing-doc.md) 与 [存在的文档](../project/PROFILE.yaml)。\n",
                        encoding="utf-8")
        r2 = self.check("links")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("失效本地链接：work/notes.md", r2.stdout)
        self.assertIn("missing-doc.md", r2.stdout)
        self.assertIn("API 关联：work/features/FEAT-DEMO-001-assoc", r2.stdout)
        self.assertNotIn("PROFILE.yaml", r2.stdout)  # 有效链接不报

    def test_task_repository_ref_checked(self):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", "仓库引用检查", "--slug", "repo-ref", "--owner", "owner-a")
        self.assertEqual(r.returncode, 0)
        r1 = run_script("feature_workflow.py", "task-add", "--instance", self.instance,
                        "--feature-id", "FEAT-DEMO-001", "--task-id", "BE-02", "--title", "后端任务",
                        "--workstream", "backend", "--owner", "dev-b", "--scope", "范围",
                        "--repo", "ghost-repo", "--done-when", "完成", "--verify-method", "测试")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        r2 = self.check("links")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("repository_id=ghost-repo 未在 config 声明", r2.stdout)

    def test_duplicate_id_and_filename_mismatch(self):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "重复 ID 检查缺陷", "--slug", "dup-a", "--symptom", "x",
                       "--reporter", "dev-a", "--confirmed-deviation")
        self.assertEqual(r.returncode, 0)
        src = self.instance / "work" / "bugs" / "BUG-DEMO-001-dup-a.md"
        shutil.copyfile(src, self.instance / "work" / "bugs" / "BUG-DEMO-001-dup-b.md")
        r2 = self.check("ids")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("重复 ID：BUG-DEMO-001", r2.stdout)
        # 文件名改为不一致后：仍重复 + 文件名不一致（文件仍需匹配 BUG-*.md 才会被扫描）
        bad = self.instance / "work" / "bugs" / "BUG-DEMO-999-copy.md"
        shutil.copyfile(src, bad)
        (self.instance / "work" / "bugs" / "BUG-DEMO-001-dup-b.md").unlink()
        r3 = self.check("ids")
        self.assertIn("文件名与 ID 不一致：BUG-DEMO-999-copy.md", r3.stdout)
        self.assertIn("重复 ID：BUG-DEMO-001", r3.stdout)

    def test_ids_all_unique_passes(self):
        run_script("bug_workflow.py", "create", "--instance", self.instance,
                   "--title", "唯一性检查缺陷", "--slug", "uniq", "--symptom", "x",
                   "--reporter", "dev-a", "--confirmed-deviation")
        r = self.check("ids")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ID 唯一且文件名一致：BUG-DEMO-001", r.stdout)


class TestSecretsAndIndex(B07TestBase):
    def setUp(self):
        super().setUp()
        self.with_b1()

    def test_secret_sample_reproducible_failed(self):
        leak = self.instance / "work" / "leak-note.md"
        leak.parent.mkdir(parents=True, exist_ok=True)
        leak.write_text("调试记录：token=abcd1234efgh5678 被打印。\n", encoding="utf-8")
        r1 = self.check("secrets")
        r2 = self.check("secrets")
        self.assertEqual(r1.returncode, 1)
        self.assertTrue(r1.stdout == r2.stdout)  # 可重复结果
        self.assertIn("疑似敏感信息：work/leak-note.md:1", r1.stdout)
        self.assertIn("token=", r1.stdout)
        self.assertNotIn("abcd1234efgh5678", r1.stdout)  # 值不回显

    def test_secret_file_not_read_skipped(self):
        envf = self.instance / ".env"
        envf.write_text("DB_PASSWORD=SUPERSECRET789\n", encoding="utf-8")
        r = self.check("secrets")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[跳过] 敏感文件名未读取：.env", r.stdout)
        self.assertNotIn("SUPERSECRET789", r.stdout)  # 默认不读取敏感文件内容
        s = parse_summary(r.stdout)
        self.assertGreaterEqual(s["Skipped"], 1)
        self.assert_summary_matches_lines(r)

    def test_fast_mode_skips_secrets_explicitly(self):
        r = self.check("all", "--fast")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[跳过] Secret/PII 静态检查 — fast 模式跳过", r.stdout)
        s = parse_summary(r.stdout)
        self.assertGreaterEqual(s["Skipped"], 1)
        self.assert_summary_matches_lines(r)

    def test_index_region_only_user_zone_preserved(self):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", "索引区域测试", "--slug", "idx", "--owner", "owner-a")
        self.assertEqual(r.returncode, 0)
        idx = self.instance / "state" / "ACTIVE-FEATURES.md"
        original = idx.read_text(encoding="utf-8")
        self.assertIn("<!-- PKS:generated:ACTIVE-FEATURES:begin -->", original)
        # 用户区：在 begin 标记之前加入自定义内容
        begin = "<!-- PKS:generated:ACTIVE-FEATURES:begin -->"
        idx.write_text("我的自定义说明：本文件用于团队周会同步进度。\n\n" + original, encoding="utf-8")
        # 源变更 → 重建：只改生成区，用户区逐字节保留
        run_script("feature_workflow.py", "task-update", "--instance", self.instance,
                   "--feature-id", "FEAT-DEMO-001", "--task-id", "FE-01", "--note", "进度更新")
        r2 = self.check("index")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        after = idx.read_text(encoding="utf-8")
        self.assertTrue(after.startswith("我的自定义说明：本文件用于团队周会同步进度。\n\n"))
        self.assertIn(begin, after)

    def test_manual_edit_in_generated_region_detected_and_rebuilt(self):
        run_script("feature_workflow.py", "create", "--instance", self.instance,
                   "--title", "手工篡改检测", "--slug", "tamper", "--owner", "owner-a")
        idx = self.instance / "state" / "ACTIVE-FEATURES.md"
        text = idx.read_text(encoding="utf-8")
        idx.write_text(text.replace("FEAT-DEMO-001", "FEAT-DEMO-999"), encoding="utf-8")
        r = self.check("all", "--only", "index")
        self.assertEqual(r.returncode, 1)
        self.assertIn("生成区被修改/过期", r.stdout)
        # 确定性重建恢复一致
        r2 = self.check("index")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        r3 = self.check("all", "--only", "index")  # 非重建校验：生成区与源记录一致
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertIn("生成区与源记录一致", r3.stdout)
        self.assertIn("FEAT-DEMO-001", idx.read_text(encoding="utf-8"))

    def test_index_rebuild_two_indexes_deterministic(self):
        run_script("bug_workflow.py", "create", "--instance", self.instance,
                   "--title", "索引重建缺陷", "--slug", "idx-bug", "--symptom", "x",
                   "--reporter", "dev-a", "--confirmed-deviation")
        run_script("feature_workflow.py", "create", "--instance", self.instance,
                   "--title", "索引重建功能", "--slug", "idx-feat", "--owner", "owner-a")
        r1 = self.check("index")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        bugs = (self.instance / "state" / "ACTIVE-BUGS.md").read_text(encoding="utf-8")
        feats = (self.instance / "state" / "ACTIVE-FEATURES.md").read_text(encoding="utf-8")
        self.assertIn("BUG-DEMO-001", bugs)
        self.assertIn("## Active Processing", bugs)
        self.assertIn("## Disposition / Reference", bugs)
        self.assertIn("FEAT-DEMO-001", feats)
        # 再跑一次：逐字节一致（确定性）
        self.check("index")
        self.assertEqual(bugs, (self.instance / "state" / "ACTIVE-BUGS.md").read_text(encoding="utf-8"))
        self.assertEqual(feats, (self.instance / "state" / "ACTIVE-FEATURES.md").read_text(encoding="utf-8"))

    def test_skipped_never_counted_as_passed(self):
        r = self.check("all")
        self.assert_summary_matches_lines(r)
        s = parse_summary(r.stdout)
        self.assertGreaterEqual(s["Skipped"], 1)  # 无 BUG/无 integration 等 Skipped 项
        self.assertEqual(s["Failed"], 0)


class TestInfraAndRecovery(B07TestBase):
    def setUp(self):
        super().setUp()
        self.with_b1()

    def test_clean_full_instance_all_passes(self):
        run_script("feature_workflow.py", "create", "--instance", self.instance,
                   "--title", "完整通过场景", "--slug", "clean", "--owner", "owner-a")
        r = self.check("all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = parse_summary(r.stdout)
        self.assertEqual(s["Failed"], 0)
        self.assertEqual(s["Blocked"], 0)
        self.assert_summary_matches_lines(r)

    def test_only_filter(self):
        r = self.check("all", "--only", "config,bootstrap")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = parse_summary(r.stdout)
        self.assertEqual(s["Passed"], 4)  # config 2 行 + bootstrap 2 行
        self.assertEqual(s["Skipped"], 0)

    def test_unknown_only_blocked(self):
        r = self.check("all", "--only", "nonsense")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[阻断] --only 含未知检查名", r.stdout)

    def test_broken_yaml_failure_recovery_readable(self):
        d = self.instance / "work" / "bugs"
        d.mkdir(parents=True, exist_ok=True)
        (d / "BUG-DEMO-001-broken.md").write_text(
            "---\nid: BUG-DEMO-001\nstatus: [unclosed\n---\n正文\n", encoding="utf-8")
        r = self.check("bugs")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[失败]", r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        r2 = self.check("all")
        self.assertEqual(r2.returncode, 1)
        self.assertNotIn("Traceback", r2.stderr)

    def test_product_self_check(self):
        r = self.check("product", instance=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Manifest 资产均存在", r.stdout)
        self.assertIn("角色 Profile Schema：frontend.md", r.stdout)
        self.assert_summary_matches_lines(r)

    def test_ci_workflow_offline(self):
        ci = PRODUCT_ROOT / ".github" / "workflows" / "check.yml"
        self.assertTrue(ci.exists())
        text = ci.read_text(encoding="utf-8")
        self.assertIn("pks_check.py product", text)
        self.assertIn("eval_routing.py", text)
        self.assertIn("unittest discover", text)
        for forbidden in ("postgres", "mysql", "redis", "faiss", "chroma", "openai"):
            self.assertNotIn(forbidden, text.lower())


class TestCheckerRunAllStateIsolation(B07TestBase):
    """PKS-WORKFLOW-WRITE-BOUNDARY-001：run_all 同进程 fast/full 状态隔离。"""

    def setUp(self):
        super().setUp()
        self.with_b1()

    def _collect(self, fast=False, only=None):
        import contextlib
        import io
        import pks_check
        col = pks_check.Collector()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pks_check.run_all(self.instance, col, fast=fast, only=only)
        return col

    def test_fast_does_not_mutate_global_order_or_caller_only(self):
        import pks_check
        original_order = list(pks_check.CHECK_ORDER)
        full_before = self._collect(fast=False)
        # 场景 A：fast → full（同进程）
        fast1 = self._collect(fast=True)
        self.assertEqual(pks_check.CHECK_ORDER, original_order,
                         "fast 修改了全局 CHECK_ORDER")
        self.assertTrue(any("fast 模式跳过" in r[2] for r in fast1.rows))
        full_after = self._collect(fast=False)
        self.assertEqual(full_after.rows, full_before.rows,
                         "fast 之后的 full 与独立 full 不一致")
        # 场景 B/C：full → fast，重复 fast 一致
        fast2 = self._collect(fast=True)
        self.assertEqual(fast2.rows, fast1.rows)
        self.assertEqual(pks_check.CHECK_ORDER, original_order)
        # 场景 D：only 列表不被修改；后续 full 仍完整
        my_only = ["config", "profile"]
        snapshot = list(my_only)
        only_fast = self._collect(fast=True, only=my_only)
        only_full = self._collect(fast=False, only=my_only)
        self.assertEqual(my_only, snapshot, "调用方 only 列表被修改")
        self.assertEqual(pks_check.CHECK_ORDER, original_order)
        self.assertEqual(only_fast.rows, only_full.rows)
        self.assertTrue(only_full.rows)
        full_final = self._collect(fast=False)
        self.assertEqual(full_final.rows, full_before.rows,
                         "带 only 执行后 full 检查不再完整")
        self.assertEqual(pks_check.CHECK_ORDER, original_order)


if __name__ == "__main__":
    unittest.main()
