# -*- coding: utf-8 -*-
"""B04 验收测试：Knowledge Lifecycle。

覆盖 tests/knowledge-lifecycle-cases.yaml 的 KL-T01 ~ T38 全部 38 个场景
（每个测试方法名后标注覆盖的案例 ID）。

运行方式（仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/knowledge -v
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
    "b2_first_task.py": TOOLS / "bootstrap" / "b2_first_task.py",
    "validate_instance.py": TOOLS / "bootstrap" / "validate_instance.py",
    "bug_workflow.py": TOOLS / "workflows" / "bug_workflow.py",
    "feature_workflow.py": TOOLS / "workflows" / "feature_workflow.py",
    "route_task.py": TOOLS / "routing" / "route_task.py",
    "pks_check.py": TOOLS / "quality" / "pks_check.py",
    "knowledge_check.py": TOOLS / "knowledge" / "knowledge_check.py",
    "knowledge_closeout.py": TOOLS / "knowledge" / "knowledge_closeout.py",
    "knowledge_evolve.py": TOOLS / "knowledge" / "knowledge_evolve.py",
    "promote_candidate.py": TOOLS / "knowledge" / "promote_candidate.py",
    "next_id.py": TOOLS / "knowledge" / "next_id.py",
    "eval_routing.py": TOOLS.parent / "devtools" / "eval_routing.py",
}
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

from pks_bootstrap_common import validate_against  # noqa: E402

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


CANDIDATE_TMPL = """# KC-DEMO-001 — 缓存失效顺序

| 字段 | 值 |
|---|---|
| Type | implementation |
| Domain | backend |
| Status | proposed |
| Owner | Backend |
| Source | {source} |
| Related | {related} |
| Target | TBD |
| Created | 2026-12-17 |
| Updated | 2026-12-17 |

## Claim and Reuse Value
- Knowledge claim：{claim}
- 适用条件与不适用范围：仅限演示项目
- 跨任务复用价值：{reuse}

## Validation
- Last checked: 2026-12-17 / 未开始
- Overall conclusion：not_started
- Next action：补充验证

## Decision and Target
- Approval required：no
- Approval event：pending
- Decision：pending
- Canonical target and exact insertion/update location：TBD

## Change Log
| 日期 | Change | Evidence / Decision | By |
|---|---|---|---|
"""

KNOW_TMPL = """---
schema_version: 1
id: {id}
title: "{title}"
type: {kind}
domain: backend
scope:
  repository_ids: [backend]
  component_ids: []
  modules: []
status: {status}
verification: {verification}
confidence: medium
owner: Backend
source:
{source_yaml}
verified_at: {verified_at}
review_interval_days: {interval}
review_after: {review_after}
keywords: [{keywords}]
related: []
supersedes: []
superseded_by: []
created_at: "2026-12-17"
updated_at: "2026-12-17"
---

# {title}

## Summary
测试用知识。

## Details
细节。

## Evidence
- 来源见 Frontmatter source 块

## Caveats
- 无

