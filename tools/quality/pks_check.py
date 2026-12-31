# -*- coding: utf-8 -*-
"""PKS 统一检查器（离线、可组合、无强制 CLI 产品依赖）。

Batch 07 / Gate 7：
  - 结构检查：config / profile / bootstrap；
  - 领域检查：bugs / features / tasks / acceptance / status / integration / knowledge / candidates；
  - 关联与引用：links（本地链接、Repository/Component/API/BUG/Feature/Knowledge 关联）；
  - 全实例 ID 唯一与文件名一致性：ids；
  - Secret / PII 静态检查：secrets（默认不读取敏感文件名内容，结果区分 Passed/Failed/Skipped/Blocked）；
  - Active Index：index（只改生成区域，确定性重建）；
  - 组合：all [--fast]（跳过较重检查并显式记为 Skipped，不算 Passed）；
  - 产品自检：product（Schema 可解析、模板/角色/Manifest 自洽，供 CI 使用）。

每个检查可单独调用（python tools/quality/pks_check.py <name> --instance <实例根>）。
输出行：[Passed]/[Failed]/[Skipped]/[Blocked] + 最终 SUMMARY；退出码 0 无 Failed/Blocked，1 存在失败或阻塞。
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    derive_overall_status, is_secret_file, load_yaml, validate_against, today,
)
import pks_ui as ui  # noqa: E402

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", ".workbuddy", "__pycache__", "node_modules", ".pytest_cache"}
SECRET_PATTERNS = [
    ("token=", re.compile(r"(?i)\b(?:token|access_token|api_key|apikey|secret|password|passwd)\s*[=:]\s*\S{6,}")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}")),
    ("sk-key", re.compile(r"\bsk-[A-Za-z0-9]{12,}")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("china-id", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
]
ROW_RE = re.compile(r"^\|\s*(Passed|Failed|Not Run|Blocked)\s*\|")

def _configure_output_encoding() -> None:
    """管道输出固定为 UTF-8；真实终端保留平台原生 Unicode 输出。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            # StringIO、受限终端包装器等不支持 reconfigure 时保持原行为。
            pass



class Collector:
    def __init__(self):
        self.rows: list[tuple[str, str, str]] = []

    def emit(self, status: str, label: str, detail: str = ""):
        self.rows.append((status, label, detail))
        print(ui.format_status(status, label) + (f" — {detail}" if detail else ""))

    def counts(self) -> dict:
        c = {"Passed": 0, "Failed": 0, "Skipped": 0, "Blocked": 0}
        for s, _, _ in self.rows:
            c[s] = c.get(s, 0) + 1
        return c


# ---------------------------------------------------------------- 结构检查

def _same_path_str(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == \
            os.path.normcase(os.path.realpath(b))
    except Exception:  # noqa: BLE001
        return False


def _git_root_readonly(path: Path) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, shell=False,
                           encoding="utf-8", errors="replace", timeout=30)
    except Exception:  # noqa: BLE001
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _profile_repository_refs(profile: dict) -> list[tuple[str, str]]:
    """收集 Profile 中引用 repository_id 的位置（用于未知 ID 校验）。"""
    refs: list[tuple[str, str]] = []
    topo = profile.get("topology") or {}
    for comp in topo.get("components") or []:
        if isinstance(comp, dict) and comp.get("repository_id"):
            refs.append((f"topology.components.{comp.get('id')}", comp["repository_id"]))
    for key in ("languages", "frameworks"):
        for i, e in enumerate((profile.get("technology") or {}).get(key) or []):
            if isinstance(e, dict) and (e.get("scope") or {}).get("repository_id"):
                refs.append((f"technology.{key}[{i}]", e["scope"]["repository_id"]))
    for c in profile.get("commands") or []:
        if isinstance(c, dict) and c.get("repository_id"):
            refs.append((f"commands.{c.get('id')}", c["repository_id"]))
    for name, cap in (profile.get("capabilities") or {}).items():
        if isinstance(cap, dict):
            for rid in (cap.get("scope") or {}).get("repository_ids") or []:
                refs.append((f"capabilities.{name}", rid))
    return refs


