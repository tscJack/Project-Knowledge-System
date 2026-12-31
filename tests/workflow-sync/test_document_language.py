# -*- coding: utf-8 -*-
"""PKS-DOCUMENT-LANGUAGE-001：项目工作记录简体中文规范化回归测试。

覆盖任务要求 Test A–G：
  A 新建 Feature；B 更新历史英文 Feature；C 更新中文 Feature；D AC 两表更新；
  E BUG 工作记录；F Knowledge 工作记录；G 脚本更新输出。
仅 Python 标准库 unittest；每个用例使用临时最小实例，不触碰真实项目记录。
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

PY = sys.executable

AC_HEADING = "验收标准"
VE_HEADING = "验证记录"

LEGACY_FEATURE_REPLACEMENTS = [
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
    ("## 工作流变更记录", "## Change log"),
    ("## 变更记录", "## Change log"),
    ("| 验收项编号 | 前置条件 | 操作条件 | 预期结果 | 是否必需 | 验收结果 | 验收证据 |",
     "| AC ID | Given | When | Then | Mandatory | Result | Evidence |"),
    ("| 验收项编号 | 测试方式或执行命令 | 预期结果 | 实际结果 | 执行结果 | 验证证据 | 执行时间及执行者 |",
     "| AC ID | Test / Command | Expected | Actual | Result | Evidence | Executed At / By |"),
]

LEGACY_BUG_REPLACEMENTS = [
    ("## 缺陷现象", "## Symptom"),
    ("## 影响范围", "## Impact"),
    ("## 环境信息", "## Environment"),
    ("## 复现步骤", "## Reproduction"),
    ("## 根因分析", "## Root cause"),
    ("## 修复方案", "## Fix"),
    ("## 回归验证", "## Regression evidence"),
    ("## 受影响的契约与知识", "## Affected contracts/knowledge"),
    ("## 回滚方案", "## Rollback"),
    ("## 知识更新", "## Knowledge update"),
    ("## 变更记录", "## Change log"),
    ("| 场景 | 命令 / 操作 | 环境 / Commit | 预期结果 | 实际结果 | 执行结果 | 证据 | 执行时间及执行者 |",
     "| Scenario | Command / Operation | Environment / Commit | Expected | Actual | Result | Evidence | Executed At / By |"),
]


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, shell=False)


def make_instance(root: Path) -> Path:
    inst = root / "project-pks"
    (inst / "project").mkdir(parents=True, exist_ok=True)
    (inst / "project" / "PROFILE.yaml").write_text(
        "project:\n  id: demo\n  name: demo-project\n", encoding="utf-8")
    return inst


def to_legacy(text: str, replacements) -> str:
    for old, new in replacements:
        text = text.replace(old, new)
    return text


def section(text: str, *headings: str) -> str:
    for heading in headings:
        m = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)",
                      text, re.S | re.M)
        if m:
            return m.group(1)
    return ""


def ac_row_lines(sec_text: str) -> list[str]:
    return [ln for ln in sec_text.splitlines() if re.match(r"^\|\s*AC-\d+\s*\|", ln)]


def row_of(sec_text: str, ac_id: str) -> str | None:
    for ln in ac_row_lines(sec_text):
        if ln.startswith(f"| {ac_id} "):
            return ln
    return None


def heading_count(text: str, heading: str) -> int:
    return len(re.findall(rf"^## {re.escape(heading)}[ \t]*$", text, re.M))


def parse_fm(text: str) -> dict:
    import yaml
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    assert m, "Frontmatter 缺失"
    return yaml.safe_load(m.group(1))


class LanguageTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-doclang-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.instance = make_instance(self.tmp)

    def create_feature(self, slug="lang-feat", title="语言规范功能"):
        r = run_script("feature_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--owner", "owner-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fid = re.search(r"FEAT-[A-Z][A-Z0-9]*-\d{3}", r.stdout).group(0)
        fdir = self.instance / "work" / "features" / f"{fid}-{slug}"
        return fid, fdir

    def ac_set(self, fid, ac_id, result, evidence=""):
        return run_script("feature_workflow.py", "ac-set", "--instance", self.instance,
                          "--feature-id", fid, "--ac-id", ac_id,
                          "--result", result, "--evidence", evidence)

    def scope_change(self, fid, *extra):
        return run_script("feature_workflow.py", "scope-change", "--instance", self.instance,
                          "--feature-id", fid, "--impact", "调整需求范围",
                          "--reconfirm", *extra)

    def create_bug(self, slug="lang-bug", title="语言规范缺陷"):
        r = run_script("bug_workflow.py", "create", "--instance", self.instance,
                       "--title", title, "--slug", slug, "--severity", "P2",
                       "--symptom", "现象描述", "--expected", "期望行为",
                       "--actual", "实际行为", "--reporter", "dev-a",
                       "--confirmed-deviation")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.instance / "work" / "bugs" / f"BUG-DEMO-001-{slug}.md"

    def test_language_policy_managed_copies_in_sync(self):
        digests = set()
        for base in ("core", "templates/instance", "examples/example-instance"):
            p = PRODUCT / base / "agent-system" / "LANGUAGE-POLICY.md"
            digests.add(hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(len(digests), 1, "LANGUAGE-POLICY 受管副本不一致")
        core = (PRODUCT / "core" / "agent-system" / "LANGUAGE-POLICY.md").read_text(encoding="utf-8")
        for needle in ("默认使用简体中文", "Markdown 章节标题", "表格列名",
                       "用户明确要求其他语言", "Skill"):
            self.assertIn(needle, core)


class TestA_NewFeature(LanguageTestBase):
    """Test A：新建 Feature 默认简体中文，机器字段与受控枚举不变。"""

    def test_new_feature_defaults_to_chinese(self):
        fid, fdir = self.create_feature()
        text = (fdir / "FEATURE.md").read_text(encoding="utf-8")
        for heading in ("用户故事", "背景与现状", "需求范围", "业务规则与权限",
                        "验收标准", "用户体验与交互行为（仅 UI 变化时）",
                        "后端设计（仅涉及后端时）", "API 接口约定（仅存在共享接口约定时）",
                        "计划与依赖", "工作流执行跟踪", "验证记录",
                        "集成验证报告（仅真实跨组件联调时）", "风险与待解决问题",
                        "发布与回滚（需要独立发布时）", "变更记录", "证据与知识关联",
                        "工作流变更记录"):
            self.assertIn(f"## {heading}", text)
        self.assertIn("| 验收项编号 | 前置条件 | 操作条件 | 预期结果 | 是否必需 | 验收结果 | 验收证据 |", text)
        self.assertIn("| 验收项编号 | 测试方式或执行命令 | 预期结果 | 实际结果 | 执行结果 | 验证证据 | 执行时间及执行者 |", text)
        # 同一逻辑章节不得重复生成
        self.assertEqual(heading_count(text, "变更记录"), 1)
        self.assertEqual(heading_count(text, "工作流变更记录"), 1)
        self.assertEqual(heading_count(text, "验收标准"), 1)
        self.assertEqual(heading_count(text, "验证记录"), 1)
        # 不再出现旧英文标题
        for legacy in ("## User story", "## Acceptance criteria", "## Verification evidence",
                       "## Risks / open questions", "## Change log"):
            self.assertNotIn(legacy, text)
        # Frontmatter 机器字段与受控枚举保持英文
        fm = parse_fm(text)
        self.assertEqual(fm["id"], fid)
        self.assertEqual(fm["type"], "feature")
        self.assertEqual(fm["status"], "draft")
        self.assertEqual(fm["lifecycle_status"], "draft")
        self.assertEqual(fm["verification"], "pending")
        self.assertEqual(fm["change_class"], "L3")
        self.assertEqual(fm["risk_overlay"], "N/A")
        self.assertEqual(str(fm["spec_version"]), "0.1")
        # TASKS.md 使用中文模板正文
        tasks = (fdir / "TASKS.md").read_text(encoding="utf-8")
        for heading in ("协作说明", "阻塞与决策", "变更记录（追加式）"):
            self.assertIn(f"## {heading}", tasks)
        t_fm = parse_fm(tasks)
        self.assertEqual(t_fm["feature_id"], fid)
        self.assertIn(t_fm["tasks"][0]["status"], ("not_started",))
        self.assertEqual(t_fm["tasks"][0]["verification"]["result"], "Not Run")
        # Schema / Checker 通过
        r = run_script("pks_check.py", "all", "--instance", self.instance,
                       "--only", "features,tasks,acceptance,status")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("失败=0", r.stdout)


class TestB_LegacyEnglishFeature(LanguageTestBase):
    """Test B：历史英文 Feature 继续可识别、可更新且不重复插入章节。"""

    def test_update_legacy_english_feature(self):
        fid, fdir = self.create_feature()
        path = fdir / "FEATURE.md"
        legacy = to_legacy(path.read_text(encoding="utf-8"), LEGACY_FEATURE_REPLACEMENTS)
        self.assertIn("## Acceptance criteria", legacy)
        self.assertIn("## Verification evidence", legacy)
        path.write_text(legacy, encoding="utf-8", newline="\n")

        # ac-set 更新英文标题下的两张表
        r = self.ac_set(fid, "AC-01", "Passed", "证据B")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("## 验收标准", text)
        self.assertNotIn("## 验证记录", text)
        self.assertEqual(row_of(section(text, "Acceptance criteria"), "AC-01"),
                         "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Passed | 证据B |")
        self.assertEqual(row_of(section(text, "Verification evidence"), "AC-01"),
                         "| AC-01 | 未执行 | 按验收标准 | 未执行 | Passed | 证据B | — |")
        self.assertIn("| AC ID | Given | When | Then | Mandatory | Result | Evidence |", text)
        self.assertIn("| AC ID | Test / Command | Expected | Actual | Result | Evidence | Executed At / By |", text)

        # scope-change 在英文验收标准表中新增 AC，不创建中文副本
        r = self.scope_change(fid, "--add-ac", "AC-02|前置2|操作2|结果2|Yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("## 验收标准", text)
        self.assertIn("| AC-02 | 前置2 | 操作2 | 结果2 | Yes | Not Run | — |",
                      section(text, "Acceptance criteria"))

        # contract 写入既有英文 API contracts 章节
        r = run_script("feature_workflow.py", "contract", "--instance", self.instance,
                       "--feature-id", fid, "--api-id", "API-DEMO-001", "--status", "confirmed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("## API 接口约定", text)
        self.assertIn("API-DEMO-001", section(text, "API contracts"))

        # closeout 写入既有英文 Evidence and knowledge links 章节
        r = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                       "--feature-id", fid, "--finding", "可复用经验")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("## 证据与知识关联", text)
        self.assertIn("no_new_reusable_knowledge", section(text, "Evidence and knowledge links"))
        # 历史章节仍保留，未重复插入逻辑章节
        self.assertEqual(heading_count(text, "Acceptance criteria"), 1)
        self.assertEqual(heading_count(text, "Verification evidence"), 1)
        self.assertEqual(heading_count(text, "Evidence and knowledge links"), 1)
        r2 = run_script("pks_check.py", "all", "--instance", self.instance,
                        "--only", "features,tasks,acceptance,status")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)


class TestC_ChineseFeature(LanguageTestBase):
    """Test C：新中文模板生成的 Feature 更新时不重复创建章节。"""

    def test_update_chinese_feature(self):
        fid, fdir = self.create_feature()
        path = fdir / "FEATURE.md"
        self.assertEqual(self.ac_set(fid, "AC-01", "Failed", "失败证据").returncode, 0)
        self.assertEqual(self.scope_change(fid).returncode, 0)
        r = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                       "--feature-id", fid, "--finding", "无新知识")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertEqual(row_of(section(text, "验收标准"), "AC-01"),
                         "| AC-01 | 前置条件 | 操作条件 | 预期结果 | Yes | Failed | 失败证据 |")
        self.assertEqual(row_of(section(text, "验证记录"), "AC-01"),
                         "| AC-01 | 未执行 | 按验收标准 | 未执行 | Failed | 失败证据 | — |")
        for heading in ("验收标准", "验证记录", "变更记录", "工作流变更记录", "证据与知识关联"):
            self.assertEqual(heading_count(text, heading), 1, heading)
        for legacy in ("## Acceptance criteria", "## Verification evidence", "## Change log"):
            self.assertNotIn(legacy, text)
        self.assertIn("Scope Change v0.2", section(text, "工作流变更记录"))
        self.assertIn("no_new_reusable_knowledge", section(text, "证据与知识关联"))


class TestD_AcTablesBothLanguages(LanguageTestBase):
    """Test D：中英文历史章节下 AC 两表更新兼容、不跨表误改、不重复 AC。"""

    def _assert_matrix(self, legacy: bool):
        fid, fdir = self.create_feature(slug="bilingual" if legacy else "chinese")
        path = fdir / "FEATURE.md"
        if legacy:
            path.write_text(to_legacy(path.read_text(encoding="utf-8"),
                                      LEGACY_FEATURE_REPLACEMENTS),
                            encoding="utf-8", newline="\n")
        ac_h, ve_h = (("Acceptance criteria", "Verification evidence") if legacy
                      else (AC_HEADING, VE_HEADING))
        # 其他章节同名 AC 行不得被修改
        before = path.read_text(encoding="utf-8")
        injected = "## Extra notes\n\n| AC-01 | 其他章节记录 | 不应修改 |\n|---|---|---|\n\n"
        anchor = "## 工作流变更记录" if not legacy else "## Change log"
        # 历史英文文档有两个 Change log：取最后一个工作流变更记录之前插入
        idx = before.rfind(anchor) if legacy else before.rindex(anchor)
        path.write_text(before[:idx] + injected + before[idx:], encoding="utf-8", newline="\n")

        r = self.ac_set(fid, "AC-01", "Passed", "隔离证据")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertEqual(section(text, "Extra notes").strip(),
                         "| AC-01 | 其他章节记录 | 不应修改 |\n|---|---|---|")

        # 新增 AC-05 后更新：验证记录缺行补建
        r = self.scope_change(fid, "--add-ac", "AC-05|前置5|操作5|导出可下载|Yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertIsNone(row_of(section(text, ve_h), "AC-05"))
        r = self.ac_set(fid, "AC-05", "Passed", "AC-05证据")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")

        ac_row = row_of(section(text, ac_h), "AC-05")
        ve_row = row_of(section(text, ve_h), "AC-05")
        self.assertIsNotNone(ac_row)
        self.assertIsNotNone(ve_row)
        ac_cells = [c.strip() for c in ac_row.strip("|").split("|")]
        ve_cells = [c.strip() for c in ve_row.strip("|").split("|")]
        self.assertEqual(len(ac_cells), 7)
        self.assertEqual(len(ve_cells), 7)
        self.assertEqual((ac_cells[5], ac_cells[6]), ("Passed", "AC-05证据"))
        self.assertEqual((ve_cells[4], ve_cells[5]), ("Passed", "AC-05证据"))
        # 两表 AC 不重复、目标 Result 正确
        for sec_text in (section(text, ac_h), section(text, ve_h)):
            ids = [re.match(r"^\|\s*(AC-\d+)", ln).group(1) for ln in ac_row_lines(sec_text)]
            self.assertEqual(len(ids), len(set(ids)), f"重复 AC: {ids}")
        ac01_cells = [c.strip() for c in
                      row_of(section(text, ac_h), "AC-01").strip("|").split("|")]
        ve01_cells = [c.strip() for c in
                      row_of(section(text, ve_h), "AC-01").strip("|").split("|")]
        self.assertEqual(ac01_cells[5], "Passed")
        self.assertEqual(ve01_cells[4], "Passed")

    def test_chinese_sections(self):
        self._assert_matrix(legacy=False)

    def test_legacy_english_sections(self):
        self._assert_matrix(legacy=True)


class TestE_BugRecords(LanguageTestBase):
    """Test E：新建 BUG 与历史英文 BUG 的更新兼容。"""

    def test_new_bug_chinese_and_checker(self):
        path = self.create_bug()
        text = path.read_text(encoding="utf-8")
        for heading in ("缺陷现象", "影响范围", "环境信息", "复现步骤", "根因分析",
                        "修复方案", "回归验证", "受影响的契约与知识", "回滚方案",
                        "知识更新", "变更记录", "Breakpoint（仅跨会话中断时保留）"):
            self.assertIn(f"## {heading}", text)
        self.assertIn("| 场景 | 命令 / 操作 | 环境 / Commit | 预期结果 | 实际结果 | 执行结果 | 证据 | 执行时间及执行者 |", text)
        fm = parse_fm(text)
        self.assertEqual(fm["id"], "BUG-DEMO-001")
        self.assertEqual(fm["type"], "bug")
        self.assertEqual(fm["status"], "reported")
        self.assertEqual(fm["verification"], "pending")
        self.assertEqual(fm["severity"], "P2")
        self.assertEqual(fm["change_class"], "L1")
        # 中文模板下完整工作流可继续执行
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                       "--evidence-note", "复现确认", "--owner", "dev-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "修复判空逻辑")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--scenario", "原始复现步骤回归",
                       "--regression-command", "mvn -B test", "--result", "Passed",
                       "--evidence-text", "surefire 报告")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "root-cause", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--title", "空指针", "--status", "confirmed",
                       "--trigger", "用户名为空", "--mechanism", "未判空",
                       "--anchor", "App.java", "--evidence", "单测复现")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "fixed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "closeout", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--finding", "无新知识")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertIn("no_new_reusable_knowledge", section(text, "知识更新"))
        self.assertEqual(heading_count(text, "知识更新"), 1)
        self.assertEqual(heading_count(text, "变更记录"), 1)
        self.assertIn("mvn -B test", section(text, "回归验证"))
        self.assertIn("### RC-01：空指针", text)
        self.assertEqual(parse_fm(text)["status"], "fixed")
        r2 = run_script("pks_check.py", "all", "--instance", self.instance,
                        "--only", "bugs,status")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("失败=0", r2.stdout)

    def test_legacy_english_bug_updates(self):
        path = self.create_bug(slug="legacy-bug")
        legacy = to_legacy(path.read_text(encoding="utf-8"), LEGACY_BUG_REPLACEMENTS)
        self.assertIn("## Regression evidence", legacy)
        self.assertIn("## Root cause", legacy)
        path.write_text(legacy, encoding="utf-8", newline="\n")
        r = run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--scenario", "回归验证",
                       "--regression-command", "pytest -q", "--result", "Passed",
                       "--evidence-text", "日志")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "root-cause", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--title", "空指针", "--status", "confirmed",
                       "--trigger", "空值", "--mechanism", "未判空",
                       "--anchor", "App.java", "--evidence", "单测")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "closeout", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--finding", "无新知识")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        # 旧英文标题保留，不插入中文副本
        self.assertNotIn("## 回归验证", text)
        self.assertNotIn("## 根因分析", text)
        self.assertNotIn("## 修复方案", text)
        self.assertNotIn("## 知识更新", text)
        self.assertIn("pytest -q", section(text, "Regression evidence"))
        self.assertIn("no_new_reusable_knowledge", section(text, "Knowledge update"))
        self.assertEqual(heading_count(text, "Regression evidence"), 1)
        self.assertEqual(heading_count(text, "Knowledge update"), 1)
        r2 = run_script("pks_check.py", "all", "--instance", self.instance,
                        "--only", "bugs,status")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)


class TestF_KnowledgeRecords(LanguageTestBase):
    """Test F：Candidate / Canonical Knowledge 模板与进化流程中文化兼容。"""

    def test_templates_chinese(self):
        knowledge = (PRODUCT / "templates" / "KNOWLEDGE-TEMPLATE.md").read_text(encoding="utf-8")
        for heading in ("概述", "详情", "证据", "限制与注意事项", "变更记录"):
            self.assertIn(f"## {heading}", knowledge)
        self.assertIn("status: active", knowledge)
        self.assertIn("verification: pending", knowledge)
        candidate = (PRODUCT / "templates" / "CANDIDATE-TEMPLATE.md").read_text(encoding="utf-8")
        for heading in ("主张与复用价值", "证据与范围", "验证", "决策与目标", "变更记录"):
            self.assertIn(f"## {heading}", candidate)
        self.assertIn("| Status | proposed |", candidate)
        self.assertIn("| Related |", candidate)
        self.assertIn("| Source |", candidate)
        # 其他模板同步中文化
        expected = {
            "HANDOFF-TEMPLATE.md": ("目标与范围", "当前状态", "关联记录"),
            "API-CONTRACT-TEMPLATE.md": ("契约摘要", "提供方与消费方", "变更记录"),
            "ADR-TEMPLATE.md": ("背景", "决策", "备选方案", "变更记录"),
            "INTEGRATION-TEMPLATE.md": ("第 1 轮", "契约不一致", "已知问题"),
        }
        for name, headings in expected.items():
            text = (PRODUCT / "templates" / name).read_text(encoding="utf-8")
            for heading in headings:
                self.assertIn(heading, text, f"{name} 缺少中文标题 {heading}")

    def test_candidate_promote_and_evolve(self):
        # 实例需为 Git 仓库才能提交并置 promoted
        subprocess.run(["git", "-C", str(self.instance), "init", "-b", "main"],
                       capture_output=True)
        subprocess.run(["git", "-C", str(self.instance), "-c", "user.name=t",
                        "-c", "user.email=t@t", "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(self.instance), "-c", "user.name=t",
                        "-c", "user.email=t@t", "commit", "-qm", "init"],
                       capture_output=True)
        cand_dir = self.instance / "knowledge" / "candidates"
        cand_dir.mkdir(parents=True, exist_ok=True)
        tpl = (PRODUCT / "templates" / "CANDIDATE-TEMPLATE.md").read_text(encoding="utf-8")
        text = tpl.replace("# KC-<PROJECT>-### — 候选标题", "# KC-DEMO-001 — 缓存失效顺序")
        text = re.sub(r"^\| Source \|.*$", "| Source | project/PROFILE.yaml |", text, flags=re.M)
        text = re.sub(r"^\| Related \|.*$", "| Related | project/PROFILE.yaml |", text, flags=re.M)
        text = text.replace("- 知识主张：", "- 知识主张：缓存先失效再写入以保持一致性")
        cand = cand_dir / "KC-DEMO-001-cache-order.md"
        cand.write_text(text, encoding="utf-8", newline="\n")
        r = run_script("knowledge_check.py", "candidates", "--instance", self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("promote_candidate.py", "--instance", self.instance,
                       "--candidate", "KC-DEMO-001-cache-order.md", "--action", "promote",
                       "--domain", "backend", "--title", "缓存失效顺序", "--slug", "cache-order")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        canon_files = list((self.instance / "knowledge" / "domains" / "backend").glob("KNOW-*.md"))
        self.assertEqual(len(canon_files), 1)
        canon = canon_files[0]
        text = canon.read_text(encoding="utf-8")
        for heading in ("概述", "详情", "证据", "限制与注意事项", "变更记录"):
            self.assertIn(f"## {heading}", text)
        self.assertIn("status: active", text)
        self.assertIn("verification: pending", text)
        self.assertIn("缓存先失效再写入以保持一致性", text)
        cand_text = cand.read_text(encoding="utf-8")
        self.assertIn("| Status | promoted |", cand_text)
        self.assertIn("晋升结果：", cand_text)
        r = run_script("knowledge_check.py", "canonical", "--instance", self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("knowledge_check.py", "candidates", "--instance", self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Evolution：refine 追加中文变更记录，不破坏章节
        r = run_script("knowledge_evolve.py", "--instance", self.instance,
                       "--id", "KNOW-DEMO-001", "--action", "refine",
                       "--evidence", "补充实测证据", "--note", "补充边界说明")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = canon.read_text(encoding="utf-8")
        self.assertIn("refine：补充边界说明", text)
        self.assertIn("补充实测证据", text)
        self.assertEqual(heading_count(text, "变更记录"), 1)
        r = run_script("knowledge_evolve.py", "--instance", self.instance,
                       "--id", "KNOW-DEMO-001", "--action", "deprecate",
                       "--reason", "已被新方案替代", "--evidence", "评审结论")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("status: deprecated", canon.read_text(encoding="utf-8"))
        r = run_script("pks_check.py", "all", "--instance", self.instance,
                       "--only", "knowledge,candidates")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestG_ScriptOutputs(LanguageTestBase):
    """Test G：Closeout / Scope Change / Evidence 等脚本输出为中文且不重复章节。"""

    def test_feature_script_outputs_chinese_without_duplicates(self):
        fid, fdir = self.create_feature(slug="script-out")
        path = fdir / "FEATURE.md"
        r = self.scope_change(fid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("feature_workflow.py", "closeout", "--instance", self.instance,
                       "--feature-id", fid, "--finding", "可复用经验", "--reusable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertIn("Scope Change v0.2", section(text, "工作流变更记录"))
        self.assertIn("no_candidate", section(text, "证据与知识关联"))
        self.assertEqual(heading_count(text, "变更记录"), 1)
        self.assertEqual(heading_count(text, "工作流变更记录"), 1)
        self.assertEqual(heading_count(text, "证据与知识关联"), 1)
        for legacy in ("## Change log", "## Evidence and knowledge links"):
            self.assertNotIn(legacy, text)

    def test_bug_script_outputs_chinese_without_duplicates(self):
        path = self.create_bug(slug="script-bug")
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "triaged",
                       "--evidence-note", "复现确认", "--owner", "dev-a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "transition", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--to", "in_fix", "--plan", "调查根因")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("bug_workflow.py", "evidence", "--instance", self.instance,
                       "--bug-id", "BUG-DEMO-001", "--scenario", "回归验证",
                       "--regression-command", "mvn -B test", "--result", "Passed",
                       "--evidence-text", "日志")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = path.read_text(encoding="utf-8")
        self.assertIn("mvn -B test", section(text, "回归验证"))
        self.assertIn("-> triaged", section(text, "变更记录"))
        self.assertEqual(heading_count(text, "变更记录"), 1)
        self.assertNotIn("## Regression evidence", text)
        self.assertNotIn("## Change log", text)


if __name__ == "__main__":
    unittest.main()
