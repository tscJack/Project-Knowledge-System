# -*- coding: utf-8 -*-
"""B1：Minimal Project Profile（最小项目档案）。

实现 Bootstrap 设计 v0.4 §6（B1-01 ~ B1-10）与 §6.3 允许/禁止检查范围：
  只读、有限、可追溯；仅根目录一层、README、构建/包配置 allowlist、CI 入口、
  显式声明的 Monorepo 子项目清单；不递归源码树；不读取凭据文件内容；
  不运行 Build/Test；命令只记录声明（declared / user_confirmed）。

用法：
  python scripts/b1_profile.py --instance <实例根> \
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, EXIT_OK, EXIT_PAUSED,
    derive_overall_status, dump_yaml, exclusive_write_yaml, is_secret_file,
    is_within, load_yaml, new_stage, print_zh, today, validate_against,
)
from pks_paths import PathResolveError, resolve_repo_path  # noqa: E402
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


def merge_profile(existing: dict, fresh: dict) -> tuple[dict, list[str]]:
    """B1-08.6/7：Profile 已存在时只填充缺失字段，保留既有用户内容，冲突保留旧值。"""
    skipped: list[str] = []

    def fill(dst: dict, src: dict, path: str = ""):
        for k, v in src.items():
            if k not in dst:
                dst[k] = v
            elif isinstance(dst[k], dict) and isinstance(v, dict):
                fill(dst[k], v, f"{path}{k}.")
            elif dst[k] in (None, [], "", "unknown"):
                if v not in (None, [], "", "unknown"):
                    dst[k] = v
            elif dst[k] != v:
                skipped.append(f"{path}{k}（保留旧值，新值待确认）")

    fill(existing, fresh)
    # B09 增量增强：topology.repositories 按 id 增量补充（--reconfigure 新增仓库）。
    # 只追加缺失 id，不修改 / 删除既有条目；重复执行幂等。
    try:
        existing_repos = existing.setdefault("topology", {}).setdefault(
            "repositories", [])
        existing_ids = {r.get("id") for r in existing_repos if isinstance(r, dict)}
        added = [r for r in ((fresh.get("topology") or {}).get("repositories") or [])
                 if isinstance(r, dict) and r.get("id")
                 and r.get("id") not in existing_ids]
        if added:
            existing_repos.extend(added)
            skipped.append(f"topology.repositories 新增 {len(added)} 个仓库条目")
        # 实际检出分支是观测值：按当前 Git 检出状态更新（不锁定分支，不伪造）
        fresh_by_id = {r.get("id"): r for r in
                       ((fresh.get("topology") or {}).get("repositories") or [])
                       if isinstance(r, dict) and r.get("id")}
        for r in existing_repos:
            if isinstance(r, dict) and r.get("id") in fresh_by_id:
                observed = fresh_by_id[r["id"]].get("branch")
                if observed and r.get("branch") != observed:
                    r["branch"] = observed
    except Exception:  # noqa: BLE001
        pass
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
    repo_paths: dict[str, Path] = {}
    for rid, entry in config["repositories"].items():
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
    if profile_path.exists():
        existing = load_yaml(profile_path)
        final, skipped = merge_profile(existing, profile)
        dump_yaml(final, profile_path)
        _zh("done", "已合并项目画像 PROFILE.yaml",
            f"仅填充缺失字段；{len(skipped)} 个冲突字段保留旧值")
    else:
        if exclusive_write_yaml(profile, profile_path):
            final = profile
        else:  # 并发创建
            final, skipped = merge_profile(load_yaml(profile_path), profile)
            dump_yaml(final, profile_path)
        _zh("done", "已生成项目画像 PROFILE.yaml", str(profile_path))

    final_errs = validate_against(final, "project-profile.schema.json")
    if final_errs:
        _zh("failed", "Profile Schema 校验", "; ".join(final_errs[:3]))
        return EXIT_ERROR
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
    print_zh(f"已声明命令：{len(final['commands'])} 条（B1 未执行任何构建/测试）")
    caps = sorted((final.get("capabilities") or {}).keys())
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