def check_config(instance: Path, col: Collector):
    p = instance / ".pks" / "config.yaml"
    if not p.exists():
        col.emit("Blocked", ".pks/config.yaml 缺失", "B0 未完成；无法校验实例配置")
        return
    try:
        data = load_yaml(p)
    except Exception as e:  # noqa: BLE001
        col.emit("Blocked", ".pks/config.yaml 无法解析", f"{e.__class__.__name__}: {e}")
        return
    errs = validate_against(data, "config.schema.json")
    col.emit("Failed" if errs else "Passed", "config.yaml -> config.schema.json",
             "; ".join(errs[:2]) if errs else "")
    from pks_paths import (PathResolveError, config_repo_sets,
                           lifecycle_consistency_errors, repo_entry_status,
                           resolve_repo_path)
    sets = config_repo_sets(data)
    dup = sets["active"] & sets["retired"] | sets["pending"] & sets["retired"]
    if dup:
        col.emit("Failed", "Repository ID 在 Active/Pending 与 Retired 集合唯一",
                 "重复 ID：" + ", ".join(sorted(dup)))
    for rid, entry in (data.get("repositories") or {}).items():
        status = repo_entry_status(entry)
        if status == "retired":
            col.emit("Passed", f"Retired 仓库不参与正常路径解析：{rid}",
                     "Retired 条目应位于 retired_repositories（Schema 已提示）")
            continue
        try:
            rp = resolve_repo_path(instance, rid, entry, data)
            if status == "pending_revalidation":
                ok = rp.is_dir()
                detail = "" if ok else f"{entry.get('path')} 不存在（pending_revalidation 待核验）"
                if ok:
                    root = _git_root_readonly(rp)
                    if root is None or not _same_path_str(root, str(rp)):
                        ok = False
                        detail = f"Git Root 不一致或不可用：root={root or '（无法确定）'}"
                col.emit("Passed" if ok else "Failed",
                         f"Pending 仓库路径与 Git Root 可核验：{rid}", detail)
            else:
                ok = rp.is_dir()
                detail = "" if ok else f"{entry.get('path')} 不存在"
                col.emit("Passed" if ok else "Failed", f"仓库路径可解析：{rid}", detail)
        except PathResolveError as e:
            ok = False
            detail = f"路径解析失败：{e}"
            if status == "pending_revalidation":
                col.emit("Failed", f"Pending 仓库路径与 Git Root 可核验：{rid}", detail)
            else:
                col.emit("Failed", f"仓库路径可解析：{rid}", detail)
    for rid in sorted((data.get("retired_repositories") or {}).keys()):
        # Retired：不执行路径解析，不因 last_path 不存在而 Failed
        col.emit("Passed", f"Retired 仓库跳过路径解析：{rid}",
                 "仅保留历史身份；不因最后已知路径不存在判定失败")
    # Config / Profile 生命周期一致性
    pp = instance / "project" / "PROFILE.yaml"
    profile = None
    if pp.exists():
        try:
            profile = load_yaml(pp)
        except Exception as e:  # noqa: BLE001
            col.emit("Blocked", "Config / Profile Repository 生命周期一致",
                     f"PROFILE.yaml 无法解析：{e.__class__.__name__}: {e}")
            profile = None
    if profile is not None:
        lc_errs = lifecycle_consistency_errors(data, profile)
        if lc_errs:
            col.emit("Blocked", "Config / Profile Repository 生命周期一致",
                     "; ".join(lc_errs[:2]))
        known = sets["known"]
        unknown_refs = [(loc, rid) for loc, rid in _profile_repository_refs(profile)
                        if rid not in known]
        if unknown_refs:
            col.emit("Failed", "Profile Repository 引用均指向已知 Repository ID",
                     "; ".join(f"{loc}->{rid}" for loc, rid in unknown_refs[:3]))


def check_profile(instance: Path, col: Collector):
    p = instance / "project" / "PROFILE.yaml"
    if not p.exists():
        col.emit("Skipped", "project/PROFILE.yaml 检查", "B1 未完成（可选，跳过不计通过）")
        return
    try:
        data = load_yaml(p)
    except Exception as e:  # noqa: BLE001
        col.emit("Failed", "project/PROFILE.yaml 无法解析", str(e))
        return
    errs = validate_against(data, "project-profile.schema.json")
    col.emit("Failed" if errs else "Passed", "PROFILE.yaml -> project-profile.schema.json",
             "; ".join(errs[:2]) if errs else "")
    if not errs:
        shape = (data.get("project", {}).get("shape") or {}).get("status")
        col.emit("Passed", f"project.shape 状态={shape}（未知保持 unknown/pending，未伪造事实）")


def check_bootstrap(instance: Path, col: Collector):
    p = instance / ".pks" / "bootstrap-state.yaml"
    if not p.exists():
        col.emit("Blocked", ".pks/bootstrap-state.yaml 缺失", "B0 未完成")
        return
    try:
        data = load_yaml(p)
    except Exception as e:  # noqa: BLE001
        col.emit("Blocked", ".pks/bootstrap-state.yaml 无法解析", str(e))
        return
    errs = validate_against(data, "bootstrap-state.schema.json")
    col.emit("Failed" if errs else "Passed", "bootstrap-state.yaml -> schema",
             "; ".join(errs[:2]) if errs else "")
    if not errs:
        derived = derive_overall_status(data["bootstrap"]["stages"])
        written = data["bootstrap"]["overall_status"]
        col.emit("Passed" if derived == written else "Failed", "overall_status == derived(stages)",
                 "" if derived == written else f"written={written} derived={derived}")


# ---------------------------------------------------------------- 领域检查

def _bug_files(instance: Path):
    """产出 (path, fm, err)。解析失败不抛异常：err 为可读原因（转为 Failed）。"""
    from tools.workflows.bug_workflow import bug_files, load_bug
    for p in bug_files(instance):
        try:
            fm, _ = load_bug(p)
            yield p, fm, None
        except Exception as e:  # noqa: BLE001
            yield p, None, f"{e.__class__.__name__}: {str(e).splitlines()[0][:120]}"


