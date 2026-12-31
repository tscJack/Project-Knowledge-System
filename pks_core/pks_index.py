# -*- coding: utf-8 -*-
"""ACTIVE Index 生成器共享库（只修改生成区域，绝不覆盖用户维护区）。

B07 要求（Gate 7）：Active Index 可从源记录完整重建；所有生成器只修改生成区域。

生成文件结构：
    <可选用户维护区：文件头/尾与标记之外的任何内容，生成器永不改写>
    <!-- PKS:generated:<NAME>:begin -->
    <生成区：确定性渲染，不含动态日期，可逐字节重建>
    <!-- PKS:generated:<NAME>:end -->

行为：
- 首次生成：写入默认模板（含标记与简短用户区说明）+ 生成区；
- 再次生成：仅替换 begin/end 标记之间的内容，标记外内容逐字节保留；
- 旧版整文件：仅当无标记文件的首行匹配已确认的历史版本生成签名时，才迁移为带标记结构；
- 标记结构异常（缺 BEGIN / 缺 END / 标记重复 / 顺序颠倒 / 无标记且非已确认旧版格式）：
  抛出 IndexWriteBlocked 阻断写入，原文件逐字节保留，绝不整文件覆盖；
- 校验：提取现有生成区并与重新渲染结果比较（MISMATCH/NO_MARKERS/MISSING_FILE/OK）。
"""
from __future__ import annotations

from pathlib import Path


class IndexWriteBlocked(ValueError):
    """索引文件标记结构异常：阻断写入，原文件逐字节保留（用户内容优先保护）。"""


# 真实历史版本（git aac20e9 / 7d97a56，B05/B06 时代）的整文件生成签名。
# 仅当无标记文件的首行精确匹配以下特征时，才认定为可迁移的合法旧版格式；
# 其余无标记文件一律视为结构异常并阻断，不得整文件覆盖。
LEGACY_WHOLE_FILE_SIGNATURES = {
    "ACTIVE-FEATURES":
        "<!-- PKS:generated:ACTIVE-FEATURES — 本文件由 tools/workflows/feature_workflow.py index 生成，禁止手工编辑 -->",
    "ACTIVE-BUGS":
        "<!-- PKS:generated:ACTIVE-BUGS — 本文件由 tools/workflows/bug_workflow.py index 生成，禁止手工编辑 -->",
}


def begin_marker(name: str) -> str:
    return f"<!-- PKS:generated:{name}:begin -->"


def end_marker(name: str) -> str:
    return f"<!-- PKS:generated:{name}:end -->"


def render_active_bugs(instance: Path) -> str:
    """根据 work/bugs/*.md Frontmatter 确定性渲染 ACTIVE-BUGS 生成区。"""
    from tools.workflows.bug_workflow import load_bug, bug_files
    active_statuses = {"reported", "triaged", "in_fix", "fixed", "verified", "reopened"}
    disposition_statuses = {"wont_fix", "duplicate"}
    bugs = []
    for p in bug_files(instance):
        fm, _ = load_bug(p)
        if fm.get("id"):
            bugs.append((p, fm))

    def row(fm):
        return (f"| {fm.get('id')} | {str(fm.get('title'))[:40]} | {fm.get('severity')} | "
                f"{fm.get('status')} | {fm.get('feature_id')} | {fm.get('owner')} | "
                f"{str(fm.get('next_action'))[:40]} | {fm.get('updated_at')} |")

    header = ("| ID | 标题 | Severity | 状态 | Feature | Owner | 下一步 | 更新日期 |\n"
              "|---|---|---|---|---|---|---|---|")
    active = [row(fm) for _, fm in bugs if fm.get("status") in active_statuses]
    disp = [row(fm) for _, fm in bugs if fm.get("status") in disposition_statuses]
    return (
        "# ACTIVE-BUGS（生成投影）\n\n"
        "> 本区由 pks_index 生成，禁止手工编辑；来源：work/bugs/*.md Frontmatter（唯一事实源）。\n\n"
        "## Active Processing\n\n"
        "处理中：reported / triaged / in_fix / fixed / verified / reopened\n\n"
        + (header + "\n" + "\n".join(active) + "\n" if active else "_（无处理中 BUG）_\n") +
        "\n## Disposition / Reference\n\n"
        "处置与重复引用：wont_fix / duplicate —— 保留展示与追溯，**不自动 closed**，不绕过验证门禁。\n\n"
        + (header + "\n" + "\n".join(disp) + "\n" if disp else "_（无处置/重复记录）_\n")
    )


