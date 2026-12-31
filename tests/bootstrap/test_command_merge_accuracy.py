# -*- coding: utf-8 -*-
"""PKS-PROFILE-COMMAND-MERGE-001 回归测试：Commands 增量合并语义修正。

身份识别（按实测数据结构确认）：命令定义来源 =
(repository_id, purpose, evidence[0].path, evidence[0].locator)。
状态字段为 declaration_status（declared / user_confirmed）；Evidence 为列表。

覆盖任务要求 Test A–H，全部使用隔离临时 Workspace / 实例，验证最终 Profile 内容：

  A 同源命令变化 → 更新原记录，不残留旧 declared 记录
  B 同仓库同用途、不同来源 → 两条定义并存
  C 相同命令相同来源重复执行 → 幂等（无重复记录/Evidence，无意义变化不刷新 updated_at）
  D 不同 Repository 相同 purpose/来源 → 互不影响
  E 历史记录缺少可靠来源 → 保守保留并报告，不误删不误合并
  F user_confirmed 命令不被自动扫描覆盖
  G 旧格式/附加属性兼容（Rule A 更新时保留 id 与其他属性）
  H 同源命令变化后再次执行 → 结果稳定

运行方式（仅 Python 标准库 unittest + PyYAML）：
  python -m unittest tests.bootstrap.test_command_merge_accuracy -v
"""
from __future__ import annotations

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

PY = sys.executable
CI_SOURCE = ".github/workflows/ci.yml"

BACKEND_FILES = {
    "README.md": "# 后端资产服务\n\n提供资产查询与管理接口。\n",
    "pom.xml": "<?xml version=\"1.0\"?>\n<project>\n"
               "  <artifactId>backend-service</artifactId>\n"
               "  <properties><java.version>17</java.version></properties>\n"
               "  <dependencies><dependency>spring-boot-starter</dependency></dependencies>\n"
               "</project>\n",
    "Makefile": "test:\n\techo testing\n\nbuild:\n\techo building\n",
}
CI_V1 = ("name: ci\non: [push]\njobs:\n  t:\n    steps:\n"
         "      - run: mvn -B test\n")
CI_V2 = ("name: ci\non: [push]\njobs:\n  t:\n    steps:\n"
         "      - run: mvn test\n")
FRONTEND_FILES = {
    "package.json": '{"name": "fe", "scripts": {"test": "vitest run", "build": "vite build"}}\n',
}


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]], capture_output=True, text=True, shell=False)


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main", str(path)],
                   capture_output=True, check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c",
                    "user.email=t@t", "add", "-A"], capture_output=True, check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c",
                    "user.email=t@t", "commit", "-qm", "fixture"],
                   capture_output=True, check=True)
    return path


def load_profile(inst: Path) -> dict:
    return yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))


def save_profile(inst: Path, prof: dict) -> None:
    (inst / "project" / "PROFILE.yaml").write_text(
        yaml.safe_dump(prof, allow_unicode=True, sort_keys=False), encoding="utf-8")


def source_of(c: dict):
    evs = c.get("evidence") or []
    if not evs or not isinstance(evs[0], dict):
        return None
    return (c.get("repository_id"), c.get("purpose"),
            evs[0].get("path"), evs[0].get("locator"))