def _feature_files(instance: Path):
    from tools.workflows.feature_workflow import feature_dirs, load_feature, load_tasks
    for d in feature_dirs(instance):
        try:
            fm, _ = load_feature(d)
            tasks_fm, _ = load_tasks(d)
            yield d, fm, tasks_fm, None
        except Exception as e:  # noqa: BLE001
            yield d, None, None, f"{e.__class__.__name__}: {str(e).splitlines()[0][:120]}"


def check_bugs(instance: Path, col: Collector):
    from tools.workflows.bug_workflow import find_bug
    found = 0
    for p, fm, err in _bug_files(instance):
        found += 1
        rel = p.relative_to(instance).as_posix()
        if err:
            col.emit("Failed", f"BUG 解析失败：{rel}", err)
            continue
        errs = validate_against(fm, "bug.schema.json")
        if errs:
            col.emit("Failed", f"BUG Schema：{rel}", "; ".join(errs[:2]))
            continue
        col.emit("Passed", f"BUG Schema：{rel}")
        if fm.get("status") in ("verified", "closed") and fm.get("verification") != "verified":
            col.emit("Failed", f"BUG 状态轴：{rel}", "verified/closed 必须 verification=verified")
        if fm.get("status") == "duplicate" and not find_bug(instance, str(fm.get("duplicate_of") or "")):
            col.emit("Failed", f"BUG duplicate_of：{rel}", f"指向不存在 {fm.get('duplicate_of')}")
    if found == 0:
        col.emit("Skipped", "BUG 检查", "无 BUG 记录（按需创建）")


def check_tasks(instance: Path, col: Collector):
    from tools.workflows.feature_workflow import has_cycle
    found = 0
    for d, fm, tasks_fm, err in _feature_files(instance):
        found += 1
        rel = (d / "TASKS.md").relative_to(instance).as_posix()
        if err:
            col.emit("Failed", f"TASKS 解析失败：{rel}", err)
            continue
        errs = validate_against(tasks_fm, "tasks.schema.json")
        if errs:
            col.emit("Failed", f"TASKS Schema：{rel}", "; ".join(errs[:2]))
        cyc = has_cycle(tasks_fm.get("tasks") or [])
        if cyc:
            col.emit("Failed", f"任务依赖环：{rel}", f"{cyc[:4]}")
        elif not errs:
            col.emit("Passed", f"TASKS Schema + 依赖无环：{rel}")
        for t in tasks_fm.get("tasks") or []:
            v = t.get("verification") or {}
            if t.get("status") == "done" and v.get("result") != "Passed":
                col.emit("Failed", f"任务状态同步：{rel} {t.get('task_id')}",
                         f"status=done 但 verification.result={v.get('result')}")
    if found == 0:
        col.emit("Skipped", "TASKS 检查", "无 Feature 记录")


def check_acceptance(instance: Path, col: Collector):
    from tools.workflows.feature_workflow import ac_gate_problems, ac_rows
    found = 0
    for d, fm, _, err in _feature_files(instance):
        found += 1
        rel = (d / "FEATURE.md").relative_to(instance).as_posix()
        if err:
            col.emit("Failed", f"FEATURE 解析失败：{rel}", err)
            continue
        acs = ac_rows(_feature_body(d))
        for a in acs:
            col.emit("Passed", f"AC 行可解析：{rel} {a['id']}")
        # Verified / Released 执行严格证据门禁（PKS-CORE-DATA-INTEGRITY-001）；
        # 其他生命周期按现有策略不做 AC 强制，避免影响日常开发中的记录
        if fm.get("lifecycle_status") in ("verified", "released"):
            gate_problems = ac_gate_problems(_feature_body(d))
            if gate_problems:
                for p in gate_problems:
                    col.emit("Failed", f"Acceptance Gate：{rel}", p)
            else:
                col.emit("Passed", f"Acceptance Gate：{rel}")
    if found == 0:
        col.emit("Skipped", "Acceptance 检查", "无 Feature 记录")


def _feature_body(feat_dir: Path) -> str:
    from tools.workflows.feature_workflow import split_md
    return split_md((feat_dir / "FEATURE.md").read_text(encoding="utf-8"))[2]


def check_features(instance: Path, col: Collector):
    found = 0
    for d, fm, tasks_fm, err in _feature_files(instance):
        found += 1
        rel = (d / "FEATURE.md").relative_to(instance).as_posix()
        if err:
            col.emit("Failed", f"FEATURE 解析失败：{rel}", err)
            continue
        errs = validate_against(fm, "feature.schema.json")
        if errs:
            col.emit("Failed", f"FEATURE Schema：{rel}", "; ".join(errs[:2]))
            continue
        col.emit("Passed", f"FEATURE Schema：{rel}")
        lc = fm.get("lifecycle_status")
        if lc in ("verified", "released") and fm.get("verification") != "verified":
            col.emit("Failed", f"Feature 状态轴：{rel}", "verified/released 必须 verification=verified")
        if lc not in ("verified", "released", "archived") and fm.get("verification") == "verified":
            col.emit("Failed", f"Feature 状态轴：{rel}", "未 verified 生命周期却 verification=verified")
        terrs = validate_against(tasks_fm, "tasks.schema.json")
        if terrs:
            col.emit("Failed", f"TASKS Schema：{rel}", "; ".join(terrs[:2]))
    if found == 0:
        col.emit("Skipped", "Feature 检查", "无 Feature 记录")


