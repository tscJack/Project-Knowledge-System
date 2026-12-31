# -*- coding: utf-8 -*-
"""PKS-CORE-DATA-INTEGRITY-001 回归测试：索引用户内容保护 + Feature 验收证据完整性。

覆盖任务要求 Test A–I，全部使用隔离临时实例；
不触碰 BJRAEE AMS 真实 Feature 或真实索引文件。

  A 索引正常更新（用户维护区逐字节保留）
  B 仅缺 BEGIN → 阻断，文件不变
  C 仅缺 END → 阻断，文件不变
  D 标记重复 / 顺序颠倒 → 阻断，文件不变
  E 已确认旧版格式迁移 + 无标记未知文件阻断
  F Passed 缺少 Evidence → 阻止 Verified / Released，明确报告 AC
  G 正确 Passed Evidence → 正常通过，已有合法状态转换不受影响
  H 历史英文与新中文标题 → 两者均识别，不重复章节，验收规则一致
  I 重复 AC 与表格列数异常 → 阻断 Verified，不产生部分写入

运行方式（仅 Python 标准库 unittest）：
  python -m unittest tests.workflow_sync.test_core_data_integrity -v
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[2]
TOOLS = PRODUCT / "tools"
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
}
sys.path.insert(0, str(PRODUCT / "pks_core"))

PY = sys.executable
INDEX_NAME = "ACTIVE-FEATURES"

# 与 test_document_language 一致的历史英文标题映射（变更日志两类标题分开映射，避免重复章节）
LEGACY_EN_REPLACEMENTS = [
    ("## 用户故事", "## User story"),
    ("## 背景与现状", "## Background / current behavior"),
    ("## 需求范围", "## Scope"),
    ("## 业务规则与权限", "## Business rules and permissions"),
    ("## 验收标准", "## Acceptance criteria"),
    ("## 用户体验与交互行为（仅 UI 变化时）", "## UX behavior（仅 UI 变化时）"),
    ("## 后端设计（仅涉及后端时）", "## Backend design（仅涉及后端时）"),
    ("## API 接口约定（仅存在共享接口约定时）", "## API contracts（仅存在共享接口约定时）"),
    ("## 计划与依赖", "## Planning and dependencies"),
    ("## 工作流执行跟踪", "## Workstream tracking"),
    ("## 验证记录", "## Verification evidence"),
    ("## 集成验证报告（仅真实跨组件联调时）", "## Integration report（仅真实跨组件联调时）"),
    ("## 风险与待解决问题", "## Risks / open questions"),
    ("## 发布与回滚（需要独立发布时）", "## Release and rollback（需要独立发布时）"),
    ("## 证据与知识关联", "## Evidence and knowledge links"),
    ("## 工作流变更记录", "## Workflow log"),
    ("## 变更记录", "## Change log"),
    ("| 验收项编号 | 前置条件 | 操作条件 | 预期结果 | 是否必需 | 验收结果 | 验收证据 |",
     "| AC ID | Given | When | Then | Mandatory | Result | Evidence |"),
    ("| 验收项编号 | 测试方式或执行命令 | 预期结果 | 实际结果 | 执行结果 | 验证证据 | 执行时间及执行者 |",
     "| AC ID | Test / Command | Expected | Actual | Result | Evidence | Executed At / By |"),
]


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, shell=False)


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class IntegrityBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-integrity-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.instance = self.tmp / "project-pks"
        (self.instance / "project").mkdir(parents=True, exist_ok=True)
        (self.instance / "project" / "PROFILE.yaml").write_text(
            "project:\n  id: demo\n  name: demo-project\n", encoding="utf-8")

    def parse_fm(self, path: Path) -> dict:
        import yaml
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", path.read_text(encoding="utf-8"), re.S)
        assert m, "Frontmatter 缺失"
        return yaml.safe_load(m.group(1))


# ---------------------------------------------------------------- 索引保护

class TestIndexUserContentProtection(IntegrityBase):
    """Test A–E：索引文件标记结构异常时安全停止，不破坏用户内容。"""

    def _path(self) -> Path:
        return self.instance / "state" / f"{INDEX_NAME}.md"

    def _render(self) -> str:
        from pks_core.pks_index import render_active_features
        return render_active_features(self.instance)

    def _write_raw(self, text: str) -> None:
        self._path().parent.mkdir(parents=True, exist_ok=True)
        self._path().write_text(text, encoding="utf-8", newline="")

    def _raw(self) -> str:
        with self._path().open("r", encoding="utf-8", newline="") as f:
            return f.read()

    # ---------- Test A ----------
    def test_a_normal_update_preserves_user_zone(self):
        from pks_core.pks_index import default_layout
        region = self._render()
        stale_region = region.replace("# ACTIVE-FEATURES（生成投影）", "# STALE-OLD-REGION")
        self._write_raw("我的团队周会说明：每周五同步 Feature 进度。\n\n"
                        + default_layout(INDEX_NAME, stale_region)
                        + "\n文件尾部的用户备注。\n")
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("regenerated", r.stdout)
        text = self._raw()
        self.assertTrue(text.startswith("我的团队周会说明"), "用户头部被破坏")
        self.assertTrue(text.rstrip().endswith("文件尾部的用户备注。"), "用户尾部被破坏")
        self.assertNotIn("STALE-OLD-REGION", text)          # 生成区已更新
        self.assertIn("# ACTIVE-FEATURES（生成投影）", text)

    # ---------- Test B ----------
    def test_b_missing_begin_blocked_and_file_untouched(self):
        from pks_core.pks_index import end_marker
        before = "用户头部说明\n\n" + end_marker(INDEX_NAME) + "\n\n用户尾注，绝不能丢。\n"
        self._write_raw(before)
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("[阻断]", r.stdout)
        self.assertIn("BEGIN", r.stdout)
        self.assertEqual(self._raw(), before, "原文件被改写")
        # Checker 重建路径同样阻断
        chk = run_script("pks_check.py", "index", "--instance", str(self.instance))
        self.assertEqual(chk.returncode, 1)
        self.assertIn("[阻断]", chk.stdout)
        self.assertEqual(self._raw(), before)

    # ---------- Test C ----------
    def test_c_missing_end_blocked_and_file_untouched(self):
        from pks_core.pks_index import begin_marker
        before = "用户头部说明\n\n" + begin_marker(INDEX_NAME) + "\n旧生成内容\n\n用户尾注。\n"
        self._write_raw(before)
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("[阻断]", r.stdout)
        self.assertIn("END", r.stdout)
        self.assertEqual(self._raw(), before, "原文件被改写")

    # ---------- Test D ----------
    def test_d_duplicate_and_reversed_markers_blocked(self):
        from pks_core.pks_index import begin_marker, end_marker
        b, e = begin_marker(INDEX_NAME), end_marker(INDEX_NAME)
        # 标记重复
        dup = f"{b}\n旧生成区\n{e}\n用户中间内容\n{b}\n旧生成区\n{e}\n"
        self._write_raw(dup)
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("重复", r.stdout)
        self.assertEqual(self._raw(), dup)
        # END 在 BEGIN 之前
        rev = f"{e}\n内容\n{b}\n"
        self._write_raw(rev)
        r2 = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r2.returncode, 4, r2.stdout + r2.stderr)
        self.assertIn("顺序异常", r2.stdout)
        self.assertEqual(self._raw(), rev)

    # ---------- Test E ----------
    def test_e_legacy_format_migrates_and_unknown_file_blocked(self):
        from pks_core.pks_index import (LEGACY_WHOLE_FILE_SIGNATURES, begin_marker,
                               default_layout, end_marker)
        sig = LEGACY_WHOLE_FILE_SIGNATURES[INDEX_NAME]
        legacy = sig + "\n\n# ACTIVE-FEATURES（生成投影：2026-01-01）\n\n旧版内容行\n"
        self._write_raw(legacy)
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("migrated", r.stdout)
        text = self._raw()
        self.assertIn(begin_marker(INDEX_NAME), text)
        self.assertIn(end_marker(INDEX_NAME), text)
        self.assertIn("# ACTIVE-FEATURES（生成投影）", text)   # 迁移后写入新标准结构
        self.assertNotIn("旧版内容行", text)
        self.assertNotIn("2026-01-01", text)                  # 生成区不含动态日期
        # 负向：无标记且不符合旧版特征的文件 → 阻断，不整文件覆盖
        foreign = "用户自己整理的笔记\n\n随便写的内容，不是索引也不是旧版格式。\n"
        self._write_raw(foreign)
        r2 = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r2.returncode, 4, r2.stdout + r2.stderr)
        self.assertIn("[阻断]", r2.stdout)
        self.assertIn("旧版", r2.stdout)
        self.assertEqual(self._raw(), foreign, "未知格式文件被覆盖")


# ---------------------------------------------------------------- 验收证据门禁

class TestAcEvidenceGate(IntegrityBase):
    """Test F–I：Feature Verified / Released 必须建立在完整可信的验收证据上。"""

    AC_ROW = "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed | 真实回归证据 |"

    def _create_and_walk(self, slug="gate-feat", title="验收证据门禁功能"):
        r = run_script("feature_workflow.py", "create", "--instance", str(self.instance),
                       "--title", title, "--slug", slug, "--owner", "owner-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fid = re.search(r"FEAT-[A-Z][A-Z0-9]*-\d{3}", r.stdout).group(0)
        fdir = self.instance / "work" / "features" / f"{fid}-{slug}"
        steps = (
            ("discovery", ()),
            ("designed", ("--rules-confirmed", "--design-note", "设计完成")),
            ("ready", ("--ac-confirmed",)),
            ("in_development", ()),
            ("acceptance_testing", ()),
        )
        for to, extra in steps:
            r = run_script("feature_workflow.py", "advance", "--instance", str(self.instance),
                           "--feature-id", fid, "--to", to, *extra)
            self.assertEqual(r.returncode, 0, f"{to}: {r.stdout}{r.stderr}")
        return fid, fdir

    def _ac_set(self, fid, result="Passed", evidence="真实回归证据"):
        return run_script("feature_workflow.py", "ac-set", "--instance", str(self.instance),
                          "--feature-id", fid, "--ac-id", "AC-01",
                          "--result", result, "--evidence", evidence)

    def _advance_verified(self, fid):
        return run_script("feature_workflow.py", "advance", "--instance", str(self.instance),
                          "--feature-id", fid, "--to", "verified")

    def _check_acceptance(self):
        return run_script("pks_check.py", "all", "--instance", str(self.instance),
                          "--only", "acceptance")

    # ---------- Test F ----------
    def test_f_passed_without_evidence_blocked(self):
        fid, fdir = self._create_and_walk()
        self.assertEqual(self._ac_set(fid).returncode, 0)
        path = fdir / "FEATURE.md"
        base = path.read_text(encoding="utf-8")
        for label, cell in (("空 Evidence", ""), ("占位 Evidence", "—"), ("纯空白 Evidence", "   ")):
            with self.subTest(case=label):
                path.write_text(base.replace(self.AC_ROW,
                                             f"| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed | {cell} |"),
                                encoding="utf-8", newline="\n")
                r = self._advance_verified(fid)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("AC-01", r.stdout)
                self.assertIn("缺少验收证据", r.stdout)

    def test_f2_checker_flags_tampered_evidence_on_verified(self):
        # 已 verified 的记录被篡改证据后，Checker 严格门禁报告 Failed
        fid, fdir = self._create_and_walk()
        self.assertEqual(self._ac_set(fid).returncode, 0)
        self.assertEqual(self._advance_verified(fid).returncode, 0)
        self.assertEqual(self._check_acceptance().returncode, 0)
        path = fdir / "FEATURE.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            self.AC_ROW, "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed | — |"),
            encoding="utf-8", newline="\n")
        chk = self._check_acceptance()
        self.assertEqual(chk.returncode, 1, chk.stdout + chk.stderr)
        self.assertIn("Acceptance Gate", chk.stdout)
        self.assertIn("缺少验收证据", chk.stdout)

    # ---------- Test G ----------
    def test_g_valid_evidence_allows_verified_and_released(self):
        fid, fdir = self._create_and_walk()
        r = self._ac_set(fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self._advance_verified(fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.parse_fm(fdir / "FEATURE.md")["verification"], "verified")
        # 已有合法状态转换不受影响：verified → released
        r2 = run_script("feature_workflow.py", "advance", "--instance", str(self.instance),
                        "--feature-id", fid, "--to", "released",
                        "--release-version", "v1.0.0", "--smoke-result", "Passed",
                        "--rollback-doc", "回滚手册 v1")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(self.parse_fm(fdir / "FEATURE.md")["lifecycle_status"], "released")
        chk = self._check_acceptance()
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self.assertIn("Acceptance Gate", chk.stdout)

    # ---------- Test H ----------
    def test_h_english_and_chinese_headers_same_gate(self):
        # 历史英文标题路径
        fid, fdir = self._create_and_walk(slug="legacy-en", title="英文标题验收功能")
        path = fdir / "FEATURE.md"
        text = path.read_text(encoding="utf-8")
        for old, new in LEGACY_EN_REPLACEMENTS:
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8", newline="\n")
        r = self._ac_set(fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        t = path.read_text(encoding="utf-8")
        self.assertIn("## Acceptance criteria", t)
        self.assertNotIn("## 验收标准", t)
        self.assertEqual(t.count("## Acceptance criteria"), 1)   # 不重复章节
        self.assertEqual(t.count("## Verification evidence"), 1)
        r = self._advance_verified(fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        chk = self._check_acceptance()
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self.assertIn("Acceptance Gate", chk.stdout)
        # 新中文标题路径：同一门禁同样通过
        fid2, fdir2 = self._create_and_walk(slug="zh-cn", title="中文标题验收功能")
        self.assertEqual(self._ac_set(fid2).returncode, 0)
        self.assertEqual(self._advance_verified(fid2).returncode, 0)
        self.assertEqual(self._check_acceptance().returncode, 0)

    # ---------- Test I ----------
    def test_i_duplicate_ac_and_bad_columns_blocked_without_partial_write(self):
        fid, fdir = self._create_and_walk()
        self.assertEqual(self._ac_set(fid).returncode, 0)
        path = fdir / "FEATURE.md"
        base = path.read_text(encoding="utf-8")
        # 重复 AC 行
        dup = base.replace(self.AC_ROW, self.AC_ROW + "\n" + self.AC_ROW, 1)
        path.write_text(dup, encoding="utf-8", newline="\n")
        r = self._advance_verified(fid)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("重复", r.stdout)
        self.assertEqual(path.read_text(encoding="utf-8"), dup, "发生部分写入")
        # 表格列数异常（6 列）
        bad = dup.replace(self.AC_ROW + "\n" + self.AC_ROW,
                          "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed |", 1)
        path.write_text(bad, encoding="utf-8", newline="\n")
        r2 = self._advance_verified(fid)
        self.assertEqual(r2.returncode, 3, r2.stdout + r2.stderr)
        self.assertIn("7 列", r2.stdout)
        self.assertEqual(path.read_text(encoding="utf-8"), bad, "发生部分写入")


if __name__ == "__main__":
    unittest.main()
