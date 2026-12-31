# -*- coding: utf-8 -*-
"""Canonical Knowledge 演进操作（refine / correct / deprecate / supersede /
archive / refresh-review）。

实现 Knowledge Lifecycle 设计 §9（Evolution）与 §10（Freshness）：
  - deprecate：状态 → deprecated，说明原因并保留文件；
  - supersede：新旧双向链接（旧 superseded_by / 新 supersedes），旧知识降为 deprecated；
  - archive：状态 → archived，保留文件；
  - correct / refine：追加 Change Log 记录变更与证据；
  - refresh-review：Freshness 复审——必须提供新验证证据（--evidence），
    只改日期不核验证据的"盖章式复审"被拒绝（KL-T29）；
  - 检查器只提示复审，本脚本由 Agent 在取得证据后执行，不自动改写知识正文。

所有操作都要求：知识必须存在、双写 frontmatter + Change Log、不删除正文。
退出码：0 成功；1 错误；3 条件不满足。
"""
from __future__ import annotations

import argparse
import datetime
import re
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import EXIT_ERROR, EXIT_PAUSED, print_zh, today  # noqa: E402

ACTIONS = ("refine", "correct", "deprecate", "supersede", "archive", "refresh-review")


def find_knowledge(instance: Path, know_id: str) -> Path | None:
    root = instance / "knowledge" / "domains"
    if not root.exists():
        return None
    for md in root.rglob("*.md"):
        if md.name.startswith(know_id + "-") or md.name == f"{know_id}.md":
            return md
    return None


def update_frontmatter(text: str, field: str, value) -> str:
    pattern = rf"^{field}:.*$"
    if re.search(pattern, text, re.M):
        return re.sub(pattern, f"{field}: {value}", text, count=1, flags=re.M)
    return text


def append_change_log(text: str, change: str, evidence: str) -> str:
    line = f"| {today()} | {change} | {evidence} | knowledge_evolve |"
    anchors = ("| 日期 | 变更 | 证据 / 决策 | 操作人 |",
               "| Date | Change | Evidence / Decision | By |")
    for anchor in anchors:
        m = re.search(re.escape(anchor) + r"\n\|[-| ]+\|\n", text)
        if m:
            return text[:m.end()] + line + "\n" + text[m.end():]
        if anchor in text:
            return text.replace(anchor, anchor + "\n" + line, 1)
    return text + f"\n{anchors[0]}\n|---|---|---|---|\n{line}\n"


def set_list_field(text: str, field: str, item: str) -> str:
    m = re.search(rf"^{field}:\s*\[(.*?)\]", text, re.M)
    if m:
        items = [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip()]
    else:
        m2 = re.search(rf"^{field}:\s*\n((?:\s+- .*\n?)+)", text)
        items = [x.strip("- ").strip() for x in m2.group(1).splitlines()] if m2 else []
    if item not in items:
        items.append(item)
    joined = "[" + ", ".join(f"'{i}'" for i in items) + "]"
    if m:
        return re.sub(rf"^{field}:\s*\[.*?\]", f"{field}: {joined}", text, count=1, flags=re.M)
    if m2:
        return re.sub(rf"^{field}:\s*\n(?:\s+- .*\n?)+", f"{field}: {joined}\n", text, count=1, flags=re.M)
    return update_frontmatter(text, field, joined)


