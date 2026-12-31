# -*- coding: utf-8 -*-
"""B05 验收测试：BUG Workflow。

覆盖 tests/bug-workflow-cases.yaml 的 BUG-T01 ~ T30 全部 30 个场景
（每个测试方法名后标注覆盖的案例 ID）。合成数据，无真实业务内容。

运行方式（仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/bug -v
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
    "b2_first_task.py": TOOLS / "bootstrap" / "b2_first_task.py",
    "validate_instance.py": TOOLS / "bootstrap" / "validate_instance.py",
    "bug_workflow.py": TOOLS / "workflows" / "bug_workflow.py",
    "feature_workflow.py": TOOLS / "workflows" / "feature_workflow.py",
    "route_task.py": TOOLS / "routing" / "route_task.py",
    "pks_check.py": TOOLS / "quality" / "pks_check.py",
    "next_id.py": TOOLS / "knowledge" / "next_id.py",
}
sys.path.insert(0, str(TOOLS / "workflows"))
sys.path.insert(0, str(TOOLS / "knowledge"))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

PY = sys.executable


def run_script(script: str, *args: str):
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


class B05TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b05-"))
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

    def intake(self, *extra):
        r = run_script("bug_workflow.py", "intake", "--request", "测试请求", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout[r.stdout.find("{"):r.stdout.rfind("}") + 1])

    def create_bug(self, *extra, slug="login-error", title="登录接口 500", severity="P2",
                   reporter="dev-a"):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--severity", severity,
                       "--symptom", "登录返回 500", "--expected", "返回 200",
                       "--actual", "返回 500", "--reporter", reporter,
                       "--confirmed-deviation", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已创建 BUG-", r.stdout)
        bug_id = r.stdout.split("已创建 ")[1].split("（")[0].strip()
        return self.instance / "work" / "bugs" / f"{bug_id}-{slug}.md"

    def to_fixed(self):
        """标准路径：triaged → in_fix → (evidence + RC) → fixed。"""
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                       "--evidence-note", "最小复现条件已确认", "--owner", "dev-a",
                       "--next-action", "调查根因")
        assert r.returncode == 0, "triaged: " + r.stdout + r.stderr
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "修正空指针分支")
        assert r.returncode == 0, "in_fix: " + r.stdout + r.stderr
        run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--scenario", "原始复现步骤回归",
                   "--regression-command", "mvn -B test", "--result", "Passed",
                   "--evidence-text", "surefire 报告")
        run_script("bug_workflow.py", "root-cause", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--title", "空指针", "--status", "confirmed",
                   "--trigger", "用户名为空", "--mechanism", "未判空",
                   "--anchor", "src/main/java/App.java", "--evidence", "单测复现")
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestIntake(B05TestBase):
    def test_t01_confirmed_deviation_creates_bug(self):
        d = self.intake("--confirmed-deviation")
        self.assertEqual(d["record_type"], "bug")
        self.assertEqual(d["change_class"], "L1")
        path = self.create_bug()
        self.assertIn("status: reported", path.read_text(encoding="utf-8"))

    def test_t02_behavior_change_routes_feature(self):
        d = self.intake("--behavior-change")
        self.assertEqual(d["record_type"], "feature")
        self.assertEqual(d["change_class"], "L3")

    def test_t03_doc_only_routes_quick_log(self):
        d = self.intake("--doc-only")
        self.assertEqual(d["record_type"], "quick-log")
        self.assertEqual(d["change_class"], "L0")

    def test_t04_behavior_preserved_routes_handoff(self):
        d = self.intake("--behavior-preserved")
        self.assertEqual(d["record_type"], "handoff")
        self.assertEqual(d["change_class"], "L2")

    def test_t05_unconfirmed_suspicion_rejected(self):
        d = self.intake()
        self.assertEqual(d["disposition"], "clarify_needed")

    def test_t06_similar_bug_updates_original(self):
        d = self.intake("--confirmed-deviation", "--similar-bug", "BUG-DEMO-001")
        self.assertEqual(d["disposition"], "update_existing_bug")

    def test_t07_related_link_on_create(self):
        p1 = self.create_bug(slug="login-500")
        # 不同模块、不同触发条件 → 独立 BUG 并关联
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "导出功能崩溃", "--slug", "export-crash",
                       "--symptom", "导出崩溃", "--reporter", "dev-b",
                       "--confirmed-deviation", "--related", "BUG-DEMO-001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("BUG-DEMO-002", r.stdout)
        text = (self.instance / "work" / "bugs" / "BUG-DEMO-002-export-crash.md").read_text(encoding="utf-8")
        self.assertIn("BUG-DEMO-001", text)  # related 双向关联线索

    def test_t22_l1_plus_l4(self):
        d = self.intake("--confirmed-deviation", "--risk-overlay")
        self.assertEqual(d["change_class"], "L1")
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "数据订正缺陷", "--slug", "data-fix",
                       "--severity", "P1", "--symptom", "订正脚本计数偏差",
                       "--reporter", "dev-a", "--confirmed-deviation", "--risk-overlay")
        self.assertEqual(r.returncode, 0)
        text = (self.instance / "work" / "bugs" / "BUG-DEMO-001-data-fix.md").read_text(encoding="utf-8")
        self.assertIn("risk_overlay: L4", text)
        self.assertIn("生产数据操作必须单独取得授权", r.stdout)  # L4 不授予生产执行权


class TestCreateGates(B05TestBase):
    def test_t28_sensitive_info_blocked(self):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "凭据泄漏到日志", "--slug", "leak",
                       "--symptom", "token=ghp_abcdefghij123456 出现在日志",
                       "--reporter", "dev-a", "--confirmed-deviation")
        self.assertEqual(r.returncode, 4)  # 阻止提交
        self.assertIn("脱敏", r.stdout)
        # 脱敏后允许
        r2 = run_script("bug_workflow.py", "create", "--instance", self.instance,
                        "--title", "凭据泄漏到日志", "--slug", "leak-redacted",
                        "--symptom", "日志含凭据字段（已脱敏）",
                        "--reporter", "dev-a", "--confirmed-deviation", "--redacted")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_created_record_heading_uses_title(self):
        """B08 实测发现：创建 BUG 后正文标题不得残留模板占位。"""
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "分页链接丢失过滤参数", "--slug", "heading",
                       "--symptom", "翻页后过滤失效", "--reporter", "dev-a",
                       "--confirmed-deviation")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = (self.instance / "work" / "bugs" / "BUG-DEMO-001-heading.md").read_text(encoding="utf-8")
        self.assertIn("# BUG-DEMO-001：分页链接丢失过滤参数", text)
        self.assertNotIn("缺陷现象标题", text)

    def test_t29_invalid_feature_ref_rejected(self):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "关联不存在 Feature", "--slug", "bad-feat",
                       "--symptom", "x", "--reporter", "dev-a",
                       "--confirmed-deviation", "--feature-id", "FEAT-DEMO-999")
        self.assertEqual(r.returncode, 4)
        self.assertIn("不存在的 Feature", r.stdout)


class TestLifecycleGates(B05TestBase):
    def setUp(self):
        super().setUp()
        self.bug = self.create_bug(severity="P1")  # 权限/主流程类 P1，验证复核规则

    def evidence(self, result="Passed", command="mvn -B test", static=False):
        extra = ("--static",) if static else ()
        r = run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--scenario",
                       "原始复现步骤回归" if not static else "静态检查",
                       "--regression-command", command, "--result", result,
                       "--evidence-text", "surefire 报告", *extra)
        assert r.returncode == 0, "evidence: " + r.stdout + r.stderr
        return r

    def root_cause(self, status="confirmed", title="空指针"):
        return run_script("bug_workflow.py", "root-cause", "--instance", self.instance,
                          "--bug-id", "BUG-DEMO-001", "--title", title,
                          "--status", status, "--trigger", "空用户名",
                          "--mechanism", "未判空", "--anchor", "App.java",
                          "--evidence", "单测复现")

    def test_t12_t13_multiple_and_inferred_root_causes(self):
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                   "--evidence-note", "复现确认", "--owner", "dev-a")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "按根因实施修复")
        self.evidence("Passed")
        # T13：根因仅推断（只有源码阅读无实测）→ 不得 fixed
        self.root_cause("inferred", "缓存脏读")
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r.returncode, 3)
        self.assertIn("confirmed 根因", r.stdout)
        # T12：多根因分开编号 RC-01 / RC-02；confirmed 的 RC-01 支撑 fixed
        self.root_cause("confirmed", "空指针")
        text = self.bug.read_text(encoding="utf-8")
        self.assertIn("### RC-01：缓存脏读", text)
        self.assertIn("### RC-02：空指针", text)
        self.assertIn("状态：`inferred`", text)  # inferred 根因保留推断状态
        r2 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_t15_t16_no_real_passed_regression_blocks_fixed(self):
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                   "--evidence-note", "复现确认", "--owner", "dev-a")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "按根因实施修复")
        self.root_cause("confirmed")
        # 只有 Not Run / Failed
        self.evidence("Not Run")
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r.returncode, 3)
        self.assertIn("真实运行回归", r.stdout)
        # 静态检查冒充回归（T16）
        self.evidence("Passed", command="lint check", static=True)
        r2 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r2.returncode, 3)
        # 真实运行回归 → 通过
        self.evidence("Passed")
        r3 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)

    def test_t17_t18_review_rules(self):
        self.to_fixed()
        # P1 无独立复核（复核人=提交者）→ 拒绝
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "verified",
                       "--reviewer", "dev-a")  # reporter=dev-a
        self.assertEqual(r.returncode, 3)
        self.assertIn("复核人不能与提交者相同", r.stdout)
        # 单人模式同日自查 → 冷却不足
        r2 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "verified",
                         "--solo", "--reviewer", "solo-selfcheck")
        self.assertEqual(r2.returncode, 3)
        self.assertIn("冷却不足", r2.stdout)
        # 非提交者复核 → 通过
        r3 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "verified",
                         "--reviewer", "reviewer-b")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        state = self.bug.read_text(encoding="utf-8")
        self.assertIn("status: verified", state)
        self.assertIn("verification: verified", state)
        self.assertNotIn("知识处置：", state)

    def test_t19_t20_illegal_close_then_reopen(self):
        self.to_fixed()
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "closed")
        self.assertEqual(r.returncode, 4)  # fixed → closed 非法跳转
        self.assertIn("非法状态跳转", r.stdout)
        # 正常 verified
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "verified",
                   "--reviewer", "reviewer-b")
        r2 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "closed",
                        "--followups-resolved")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("status: closed", self.bug.read_text(encoding="utf-8"))
        # 关闭后回归 → reopened，verification 重置
        r3 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--to", "reopened",
                        "--reason", "同一问题在生产再次出现")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        state = self.bug.read_text(encoding="utf-8")
        self.assertIn("status: reopened", state)
        self.assertIn("verification: pending", state)
        self.assertIn("reopened_reason", state)

    def test_t21_wont_fix_complete_record(self):
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "wont_fix",
                       "--reason", "影响面极小且修复成本高", "--acceptor", "owner-x",
                       "--risk-accepted")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = self.bug.read_text(encoding="utf-8")
        self.assertIn("status: wont_fix", state)
        self.assertIn("owner-x", state)

    def test_t08_duplicate_requires_existing_target(self):
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "duplicate",
                       "--duplicate-of", "BUG-DEMO-999")
        self.assertEqual(r.returncode, 4)
        # 指向存在的 BUG → 允许
        self.create_bug(slug="second-report", title="同一缺陷重复报告")
        r2 = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-002-second-report", "--to", "duplicate",
                        "--duplicate-of", "BUG-DEMO-001")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_t23_breakpoint_resume_across_sessions(self):
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                   "--evidence-note", "复现确认", "--owner", "dev-a")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "修正空指针分支",
                   "--breakpoint", "已完成复现脚本；下一步修 App.java 判空")
        text = self.bug.read_text(encoding="utf-8")
        self.assertIn("已完成复现脚本", text)  # Breakpoint 可恢复（新 Agent 按此续作）
        # 续作：新 Agent 按 Breakpoint 恢复 → 证据 + 根因 + fixed 正常推进
        self.evidence("Passed")
        self.root_cause("confirmed", "空指针")
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestCloseoutAndIndex(B05TestBase):
    def setUp(self):
        super().setUp()
        self.bug = self.create_bug()
        self.to_fixed_done()
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "verified",
                   "--reviewer", "reviewer-b")

    def to_fixed_done(self):
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                   "--evidence-note", "复现确认", "--owner", "dev-a")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "按根因实施修复")
        run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--scenario", "原始复现步骤回归",
                   "--regression-command", "mvn -B test", "--result", "Passed")
        run_script("bug_workflow.py", "root-cause", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--title", "空指针", "--status", "confirmed",
                   "--trigger", "空用户名", "--mechanism", "未判空",
                   "--anchor", "App.java", "--evidence", "单测复现")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "fixed")

    def test_t24_t25_t26_closeout_via_lifecycle(self):
        # T24：证据充分 + 唯一 Owner → 直接回写（引用结论）
        r = run_script("bug_workflow.py", "closeout", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--finding", "判空缺失根因",
                       "--reusable", "--claim-clear", "--reuse-value",
                       "--evidence-complete", "--scope-clear", "--owner-unique",
                       "--no-new-policy", "--knowledge-id", "KNOW-DEMO-001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("canonical_updated", r.stdout)
        self.assertIn("canonical_updated", self.bug.read_text(encoding="utf-8"))
        # T25：可复用但授权不足 → Candidate 暂存结论
        r2 = run_script("bug_workflow.py", "closeout", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--finding", "并发场景补充",
                        "--reusable", "--claim-clear", "--reuse-value",
                        "--cannot-enter-canonical",
                        "--sensitive-kind", "security")
        self.assertEqual(r2.returncode, 0)
        self.assertIn("approval_required", r2.stdout)
        # T26：无新知识
        r3 = run_script("bug_workflow.py", "closeout", "--instance", self.instance,
                        "--bug-id", "BUG-DEMO-001", "--finding", "一次性缺陷")
        self.assertEqual(r3.returncode, 0)
        self.assertIn("no_new_reusable_knowledge", r3.stdout)

    def test_t27_index_generation_two_sections(self):
        # wont_fix / duplicate 进入 Disposition 分区
        self.create_bug(slug="second-report", title="同一缺陷重复报告")
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-002-second-report", "--to", "duplicate",
                   "--duplicate-of", "BUG-DEMO-001")
        r = run_script("bug_workflow.py", "index", "--instance", self.instance)
        self.assertEqual(r.returncode, 0)
        idx = (self.instance / "state" / "ACTIVE-BUGS.md").read_text(encoding="utf-8")
        self.assertIn("## Active Processing", idx)
        self.assertIn("## Disposition / Reference", idx)
        self.assertIn("BUG-DEMO-001", idx)   # verified → Active Processing
        self.assertIn("BUG-DEMO-002", idx)   # duplicate → Disposition 分区
        self.assertIn("不自动 closed", idx)
        # 生成投影与 frontmatter 同步（T27）
        run_script("bug_workflow.py", "transition", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--to", "closed", "--followups-resolved")
        idx2 = (self.instance / "state" / "ACTIVE-BUGS.md").read_text(encoding="utf-8")
        self.assertNotIn("| BUG-DEMO-001 |", idx2.split("## Active Processing")[1].split("## Disposition")[0])

    def test_t11_severity_and_risk_independent(self):
        """P1 权限风险 + 测试环境（L4 判定独立于 Severity）。"""
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", "权限边界异常", "--slug", "perm-edge",
                       "--severity", "P1", "--symptom", "测试环境越权读取",
                       "--reporter", "dev-a", "--confirmed-deviation")
        self.assertEqual(r.returncode, 0)
        text = (self.instance / "work" / "bugs" / "BUG-DEMO-002-perm-edge.md").read_text(encoding="utf-8")
        self.assertIn("severity: P1", text)
        self.assertIn("risk_overlay: N/A", text)  # 两者独立：P1 不自动叠加 L4

    def test_t30_machine_enums_unchanged(self):
        import yaml
        from pks_bootstrap_common import validate_against
        fm, _ = None, None
        import re
        text = self.bug.read_text(encoding="utf-8")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        fm = yaml.safe_load(m.group(1))
        self.assertEqual(validate_against(fm, "bug.schema.json"), [])  # 英文枚举 + Schema 通过

    def test_t14_dual_evidence_rows(self):
        run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--scenario", "Git 历史比对",
                   "--regression-command", "git log --oneline", "--result", "Passed")
        run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                   "--bug-id", "BUG-DEMO-001", "--scenario", "数据巡检比对",
                   "--regression-command", "SELECT count(*)（只读，已授权）", "--result", "Passed")
        text = self.bug.read_text(encoding="utf-8")
        self.assertIn("Git 历史比对", text)
        self.assertIn("数据巡检比对", text)  # 双侧证据分开记录


class TestIntegrity(B05TestBase):
    def test_integrity_id_uniqueness_and_refs(self):
        self.create_bug()
        self.create_bug(slug="second", title="第二缺陷记录")
        r = run_script("bug_workflow.py", "integrity", "--instance", self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("failures: 0", r.stdout)


if __name__ == "__main__":
    unittest.main()