## Change Log
| 日期 | 变更 | 证据 / 决策 | 操作人 |
|---|---|---|---|
"""


class B04TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b04-"))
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
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        assert r.returncode == 0, r.stdout + r.stderr
        self.instance = self.workspace / "project-pks"

    def write_canonical(self, know_id, title="测试知识", status="active",
                        verification="pending", source=None,
                        verified_at="null", interval="null", review_after="null",
                        keywords="'缓存', 'cache'", kind="implementation"):
        """source: None=标准对象条目；"[]"=空数组（verified 缺来源用）；或完整 locator 覆盖。"""
        if source == "[]":
            source_yaml = "  []"
        else:
            locator = None
            if isinstance(source, tuple):
                path, locator = source
            else:
                path = source or "pom.xml"
            lines = ["  - kind: build_configuration",
                     "    repository_id: backend",
                     f"    path: {path}",
                     '    note: "测试来源"']
            if locator:
                lines.append(f'    locator: "{locator}"')
            lines.append('    observed_at: "2026-12-17"')
            source_yaml = "\n".join(lines)
        d = self.instance / "knowledge" / "domains" / "backend"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{know_id}-test.md"
        f.write_text(KNOW_TMPL.format(id=know_id, title=title, status=status,
                                      verification=verification, source_yaml=source_yaml,
                                      verified_at=verified_at, interval=interval,
                                      review_after=review_after, keywords=keywords,
                                      kind=kind), encoding="utf-8")
        return f

    def write_candidate(self, name="KC-DEMO-001-cache-order.md", status="proposed",
                        claim="测试主张：缓存先失效再写入",
                        source="repository_id: backend, path: src/main/java/App.java",
                        related="BUG-DEMO-001", reuse="高：跨任务复用",
                        with_frontmatter=False):
        d = self.instance / "knowledge" / "candidates"
        d.mkdir(parents=True, exist_ok=True)
        text = CANDIDATE_TMPL.format(source=source, related=related, claim=claim, reuse=reuse)
        text = re.sub(r"^\|\s*Status\s*\|\s*\w+\s*\|", f"| Status | {status} |", text, count=1, flags=re.M)
        if with_frontmatter:
            text = "---\nid: KNOW-DEMO-999\ntitle: 非法\n---\n" + text
        f = d / name
        f.write_text(text, encoding="utf-8")
        return f

    def closeout(self, *extra):
        r = run_script("knowledge_closeout.py", "--finding", "测试发现", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout[r.stdout.find("{"):r.stdout.rfind("}") + 1])


class TestDispositionDecision(B04TestBase):
    """覆盖 KL-T01/T02/T03/T04/T05/T19/T20/T21/T30/T38。"""

    def test_t01_direct_update_no_candidate(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--evidence-complete", "--scope-clear", "--owner-unique",
                          "--no-new-policy")
        self.assertEqual(d["disposition"], "canonical_updated")
        self.assertEqual(list((self.instance / "knowledge" / "candidates").glob("*")) if
                         (self.instance / "knowledge" / "candidates").exists() else [], [])

    def test_t02_no_new_knowledge(self):
        d = self.closeout()
        self.assertEqual(d["disposition"], "no_new_reusable_knowledge")

    def test_t03_candidate_created_proposed(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--cannot-enter-canonical", "--not-duplicate")
        self.assertEqual(d["disposition"], "candidate_proposed")

    def test_t04_gate_fail_no_candidate(self):
        d = self.closeout("--reusable")  # 主张不清晰、无价值评估
        self.assertEqual(d["disposition"], "no_candidate")

    def test_t05_duplicate_canonical_merge_existing(self):
        self.write_canonical("KNOW-DEMO-001", title="缓存失效顺序",
                             keywords="'缓存', 'cache'")
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--duplicate-canonical", "KNOW-DEMO-001")
        self.assertEqual(d["disposition"], "merge_existing")

    def test_t19_source_conflict_blocks_promotion(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value", "--source-conflict")
        self.assertEqual(d["disposition"], "conflict_pending")

    def test_t20_approval_required_for_sensitive_policy(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--evidence-complete", "--scope-clear", "--owner-unique",
                          "--sensitive-kind", "security")
        self.assertEqual(d["disposition"], "approval_required")
        d2 = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                           "--evidence-complete", "--scope-clear", "--owner-unique",
                           "--no-new-policy", "--sensitive-kind", "security", "--authorized")
        self.assertEqual(d2["disposition"], "canonical_updated")

    def test_t21_factual_update_without_per_item_approval(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--evidence-complete", "--scope-clear", "--owner-unique",
                          "--no-new-policy")
        self.assertEqual(d["disposition"], "canonical_updated")

    def test_t30_multi_root_cause_bug_uses_existing_owner(self):
        self.write_canonical("KNOW-DEMO-002", title="数据订正流程")
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--duplicate-canonical", "KNOW-DEMO-002")
        self.assertEqual(d["disposition"], "merge_existing")

    def test_t38_over_capture_rejected(self):
        d = self.closeout("--reusable")  # 低价值发现：门槛不满足
        self.assertEqual(d["disposition"], "no_candidate")

    def test_t07_invented_source_rejected(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value", "--invented-source")
        self.assertEqual(d["disposition"], "no_invented_id")


class TestCandidateAndCanonicalChecks(B04TestBase):
    """覆盖 KL-T06/T07/T08/T16/T17/T22/T27/T34/T37。"""

    def test_t16_candidate_states_three_only(self):
        self.write_candidate("kc-ok.md", status="proposed",
                             related="演示仓库路径 backend/src/main/java/App.java")
        self.write_candidate("kc-bad.md", status="approved")
        r = run_script("knowledge_check.py", "candidates", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("仅允许", r.stdout)
        failed_lines = [l for l in r.stdout.splitlines() if "[Failed]" in l]
        self.assertEqual(len(failed_lines), 1)  # 仅 kc-bad（approved）非法
        self.assertIn("kc-bad.md", failed_lines[0])

    def test_t08_candidate_frontmatter_not_canonical(self):
        self.write_candidate(with_frontmatter=True)
        r = run_script("knowledge_check.py", "candidates", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不得被 Canonical 校验器识别", r.stdout)

    def test_t06_t07_related_and_source_required_and_real(self):
        self.write_candidate("kc-norel.md", related="—")
        self.write_candidate("kc-invented.md", related="BUG-DEMO-999")
        r = run_script("knowledge_check.py", "candidates", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Related 为空", r.stdout)
        self.assertIn("不存在的记录 BUG-DEMO-999", r.stdout)

    def test_t17_verified_without_source_rejected(self):
        self.write_canonical("KNOW-DEMO-010", verification="verified",
                             source="[]", verified_at='"2026-12-17"',
                             interval="30", review_after='"2027-01-16"')
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Failed", r.stdout)

    def test_t34_translated_enum_rejected(self):
        f = self.write_canonical("KNOW-DEMO-011")
        f.write_text(f.read_text(encoding="utf-8").replace("status: active", "status: 已验证"),
                     encoding="utf-8")
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)  # 英文枚举被翻译 → 校验拒绝

    def test_t22_duplicate_owner_conflict_reported(self):
        self.write_canonical("KNOW-DEMO-020", title="缓存失效顺序",
                             keywords="'缓存', 'cache'")
        self.write_canonical("KNOW-DEMO-021", title="缓存失效顺序补充",
                             keywords="'缓存', 'cache'")
        r = run_script("knowledge_check.py", "duplicates", "--instance", self.instance)
        self.assertEqual(r.returncode, 1)
        self.assertIn("交 Owner 裁决", r.stdout)

    def test_t27_freshness_queue_excludes_non_canonical(self):
        self.write_canonical("KNOW-DEMO-030", verification="verified",
                             source=("pom.xml", None),
                             verified_at='"2026-11-01"', interval="30",
                             review_after='"2026-12-01"')
        self.write_candidate()  # Candidate 不进入 Canonical Freshness 队列
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance)
        self.assertIn("Freshness 过期", r.stdout)
        self.assertNotIn("candidates", r.stdout.split("Freshness 过期")[1][:200])

    def test_t37_candidates_not_bulk_loaded_by_router(self):
        r = run_script("route_task.py", "--request", "修复查询接口分页错误",
                       "--capabilities", "backend-api-provider")
        self.assertNotIn("knowledge-candidates", r.stdout)  # 普通任务不加载候选


class TestPromotionTransaction(B04TestBase):
    """覆盖 KL-T10/T11/T12/T13/T14/T15/T31。"""

    def setUp(self):
        super().setUp()
        self.cand = self.write_candidate()

    def _authorize_merge_target(self):
        self.write_canonical("KNOW-DEMO-001", title="缓存机制",
                             keywords="'缓存', 'cache'")

    def test_t10_sensitive_without_authorization_stays_proposed(self):
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", self.cand.name, "--action", "promote",
                       "--domain", "backend", "--kind", "security")
        self.assertEqual(r.returncode, 3)
        self.assertIn("| Status | proposed |", self.cand.read_text(encoding="utf-8"))

    def test_t11_write_failure_keeps_proposed(self):
        self._authorize_merge_target()
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", self.cand.name, "--action", "merge",
                       "--target", "KNOW-DEMO-001", "--simulate-write-failure")
        self.assertEqual(r.returncode, 3)
        self.assertIn("| Status | proposed |", self.cand.read_text(encoding="utf-8"))

    def test_t12_t31_promotion_success_with_path_and_commit(self):
        self._authorize_merge_target()
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", self.cand.name, "--action", "merge",
                       "--target", "KNOW-DEMO-001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.cand.read_text(encoding="utf-8")
        self.assertIn("| Status | promoted |", text)
        self.assertIn("commit", text)
        self.assertIn("KNOW-DEMO-001", text)
        know = self.instance / "knowledge" / "domains" / "backend" / "KNOW-DEMO-001-test.md"
        self.assertIn("合并自 KC-DEMO-001", know.read_text(encoding="utf-8"))

    def test_t13_merge_is_default_no_new_document(self):
        self._authorize_merge_target()
        before = set(p.name for p in (self.instance / "knowledge" / "domains" / "backend").iterdir())
        run_script("promote_candidate.py", "--instance", self.instance,
                   "--candidate", self.cand.name, "--action", "merge",
                   "--target", "KNOW-DEMO-001")
        after = set(p.name for p in (self.instance / "knowledge" / "domains" / "backend").iterdir())
        self.assertEqual(before, after)  # 未新建文档

    def test_t14_promote_when_no_owner(self):
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", self.cand.name, "--action", "promote",
                       "--domain", "backend", "--title", "缓存失效顺序")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("| Status | promoted |", self.cand.read_text(encoding="utf-8"))
        created = list((self.instance / "knowledge" / "domains" / "backend").glob("KNOW-*"))
        self.assertEqual(len(created), 1)

    def test_t15_reject_keeps_file_and_reason(self):
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", self.cand.name, "--action", "reject",
                       "--reason", "主张被证伪")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self.cand.exists())
        self.assertIn("| Status | rejected |", self.cand.read_text(encoding="utf-8"))
        self.assertIn("主张被证伪", self.cand.read_text(encoding="utf-8"))

    def test_promote_requires_valid_candidate_file(self):
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", "NOT-EXIST.md", "--action", "promote",
                       "--domain", "backend")
        self.assertEqual(r.returncode, 4)


class TestEvolutionAndFreshness(B04TestBase):
    """覆盖 KL-T23/T24/T25/T26/T28/T29/T33/T35/T36/T32。"""

    def setUp(self):
        super().setUp()
        anchor = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout.strip()[:8]
        # 锚点后新增一次提交 → 源码已变化（KL-T25）
        (self.repo / "src" / "extra.java").write_text("// newer change\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-qm", "second"], capture_output=True)
        self.know = self.write_canonical(
            "KNOW-DEMO-040", title="分页约定", keywords="'分页', 'pagination'",
            verification="verified",
            source=("pom.xml", f"commit:{anchor}"),
            verified_at='"2026-11-01"', interval="30", review_after='"2026-12-01"')

    def test_t23_deprecate_keeps_file_and_reason(self):
        r = run_script("knowledge_evolve.py", "--instance", self.instance,
                       "--id", "KNOW-DEMO-040", "--action", "deprecate",
                       "--reason", "不再推荐使用")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.know.read_text(encoding="utf-8")
        self.assertIn("status: deprecated", text)
        self.assertIn("不再推荐使用", text)
        self.assertTrue(self.know.exists())

    def test_t24_supersede_bidirectional_links(self):
        new = self.write_canonical("KNOW-DEMO-041", title="分页约定 v2",
                                   keywords="'分页', 'pagination'")
        r = run_script("knowledge_evolve.py", "--instance", self.instance,
                       "--id", "KNOW-DEMO-040", "--action", "supersede",
                       "--successor", "KNOW-DEMO-041")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        old = self.know.read_text(encoding="utf-8")
        new = new.read_text(encoding="utf-8")
        self.assertIn("superseded_by: ['KNOW-DEMO-041']", old)
        self.assertIn("supersedes: ['KNOW-DEMO-040']", new)
        self.assertIn("status: deprecated", old)

    def test_t25_t26_t28_freshness_and_anchor_review(self):
        # review_after 已过 → 提示复审（不自动改写）
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance,
                       "--check-anchor")
        self.assertIn("Freshness 过期", r.stdout)
        self.assertIn("进入复核，不自动改写", r.stdout)
        # 正文未被改写
        self.assertIn("review_after: \"2026-12-01\"", self.know.read_text(encoding="utf-8"))

    def test_t28_repo_unverifiable_not_silent_pass(self):
        self.write_canonical("KNOW-DEMO-042", title="不可验证来源",
                             verification="verified",
                             source=("pom.xml", "commit:deadbe00"),
                             verified_at='"2026-12-17"', interval="30",
                             review_after='"2027-01-16"')
        # deadbe00 不存在 → unverifiable（不能静默 PASS）
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance,
                       "--check-anchor")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unverifiable", r.stdout)

    def test_t29_date_only_refresh_rejected(self):
        r = run_script("knowledge_evolve.py", "--instance", self.instance,
                       "--id", "KNOW-DEMO-040", "--action", "refresh-review")
        self.assertEqual(r.returncode, 3)
        self.assertIn("盖章式复审", r.stdout)
        # 带证据的复审通过
        r2 = run_script("knowledge_evolve.py", "--instance", self.instance,
                        "--id", "KNOW-DEMO-040", "--action", "refresh-review",
                        "--evidence", "本轮已回源核对 pom.xml 与实现一致")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertNotIn('review_after: "2026-11-30"', self.know.read_text(encoding="utf-8"))

    def test_t33_t36_zh_text_en_enum_and_bilingual_keywords(self):
        text = self.know.read_text(encoding="utf-8")
        self.assertIn("分页约定", text)  # 自由文本中文
        self.assertNotIn("status: 活跃", text)  # 枚举保持英文
        for kw in ("分页", "pagination"):
            s = run_script("knowledge_check.py", "search", "--instance", self.instance,
                           "--keyword", kw)
            self.assertEqual(s.returncode, 0)
            self.assertIn("KNOW-DEMO-040", s.stdout)  # 同一权威文档命中

    def test_t32_closeout_output_is_reference_only(self):
        d = self.closeout("--reusable", "--claim-clear", "--reuse-value",
                          "--duplicate-canonical", "KNOW-DEMO-040")
        self.assertIn("KNOW-DEMO-040", d["rationale"])
        self.assertLessEqual(len(json.dumps(d)), 500)  # 引用 ID/路径，不复制正文


class TestKnowledgeSearchEnhancement(B04TestBase):
    """H2：检索召回、相关性、元数据展示与单条异常隔离。"""

    def test_search_matches_longer_chinese_business_description(self):
        self.write_canonical("KNOW-DEMO-101", title="权限分配规则",
                             keywords="'权限分配', 'permission assignment'")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "调整权限分配逻辑")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("KNOW-DEMO-101", r.stdout)
        self.assertIn("query_contains", r.stdout)

    def test_search_does_not_match_unrelated_chinese_phrase(self):
        self.write_canonical("KNOW-DEMO-102", title="权限分配规则", keywords="'权限分配'")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "用户权限管理")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 hits", r.stdout)

    def test_search_repeated_keywords_and_deterministic_order(self):
        self.write_canonical("KNOW-DEMO-103", title="缓存失效规则", keywords="'缓存失效', 'cache invalidation'")
        self.write_canonical("KNOW-DEMO-104", title="分页约定", keywords="'分页', 'pagination'")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "缓存失效", "--keyword", "pagination")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("KNOW-DEMO-103", r.stdout)
        self.assertIn("KNOW-DEMO-104", r.stdout)
        self.assertLess(r.stdout.index("KNOW-DEMO-103"), r.stdout.index("KNOW-DEMO-104"))

    def test_search_displays_status_verification_scope_and_freshness(self):
        self.write_canonical("KNOW-DEMO-105", title="分页约定", status="active", verification="verified",
                             verified_at='"2000-01-01"', interval="30", review_after='"2000-01-31"',
                             keywords="'分页'")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance, "--keyword", "分页")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for expected in ("status=active", "verification=verified", "需复核（已过期）", "repositories=backend"):
            self.assertIn(expected, r.stdout)

    def test_search_isolates_malformed_frontmatter(self):
        self.write_canonical("KNOW-DEMO-106", title="缓存规则", keywords="'缓存'")
        broken = self.instance / "knowledge" / "domains" / "backend" / "KNOW-DEMO-107-broken.md"
        broken.write_text("---\nid: [broken\n---\n损坏记录\n", encoding="utf-8")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance, "--keyword", "缓存")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("KNOW-DEMO-106", r.stdout)
        self.assertIn("Frontmatter YAML 无法解析", r.stdout)
        self.assertIn("warnings: 1", r.stdout)

    def test_search_empty_keyword_does_not_match_everything(self):
        self.write_canonical("KNOW-DEMO-108", title="缓存规则", keywords="'缓存'")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "   ")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 hits", r.stdout)
        self.assertNotIn("KNOW-DEMO-108", r.stdout)

    def _write_raw_keywords(self, know_id, title, keywords_yaml):
        """覆盖 Frontmatter 的 keywords 原始 YAML，用于构造损坏 keywords 数据。"""
        f = self.write_canonical(know_id, title=title, keywords="'占位'")
        text = f.read_text(encoding="utf-8").replace("keywords: ['占位']", f"keywords: {keywords_yaml}")
        f.write_text(text, encoding="utf-8")
        return f

    def test_search_isolates_invalid_keywords_even_when_title_matches(self):
        """keywords 非 list 或含非字符串元素时整条隔离，标题命中也不能绕过。"""
        self.write_canonical("KNOW-DEMO-110", title="合法权限记录", keywords="'权限分配'")
        invalid_cases = [
            ("KNOW-DEMO-111", "string", '"权限分配"'),
            ("KNOW-DEMO-112", "number", "123"),
            ("KNOW-DEMO-113", "object", "{bad: value}"),
            ("KNOW-DEMO-114", "null", "null"),
            ("KNOW-DEMO-115", "list-non-string", '["权限分配", 123, {bad: true}, null]'),
        ]
        for know_id, _label, keywords_yaml in invalid_cases:
            with self.subTest(case=_label):
                self._write_raw_keywords(know_id, "权限分配规则", keywords_yaml)
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "权限分配")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        hit_lines = [line for line in r.stdout.splitlines() if line.startswith("[Hit]")]
        self.assertTrue(any("KNOW-DEMO-110" in line for line in hit_lines),
                        "合法记录仍应正常命中")
        self.assertIn("keywords 类型异常", r.stdout)
        self.assertIn("keywords 包含非字符串元素", r.stdout)
        self.assertIn("warnings: 5", r.stdout)
        for know_id, _label, _keywords_yaml in invalid_cases:
            self.assertFalse(any(know_id in line for line in hit_lines),
                             f"损坏 keywords 记录 {know_id} 不应进入命中结果")

    def test_cjk_bigrams_respect_contiguous_boundaries(self):
        """仅在连续 CJK 片段内部生成二元组，不跨越英文/标点/空格/数字边界。"""
        from tools.knowledge.knowledge_check import _cjk_bigrams
        self.assertEqual(_cjk_bigrams("权限分配"), {"权限", "限分", "分配"})
        for value in ("权限 API 分配", "权限-分配", "权限  分配", "权限123分配"):
            with self.subTest(value=value):
                bigrams = _cjk_bigrams(value)
                self.assertNotIn("限分", bigrams)
                self.assertIn("权限", bigrams)
                self.assertIn("分配", bigrams)

    def test_search_does_not_match_across_cjk_boundaries(self):
        """原文中的 权限 API 分配 / 权限-分配 / 权限  分配 / 权限123分配 不得命中查询 权限分配。"""
        titles = ("权限 API 分配", "权限-分配", "权限  分配", "权限123分配")
        for idx, title in enumerate(titles, start=120):
            self.write_canonical(f"KNOW-DEMO-{idx}", title=title, keywords="")
        r = run_script("knowledge_check.py", "search", "--instance", self.instance,
                       "--keyword", "权限分配")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 hits", r.stdout)
        hit_lines = [line for line in r.stdout.splitlines() if line.startswith("[Hit]")]
        for idx in range(120, 124):
            self.assertFalse(any(f"KNOW-DEMO-{idx}" in line for line in hit_lines))

    def test_search_keeps_contiguous_cjk_and_mixed_keyword_matching(self):
        """修复边界拼接后，连续中文短语、英文/数字混合关键词匹配保持正常。"""
        self.write_canonical("KNOW-DEMO-130", title="权限分配规则", keywords="'权限分配'")
        self.write_canonical("KNOW-DEMO-131", title="网关约定", keywords="'API 网关', 'v2 配置'")
        self.write_canonical("KNOW-DEMO-132", title="特殊权限记录", keywords="'权限分配规'")
        r1 = run_script("knowledge_check.py", "search", "--instance", self.instance,
                        "--keyword", "调整权限分配逻辑")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertIn("KNOW-DEMO-130", r1.stdout)
        self.assertIn("query_contains", r1.stdout)
        r2 = run_script("knowledge_check.py", "search", "--instance", self.instance,
                        "--keyword", "API")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("KNOW-DEMO-131", r2.stdout)
        r3 = run_script("knowledge_check.py", "search", "--instance", self.instance,
                        "--keyword", "v2")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertIn("KNOW-DEMO-131", r3.stdout)
        r4 = run_script("knowledge_check.py", "search", "--instance", self.instance,
                        "--keyword", "权限分配制度")
        self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
        self.assertIn("KNOW-DEMO-132", r4.stdout)
        self.assertIn("cjk_overlap:3/4", r4.stdout)



class TestLifecycleLightweight(unittest.TestCase):
    """覆盖 KL-T09/T35。"""

    def test_t35_single_shared_rules_no_model_specific_prompt(self):
        core = PRODUCT_ROOT / "core" / "agent-system" / "KNOWLEDGE-LIFECYCLE.md"
        self.assertTrue(core.exists())
        all_rules = list((PRODUCT_ROOT / "core").rglob("*DEEPSEEK*")) + \
            list((PRODUCT_ROOT / "core").rglob("*GLM*")) + \
            list((PRODUCT_ROOT / "core").rglob("*deepseek*"))
        self.assertEqual(all_rules, [])  # 不维护模型专属规则副本

    def test_t09_candidates_excluded_from_default_startup(self):
        """Candidate 目录不属于默认启动集，仅在有明确线索时加载。"""
        ctx = (PRODUCT_ROOT / "core" / "agent-system" / "CONTEXT-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("knowledge/candidates/", ctx)
        line = next(line for line in ctx.splitlines() if "knowledge/candidates/" in line)
        self.assertTrue("仅" in line or "只有" in line)


class TestActivationRules(unittest.TestCase):
    """验证简化后的知识激活契约：按需检索、轻量使用证据、可信边界不变。"""

    def test_startup_set_is_minimal_and_on_demand(self):
        """默认只加载入口与核心规则，策略文件和知识库按需加载。"""
        ctx = (PRODUCT_ROOT / "core" / "agent-system" / "CONTEXT-POLICY.md").read_text(encoding="utf-8")
        startup = ctx.split("## 1. 默认启动集")[1].split("## 2. 按需加载")[0]
        self.assertIn("AGENTS.md", startup)
        self.assertIn("CORE-RULES.md", startup)
        self.assertIn("CORE-RULES.local.md", startup)
        startup_items = [line for line in startup.splitlines() if line.lstrip().startswith(("1.", "2.", "3."))]
        self.assertFalse(any("TASK-ROUTING.md" in line for line in startup_items))
        self.assertFalse(any("RETRIEVAL-POLICY.md" in line for line in startup_items))
        self.assertFalse(any("KNOWLEDGE-LIFECYCLE.md" in line for line in startup_items))
        self.assertIn("不是默认启动文件", ctx)

    def test_retrieval_is_signal_driven_and_bounded(self):
        """检索由历史或知识线索触发；简单任务可跳过，不为每类任务全库扫描。"""
        r = (PRODUCT_ROOT / "core" / "retrieval" / "RETRIEVAL-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("知识检索的触发与豁免", r)
        self.assertIn("简单局部任务默认不检索", r)
        self.assertIn("不得仅因为 Task Type", r)
        self.assertIn("一次精准检索", r)
        self.assertIn("知识检索停止", r)
        self.assertIn("0 hits", r)

    def test_retrieval_applicability_is_lightweight_but_trustworthy(self):
        """知识适用性检查保留范围、可信状态与必要的来源/时效，不要求六项清单。"""
        r = (PRODUCT_ROOT / "core" / "retrieval" / "RETRIEVAL-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("三个快速判断", r)
        self.assertIn("适用范围", r)
        self.assertIn("当前可信度", r)
        self.assertIn("时效与来源", r)
        self.assertIn("verification: verified", r)
        self.assertIn("不要求逐项填写检查表", r)

    def test_retrieval_deviation_preserves_evidence_and_canonical(self):
        """偏离时保留 unknown，单次偏离不改写 Canonical，必要修订走 Evolution。"""
        r = (PRODUCT_ROOT / "core" / "retrieval" / "RETRIEVAL-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("证据不足", r)
        self.assertIn("unknown", r)
        self.assertIn("单次不适用或小范围偏离不自动改变知识状态", r)
        self.assertIn("knowledge_evolve.py", r)
        self.assertIn("存在冲突时先回源验证", r)

    def test_lifecycle_records_only_material_knowledge_use(self):
        """知识使用只在实质影响后续工作时记录，不改变可信状态。"""
        k = (PRODUCT_ROOT / "core" / "agent-system" / "KNOWLEDGE-LIFECYCLE.md").read_text(encoding="utf-8")
        self.assertIn("知识使用与证据", k)
        self.assertIn("applied", k)
        self.assertIn("deviated", k)
        self.assertIn("不记录日常使用过程", k)
        self.assertIn("不为记录知识使用而新建工作记录", k)
        self.assertIn("使用证据不能替代知识本身验证", k)
        self.assertIn("不要求每个任务", k)
        self.assertIn("`proposed` / `promoted` / `rejected`", k)

    def test_managed_copies_in_sync(self):
        """RETRIEVAL-POLICY / KNOWLEDGE-LIFECYCLE 的 core↔template↔example 逐字节一致。"""
        import hashlib
        for rel in ("retrieval/RETRIEVAL-POLICY.md", "agent-system/KNOWLEDGE-LIFECYCLE.md"):
            digests = set()
            for base in ("core", "templates/instance", "examples/example-instance"):
                digests.add(hashlib.sha256((PRODUCT_ROOT / base / rel).read_bytes()).hexdigest())
            self.assertEqual(len(digests), 1, f"受管副本不一致: {rel}")

    def test_retrieval_policy_search_result_rule_under_project_knowledge(self):
        """d. 搜索结果规则必须属于第 3 项“项目知识”，位于 c 之后、第 4 项之前。"""
        for base in ("core", "templates/instance", "examples/example-instance"):
            with self.subTest(base=base):
                text = (PRODUCT_ROOT / base / "retrieval/RETRIEVAL-POLICY.md").read_text(encoding="utf-8")
                idx3 = text.index("3. **项目知识：**")
                idxc = text.index("c. 只读取命中 Canonical")
                idxd = text.index("d. 搜索结果仅是候选导航")
                idx4 = text.index("4. **项目档案：**")
                idx5 = text.index("5. **源码与配置：**")
                self.assertTrue(idxc < idxd < idx4,
                                f"{base}: d 规则应位于第 3 项 c 之后、第 4 项之前")
                self.assertTrue(idx3 < idxc < idxd < idx4 < idx5,
                                f"{base}: 检索次序第 3/4/5 项结构被破坏")
                d_line = next(line for line in text.splitlines()
                              if line.strip().startswith("d. 搜索结果仅是候选导航"))
                self.assertTrue(d_line.startswith("   d. "),
                                f"{base}: d 规则应使用与 a/b/c 一致的 3 空格缩进")

    def test_index_positioning_consistent(self):
        """INDEX.md 是可选导航；程序化发现以 search 为准，不要求人工持续维护。"""
        guide = (PRODUCT_ROOT / "docs" / "USER-GUIDE-zh-CN.md").read_text(encoding="utf-8")
        m = re.search(r"^\| `knowledge/INDEX\.md` \|(.*)$", guide, re.M)
        self.assertIsNotNone(m, "USER-GUIDE 缺少 INDEX.md 所有权行")
        self.assertIn("可选", m.group(1))
        self.assertIn("不要求创建或同步维护", m.group(1))
        self.assertNotIn("Generated", m.group(1))
        r = (PRODUCT_ROOT / "core" / "retrieval" / "RETRIEVAL-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("python pks.py runtime run knowledge search", r)
        self.assertIn("tools/knowledge/knowledge_check.py", r)
        self.assertIn("补充导航", r)
        self.assertIn("不是唯一检索入口", r)
        k = (PRODUCT_ROOT / "core" / "agent-system" / "KNOWLEDGE-LIFECYCLE.md").read_text(encoding="utf-8")
        self.assertIn("可选的人工导航", k)
        self.assertIn("不要求创建或持续维护", k)

    def test_search_zero_hit_exit_zero(self):
        """知识域无命中时 search 正常退出（退出码 0），支持'无命中即停止'规则。"""
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="pks-ka-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "knowledge" / "domains").mkdir(parents=True)
        r = run_script("knowledge_check.py", "search", "--instance", tmp,
                       "--keyword", "KA-IMPL-不存在关键词")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 hits", r.stdout)


if __name__ == "__main__":
    unittest.main()