def check_status(instance: Path, col: Collector):
    """状态同步/转换一致性（跨 BUG / Feature / Task）。"""
    ok = True
    for p, fm, err in _bug_files(instance):
        if err:
            continue
        rel = p.relative_to(instance).as_posix()
        if fm.get("status") in ("verified", "closed") and fm.get("verification") != "verified":
            col.emit("Failed", f"状态同步：{rel}", "verified/closed 但 verification!=verified")
            ok = False
    for d, fm, tasks_fm, err in _feature_files(instance):
        if err:
            continue
        rel = d.relative_to(instance).as_posix()
        lc = fm.get("lifecycle_status")
        if lc in ("verified", "released") and fm.get("verification") != "verified":
            col.emit("Failed", f"状态同步：{rel}", "verified/released 但 verification!=verified")
            ok = False
        if lc not in ("verified", "released", "archived") and fm.get("verification") == "verified":
            col.emit("Failed", f"状态同步：{rel}", "非 verified 生命周期却 verification=verified")
            ok = False
        for t in tasks_fm.get("tasks") or []:
            if t.get("status") == "done" and (t.get("verification") or {}).get("result") != "Passed":
                col.emit("Failed", f"状态同步：{rel} 任务 {t.get('task_id')}", "done 但 result!=Passed")
                ok = False
    if ok:
        col.emit("Passed", "状态同步检查（BUG / Feature / Task 状态轴一致）")


def check_knowledge(instance: Path, col: Collector):
    import tools.knowledge.knowledge_check as kc
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = kc.cmd_canonical(instance, today(), False)
    lines = [l for l in buf.getvalue().splitlines()
             if l.startswith("[Failed]") or l.startswith("[Review]") or l.startswith("[Info]")]
    for l in lines:
        if l.startswith("[Failed]"):
            col.emit("Failed", "Canonical Knowledge", l[9:].strip())
        elif l.startswith("[Review]"):
            col.emit("Skipped", "Canonical Knowledge（复审提示）", l[9:].strip())
    if not any(l.startswith("[Failed]") for l in lines):
        col.emit("Passed" if rc == 0 else "Failed", "Canonical Knowledge Schema/门禁",
                 "无 Canonical 记录（按需创建）" if any("[Info]" in l for l in lines) else "")


def check_candidates(instance: Path, col: Collector):
    import tools.knowledge.knowledge_check as kc
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = kc.cmd_candidates(instance)
    fails = [l for l in buf.getvalue().splitlines() if l.startswith("[Failed]")]
    for l in fails:
        col.emit("Failed", "Candidate 检查", l[9:].strip())
    if not fails:
        col.emit("Passed", "Candidate 检查（无 Frontmatter/三态/Related/Source/引用真实）")


def check_integration(instance: Path, col: Collector):
    found = 0
    for d, fm, _, err in _feature_files(instance):
        for f in d.glob("INTEGRATION-*.md"):
            found += 1
            rel = f.relative_to(instance).as_posix()
            text = f.read_text(encoding="utf-8")
            for i, line in enumerate(text.splitlines(), 1):
                if not line.startswith("|") or re.match(r"^\|\s*(Scenario|场景|---|-|\s*\|)", line):
                    continue
                cells = [c.strip() for c in line.strip("|").split("|")]
                if len(cells) < 6:
                    continue
                result, cmd, evidence = cells[4], cells[1], cells[5]
                if result not in ("Passed", "Failed", "Not Run", "Blocked"):
                    col.emit("Failed", f"Integration 结果枚举：{rel}:{i}", f"result={result}")
                elif result == "Passed" and (cmd in ("", "—", "未执行") or evidence in ("", "—")):
                    col.emit("Failed", f"Integration Passed 证据：{rel}:{i}",
                             "Passed 需真实命令与证据（静态/空值不可声称联调通过）")
                else:
                    col.emit("Passed", f"Integration 行：{rel}:{i} ({result})")
            if _has_secret(text):
                col.emit("Failed", f"Integration 敏感信息：{rel}", "命中 Secret/PII 模式")
    if found == 0:
        col.emit("Skipped", "Integration 检查", "无 INTEGRATION 记录（单端 Feature 可不建，T12）")


def _has_secret(text: str) -> bool:
    return any(p.search(text) for _, p in SECRET_PATTERNS)


# ---------------------------------------------------------------- 关联与 ID

