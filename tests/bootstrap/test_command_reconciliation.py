# -*- coding: utf-8 -*-
"""PKS-PROFILE-LEGACY-DUPLICATE-RECONCILIATION-001 回归测试：
历史同源重复 declared 命令记录的局部收敛（Test A–L）。

身份以实际实现为准：命令定义来源身份 =
(repository_id, purpose, evidence[0].path, evidence[0].locator)；
状态字段为 declaration_status（declared / user_confirmed）；Evidence 为列表。

所有断言均基于最终 Profile 文件/最终数据结构；使用隔离临时 Workspace/实例。

运行方式：
  python -m unittest tests.bootstrap.test_command_reconciliation -v
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

PRODUCT = Path(__file__).resolve().parents[2]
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
sys.path.insert(0, str(PRODUCT / "pks_core"))
sys.path.insert(0, str(TOOLS / "bootstrap"))

import b1_profile  # noqa: E402
from pks_bootstrap_common import validate_against  # noqa: E402

PY = sys.executable

BACKEND_FILES = {
    "README.md": "# 后端资产服务\n\n提供资产查询与管理接口。\n",
    "pom.xml": "<project><artifactId>backend-service</artifactId></project>\n",
    "Makefile": "test:\n\techo testing\n\nbuild:\n\techo building\n",
    "package.json": json.dumps({"name": "backend", "scripts": {
        "test": "npm test"}}),
}
FRONTEND_FILES = {
    "package.json": json.dumps({"name": "fe", "scripts": {
        "test": "vitest run"}}),
}
PKG_PATH = "package.json"
PKG_LOCATOR = "scripts.test"
FRESH_CMD = "npm run test"


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]],
                          capture_output=True, text=True, shell=False)


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main", str(path)], capture_output=True, check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t",
                    "add", "-A"], capture_output=True, check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-qm", "fixture"], capture_output=True, check=True)
    return path


def load_profile(inst: Path) -> dict:
    return yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))


def save_profile(inst: Path, prof: dict) -> None:
    (inst / "project" / "PROFILE.yaml").write_text(
        yaml.safe_dump(prof, allow_unicode=True, sort_keys=False), encoding="utf-8")


def identity_of(c: dict):
    evs = c.get("evidence") or []
    if not evs or not isinstance(evs[0], dict):
        return None
    return (c.get("repository_id"), c.get("purpose"),
            evs[0].get("path"), evs[0].get("locator"))


class ReconciliationBase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-cmdrecon-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.instance = self.ws / "project-pks"
        self.backend = make_repo(self.ws / "backend-service", BACKEND_FILES)

    def b0(self, extra_repos=None):
        cmd = ["b0_install.py", "--workspace", str(self.ws), "--git",
               "--entry", "none", "--repo", f"backend={self.backend}"]
        for rid, path in (extra_repos or []):
            cmd += ["--repo", f"{rid}={path}"]
        r = run_script(*cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def b1(self):
        r = run_script("b1_profile.py", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def setup_profile(self):
        self.b0()
        self.b1()
        return load_profile(self.instance)

    def pkg_cmd(self, prof: dict, rid="backend"):
        return [c for c in prof.get("commands") or []
                if identity_of(c) == (rid, "test", PKG_PATH, PKG_LOCATOR)]

    def add_duplicate(self, prof: dict, command: str, rid="backend",
                      cmd_id: str | None = None,
                      status: str = "declared") -> dict:
        src = self.pkg_cmd(prof, rid)[0]
        dup = copy.deepcopy(src)
        dup["command"] = command
        dup["declaration_status"] = status
        if cmd_id:
            dup["id"] = cmd_id
        prof["commands"].append(dup)
        return dup

    def apply_merge_file(self, existing: dict, fresh: dict):
        """直接调用 merge_profile 并把最终结果写入/读回 PROFILE.yaml 验证。"""
        save_profile(self.instance, existing)
        merged, skipped = b1_profile.merge_profile(existing, fresh)
        save_profile(self.instance, merged)
        final = load_profile(self.instance)
        self.assertEqual(validate_against(final, "project-profile.schema.json"), [])
        return final, skipped

    def assert_schema_ok(self):
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "profile")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestA_HISTORY_TWO_SCAN_MATCHES_ONE(ReconciliationBase):
    """Test A：历史两条同源不同 command 的 declared，扫描与其中一条一致 → 收敛一条。"""

    def test_two_historical_scan_matches_first(self):
        prof = self.setup_profile()
        orig = self.pkg_cmd(prof)[0]
        orig_id = orig["id"]
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)

        self.b1()   # 本次扫描仍得到 FRESH_CMD（npm run test）
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 1, "同源历史重复未收敛")
        self.assertEqual(recs[0]["command"], FRESH_CMD)
        self.assertEqual(recs[0]["id"], orig_id, "稳定标识未保留")
        self.assertEqual(recs[0]["declaration_status"], "declared")
        self.assertEqual(len(recs[0]["evidence"]), 1)
        self.assertFalse(any(c["command"] == "npm test-old"
                             for c in after["commands"]))
        self.assert_schema_ok()


class TestB_HISTORY_THREE_SCAN_UNIQUE(ReconciliationBase):
    """Test B：历史三条同源重复 declared，本次扫描唯一命令 → 收敛一条。"""

    def test_three_historical_converge(self):
        prof = self.setup_profile()
        orig_id = self.pkg_cmd(prof)[0]["id"]
        self.add_duplicate(prof, "npm test-old-1", cmd_id="cmd-backend-91")
        self.add_duplicate(prof, "npm test-old-2", cmd_id="cmd-backend-92")
        self.assertEqual(len(self.pkg_cmd(prof)), 3)
        save_profile(self.instance, prof)

        self.b1()
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["command"], FRESH_CMD)
        self.assertEqual(recs[0]["id"], orig_id)
        self.assertFalse(any(c["command"].startswith("npm test-old")
                             for c in after["commands"]))
        self.assert_schema_ok()


class TestC_REPEAT_IDEMPOTENT(ReconciliationBase):
    """Test C：收敛后重复执行相同 Reconfigure/B1 → 幂等。"""

    def test_converge_then_repeat_idempotent(self):
        prof = self.setup_profile()
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        self.b1()
        after = load_profile(self.instance)
        self.assertEqual(len(self.pkg_cmd(after)), 1)
        after["meta"]["updated_at"] = "2020-01-01"
        save_profile(self.instance, after)
        snapshot = load_profile(self.instance)
        r = self.b1()
        self.assertIn("增量合并完成，无冲突", r.stdout)
        final = load_profile(self.instance)
        self.assertEqual(final, snapshot, "重复执行产生额外变化")
        self.assertEqual(final["meta"]["updated_at"], "2020-01-01")


class TestD_UNSCANNED_REPO_UNTOUCHED(ReconciliationBase):
    """Test D：本次扫描未覆盖对应 Repository → 不清理该仓库历史记录。"""

    def test_unscanned_repo_not_cleaned(self):
        prof = self.setup_profile()
        # 构造 frontend 历史同源重复记录（本次 fresh 不含 frontend）
        frontend_recs = [
            {"id": "cmd-frontend-01", "purpose": "test",
             "repository_id": "frontend", "command": "vitest run",
             "declaration_status": "declared",
             "evidence": [{"kind": "package_configuration",
                           "repository_id": "frontend", "path": "package.json",
                           "locator": "scripts.test", "observed_at": "2025-01-01"}]},
            {"id": "cmd-frontend-02", "purpose": "test",
             "repository_id": "frontend", "command": "vitest run --legacy",
             "declaration_status": "declared",
             "evidence": [{"kind": "package_configuration",
                           "repository_id": "frontend", "path": "package.json",
                           "locator": "scripts.test", "observed_at": "2025-01-01"}]},
        ]
        prof["commands"].extend(frontend_recs)
        save_profile(self.instance, prof)
        # 本次扫描只含 backend（fresh 不含 frontend 命令）
        fresh = {"commands": [{
            "id": "cmd-backend-01", "purpose": "test", "repository_id": "backend",
            "command": FRESH_CMD, "declaration_status": "declared",
            "evidence": [{"kind": "package_configuration",
                          "repository_id": "backend", "path": PKG_PATH,
                          "locator": PKG_LOCATOR, "observed_at": "2026-12-23"}]}]}
        final, skipped = self.apply_merge_file(load_profile(self.instance), fresh)
        fe = [c for c in final["commands"] if c["repository_id"] == "frontend"]
        self.assertEqual(len(fe), 2, "未扫描仓库历史记录被误清理")
        self.assertEqual([c["command"] for c in fe],
                         ["vitest run", "vitest run --legacy"])
        self.assertEqual([c["id"] for c in fe], ["cmd-frontend-01", "cmd-frontend-02"])


class TestE_MISSING_IDENTITY_INFO(ReconciliationBase):
    """Test E：本次扫描结果缺少 locator 或必要身份信息 → 不危险合并/删除。"""

    def test_missing_path_and_missing_locator_conservative(self):
        prof = self.setup_profile()
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        existing = load_profile(self.instance)
        # 1) fresh 缺少 evidence.path（必要身份信息）→ 跳过并报告，旧记录不动
        fresh_no_path = {"commands": [{
            "id": "cmd-backend-50", "purpose": "test", "repository_id": "backend",
            "command": "mvn -B test", "declaration_status": "declared",
            "evidence": [{"kind": "other", "observed_at": "2026-12-23"}]}]}
        final, skipped = self.apply_merge_file(copy.deepcopy(existing), fresh_no_path)
        recs = self.pkg_cmd(final)
        self.assertEqual(len(recs), 2, "缺少身份信息的扫描结果导致了危险清理")
        self.assertFalse(any(c["command"] == "mvn -B test"
                             for c in final["commands"]))
        self.assertTrue(any("缺少可靠来源" in s or "缺少" in s for s in skipped))
        # 2) fresh 缺少 locator（path 存在）：与历史 locator=scripts.test 身份不同
        #    → 视为不同定义，不覆盖/不删除历史记录
        fresh_no_locator = {"commands": [{
            "id": "cmd-backend-51", "purpose": "test", "repository_id": "backend",
            "command": "npm run test:raw", "declaration_status": "declared",
            "evidence": [{"kind": "package_configuration",
                          "repository_id": "backend", "path": PKG_PATH,
                          "observed_at": "2026-12-23"}]}]}
        final2, _ = self.apply_merge_file(copy.deepcopy(existing), fresh_no_locator)
        recs2 = self.pkg_cmd(final2)
        self.assertEqual(len(recs2), 2, "历史同源记录被误删除")
        self.assertEqual({c["command"] for c in recs2}, {FRESH_CMD, "npm test-old"})
        # 新定义作为独立身份存在，不模糊合并到历史 identity
        others = [c for c in final2["commands"]
                  if identity_of(c) == ("backend", "test", PKG_PATH, None)]
        self.assertEqual(len(others), 1)
        self.assertEqual(others[0]["command"], "npm run test:raw")


class TestF_SCAN_CONFLICT_SAME_IDENTITY(ReconciliationBase):
    """Test F：同一 identity 本次扫描产生多条冲突命令 → 不武断选择、不清理、报告冲突。"""

    def test_conflicting_fresh_results_preserved_and_reported(self):
        prof = self.setup_profile()
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        existing = load_profile(self.instance)
        before_cmds = copy.deepcopy(existing["commands"])
        fresh = {"commands": [
            {"id": "cmd-1", "purpose": "test", "repository_id": "backend",
             "command": "cmd-alpha", "declaration_status": "declared",
             "evidence": [{"kind": "package_configuration",
                           "repository_id": "backend", "path": PKG_PATH,
                           "locator": PKG_LOCATOR, "observed_at": "2026-12-23"}]},
            {"id": "cmd-2", "purpose": "test", "repository_id": "backend",
             "command": "cmd-beta", "declaration_status": "declared",
             "evidence": [{"kind": "package_configuration",
                           "repository_id": "backend", "path": PKG_PATH,
                           "locator": PKG_LOCATOR, "observed_at": "2026-12-23"}]},
        ]}
        final, skipped = self.apply_merge_file(copy.deepcopy(existing), fresh)
        self.assertEqual(final["commands"], before_cmds, "冲突扫描结果修改了原记录")
        report = "\n".join(skipped)
        self.assertIn("冲突", report)
        self.assertIn("backend", report)
        self.assertIn("test", report)
        self.assertIn("scripts.test", report)
        self.assertIn("cmd-alpha", report)
        self.assertIn("cmd-beta", report)


class TestG_CONFIRMED_MATCHES_SCAN(ReconciliationBase):
    """Test G：历史 user_confirmed 与扫描一致 → 保护人工记录，不产生额外重复。"""

    def test_confirmed_matching_scan_kept_no_duplicate(self):
        prof = self.setup_profile()
        rec = self.pkg_cmd(prof)[0]
        rec["declaration_status"] = "user_confirmed"
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)

        self.b1()
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 1, "人工确认有效定义旁出现无意义重复")
        self.assertEqual(recs[0]["declaration_status"], "user_confirmed")
        self.assertEqual(recs[0]["command"], FRESH_CMD)
        self.assertEqual(recs[0]["id"], rec["id"])
        self.assert_schema_ok()


class TestH_CONFIRMED_CONFLICTS_SCAN(ReconciliationBase):
    """Test H：历史 user_confirmed 与扫描不同 → 不覆盖人工记录，保留冲突并报告。"""

    def test_confirmed_conflict_preserved_reported(self):
        prof = self.setup_profile()
        rec = self.pkg_cmd(prof)[0]
        rec["declaration_status"] = "user_confirmed"
        rec["command"] = "npm run test:manual"
        save_profile(self.instance, prof)

        r = self.b1()
        self.assertIn("保留 user_confirmed", r.stdout)
        self.assertIn("冲突", r.stdout)
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["declaration_status"], "user_confirmed")
        self.assertEqual(recs[0]["command"], "npm run test:manual")
        self.assertFalse(any(c["declaration_status"] == "declared"
                             and identity_of(c) == ("backend", "test",
                                                    PKG_PATH, PKG_LOCATOR)
                             for c in after["commands"]),
                         "冲突场景额外创建了 declared 定义")


class TestI_CONFIRMED_UNJUDGEABLE_NO_UNSAFE_CLEANUP(ReconciliationBase):
    """Test I：历史 declared 重复 + 无法安全判定的人工确认数据 → 不执行不安全清理。"""

    def test_conflict_with_duplicates_no_cleanup(self):
        prof = self.setup_profile()
        rec = self.pkg_cmd(prof)[0]
        rec["declaration_status"] = "user_confirmed"
        rec["command"] = "npm run test:manual"
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        before = self.pkg_cmd(load_profile(self.instance))
        self.assertEqual(len(before), 2)

        r = self.b1()
        self.assertIn("保留 user_confirmed", r.stdout)
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 2, "冲突人工确认下执行了不安全清理")
        self.assertEqual({c["declaration_status"] for c in recs},
                         {"user_confirmed", "declared"})
        self.assertEqual({c["command"] for c in recs},
                         {"npm run test:manual", "npm test-old"})
        self.assert_schema_ok()


class TestJ_DIFFERENT_LOCATOR_COEXIST(ReconciliationBase):
    """Test J：同仓库同 purpose、不同 locator → 保持并存。"""

    def test_different_locator_coexist(self):
        prof = self.setup_profile()
        tests = [c for c in prof["commands"]
                 if c["repository_id"] == "backend" and c["purpose"] == "test"]
        locs = {(identity_of(c)[2], identity_of(c)[3]) for c in tests}
        self.assertIn(("Makefile", None), locs)
        self.assertIn((PKG_PATH, PKG_LOCATOR), locs)
        self.assertEqual(len(tests), 2)
        # 收敛针对 package.json 身份时不得影响 Makefile 定义
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        self.b1()
        after = load_profile(self.instance)
        tests2 = [c for c in after["commands"]
                  if c["repository_id"] == "backend" and c["purpose"] == "test"]
        self.assertEqual(len(tests2), 2)
        by_loc = {(identity_of(c)[2], identity_of(c)[3]): c["command"]
                  for c in tests2}
        self.assertEqual(by_loc[("Makefile", None)], "make test")
        self.assertEqual(by_loc[(PKG_PATH, PKG_LOCATOR)], FRESH_CMD)


class TestK_CROSS_REPO_ISOLATED(ReconciliationBase):
    """Test K：不同 Repository 相同 purpose/locator → 互不影响。"""

    def test_cross_repo_same_locator_isolated(self):
        frontend = make_repo(self.ws / "frontend-web", FRONTEND_FILES)
        self.b0(extra_repos=[("frontend", frontend)])
        self.b1()
        prof = load_profile(self.instance)
        self.assertEqual(len(self.pkg_cmd(prof, "backend")), 1)
        self.assertEqual(len(self.pkg_cmd(prof, "frontend")), 1)
        # backend 注入同源重复并收敛 → frontend 记录保持不变
        self.add_duplicate(prof, "npm test-old", rid="backend",
                           cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)
        self.b1()
        after = load_profile(self.instance)
        self.assertEqual(len(self.pkg_cmd(after, "backend")), 1)
        self.assertEqual(self.pkg_cmd(after, "backend")[0]["command"], FRESH_CMD)
        fe = self.pkg_cmd(after, "frontend")
        self.assertEqual(len(fe), 1)
        self.assertEqual(fe[0]["command"], "npm run test")
        self.assertEqual(fe[0]["repository_id"], "frontend")
        self.assertNotEqual(fe[0]["id"].split("-")[1], "backend")


class TestL_OTHER_FIELDS_AND_EXTENSIONS(ReconciliationBase):
    """Test L：Profile 其他字段及扩展属性不发生非预期数据丢失。"""

    def test_other_fields_and_extra_attrs_preserved(self):
        prof = self.setup_profile()
        orig = self.pkg_cmd(prof)[0]
        orig_id = orig["id"]
        orig["owner"] = "team-a"
        orig["evidence"][0]["note"] = "人工标注"
        prof["project"]["name"] = {"value": "资产平台", "status": "user_confirmed",
                                   "evidence": []}
        prof["topology"]["repositories"][0]["custom_flag"] = "keep-me"
        prof["technology"]["frameworks"] = [{"name": "spring boot",
                                              "scope": {"repository_id": "backend"}}]
        prof["custom_section"] = {"k": "v"}
        self.add_duplicate(prof, "npm test-old", cmd_id="cmd-backend-90")
        save_profile(self.instance, prof)

        self.b1()
        after = load_profile(self.instance)
        recs = self.pkg_cmd(after)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["id"], orig_id)
        self.assertEqual(recs[0]["command"], FRESH_CMD)
        self.assertEqual(recs[0]["owner"], "team-a")
        self.assertEqual(recs[0]["evidence"][0]["note"], "人工标注")
        self.assertEqual(after["project"]["name"]["value"], "资产平台")
        self.assertEqual(after["project"]["name"]["status"], "user_confirmed")
        self.assertEqual(after["topology"]["repositories"][0]["custom_flag"],
                         "keep-me")
        self.assertEqual(after["custom_section"], {"k": "v"})
        self.assertEqual(after["technology"]["frameworks"],
                         [{"name": "spring boot",
                           "scope": {"repository_id": "backend"}}])
        self.assert_schema_ok()


if __name__ == "__main__":
    unittest.main()
