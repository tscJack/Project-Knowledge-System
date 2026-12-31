# -*- coding: utf-8 -*-
"""PKS-PROFILE-MERGE-ACCURACY-001 回归测试：B1 Profile 增量合并准确性。

覆盖任务要求 Test A–G，全部使用隔离临时 Workspace / 实例；
不触碰任何真实项目 Profile。

  A 单仓库初始项目：仓库 / Shape / 语言 / 命令正确
  B 正式 Reconfigure 新增 Frontend：仓库、Shape、语言、框架、命令增量合并，Backend 保留
  C 重复执行 B1：无重复数据、无重复 Evidence、无意义变化不更新 meta.updated_at
  D 用户确认事实保护：user_confirmed 保留并报告冲突，不静默覆盖
  E 新增仓库但部分信息未知：不虚构技术栈、不伪造命令、保留 Unknown
  F 证据增量：新证据正确合并、相同证据不重复、路径与 Repository ID 正确
  G 仓库暂时不可访问：不判定为已删除、不清理记录、不误降级 Shape

运行方式（仅 Python 标准库 unittest + PyYAML）：
  python -m unittest tests.bootstrap.test_profile_merge_accuracy -v
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
sys.path.insert(0, str(PRODUCT))

PY = sys.executable

BACKEND_FILES = {
    "README.md": "# 后端资产服务\n\n提供资产查询与管理接口。\n",
    "pom.xml": "<?xml version=\"1.0\"?>\n<project>\n"
               "  <artifactId>backend-service</artifactId>\n"
               "  <properties><java.version>17</java.version></properties>\n"
               "  <dependencies><dependency>spring-boot-starter</dependency></dependencies>\n"
               "</project>\n",
    "Makefile": "test:\n\techo testing\n\nbuild:\n\techo building\n",
}
FRONTEND_FILES = {
    "package.json": json.dumps({
        "name": "fe",
        "dependencies": {"vue": "^3.4.0", "quasar": "^2.16.0"},
        "devDependencies": {"vite": "^5.0.0", "typescript": "^5.0.0"},
        "scripts": {"build": "vite build", "test": "vitest run", "lint": "eslint src"},
    }),
    "tsconfig.json": "{\"compilerOptions\": {\"target\": \"es2020\"}}\n",
}


def run_script(script: str, *args):
    return subprocess.run([PY, str(SCRIPT_PATHS[script]), *[str(a) for a in args]], capture_output=True, text=True, shell=False)


def git(*args: str, cwd: Path | None = None, check=True):
    cmd = ["git"] + (["-C", str(cwd)] if cwd else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, shell=False)
    if check:
        assert r.returncode == 0, f"git {args}: {r.stderr}"
    return r


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    git("init", "-b", "main", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fixture", cwd=path)
    return path


def make_bare_with_content(path: Path, files: dict) -> Path:
    """构造带内容的 bare 仓库（Reconfigure Clone 来源）。"""
    seed = make_repo(path.parent / (path.stem + "-seed"), files)
    path.parent.mkdir(parents=True, exist_ok=True)
    git("init", "--bare", "-b", "main", str(path))
    git("push", "-q", str(path), "main", cwd=seed)
    shutil.rmtree(seed, ignore_errors=True)
    return path


def load_profile(inst: Path) -> dict:
    return yaml.safe_load((inst / "project" / "PROFILE.yaml").read_text(encoding="utf-8"))


def save_profile(inst: Path, prof: dict) -> None:
    (inst / "project" / "PROFILE.yaml").write_text(
        yaml.safe_dump(prof, allow_unicode=True, sort_keys=False), encoding="utf-8")


def evidence_keys_in(prof: dict) -> bool:
    """校验 Profile 内所有证据列表均无同一性重复（kind+repo+path+locator+note）。"""
    from b1_profile import _evidence_key

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                yield from walk(v)
        elif isinstance(node, list):
            # 证据列表特征：条目为 dict 且含 kind + observed_at（排除 kind:source 的仓库列表）
            if node and all(isinstance(x, dict) and "kind" in x and "observed_at" in x
                            for x in node):
                keys = [_evidence_key(x) for x in node]
                assert len(keys) == len(set(keys)), f"证据列表重复：{keys}"
            for v in node:
                yield from walk(v)

    list(walk(prof))
    return True


class MergeAccuracyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-profmerge-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.backend = make_repo(self.ws / "backend-service", BACKEND_FILES)
        self.instance = self.ws / "project-pks"

    def b0(self, instance_path_mode=False):
        cmd = ["b0_install.py", "--workspace", str(self.ws), "--git", "--entry", "none"]
        if instance_path_mode:
            cmd += ["--instance-path", str(self.instance)]
        cmd += ["--repo", f"backend={self.backend}"]
        r = run_script(*cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def b1(self, *extra):
        r = run_script("b1_profile.py", "--instance", str(self.instance), *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def add_repo_to_config(self, rid: str, path: Path, base: str | None = None):
        """模拟正式 Reconfigure 完成后的 config 仓库条目（仅测试准备用，
        不承担移除/删除语义）。plain B0 模式条目相对 Instance Root（../<name>）。"""
        cfg_path = self.instance / ".pks" / "config.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        entry = {"path": f"../{path.name}" if not base else path.name,
                 "kind": "source"}
        if base:
            entry["base"] = base
        cfg["repositories"][rid] = entry
        cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
                            encoding="utf-8")

    def reconfigure_add(self, specs: list[str]) -> tuple[int, str]:
        """通过正式 `pks.py --reconfigure` 链路新增仓库（URL 门禁放行本地 bare 夹具）。"""
        import pks

        def fake_validate(raw):
            clean = (raw or "").strip()
            if "://" in clean:
                ok, msg, clean2, info = pks.validate_git_url_detailed(raw)
                return ok, msg, clean2, info
            return True, "", clean, {"kind": "local", "insecure_http": False,
                                     "warnings": []}

        args = argparse.Namespace(
            workspace=str(self.ws), repo=list(specs), backend=None, frontend=None,
            app=None, instance_path=None, yes=True, dry_run=False,
            non_interactive=True)
        buf = io.StringIO()
        with mock.patch.object(pks, "validate_git_url_detailed", fake_validate), \
                contextlib.redirect_stdout(buf):
            rc = pks.cmd_reconfigure(args, interactive=False, deps_missing=[])
        return rc, buf.getvalue()


class TestASingleRepoInitial(MergeAccuracyBase):
    """Test A：单仓库初始项目。"""

    def test_single_backend_repo_profile(self):
        self.b0()
        r = self.b1()
        prof = load_profile(self.instance)
        repos = prof["topology"]["repositories"]
        self.assertEqual([x["id"] for x in repos], ["backend"])
        self.assertEqual(prof["project"]["shape"]["value"], "single-repo")
        self.assertEqual(prof["project"]["shape"]["status"], "observed")
        langs = {(l["name"], l["scope"]["repository_id"])
                 for l in prof["technology"]["languages"]}
        self.assertIn(("java", "backend"), langs)
        fws = {(f["name"], f["scope"]["repository_id"])
               for f in prof["technology"]["frameworks"]}
        self.assertIn(("spring boot", "backend"), fws)
        cmds = {(c["repository_id"], c["purpose"], c["command"])
                for c in prof["commands"]}
        self.assertIn(("backend", "test", "make test"), cmds)
        self.assertIn(("backend", "build", "make build"), cmds)
        caps = prof.get("capabilities") or {}
        self.assertIn("backend", caps)
        self.assertEqual(caps["backend"]["scope"]["repository_ids"], ["backend"])
        errs = run_script("pks_check.py", "all", "--instance", str(self.instance),
                          "--only", "profile")
        self.assertEqual(errs.returncode, 0, errs.stdout + errs.stderr)
        self.assertIn("backend", r.stdout)


class TestBReconfigureAddFrontend(MergeAccuracyBase):
    """Test B：通过正式 Reconfigure 新增 Frontend 仓库。"""

    def test_reconfigure_frontend_merges_incrementally(self):
        self.b0(instance_path_mode=True)
        self.b1()
        before = load_profile(self.instance)
        self.assertEqual([x["id"] for x in before["topology"]["repositories"]],
                         ["backend"])
        frontend_bare = make_bare_with_content(
            self.tmp / "frontend-origin.git", FRONTEND_FILES)
        rc, out = self.reconfigure_add([f"frontend={frontend_bare}"])
        self.assertEqual(rc, 0, out)
        self.assertIn("frontend", (self.instance / ".pks" / "config.yaml")
                      .read_text(encoding="utf-8"))
        prof = load_profile(self.instance)
        # 仓库增加，原仓库保留
        repo_ids = [x["id"] for x in prof["topology"]["repositories"]]
        self.assertEqual(sorted(repo_ids), ["backend", "frontend"])
        # Shape 按当前有效拓扑更新为 multi-repo（observed）
        self.assertEqual(prof["project"]["shape"]["value"], "multi-repo")
        self.assertEqual(prof["project"]["shape"]["status"], "observed")
        # 语言按 name + repository_id 合并：java@backend 保留，js/ts@frontend 加入
        langs = {(l["name"], l["scope"]["repository_id"])
                 for l in prof["technology"]["languages"]}
        self.assertIn(("java", "backend"), langs)
        self.assertIn(("javascript", "frontend"), langs)
        self.assertIn(("typescript", "frontend"), langs)
        # 框架增量合并：spring boot@backend 保留，vue/quasar/vite@frontend 加入
        fws = {(f["name"], f["scope"]["repository_id"])
               for f in prof["technology"]["frameworks"]}
        for fw in ("spring boot", "vue", "quasar", "vite"):
            self.assertIn((fw, "backend" if fw == "spring boot" else "frontend"), fws)
        # Frontend Build / Lint 命令加入；Backend 既有命令保留
        cmds = {(c["repository_id"], c["purpose"], c["command"])
                for c in prof["commands"]}
        self.assertIn(("backend", "test", "make test"), cmds)
        self.assertIn(("frontend", "build", "npm run build"), cmds)
        self.assertIn(("frontend", "lint", "npm run lint"), cmds)
        # Capability：frontend 新增，backend 保留且 Scope 对应
        caps = prof.get("capabilities") or {}
        self.assertIn("backend", caps)
        self.assertIn("frontend", caps)
        self.assertEqual(caps["backend"]["scope"]["repository_ids"], ["backend"])
        self.assertEqual(caps["frontend"]["scope"]["repository_ids"], ["frontend"])
        evidence_keys_in(prof)
        # Schema 校验通过
        errs = run_script("pks_check.py", "all", "--instance", str(self.instance),
                          "--only", "profile")
        self.assertEqual(errs.returncode, 0, errs.stdout + errs.stderr)


class TestCIdempotentRerun(MergeAccuracyBase):
    """Test C：重复执行 B1 幂等。"""

    def test_repeat_b1_no_duplicates_no_meaningless_change(self):
        self.b0()
        self.b1()
        prof = load_profile(self.instance)
        # 把 updated_at 改为旧日期：无实际变化时不得被刷新
        prof["meta"]["updated_at"] = "2020-01-01"
        save_profile(self.instance, prof)
        snapshot = load_profile(self.instance)
        r = self.b1()
        self.assertIn("增量合并完成，无冲突", r.stdout)
        after = load_profile(self.instance)
        self.assertEqual(after, snapshot, "重复 B1 产生了 Profile 变化")
        self.assertEqual(after["meta"]["updated_at"], "2020-01-01",
                         "无意义变化仍刷新了 meta.updated_at")
        evidence_keys_in(after)


class TestDUserConfirmedProtection(MergeAccuracyBase):
    """Test D：user_confirmed 事实不被自动观察覆盖，冲突报告。"""

    def test_user_confirmed_facts_protected(self):
        self.b0()
        self.b1()
        prof = load_profile(self.instance)
        prof["project"]["purpose"] = {
            "value": "定制业务系统", "status": "user_confirmed", "evidence": []}
        prof["project"]["shape"] = {
            "value": "single-repo", "status": "user_confirmed", "evidence": []}
        save_profile(self.instance, prof)
        # 新增 Frontend 仓库（config + 放置），使扫描产生不同观察值
        make_repo(self.ws / "frontend-web", FRONTEND_FILES)
        self.add_repo_to_config("frontend", self.ws / "frontend-web")
        r = self.b1()
        # 冲突被报告，不静默覆盖
        self.assertIn("保留 user_confirmed", r.stdout)
        after = load_profile(self.instance)
        self.assertEqual(after["project"]["purpose"]["value"], "定制业务系统")
        self.assertEqual(after["project"]["purpose"]["status"], "user_confirmed")
        self.assertEqual(after["project"]["shape"]["value"], "single-repo")
        self.assertEqual(after["project"]["shape"]["status"], "user_confirmed")
        # 新仓库事实仍然正常增量合并
        repo_ids = [x["id"] for x in after["topology"]["repositories"]]
        self.assertEqual(sorted(repo_ids), ["backend", "frontend"])
        langs = {(l["name"], l["scope"]["repository_id"])
                 for l in after["technology"]["languages"]}
        self.assertIn(("javascript", "frontend"), langs)
        evidence_keys_in(after)


class TestEUnknownRepoInfo(MergeAccuracyBase):
    """Test E：新增仓库但部分信息未知——不虚构、不伪造、保留 Unknown。"""

    def test_repo_without_build_info_merges_conservatively(self):
        self.b0()
        self.b1()
        before = load_profile(self.instance)
        docs = make_repo(self.ws / "docs", {"notes.txt": "只有说明文件，没有构建配置\n"})
        self.add_repo_to_config("docs", docs)
        r = self.b1()
        self.assertIn("新增 1 个仓库条目", r.stdout)
        after = load_profile(self.instance)
        repo_ids = [x["id"] for x in after["topology"]["repositories"]]
        self.assertEqual(sorted(repo_ids), ["backend", "docs"])
        docs_entry = next(x for x in after["topology"]["repositories"]
                          if x["id"] == "docs")
        self.assertEqual(docs_entry["structure"], "unknown")   # 不虚构结构
        # 不虚构技术栈 / 不伪造命令
        self.assertEqual(
            {(l["name"], l["scope"]["repository_id"])
             for l in after["technology"]["languages"]},
            {(l["name"], l["scope"]["repository_id"])
             for l in before["technology"]["languages"]})
        self.assertEqual(after["technology"]["frameworks"],
                         before["technology"]["frameworks"])
        self.assertEqual(after["commands"], before["commands"])
        # Unknown 保守保留：既有 Unknown 不被删除，也不凭文件名制造推断
        self.assertEqual(len(after.get("unknowns") or []),
                         len(before.get("unknowns") or []))
        self.assertEqual([u["id"] for u in after.get("unknowns") or []],
                         [u["id"] for u in before.get("unknowns") or []])
        evidence_keys_in(after)


class TestFEvidenceIncrement(MergeAccuracyBase):
    """Test F：证据增量合并与去重。"""

    def test_new_evidence_merged_and_deduplicated(self):
        self.b0()
        self.b1()
        before = load_profile(self.instance)
        old_cmds = {(c["repository_id"], c["purpose"], c["command"])
                    for c in before["commands"]}
        # 同一仓库新增 CI 配置 → 新证据源（新 path / locator）
        wf = self.backend / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "ci.yml").write_text(
            "name: ci\non: [push]\njobs:\n  t:\n    steps:\n"
            "      - run: mvn -B test\n", encoding="utf-8")
        self.b1()
        after = load_profile(self.instance)
        new_cmds = {(c["repository_id"], c["purpose"], c["command"])
                    for c in after["commands"]}
        self.assertIn(("backend", "test", "mvn -B test"), new_cmds)
        self.assertTrue(old_cmds <= new_cmds, "既有命令丢失")
        ci_cmd = next(c for c in after["commands"] if c["command"] == "mvn -B test")
        self.assertEqual(ci_cmd["repository_id"], "backend")
        ev_paths = {(e["repository_id"], e["path"]) for e in ci_cmd["evidence"]}
        self.assertIn(("backend", ".github/workflows/ci.yml"), ev_paths)
        self.assertEqual(ci_cmd["declaration_status"], "declared")
        # 再次执行：相同证据不重复
        snapshot = load_profile(self.instance)
        self.b1()
        again = load_profile(self.instance)
        self.assertEqual(again, snapshot, "重复执行产生了重复证据或数据")
        evidence_keys_in(again)


class TestGTemporarilyUnavailableRepo(MergeAccuracyBase):
    """Test G：仓库暂时不可访问 ≠ 已删除（正式 Reconfigure 首版不支持移除）。"""

    def test_unresolvable_repo_not_removed_and_shape_not_degraded(self):
        self.b0(instance_path_mode=True)
        self.b1()
        frontend_bare = make_bare_with_content(
            self.tmp / "frontend-origin.git", FRONTEND_FILES)
        rc, out = self.reconfigure_add([f"frontend={frontend_bare}"])
        self.assertEqual(rc, 0, out)
        with_repo = load_profile(self.instance)
        self.assertEqual(with_repo["project"]["shape"]["value"], "multi-repo")
        # 模拟仓库暂时不可访问（目录被移走，config 仍声明）
        frontend_dir = self.ws / "frontend"
        hidden = self.tmp / "frontend-gone"
        frontend_dir.rename(hidden)
        try:
            r = self.b1()
            self.assertIn("frontend", r.stdout)
            self.assertIn("不可解析", r.stdout)
            self.assertIn("跳过形状更新", r.stdout)
            after = load_profile(self.instance)
            repo_ids = [x["id"] for x in after["topology"]["repositories"]]
            self.assertEqual(sorted(repo_ids), ["backend", "frontend"],
                             "暂不可解析的仓库被误判为已删除")
            self.assertEqual(after["project"]["shape"]["value"], "multi-repo",
                             "Shape 被误降级为 single-repo")
            # 既有记录与证据不受影响
            langs = {(l["name"], l["scope"]["repository_id"])
                     for l in after["technology"]["languages"]}
            self.assertIn(("javascript", "frontend"), langs)
            self.assertIn(("java", "backend"), langs)
            cmds = {(c["repository_id"], c["purpose"], c["command"])
                    for c in after["commands"]}
            self.assertIn(("frontend", "build", "npm run build"), cmds)
            evidence_keys_in(after)
        finally:
            hidden.rename(frontend_dir)
        # 恢复后再次 B1：分支等观测值正常同步，无重复
        snapshot = load_profile(self.instance)
        self.b1()
        again = load_profile(self.instance)
        self.assertEqual(
            {(c["repository_id"], c["purpose"], c["command"]) for c in again["commands"]},
            {(c["repository_id"], c["purpose"], c["command"]) for c in snapshot["commands"]})
        self.assertEqual(
            [x["id"] for x in again["topology"]["repositories"]],
            [x["id"] for x in snapshot["topology"]["repositories"]])


if __name__ == "__main__":
    unittest.main()
