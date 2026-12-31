# -*- coding: utf-8 -*-
"""PKS 初始化 Reconfigure 命令实现。

命令入口与参数契约由 pks.py / pks_cli_parser.py 维护。本模块通过显式上下文
复用当前 CLI 的运行时依赖，不重复导入第二份 pks.py，也不改变原有授权和写入边界。
"""
from __future__ import annotations

import os
import shutil
import sys
import uuid
from pathlib import Path


_CONTEXT_NAMES = (
    "EXIT_BLOCKED",
    "EXIT_ERROR",
    "EXIT_OK",
    "EXIT_PAUSED",
    "EXIT_USAGE",
    "INSTANCE_NAME",
    "PRODUCT_ROOT",
    "ReconfigurePlanAdapter",
    "STATE_DIRNAME",
    "_status",
    "ask_confirm",
    "classify_git_failure",
    "collect_repos_from_args",
    "ensure_runtime_imports",
    "err",
    "exclusive_yaml_dump",
    "git_clone",
    "git_current_branch",
    "git_ls_remote",
    "git_root_of",
    "load_pointer",
    "out",
    "parse_remote_heads",
    "run_b1",
    "same_path",
    "ui",
    "validate_against",
    "yaml_dump",
    "Path",
    "os",
    "shutil",
    "sys",
    "uuid",
)


def _bind_context(context: dict) -> None:
    """每次命令分发绑定当前 CLI 上下文，保留兼容函数与测试替换钩子。"""
    missing = [name for name in _CONTEXT_NAMES if name not in context]
    if missing:
        raise RuntimeError(
            "Reconfigure CLI context is incomplete: " + ", ".join(missing)
        )
    globals().update({name: context[name] for name in _CONTEXT_NAMES})


def run_cmd_reconfigure(args, interactive: bool, deps_missing: list[str],
                        context: dict) -> int:
    """使用当前 pks.py 运行时上下文执行 Reconfigure。"""
    _bind_context(context)
    return cmd_reconfigure(args, interactive, deps_missing)