def check_links(instance: Path, col: Collector):
    import re as _re
    failures = 0
    # 1) 本地 Markdown 链接
    for f in sorted(instance.rglob("*.md")):
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        rel = f.relative_to(instance).as_posix()
        if rel.startswith("state/"):
            continue  # 生成投影不检查链接
        text = f.read_text(encoding="utf-8", errors="replace")
        text = _re.sub(r"```.*?```", "", text, flags=_re.S)
        for m in _re.finditer(r"\[([^\]]+)\]\(([^)#]+?)(?:#[^)]*)?\)", text):
            target = m.group(2).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            resolved = (f.parent / target).resolve()
            if not resolved.exists():
                col.emit("Failed", f"失效本地链接：{rel}", f"{m.group(1)} -> {target}")
                failures += 1
    if failures == 0:
        col.emit("Passed", "本地 Markdown 链接可解析")

    # 2) Repository / Component / API / BUG / Feature / Knowledge 关联
    assoc_fail = 0
    assoc_blocked = 0
    cfg = {}
    cp = instance / ".pks" / "config.yaml"
    if cp.exists():
        cfg = load_yaml(cp)
    from pks_paths import config_repo_sets
    repo_sets = config_repo_sets(cfg)
    active_ids = repo_sets["active"]
    pending_ids = repo_sets["pending"]
    retired_ids = repo_sets["retired"]
    known_ids = repo_sets["known"]
    comp_ids: set = set()
    comp_repo: dict = {}
    pp = instance / "project" / "PROFILE.yaml"
    if pp.exists():
        prof = load_yaml(pp)
        for comp in (prof.get("topology", {}).get("components") or []):
            comp_ids.add(comp.get("id"))
            if comp.get("id"):
                comp_repo[comp.get("id")] = comp.get("repository_id")
    retired_comp_ids = {cid for cid, rid in comp_repo.items() if rid in retired_ids}
    api_dir = instance / "work" / "api-contracts"

    def api_exists(api: str) -> bool:
        return any(f.name.startswith(api + "-") or f.name == api + ".md" or f.name.startswith(api)
                   for f in api_dir.glob("*.md")) if api_dir.exists() else False

    for p, fm, err in _bug_files(instance):
        if err:
            continue
        rel = p.relative_to(instance).as_posix()
        fid = fm.get("feature_id")
        if fid and fid != "N/A":
            from tools.workflows.feature_workflow import find_feature
            if not find_feature(instance, str(fid)):
                col.emit("Failed", f"BUG Feature 关联：{rel}", f"feature_id={fid} 不存在")
                assoc_fail += 1
        for api in (fm.get("api_ids") or []):
            if not api_exists(str(api)):
                col.emit("Failed", f"BUG API 关联：{rel}", f"api_id={api} 不存在于 work/api-contracts/")
                assoc_fail += 1
    for d, fm, tasks_fm, err in _feature_files(instance):
        if err:
            continue
        rel = d.relative_to(instance).as_posix()
        for api in (fm.get("api_ids") or []):
            if not api_exists(str(api)):
                col.emit("Failed", f"Feature API 关联：{rel}", f"api_id={api} 不存在")
                assoc_fail += 1
        for t in (tasks_fm.get("tasks") or []):
            rid = t.get("repository_id")
            if rid:
                historical = t.get("status") in ("done", "not_applicable")
                if known_ids and rid not in known_ids:
                    col.emit("Failed", f"Task Repository 引用：{rel} {t.get('task_id')}",
                             f"repository_id={rid} 未在 config 声明（未知 Repository ID）")
                    assoc_fail += 1
                elif rid in retired_ids and historical:
                    col.emit("Passed", f"历史 Task 引用 Retired Repository 合法："
                                       f"{rel} {t.get('task_id')}",
                             f"repository_id={rid} 保持历史可追溯")
                elif rid in retired_ids and not historical:
                    col.emit("Blocked", f"活动 Task 指向 Retired Repository："
                                        f"{rel} {t.get('task_id')}",
                             f"repository_id={rid} status={t.get('status')}；"
                             "不得继续以 Retired Repository 作为开发目标")
                    assoc_blocked += 1
            cid = t.get("component_id")
            if cid:
                historical = t.get("status") in ("done", "not_applicable")
                if comp_ids and cid not in comp_ids:
                    col.emit("Failed", f"Task Component 引用：{rel} {t.get('task_id')}",
                             f"component_id={cid} 不在 PROFILE components")
                    assoc_fail += 1
                elif cid in retired_comp_ids and not historical:
                    col.emit("Blocked", f"活动 Task 引用 Retired Repository 的 Component："
                                        f"{rel} {t.get('task_id')}",
                             f"component_id={cid} 所属 Repository 已 retired，"
                             "不得作为当前可用 Component")
                    assoc_blocked += 1
    for p, fm in _knowledge_docs(instance):
        rel = p.relative_to(instance).as_posix()
        for field in ("related", "supersedes", "superseded_by"):
            for ref in (fm.get(field) or []):
                if not _id_exists(instance, str(ref)):
                    col.emit("Failed", f"Knowledge 关联：{rel}", f"{field}={ref} 不存在")
                    assoc_fail += 1
        for src in (fm.get("source") or []):
            if not isinstance(src, dict):
                continue
            rid = src.get("repository_id")
            if not rid:
                continue
            if known_ids and rid not in known_ids:
                col.emit("Failed", f"Knowledge Repository 引用：{rel}",
                         f"source.repository_id={rid} 未在 config 声明（未知 Repository ID）")
                assoc_fail += 1
            elif rid in retired_ids:
                col.emit("Passed", f"Knowledge 历史来源引用 Retired Repository 合法：{rel}",
                         f"source.repository_id={rid}；不因 Repository Retired 否定知识")
    if assoc_fail == 0 and assoc_blocked == 0:
        col.emit("Passed", "Repository / Component / API / BUG / Feature / Knowledge 关联均可解析")


