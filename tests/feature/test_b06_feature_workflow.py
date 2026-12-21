# -*- coding: utf-8 -*-
"""B06 验收测试：Feature Workflow。

覆盖 tests/feature-workflow-cases.yaml 的 FEAT-T01 ~ T36 全部 36 个场景。

运行方式（仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/feature -v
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
SCRIPTS = PRODUCT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

PY = sys.executable


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPTS / script), *[str(a) for a in args]],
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


class B06TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b06-"))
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
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks",
                       "--project-id", "demo")
        assert r.returncode == 0, r.stdout + r.stderr
        self.instance = self.workspace / "project-pks"

    # ---------- helpers ----------
    def intake(self, *extra):
        r = run_script("feature_workflow.py", "intake", "--request", "测试需求", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout[r.stdout.find("{"):r.stdout.rfind("}") + 1])

    def create_feature(self, *extra, slug="page-filter", title="新增页面筛选能力"):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--owner", "owner-a",
                       "--coordinator", "coord-x", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fid = re.search(r"FEAT-[A-Z][A-Z0-9]*-\d{3}", r.stdout).group(0)
        return fid, self.instance / "work" / "features" / f"{fid}-{slug}"

    def advance(self, fid, to, *extra, expect=0):
        r = run_script("feature_workflow.py", "advance", "--instance", self.instance,
                       "--feature-id", fid, "--to", to, *extra)
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             f"{to}: rc={r.returncode} stdout={r.stdout} stderr={r.stderr}")
        return r

    def to_ready(self, fid):
        self.advance(fid, "discovery")
        self.advance(fid, "designed", "--rules-confirmed", "--design-note", "设计完成")
        probs = run_script("feature_workflow.py", "advance", "--instance", self.instance,
                           "--feature-id", fid, "--to", "ready", "--ac-confirmed")
        # 调用方决定是否要走到 ready；此处仅推进

    def walk_to_acceptance(self, fid, cross=False):
        self.advance(fid, "discovery")
        self.advance(fid, "designed", "--rules-confirmed", "--design-note", "设计完成")
        self.advance(fid, "ready", "--ac-confirmed")
        self.advance(fid, "in_development")
        if cross:
            self.advance(fid, "integrating")
        else:
            self.advance(fid, "acceptance_testing")


class TestIntake(B06TestBase):
    """FEAT-T05/T06/T07/T19/T26/T27。"""

    def test_t05_defect_routes_bug(self):
        d = self.intake("--defect-of-existing")
        self.assertEqual(d["record_type"], "bug")

    def test_t06_refactor_routes_handoff(self):
        d = self.intake("--behavior-preserved")
        self.assertEqual(d["record_type"], "handoff")
        self.assertEqual(d["change_class"], "L2")

    def test_t07_doc_routes_l0(self):
        d = self.intake("--doc-only")
        self.assertEqual(d["record_type"], "quick-log")

    def test_t19_l2_l4_stays_handoff(self):
        d = self.intake("--behavior-preserved", "--data-migration")
        self.assertEqual(d["record_type"], "handoff")  # 不建 Feature

    def test_t26_t27_post_release(self):
        self.assertEqual(self.intake("--post-release")["record_type"], "bug")           # 缺陷 → 关联 BUG
        self.assertEqual(self.intake("--post-release", "--new-capability")["record_type"],
                         "feature")  # 新增需求 → 新 Feature

    def test_t08_unclear_stays_discovery(self):
        d = self.intake("--requirements-unclear")
        self.assertEqual(d["disposition"], "stay_discovery")
        fid, fdir = self.create_feature("--requirements-unclear")
        fm = (fdir / "FEATURE.md").read_text(encoding="utf-8")
        self.assertIn("lifecycle_status: draft", fm)
        # 未确认规则时停在 discovery
        self.advance(fid, "discovery")
        r = self.advance(fid, "designed", "--design-note", "无规则确认", expect=3)
        self.assertIn("规则确认", r.stdout)


class TestPathsAndCreation(B06TestBase):
    """FEAT-T01/T03/T04/T10/T11/T12。"""

    def test_t01_t10_t11_t12_lightweight_single_end(self):
        fid, fdir = self.create_feature(slug="page-filter", title="新增页面筛选")
        self.assertTrue((fdir / "FEATURE.md").exists())
        self.assertTrue((fdir / "TASKS.md").exists())
        tasks_text = (fdir / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("FE-01", tasks_text)
        self.assertIn("QA-01", tasks_text)
        self.assertNotIn("BE-01", tasks_text)          # 单端不建无关 Workstream
        self.assertEqual(list(fdir.glob("INTEGRATION-*")), [])  # 不建 Integration（T12）
        self.assertNotIn("API-DEMO", (fdir / "FEATURE.md").read_text(encoding="utf-8"))
        # 单端不离开 integrating，直接进 acceptance_testing；verified 不要求 Integration
        self.walk_to_acceptance(fid, cross=False)
        fm = (fdir / "FEATURE.md").read_text(encoding="utf-8")
        self.assertIn("lifecycle_status: acceptance_testing", fm)

    def test_t03_cross_component_two_sides_one_spec(self):
        fid, fdir = self.create_feature("--path", "cross-component", slug="new-field",
                                        title="新增字段展示")
        t = (fdir / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("BE-01", t)
        self.assertIn("FE-01", t)
        self.assertIn("QA-01", t)
        self.assertEqual(len(list(fdir.glob("FEATURE.md"))), 1)  # 一份规格

    def test_t04_monorepo_tasks_by_component(self):
        fid, fdir = self.create_feature("--path", "monorepo", slug="mono-apps",
                                        title="Monorepo 多应用能力")
        for tid, comp in (("APPA-01", "apps/app-a"), ("APPB-01", "apps/app-b"),
                          ("APPC-01", "apps/app-c")):
            r = run_script("feature_workflow.py", "task-add", "--instance", self.instance,
                           "--feature-id", fid, "--task-id", tid, "--title", f"{comp} 任务",
                           "--workstream", "frontend", "--owner", "dev-x",
                           "--scope", "仅目标组件", "--component", comp,
                           "--done-when", "验收通过", "--verify-method", "运行测试")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = (fdir / "TASKS.md").read_text(encoding="utf-8")
        for comp in ("apps/app-a", "apps/app-b", "apps/app-c"):
            self.assertIn(comp, text)  # 按实际 Component 拆 Task

    def test_t02_shared_contract_required_when_api(self):
        fid, fdir = self.create_feature("--api-id", "API-DEMO-001", slug="api-ext",
                                        title="新增外部调用接口")
        self.advance(fid, "discovery")
        self.advance(fid, "designed", "--rules-confirmed", "--design-note", "设计")
        # Contract 未确认 → 禁止并行实现（Ready Gate 拦截，T09）
        r = self.advance(fid, "ready", "--ac-confirmed", expect=3)
        self.assertIn("Contract 未确认", r.stdout)
        # 确认 Contract 后进入 ready
        rc = run_script("feature_workflow.py", "contract", "--instance", self.instance,
                        "--feature-id", fid, "--api-id", "API-DEMO-001", "--status", "confirmed")
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        self.advance(fid, "ready", "--ac-confirmed")


class TestReadyGate(B06TestBase):
    """FEAT-T09/T20/T21。"""

    def setUp(self):
        super().setUp()
        self.fid, self.fdir = self.create_feature(slug="gate", title="Gate 测试 Feature")

    def test_t20_task_missing_owner_blocks_ready(self):
        r = run_script("feature_workflow.py", "task-add", "--instance", self.instance,
                       "--feature-id", self.fid, "--task-id", "BE-05", "--title", "缺 Owner 任务",
                       "--workstream", "backend", "--owner", "待分配",
                       "--scope", "范围", "--done-when", "完成", "--verify-method", "测试")
        self.assertEqual(r.returncode, 0)
        self.advance(self.fid, "discovery")
        self.advance(self.fid, "designed", "--rules-confirmed", "--design-note", "设计")
        r = self.advance(self.fid, "ready", "--ac-confirmed", expect=3)
        self.assertIn("缺 Owner", r.stdout)  # Ready Gate 不通过

    def test_t21_dependency_cycle_rejected(self):
        r = run_script("feature_workflow.py", "task-add", "--instance", self.instance,
                       "--feature-id", self.fid, "--task-id", "TA-01", "--title", "任务 A",
                       "--workstream", "backend", "--owner", "dev-x", "--scope", "范围",
                       "--done-when", "完成", "--verify-method", "测试")
        self.assertEqual(r.returncode, 0)
        # 制造环：QA-01 依赖 T-A，而 T-A 依赖 QA-01（直接改 frontmatter 模拟错误导入）
        import yaml
        p = self.fdir / "TASKS.md"
        text = p.read_text(encoding="utf-8")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        fm = yaml.safe_load(m.group(1))
        for tk in fm["tasks"]:
            if tk["task_id"] == "TA-01":
                tk["depends_on"] = ["QA-01"]
            if tk["task_id"] == "QA-01":
                tk["depends_on"] = ["TA-01"]  # TA-01 <-> QA-01 形成环
        p.write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)
                     + "---\n" + text[m.end():], encoding="utf-8")
        r = run_script("feature_workflow.py", "check", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("依赖环", r.stdout)


class TestIntegration(B06TestBase):
    """FEAT-T13/T14/T28/T29/T34。"""

    def setUp(self):
        super().setUp()
        self.fid, self.fdir = self.create_feature("--path", "cross-component",
                                                  slug="cross-feat", title="跨端联调 Feature")
        self.advance(self.fid, "discovery")
        self.advance(self.fid, "designed", "--rules-confirmed", "--design-note", "设计")
        self.advance(self.fid, "ready", "--ac-confirmed")
        self.advance(self.fid, "in_development")

    def integration(self, result="Passed", *extra):
        return run_script("feature_workflow.py", "integration", "--instance", self.instance,
                          "--feature-id", self.fid, "--scenario", "跨组件正常流程",
                          "--command", "curl /api/demo", "--result", result,
                          "--evidence", "response 200", *extra)

    def test_t13_static_cannot_be_integration_passed(self):
        r = self.integration("Passed", "--static")
        self.assertEqual(r.returncode, 4)  # 阻断：静态不能标 Passed
        self.assertIn("静态检查", r.stdout)

    def test_t14_blocked_cannot_enter_acceptance(self):
        self.assertEqual(self.integration("Blocked").returncode, 0)
        self.advance(self.fid, "integrating")
        r = self.advance(self.fid, "acceptance_testing", "--has-integration", expect=3)
        self.assertIn("Blocked", r.stdout)

    def test_t28_multiple_rounds_same_file(self):
        self.assertEqual(self.integration("Failed").returncode, 0)
        self.assertEqual(self.integration("Passed").returncode, 0)  # 第二轮
        files = list(self.fdir.glob("INTEGRATION-*"))
        self.assertEqual(len(files), 1)  # 同一 Integration 文件
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("## Round 1", text)
        self.assertIn("## Round 2", text)  # 追加轮次，不建 v2
        self.advance(self.fid, "integrating")
        self.advance(self.fid, "acceptance_testing", "--has-integration")

    def test_t29_sensitive_data_blocked(self):
        r = run_script("feature_workflow.py", "integration", "--instance", self.instance,
                       "--feature-id", self.fid, "--scenario", "真实姓名 张三",
                       "--actual", "token=abcdef1234567890 leak", "--result", "Failed")
        self.assertEqual(r.returncode, 4)
        self.assertIn("脱敏", r.stdout)

    def test_t34_static_impl_without_integration_cannot_verified(self):
        # 跨端 Feature 未做真实联调 → 不允许跳过 integrating 直接验收
        r = self.advance(self.fid, "acceptance_testing", "--has-integration", expect=3)
        self.assertIn("integrating", r.stdout)


class TestAcceptanceAndVerify(B06TestBase):
    """FEAT-T15/T16/T17/T18/T22/T23/T24/T25/T33。"""

    def setUp(self):
        super().setUp()
        self.fid, self.fdir = self.create_feature("--api-id", "API-DEMO-009",
                                                  slug="accept", title="验收门禁 Feature")
        self.advance(self.fid, "discovery")
        self.advance(self.fid, "designed", "--rules-confirmed", "--design-note", "设计")
        run_script("feature_workflow.py", "contract", "--instance", self.instance,
                   "--feature-id", self.fid, "--api-id", "API-DEMO-009", "--status", "confirmed")
        self.advance(self.fid, "ready", "--ac-confirmed")
        self.advance(self.fid, "in_development")
        self.advance(self.fid, "acceptance_testing")

    def ac(self, ac_id, result, evidence=""):
        return run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                          "--feature-id", self.fid, "--ac-id", ac_id,
                          "--result", result, "--evidence", evidence)

    def test_t16_ac_not_run_blocks_verified(self):
        r = self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 测试",
                         expect=3)
        self.assertIn("AC-01", r.stdout)
        self.assertIn("Not Run", r.stdout)

    def test_t15_ac_failed_back_to_dev_then_pass(self):
        self.ac("AC-01", "Failed", "断言失败日志")
        r = self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 测试",
                         expect=3)
        self.assertIn("Failed", r.stdout)
        self.advance(self.fid, "in_development", "--reason", "验收失败回退修复")
        self.advance(self.fid, "acceptance_testing")
        self.ac("AC-01", "Passed", "回归测试报告")
        self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 无新知识",
                     "--contract-disposition", "Contract 已核对与实现一致")

    def test_t17_open_p1_bug_blocks_verified(self):
        self.ac("AC-01", "Passed", "测试报告")
        # 建一个关联 P1 BUG 且未关闭
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "关联缺陷未关闭示例", "--slug", "linked-p1", "--severity", "P1",
                       "--symptom", "x", "--confirmed-deviation", "--feature-id", self.fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r2 = self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 测试",
                          "--contract-disposition", "已核对", expect=3)
        self.assertIn("P0/P1 BUG", r2.stdout)
        # 正式风险接受后可进入 verified
        self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 测试",
                     "--contract-disposition", "已核对", "--risk-accepted-by", "owner-x")

    def test_t18_l4_data_migration_feature(self):
        fid2, fdir2 = self.create_feature("--data-migration", "--adr-note", "ADR-001 索引迁移",
                                          "--migration-plan", "双写回填", "--rollback-plan", "回滚脚本",
                                          slug="data-mig", title="数据迁移 Feature")
        text = (fdir2 / "FEATURE.md").read_text(encoding="utf-8")
        self.assertIn("risk_overlay: L4", text)
        self.assertIn("ADR", text)  # 增加 ADR/迁移/回滚/复核
        self.walk_to_acceptance(fid2)
        run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                   "--feature-id", fid2, "--ac-id", "AC-01", "--result", "Passed",
                   "--evidence", "迁移演练通过")
        r = self.advance(fid2, "verified", "--knowledge-disposition", "not-needed: 测试",
                         expect=3)
        self.assertIn("L4", r.stdout)  # 缺数据处置说明
        self.advance(fid2, "verified", "--knowledge-disposition", "not-needed: 测试",
                     "--data-disposition", "复核完成：迁移回滚演练通过")

    def test_t22_t23_scope_change_not_silent(self):
        # 直接新增 AC（ac-set 指向不存在项）→ 拒绝：走 Scope Change
        r = run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                       "--feature-id", self.fid, "--ac-id", "AC-02", "--result", "Passed",
                       "--evidence", "x")
        self.assertEqual(r.returncode, 4)
        self.assertIn("Scope Change", r.stdout)
        # 不带重新确认 → 暂停
        r2 = run_script("feature_workflow.py", "scope-change", "--instance", self.instance,
                        "--feature-id", self.fid, "--impact", "新增验收项")
        self.assertEqual(r2.returncode, 3)
        # 正式 Scope Change：spec_version 递增 + 重新确认 + 新 AC 出现
        r3 = run_script("feature_workflow.py", "scope-change", "--instance", self.instance,
                        "--feature-id", self.fid, "--impact", "新增验收项",
                        "--reconfirm", "--add-ac", "AC-02|已登录|点击导出|文件下载成功|Yes| | ")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        import yaml
        raw = (self.fdir / "FEATURE.md").read_text(encoding="utf-8")
        fm_loaded = yaml.safe_load(re.match(r"^---\s*\n(.*?)\n---\s*\n", raw, re.S).group(1))
        self.assertEqual(str(fm_loaded["spec_version"]), "0.2")
        self.assertIn("AC-02", raw)

    def test_t24_task_done_requires_evidence(self):
        r = run_script("feature_workflow.py", "task-update", "--instance", self.instance,
                       "--feature-id", self.fid, "--task-id", "FE-01", "--status", "done",
                       "--result", "Not Run")
        self.assertEqual(r.returncode, 4)
        self.assertIn("真实测试证据", r.stdout)
        r2 = run_script("feature_workflow.py", "task-update", "--instance", self.instance,
                        "--feature-id", self.fid, "--task-id", "FE-01", "--status", "done",
                        "--result", "Passed", "--evidence", "npm test 全绿 报告路径")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_t33_cancel_requires_reason(self):
        r = self.advance(self.fid, "cancelled", expect=3)
        self.assertIn("cancel_reason", r.stdout)
        self.advance(self.fid, "cancelled", "--cancel-reason", "需求方正式取消该功能",
                     "--impact-disposition", "无代码合入，已通知测试")

    def test_t25_archive_pending_not_verified(self):
        fid3, fdir3 = self.create_feature(slug="hist", title="历史遗留 Feature 归档")
        self.walk_to_acceptance(fid3)  # 未执行 AC（Not Run）
        self.advance(fid3, "archived", "--closeout-done")
        fm = (fdir3 / "FEATURE.md").read_text(encoding="utf-8")
        self.assertIn("lifecycle_status: archived", fm)
        self.assertIn("verification: pending", fm)  # 归档 ≠ Verified


class TestReleaseAndCloseout(B06TestBase):
    """FEAT-T30/T31/T32。"""

    def setUp(self):
        super().setUp()
        self.fid, self.fdir = self.create_feature("--path", "cross-component",
                                                  slug="full-flow", title="完整交付流程 Feature")

    def _to_verified(self):
        self.advance(self.fid, "discovery")
        self.advance(self.fid, "designed", "--rules-confirmed", "--design-note", "设计")
        self.advance(self.fid, "ready", "--ac-confirmed")
        self.advance(self.fid, "in_development")
        self.advance(self.fid, "integrating")
        r = run_script("feature_workflow.py", "integration", "--instance", self.instance,
                       "--feature-id", self.fid, "--scenario", "联调主流程",
                       "--command", "e2e-run", "--result", "Passed", "--evidence", "e2e 日志")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.advance(self.fid, "acceptance_testing", "--has-integration")
        run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                   "--feature-id", self.fid, "--ac-id", "AC-01", "--result", "Passed",
                   "--evidence", "验收报告")
        self.advance(self.fid, "verified", "--knowledge-disposition", "not-needed: 无新知识",
                     "--has-integration")

    def test_release_requires_real_record(self):
        self._to_verified()
        r = self.advance(self.fid, "released", "--release-version", "v1.0.0", expect=3)  # 缺 smoke/rollback
        self.assertIn("smoke", r.stdout)
        self.advance(self.fid, "released", "--release-version", "v1.0.0",
                     "--smoke-result", "Passed", "--rollback-doc", "回滚手册 v1")

    def test_t30_closeout_three_branches(self):
        r1 = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                        "--feature-id", self.fid, "--finding", "可复用经验",
                        "--reusable", "--claim-clear", "--reuse-value",
                        "--evidence-complete", "--scope-clear", "--owner-unique",
                        "--no-new-policy")
        self.assertEqual(r1.returncode, 0)
        self.assertIn("canonical_updated", r1.stdout)
        r2 = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                        "--feature-id", self.fid, "--finding", "待验证经验",
                        "--reusable", "--claim-clear", "--reuse-value",
                        "--cannot-enter-canonical")
        self.assertIn("candidate_proposed", r2.stdout)
        r3 = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                        "--feature-id", self.fid, "--finding", "一次性交付")
        self.assertIn("no_new_reusable_knowledge", r3.stdout)

    def test_t31_index_projection_mismatch_detected(self):
        self._to_verified()
        idx = self.instance / "state" / "ACTIVE-FEATURES.md"
        self.assertTrue(idx.exists())
        self.assertIn(self.fid, idx.read_text(encoding="utf-8"))
        # 手工篡改投影 → Checker 发现不一致
        idx.write_text(idx.read_text(encoding="utf-8").replace(self.fid, "FEAT-DEMO-999"),
                       encoding="utf-8")
        r = run_script("feature_workflow.py", "check", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不一致", r.stdout)

    def test_t32_multi_agent_coordination(self):
        tasks_text = (self.fdir / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("coordinator: coord-x", tasks_text)  # Coordinator 管状态
        fm_text = (self.fdir / "FEATURE.md").read_text(encoding="utf-8")
        self.assertIn("coordinator: coord-x", fm_text)
        # 两侧任务分属不同 Workstream 与 Owner
        self.advance(self.fid, "discovery")
        self.advance(self.fid, "designed", "--rules-confirmed", "--design-note", "设计")
        r = run_script("feature_workflow.py", "task-update", "--instance", self.instance,
                       "--feature-id", self.fid, "--task-id", "BE-01", "--owner", "agent-be")
        self.assertEqual(r.returncode, 0)
        r = run_script("feature_workflow.py", "task-update", "--instance", self.instance,
                       "--feature-id", self.fid, "--task-id", "FE-01", "--owner", "agent-fe")
        self.assertEqual(r.returncode, 0)
        tasks_text = (self.fdir / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("agent-be", tasks_text)
        self.assertIn("agent-fe", tasks_text)


class TestScopeChangeAddAc(B06TestBase):
    """PKS-FEATURE-SCOPE-CHANGE-ADD-AC-DEFAULT-001：--add-ac 默认值缺陷回归。

    Test A 不传 --add-ac：不新增 AC、无占位行、Change Log 无「新增 AC」；
    Test B 显式 --add-ac：仅新增指定 AC，字段正确、默认 Not Run、Change Log 含「新增 AC-02」；
    Test C 连续两次不传 --add-ac：两次都不产生占位 AC，spec_version 逐次递增；
    Test D AC 完整性：表格格式正确、原有 AC 不丢、无重复 AC、Checker 正常读取。
    """

    def setUp(self):
        super().setUp()
        self.fid, self.fdir = self.create_feature(slug="scope-ac-default",
                                                   title="Scope Change 验收默认值")

    def _feature_text(self):
        return (self.fdir / "FEATURE.md").read_text(encoding="utf-8")

    def _ac_section(self, text):
        m = re.search(r"## Acceptance criteria\n(.*?)(?=\n## |\Z)", text, re.S)
        return m.group(1) if m else ""

    def _ac_ids(self, text):
        return re.findall(r"^\| (AC-\d+) \|", self._ac_section(text), re.M)

    def _spec_version(self, text):
        import yaml
        raw = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S).group(1)
        return str(yaml.safe_load(raw)["spec_version"])

    def _scope_change(self, *extra):
        return run_script("feature_workflow.py", "scope-change", "--instance", self.instance,
                          "--feature-id", self.fid, "--impact", "调整需求范围",
                          "--reconfirm", *extra)

    def test_a_no_add_ac_does_not_insert_placeholder(self):
        before = self._feature_text()
        before_ids = self._ac_ids(before)
        self.assertEqual(before_ids, ["AC-01"])
        r = self._scope_change()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = self._feature_text()
        # 无新增 AC、无占位 AC-02
        self.assertEqual(self._ac_ids(after), before_ids)
        self.assertNotIn("AC-02", after)
        self.assertNotIn("| AC-02 |", after)
        # spec_version 递增；影响分析与重新确认写入
        self.assertEqual(self._spec_version(after), "0.2")
        self.assertIn("调整需求范围", after)
        cl = after.split("## Change log", 1)[1]
        self.assertIn("Scope Change v0.2", cl)
        self.assertNotIn("新增 AC", cl)
        self.assertNotIn("新增", cl)

    def test_b_explicit_add_ac_inserts_only_given_ac(self):
        before = self._feature_text()
        ac01_row = next(l for l in before.splitlines() if l.startswith("| AC-01 |"))
        r = self._scope_change("--add-ac", "AC-02|用户已登录|访问目标页面|显示对应内容|Yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = self._feature_text()
        self.assertEqual(self._ac_ids(after), ["AC-01", "AC-02"])
        self.assertIn("| AC-02 | 用户已登录 | 访问目标页面 | 显示对应内容 | Yes | Not Run | — |", after)
        # 原有 AC-01 保持不变
        self.assertIn(ac01_row, after)
        self.assertEqual(self._spec_version(after), "0.2")
        cl = after.split("## Change log", 1)[1]
        self.assertIn("新增 AC-02", cl)

    def test_c_repeated_without_add_ac_never_creates_placeholder(self):
        before = self._feature_text()
        before_ids = self._ac_ids(before)
        r1 = self._scope_change()
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        after1 = self._feature_text()
        self.assertEqual(self._spec_version(after1), "0.2")
        self.assertEqual(self._ac_ids(after1), before_ids)
        r2 = self._scope_change()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        after2 = self._feature_text()
        self.assertEqual(self._spec_version(after2), "0.3")
        self.assertEqual(self._ac_ids(after2), before_ids)
        self.assertNotIn("AC-02", after2)
        cl = after2.split("## Change log", 1)[1]
        self.assertIn("Scope Change v0.2", cl)
        self.assertIn("Scope Change v0.3", cl)
        self.assertNotIn("新增 AC", cl)

    def test_d_ac_table_integrity_and_checker_read(self):
        r = self._scope_change()  # 无 --add-ac 的 Scope Change 后检查 AC 完整性
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self._feature_text()
        ids = self._ac_ids(text)
        self.assertEqual(len(ids), len(set(ids)), "出现重复 AC ID")
        self.assertEqual(ids, ["AC-01"])
        # 每条 AC 行 7 列：AC ID | Given | When | Then | Mandatory | Result | Evidence
        for line in self._ac_section(text).splitlines():
            if re.match(r"^\| AC-\d+ \|", line):
                cells = [c.strip() for c in line.strip("|").split("|")]
                self.assertEqual(len(cells), 7, f"AC 行格式异常: {line}")
                self.assertEqual(cells[5], "Not Run")
        # Checker 能正常读取（无 Failed；按既有流程先重建索引）
        run_script("feature_workflow.py", "index", "--instance", self.instance)
        rc = run_script("feature_workflow.py", "check", "--instance", self.instance)
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        self.assertIn("failures: 0", rc.stdout)


class TestSharedRules(unittest.TestCase):
    """FEAT-T35/T36：DeepSeek/GLM 共用同一机器协议（静态约束）。"""

    def test_t35_t36_single_shared_rules_no_model_copy(self):
        core = PRODUCT_ROOT / "core" / "agent-system" / "KNOWLEDGE-LIFECYCLE.md"
        self.assertTrue(core.exists())
        for pat in ("*DEEPSEEK*", "*GLM*", "*deepseek*"):
            self.assertEqual(list((PRODUCT_ROOT / "core").rglob(pat)), [])
        # Feature Schema 枚举保持英文机器协议
        schema = json.loads((PRODUCT_ROOT / "schemas" / "feature.schema.json").read_text(encoding="utf-8"))
        enum = schema["properties"]["lifecycle_status"]["enum"]
        self.assertEqual(enum, ["draft", "discovery", "designed", "ready", "in_development",
                                "integrating", "acceptance_testing", "verified", "released",
                                "archived", "cancelled"])


if __name__ == "__main__":
    unittest.main()