class CommandMergeBase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-cmdmerge-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.instance = self.ws / "project-pks"
        self.backend = make_repo(self.ws / "backend-service", dict(
            BACKEND_FILES, **{CI_SOURCE: CI_V1}))

    def b0(self):
        r = run_script("b0_install.py", "--workspace", str(self.ws), "--git",
                       "--entry", "none", "--repo", f"backend={self.backend}")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def b1(self):
        r = run_script("b1_profile.py", "--instance", str(self.instance))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def setup_profile(self):
        self.b0()
        self.b1()
        return load_profile(self.instance)

    def write_ci(self, content: str) -> None:
        (self.backend / CI_SOURCE).write_text(content, encoding="utf-8")

    def find_cmds(self, prof: dict, rid=None, purpose=None, source_path=None):
        out = []
        for c in prof.get("commands") or []:
            if rid is not None and c.get("repository_id") != rid:
                continue
            if purpose is not None and c.get("purpose") != purpose:
                continue
            if source_path is not None:
                src = source_of(c)
                if src is None or src[2] != source_path:
                    continue
            out.append(c)
        return out

    def assert_schema_ok(self):
        r = run_script("pks_check.py", "all", "--instance", str(self.instance),
                       "--only", "profile")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestASameSourceCommandChanged(CommandMergeBase):
    """Test A：同仓库同用途同来源，command 变化 → 更新原记录。"""

    def test_same_source_change_updates_record(self):
        self.setup_profile()
        rec = self.find_cmds(load_profile(self.instance),
                             "backend", "test", CI_SOURCE)
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["command"], "mvn -B test")
        old_id = rec[0]["id"]

        self.write_ci(CI_V2)          # 同一来源命令定义变化
        r = self.b1()
        self.assertIn("已合并项目画像 PROFILE.yaml", r.stdout)

        after = load_profile(self.instance)
        recs = self.find_cmds(after, "backend", "test", CI_SOURCE)
        self.assertEqual(len(recs), 1, "同来源出现多条命令记录")
        self.assertEqual(recs[0]["command"], "mvn test")
        self.assertEqual(recs[0]["id"], old_id, "稳定标识 id 未保留")
        self.assertEqual(recs[0]["declaration_status"], "declared")
        self.assertEqual(len(recs[0]["evidence"]), 1, "Evidence 重复累积")
        self.assertEqual(recs[0]["evidence"][0]["path"], CI_SOURCE)
        # 旧命令不再保留为有效定义
        self.assertFalse(any(c["command"] == "mvn -B test"
                             for c in after["commands"]))
        # 其他来源的命令不受影响
        self.assertEqual(self.find_cmds(after, "backend", "test", "Makefile")[0]
                         ["command"], "make test")
        self.assert_schema_ok()


class TestBDifferentSourceCoexist(CommandMergeBase):
    """Test B：同仓库同用途、不同来源 → 两条定义并存。"""

    def test_same_purpose_different_sources_coexist(self):
        prof = self.setup_profile()
        tests = self.find_cmds(prof, "backend", "test")
        sources = {source_of(c)[2] for c in tests}
        self.assertEqual(sources, {"Makefile", CI_SOURCE})
        self.assertEqual({c["command"] for c in tests},
                         {"make test", "mvn -B test"})
        self.assert_schema_ok()


class TestCIdempotentRepeat(CommandMergeBase):
    """Test C：相同命令相同来源重复执行 → 幂等。"""

    def test_repeat_b1_no_duplicates(self):
        self.setup_profile()
        prof = load_profile(self.instance)
        prof["meta"]["updated_at"] = "2020-01-01"
        save_profile(self.instance, prof)
        snapshot = load_profile(self.instance)
        r = self.b1()
        self.assertIn("增量合并完成，无冲突", r.stdout)
        after = load_profile(self.instance)
        self.assertEqual(after, snapshot, "重复执行产生了 Profile 变化")
        self.assertEqual(after["meta"]["updated_at"], "2020-01-01")
        # 证据列表无同源重复
        for c in after["commands"]:
            self.assertEqual(len(c["evidence"]), 1)


class TestDCrossRepoIndependent(CommandMergeBase):
    """Test D：不同 Repository 相同 purpose/来源 → 互不影响。"""

    def test_cross_repo_commands_independent(self):
        self.setup_profile()
        make_repo(self.ws / "frontend-web", FRONTEND_FILES)
        cfg_path = self.instance / ".pks" / "config.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg["repositories"]["frontend"] = {"path": "../frontend-web",
                                           "kind": "source"}
        cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
                            encoding="utf-8")
        before_backend = self.find_cmds(load_profile(self.instance), "backend")
        self.b1()
        after = load_profile(self.instance)
        fe = self.find_cmds(after, "frontend", "test")
        self.assertEqual(len(fe), 1)
        self.assertEqual(fe[0]["command"], "npm run test")
        self.assertEqual(source_of(fe[0])[2], "package.json")
        # Backend 命令逐条原样保留（含 id）
        after_backend = self.find_cmds(after, "backend")
        self.assertEqual(
            [(c["id"], c["purpose"], c["command"]) for c in after_backend],
            [(c["id"], c["purpose"], c["command"]) for c in before_backend])
        self.assert_schema_ok()


