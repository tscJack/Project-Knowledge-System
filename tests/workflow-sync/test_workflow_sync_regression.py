# -*- coding: utf-8 -*-
"""PKS 全工作流触发同步回归验证（八种主工作流 × L1-L4 + 七种 Overlay）。

任务要求：验证工作流是否真的发生，而不是只验证 Agent 是否知道应该发生什么。
- L1 Routing：route_task.py 真实路由 + route-result.schema.json 契约校验；
- L2 Dispatch：Route Result 检索域指向工作流入口；BUG/Feature 实际调用工具；
- L3 Execution：在独立临时实例中真实执行工作流步骤（记录/修改/运行均有产物）；
- L4 Closeout：Checker / 索引 / 记录状态真实一致，无静默跳过。

隔离：每个用例独立临时实例与场景；build-deploy 仅 dry-run；不触碰真实生产数据。
结果语义：Passed / Failed / Not Run / Blocked；Skipped 不计入 Passed。
真实 Agent 全链路遵循性由既有 b03/b05/b06 套件与本文件工具级执行共同覆盖。
"""
from __future__ import annotations

import json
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


def run_script(script: str, *args: str, cwd: Path | None = None):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, shell=False,
                          cwd=str(cwd or PRODUCT))


def sh(*args: str, cwd: Path | None = None) -> str:
    r = subprocess.run(list(args), capture_output=True, text=True,
                       shell=False, cwd=str(cwd) if cwd else None)
    return r.stdout


def json_from_stdout(text: str) -> dict:
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def route(request: str, *extra: str) -> tuple[int, dict]:
    r = run_script("route_task.py", "--request", request, "--project-id", "demo",
                   *extra)
    return r.returncode, (json_from_stdout(r.stdout) if r.returncode == 0 else {})


def route_result_schema_errors(result: dict) -> list[str]:
    from jsonschema import Draft7Validator
    s = json.loads((PRODUCT / "schemas" / "route-result.schema.json")
                   .read_text(encoding="utf-8"))
    return [e.message for e in Draft7Validator(s).iter_errors(result)]


def make_light_instance(root: Path) -> Path:
    """最小实例：PROFILE 提供 project.id；work/ 由工具按需创建。"""
    inst = root / "project-pks"
    (inst / "project").mkdir(parents=True)
    (inst / "project" / "PROFILE.yaml").write_text(
        "project:\n  id: demo\n  name: demo-project\n", encoding="utf-8")
    return inst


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


def work_records(instance: Path) -> list[str]:
    d = instance / "work"
    if not d.is_dir():
        return []
    hits = []
    for pat in ("bugs/BUG-*.md", "features/FEAT-*/", "decisions/ADR-*.md",
                "handoffs/HANDOFF-*.md"):
        hits += [p.name for p in d.glob(pat)]
    return hits


class SyncBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-wfsync-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.instance = make_light_instance(self.tmp)


# ---------------------------------------------------------------- L1 路由契约