def _knowledge_docs(instance: Path):
    from tools.knowledge.knowledge_check import iter_canonical, parse_frontmatter
    for md in iter_canonical(instance):
        fm, _ = parse_frontmatter(md)
        if fm:
            yield md, fm


def _id_exists(instance: Path, ref: str) -> bool:
    for root in ("work", "knowledge"):
        base = instance / root
        if base.exists() and any(ref in p.name for p in base.rglob("*")):
            return True
    return False


def check_ids(instance: Path, col: Collector):
    """全实例重复 ID 与文件名一致性。"""
    seen: dict[str, str] = {}
    dup = 0
    for p, fm, err in _bug_files(instance):
        if err:
            col.emit("Failed", f"ID 检查解析失败：{p.name}", err)
            dup += 1
            continue
        _collect_id(p, fm.get("id"), "BUG", seen, col, dup_box := [0])
    for d, fm, tasks_fm, err in _feature_files(instance):
        if err:
            col.emit("Failed", f"ID 检查解析失败：{d.name}", err)
            dup += 1
            continue
        box = [0]
        _collect_id(d / "FEATURE.md", fm.get("id"), "FEAT", seen, col, box)
        dup += box[0]
        tids = [t.get("task_id") for t in (tasks_fm.get("tasks") or [])]
        if len(tids) != len(set(tids)):
            col.emit("Failed", f"Task ID 重复：{d.relative_to(instance).as_posix()}",
                     f"{sorted({x for x in tids if tids.count(x) > 1})}")
            dup += 1
    from tools.knowledge.knowledge_check import iter_canonical, iter_candidates, parse_frontmatter
    for md in iter_canonical(instance):
        fm, _ = parse_frontmatter(md)
        if fm:
            _collect_id(md, fm.get("id"), "KNOW", seen, col)
    for md in iter_candidates(instance):
        m = re.match(r"(KC-[A-Z][A-Z0-9]*-\d{3,})", md.name)
        _collect_id(md, m.group(1) if m else None, "KC", seen, col)
    if dup == 0:
        col.emit("Passed", f"全实例 ID 唯一（扫描 {len(seen)} 个记录 ID）")


def _collect_id(path: Path, ident, prefix: str, seen: dict, col: Collector,
                dup_box: list | None = None) -> None:
    ident = str(ident or "")
    if not ident:
        col.emit("Failed", f"ID 缺失：{path.name}", "Frontmatter/文件名无 ID")
        if dup_box is not None:
            dup_box[0] += 1
        return
    if not ident.startswith(prefix + "-"):
        col.emit("Failed", f"ID 前缀不符：{path.name}", f"{ident} 应以 {prefix}- 开头")
    if path.name == "FEATURE.md":
        ok_name = path.parent.name.startswith(ident)
    elif path.name.startswith("KC-") or path.name.startswith("KC-"):
        ok_name = path.name.startswith(ident)
    else:
        ok_name = path.name.startswith(ident)
    problems = 0
    if not ok_name:
        col.emit("Failed", f"文件名与 ID 不一致：{path.name}", f"Frontmatter id={ident}")
        problems += 1
    if ident in seen:
        col.emit("Failed", f"重复 ID：{ident}", f"{seen[ident]} 与 {path.name} 冲突")
        problems += 1
        if dup_box is not None:
            dup_box[0] += problems
        return
    seen[ident] = path.name
    if problems == 0:
        col.emit("Passed", f"ID 唯一且文件名一致：{ident}")
    if dup_box is not None:
        dup_box[0] += problems


def check_secrets(instance: Path, col: Collector, fast: bool = False):
    """Secret / PII 静态检查。敏感文件名默认不读取内容（记 Skipped）；读失败记 Blocked。"""
    if fast:
        col.emit("Skipped", "Secret/PII 静态检查", "fast 模式跳过（未扫描，不计通过）")
        return
    scanned, skipped, blocked, failed = 0, 0, 0, 0
    for f in sorted(instance.rglob("*")):
        if not f.is_file():
            continue
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        rel = f.relative_to(instance).as_posix()
        if rel.startswith("state/"):
            continue
        if is_secret_file(f.name):
            col.emit("Skipped", f"敏感文件名未读取：{rel}", "按规则不读取凭据文件内容")
            skipped += 1
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            col.emit("Blocked", f"无法读取：{rel}", f"{e.__class__.__name__}: {e}")
            blocked += 1
            continue
        scanned += 1
        hits = 0
        for line_no, line in enumerate(text.splitlines(), 1):
            for name, pat in SECRET_PATTERNS:
                if pat.search(line):
                    col.emit("Failed", f"疑似敏感信息：{rel}:{line_no}", f"命中模式 {name}（值不回显）")
                    hits += 1
                    failed += 1
        if hits:
            continue
    if blocked:
        pass  # Blocked 行已逐条记录
    elif failed:
        pass
    else:
        col.emit("Passed", f"Secret/PII 扫描通过（扫描 {scanned} 个文本文件；跳过敏感文件 {skipped} 个）")