def render_active_features(instance: Path) -> str:
    """根据 work/features/*/FEATURE.md + TASKS.md 确定性渲染 ACTIVE-FEATURES 生成区。"""
    from tools.workflows.feature_workflow import feature_dirs, load_feature, load_tasks
    active_set = {"draft", "discovery", "designed", "ready", "in_development",
                  "integrating", "acceptance_testing", "verified", "released"}
    active_rows, other_rows = [], []
    for d in feature_dirs(instance):
        fm, _ = load_feature(d)
        tasks_fm, _ = load_tasks(d)
        tasks = tasks_fm.get("tasks") or []
        done = sum(1 for t in tasks if t.get("status") == "done")
        row = (f"| {fm.get('id')} | {str(fm.get('title'))[:36]} | {fm.get('lifecycle_status')} | "
               f"{fm.get('spec_version')} | {done}/{len(tasks)} | {fm.get('verification')} | "
               f"{fm.get('owner')} / {fm.get('coordinator')} | {fm.get('updated_at')} |")
        (active_rows if fm.get("lifecycle_status") in active_set else other_rows).append(row)
    header = ("| Feature ID | 标题 | 生命周期 | spec | 任务进度 | verification | Owner / Coordinator | 更新日期 |\n"
              "|---|---|---|---|---|---|---|---|")
    return (
        "# ACTIVE-FEATURES（生成投影）\n\n"
        "> 本区由 pks_index 生成，禁止手工编辑；来源：work/features/*/FEATURE.md 与 TASKS.md Frontmatter（唯一事实源）。"
        "archived 不代表 verified。\n\n"
        "## Active Processing\n\n"
        "draft / discovery / designed / ready / in_development / integrating / acceptance_testing / verified / released\n\n"
        + (header + "\n" + "\n".join(active_rows) + "\n" if active_rows else "_（无进行中的 Feature）_\n") +
        "\n## Archived / Cancelled\n\n"
        + (header + "\n" + "\n".join(other_rows) + "\n" if other_rows else "_（无归档或取消的 Feature）_\n")
    )


def default_layout(name: str, region: str) -> str:
    return (
        "<!-- 用户维护区：本文件标记之外的内容（例如文件头说明）由用户维护，生成器不会覆盖。 -->\n\n"
        f"{begin_marker(name)}\n{region}{end_marker(name)}\n"
    )


def _is_legacy_whole_file(raw: str, name: str) -> bool:
    """无标记文件仅在其首行精确匹配已确认的历史版本生成签名时，才视为可迁移旧版格式。"""
    sig = LEGACY_WHOLE_FILE_SIGNATURES.get(name)
    if not sig:
        return False
    lines = raw.splitlines()
    return bool(lines) and lines[0].strip() == sig


def write_generated(path: Path, name: str, region: str) -> str:
    """写生成区。返回 'created' / 'regenerated'（保留用户区）/ 'migrated'（已确认旧版格式）。

    标记结构异常（缺 BEGIN / 缺 END / 标记重复 / 顺序颠倒 / 无标记且非已确认旧版格式）
    抛出 IndexWriteBlocked：不写入任何内容，原文件逐字节保留。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    b, e = begin_marker(name), end_marker(name)
    if not path.exists():
        path.write_text(default_layout(name, region), encoding="utf-8", newline="\n")
        return "created"
    # 原始文本（newline="" 不做换行翻译），保证未修改区域逐字节保留并尽量维持换行风格
    with path.open("r", encoding="utf-8", newline="") as f:
        raw = f.read()
    nb, ne = raw.count(b), raw.count(e)
    if nb == 1 and ne == 1:
        bi, ei = raw.find(b), raw.find(e)
        if ei > bi:
            crlf = "\r\n" in raw
            nl = "\r\n" if crlf else "\n"
            region_out = region.replace("\n", nl) if crlf else region
            new_text = raw[:bi] + b + nl + region_out + e + raw[ei + len(e):]
            path.write_text(new_text, encoding="utf-8", newline="")
            return "regenerated"
        raise IndexWriteBlocked(
            f"{path.name}: END 标记位于 BEGIN 之前（标记顺序异常）；已阻断写入，原文件保留。")
    if nb == 0 and ne == 0 and _is_legacy_whole_file(raw, name):
        # 已确认的合法旧版整文件格式：迁移为标准标记结构（旧版无用户区约定）
        path.write_text(default_layout(name, region), encoding="utf-8", newline="\n")
        return "migrated"
    if nb > 1 or ne > 1:
        raise IndexWriteBlocked(
            f"{path.name}: 生成区标记重复（BEGIN×{nb}，END×{ne}）；已阻断写入，原文件保留。")
    if nb == 1 and ne == 0:
        raise IndexWriteBlocked(
            f"{path.name}: 缺少 END 生成区标记（{end_marker(name)}）；已阻断写入，原文件保留。")
    if nb == 0 and ne == 1:
        raise IndexWriteBlocked(
            f"{path.name}: 缺少 BEGIN 生成区标记（{begin_marker(name)}）；已阻断写入，原文件保留。")
    raise IndexWriteBlocked(
        f"{path.name}: 未找到生成区标记，且首行不符合已确认的旧版索引格式特征；"
        "无法区分生成区与用户维护内容，已阻断整文件覆盖，原文件保留（请人工确认后处理）。")


def extract_region(text: str, name: str) -> str | None:
    b, e = begin_marker(name), end_marker(name)
    bi = text.find(b)
    ei = text.find(e)
    if bi == -1 or ei == -1 or ei <= bi:
        return None
    content = text[bi + len(b):ei]
    return content[1:] if content.startswith("\n") else content


def region_status(path: Path, name: str, expected_region: str) -> str:
    """返回 'OK' / 'MISMATCH' / 'NO_MARKERS' / 'MISSING_FILE'。"""
    if not path.exists():
        return "MISSING_FILE"
    text = path.read_text(encoding="utf-8")
    current = extract_region(text, name)
    if current is None:
        return "NO_MARKERS"
    return "OK" if current == expected_region else "MISMATCH"