def run(args: argparse.Namespace) -> int:
    instance = Path(args.instance).resolve()
    md = find_knowledge(instance, args.id)
    if md is None:
        print_zh(f"[阻断] 未找到 {args.id}（knowledge/domains/ 下）。")
        return EXIT_ERROR
    text = md.read_text(encoding="utf-8")
    evidence = args.evidence or ""

    if args.action in ("deprecate", "archive"):
        if not args.reason:
            print_zh("[暂停] deprecate/archive 必须说明原因（--reason）。")
            return EXIT_PAUSED
        status = "deprecated" if args.action == "deprecate" else "archived"
        text = update_frontmatter(text, "status", status)
        text = update_frontmatter(text, "updated_at", f'"{today()}"')
        text = append_change_log(text, f"status -> {status}：{args.reason}", evidence or "—")
        md.write_text(text, encoding="utf-8", newline="\n")
        print_zh(f"[OK] {args.id} → {status}（原因与文件保留）")
        return 0

    if args.action == "supersede":
        if not args.successor:
            print_zh("[错误] supersede 需要 --successor KNOW-ID")
            return EXIT_ERROR
        new_md = find_knowledge(instance, args.successor)
        if new_md is None:
            print_zh(f"[阻断] 继任知识 {args.successor} 不存在（先创建新知识再建立双向链接）。")
            return EXIT_ERROR
        # 双向链接
        text = set_list_field(text, "superseded_by", args.successor)
        text = update_frontmatter(text, "status", "deprecated")
        text = update_frontmatter(text, "updated_at", f'"{today()}"')
        text = append_change_log(text, f"superseded_by {args.successor}", evidence or "supersede")
        md.write_text(text, encoding="utf-8", newline="\n")
        new_text = new_md.read_text(encoding="utf-8")
        new_text = set_list_field(new_text, "supersedes", args.id)
        new_text = append_change_log(new_text, f"supersedes {args.id}", evidence or "supersede")
        new_md.write_text(new_text, encoding="utf-8", newline="\n")
        print_zh(f"[OK] {args.id} superseded_by {args.successor}（双向链接已建立，旧知识降为 deprecated）")
        return 0

    if args.action in ("refine", "correct"):
        if not evidence:
            print_zh("[暂停] refine/correct 必须提供 --evidence（变更依据）。")
            return EXIT_PAUSED
        text = update_frontmatter(text, "updated_at", f'"{today()}"')
        text = append_change_log(text, f"{args.action}：{args.note or '内容修订'}", evidence)
        md.write_text(text, encoding="utf-8", newline="\n")
        print_zh(f"[OK] {args.id} {args.action} 已记录（正文由 Agent 按证据修订，本操作留痕）")
        return 0

    if args.action == "refresh-review":
        # Freshness 复审：必须提供新验证证据；只改日期不核验 → 拒绝（KL-T29）
        if not evidence:
            print_zh("[暂停] 拒绝盖章式复审：refresh-review 必须提供 --evidence（本轮核验证据）。")
            return EXIT_PAUSED
        interval = re.search(r"^review_interval_days:\s*(\d+)", text, re.M)
        days = int(interval.group(1)) if interval else args.interval_days or 90
        new_after = (datetime.date.fromisoformat(today())
                     + datetime.timedelta(days=days)).isoformat()
        text = update_frontmatter(text, "verified_at", f'"{today()}"')
        text = update_frontmatter(text, "review_after", f'"{new_after}"')
        text = update_frontmatter(text, "updated_at", f'"{today()}"')
        text = append_change_log(text, "review passed（Freshness 复核通过）", evidence)
        md.write_text(text, encoding="utf-8", newline="\n")
        print_zh(f"[OK] {args.id} 复审通过：review_after → {new_after}（证据已留痕）")
        return 0

    print_zh(f"[错误] --action 仅支持 {ACTIONS}")
    return EXIT_ERROR


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS Canonical Knowledge 演进操作")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--id", required=True, help="KNOW-ID")
    ap.add_argument("--action", required=True, choices=ACTIONS)
    ap.add_argument("--reason", help="deprecate/archive 原因")
    ap.add_argument("--successor", help="supersede 继任 KNOW-ID")
    ap.add_argument("--evidence", help="变更/复审证据（refresh-review 必填）")
    ap.add_argument("--note", default="", help="refine/correct 备注")
    ap.add_argument("--interval-days", type=int, help="refresh-review 无既有周期时的复审间隔")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