def cmd_reconfigure(args, interactive: bool, deps_missing: list[str]) -> int:
    """--reconfigure：读取现有配置 → 展示差异计划 → 明确确认 → 安全应用。

    首版可安全应用：新增仓库（Clone + 放置 + 追加 config 条目 + B1 增量合并）。
    路径移动 / 删除仅展示人工操作计划，不自动执行（§5 首版不得自动移动）。
    """
    ws = Path(args.workspace).expanduser().resolve()
    pointer = load_pointer(ws)
    if pointer is None:
        err("[参数错误] --reconfigure 需要 --workspace 指向已初始化项目"
            "（存在 .pks-workspace.yaml）。")
        return EXIT_USAGE
    inst = Path(str(pointer.get("pks_instance_path") or ws / INSTANCE_NAME))
    ensure_runtime_imports()
    try:
        import yaml  # 延迟导入
        cfg = yaml.safe_load((inst / ".pks" / "config.yaml").read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        _status("blocked", "实例 config.yaml 无法解析",
                f"{e.__class__.__name__}: {e}")
        return EXIT_BLOCKED
    from pks_paths import build_local_paths, resolve_repo_path

    existing_repos = cfg.get("repositories") or {}
    retired_repos = cfg.get("retired_repositories") or {}
    specs = collect_repos_from_args(args)
    # 稳定身份：Retired Repository ID 不允许被其他 Repository 复用；必须走显式 Restore
    conflicts = [s for s in specs if s.id in retired_repos]
    if conflicts:
        for s in conflicts:
            _status("blocked", f"Repository ID 已被 Retired Registry 占用：{s.id}",
                    "不允许复用已移除 Repository 的 ID；如需恢复原仓库，请使用 "
                    f"pks.py repo restore --workspace {ws} --id {s.id} --path <path> --base workspace")
        out("未写入 config、未 Clone、未修改任何文件。")
        return EXIT_BLOCKED
    to_add = [s for s in specs if s.id not in existing_repos]
    unchanged = [s for s in specs if s.id in existing_repos]
    inst_changed = bool(getattr(args, "instance_path", None)) \
        and not same_path(inst, Path(args.instance_path))

    lines = [ui.section("Reconfigure 差异计划", stream=sys.stdout),
             f"  Workspace  ：{ws}",
             f"  PKS 实例    ：{inst}" + ("（请求变更 → 仅展示人工迁移计划，不自动移动）"
                                         if inst_changed else "（不变）")]
    if to_add:
        lines.append("  将新增仓库：")
        for s in to_add:
            lines.append(f"    - {s.id:<10} {s.sanitized_url()} -> {ws / s.target_name}"
                         + ("（HTTP 明文，已确认）" if s.insecure_http else "")
                         + f"；代码分支：{s.branch_label()}")
    else:
        lines.append("  将新增仓库：无")
    if unchanged:
        lines.append("  请求但已存在（不重复注册）：" + ", ".join(s.id for s in unchanged))
    lines += [
        "  将执行     : 新增仓库远端验证 → staging Clone → 放置 → "
        "追加 config 条目（base: workspace）→ B1 增量合并 → 实例校验",
        "  不会执行   : 移动或删除既有源码仓库 / PKS Instance / Agent 入口；"
        "不覆盖任何已有目录",
    ]
    if inst_changed:
        lines += ["  人工迁移计划（如确认更换实例路径，请手工执行，本工具不自动移动）：",
                  f"    1) 停止使用旧实例 {inst}",
                  f"    2) 将实例目录整体移动到新路径（保留 .pks 与 Git 历史）",
                  f"    3) 更新 {ws / '.pks-workspace.yaml'} 的 pks_instance_path",
                  f"    4) 更新实例 .pks/local-paths.yaml 的 workspace_root（若 Workspace 同时移动）"]
    out("\n".join(lines))
    if args.dry_run:
        out("")
        _status("info", "dry-run", "仅展示差异计划；未访问网络、未写入任何文件")
        return EXIT_OK
    if interactive and not args.yes:
        if not ask_confirm("确认执行上述变更？[y/N]："):
            out("已取消；未做任何修改。")
            return EXIT_USAGE
    elif not interactive and not args.yes:
        err("[参数错误] 非交互模式必须显式提供 --yes（不隐式授权）。")
        return EXIT_USAGE

    if not to_add:
        _status("done", "无可安全自动应用的新增仓库；差异计划已展示（未做任何修改）")
        return EXIT_OK

    # 逐个新增：验证 → staging clone → 放置 → 追加 config
    added: list[RepositorySpec] = []
    reconf_token = uuid.uuid4().hex
    reconf_folder = ("rc-" + reconf_token[:10]) if os.name == "nt" \
        else ("reconf-" + reconf_token)
    staging_root = ws / STATE_DIRNAME / "staging" / reconf_folder
    staging_root.mkdir(parents=True, exist_ok=True)
    for s in to_add:
        target = ws / s.target_name
        if target.exists():
            _status("blocked", f"目标目录已存在，不覆盖：{target}；已中止（未写入 config）")
            return EXIT_BLOCKED
        _status("running", f"远端仓库验证：{s.id}", f"分支={s.branch_label()}")
        rc, _so, se, timed_out = git_ls_remote(s.clone_url)
        if rc != 0:
            code = "timeout" if timed_out else classify_git_failure(se, rc)[0]
            zh = "连接超时" if timed_out else classify_git_failure(se, rc)[1]
            _status("failed", f"远端仓库验证：{s.id}", f"{code}：{zh}")
            out("       未写入 config，可修复后重跑 --reconfigure。")
            return EXIT_PAUSED
        if s.branch and s.branch not in parse_remote_heads(_so):
            _status("failed", f"远端仓库验证：{s.id}",
                    f"远端仓库不存在指定分支：{s.branch}")
            out("       未写入 config，可修复后重跑 --reconfigure（不自动回退到远端默认分支）。")
            return EXIT_PAUSED
        staging = staging_root / s.id
        _status("running", f"仓库克隆：{s.id}", f"分支={s.branch_label()}")
        rc, se = git_clone(s.clone_url, staging, s.branch)
        if rc != 0:
            _status("failed", f"仓库克隆：{s.id}", f"退出码 {rc}；staging 已保留")
            return EXIT_PAUSED
        root = git_root_of(staging)
        if root is None or not same_path(root, staging):
            _status("blocked", f"staging Git Root 校验失败：{s.id}")
            return EXIT_BLOCKED
        if s.branch and git_current_branch(staging) != s.branch:
            _status("blocked", f"仓库分支校验失败：{s.id}",
                    f"实际 {git_current_branch(staging) or '（无法确定）'} != 指定 {s.branch}")
            return EXIT_BLOCKED
        shutil.move(str(staging), str(target))
        _status("done", f"仓库安全放置：{s.id}", f"→ {target}")
        added.append(s)

    # 追加 config 条目（base: workspace；读-校验-原子写）
    cfg["repositories"] = cfg.get("repositories") or {}
    for s in added:
        cfg["repositories"][s.id] = {
            "path": s.target_name, "kind": "source", "base": "workspace"}
    errs = validate_against(cfg, "config.schema.json")
    if errs:
        _status("failed", "更新后的 config.yaml 未通过 Schema 校验（保留原文件）",
                "; ".join(errs[:3]))
        return EXIT_ERROR
    cfg_path = inst / ".pks" / "config.yaml"
    tmp = cfg_path.with_suffix(".yaml.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        yaml_dump(f, cfg)
    os.replace(tmp, cfg_path)
    _status("done", f"config.yaml 已更新（+{len(added)} 个仓库，base: workspace）")

    # 本机定位文件补全（缺失时写入，保证 resolver 可解析）
    lp = inst / ".pks" / "local-paths.yaml"
    if not lp.exists():
        if exclusive_yaml_dump(lp, build_local_paths(ws, PRODUCT_ROOT)):
            _status("done", f".pks/local-paths.yaml 已补全（workspace_root={ws}）")

    # B1 增量合并 + 校验
    rc = run_b1(ReconfigurePlanAdapter(ws, inst, pointer), None)
    if rc != 0:
        _status("paused", f"B1 增量合并退出码 {rc}；仓库已 Clone 且 config 已更新",
                "可稍后手动运行 b1_profile.py 合并 Profile")
        return {3: EXIT_PAUSED, 4: EXIT_BLOCKED}.get(rc, EXIT_ERROR)
    shutil.rmtree(staging_root, ignore_errors=True)
    _status("done", "Reconfigure 完成；建议运行 pks_check.py all 做全量检查")
    return EXIT_OK