# ---------------------------------------------------------------- Index 与组合

def check_index_consistency(instance: Path, col: Collector, regenerate: bool = False):
    from pks_index import (IndexWriteBlocked, render_active_bugs,
                           render_active_features, region_status, write_generated)
    from tools.workflows.bug_workflow import bug_files
    from tools.workflows.feature_workflow import feature_dirs
    specs = [
        ("ACTIVE-BUGS", render_active_bugs, bug_files(instance)),
        ("ACTIVE-FEATURES", render_active_features, feature_dirs(instance)),
    ]
    for name, render, records in specs:
        path = instance / "state" / f"{name}.md"
        if regenerate:
            try:
                st = write_generated(path, name, render(instance))
            except IndexWriteBlocked as e:
                col.emit("Blocked", f"{name} 写入阻断（原文件保留）", str(e))
                continue
            col.emit("Passed", f"{name} 生成区已更新（{st}；只改生成区域，保留用户维护区）")
            continue
        if not path.exists():
            if records:
                col.emit("Failed", f"{name} 索引缺失", f"存在 {len(records)} 条记录但未生成索引；请运行 index")
            else:
                col.emit("Skipped", f"{name} 索引", "无记录且未生成（按需创建）")
            continue
        st = region_status(path, name, render(instance))
        if st == "OK":
            col.emit("Passed", f"{name} 生成区与源记录一致")
        elif st == "MISMATCH":
            col.emit("Failed", f"{name} 生成区被修改/过期",
                     "与源记录重建结果不一致（手工改生成区或未重建）；运行 index 重建")
        elif st == "NO_MARKERS":
            col.emit("Failed", f"{name} 缺少生成区标记",
                     "无法区分生成区与用户区；index 仅迁移已确认的旧版格式，"
                     "其余结构异常将阻断写入以保护文件，请人工检查该文件")
        else:
            col.emit("Failed", f"{name} 状态异常", st)


def run_index(instance: Path, col: Collector):
    check_index_consistency(instance, col, regenerate=True)


FAST_SKIPPED = [
    ("knowledge", "fast 模式跳过 Knowledge 校验（未执行，不计通过）"),
    ("candidates", "fast 模式跳过 Candidate 校验"),
    ("acceptance", "fast 模式跳过 Acceptance Gate 检查"),
    ("integration", "fast 模式跳过 Integration 检查"),
    ("links", "fast 模式跳过本地链接与关联解析"),
    ("index", "fast 模式跳过索引一致性检查"),
]

CHECK_ORDER = ["config", "profile", "bootstrap", "bugs", "features", "tasks",
               "acceptance", "status", "knowledge", "candidates", "integration",
               "links", "ids", "secrets", "index"]

IMPLEMENTATIONS = {
    "config": check_config, "profile": check_profile, "bootstrap": check_bootstrap,
    "bugs": check_bugs, "features": check_features, "tasks": check_tasks,
    "acceptance": check_acceptance, "status": check_status, "knowledge": check_knowledge,
    "candidates": check_candidates, "integration": check_integration, "links": check_links,
    "ids": check_ids, "index": lambda inst, col: check_index_consistency(inst, col),
}


def run_all(instance: Path, col: Collector, fast: bool = False, only: list | None = None):
    # 每次执行使用独立的本次检查项集合：不修改模块级 CHECK_ORDER，
    # 也不修改调用方传入的 only 列表（--fast 过滤只作用于本次执行）。
    names = list(only) if only else list(CHECK_ORDER)
    if fast and not only:
        for name in [n for n, _ in FAST_SKIPPED]:
            if name in names:
                names.remove(name)
        for name, reason in FAST_SKIPPED:
            if name == "secrets":
                continue
            col.emit("Skipped", f"{name} 检查", reason)
    for name in [n for n in CHECK_ORDER if n in names]:
        try:
            if name == "secrets":
                check_secrets(instance, col, fast=fast and not only)
            else:
                IMPLEMENTATIONS[name](instance, col)
        except Exception as e:  # noqa: BLE001
            col.emit("Blocked", f"{name} 检查异常", f"{e.__class__.__name__}: {e}")


# ---------------------------------------------------------------- 产品自检（CI）

