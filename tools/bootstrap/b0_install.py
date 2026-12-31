# -*- coding: utf-8 -*-
"""B0：Install / Attach（安装与接入）。

实现 Bootstrap 设计 v0.4 §5（B0-01 ~ B0-07）：
  确认目标目录 → 安装实例模板 → 独立 Git 边界（需用户同意）→ 关联 Source Repository
  → Agent 入口（需用户同意，绝不覆盖已有文件）→ 边界检查 → 记录状态。

用法示例：
  python tools/bootstrap/b0_install.py --workspace <workspace> \
      [--instance-name project-pks] [--repo backend=/abs/path/backend] \
      [--discover-repos] [--git | --no-git] [--entry AGENTS.md|CLAUDE.md|pks-root|none] \
      [--absolute-paths] [--defer-repos] [--resume]

退出码：0 完成；3 暂停（可恢复）；4 阻断；1 参数/内部错误。
本脚本永不覆盖用户已有文件；写入仅采用独占创建。
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from agent_entry import (  # noqa: E402
    agent_entry_is_linked,
    claude_entry_delegates_to_agents,
)
from pks_bootstrap_common import (  # noqa: E402
    ADAPTER_DIR, EXIT_BLOCKED, EXIT_ERROR, EXIT_OK, EXIT_PAUSED, PRODUCT_ROOT,
    TEMPLATE_DIR, dump_yaml, exclusive_write_text, exclusive_write_yaml,
    is_within, load_schema, new_bootstrap_state, new_stage, print_zh,
    read_product_version, rel_path, validate_against, today,
)
from pks_paths import (  # noqa: E402
    WORKSPACE_REF, build_local_paths, build_workspace_pointer,
    resolve_repo_path,
)
import pks_ui as ui  # noqa: E402


def _zh(status: str, text: str, detail: str = "") -> None:
    print_zh(ui.format_status(status, text) + (f" — {detail}" if detail else ""))

# 模板内允许安装的文件集合（不包含 .git / 测试数据 / 示例业务数据）
TEMPLATE_FILES = [
    "README.md", "AGENTS.md", "CLAUDE.md", ".gitignore",
    "agent-system/CORE-RULES.md", "agent-system/CONTEXT-POLICY.md",
    "agent-system/LANGUAGE-POLICY.md", "agent-system/KNOWLEDGE-LIFECYCLE.md",
    "retrieval/TASK-ROUTING.md", "retrieval/RETRIEVAL-POLICY.md",
    "roles/frontend.md", "roles/backend.md", "roles/fullstack.md",
]


def sha16(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def detect_git(path: Path) -> str | None:
    """只读探测 Git 状态；返回根目录或 None。不修改任何 Git 状态。"""
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return r.stdout.strip() or None


def discover_repos(workspace: Path) -> dict[str, Path]:
    """仅扫描 Workspace Root 第一层子目录，以 .git 存在作为仓库证据；不递归。"""
    found: dict[str, Path] = {}
    if not workspace.is_dir():
        return found
    for entry in sorted(workspace.iterdir()):
        if entry.is_dir() and (entry / ".git").exists():
            found[entry.name] = entry
    return found


def slugify(name: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
    while "--" in keep:
        keep = keep.replace("--", "-")
    return keep or "repo"


def install_template(target: Path) -> list[str]:
    """B0-02：把实例模板所需文件复制到目标目录（独占创建，绝不覆盖）。"""
    installed = []
    for rel in TEMPLATE_FILES:
        src = TEMPLATE_DIR / rel
        dst = target / rel
        if dst.exists():
            continue  # 幂等：已存在不覆盖
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        installed.append(rel)
    return installed


def check_entry(workspace: Path, entry_name: str) -> tuple[str, str | None]:
    """B0-05：返回 (状态, 说明)。绝不覆盖已有入口文件。

    只有明确的 Workspace 指针 → Instance AGENTS.md 定位链（或旧式显式
    project-pks/AGENTS.md 路径）才算已接入；普通提及、注释和代码示例不算。
    """
    entry_path = workspace / entry_name
    if entry_path.is_symlink() or entry_path.exists():
        if entry_path.is_symlink() or not entry_path.is_file():
            return (
                "exists_suggestion",
                f"[B0-05] 已有 {entry_name} 不是普通文件（或为符号链接），未读取、未覆盖。",
            )
        current = entry_path.read_text(encoding="utf-8", errors="replace")
        linked = agent_entry_is_linked(current)
        if entry_name == "CLAUDE.md" and claude_entry_delegates_to_agents(current):
            agents_path = workspace / "AGENTS.md"
            if agents_path.is_file() and not agents_path.is_symlink():
                agents_text = agents_path.read_text(encoding="utf-8", errors="replace")
                linked = linked or agent_entry_is_linked(agents_text)
        if linked:
            return "exists_ok", "已有入口包含完整 PKS 定位链（未覆盖原文件）"
        suggestion = (
            f"[B0-05] Workspace Root 已存在 {entry_name}，未做任何修改。\n"
            f"  建议最小合并片段（由你确认后自行加入）：\n"
            f"    - 读取本目录 .pks-workspace.yaml，解析 pks_instance_path，"
            f"并读取对应实例的 AGENTS.md"
        )
        return "exists_suggestion", suggestion
    adapter = ADAPTER_DIR / entry_name
    if adapter.exists():
        text = adapter.read_text(encoding="utf-8")
        if exclusive_write_text(entry_path, text):
            return "created", f"已创建 {entry_name}（薄入口，仅含实例路径指针）"
        return "exists_suggestion", "入口文件在创建前被并发创建，未覆盖"
    return "skipped", f"产品仓库未提供 {entry_name} 模板"
def _resolve_target(args: argparse.Namespace, workspace: Path):
    """解析实例目标目录与路径模式。

    返回 (target, instance_path_mode, error)。instance_path_mode 表示使用
    --instance-path 新契约（base: workspace 配置 + local-paths + 指针）。
    含糊组合一律拒绝，不猜测。
    """
    instance_path_mode = bool(getattr(args, "instance_path", None))
    if instance_path_mode:
        if args.instance_name != "project-pks":
            return None, False, (
                f"含糊组合：--instance-path 与非默认 --instance-name "
                f"（{args.instance_name}）不可同时提供；请只使用其一")
        if getattr(args, "absolute_paths", False):
            return None, False, (
                "含糊组合：--instance-path 模式使用 Workspace 基准相对路径"
                "（base: workspace），不支持 --absolute-paths")
        target = Path(args.instance_path).resolve()
        if target == workspace:
            return None, False, "PKS Instance 路径不能与 Workspace 相等"
        if is_within(workspace, target):
            return None, False, (
                "PKS Instance 不能是 Workspace 的祖先目录"
                "（否则 Workspace 落入实例 Git Root）")
        return target, True, ""
    return workspace / args.instance_name, False, ""


def ensure_workspace_pointer(workspace: Path, target: Path) -> int:
    """确保 Workspace 指针 `.pks-workspace.yaml` 与实例位置一致（fail-closed）。

    返回退出码：0 正常（已存在且一致或新建成功）；4 已存在但指向不同实例。
    """
    pointer_path = workspace / ".pks-workspace.yaml"
    if pointer_path.exists():
        try:
            import yaml  # noqa: F401
            from pks_bootstrap_common import load_yaml
            pointer = load_yaml(pointer_path)
        except Exception as e:  # noqa: BLE001
            _zh("blocked", "Workspace 指针无法解析（不自动接管）",
                f"{pointer_path} — {e.__class__.__name__}: {e}")
            return EXIT_BLOCKED
        recorded = str((pointer or {}).get("pks_instance_path") or "")
        if recorded and not is_within(target, Path(recorded)) \
                and not is_within(Path(recorded), target):
            _zh("blocked", f"Workspace 指针指向不同实例：{recorded} != {target}")
            print_zh("       指针是本机定位的单一事实；如需更换实例请先人工处理该文件。")
            return EXIT_BLOCKED
        # 一致（含目录尚未创建时的前缀匹配）：补充缺失字段为 pending 状态由编排层更新
        return EXIT_OK
    data = build_workspace_pointer(workspace, target,
                                   agent_entry_status="pending")
    errs = validate_against(data, "workspace-pointer.schema.json")
    if errs:
        _zh("blocked", "生成的 Workspace 指针未通过 Schema 校验", "; ".join(errs[:3]))
        return EXIT_ERROR
    if exclusive_write_yaml(data, pointer_path):
        _zh("done", "已创建 Workspace 定位指针", f"{pointer_path}（实例定位单一事实，本机文件）")
        return EXIT_OK
    return EXIT_OK


def check_partial_instance(target: Path) -> tuple[bool, list[str], list[str]]:
    """识别部分完成的 B0（已 git init + 安装部分模板，但无 config / bootstrap state）。

    返回 (is_partial, conflicts, missing)：
    - conflicts：已安装模板与产品模板逐字节不一致（用户已修改 → 停止，绝不覆盖）；
    - missing：尚未安装的模板（可安全补齐）。
    只有 `.git` 而无足够模板的普通非空目录不算部分实例（保持 fail-closed）。
    """
    if not target.is_dir() or not (target / ".git").exists():
        return False, [], []
    present = [rel for rel in TEMPLATE_FILES if (target / rel).exists()]
    if len(present) < max(2, len(TEMPLATE_FILES) // 2):
        return False, [], []
    conflicts, missing = [], []
    for rel in TEMPLATE_FILES:
        dst = target / rel
        src = TEMPLATE_DIR / rel
        if not dst.exists():
            missing.append(rel)
        elif src.exists():
            try:
                if dst.read_bytes() != src.read_bytes():
                    conflicts.append(rel)
            except Exception:  # noqa: BLE001
                conflicts.append(rel)
    return True, conflicts, missing


def run(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    instance_name = args.instance_name
    target, instance_path_mode, combo_err = _resolve_target(args, workspace)
    if combo_err:
        _zh("failed", combo_err)
        return EXIT_ERROR
    pending: list[str] = []

    print_zh("== 创建 PKS 项目实例 ==")
    print_zh(f"Workspace 根目录：{workspace}")
    print_zh(f"实例目标目录    ：{target}"
             + ("（--instance-path 独立路径模式）" if instance_path_mode else ""))

    # ---------- B0-01 确认实例目标目录 ----------
    # 必须在创建目标目录或复制模板之前检查所有祖先 Git Root。
    # 旧逻辑只在 target.exists() 时检查，而且只枚举 Workspace 的直接子目录；
    # 首次创建时 target 尚不存在，导致实例文件可能先写入源码仓库再被后续步骤阻断。
    enclosing_git_root = next(
        (parent for parent in target.parents if (parent / ".git").exists()),
        None,
    )
    if enclosing_git_root is not None:
        _zh("blocked", f"实例目标位于现有 Git 仓库内部：{enclosing_git_root}")
        print_zh("       请将 Workspace / Project PKS Instance 放到源码仓库外部；本次未创建目标目录或写入任何文件。")
        return EXIT_BLOCKED

    if not workspace.exists():
        workspace.mkdir(parents=True, exist_ok=True)
    if instance_path_mode:
        rc = ensure_workspace_pointer(workspace, target)
        if rc != EXIT_OK:
            return rc

    already_pks = (target / ".pks" / "config.yaml").exists()
    resumable = (target / ".pks" / "bootstrap-state.yaml").exists()
    if already_pks:
        # 幂等：已是有效实例 → 不重新初始化，转入验证现有配置
        return verify_existing(target, args)

    partial, conflicts, missing = check_partial_instance(target)
    if partial and conflicts:
        # 部分实例中已有模板与产品模板不同：可能是用户修改 → 不覆盖、不猜测
        _zh("blocked", "检测到部分完成的 B0 实例，但以下已安装模板与产品模板不一致：")
        for rel in conflicts:
            print_zh(f"       - {rel}")
        print_zh("       按设计不覆盖用户文件；请人工确认差异后再恢复。")
        return EXIT_BLOCKED
    if partial:
        resumable = True  # 允许安全补齐缺失步骤（git init / config / state）
        _zh("info", f"检测到部分完成的 B0 实例（已安装 {len(TEMPLATE_FILES) - len(missing)}"
                    f" 个模板，缺 {len(missing)} 个）",
            "不删除、不覆盖，仅补齐缺失步骤")

    if target.exists() and any(target.iterdir()) and not resumable:
        non_pks = [p.name for p in target.iterdir()]
        _zh("blocked", f"目标目录非空且不是 PKS 实例（含 {len(non_pks)} 项）")
        print_zh("       按设计不覆盖、不清空；请选择空目录或其他实例名。")
        return EXIT_BLOCKED
    if resumable:
        _zh("info", "检测到未完成的 B0 状态（bootstrap-state.yaml）",
            "断点恢复，不覆盖已有文件")

    # ---------- B0-02 安装实例模板 ----------
    product_version = read_product_version()
    if not target.exists():
        target.mkdir(parents=True)
    installed = install_template(target)
    _zh("done", "已安装 PKS 实例模板",
        f"{len(installed)} 个文件（独占创建，product_version={product_version}）")

    # ---------- B0-03 独立 Git 边界 ----------
    git_root = detect_git(target)
    if git_root is None:
        if args.git:
            subprocess.run(["git", "-C", str(target), "init", "-b", "main"],
                           capture_output=True, text=True)
            git_root = detect_git(target)
            _zh("done", "已初始化独立实例 Git 仓库", "按用户确认执行 git init，main 分支")
        else:
            _zh("warning", "用户未同意 Git 初始化",
                "保留已创建文件；独立 Git 是 B0 完成的必需条件")
            state = new_bootstrap_state(
                new_stage("paused", started_at=today(),
                          breakpoint="git init 未获用户同意；手动 git init 或以 --git 重新运行后恢复"),
                new_stage("not_started"),
                pending_items=["B0-03：等待独立 Git 边界（用户手动 init 或授权 --git）"],
            )
            dump_yaml(state, target / ".pks" / "bootstrap-state.yaml")
            _zh("paused", "实例创建已暂停（.pks/bootstrap-state.yaml 已记录恢复位置）")
            return EXIT_PAUSED
    else:
        _zh("done", "目录已存在 Git 仓库", "保留现有 remote / 分支，不做任何改写")

    # ---------- B0-04 发现并关联 Source Repository ----------
    repos: dict[str, Path] = {}
    if args.repo:
        for spec in args.repo:
            rid, _, rpath = spec.partition("=")
            repos[rid.strip()] = Path(rpath.strip()).resolve()
    elif args.discover_repos:
        repos = discover_repos(workspace)
        _zh("done", f"第一层扫描发现 {len(repos)} 个 Git 仓库候选（仅一层，未递归）")

    valid_repos: dict[str, Path] = {}
    for rid, rpath in repos.items():
        if not rpath.is_dir():
            pending.append(f"B0-04：仓库路径不存在，待确认：{rid}={rpath}")
            _zh("warning", f"路径不存在，未写入配置（不生成虚假仓库记录）：{rid}={rpath}")
            continue
        if is_within(rpath, target):
            _zh("blocked", f"Source Repository {rid} 位于实例内部，将被实例 Git 跟踪，违反边界")
            return EXIT_BLOCKED
        valid_repos[rid] = rpath

    if not valid_repos and not args.defer_repos:
        _zh("blocked", "未关联任何 Source Repository 且用户未明确选择稍后关联（--defer-repos）")
        print_zh("       B0 不能标记 completed；请提供 --repo 或 --discover-repos，或使用 --defer-repos。")
        return EXIT_BLOCKED

    # 路径语义（B09 增量增强 v0.2 §4.3）：
    # - --instance-path 模式：repo 以 Workspace 为基准（base: workspace），
    #   workspace.root 使用逻辑引用 @workspace（本机真实路径在 .pks/local-paths.yaml）；
    # - 旧模式（仅 --instance-name）：保持 Instance Root 基准，旧调用零回归。
    config = {
        "schema_version": 1,
        "pks": {
            "product_version": product_version,
            "instance_name": instance_name,
            "instance_root": ".",
        },
        "workspace": {
            "root": (WORKSPACE_REF if instance_path_mode else
                     rel_path(target, workspace, allow_absolute=args.absolute_paths) or "."),
            "agent_entry_mode": "workspace-root" if args.entry in ("AGENTS.md", "CLAUDE.md")
                                else ("pks-root" if args.entry == "pks-root" else "manual"),
        },
        "repositories": {},
        "privacy": {
            "never_store_secrets": True,
            "never_store_personal_data": True,
            "inspect_secret_file_contents": False,
        },
    }
    for rid, rpath in sorted(valid_repos.items()):
        try:
            config["repositories"][rid] = {
                "path": (rel_path(workspace, rpath) if instance_path_mode else
                         rel_path(target, rpath, allow_absolute=args.absolute_paths)),
                "kind": "source",
            }
            if instance_path_mode:
                config["repositories"][rid]["base"] = "workspace"
        except ValueError as e:
            _zh("blocked", str(e))
            return EXIT_BLOCKED

    errs = validate_against(config, "config.schema.json")
    if errs:
        _zh("blocked", "生成的 config.yaml 未通过 Schema 校验", "; ".join(errs[:3]))
        return EXIT_ERROR
    if exclusive_write_yaml(config, target / ".pks" / "config.yaml"):
        base_note = ("workspace 基准（base: workspace）" if instance_path_mode
                     else "实例根基准")
        _zh("done", "已生成项目配置 .pks/config.yaml",
            f"{len(config['repositories'])} 个仓库，路径相对{base_note}解析")
    else:
        _zh("info", "config.yaml 已存在（未覆盖）")

    # ---------- B0-04.5 本机运行时路径（instance-path 模式） ----------
    if instance_path_mode:
        if exclusive_write_yaml(build_local_paths(workspace, PRODUCT_ROOT),
                                target / ".pks" / "local-paths.yaml"):
            _zh("done", "已生成本机路径配置 .pks/local-paths.yaml",
                f"workspace_root={workspace}；product_root={PRODUCT_ROOT}；"
                "已加入实例 .gitignore，不提交")
        else:
            _zh("info", ".pks/local-paths.yaml 已存在（未覆盖）")

    # ---------- B0-05 Agent 入口 ----------
    if args.entry in ("AGENTS.md", "CLAUDE.md"):
        status, note = check_entry(workspace, args.entry)
        status_zh = {"created": "已创建", "exists_ok": "已存在且已接入",
                     "exists_suggestion": "已存在，需人工合并（未覆盖）",
                     "skipped": "跳过"}.get(status, status)
        _zh("done" if status == "created" else "warning",
            f"Agent 入口策略：{args.entry} → {status_zh}", note)
        if status == "exists_suggestion":
            pending.append("B0-05：Workspace Root 已有入口文件，等待用户按建议合并")
    elif args.entry == "pks-root":
        _zh("done", "Agent 入口策略：直接以实例根为 Agent 工作区（pks-root），不创建 Workspace 入口")
    else:
        _zh("info", "Agent 入口策略：暂不接入（manual）；可后续运行本脚本 --entry <name> 接入")

    # ---------- B0-06 边界检查 + B0-07 状态记录 ----------
    for rid, rel in config["repositories"].items():
        try:
            resolved = resolve_repo_path(target, rid, rel, config)
        except Exception as e:  # noqa: BLE001
            pending.append(f"B0-06：配置路径不可解析：{rid}（{e}）")
            continue
        if not resolved.is_dir():
            pending.append(f"B0-06：配置路径暂不可解析：{rid}={rel['path']}")

    stage_status = "completed" if git_root else "paused"
    b0_stage = new_stage(
        stage_status,
        started_at=today(),
        breakpoint=None if stage_status == "completed" else "git init 未获同意",
        output_paths=[".pks/config.yaml", ".pks/bootstrap-state.yaml"] + [p for p in ("AGENTS.md", "CLAUDE.md") if (target / p).exists()],
    )
    state = new_bootstrap_state(b0_stage, new_stage("not_started"), pending_items=pending)
    dump_yaml(state, target / ".pks" / "bootstrap-state.yaml")

    if not valid_repos:
        pending.append("B0：用户已选择稍后关联 Source Repository（--defer-repos）")
        state["bootstrap"]["pending_items"] = pending
        state["bootstrap"]["last_updated_at"] = today()
        dump_yaml(state, target / ".pks" / "bootstrap-state.yaml")

    print_zh("")
    print_zh("== 项目实例创建结果 ==")
    print_zh(f"实例根目录：{target}")
    print_zh(f"已关联仓库：{', '.join(config['repositories']) or '（暂无，用户选择稍后关联）'}")
    print_zh(f"Agent 入口：{args.entry}")
    print_zh(f"Git 已初始化：{'是' if git_root is not None else '否'}")
    print_zh(f"待处理项：{pending or '无'}")
    print_zh(f"实例创建状态：{'完成' if stage_status == 'completed' else '待处理'}")
    try:
        from pks_instance_upgrade import initialize_managed_lock
        if initialize_managed_lock(target, PRODUCT_ROOT, product_version):
            _zh("done", "已记录 Instance 受管文件安装基线",
                ".pks/managed-files.lock.yaml（不含绝对路径与项目数据）")
    except Exception as exc:  # noqa: BLE001
        # B0 仍可完成；升级器会把缺少基线的旧文件标为需人工审查，不会自动覆盖。
        _zh("warning", "未能自动记录受管文件安装基线",
            f"{exc.__class__.__name__}: {exc}；后续升级将要求逐文件确认")
    print_zh("下一步：生成项目最小画像（python tools/bootstrap/b1_profile.py --instance <实例根>）")
    return EXIT_OK


def verify_existing(target: Path, args: argparse.Namespace) -> int:
    """B0-01.5：目标已是 PKS 实例 → 验证现有配置，不重新初始化。"""
    _zh("info", "目标目录已是 PKS 实例", "转入验证模式，不重复初始化、不覆盖任何文件")
    config = None
    try:
        import yaml  # noqa: F401
        from pks_bootstrap_common import load_yaml
        config = load_yaml(target / ".pks" / "config.yaml")
    except Exception as e:
        _zh("blocked", "config.yaml 无法解析", str(e))
        return EXIT_BLOCKED
    errs = validate_against(config, "config.schema.json")
    if errs:
        _zh("failed", "config.yaml Schema 校验", "; ".join(errs[:3]))
    else:
        _zh("passed", "config.yaml Schema 校验")
    git_root = detect_git(target)
    _zh("passed" if git_root else "warning", "独立 Git 边界",
        "已建立" if git_root else "尚未建立（B0 未完成）")
    state_path = target / ".pks" / "bootstrap-state.yaml"
    if state_path.exists():
        from pks_bootstrap_common import derive_overall_status, load_yaml as ly
        st = ly(state_path)
        derived = derive_overall_status(st["bootstrap"]["stages"])
        written = st["bootstrap"]["overall_status"]
        _zh("passed" if derived == written else "failed", "overall_status 派生核对",
            f"派生={derived} / 文件={written} "
            + ("一致" if derived == written else "不一致（请运行 validate_instance.py 修复）"))
    if git_root is None and args.git:
        subprocess.run(["git", "-C", str(target), "init", "-b", "main"], capture_output=True, text=True)
        _zh("done", "按用户确认补充执行 git init（恢复断点）")
        # 更新状态为 completed（保持 pending_items）
        st = ly(state_path)
        st["bootstrap"]["stages"]["B0"] = new_stage("completed", started_at=today(),
                                                    output_paths=[".pks/config.yaml", ".pks/bootstrap-state.yaml"])
        st["bootstrap"]["current_stage"] = "B1" if st["bootstrap"]["stages"]["B1"]["status"] in ("not_started", "in_progress") else st["bootstrap"]["current_stage"]
        from pks_bootstrap_common import derive_overall_status as dv
        st["bootstrap"]["overall_status"] = dv(st["bootstrap"]["stages"])
        st["bootstrap"]["last_updated_at"] = today()
        dump_yaml(st, state_path)
        _zh("done", "B0 状态：completed（断点已恢复）")
    return EXIT_OK if git_root else EXIT_PAUSED


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS B0 Install/Attach（安全、幂等、不覆盖用户文件）")
    ap.add_argument("--workspace", required=True, help="Workspace Root 目录")
    ap.add_argument("--instance-name", default="project-pks",
                    help="实例目录名（与 --workspace 组合使用；默认 project-pks）")
    ap.add_argument("--instance-path", default=None,
                    help="Project PKS Instance 独立绝对路径（可与 Workspace 不同盘符；"
                         "启用 workspace 基准路径契约；不可与非默认 --instance-name "
                         "或 --absolute-paths 同时提供）")
    ap.add_argument("--repo", action="append", default=[], metavar="id=path",
                    help="显式关联 Source Repository（可多次）")
    ap.add_argument("--discover-repos", action="store_true",
                    help="仅扫描 Workspace 第一层目录发现 Git 仓库")
    ap.add_argument("--git", dest="git", action="store_true", default=False,
                    help="用户同意在实例目录执行 git init（必须显式给出）")
    ap.add_argument("--no-git", dest="git", action="store_false", help="明确拒绝 git init")
    ap.add_argument("--entry", default="none",
                    choices=["AGENTS.md", "CLAUDE.md", "pks-root", "none"],
                    help="Workspace 入口策略；AGENTS.md/CLAUDE.md 表示用户同意创建薄入口")
    ap.add_argument("--absolute-paths", action="store_true",
                    help="仅在用户明确要求时使用绝对路径（默认相对路径）")
    ap.add_argument("--defer-repos", action="store_true",
                    help="用户明确选择稍后关联 Source Repository")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception as e:  # noqa: BLE001
        _zh("failed", str(e))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
