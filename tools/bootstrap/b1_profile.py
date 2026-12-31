# -*- coding: utf-8 -*-
"""B1：Minimal Project Profile（最小项目档案）。

实现 Bootstrap 设计 v0.4 §6（B1-01 ~ B1-10）与 §6.3 允许/禁止检查范围：
  只读、有限、可追溯；仅根目录一层、README、构建/包配置 allowlist、CI 入口、
  显式声明的 Monorepo 子项目清单；不递归源码树；不读取凭据文件内容；
  不运行 Build/Test；命令只记录声明（declared / user_confirmed）。

用法：
  python tools/bootstrap/b1_profile.py --instance <实例根> \
      [--project-id slug] [--project-name "..."] [--purpose "..."] \
      [--lifecycle brownfield|greenfield] \
      [--constraint id=category=statement] [--empty-project]

Profile 字段与状态枚举以 schemas/project-profile.schema.json 为唯一权威。
退出码：0 完成；3 暂停；4 阻断；1 错误。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, EXIT_OK, EXIT_PAUSED,
    derive_overall_status, dump_yaml, exclusive_write_yaml, is_secret_file,
    is_within, load_yaml, new_stage, print_zh, today, validate_against,
)
from pks_paths import (  # noqa: E402
    PathResolveError, REPO_STATUS_ACTIVE, REPO_STATUS_PENDING,
    REPO_STATUS_RETIRED, available_profile_capabilities,
    available_profile_commands, profile_repo_map, profile_repo_status,
    repo_entry_status, resolve_repo_path, write_yaml_transactional,
)
import pks_ui as ui  # noqa: E402


def _zh(status: str, text: str, detail: str = "") -> None:
    print_zh(ui.format_status(status, text) + (f" — {detail}" if detail else ""))

# ---- 根目录一层 allowlist（构建/包/CI/文档）；其余文件只记录名称，不打开 ----
BUILD_FILES = {
    "package.json", "pnpm-workspace.yaml", "package-lock.json", "yarn.lock",
    "pnpm-lock.yaml", "tsconfig.json",
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle",
    "settings.gradle.kts", "mvnw", "gradlew",
    "pyproject.toml", "Pipfile", "tox.ini",
    "go.mod", "go.work", "Cargo.toml", "Cargo.lock",
    "Gemfile", "composer.json", "Makefile",
}
README_FILES = {"README.md", "README.rst", "README.txt", "readme.md"}
AGENT_FILES = {"AGENTS.md", "CLAUDE.md"}
EXCLUDED_DIRS = {"node_modules", "vendor", "target", "build", "dist",
                 ".next", ".git", "__pycache__", ".venv", "venv"}
MAX_WORKSPACE_SUBPROJECTS = 20  # Monorepo 声明子项目过多时只记录数量，不批量读取

FRAMEWORK_HINTS = {
    "vue": "vue", "react": "react", "vite": "vite", "next": "next.js",
    "express": "express", "quasar": "quasar", "element-plus": "element-plus",
    "spring-boot": "spring boot", "django": "django", "flask": "flask",
    "fastapi": "fastapi", "gin": "gin", "mybatis": "mybatis",
}
LANG_FROM_MANIFEST = {
    "package.json": "javascript", "tsconfig.json": "typescript",
    "pom.xml": "java", "build.gradle": "java", "build.gradle.kts": "java",
    "pyproject.toml": "python", "requirements.txt": "python",
    "requirements-dev.txt": "python", "go.mod": "go",
    "Cargo.toml": "rust", "composer.json": "php", "Gemfile": "ruby",
}


def git_read(repo: Path, *args: str) -> str | None:
    """只读 Git 查询；失败返回 None。绝不修改 Git 状态。"""
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def ev(kind: str, repo_id: str, path: str, note: str = "", locator: str = "") -> dict:
    """构造符合 project-profile.schema.json $defs/evidence 的证据对象。

    path 为相对 Source Repository 根目录的路径（相对路径规则见
    agent-system/CORE-RULES.md §1 与 SOURCE-BASIS 历史出处：CANONICAL-PATH-MAP 规则 6）。
    """
    e: dict = {"kind": kind, "repository_id": repo_id, "path": path,
               "observed_at": today()}
    if locator:
        e["locator"] = locator
    if note:
        e["note"] = note
    return e


def fact(value, status: str, evidence: list) -> dict:
    return {"value": value, "status": status, "evidence": evidence}


# ---- 合并辅助（PKS-PROFILE-MERGE-ACCURACY-001：字段级增量合并）----

PROTECTED_FACT_STATUSES = {"user_confirmed", "verified"}
_EMPTY_VALUES = (None, [], "", "unknown")


def _evidence_key(e: dict) -> tuple:
    """证据同一性：同源证据（kind/repository_id/path/locator/note）不因重复 B1 无限追加；
    observed_at 不参与同一性（同源不同日期保留首次观察，不重复）。"""
    return (e.get("kind"), e.get("repository_id"), e.get("path"),
            e.get("locator"), e.get("note"))


def _merge_evidence(dst: list, src) -> bool:
    """按证据同一性把 src 增量合并进 dst；返回是否发生新增。"""
    changed = False
    seen = {_evidence_key(e) for e in (dst or []) if isinstance(e, dict)}
    for e in (src or []):
        if not isinstance(e, dict):
            continue
        k = _evidence_key(e)
        if k not in seen:
            dst.append(dict(e))
            seen.add(k)
            changed = True
    return changed


def _meaningful_fact(f: dict) -> bool:
    return isinstance(f, dict) and f.get("value") not in _EMPTY_VALUES \
        and f.get("status") != "unknown"


def _merge_fact(path: str, old: dict, new: dict, skipped: list[str]) -> bool:
    """字段级 fact 合并（用户确认事实优先）：
    - user_confirmed / verified：保留既有事实；新观察值不同 → 报告冲突，不覆盖；
    - observed / inferred / pending：新值有效时按字段语义更新并合并证据；
    - unknown：有有效新证据时补充观察事实；
    - 新值无效（None/unknown/空）：静默保留旧值，不记录假冲突。"""
    if not _meaningful_fact(new):
        return False
    if old.get("status") in PROTECTED_FACT_STATUSES:
        if old.get("value") != new.get("value"):
            skipped.append(
                f"{path}（保留 {old.get('status')} 值；新值「{new.get('value')}」待确认）")
        return False
    changed = _merge_evidence(old.setdefault("evidence", []),
                              new.get("evidence") or [])
    if old.get("value") != new.get("value"):
        old["value"] = new.get("value")
        old["status"] = new.get("status") or old.get("status")
        changed = True
    return changed


def scan_repo_root(repo: Path) -> dict:
    """§6.3.1：仅列仓库根目录一层；不递归、不进入排除目录、凭据文件只记录存在。"""
    entries, build_hits, agent_hits, ci_files, sensitive = [], [], [], [], []
    readme = None
    if not repo.is_dir():
        return {"entries": [], "build": [], "readme": None, "agents": [], "ci": [], "sensitive": []}
    for entry in sorted(repo.iterdir()):
        name = entry.name
        entries.append(name + ("/" if entry.is_dir() else ""))
        if entry.is_dir() and name in EXCLUDED_DIRS:
            continue
        if entry.is_file() and is_secret_file(name):
            sensitive.append(f"{name}（存在，内容未读取）")
            continue
        if entry.is_file() and name in BUILD_FILES:
            build_hits.append(entry)
        elif entry.is_file() and name in README_FILES and readme is None:
            readme = entry
        elif entry.is_file() and name in AGENT_FILES:
            agent_hits.append(name)
        if entry.is_dir() and name == ".github":
            wf = entry / "workflows"
            if wf.is_dir():
                ci_files = [f for f in sorted(wf.iterdir())
                            if f.is_file() and f.suffix in (".yml", ".yaml")]
    return {"entries": entries, "build": build_hits, "readme": readme,
            "agents": agent_hits, "ci": ci_files, "sensitive": sensitive}


def redact_secrets(text: str) -> str:
    """把 ${{ secrets.* }} 等秘密引用替换为占位符；只保留命令结构。"""
    return re.sub(r"\$\{\{\s*secrets\.[A-Za-z0-9_]+\s*\}\}", "<secret-ref>", text)


def parse_build_file(repo: Path, path: Path, repo_id: str) -> dict:
    """解析 allowlist 内的构建/包文件；只提取声明；解析失败 → pending，不猜测。

    返回：languages[(name, status, note, manifest_rel)]、frameworks[(name, evidence)]、
          commands[(purpose, command, evidence)]、workspaces、versions、sensitive_refs。
    """
    out: dict = {"languages": [], "frameworks": [], "commands": [], "workspaces": [],
                 "versions": {}, "sensitive_refs": [], "evidence_kind": "build_configuration"}
    name = path.name
    rel = path.relative_to(repo).as_posix()

    def lang(lname, status="observed", note=""):
        out["languages"].append((lname, status, note, rel))

    def add_fw(fwname):
        kind = "package_configuration" if name in ("package.json", "composer.json", "Cargo.toml") \
               else "build_configuration"
        out["frameworks"].append((fwname, ev(kind, repo_id, rel)))

    def add_cmd(purpose, command, locator=""):
        kind = "package_configuration" if name == "package.json" else "build_configuration"
        out["commands"].append((purpose, command,
                                ev(kind, repo_id, rel, locator=locator)))

    if name == "gradle.properties":
        # 常含私服凭据：存在即记录，绝不读取内容（§6.3.2）
        out["sensitive_refs"].append(f"{rel}（存在，内容未读取）")
        return out

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        out["sensitive_refs"].append(f"{rel}（读取失败：{e.__class__.__name__}）")
        return out

    # 敏感配置引用：只记录"存在"，不复制值（§6.3.2）
    for m in re.finditer(r"(?i)(password|passwd|secret|token|keystore|signingkey)\s*[:=]", text):
        line_no = text[: m.start()].count("\n") + 1
        out["sensitive_refs"].append(f"{rel}:{line_no} 存在敏感配置引用 `{m.group(1)}`（值未记录）")

    if name == "package.json":
        try:
            data = json.loads(text)
        except Exception:
            lang("javascript", "pending", "package.json 解析失败")
            return out
        lang("javascript")
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        if deps.get("typescript") or "tsconfig.json" in {p.name for p in path.parent.iterdir() if p.is_file()}:
            lang("typescript")
        for dep in deps:
            hint = FRAMEWORK_HINTS.get(dep.lower())
            if hint:
                add_fw(hint)
        ws = data.get("workspaces")
        if ws:
            out["workspaces"] = ws if isinstance(ws, list) else ws.get("packages", [])
        scripts = data.get("scripts") or {}
        for purpose in ("build", "test", "lint", "dev"):
            if purpose in scripts:
                add_cmd(purpose, f"npm run {purpose}", locator=f"scripts.{purpose}")
    elif name == "pnpm-workspace.yaml":
        try:
            import yaml
            data = yaml.safe_load(text) or {}
            pkgs = data.get("packages") or []
            out["workspaces"] = pkgs if isinstance(pkgs, list) else []
        except Exception:
            pass
    elif name == "pom.xml":
        lang("java")
        if "spring-boot" in text:
            add_fw("spring boot")
        if "mybatis" in text:
            add_fw("mybatis")
        m = re.search(r"<maven\.compiler\.(?:release|source)>([^<]+)<", text) or \
            re.search(r"<java\.version>([^<]+)<", text)
        if m:
            out["versions"]["java"] = m.group(1).strip()
    elif name in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        lang("java")
        m = re.search(r"sourceCompatibility\s*=?\s*['\"]?([\d.]+)", text)
        if m:
            out["versions"]["java"] = m.group(1)
    elif name == "pyproject.toml":
        lang("python")
        try:
            data = tomllib.loads(text)
        except Exception:
            return out
        proj = data.get("project") or {}
        for dep in [str(d).lower() for d in (proj.get("dependencies") or [])]:
            for key, fwname in FRAMEWORK_HINTS.items():
                if dep.startswith(key):
                    add_fw(fwname)
        if proj.get("requires-python"):
            out["versions"]["python"] = str(proj["requires-python"])
    elif name.startswith("requirements"):
        lang("python")
        for line in text.splitlines():
            dep = line.strip().lower()
            for key, fwname in FRAMEWORK_HINTS.items():
                if dep.startswith(key):
                    add_fw(fwname)
    elif name == "go.mod":
        lang("go")
        m = re.search(r"^go\s+([\d.]+)", text, re.M)
        if m:
            out["versions"]["go"] = m.group(1)
    elif name == "Cargo.toml":
        lang("rust")
    elif name == "composer.json":
        lang("php")
    elif name == "Gemfile":
        lang("ruby")
    elif name == "Makefile":
        for m in re.finditer(r"^(test|lint|build)\s*:\s*(.+)$", text, re.M):
            add_cmd(m.group(1), f"make {m.group(1)}")
    return out


def read_readme_purpose(repo: Path, repo_id: str, readme: Path | None) -> tuple[str | None, list]:
    """B1-04：只取 README 前部用途段落；缺失/无明确用途 → None（保持 unknown）。"""
    if readme is None:
        return None, []
    try:
        lines = readme.read_text(encoding="utf-8", errors="replace").splitlines()[:80]
    except Exception:
        return None, []
    para, started = [], False
    for line in lines:
        s = line.strip()
        if not s:
            if started:
                break
            continue
        if s.startswith("#"):
            if started:
                break
            started = True
            continue
        if s.startswith(("!", "[", "<", "```")):
            continue
        started = True
        para.append(s)
        if len(para) >= 3:
            break
    value = " ".join(para)[:200] or None
    return value, [ev("documentation", repo_id, readme.relative_to(repo).as_posix())] if value else []


def collect_repo_profile(repo_id: str, repo: Path) -> dict:
    """对单个仓库执行 §6.3 有限检查，返回该仓库的声明与线索。"""
    scan = scan_repo_root(repo)
    data: dict = {
        "repo_id": repo_id,
        "entries": scan["entries"],
        "languages": [], "frameworks": [], "commands": [], "workspaces": [],
        "versions": {}, "sensitive_refs": list(scan["sensitive"]),
        "agents": scan["agents"], "ci_files": [str(f.relative_to(repo)) for f in scan["ci"]],
        "git_branch": None, "git_dirty": None, "manifests": [], "purpose": None,
        "purpose_evidence": [],
    }
    # B1-01.5：Git 只读状态
    data["git_branch"] = git_read(repo, "branch", "--show-current")
    data["git_dirty"] = bool(git_read(repo, "status", "--porcelain"))

    # 构建文件解析（allowlist 内，仅根一层）
    for f in scan["build"]:
        parsed = parse_build_file(repo, f, repo_id)
        data["languages"].extend(parsed["languages"])
        data["frameworks"].extend(parsed["frameworks"])
        data["commands"].extend(parsed["commands"])
        data["sensitive_refs"].extend(parsed["sensitive_refs"])
        for k, v in parsed["versions"].items():
            data["versions"].setdefault(k, v)
        if parsed["workspaces"]:
            data["workspaces"] = parsed["workspaces"]
        if f.name != "pnpm-workspace.yaml":
            data["manifests"].append(f.relative_to(repo).as_posix())

    # Monorepo：仅读取根配置明确声明的子项目清单（§6.3.1 边界）
    if data["workspaces"]:
        sub_manifests: list[Path] = []
        for w in map(str, data["workspaces"]):
            w = w.rstrip("/")
            if w.endswith("package.json"):
                cand = repo / w
                if cand.is_file():
                    sub_manifests.append(cand)
            elif any(c in w for c in "*?["):
                sub_manifests.extend(sorted(repo.glob(f"{w}/package.json")))
            else:
                sub_manifests.extend(sorted((repo / w).glob("package.json")))
        if len(sub_manifests) > MAX_WORKSPACE_SUBPROJECTS:
            data["sensitive_refs"].append(
                f"Monorepo 声明 {len(sub_manifests)} 个子项目，仅记录数量，未批量读取")
            sub_manifests = []
        for cand in sub_manifests:
            parsed = parse_build_file(repo, cand, repo_id)
            data["frameworks"].extend(parsed["frameworks"])
            data["languages"].extend(parsed["languages"])

    # CI 入口：只记录文件名与已声明命令（秘密引用脱敏）
    for wf in scan["ci"]:
        rel = wf.relative_to(repo).as_posix()
        try:
            text = redact_secrets(wf.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            data["sensitive_refs"].append(f"{rel}（读取失败）")
            continue
        for m in re.finditer(r"^\s*-?\s*run:\s*['\"]?([^'\"]+)['\"]?\s*$", text, re.M):
            cmd_txt = m.group(1).strip()
            purpose = ("test" if re.search(r"\b(test|pytest|unittest)\b", cmd_txt)
                       else "build" if "build" in cmd_txt else "other")
            data["commands"].append((purpose, cmd_txt[:120],
                                     ev("build_configuration", repo_id, rel, locator="run step")))

    # B1-04：README 用途
    data["purpose"], data["purpose_evidence"] = read_readme_purpose(repo, repo_id, scan["readme"])
    return data


def detect_capabilities(repo_data: list[dict]) -> dict:
    """B1-07：只依据构建证据记录 Capability；禁止写入 roles.available。

    database / api / worker 等只在有直接证据（驱动/ORM/路由入口）时记录，不凭包管理文件猜测。
    """
    caps: dict = {}

    def add(name, status, evidence, scope=None):
        c: dict = {"status": status, "evidence": evidence}
        if scope:
            c["scope"] = scope
        caps[name] = c

    for r in repo_data:
        rid = r["repo_id"]
        fw_names = {f[0] for f in r["frameworks"]}
        backend_markers = bool(
            fw_names & {"spring boot", "express", "flask", "django", "fastapi", "gin"}
        ) or any(m in ("pom.xml", "build.gradle", "build.gradle.kts", "go.mod") for m in r["manifests"])
        if backend_markers:
            add("backend", "observed",
                [ev("build_configuration", rid, m) for m in r["manifests"][:2]],
                {"repository_ids": [rid]})
        frontend_markers = fw_names & {"vue", "react", "next.js", "quasar"}
        if frontend_markers:
            fev = next(f[1] for f in r["frameworks"] if f[0] in frontend_markers)
            add("frontend", "observed", [fev], {"repository_ids": [rid]})
    return caps


def build_profile(args, config: dict, repo_data: list[dict]) -> tuple[dict, list[str]]:
    """按 project-profile.schema.json 构造最小 Profile（B1-08）。"""
    repos_out = []
    for r in repo_data:
        repos_out.append({
            "id": r["repo_id"], "kind": "source",
            "branch": r["git_branch"],
            "structure": "monorepo" if r["workspaces"] else (
                "single-project" if r["manifests"] else "unknown"),
            "responsibility": fact(None, "unknown", []),
            "lifecycle_status": REPO_STATUS_ACTIVE,
        })

    shape = "unknown"
    if len(repo_data) == 1:
        shape = "monorepo" if repo_data[0]["workspaces"] else "single-repo"
    elif len(repo_data) > 1:
        shape = "multi-repo"
    shape_evidence = [ev("build_configuration", r["repo_id"], m)
                      for r in repo_data for m in r["manifests"][:1]]
    shape_status = "observed" if shape_evidence or repo_data else "unknown"

    languages = []
    for r in repo_data:
        for lname, status, note, manifest_rel in r["languages"]:
            languages.append({
                "name": lname,
                "scope": {"repository_id": r["repo_id"]},
                "version": fact(None, status, [ev("build_configuration", r["repo_id"], manifest_rel,
                                                  note=note or None)]),
            })
    frameworks = []
    for r in repo_data:
        seen = set()
        for fwname, fw_ev in r["frameworks"]:
            if fwname in seen:
                continue
            seen.add(fwname)
            frameworks.append({"name": fwname, "scope": {"repository_id": r["repo_id"]}})

    commands = []
    for r in repo_data:
        for purpose, command, c_ev in r["commands"]:
            commands.append({
                "id": f"cmd-{r['repo_id']}-{len(commands) + 1:02d}",
                "purpose": purpose if purpose in ("build", "test", "lint", "dev",
                                                  "typecheck", "package") else "other",
                "repository_id": r["repo_id"], "command": command,
                "declaration_status": "declared", "evidence": [c_ev],
            })

    unknowns: list = []

    def add_unknown(field, question, impact, blocks=False):
        unknowns.append({"id": f"UNKNOWN-{len(unknowns) + 1:03d}", "field": field,
                         "question": question, "impact": impact,
                         "blocks_first_task": blocks, "status": "open"})

    if args.purpose:
        purpose_value, purpose_status, purpose_evidence = args.purpose, "user_confirmed", []
    else:
        purpose_value, purpose_status, purpose_evidence = None, "unknown", []
        for r in repo_data:
            if r.get("purpose"):
                purpose_value, purpose_status, purpose_evidence = \
                    r["purpose"], "inferred", r["purpose_evidence"]
                break
    if purpose_value is None:
        add_unknown("project.purpose", "这个项目主要解决什么问题/属于哪个产品？",
                    "影响任务路由时对项目边界的理解；不阻断第一个任务")

    default_id = re.sub(r"[^a-z0-9]+", "-", (config.get("pks", {}).get("instance_name") or "project").lower()).strip("-") or "project"
    profile: dict = {
        "schema_version": 1,
        "meta": {"created_at": today(), "updated_at": today(),
                 "initialized_by": "pks-b1-profile-script"},
        "project": {
            "id": args.project_id or default_id,
            "name": fact(args.project_name, "user_confirmed" if args.project_name else "unknown", []),
            "purpose": fact(purpose_value, purpose_status, purpose_evidence),
            "shape": fact(shape, shape_status, shape_evidence),
            "lifecycle": fact(args.lifecycle, "user_confirmed" if args.lifecycle else "unknown", []),
        },
        "topology": {"repositories": repos_out},
        "technology": {"languages": languages, "frameworks": frameworks},
        "capabilities": detect_capabilities(repo_data),
        "commands": commands,
        "constraints": [],
        "unknowns": unknowns,
    }
    # B1-06：约束只记录用户明确给出的，不自动推断
    for spec in args.constraint or []:
        cid, _, rest = spec.partition("=")
        category, _, statement = rest.partition("=")
        profile["constraints"].append({
            "id": cid, "category": category, "statement": statement,
            "status": "user_confirmed", "scope": "project", "evidence": [],
        })
    errs = validate_against(profile, "project-profile.schema.json")
    return profile, errs


def merge_profile(existing: dict, fresh: dict,
                  allow_shape_update: bool = True) -> tuple[dict, list[str]]:
    """B1-08.6/7：Profile 已存在时按字段语义增量合并（PKS-PROFILE-MERGE-ACCURACY-001）。

    字段级规则（不做统一 extend 或全量覆盖）：
    - 保护优先级：user_confirmed / verified 事实不覆盖；新观察值不同只报告冲突；
    - topology.repositories：按稳定 repository_id 增量补充，不重复、不删除
      （仓库移除必须走正式 Reconfigure 移除操作；仓库暂不可解析 ≠ 已删除）；
    - project.shape：由仓库拓扑观察得到——user_confirmed 不覆盖（冲突报告）；
      observed/unknown 按当前有效拓扑更新；allow_shape_update=False 时跳过
      （避免把暂时不可解析的仓库误判为已删除）；
    - technology.languages / frameworks：按 name + scope.repository_id 增量去重；
    - commands：按命令定义来源身份 (repository_id, purpose, evidence.path,
      evidence.locator) 合并——同源命令变化更新原记录（保留 id，不残留旧 declared
      重复记录）；本次可靠扫描结果可收敛同源历史 declared 重复记录为唯一有效定义
      （扫描歧义/缺身份信息时不清理并报告）；同用途不同来源并存；缺来源的历史记录
      保守保留并报告；user_confirmed 命令不被扫描覆盖（冲突时整身份保守保留）；
    - capabilities：按能力名增量补充，Evidence / Scope 去重合并；
    - evidence：按 (kind, repository_id, path, locator, note) 同一性去重，
      同源不同日期保留首次观察，不因重复 Reconfigure 无限追加；
    - unknowns：只新增未覆盖的 field，不自动 resolve、不删除、不凭文件名推断；
    - 幂等：Profile 内容无实际变化时不更新 meta.updated_at。

    返回 (合并后的 Profile, 冲突与说明列表)。
    """
    skipped: list[str] = []
    changed = False

    # ---- project.*（id/name/purpose/lifecycle/shape）----
    proj_old = existing.setdefault("project", {})
    proj_new = fresh.get("project") or {}
    for key in ("name", "purpose", "lifecycle"):
        new_fact = proj_new.get(key)
        if isinstance(new_fact, dict) and isinstance(proj_old.get(key), dict):
            if _merge_fact(f"project.{key}", proj_old[key], new_fact, skipped):
                changed = True
    if proj_new.get("id") and proj_old.get("id") and proj_new["id"] != proj_old["id"]:
        skipped.append(f"project.id（保留 {proj_old['id']}；稳定标识不自动改写）")
    shape_old = proj_old.setdefault(
        "shape", {"value": None, "status": "unknown", "evidence": []})
    shape_new = proj_new.get("shape") or {}
    shape_val = shape_new.get("value")
    if not allow_shape_update:
        if shape_val not in _EMPTY_VALUES and shape_val != shape_old.get("value") \
                and shape_old.get("status") != "user_confirmed":
            skipped.append(
                f"project.shape（有仓库暂不可解析，跳过形状更新：{shape_val}）")
    elif shape_old.get("status") == "user_confirmed":
        if shape_val not in _EMPTY_VALUES and shape_val != shape_old.get("value"):
            skipped.append(
                f"project.shape（保留 user_confirmed 值；新观察值「{shape_val}」待确认）")
    elif shape_val not in _EMPTY_VALUES:
        if _merge_evidence(shape_old.setdefault("evidence", []),
                           shape_new.get("evidence") or []):
            changed = True
        if shape_old.get("value") != shape_val:
            shape_old["value"] = shape_val
            shape_old["status"] = shape_new.get("status") or "observed"
            changed = True

    # ---- topology.repositories：按 id 增量补充；不推断删除 ----
    repos_old = existing.setdefault("topology", {}).setdefault("repositories", [])
    fresh_by_id: dict = {}
    added = 0
    for r in ((fresh.get("topology") or {}).get("repositories") or []):
        if not isinstance(r, dict) or not r.get("id"):
            continue
        fresh_by_id[r["id"]] = r
        if not any(isinstance(x, dict) and x.get("id") == r["id"] for x in repos_old):
            repos_old.append(r)
            added += 1
    if added:
        skipped.append(f"topology.repositories 新增 {added} 个仓库条目")
        changed = True
    for r in repos_old:
        if not isinstance(r, dict):
            continue
        fr = fresh_by_id.get(r.get("id"))
        old_status = r.get("lifecycle_status") or REPO_STATUS_ACTIVE
        if old_status == REPO_STATUS_RETIRED:
            # Retired Repository 不参与正常扫描，也不因再次 B1 自动恢复 Active
            if fr is not None:
                skipped.append(
                    f"topology.repositories.{r.get('id')}（retired 保持，不自动恢复）")
            continue
        if fr is None:
            continue  # 本次未扫描到（暂不可解析等）→ 保留原条目与 Pending 状态，不推断删除
        # 实际检出分支是观测值：按当前 Git 检出状态更新（不锁定分支，不伪造）
        if fr.get("branch") and r.get("branch") != fr.get("branch"):
            r["branch"] = fr["branch"]
            changed = True
        if r.get("structure") in (None, "unknown") \
                and fr.get("structure") not in (None, "unknown"):
            r["structure"] = fr["structure"]
            changed = True
        # 只有显式 Move / Restore 触发的 Pending，在本次成功扫描后才恢复 Active
        if old_status == REPO_STATUS_PENDING:
            r["lifecycle_status"] = REPO_STATUS_ACTIVE
            changed = True
            skipped.append(
                f"topology.repositories.{r.get('id')} 生命周期 "
                "pending_revalidation → active（B1 核验通过）")

    # ---- technology.languages / frameworks：name + scope.repository_id 去重 ----
    tech_old = existing.setdefault("technology", {})
    tech_new = fresh.get("technology") or {}

    def tech_key(e: dict):
        return (e.get("name"), (e.get("scope") or {}).get("repository_id"))

    for key in ("languages", "frameworks"):
        old_list = tech_old.setdefault(key, [])
        by_key = {tech_key(e): e for e in old_list if isinstance(e, dict)}
        for e in (tech_new.get(key) or []):
            if not isinstance(e, dict) or not e.get("name"):
                continue
            k = tech_key(e)
            hit = by_key.get(k)
            if hit is None:
                old_list.append(e)
                by_key[k] = e
                changed = True
                continue
            # 同名同仓库已存在：语言版本证据/取值可增量补充；
            # 新条目未携带 version（如框架）时不为既有条目凭空补 version 键
            ver_new = e.get("version") or {}
            if not ver_new:
                continue
            ver_old = hit.setdefault(
                "version", {"value": None, "status": "unknown", "evidence": []})
            if _merge_evidence(ver_old.setdefault("evidence", []),
                               ver_new.get("evidence") or []):
                changed = True
            if ver_old.get("value") in _EMPTY_VALUES \
                    and ver_new.get("value") not in _EMPTY_VALUES:
                ver_old["value"] = ver_new.get("value")
                ver_old["status"] = ver_new.get("status") or ver_old.get("status")
                changed = True

    # ---- commands：按命令定义来源身份增量合并（PKS-PROFILE-COMMAND-MERGE-001）----
    # 实测结构：命令状态字段为 declaration_status（declared/user_confirmed）；Evidence
    # 为列表，来源 = evidence[0].path（相对仓库根，B1 生成时必填）+ evidence[0].locator
    # （文件内定义位置，可选：package.json=scripts.<purpose>；CI workflow 为跨文件同值的
    # "run step"；Makefile 无 locator）。因此身份采用 (repository_id, purpose, path,
    # locator)：比仅用 (repo, purpose, locator) 收紧 path 维度，避免不同 CI 文件因
    # locator 同值被误判为同一定义；Makefile 等整文件来源以 path 稳定识别。
    # path 缺失的历史记录属于"缺少可靠来源"→ 保守处理（规则 D），不推断、不误删。
    cmds_old = existing.setdefault("commands", [])

    def cmd_source_key(c: dict):
        evs = c.get("evidence") or []
        if not (isinstance(evs, list) and evs and isinstance(evs[0], dict)):
            return None
        e0 = evs[0]
        if not e0.get("path"):
            return None
        return (c.get("repository_id"), c.get("purpose"),
                e0.get("path"), e0.get("locator"))

    by_source: dict = {}
    legacy_no_source: list[dict] = []
    by_text: dict = {}
    used_ids = set()
    id_counts: dict = {}
    for c in cmds_old:
        if not isinstance(c, dict):
            continue
        used_ids.add(c.get("id"))
        m = re.match(r"cmd-(.+)-(\d{2,})$", str(c.get("id") or ""))
        if m:
            rid, n = m.group(1), int(m.group(2))
            id_counts[rid] = max(id_counts.get(rid, 0), n)
        sk = cmd_source_key(c)
        if sk is None:
            legacy_no_source.append(c)
        else:
            by_source.setdefault(sk, []).append(c)
        by_text.setdefault((c.get("repository_id"), c.get("purpose"),
                            c.get("command")), c)

    def _remove_cmd(rec: dict) -> None:
        cmds_old.remove(rec)
        used_ids.discard(rec.get("id"))
        for tk in [k for k, v in by_text.items() if v is rec]:
            by_text.pop(tk, None)

    def _append_cmd(c: dict, evidence: list | None = None) -> dict:
        rid = c.get("repository_id")
        n = id_counts.get(rid, 0) + 1
        while f"cmd-{rid}-{n:02d}" in used_ids:
            n += 1
        id_counts[rid] = n
        cid = f"cmd-{rid}-{n:02d}"
        used_ids.add(cid)
        rec = {**c, "id": cid}
        if evidence is not None:
            rec["evidence"] = [dict(e) for e in evidence if isinstance(e, dict)]
        cmds_old.append(rec)
        return rec

    # 本次扫描结果按来源身份分组（仅本次扫描 = reliable evidence，不用历史反向充当）
    scanned_repo_ids = set(fresh_by_id.keys())
    fresh_groups: dict = {}
    for c in (fresh.get("commands") or []):
        if not isinstance(c, dict) or not c.get("command"):
            continue
        sk = cmd_source_key(c)
        if sk is None:
            # 规则 D：新记录缺少可靠来源 → 仅当命令文本完全一致时幂等合并证据；
            # 否则跳过并报告（不凭命令字符串推断同一命令、不误删、不模糊合并）
            hit = by_text.get((c.get("repository_id"), c.get("purpose"),
                               c.get("command")))
            if hit is not None:
                if _merge_evidence(hit.setdefault("evidence", []),
                                   c.get("evidence") or []):
                    changed = True
                continue
            skipped.append(
                f"commands.{c.get('repository_id')}.{c.get('purpose')}"
                "（新记录缺少可靠来源信息，已跳过，需人工确认）")
            continue
        fresh_groups.setdefault(sk, []).append(c)

    def _identity_desc(sk) -> str:
        locator = sk[3] if sk[3] not in (None, "") else "—"
        return (f"commands.{sk[0]}.{sk[1]}（来源 {sk[2]} / "
                f"locator={locator}）")

    conflict_keys: set = set()
    for sk, candidates in fresh_groups.items():
        # 同一身份本次扫描产生多条内容冲突结果 → 不随意选择、不清理原记录，报告冲突
        by_cmd: dict = {}
        for c in candidates:
            by_cmd.setdefault(c.get("command"), c)
        conflict_cmds = sorted(str(x) for x in by_cmd)
        if len(conflict_cmds) > 1:
            conflict_keys.add(sk)
            skipped.append(
                f"{_identity_desc(sk)}：本次扫描对同一身份产生冲突定义 "
                f"{conflict_cmds}；已跳过该身份的合并与清理，保留原记录待人工确认")
            continue
        fresh_cmd = next(iter(by_cmd))
        fresh_c = by_cmd[fresh_cmd]
        fresh_evidence: list = []
        for c in candidates:
            _merge_evidence(fresh_evidence, c.get("evidence") or [])

        old_list = by_source.get(sk, [])
        confirmed = [r for r in old_list
                     if r.get("declaration_status") == "user_confirmed"]
        declared = [r for r in old_list
                    if r.get("declaration_status") == "declared"]
        unknown_status = [r for r in old_list
                          if r not in confirmed and r not in declared]

        if confirmed:
            # 人工确认数据保护：绝不覆盖/删除；确认值不一致或存在无法安全判定的记录
            # （未知声明状态/多条冲突 user_confirmed）→ 整身份保守保留并报告
            confirmed_cmds = {r.get("command") for r in confirmed}
            if unknown_status or len(confirmed_cmds) != 1 \
                    or fresh_cmd not in confirmed_cmds:
                skipped.append(
                    f"{_identity_desc(sk)}：保留 user_confirmed 命令 "
                    f"{sorted(str(x) for x in confirmed_cmds)}；"
                    f"本次扫描命令「{fresh_cmd}」与之冲突或无法安全判定，"
                    "已保留原记录待人工确认（不覆盖人工确认、不清理 declared）")
                continue
            # 人工确认记录与本次扫描一致 → 视为已有有效定义，不新增 declared；
            # 仅在可证明不影响人工确认语义时清理同身份冗余 declared 记录
            removed = 0
            for r in declared:
                _remove_cmd(r)
                removed += 1
            if removed:
                changed = True
                skipped.append(
                    f"{_identity_desc(sk)}：保留 user_confirmed 有效定义，"
                    f"清理 {removed} 条同源冗余 declared 记录")
            continue

        if old_list and unknown_status:
            # 存在无法判定声明状态的历史记录 → 保守不清理
            skipped.append(
                f"{_identity_desc(sk)}：存在无法判定 declaration_status 的历史记录，"
                "已保留原记录待人工确认（不执行自动收敛）")
            continue

        if not old_list:
            # 规则 B：同一仓库同一用途、来源不同 → 不同定义并存，不因 purpose 相同合并
            rec = _append_cmd(fresh_c, fresh_evidence)
            by_source[sk] = [rec]
            by_text[(sk[0], sk[1], rec.get("command"))] = rec
            changed = True
            continue

        # 历史 declared 记录（同源 1..N 条）以本次可靠扫描结果收敛为唯一有效定义
        keeper = old_list[0]        # 保留首条历史记录的稳定 id 与兼容属性
        if len(old_list) > 1:
            for other in old_list[1:]:
                _remove_cmd(other)
            changed = True
            skipped.append(
                f"{_identity_desc(sk)}：收敛 {len(old_list)} 条同源历史 declared "
                f"重复记录为 1 条当前有效定义（保留 id={keeper.get('id')}）")
        if keeper.get("command") != fresh_cmd:
            keeper["command"] = fresh_cmd
            changed = True
        if _merge_evidence(keeper.setdefault("evidence", []), fresh_evidence):
            changed = True
        by_source[sk] = [keeper]
        by_text[(sk[0], sk[1], keeper.get("command"))] = keeper

    # 陈旧 Commands 标记（C 边界）：本次实际扫描的仓库中，已声明且有可靠来源的命令
    # 若未在本次扫描结果中再次观察到，保留历史记录但标记 stale，不作为当前可执行命令。
    for c in cmds_old:
        if not isinstance(c, dict):
            continue
        rid = c.get("repository_id")
        if rid not in scanned_repo_ids:
            continue
        if c.get("declaration_status") == "user_confirmed":
            continue  # 人工确认事实不被自动降级
        sk = cmd_source_key(c)
        if sk is None:
            continue  # 缺可靠来源的历史记录保守保留，已由规则 D 报告
        matched = sk in fresh_groups and sk not in conflict_keys
        if matched:
            if c.get("revalidation_status") == "stale":
                c.pop("revalidation_status", None)
                changed = True
        else:
            if c.get("revalidation_status") != "stale":
                c["revalidation_status"] = "stale"
                changed = True
                skipped.append(
                    f"{_identity_desc(sk)}：本次 B1 核验未再观察到，"
                    "保留历史记录并标记 stale（不作为当前可执行命令）")

    # 规则 D 报告：缺少可靠来源的历史记录无法自动判定命令变化，保留待人工确认
    for lg in legacy_no_source:
        skipped.append(
            f"commands.{lg.get('repository_id')}.{lg.get('purpose')}"
            "（历史记录缺少可靠来源，无法自动判定命令变化，已保留待人工确认）")

    # ---- capabilities：按能力名增量补充；Evidence / Scope 去重合并 ----
    caps_old = existing.setdefault("capabilities", {})
    for name, cap in (fresh.get("capabilities") or {}).items():
        if not isinstance(cap, dict):
            continue
        oc = caps_old.get(name)
        if not isinstance(oc, dict):
            caps_old[name] = cap
            changed = True
            continue
        if _merge_evidence(oc.setdefault("evidence", []), cap.get("evidence") or []):
            changed = True
        ids_old = oc.setdefault("scope", {}).setdefault("repository_ids", [])
        for rid in ((cap.get("scope") or {}).get("repository_ids") or []):
            if rid not in ids_old:
                ids_old.append(rid)
                changed = True
        if oc.get("status") in (None, "unknown", "pending") \
                and cap.get("status") not in (None, "unknown", "pending"):
            oc["status"] = cap["status"]
            changed = True

    # 陈旧 Capability Scope 标记（C 边界）：本次扫描的仓库中，曾由该仓库证据支撑的
    # 能力若未在本次扫描中再次观察到，仅将该 Repository 标记 stale；历史 Scope 与
    # 共享能力的其他 Active Scope 保留。user_confirmed / verified 不自动降级。
    fresh_cap_repos: dict = {}
    for name, cap in (fresh.get("capabilities") or {}).items():
        if isinstance(cap, dict):
            fresh_cap_repos[name] = set(
                ((cap.get("scope") or {}).get("repository_ids") or []))
    for name, oc in caps_old.items():
        if not isinstance(oc, dict):
            continue
        if oc.get("status") in ("user_confirmed", "verified"):
            continue
        scope_ids = ((oc.get("scope") or {}).get("repository_ids") or [])
        stale_ids = list(oc.get("stale_repository_ids") or [])
        stale_changed = False
        for rid in sorted(scanned_repo_ids & set(scope_ids)):
            observed = rid in fresh_cap_repos.get(name, set())
            has_repo_evidence = any(
                isinstance(e, dict) and e.get("repository_id") == rid
                for e in (oc.get("evidence") or []))
            if observed:
                if rid in stale_ids:
                    stale_ids.remove(rid)
                    stale_changed = True
            elif has_repo_evidence and rid not in stale_ids:
                stale_ids.append(rid)
                stale_changed = True
                skipped.append(
                    f"capabilities.{name}（Repository {rid} 本次 B1 核验未再观察到，"
                    "保留历史 Scope 并标记 stale）")
        if stale_changed:
            if stale_ids:
                oc["stale_repository_ids"] = stale_ids
            else:
                oc.pop("stale_repository_ids", None)
            changed = True

    # ---- constraints：仅补充新 id；user_confirmed 语句不覆盖 ----
    cons_old = existing.setdefault("constraints", [])
    cons_by_id = {c.get("id"): c for c in cons_old if isinstance(c, dict)}
    for c in (fresh.get("constraints") or []):
        if not isinstance(c, dict) or not c.get("id"):
            continue
        oc = cons_by_id.get(c["id"])
        if oc is not None:
            if oc.get("status") == "user_confirmed" \
                    and oc.get("statement") != c.get("statement"):
                skipped.append(f"constraints.{c['id']}（保留 user_confirmed 语句）")
            continue
        cons_old.append(c)
        cons_by_id[c["id"]] = c
        changed = True

    # ---- unknowns：只新增未覆盖 field；不自动 resolve、不删除、不推断 ----
    unk_old = existing.setdefault("unknowns", [])
    existing_fields = {u.get("field") for u in unk_old if isinstance(u, dict)}
    used_uids = {u.get("id") for u in unk_old if isinstance(u, dict)}
    next_n = 1 + max([int(m.group(1)) for u in unk_old if isinstance(u, dict)
                      and (m := re.match(r"UNKNOWN-(\d+)", str(u.get("id"))))] or [0])
    for u in (fresh.get("unknowns") or []):
        if not isinstance(u, dict) or not u.get("field") or u["field"] in existing_fields:
            continue
        uid = f"UNKNOWN-{next_n:03d}"
        while uid in used_uids:
            next_n += 1
            uid = f"UNKNOWN-{next_n:03d}"
        used_uids.add(uid)
        unk_old.append({**u, "id": uid})
        existing_fields.add(u["field"])
        next_n += 1
        changed = True

    # ---- meta：内容无实际变化时不更新 updated_at（幂等）----
    if changed:
        existing.setdefault("meta", {})["updated_at"] = today()
    return existing, skipped


def run(args: argparse.Namespace) -> int:
    instance = Path(args.instance).resolve()
    config_path = instance / ".pks" / "config.yaml"
    state_path = instance / ".pks" / "bootstrap-state.yaml"

    # 前置：config 必须存在且合法
    if not config_path.exists():
        _zh("blocked", "未找到 .pks/config.yaml；请先完成 B0（b0_install.py）")
        return EXIT_BLOCKED
    config = load_yaml(config_path)
    errs = validate_against(config, "config.schema.json")
    if errs:
        _zh("blocked", "config.yaml 未通过 Schema 校验", "; ".join(errs[:3]))
        return EXIT_BLOCKED

    state = load_yaml(state_path) if state_path.exists() else None
    b0_status = state["bootstrap"]["stages"]["B0"]["status"] if state else "not_started"
    if b0_status != "completed":
        _zh("paused", f"B0 尚未完成（当前 {b0_status}）",
            "B1 依赖 B0 的仓库关联与 Git 边界")
        if state:
            state["bootstrap"]["stages"]["B1"] = new_stage("blocked", blocked_reason="B0 未完成")
            state["bootstrap"]["overall_status"] = derive_overall_status(state["bootstrap"]["stages"])
            state["bootstrap"]["last_updated_at"] = today()
            dump_yaml(state, state_path)
        return EXIT_PAUSED

    print_zh("== PKS 初始化阶段：B1 最小项目画像 ==")

    # B1-01：验证仓库路径（不猜测缺失路径；统一 resolver 支持 workspace/instance 基准）
    # Retired Repository 不参与正常 B1 扫描；Pending 仓库参与扫描核验。
    repo_paths: dict[str, Path] = {}
    configured_ids: list[str] = []
    for rid, entry in config["repositories"].items():
        if repo_entry_status(entry) == REPO_STATUS_RETIRED:
            _zh("info", f"跳过 Retired Repository：{rid}", "不参与 B1 扫描")
            continue
        configured_ids.append(rid)
        try:
            p = resolve_repo_path(instance, rid, entry, config)
        except PathResolveError as e:
            _zh("paused", f"仓库路径不可解析：{rid}={entry['path']}", str(e))
            continue
        if p.is_dir() and not is_within(p, instance):
            repo_paths[rid] = p
        else:
            _zh("paused", f"仓库路径不可解析：{rid}={entry['path']}", "不猜测实际目录")
    if not repo_paths and not args.empty_project:
        state["bootstrap"]["stages"]["B1"] = new_stage(
            "paused", breakpoint="全部仓库路径不可解析；确认路径后恢复")
        state["bootstrap"]["overall_status"] = derive_overall_status(state["bootstrap"]["stages"])
        state["bootstrap"]["last_updated_at"] = today()
        dump_yaml(state, state_path)
        return EXIT_PAUSED

    # B1-02/03/05：有限只读发现
    repo_data = [collect_repo_profile(rid, p) for rid, p in sorted(repo_paths.items())]
    _zh("done", f"已完成仓库有限只读发现（{len(repo_data)} 个仓库）")
    for r in repo_data:
        clean_state = "工作区干净" if not r["git_dirty"] else "工作区不干净（仅记录，不改动）"
        _zh("done", f"仓库 {r['repo_id']}：根目录一层发现 {len(r['entries'])} 项",
            f"构建/包文件 {r['manifests'] or '无'}；代码分支 {r['git_branch']}；{clean_state}")
        if r["sensitive_refs"]:
            _zh("warning", "敏感线索（仅记录存在，值未读取）",
                str(r["sensitive_refs"]))

    profile, errs = build_profile(args, config, repo_data)
    if errs:
        _zh("failed", "生成的 Profile 未通过 Schema 校验", "; ".join(errs[:3]))
        return EXIT_ERROR

    # B1-08：写入（存在则合并；独占创建）
    profile_path = instance / "project" / "PROFILE.yaml"
    profile_path.parent.mkdir(parents=True, exist_ok=True)

    def _pending_restorable(profile_obj: dict) -> list[str]:
        """本次实际成功扫描、且 Profile 未标记 Retired 的 Pending 仓库才可恢复 Active。"""
        pmap = profile_repo_map(profile_obj)
        out_ids: list[str] = []
        for rid in sorted(repo_paths):
            entry = (config.get("repositories") or {}).get(rid)
            if not isinstance(entry, dict) \
                    or repo_entry_status(entry) != REPO_STATUS_PENDING:
                continue
            repo = pmap.get(rid)
            if repo is not None and profile_repo_status(repo) == REPO_STATUS_RETIRED:
                continue
            out_ids.append(rid)
        return out_ids

    restored_pending: list[str] = []
    if profile_path.exists():
        existing = load_yaml(profile_path)
        # 形状只在全部配置仓库均可解析时更新：暂不可解析 ≠ 已删除，
        # 避免把 multi-repo 误降级为 single-repo（PKS-PROFILE-MERGE-ACCURACY-001 §5.2）
        scan_complete = len(repo_paths) == len(configured_ids)
        final, skipped = merge_profile(existing, profile,
                                       allow_shape_update=scan_complete)
        final_errs = validate_against(final, "project-profile.schema.json")
        if final_errs:
            _zh("failed", "Profile Schema 校验（未写入）", "; ".join(final_errs[:3]))
            return EXIT_ERROR
        restored_pending = _pending_restorable(final)
        changes: list[tuple[Path, dict]] = [(profile_path, final)]
        if restored_pending:
            for rid in restored_pending:
                config["repositories"][rid]["status"] = REPO_STATUS_ACTIVE
            cfg_errs = validate_against(config, "config.schema.json")
            if cfg_errs:
                _zh("failed", "更新后的 config.yaml 未通过 Schema 校验（未写入）",
                    "; ".join(cfg_errs[:3]))
                return EXIT_ERROR
            changes.append((config_path, config))
        try:
            write_yaml_transactional(changes)
        except Exception as e:  # noqa: BLE001
            _zh("failed", "Profile / Config 写入失败（已回滚）",
                f"{e.__class__.__name__}: {e}")
            return EXIT_ERROR
        if skipped:
            detail = "；".join(skipped[:3])
            if len(skipped) > 3:
                detail += f"（共 {len(skipped)} 项说明）"
            _zh("done", "已合并项目画像 PROFILE.yaml", detail)
        else:
            _zh("done", "已合并项目画像 PROFILE.yaml", "增量合并完成，无冲突")
    else:
        if exclusive_write_yaml(profile, profile_path):
            final = profile
        else:  # 并发创建
            final, skipped = merge_profile(load_yaml(profile_path), profile)
            final_errs = validate_against(final, "project-profile.schema.json")
            if final_errs:
                _zh("failed", "Profile Schema 校验（未写入）", "; ".join(final_errs[:3]))
                return EXIT_ERROR
            dump_yaml(final, profile_path)
        final_errs = validate_against(final, "project-profile.schema.json")
        if final_errs:
            _zh("failed", "Profile Schema 校验", "; ".join(final_errs[:3]))
            return EXIT_ERROR
        restored_pending = _pending_restorable(final)
        if restored_pending:
            for rid in restored_pending:
                config["repositories"][rid]["status"] = REPO_STATUS_ACTIVE
            cfg_errs = validate_against(config, "config.schema.json")
            if cfg_errs:
                _zh("failed", "更新后的 config.yaml 未通过 Schema 校验（未写入）",
                    "; ".join(cfg_errs[:3]))
                return EXIT_ERROR
            try:
                write_yaml_transactional([(config_path, config)])
            except Exception as e:  # noqa: BLE001
                _zh("failed", "Config 写入失败（已回滚）",
                    f"{e.__class__.__name__}: {e}")
                return EXIT_ERROR
        _zh("done", "已生成项目画像 PROFILE.yaml", str(profile_path))

    if restored_pending:
        _zh("done", "Repository 生命周期更新",
            f"{', '.join(restored_pending)} → active（B1 核验通过）")
    _zh("passed", "Profile Schema 校验", "project-profile.schema.json")

    # B1-10：完成状态（overall 由阶段状态派生）
    state["bootstrap"]["stages"]["B1"] = new_stage("completed", started_at=today(),
                                                   output_paths=["project/PROFILE.yaml"])
    state["bootstrap"]["overall_status"] = derive_overall_status(state["bootstrap"]["stages"])
    state["bootstrap"]["current_stage"] = None
    state["bootstrap"]["last_updated_at"] = today()
    dump_yaml(state, state_path)

    # B1-09：简短摘要（中文标签，字段值来自实际 Profile）
    shape_map = {"single-repo": "单仓库", "multi-repo": "多仓库",
                 "monorepo": "Monorepo", "unknown": "未知"}
    shape_raw = final['project']['shape']['value']
    shape_zh = shape_map.get(str(shape_raw), str(shape_raw))
    lang_map = {"java": "Java", "javascript": "JavaScript", "typescript": "TypeScript",
                "python": "Python", "go": "Go", "rust": "Rust", "php": "PHP",
                "ruby": "Ruby"}
    cap_map = {"backend": "后端开发", "frontend": "前端开发",
               "database": "数据库", "api": "API", "worker": "后台任务"}

    print_zh("")
    print_zh("== PKS 初始化阶段摘要：B1 最小项目画像 ==")
    print_zh(f"项目形态：{shape_zh}（{shape_raw}）")
    print_zh(f"项目用途：{final['project']['purpose']['value'] or '待确认'}")
    langs = sorted({l['name'] for l in final["technology"]["languages"]})
    fws = sorted({f['name'] for f in final["technology"]["frameworks"]})
    print_zh("主要语言：" + ("、".join(lang_map.get(x, x) for x in langs) if langs else "尚未识别"))
    print_zh("主要框架：" + ("、".join(fws) if fws else "尚未识别"))
    current_cmds = available_profile_commands(final, config)
    print_zh(f"已声明命令：{len(final['commands'])} 条"
             f"（当前可用 {len(current_cmds)} 条；B1 未执行任何构建/测试）")
    caps_available = available_profile_capabilities(final, config)
    caps = sorted(caps_available.keys())
    print_zh("项目能力：" + ("、".join(cap_map.get(x, x) for x in caps)
                              if caps else "尚未识别"))
    print_zh(f"未知信息：{len(final.get('unknowns') or [])} 项（见 PROFILE.yaml unknowns）")
    print_zh(f"阶段状态：B1=completed；overall_status={state['bootstrap']['overall_status']}")
    print_zh("说明：本流程未进行全量扫描、未运行测试、未安装依赖；现在可以开始第一个真实任务。")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS B1 Minimal Project Profile（只读有限发现）")
    ap.add_argument("--instance", required=True, help="Project PKS Instance 根目录")
    ap.add_argument("--project-id", help="project.id（slug；默认取实例名）")
    ap.add_argument("--project-name", help="用户确认的项目名称")
    ap.add_argument("--purpose", help="用户确认的项目用途（未提供时尝试 README/标记 unknown）")
    ap.add_argument("--lifecycle", choices=["brownfield", "greenfield"])
    ap.add_argument("--constraint", action="append", default=[], metavar="id=category=statement",
                    help="用户明确的约束（可多次）")
    ap.add_argument("--empty-project", action="store_true",
                    help="用户明确选择先建立空项目 Profile")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception as e:  # noqa: BLE001
        _zh("failed", str(e))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