def check_product(col: Collector):
    schemas = sorted((PRODUCT_ROOT / "schemas").glob("*.schema.json"))
    if not schemas:
        col.emit("Failed", "产品 Schema 存在性", "schemas/ 无 Schema 文件")
    for s in schemas:
        try:
            json.loads(s.read_text(encoding="utf-8"))
            col.emit("Passed", f"Schema 可解析：{s.name}")
        except Exception as e:  # noqa: BLE001
            col.emit("Failed", f"Schema 不可解析：{s.name}", str(e))
    manifest_path = PRODUCT_ROOT / "product-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        col.emit("Failed", "product-manifest.json 可解析", str(e))
        return
    upgrade = manifest.get("instance_upgrade")
    upgrade_valid = isinstance(upgrade, dict)
    upgrade_message = "instance_upgrade 兼容性契约格式有效"
    if upgrade_valid:
        protocol = upgrade.get("protocol_version")
        minimum_protocol = upgrade.get("minimum_protocol_version", protocol)
        minimum_version = upgrade.get("minimum_instance_version")
        maximum_version = upgrade.get("maximum_instance_version_exclusive")
        semver = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")
        upgrade_valid = (
            isinstance(protocol, int) and not isinstance(protocol, bool) and protocol >= 1
            and isinstance(minimum_protocol, int) and not isinstance(minimum_protocol, bool)
            and 1 <= minimum_protocol <= protocol
            and isinstance(minimum_version, str) and bool(semver.fullmatch(minimum_version))
            and (maximum_version is None or
                 (isinstance(maximum_version, str) and bool(semver.fullmatch(maximum_version))))
        )
        if not upgrade_valid:
            upgrade_message = "protocol_version / minimum_protocol_version / 版本兼容范围配置无效"
    else:
        upgrade_message = "product-manifest.json 缺少 instance_upgrade 兼容性契约"
    col.emit("Passed" if upgrade_valid else "Failed",
             "Instance Upgrade 兼容性契约", upgrade_message)
    missing = []
    for key in ("core_sources", "adapters", "role_profiles", "schemas",
                "record_templates", "instance_template", "runtime_scripts", "tests",
                "examples", "governance"):
        for item in manifest.get(key, []):
            if not (PRODUCT_ROOT / item).exists():
                missing.append(item)
    col.emit("Failed" if missing else "Passed", "Manifest 资产均存在",
             "; ".join(missing[:3]) if missing else f"{sum(len(manifest.get(k, [])) for k in ('core_sources','adapters','role_profiles','schemas','record_templates','instance_template','runtime_scripts','tests','examples','governance'))} 项")
    for role in ("frontend", "backend", "fullstack"):
        rp = PRODUCT_ROOT / "roles" / f"{role}.md"
        if not rp.exists():
            col.emit("Failed", f"角色 Profile 存在：{role}.md", "缺失")
            continue
        import yaml
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", rp.read_text(encoding="utf-8"), re.S)
        if not m:
            col.emit("Failed", f"角色 Profile Frontmatter：{role}.md", "无 Frontmatter")
            continue
        errs = validate_against(yaml.safe_load(m.group(1)), "role-profile-frontmatter.schema.json")
        col.emit("Failed" if errs else "Passed", f"角色 Profile Schema：{role}.md",
                 "; ".join(errs[:2]) if errs else "")


def main(argv: list[str] | None = None) -> int:
    _configure_output_encoding()
    ap = argparse.ArgumentParser(description="PKS 统一检查器（离线）")
    ap.add_argument("command", choices=CHECK_ORDER + ["all", "index-rebuild"]
                    if False else CHECK_ORDER + ["all", "product"])
    ap.add_argument("--instance", help="Project PKS Instance 根目录（product 子命令不需要）")
    ap.add_argument("--fast", action="store_true", help="all 的快速模式：跳过较重检查并显式记 Skipped")
    ap.add_argument("--only", default="", help="all 只运行指定检查（逗号分隔）")
    args = ap.parse_args(argv)
    col = Collector()
    if args.command == "product":
        check_product(col)
    else:
        if not args.instance:
            print(ui.format_status("blocked", "缺少 --instance 参数（product 子命令除外）"))
            return 2
        instance = Path(args.instance).resolve()
        if not instance.is_dir():
            col.emit("Blocked", "实例目录不存在", str(instance))
        elif args.command == "all":
            only = [x.strip() for x in args.only.split(",") if x.strip()] or None
            if only and any(x not in CHECK_ORDER for x in only):
                col.emit("Blocked", "--only 含未知检查名", args.only)
            else:
                run_all(instance, col, fast=args.fast, only=only)
        elif args.command == "index":
            run_index(instance, col)
        elif args.command == "secrets":
            check_secrets(instance, col)
        else:
            try:
                IMPLEMENTATIONS[args.command](instance, col)
            except Exception as e:  # noqa: BLE001
                col.emit("Blocked", f"{args.command} 检查异常", f"{e.__class__.__name__}: {e}")
    counts = col.counts()
    print()
    print(f"SUMMARY: 通过={counts['Passed']} 失败={counts['Failed']} "
          f"跳过={counts['Skipped']} 阻断={counts['Blocked']}")
    return 0 if counts["Failed"] == 0 and counts["Blocked"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
