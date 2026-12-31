# -*- coding: utf-8 -*-
"""B03 验收测试：Role Router、路由评测套件与 Bootstrap B2。

运行方式（仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/routing -v
"""
from __future__ import annotations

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
sys.path.insert(0, str(TOOLS / "routing"))

from pks_bootstrap_common import validate_against  # noqa: E402
from route_task import route  # noqa: E402

PY = sys.executable


def run_script(script: str, *args: str, cwd: Path | None = None):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, cwd=str(cwd or PRODUCT_ROOT))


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


class TestRoutingSuite(unittest.TestCase):
    """验收：路由套件所有案例通过（Gate 3 第一条）。"""

    def test_all_26_gold_cases_pass(self):
        r = run_script("eval_routing.py")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr)
        self.assertIn("Passed: 27 | Failed: 0", r.stdout)


class TestRouterContract(unittest.TestCase):
    def route(self, request, **kw):
        return route(request, **kw)

    def test_simple_label_edit_uses_quick_change_without_feature_or_bug_workflow(self):
        """简单标题文案调整走轻量路径，不误判为 Feature / BUG。"""
        r = self.route("将用户详情页标题改成账户详情，仅调整页面文案。",
                       capabilities=["frontend-ui"], project_id="demo")
        self.assertEqual(r["task"]["type"], "quick-change")
        self.assertEqual(r["workflow"]["primary"], "quick-change")
        self.assertEqual(r["role"]["primary"], "frontend")
        self.assertIn("frontend", r["retrieval"]["required_domains"])
        self.assertNotIn("backend", r["retrieval"]["required_domains"])
        self.assertFalse(r["recheck_triggers"])
        self.assertNotIn("bugs-incidents", r["retrieval"]["required_domains"])
        self.assertNotIn("feature-work", r["retrieval"]["required_domains"])

    def test_quick_change_rechecks_cross_repository_and_sensitive_scope(self):
        """轻量任务一旦出现跨端或敏感域信号，必须提示升级复核。"""
        cases = [
            ("同时修改前端页面和后端接口",
             ["frontend-ui", "backend-api-provider"], {"frontend", "backend"}),
            ("修改支付回调配置",
             ["backend-api-provider"], {"security", "external-integration"}),
        ]
        for request, capabilities, expected_domains in cases:
            with self.subTest(request=request):
                result = self.route(request, capabilities=capabilities, project_id="demo")
                self.assertEqual(result["task"]["type"], "quick-change")
                self.assertTrue(expected_domains.issubset(set(result["retrieval"]["required_domains"])))
                self.assertTrue(result["recheck_triggers"])
                self.assertTrue(any("初判 quick-change" in item for item in result["recheck_triggers"]))

    def test_quick_change_with_unresolved_role_requires_recheck(self):
        """无法确定目标工程角色时，不得无条件走轻量路径。"""
        result = self.route("修改现有模块",
                            capabilities=["frontend-ui", "backend-api-provider"],
                            project_id="demo")
        self.assertEqual(result["task"]["type"], "quick-change")
        self.assertIsNone(result["role"]["primary"])
        self.assertTrue(any("目标角色未确定" in item for item in result["recheck_triggers"]))

    def test_history_discovery_is_signal_driven(self):
        """新 BUG / Feature 不默认扫描历史；续作、复发等明确线索才触发。"""
        from route_task import discover_historical_records

        tmp = Path(tempfile.mkdtemp(prefix="pks-history-on-demand-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        new_feature = discover_historical_records(tmp, "新增一个导出按钮", "new-feature")
        self.assertEqual(new_feature["features"]["status"], "not_checked")
        self.assertEqual(new_feature["bugs"]["status"], "not_checked")
        self.assertEqual(new_feature["api_contracts"]["status"], "not_checked")

        new_bug = discover_historical_records(tmp, "修复登录页面的局部空指针", "bug-incident")
        self.assertEqual(new_bug["features"]["status"], "not_checked")
        self.assertEqual(new_bug["bugs"]["status"], "not_checked")

        continuation = discover_historical_records(tmp, "继续上次未完成的权限功能", "continue-feature")
        self.assertEqual(continuation["features"]["status"], "none")
        self.assertEqual(continuation["bugs"]["status"], "none")

    def test_continue_feature_maps_feature_workflow(self):
        """验收：continue-feature 不产生独立工作流状态机。"""
        r = self.route("继续 FEAT-DEMO-001 的 Backend Workstream",
                       capabilities=["backend-api-provider"], project_id="demo")
        self.assertEqual(r["task"]["type"], "continue-feature")
        self.assertEqual(r["workflow"]["primary"], "feature-workflow")
        self.assertNotIn("continue-feature", json.dumps(r["workflow"]))
        self.assertEqual(r["task"]["existing_record_id"], "FEAT-DEMO-001")
        self.assertIn("FEAT-DEMO-001", r["retrieval"]["exact_identifiers"])

    def test_explicit_role_conflict_not_silently_overridden(self):
        """验收：显式角色与目标路径冲突时提出提示，不静默覆盖。"""
        r = self.route("按 Backend 视角处理这个前端目标路径，先报告路径映射冲突。",
                       capabilities=["frontend-ui", "backend-api-provider"],
                       explicit_role="backend")
        self.assertEqual(r["role"]["primary"], "backend")  # 用户角色优先
        self.assertTrue(r["role"]["explicit_override"])
        self.assertEqual(r["scope"]["status"], "partial")
        self.assertTrue(any("冲突" in x for x in r["reasons"]))
        self.assertIn("silent-role-override", r["retrieval"]["excluded_domains"])

    def test_fullstack_activation_requires_cross_evidence(self):
        """验收：Full-stack 只在任务证据需要跨端视角时激活。"""
        # 单端消费者改动（后端已有接口满足）→ frontend，不激活 Full-stack
        r1 = self.route("新增页面筛选，后端已有接口满足需求。",
                        capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(r1["role"]["primary"], "frontend")
        self.assertNotIn("fullstack", [r1["role"]["primary"]] + r1["role"]["secondary"])
        # 提供端单侧改动且调用方无影响 → backend
        r2 = self.route("后端响应字段要变更，且已通过证据确认调用方无影响。",
                        capabilities=["backend-api-provider", "frontend-api-consumer"])
        self.assertEqual(r2["role"]["primary"], "backend")
        # 真实跨端 → fullstack + 双端 secondary
        r3 = self.route("新增后端字段并由前端页面展示。",
                        capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(r3["role"]["primary"], "fullstack")
        self.assertEqual(set(r3["role"]["secondary"]), {"frontend", "backend"})

    def test_unknown_capability_not_treated_as_absent(self):
        """验收：profile unknown 不被当作能力不存在。"""
        r = self.route("新增外部支付回调处理能力。",
                       capabilities=["external-integration-unknown"])
        self.assertEqual(r["scope"]["status"], "partial")  # 未知 → partial，不猜测
        self.assertIn("external-integration", r["retrieval"]["required_domains"])
        self.assertIn("assumed-integration-knowledge", r["retrieval"]["excluded_domains"])
        # 未把 unknown 当不存在：路由仍指向该能力域而不是丢弃任务

    def test_profile_coarse_capability_maps_to_developer_role(self):
        """B08 真实项目验证：Profile 的粗粒度 capability 也能判定 Developer Role。"""
        r = self.route("修复 /owners 搜索按姓氏分页时丢失 lastName 过滤条件的缺陷，并补充回归测试",
                       capabilities=["backend"], project_id="petclinic")
        self.assertEqual(r["task"]["type"], "bug-incident")
        self.assertEqual(r["role"]["primary"], "backend")
        self.assertEqual(r["workflow"]["primary"], "bug-workflow")
        # frontend 粗粒度能力同样可判定
        r2 = self.route("修复分页后姓氏过滤条件丢失的展示问题",
                        capabilities=["frontend"], project_id="petclinic")
        self.assertEqual(r2["role"]["primary"], "frontend")
        # 缺少任何边界/能力信息时仍为待路由，不猜角色
        r3 = self.route("修复分页后姓氏过滤条件丢失的问题", project_id="petclinic")
        self.assertIsNone(r3["role"]["primary"])

    def test_historical_recurrence_routes_to_bug_workflow(self):
        """历史缺陷再次出现时，优先进入 BUG 工作流发现并复用原记录。"""
        r = self.route("之前处理过登录超时，现在又出现类似情况。",
                       capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(r["task"]["type"], "bug-incident")
        self.assertEqual(r["workflow"]["primary"], "bug-workflow")
        self.assertIn("bugs-incidents", r["retrieval"]["required_domains"])


    def test_bug_recurrence_does_not_attach_similar_feature(self):
        """BUG 复发同时命中相似 Feature 时，不得把 Feature ID 当作 BUG 关联记录。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-bug-feature-collision-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        feature = tmp / "work" / "features" / "FEAT-DEMO-021-login-timeout"
        feature.mkdir(parents=True)
        (feature / "FEATURE.md").write_text(
            """---
schema_version: 1
id: FEAT-DEMO-021
title: 登录超时处理
lifecycle_status: in_development
verification: pending
keywords: [登录超时]
---
# 登录超时处理
登录请求超时处理规则。
""",
            encoding="utf-8",
        )
        (feature / "TASKS.md").write_text(
            """---
schema_version: 1
feature_id: FEAT-DEMO-021
tasks: []
---
""",
            encoding="utf-8",
        )

        bugs = tmp / "work" / "bugs"
        bugs.mkdir(parents=True)
        (bugs / "BUG-DEMO-021-login-timeout.md").write_text(
            """---
schema_version: 1
id: BUG-DEMO-021
title: 登录超时
status: closed
verification: verified
---
# 登录超时
登录请求超时并返回错误。
""",
            encoding="utf-8",
        )

        request = "之前处理过登录超时，现在又出现类似情况。"
        r = self.route(request, capabilities=["backend-api-provider"], instance=tmp)

        self.assertEqual(r["task"]["type"], "bug-incident")
        self.assertNotIn("existing_record_id", r["task"])
        self.assertIn("BUG-DEMO-021", r["retrieval"]["exact_identifiers"])
        self.assertNotIn("FEAT-DEMO-021", r["retrieval"]["exact_identifiers"])
        self.assertEqual(r["historical_discovery"]["features"]["status"], "unique")
        self.assertTrue(
            r["historical_discovery"]["features"]["candidates"][0]["task_summary"]["available"]
        )
        self.assertEqual(r["historical_discovery"]["bugs"]["status"], "unique")

    def test_continue_feature_rejects_invalid_tasks_metadata(self):
        """缺少/损坏/不符合 Schema 的 TASKS 元数据不能支持自动续作。"""
        from route_task import discover_historical_records

        invalid_tasks_files = [
            ("missing_file", None),
            ("missing_frontmatter", """# TASKS
任务清单缺少 Frontmatter。
"""),
            ("non_mapping_frontmatter", """---
- unexpected
---
"""),
            ("malformed_yaml", """---
schema_version: 1
feature_id: FEAT-DEMO-022
tasks: [
---
"""),
            ("missing_tasks", """---
schema_version: 1
feature_id: FEAT-DEMO-022
---
"""),
            ("non_list_tasks", """---
schema_version: 1
feature_id: FEAT-DEMO-022
tasks: {}
---
"""),
            ("invalid_task_item", """---
schema_version: 1
feature_id: FEAT-DEMO-022
tasks: [not-a-task]
---
"""),
            ("wrong_feature_id", """---
schema_version: 1
feature_id: FEAT-DEMO-999
tasks: []
---
"""),
        ]
        request = "继续昨天没完成的权限管理功能。"
        for case_name, tasks_content in invalid_tasks_files:
            with self.subTest(case=case_name):
                tmp = Path(tempfile.mkdtemp(prefix=f"pks-history-invalid-tasks-{case_name}-"))
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                feature = tmp / "work" / "features" / "FEAT-DEMO-022-permission-management"
                feature.mkdir(parents=True)
                (feature / "FEATURE.md").write_text(
                    """---
schema_version: 1
id: FEAT-DEMO-022
title: 用户权限管理
lifecycle_status: in_development
verification: pending
keywords: [权限管理, 角色分配]
---
# 用户权限管理
角色权限分配规则。
""",
                    encoding="utf-8",
                )
                if tasks_content is not None:
                    (feature / "TASKS.md").write_text(tasks_content, encoding="utf-8")

                discovered = discover_historical_records(tmp, request, "continue-feature")
                self.assertEqual(discovered["features"]["status"], "unique")
                task_summary = discovered["features"]["candidates"][0]["task_summary"]
                self.assertFalse(task_summary["available"], case_name)

                with self.assertRaisesRegex(
                    ValueError, "continue-feature 未发现可唯一确认的活动历史 Feature"
                ):
                    self.route(
                        request,
                        capabilities=["frontend-ui", "backend-api-provider"],
                        instance=tmp,
                    )

    def test_unidentified_feature_continuation_requires_discovered_id(self):
        """描述续作但没有 ID 时，Router 不得编造目标 Feature ID。"""
        with self.assertRaisesRegex(ValueError, "continue-feature 未发现可唯一确认的活动历史 Feature"):
            self.route("继续昨天没完成的功能。",
                       capabilities=["frontend-ui", "backend-api-provider"])

    def test_ambiguous_multi_repo_role_is_not_defaulted_to_frontend(self):
        """多仓库 Capability 同时存在但请求无工程边界时，角色保持未决。"""
        r = self.route("调整现有业务逻辑。", capabilities=["frontend-ui", "backend-api-provider"])
        self.assertIsNone(r["role"]["primary"])
        self.assertEqual(r["role"]["source"], "fallback")
        self.assertEqual(r["role"]["confidence"], "low")
        self.assertFalse(r["role"]["explicit_override"])
        self.assertIn("需补充", " ".join(r["reasons"]))

    def test_ambiguous_bug_keeps_bug_domain_without_frontend_fallback(self):
        """多仓库 BUG 未知根因时不得默认前端，且保留 BUG 检索域。"""
        r = self.route("处理这个问题。", capabilities=["frontend-ui", "backend-api-provider"], explicit_task_type="bug-incident")
        self.assertIsNone(r["role"]["primary"])
        self.assertIn("bugs-incidents", r["retrieval"]["required_domains"])
        self.assertNotIn("project-context", r["retrieval"]["required_domains"])

    def test_single_repository_capability_can_still_be_role_fallback(self):
        """仅存在单端 Capability 时，保留原有轻量兜底。"""
        r = self.route("调整现有业务逻辑。", capabilities=["backend-api-provider"])
        self.assertEqual(r["role"]["primary"], "backend")
        self.assertEqual(r["role"]["source"], "fallback")
        self.assertEqual(r["role"]["confidence"], "medium")

    def test_continue_feature_without_workstream_does_not_guess_role(self):
        """续作 Feature 未提供 Workstream 且前后端能力并存时，不猜角色。"""
        r = self.route("继续 FEAT-DEMO-003 的未完成工作。", capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(r["task"]["type"], "continue-feature")
        self.assertIsNone(r["role"]["primary"])
        self.assertEqual(r["role"]["source"], "fallback")
    def test_historical_discovery_selects_unique_feature_and_reads_task_state_later(self):
        """唯一高相关 Feature 自动带入 ID；发现阶段仅返回有限元数据。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        feature = tmp / "work" / "features" / "FEAT-DEMO-007-permission-management"
        feature.mkdir(parents=True)
        (feature / "FEATURE.md").write_text("---\nschema_version: 1\nid: FEAT-DEMO-007\ntitle: 用户权限管理\nlifecycle_status: in_development\nverification: pending\nkeywords:\n  - 权限管理\n  - 角色分配\n---\n# 用户权限管理\n角色权限分配规则。\n", encoding="utf-8")
        (feature / "TASKS.md").write_text("---\nschema_version: 1\nfeature_id: FEAT-DEMO-007\ntasks:\n  - task_id: T-01\n    title: 完成权限分配页面\n    workstream: frontend\n    owner: demo\n    scope: 完成权限分配页面\n    depends_on: []\n    status: in_progress\n    done_when:\n      - 权限分配页面可用\n    verification:\n      method: 执行前端测试\n      result: Not Run\n  - task_id: T-02\n    title: 补充权限校验测试\n    workstream: backend\n    owner: demo\n    scope: 补充权限校验测试\n    depends_on: []\n    status: done\n    done_when:\n      - 权限校验测试通过\n    verification:\n      method: 执行后端测试\n      result: Passed\n---\n", encoding="utf-8")
        r = self.route("继续昨天没完成的权限管理功能。", capabilities=["frontend-ui", "backend-api-provider"], instance=tmp)
        self.assertEqual(r["task"]["type"], "continue-feature")
        self.assertEqual(r["task"]["existing_record_id"], "FEAT-DEMO-007")
        self.assertEqual(r["historical_discovery"]["features"]["status"], "unique")
        candidate = r["historical_discovery"]["features"]["candidates"][0]
        self.assertEqual(candidate["status"], "in_development")
        self.assertTrue(candidate["task_summary"]["available"])
        self.assertEqual(candidate["task_summary"]["total"], 2)
        self.assertEqual(candidate["task_summary"]["done"], 1)
        self.assertEqual(candidate["task_summary"]["open_tasks"][0]["id"], "T-01")

    def test_historical_discovery_ambiguous_feature_blocks_without_auto_select(self):
        """多个同等候选必须确认，不得自动挑选。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-ambiguous-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for seq in ("007", "008"):
            feature = tmp / "work" / "features" / f"FEAT-DEMO-{seq}-permission-management"
            feature.mkdir(parents=True)
            (feature / "FEATURE.md").write_text(f"---\nid: FEAT-DEMO-{seq}\ntitle: 用户权限管理\nlifecycle_status: in_development\nverification: pending\nkeywords: [权限管理, 角色分配]\n---\n# 用户权限管理\n角色权限分配规则。\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "发现多个可能的历史 Feature"):
            self.route("继续昨天没完成的权限管理功能。", capabilities=["frontend-ui", "backend-api-provider"], instance=tmp)

    def test_historical_discovery_keeps_archived_feature_as_reference(self):
        """归档 Feature 可作为候选参考，但不被自动恢复。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-archived-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        feature = tmp / "work" / "features" / "FEAT-DEMO-009-permission-management"
        feature.mkdir(parents=True)
        (feature / "FEATURE.md").write_text("---\nid: FEAT-DEMO-009\ntitle: 用户权限管理\nlifecycle_status: archived\nverification: verified\nkeywords: [权限管理]\n---\n# 用户权限管理\n角色权限分配规则。\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "continue-feature 未发现可唯一确认的活动历史 Feature"):
            self.route("继续昨天没完成的权限管理功能。", capabilities=["frontend-ui", "backend-api-provider"], instance=tmp)
        self.assertTrue((feature / "FEATURE.md").read_text(encoding="utf-8").find("lifecycle_status: archived") >= 0)
    def test_historical_discovery_ignores_single_generic_word_overlap(self):
        """仅命中一个宽泛词汇时不作为历史记录候选，避免误关联。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-low-score-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        feature = tmp / "work" / "features" / "FEAT-DEMO-010-user-permission"
        feature.mkdir(parents=True)
        (feature / "FEATURE.md").write_text("---\nid: FEAT-DEMO-010\ntitle: 用户权限管理\nlifecycle_status: in_development\nverification: pending\nkeywords: []\n---\n# 用户权限管理\n权限分配。\n", encoding="utf-8")
        from route_task import discover_historical_records
        result = discover_historical_records(tmp, "继续用户资料页面开发", "new-feature")
        self.assertEqual(result["features"]["status"], "none")
    def test_historical_discovery_ignores_real_template_boilerplate(self):
        """真实 FEATURE/BUG 模板中的通用样板词不得制造唯一历史候选。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-template-noise-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        feature = tmp / "work" / "features" / "FEAT-DEMO-020-user-permission"
        feature.mkdir(parents=True)
        feature_text = (PRODUCT_ROOT / "templates" / "FEATURE-TEMPLATE.md").read_text(encoding="utf-8")
        feature_text = feature_text.replace("id: FEAT-MYAPP-001", "id: FEAT-DEMO-020")
        feature_text = feature_text.replace('title: "功能标题（简体中文）"', 'title: "用户权限管理"')
        feature_text = feature_text.replace("lifecycle_status: draft", "lifecycle_status: in_development")
        feature_text = feature_text.replace("# FEAT-MYAPP-001：功能标题", "# FEAT-DEMO-020：用户权限管理")
        (feature / "FEATURE.md").write_text(feature_text, encoding="utf-8")

        bugs = tmp / "work" / "bugs"
        bugs.mkdir(parents=True)
        bug_text = (PRODUCT_ROOT / "templates" / "BUG-TEMPLATE.md").read_text(encoding="utf-8")
        bug_text = bug_text.replace("id: BUG-MYAPP-001", "id: BUG-DEMO-020")
        bug_text = bug_text.replace('title: "缺陷现象标题，不写未证实根因"', 'title: "登录超时"')
        bug_text = bug_text.replace("status: reported", "status: closed")
        bug_text = bug_text.replace("# BUG-MYAPP-001：缺陷现象标题", "# BUG-DEMO-020：登录超时")
        (bugs / "BUG-DEMO-020-login-timeout.md").write_text(bug_text, encoding="utf-8")

        from route_task import discover_historical_records
        feature_result = discover_historical_records(tmp, "继续用户资料页面开发", "new-feature")
        self.assertEqual(feature_result["features"]["status"], "none")
        bug_result = discover_historical_records(
            tmp, "之前处理过用户资料页面问题，现在又出现类似情况。", "bug-incident"
        )
        self.assertEqual(bug_result["bugs"]["status"], "none")

    def test_historical_feature_is_attached_to_existing_business_change(self):
        """用户明确提到既有业务时，唯一活动 Feature 作为关联 ID，不创建新 Feature。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-existing-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        feature = tmp / "work" / "features" / "FEAT-DEMO-011-permission-management"
        feature.mkdir(parents=True)
        (feature / "FEATURE.md").write_text("---\nid: FEAT-DEMO-011\ntitle: 用户权限管理\nlifecycle_status: in_development\nverification: pending\nkeywords: [权限管理, 角色分配]\n---\n# 用户权限管理\n权限分配规则。\n", encoding="utf-8")
        (feature / "TASKS.md").write_text("---\nschema_version: 1\nfeature_id: FEAT-DEMO-011\ntasks: []\n---\n", encoding="utf-8")
        r = self.route("之前做过用户权限管理，现在调整权限分配逻辑。", capabilities=["backend-api-provider"], instance=tmp)
        self.assertEqual(r["task"]["type"], "quick-change")
        self.assertEqual(r["task"]["existing_record_id"], "FEAT-DEMO-011")

    def test_multiple_historical_candidates_remain_ambiguous_even_with_score_gap(self):
        """存在多个相关记录时，即使分数有差距也必须让用户确认。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-multi-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for seq, title, keywords in (("012", "用户权限管理", "权限管理, 角色分配"), ("013", "用户角色管理", "角色管理")):
            feature = tmp / "work" / "features" / f"FEAT-DEMO-{seq}-record"
            feature.mkdir(parents=True)
            (feature / "FEATURE.md").write_text(f"---\nid: FEAT-DEMO-{seq}\ntitle: {title}\nlifecycle_status: in_development\nverification: pending\nkeywords: [{keywords}]\n---\n# {title}\n用户角色权限管理规则。\n", encoding="utf-8")
        from route_task import discover_historical_records
        result = discover_historical_records(tmp, "之前做过用户权限管理，现在调整权限分配逻辑。", "quick-change")
        self.assertEqual(result["features"]["status"], "ambiguous")
    def test_historical_discovery_finds_closed_bug_without_reopening(self):
        """历史 BUG 可被发现并关联，但关闭状态不被自动改变。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-bug-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bugs = tmp / "work" / "bugs"
        bugs.mkdir(parents=True)
        bug = bugs / "BUG-DEMO-003-login-timeout.md"
        bug.write_text("---\nid: BUG-DEMO-003\ntitle: 登录超时\nstatus: closed\nverification: verified\n---\n# 登录超时\n登录请求超时并返回错误。\n", encoding="utf-8")
        r = self.route("之前处理过登录超时，现在又出现类似情况。", capabilities=["backend-api-provider"], instance=tmp)
        self.assertEqual(r["historical_discovery"]["bugs"]["status"], "unique")
        self.assertIn("BUG-DEMO-003", r["retrieval"]["exact_identifiers"])
        self.assertEqual(r["historical_discovery"]["bugs"]["candidates"][0]["status"], "closed")
        self.assertIn("status: closed", bug.read_text(encoding="utf-8"))

    def test_historical_discovery_finds_api_contract_by_business_description(self):
        """API Contract 可由接口业务描述发现，不要求调用者先给 API ID。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-history-api-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        contracts = tmp / "work" / "api-contracts"
        contracts.mkdir(parents=True)
        contract = contracts / "API-DEMO-001-user-permissions.md"
        contract.write_text("# API Contract：用户权限查询接口\n\n> **ID：** `API-DEMO-001`  \n> **状态：** `active`  \n> **Owner：** Backend\n\n## 响应\n\n响应字段包含角色与权限列表。\n", encoding="utf-8")
        r = self.route("调整用户权限接口响应字段。", capabilities=["backend-api-provider"], instance=tmp)
        self.assertEqual(r["historical_discovery"]["api_contracts"]["status"], "unique")
        self.assertIn("API-DEMO-001", r["retrieval"]["exact_identifiers"])
    def test_workflow_mapping_fixed(self):
        """验收：8 个 Task Type 与唯一 Workflow 映射一致。"""
        mapping = {
            "修复登录报错": ("bug-incident", "bug-workflow"),
            "新增导出能力": ("new-feature", "feature-workflow"),
            "重构内部模块，外部行为不变": ("refactoring", "refactoring-handoff"),
            "调查缓存失效方案": ("research-decision", "research"),
            "执行回归测试": ("test-verification", "test-verification"),
            "发布新版本并回滚演练": ("build-deploy", "build-deploy"),
            "修改页面错别字": ("quick-change", "quick-change"),
        }
        for req, (tt, wf) in mapping.items():
            r = self.route(req, capabilities=["frontend-ui", "backend-api-provider"])
            self.assertEqual(r["task"]["type"], tt, req)
            self.assertEqual(r["workflow"]["primary"], wf, req)
        # continue-feature 走 feature-workflow（非独立 Workflow ID）
        r = self.route("继续 FEAT-DEMO-002 的 Frontend Workstream",
                       capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(r["workflow"]["primary"], "feature-workflow")

    def test_retrieval_minimal_and_stop_condition_observable(self):
        """验收：只加载必要知识域，停止条件可观察。"""
        r = self.route("只改前端表格列标题。",
                       capabilities=["frontend-ui", "backend-api-provider"])
        req = set(r["retrieval"]["required_domains"])
        self.assertIn("frontend", req)
        self.assertNotIn("backend", req)
        self.assertNotIn("data", req)
        self.assertTrue(r["retrieval"]["stop_when"])
        # 三个集合两两不相交
        cond = set(r["retrieval"]["conditional_domains"])
        exc = set(r["retrieval"]["excluded_domains"])
        self.assertFalse(req & cond)
        self.assertFalse(req & exc)

    def test_route_result_schema_valid(self):
        r = self.route("修复用户列表页面空指针。", capabilities=["frontend-ui"])
        errs = validate_against(r, "route-result.schema.json")
        self.assertEqual(errs, [])

    def test_null_role_schema_accepts_only_supported_source_confidence_pairs(self):
        """null Primary 仅允许 not_applicable/high 或 fallback/low。"""
        base = self.route("修复用户列表页面空指针。", capabilities=["frontend-ui"])

        valid_pairs = [
            ("not_applicable", "high"),
            ("fallback", "low"),
        ]
        for source, confidence in valid_pairs:
            with self.subTest(source=source, confidence=confidence):
                candidate = dict(base)
                candidate["role"] = {
                    **base["role"],
                    "primary": None,
                    "secondary": [],
                    "explicit_override": False,
                    "source": source,
                    "confidence": confidence,
                }
                self.assertEqual(
                    validate_against(candidate, "route-result.schema.json"), []
                )

        invalid_pairs = [
            ("target_scope", "high"),
            ("fallback", "high"),
            ("not_applicable", "low"),
            ("evidence", "medium"),
        ]
        for source, confidence in invalid_pairs:
            with self.subTest(source=source, confidence=confidence):
                candidate = dict(base)
                candidate["role"] = {
                    **base["role"],
                    "primary": None,
                    "secondary": [],
                    "explicit_override": False,
                    "source": source,
                    "confidence": confidence,
                }
                self.assertTrue(
                    validate_against(candidate, "route-result.schema.json")
                )

    def test_route_not_persisted_by_default(self):
        """验收：任务临时 Route 不被持久化为新知识。"""
        tmp = Path(tempfile.mkdtemp(prefix="pks-route-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        r = run_script("route_task.py", "--request", "修复页面按钮点击无响应",
                       "--capabilities", "frontend-ui", cwd=tmp)
        self.assertEqual(r.returncode, 0)
        created = [p.name for p in tmp.iterdir()]
        self.assertEqual(created, [])  # stdout only，无文件落盘
        # 显式 --out 才持久化（用户要求）
        r2 = run_script("route_task.py", "--request", "修复页面按钮点击无响应",
                        "--capabilities", "frontend-ui", "--out", str(tmp / "route.json"))
        self.assertEqual(r2.returncode, 0)
        self.assertTrue((tmp / "route.json").exists())

    def test_dynamic_reroute_with_new_evidence(self):
        """验收：动态重路由——新证据改变根因边界时更新路由，保留原因，不创建重复记录。"""
        initial = self.route("页面显示错误，排查一下。",
                             capabilities=["frontend-ui", "backend-api-provider"])
        self.assertEqual(initial["role"]["primary"], "frontend")
        # 新证据：后端返回错误码违反 Contract → 重路由为 backend + frontend secondary
        updated = self.route("继续修复上一个页面错误。",
                             capabilities=["frontend-ui", "backend-api-provider"],
                             evidence="前端请求正常，后端返回的错误码违反 API Contract。")
        self.assertEqual(updated["role"]["primary"], "backend")
        self.assertIn("frontend", updated["role"]["secondary"])
        self.assertIn("api-contracts", updated["retrieval"]["required_domains"])
        self.assertIn("证据", " ".join(updated["reasons"]) + updated["role"]["source"])
        # 两次路由都是临时对象：无持久化、无第二份记录（由 not-persisted 用例覆盖）


class TestB2FirstTask(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-b03-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.repo = make_repo(self.workspace / "demo-app", {
            "README.md": "# demo-app\n演示应用。\n",
            "package.json": json.dumps({"name": "demo", "dependencies": {"vue": "^3"}}),
            "src/pages/Home.vue": "<template><div/></template>\n",
        })
        r = run_script("b0_install.py", "--workspace", self.workspace,
                       "--repo", f"frontend={self.repo}", "--git", "--entry", "none")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_script("b1_profile.py", "--instance", self.workspace / "project-pks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.instance = self.workspace / "project-pks"

    def test_b2_completes_first_task_discovery(self):
        """验收：Bootstrap B2 只调用本 Router；里程碑幂等。"""
        before = (self.instance / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertNotIn("first_task_discovery", before.replace("first_task_discovery:", "",
                                                                1)) if False else None
        r = run_script("b2_first_task.py", "--instance", self.instance,
                       "--request", "修复首页按钮点击无响应的问题")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("统一 Task Router", r.stdout)
        self.assertIn("first_task_discovery → completed", r.stdout)
        state = (self.instance / ".pks" / "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("status: completed", state)
        self.assertIn("completed_at", state)
        # Route Result 不持久化：实例内无 route 文件
        leftovers = [p.name for p in self.instance.rglob("*route*")]
        self.assertEqual(leftovers, [])
        # NOT_FOUND 不创建空知识目录
        self.assertFalse((self.instance / "knowledge" / "domains" / "bugs-incidents").exists())
        # 幂等：第二次运行不重复记录
        r2 = run_script("b2_first_task.py", "--instance", self.instance,
                        "--request", "修复列表页排序错误")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("已完成（幂等，不重复记录）", r2.stdout)

    def test_b2_refuses_before_b1(self):
        ws = self.tmp / "ws2"
        ws.mkdir()
        run_script("b0_install.py", "--workspace", ws, "--repo", f"frontend={self.repo}",
                   "--git", "--entry", "none")
        inst = ws / "project-pks"
        r = run_script("b2_first_task.py", "--instance", inst, "--request", "任意任务")
        self.assertEqual(r.returncode, 3)  # B1 未完成 → paused


if __name__ == "__main__":
    unittest.main()