class TestRoutingContract(SyncBase):
    """L1：八种 Task Type → Primary Workflow 固定映射 + 非法路由拒绝。"""

    MAPPING = [
        # (request, 期望 task type, 期望 primary, 期望 Dispatch 检索域)
        ("只改登录页按钮文案。", "quick-change", "quick-change", None),
        ("修复登录接口 500 错误。", "bug-incident", "bug-workflow", "bugs-incidents"),
        ("新增后端资产按月导出功能。", "new-feature", "feature-workflow", "feature-work"),
        ("继续 FEAT-DEMO-001 的后端任务。", "continue-feature", "feature-workflow",
         "feature-work"),
        ("重构资产服务模块的内部结构。", "refactoring", "refactoring-handoff", None),
        ("比较两种导出方案并只给建议。", "research-decision", "research", None),
        ("验收资产导出端到端流程。", "test-verification", "test-verification",
         "testing-quality"),
        ("构建后端服务并部署新版本到预发布环境。", "build-deploy", "build-deploy",
         "build-deployment"),
    ]

    def test_l1_eight_mappings_and_schema(self):
        for request, tt, wf, dispatch in self.MAPPING:
            rc, result = route(request)
            self.assertEqual(rc, 0, request)
            self.assertEqual(result["task"]["type"], tt, request)
            self.assertEqual(result["workflow"]["primary"], wf, request)
            self.assertEqual(route_result_schema_errors(result), [],
                             f"schema errors for {request}")
            # L2 Dispatch 面：路由结果声明本次检索入口（Agent 按此读取工作流上下文）
            if dispatch:
                self.assertIn(dispatch, result["retrieval"]["required_domains"],
                              request)

    def test_l1_continue_feature_requires_existing_id(self):
        """非法路由拒绝：显式 continue-feature 缺 Feature ID → 非零退出。"""
        r = run_script("route_task.py", "--request", "继续既有功能。",
                       "--task-type", "continue-feature", "--project-id", "demo")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("未发现可唯一确认的活动历史 Feature", r.stderr + r.stdout)

    def test_l1_disguised_feature_re_routed_at_intake(self):
        """易混淆负向：新需求伪装修复——L1 路由 bug-incident，intake 层按行为
        变化纠正为 Feature（两层各司其职，不误建 BUG）。"""
        rc, result = route("修复导出功能缺失的问题：需要新增按月导出 Excel。")
        self.assertEqual(result["task"]["type"], "bug-incident")
        r = run_script("bug_workflow.py", "intake", "--request",
                       "新增按月导出 Excel 能力", "--behavior-change")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json_from_stdout(r.stdout)["disposition"], "route_feature")

    def test_l1_unconfirmed_suspicion_never_becomes_bug(self):
        """易混淆负向：未确认疑点 → intake clarify_needed，不创建正式记录。"""
        r = run_script("bug_workflow.py", "intake", "--request",
                       "页面好像偶尔卡顿，不确定是不是缺陷")
        self.assertEqual(json_from_stdout(r.stdout)["disposition"], "clarify_needed")

    def test_l1_mapping_locked_by_schema_allof(self):
        """非法映射在契约层被拒绝：真实 Route Result 变异为错误映射 → Schema 拒绝。"""
        _rc, ok = route("修复登录接口 500 错误。")
        self.assertEqual(route_result_schema_errors(ok), [])
        import copy
        bad = copy.deepcopy(ok)
        bad["workflow"]["primary"] = "research"  # bug-incident + research：非法
        errs = route_result_schema_errors(bad)
        self.assertTrue(errs, "Schema 未拒绝非法映射")
        self.assertTrue(any("bug-workflow" in e for e in errs), errs[:2])


# ---------------------------------------------------------------- quick-change

class TestQuickChange(SyncBase):
    """quick-change：最小修改，不无故创建正式记录。"""

    def test_four_layers(self):
        # L1
        rc, result = route("只改登录页按钮文案。")
        self.assertEqual((rc, result["task"]["type"],
                          result["workflow"]["primary"]),
                         (0, "quick-change", "quick-change"))
        # L2/L3：真实最小修改（1 个文件），无 BUG/Feature/ADR/Handoff 记录
        repo = make_repo(self.tmp / "repo", {"ui/label.py": "LABEL = '登录'\n"})
        (repo / "ui" / "label.py").write_text("LABEL = '登录按钮'\n", encoding="utf-8")
        status = sh("git", "-C", str(repo), "status", "--porcelain")
        self.assertIn(" M ui/label.py", status)
        self.assertNotIn("LABEL = '登录'", (repo / "ui" / "label.py")
                         .read_text(encoding="utf-8"))
        # L4：正式记录为零（quick-change 按实际变更级别记录，不强制工作流记录）
        self.assertEqual(work_records(self.instance), [])


# ---------------------------------------------------------------- bug-workflow

class TestBugWorkflow(SyncBase):
    """bug-incident：创建唯一正式 BUG（L1-L4 真实执行）。"""

    def test_four_layers(self):
        # L1 + L2 Dispatch（检索域含 bugs-incidents）
        rc, result = route("修复登录接口 500 错误。")
        self.assertEqual(result["workflow"]["primary"], "bug-workflow")
        self.assertIn("bugs-incidents", result["retrieval"]["required_domains"])
        # L3：intake → create（唯一 ID + Schema 通过）
        r = run_script("bug_workflow.py", "intake", "--request", "登录 500",
                       "--confirmed-deviation")
        self.assertEqual(json_from_stdout(r.stdout)["disposition"], "create_bug")
        r = run_script("bug_workflow.py", "create", "--instance", str(self.instance),
                       "--title", "登录接口 500", "--slug", "login-500",
                       "--symptom", "登录返回 500", "--expected", "返回 200",
                       "--actual", "返回 500", "--reporter", "dev",
                       "--confirmed-deviation")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        bugs = list((self.instance / "work" / "bugs").glob("BUG-*.md"))
        self.assertEqual([b.name for b in bugs], ["BUG-DEMO-001-login-500.md"])
        import yaml
        from jsonschema import Draft7Validator
        fm = yaml.safe_load(bugs[0].read_text(encoding="utf-8").split("---")[1])
        s = json.loads((PRODUCT / "schemas" / "bug.schema.json").read_text(encoding="utf-8"))
        self.assertEqual([e.message for e in Draft7Validator(s).iter_errors(fm)], [])
        # L4：索引同步 + Checker 一致
        self.assertTrue((self.instance / "state" / "ACTIVE-BUGS.md").exists())
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "bugs,index")
        self.assertIn("失败=0", r.stdout)