class TestELegacyRecordWithoutSource(CommandMergeBase):
    """Test E：历史记录缺少可靠来源 → 保守保留并报告，不误删不误合并。"""

    def test_legacy_no_source_record_conservative(self):
        self.setup_profile()
        prof = load_profile(self.instance)
        before_cmds = list(prof["commands"])
        # 旧格式记录：Evidence 缺少 path（无法定位来源文件）
        legacy = {"id": "cmd-backend-90", "purpose": "test",
                  "repository_id": "backend", "command": "mvn integration-test",
                  "declaration_status": "declared",
                  "evidence": [{"kind": "other", "observed_at": "2020-01-01"}]}
        prof["commands"].append(legacy)
        save_profile(self.instance, prof)
        r = self.b1()
        # 报告不确定情况
        self.assertIn("缺少可靠来源", r.stdout)
        self.assertIn("人工确认", r.stdout)
        after = load_profile(self.instance)
        # 旧记录原样保留：未被删除、未被推断合并
        kept = [c for c in after["commands"] if c["id"] == "cmd-backend-90"]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["command"], "mvn integration-test")
        self.assertEqual(kept[0]["evidence"],
                         [{"kind": "other", "observed_at": "2020-01-01"}])
        # 有来源（Evidence 含 path）的命令记录不受影响
        self.assertEqual(
            [(c["id"], c["command"]) for c in after["commands"]
             if c.get("evidence") and c["evidence"][0].get("path")],
            [(c["id"], c["command"]) for c in before_cmds])
        self.assert_schema_ok()


class TestFUserConfirmedProtected(CommandMergeBase):
    """Test F：user_confirmed 命令不被自动扫描结果覆盖。"""

    def test_user_confirmed_command_protected(self):
        self.setup_profile()
        prof = load_profile(self.instance)
        rec = self.find_cmds(prof, "backend", "test", "Makefile")[0]
        rec["declaration_status"] = "user_confirmed"
        rec["command"] = "make test-full"
        save_profile(self.instance, prof)
        r = self.b1()
        self.assertIn("保留 user_confirmed", r.stdout)
        after = load_profile(self.instance)
        mk = self.find_cmds(after, "backend", "test", "Makefile")
        self.assertEqual(len(mk), 1, "同来源不得产生第二条有效定义")
        self.assertEqual(mk[0]["declaration_status"], "user_confirmed")
        self.assertEqual(mk[0]["command"], "make test-full")
        # 其他来源命令不受影响
        self.assertEqual(self.find_cmds(after, "backend", "test", CI_SOURCE)[0]
                         ["command"], "mvn -B test")
        self.assert_schema_ok()


class TestGLegacyCompat(CommandMergeBase):
    """Test G：旧格式/附加属性兼容——Rule A 更新保留 id 与其他属性，无数据丢失。"""

    def test_extra_properties_preserved_on_update(self):
        self.setup_profile()
        prof = load_profile(self.instance)
        rec = self.find_cmds(prof, "backend", "test", CI_SOURCE)[0]
        rec["owner"] = "team-a"        # 附加兼容属性（Schema additionalProperties）
        rec["evidence"][0]["note"] = "CI 入口"
        old_id = rec["id"]
        save_profile(self.instance, prof)
        self.write_ci(CI_V2)
        self.b1()
        after = load_profile(self.instance)
        recs = self.find_cmds(after, "backend", "test", CI_SOURCE)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["command"], "mvn test")
        self.assertEqual(recs[0]["id"], old_id)
        self.assertEqual(recs[0]["owner"], "team-a", "附加属性丢失")
        self.assertEqual(recs[0]["evidence"][0]["note"], "CI 入口", "证据附加信息丢失")
        self.assertEqual(recs[0]["evidence"][0]["path"], CI_SOURCE)
        # 未涉及的命令记录不发生非预期变化
        self.assertEqual(self.find_cmds(after, "backend", "build", "Makefile")[0]
                         ["command"], "make build")
        self.assert_schema_ok()


class TestHStableAfterChange(CommandMergeBase):
    """Test H：同源命令变化后再次执行相同 Reconfigure → 结果保持稳定。"""

    def test_change_then_repeat_is_stable(self):
        self.setup_profile()
        old_id = self.find_cmds(load_profile(self.instance),
                                "backend", "test", CI_SOURCE)[0]["id"]
        self.write_ci(CI_V2)
        self.b1()
        prof = load_profile(self.instance)
        prof["meta"]["updated_at"] = "2020-01-01"
        save_profile(self.instance, prof)
        snapshot = load_profile(self.instance)
        r = self.b1()
        self.assertIn("增量合并完成，无冲突", r.stdout)
        after = load_profile(self.instance)
        self.assertEqual(after, snapshot, "变化后的重复执行仍产生变更")
        self.assertEqual(after["meta"]["updated_at"], "2020-01-01")
        recs = self.find_cmds(after, "backend", "test", CI_SOURCE)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["command"], "mvn test")
        self.assertEqual(recs[0]["id"], old_id)


if __name__ == "__main__":
    unittest.main()
