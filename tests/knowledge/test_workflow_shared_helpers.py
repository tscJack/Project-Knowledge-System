# -*- coding: utf-8 -*-
"""Regression tests for shared BUG / Feature Markdown and Closeout helpers."""
from __future__ import annotations
import argparse
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

from tools.knowledge.knowledge_closeout import decide, decide_from_workflow_args  # noqa: E402
from pks_workflow_common import (
    find_markdown_section, save_markdown_frontmatter, split_markdown_frontmatter,
)  # noqa: E402


class SharedMarkdownHelperTests(unittest.TestCase):
    def test_split_frontmatter_preserves_raw_yaml_and_body(self):
        raw = "---\nname: 测试\nstatus: active\n---\n正文\n"
        fm, raw_yaml, body = split_markdown_frontmatter(raw)
        self.assertEqual(fm, {"name": "测试", "status": "active"})
        self.assertEqual(raw_yaml, "name: 测试\nstatus: active")
        self.assertEqual(body, "正文\n")

    def test_split_frontmatter_without_header_returns_original_body(self):
        body = "## 正文\n内容\n"
        self.assertEqual(split_markdown_frontmatter(body), ({}, "", body))

    def test_save_frontmatter_preserves_canonical_utf8_format(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "record.md"
            save_markdown_frontmatter(path, {"title": "中文", "status": "active"}, "正文\n")
            content = path.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("---\ntitle: 中文\nstatus: active\n---\n"))
            self.assertTrue(content.endswith("正文\n"))

    def test_bug_title_suffix_is_accepted(self):
        body = "## 回归验证（补充）\n表格\n## 其他\n"
        match = find_markdown_section(body, "回归验证", allow_heading_suffix=True)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "表格\n")

    def test_feature_title_match_remains_strict(self):
        body = "## 验收标准（旧标题）\n不应匹配\n## 验收标准   \n应匹配\n## 其他\n"
        match = find_markdown_section(body, "验收标准")
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "应匹配\n")
        self.assertIsNone(find_markdown_section(body, "不存在"))


class SharedCloseoutAdapterTests(unittest.TestCase):
    @staticmethod
    def args(**overrides):
        values = dict(
            finding="复用经验", reusable=True, claim_clear=True, reuse_value=True,
            cannot_enter_canonical=True, duplicate_canonical="", evidence_complete=False,
            scope_clear=False, owner_unique=False, no_new_policy=False,
            source_conflict=False, sensitive_kind=None, authorized=False,
        )
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_adapter_matches_the_shared_decision(self):
        args = self.args()
        expected = decide(argparse.Namespace(
            finding=args.finding, reusable=args.reusable, claim_clear=args.claim_clear,
            reuse_value=args.reuse_value, cannot_enter_canonical=args.cannot_enter_canonical,
            not_duplicate=True, evidence_complete=args.evidence_complete,
            scope_clear=args.scope_clear, owner_unique=args.owner_unique,
            no_new_policy=args.no_new_policy, duplicate_canonical="",
            source_conflict=False, sensitive_kind=None, authorized=False,
            invented_source=False,
        ))
        self.assertEqual(decide_from_workflow_args(args), expected)
        self.assertEqual(expected["disposition"], "candidate_proposed")

    def test_duplicate_owner_is_reused(self):
        result = decide_from_workflow_args(self.args(duplicate_canonical="KNOW-CORE-001"))
        self.assertEqual(result["disposition"], "merge_existing")
        self.assertIn("KNOW-CORE-001", result["rationale"])

    def test_source_conflict_takes_precedence(self):
        result = decide_from_workflow_args(
            self.args(source_conflict=True, duplicate_canonical="KNOW-CORE-001")
        )
        self.assertEqual(result["disposition"], "conflict_pending")

    def test_sensitive_policy_requires_authorization(self):
        result = decide_from_workflow_args(
            self.args(sensitive_kind="security", authorized=False,
                      evidence_complete=True, scope_clear=True,
                      owner_unique=True, no_new_policy=True)
        )
        self.assertEqual(result["disposition"], "approval_required")


if __name__ == "__main__":
    unittest.main()
