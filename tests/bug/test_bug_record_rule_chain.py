# -*- coding: utf-8 -*-
"""PKS-BUG-RECORD-001 回归矩阵（BUG-01～BUG-12）。

背景：Agent 正确路由 bug-incident → bug-workflow 后，未按规则产出正式 BUG
记录（悬空引用 + 过宽只读降级 + 缺创建义务条款）。修复后本文件锁定：

- 工具链行为（真实子进程执行 bug_workflow.py / route_task.py / pks_check.py）；
- 规则层衔接（静态断言 TASK-ROUTING §2.1 / CONTEXT-POLICY §4 / CORE-RULES §1
  的保障与降级条款存在且可执行——Agent 遵循性的规则面）；
- 真实 Agent 全链路遵循性验证在真实实例上单独执行（见
  implementation/reports/PKS-BUG-RECORD-001-REPORT.md §5），不在本文件内伪装。

结果语义：Passed / Failed / Not Run / Blocked；Skipped 不计入 Passed。
退出码：unittest 标准（0 全部通过）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parent.parent.parent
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
PY = sys.executable

BUG_001_SLUG = "login-error"
BUG_001_TITLE = "登录接口 500"


def run_script(script: str, *args: str):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, shell=False)


def json_from_stdout(text: str) -> dict:
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_light_instance(root: Path) -> Path:
    """最小实例：bug_workflow 链路只依赖 project/PROFILE.yaml 的 project.id
    与 Canonical Path（work/bugs 由工具按需创建）。"""
    inst = root / "project-pks"
    (inst / "project").mkdir(parents=True)
    (inst / "project" / "PROFILE.yaml").write_text(
        "project:\n  id: demo\n  name: demo-project\n", encoding="utf-8")
    return inst


def create_bug(inst: Path, *extra, slug=BUG_001_SLUG, title=BUG_001_TITLE):
    return run_script(
        "bug_workflow.py", "create", "--instance", str(inst),
        "--title", title, "--slug", slug, "--severity", "P2",
        "--symptom", "登录返回 500", "--expected", "返回 200",
        "--actual", "返回 500", "--reporter", "dev-a",
        "--confirmed-deviation", *extra)


def bug_files(inst: Path) -> list[Path]:
    d = inst / "work" / "bugs"
    return sorted(d.glob("BUG-*.md")) if d.is_dir() else []


def fm_of(path: Path) -> dict:
    import yaml
    text = path.read_text(encoding="utf-8")
    return yaml.safe_load(text.split("---")[1])


def schema_errors(fm: dict) -> list[str]:
    from jsonschema import Draft7Validator
    schema = json.loads((PRODUCT / "schemas" / "bug.schema.json")
                        .read_text(encoding="utf-8"))
    return [e.message for e in Draft7Validator(schema).iter_errors(fm)]


class ChainBase(unittest.TestCase):
    """每个用例独立最小实例（不依赖 B0/B1，聚焦 BUG 记录链路）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-bugrec-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.instance = make_light_instance(self.tmp)