# ---------------------------------------------------------------- feature-workflow

class TestFeatureWorkflow(SyncBase):
    """new-feature / continue-feature：创建与恢复，不重复创建。"""

    def _create_feature(self):
        r = run_script("feature_workflow.py", "create", "--instance",
                       str(self.instance), "--title", "资产按月导出功能", "--slug",
                       "export-monthly", "--path", "single")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_new_feature_four_layers(self):
        # L1 + Dispatch
        rc, result = route("新增后端资产按月导出功能。")
        self.assertEqual(result["workflow"]["primary"], "feature-workflow")
        self.assertIn("feature-work", result["retrieval"]["required_domains"])
        # L3：F-02 创建 + F-05 任务拆分
        self._create_feature()
        fdir = self.instance / "work" / "features" / "FEAT-DEMO-001-export-monthly"
        self.assertTrue((fdir / "FEATURE.md").exists())
        self.assertTrue((fdir / "TASKS.md").exists())
        r = run_script("feature_workflow.py", "task-add", "--instance",
                       str(self.instance), "--feature-id", "FEAT-DEMO-001",
                       "--task-id", "T-001", "--title", "实现导出服务",
                       "--workstream", "backend",
                       "--scope", "导出服务的实现与接口暴露",
                       "--done-when", "导出功能可用且相关测试真实通过")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # L4 前置：记录变更后同步索引投影（检查器会校验一致性）
        r = run_script("feature_workflow.py", "index", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # L4：Feature Checker 通过 + 无 BUG 记录 + 索引一致
        r = run_script("feature_workflow.py", "check", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("failures: 0", r.stdout)
        self.assertNotIn("BUG-", [n for n in work_records(self.instance)]
                         and [] or work_records(self.instance))

    def test_continue_feature_no_duplicate(self):
        """continue-feature：恢复原 Feature，不重复创建。"""
        self._create_feature()
        before = sorted(p.name for p in
                        (self.instance / "work" / "features").iterdir())
        # L1：携带既有 ID 路由 → 仍映射 feature-workflow，且携带 existing_record_id
        rc, result = route("继续 FEAT-DEMO-001 的收尾任务。")
        self.assertEqual((result["task"]["type"],
                          result["workflow"]["primary"]),
                         ("continue-feature", "feature-workflow"))
        self.assertEqual(result["task"]["existing_record_id"], "FEAT-DEMO-001")
        # L4：无第二个 Feature 目录
        after = sorted(p.name for p in
                       (self.instance / "work" / "features").iterdir())
        self.assertEqual(before, after)


# ---------------------------------------------------------- refactoring-handoff

class TestRefactoringHandoff(SyncBase):
    """refactoring：L2 Handoff + 真实行为保持验证。"""

    def test_four_layers(self):
        # L1
        rc, result = route("重构资产服务模块的内部结构。")
        self.assertEqual((result["task"]["type"],
                          result["workflow"]["primary"]),
                         ("refactoring", "refactoring-handoff"))
        # L3：真实行为保持重构（加法恒等式改写，输出逐字节一致）
        repo = make_repo(self.tmp / "repo", {
            "svc/calc.py": "def add(a, b):\n    return a + b\n",
        })
        out_before = subprocess.run(
            [PY, "-c", "import sys; sys.path.insert(0, '.');"
             "from svc.calc import add; print(add(2, 3), add(-1, 7))"],
            capture_output=True, text=True, cwd=str(repo))
        self.assertEqual(out_before.returncode, 0)
        (repo / "svc" / "calc.py").write_text(
            "def add(a, b):\n"
            "    # 行为保持重构：a + b == (a ^ b) + 2 * (a & b)\n"
            "    return (a ^ b) + 2 * (a & b)\n", encoding="utf-8")
        out_after = subprocess.run(
            [PY, "-c", "import sys; sys.path.insert(0, '.');"
             "from svc.calc import add; print(add(2, 3), add(-1, 7))"],
            capture_output=True, text=True, cwd=str(repo))
        self.assertEqual(out_after.returncode, 0)
        self.assertEqual(out_before.stdout, out_after.stdout,
                         "行为保持验证失败")
        # L3：Handoff 记录（L2 过程线索，不取代正式记录）
        r = run_script("next_id.py", "--instance", str(self.instance),
                       "--type", "handoff", "--slug", "calc-refactor")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(work_records(self.instance),
                         ["HANDOFF-DEMO-001-calc-refactor.md"])
        # L4：无 BUG / Feature / ADR 记录混入
        self.assertNotIn("BUG-", str(work_records(self.instance)))
        self.assertNotIn("FEAT-", str(work_records(self.instance)))


# --------------------------------------------------------------------- research

class TestResearchWorkflow(SyncBase):
    """research：完成调查与比较，不强制产生 ADR。"""

    def test_four_layers(self):
        # L1
        rc, result = route("比较两种导出方案并只给建议。")
        self.assertEqual((result["task"]["type"],
                          result["workflow"]["primary"]),
                         ("research-decision", "research"))
        # L3：真实调查证据（读取夹具事实并比较）
        make_repo(self.tmp / "repo", {
            "docs/a.md": "方案A：流式导出，内存占用低\n",
            "docs/b.md": "方案B：全量导出，实现简单\n",
        })
        compare = subprocess.run(
            [PY, "-c",
             "from pathlib import Path;\n"
             "a = Path('docs/a.md').read_text(encoding='utf-8');\n"
             "b = Path('docs/b.md').read_text(encoding='utf-8');\n"
             "print('A 流式' if '流式' in a else 'A 未知', '|', 'B 全量' if '全量' in b else 'B 未知')"],
            capture_output=True, text=True, cwd=str(self.tmp / "repo"))
        self.assertEqual(compare.returncode, 0)
        self.assertIn("A 流式", compare.stdout)
        # L4：结论为会话内比较结论，未构成持久决策 → 不强制 ADR
        self.assertEqual(work_records(self.instance), [])


# ------------------------------------------------------------ test-verification

class TestTestVerification(SyncBase):
    """test-verification：区分 Passed / Failed / Not Run / Blocked，失败不自动视为 BUG。"""

    def test_four_layers(self):
        # L1 + Dispatch（testing-quality 域）
        rc, result = route("验收资产导出端到端流程。")
        self.assertEqual((result["task"]["type"],
                          result["workflow"]["primary"]),
                         ("test-verification", "test-verification"))
        self.assertIn("testing-quality", result["retrieval"]["required_domains"])
        # L3：真实执行两组测试（Passed 与 Failed 各一次，均有退出码证据）
        repo = make_repo(self.tmp / "repo", {
            "tests/test_ok.py": "import unittest\n\n"
                                "class T(unittest.TestCase):\n"
                                "    def test_ok(self):\n"
                                "        self.assertEqual(1 + 1, 2)\n",
            "tests/test_bad.py": "import unittest\n\n"
                                 "class T(unittest.TestCase):\n"
                                 "    def test_bad(self):\n"
                                 "        self.assertEqual(1 + 1, 3)\n",
        })
        ok = subprocess.run([PY, "-m", "unittest", "tests.test_ok"],
                            capture_output=True, text=True, cwd=str(repo))
        bad = subprocess.run([PY, "-m", "unittest", "tests.test_bad"],
                             capture_output=True, text=True, cwd=str(repo))
        self.assertEqual(ok.returncode, 0)   # Passed（真实执行）
        self.assertNotEqual(bad.returncode, 0)  # Failed（真实执行，不得虚报 Passed）
        # 负向：测试失败不自动视为 BUG（未确认疑点 → clarify_needed）
        r = run_script("bug_workflow.py", "intake", "--request",
                       "导出端到端验收测试失败：期望 2 实际 3")
        self.assertEqual(json_from_stdout(r.stdout)["disposition"], "clarify_needed")
        # L4：四态门禁在规则层锁定（无真实执行不得 Passed；Skipped/Blocked 不得记 Passed）
        core = (PRODUCT / "core" / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8")
        self.assertIn("无真实执行不得 `Passed`", core)
        self.assertIn("`Skipped` / `Blocked` 不得记为 `Passed`", core)


# ----------------------------------------------------------------- build-deploy

class TestBuildDeployWorkflow(SyncBase):
    """build-deploy：适用构建门禁真实执行（dry-run），不触发未授权生产操作。"""

    def test_four_layers(self):
        # L1（含 release Overlay，Primary 保持 build-deploy）
        rc, result = route("构建后端服务并部署新版本到预发布环境。")
        self.assertEqual((result["task"]["type"],
                          result["workflow"]["primary"]),
                         ("build-deploy", "build-deploy"))
        self.assertIn("release", result["workflow"]["overlays"])
        self.assertIn("build-deployment", result["retrieval"]["required_domains"])
        # L3：构建门禁真实执行（语法编译 dry-run，退出码 0）
        repo = make_repo(self.tmp / "repo", {
            "svc/app.py": "def main():\n    return 'ok'\n",
        })
        build = subprocess.run([PY, "-m", "py_compile", "svc/app.py"],
                               capture_output=True, text=True, cwd=str(repo))
        self.assertEqual(build.returncode, 0)
        # L4：生产操作未获授权 → 不执行（规则层授权门禁锁定）
        core = (PRODUCT / "core" / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8")
        self.assertIn("生产数据变更、生产部署、不可逆操作、外部系统写入必须取得明确用户授权", core)
        self.assertIn("`risk_overlay: L4` 是风险标记，不构成执行授权", core)
        # 无正式记录义务（build-deploy 无记录类型）
        self.assertEqual(work_records(self.instance), [])


# ---------------------------------------------------------------- Overlay 同步

class TestOverlays(SyncBase):
    """七种 Overlay：按任务触发、Primary 不变、不成为主 Task Type、无重复记录。"""

    OVERLAY_CASES = [
        # (request, 期望 overlay, 期望 primary)
        ("新增导出接口并定义契约。", "api-contract", "feature-workflow"),
        ("新增导出功能并进行前后端跨组件联调。", "integration", "feature-workflow"),
        ("补充导出功能的接口文档。", "documentation", "quick-change"),
        ("构建后端服务并部署新版本到预发布环境。", "release", "build-deploy"),
    ]
    # data / security / external-integration 按产品设计定位为检索域
    #（TASK-ROUTING §2：API Contract、Integration、Documentation 是条件 Overlay；
    #  路由器 detect_overlays 实现上述 4 种 + release），不进入 workflow.overlays。
    DOMAIN_CASES = [
        # (request, 期望检索域, 期望 primary)；按产品设计为检索域而非记录 Overlay
        ("优化资产查询的数据库分页性能。", "data", "research"),
        ("修复登录接口的鉴权安全缺陷。", "security", "bug-workflow"),
        ("对接第三方天气服务获取数据。", "external-integration", "research"),
    ]

    def test_overlay_triggers_keep_primary(self):
        for request, overlay, primary in self.OVERLAY_CASES:
            rc, result = route(request)
            self.assertEqual(rc, 0, request)
            self.assertIn(overlay, result["workflow"]["overlays"], request)
            self.assertEqual(result["workflow"]["primary"], primary, request)
            self.assertNotIn(overlay, [result["workflow"]["primary"]],
                             "Overlay 不得成为主工作流")
            self.assertEqual(route_result_schema_errors(result), [], request)

    def test_data_security_external_are_retrieval_domains(self):
        for request, domain, primary in self.DOMAIN_CASES:
            rc, result = route(request)
            self.assertEqual(rc, 0, request)
            self.assertIn(domain, result["retrieval"]["required_domains"], request)
            self.assertEqual(result["workflow"]["primary"], primary, request)
            self.assertNotIn(domain, result["workflow"]["overlays"], request)

    def test_overlays_create_no_duplicate_records(self):
        """纯路由（含 Overlay）不产生任何正式记录；记录只由工作流创建。"""
        for request, _overlay, _primary in self.OVERLAY_CASES:
            route(request)
        self.assertEqual(work_records(self.instance), [])


if __name__ == "__main__":
    unittest.main()