class TestToolChain(ChainBase):
    """BUG-01/02/10/11/12：创建链路工具行为（真实子进程）。"""

    def test_bug01_confirmed_deviation_creates_record(self):
        """已确认缺陷 + 资产齐全 → 创建正式记录且 Schema 通过。"""
        r = create_bug(self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        files = bug_files(self.instance)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].exists())
        self.assertEqual(files[0].name, f"BUG-DEMO-001-{BUG_001_SLUG}.md")
        errs = schema_errors(fm_of(files[0]))
        self.assertEqual(errs, [], errs[:3])
        self.assertEqual(fm_of(files[0])["status"], "reported")

    def test_bug02_missing_work_dir_created_on_demand(self):
        """work/ 不存在 → 按需创建 Canonical Path，不作为阻断理由。"""
        shutil.rmtree(self.instance / "work", ignore_errors=True)
        self.assertFalse((self.instance / "work").exists())
        r = create_bug(self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        files = bug_files(self.instance)
        self.assertEqual(len(files), 1)
        self.assertTrue((self.instance / "work" / "bugs").is_dir())

    def test_bug10_write_failure_not_reported_complete(self):
        """文件创建失败 → 非零退出 + 明确错误，不得静默报告完成。"""
        # 注入失败：work/bugs 被同名文件占据，目录无法创建
        (self.instance / "work").mkdir()
        (self.instance / "work" / "bugs").write_text("occupied", encoding="utf-8")
        r = create_bug(self.instance)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(bug_files(self.instance), [])

    def test_bug11_index_missing_or_stale_detected(self):
        """创建成功但索引未同步 → 完整性检查发现问题（不虚报一致）。"""
        self.assertEqual(create_bug(self.instance).returncode, 0)
        # 场景 A：绕过工具补一条记录（模拟手工创建），既有索引过期 → MISMATCH
        src = bug_files(self.instance)[0]
        shutil.copy(src, src.with_name("BUG-DEMO-002-out-of-band.md"))
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "index")
        self.assertIn("生成区被修改/过期", r.stdout)
        (self.instance / "state" / "ACTIVE-BUGS.md").unlink()
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "index")
        self.assertIn("索引缺失", r.stdout)
        # 修复路径：index 重建后一致（检查语义：all --only index）
        r = run_script("bug_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "index")
        self.assertIn("生成区与源记录一致", r.stdout)
        self.assertIn("失败=0", r.stdout)

    def test_bug12_existing_conflict_no_overwrite(self):
        """ID 冲突 / 已有同名缺陷文件 → 不覆盖，安全取下一序号。"""
        d = self.instance / "work" / "bugs"
        d.mkdir(parents=True)
        original = d / f"BUG-DEMO-001-{BUG_001_SLUG}.md"
        original.write_text("---\nid: BUG-DEMO-001\nstatus: reported\n"
                            "---\n# 用户已有记录，禁止覆盖\n", encoding="utf-8")
        before = sha(original)
        r = create_bug(self.instance)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sha(original), before, "既有记录被覆盖")
        names = [p.name for p in bug_files(self.instance)]
        self.assertIn(original.name, names)
        self.assertIn("BUG-DEMO-002-login-error.md", names)


class TestIntakeRouting(ChainBase):
    """BUG-03/04/05：分流判定与路由（真实子进程）。"""

    def test_bug03_same_defect_updates_original(self):
        """已存在同一缺陷 → 更新原记录，不新建重复记录。"""
        self.assertEqual(create_bug(self.instance).returncode, 0)
        original = bug_files(self.instance)[0]
        before = sha(original)
        r = run_script("bug_workflow.py", "intake",
                       "--request", "登录接口 500 再次出现",
                       "--confirmed-deviation", "--similar-bug", "BUG-DEMO-001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        verdict = json_from_stdout(r.stdout)
        self.assertEqual(verdict["disposition"], "update_existing_bug")
        self.assertEqual(len(bug_files(self.instance)), 1, "出现重复记录")
        self.assertEqual(sha(original), before, "原记录被误改")

    def test_bug04_unconfirmed_suspicion_not_recorded(self):
        """未确认疑点 → clarify_needed，不创建正式记录。"""
        r = run_script("bug_workflow.py", "intake",
                       "--request", "页面好像有点慢，不确定是不是 bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json_from_stdout(r.stdout)["disposition"], "clarify_needed")
        self.assertEqual(bug_files(self.instance), [])
        # create 侧同样拒绝（双保险）：不带 --confirmed-deviation 的裸 create
        r2 = run_script("bug_workflow.py", "create", "--instance", str(self.instance),
                        "--title", BUG_001_TITLE, "--slug", BUG_001_SLUG)
        self.assertNotEqual(r2.returncode, 0)
        self.assertEqual(bug_files(self.instance), [])

    def test_bug05_new_behavior_routes_feature(self):
        """新增行为需求 → 路由 feature-workflow，不伪装成 BUG。"""
        r = run_script("route_task.py", "--request",
                       "为资产列表新增按月份导出 Excel 的功能")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        result = json_from_stdout(r.stdout)
        self.assertEqual(result["task"]["type"], "new-feature")
        self.assertEqual(result["workflow"]["primary"], "feature-workflow")


class TestRuleConformance(unittest.TestCase):
    """BUG-06/07/08/09：规则层衔接断言（Agent 遵循性的规则面）。"""

    @classmethod
    def setUpClass(cls):
        cls.routing = (PRODUCT / "core" / "retrieval" / "TASK-ROUTING.md"
                       ).read_text(encoding="utf-8")
        cls.context = (PRODUCT / "core" / "agent-system" / "CONTEXT-POLICY.md"
                       ).read_text(encoding="utf-8")
        cls.core = (PRODUCT / "core" / "agent-system" / "CORE-RULES.md"
                    ).read_text(encoding="utf-8")

    def test_bug06_workflow_asset_missing_degrades_not_readonly(self):
        """Workflow 规范缺失 → 降级矩阵 B（Manifest 定位受管资产），非只读中止。"""
        self.assertIn("### 2.1 bug-workflow 执行入口与正式记录保障", self.routing)
        self.assertIn("§3.4 降级矩阵", self.routing)
        self.assertIn("工作流资产缺失不等于启动集缺失", self.context)
        self.assertIn("B. 工作流规范文档缺失", self.context)
        self.assertIn("product-manifest.json", self.context)
        # 降级目标资产真实存在于产品 Manifest（可定位、可执行）
        manifest = json.loads((PRODUCT / "product-manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertIn("tools/workflows/bug_workflow.py", manifest["runtime_scripts"])
        self.assertIn("tools/knowledge/next_id.py", manifest["runtime_scripts"])
        self.assertIn("schemas/bug.schema.json", manifest["schemas"])
        self.assertIn("templates/BUG-TEMPLATE.md", manifest["record_templates"])

    def test_bug07_schema_missing_create_blocked_not_passed(self):
        """Schema 缺失 → 创建与校验分离：规则面 policy C + 工具面响亮失败。"""
        self.assertIn("C. 记录 Schema 缺失", self.context)
        self.assertIn("Blocked", self.context)
        # 工具面：校验不可用时 create 非零退出且不写盘（不静默完成）
        inst = make_light_instance(Path(tempfile.mkdtemp(prefix="pks-bugrec07-")))
        self.addCleanup(shutil.rmtree, inst.parent, ignore_errors=True)
        import unittest.mock as mock
        sys.path.insert(0, str(PRODUCT / "pks_core"))
        sys.path.insert(0, str(PRODUCT / "tools" / "workflows"))
        sys.path.insert(0, str(PRODUCT / "tools" / "knowledge"))
        try:
            import bug_workflow
            with mock.patch.object(bug_workflow, "validate_against",
                                   lambda fm, name: ["simulated: schema unavailable"]):
                rc = bug_workflow.main([
                    "create", "--instance", str(inst), "--title", BUG_001_TITLE,
                    "--slug", BUG_001_SLUG, "--confirmed-deviation"])
            self.assertEqual(rc, 1)  # EXIT_ERROR：响亮失败
            self.assertEqual(bug_files(inst), [])
        finally:
            sys.path.pop(0)
            sys.path.pop(0)
            sys.path.pop(0)

    def test_bug08_no_plain_docs_created_alongside_records(self):
        """普通文档限制生效：链路执行后 work/ 不出现额外说明文档。"""
        inst = make_light_instance(Path(tempfile.mkdtemp(prefix="pks-bugrec08-")))
        self.addCleanup(shutil.rmtree, inst.parent, ignore_errors=True)
        self.assertEqual(create_bug(inst).returncode, 0)
        mds = [p.relative_to(inst / "work").as_posix()
               for p in (inst / "work").rglob("*.md")]
        self.assertEqual(mds, [f"bugs/BUG-DEMO-001-{BUG_001_SLUG}.md"], mds)

    def test_bug09_formal_record_not_blocked_by_doc_rules(self):
        """正式记录不被普通文档规则误拦截（规则面 + 工具面双重保障）。"""
        self.assertIn("不得因用户未单独要求\"创建文档\"而跳过正式记录", self.routing)
        self.assertIn("正式工作记录不属于普通文档", self.routing)
        self.assertIn("是所属工作流的必要产出，不属于\"普通文档\"", self.core)
        # 工具面：正式记录创建不受任何文档限制拦截（真实执行）
        inst = make_light_instance(Path(tempfile.mkdtemp(prefix="pks-bugrec09-")))
        self.addCleanup(shutil.rmtree, inst.parent, ignore_errors=True)
        r = create_bug(inst)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(bug_files(inst)), 1)

    def test_route_guarantee_clauses_present(self):
        """§2.1 保障条款与 §6.1 澄清存在（路由完成 ≠ 工作流完成）。"""
        self.assertIn("路由完成不等于工作流完成", self.routing)
        self.assertIn("禁止在正式记录缺失时报告 bug-workflow 已完成", self.routing)
        self.assertIn("正式工作记录按 §2.1 照常创建", self.routing)
        self.assertIn("必须执行 `bug-workflow`", self.routing)


if __name__ == "__main__":
    unittest.main()
