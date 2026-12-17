# -*- coding: utf-8 -*-
"""Knowledge Lifecycle 校验器（只读提示，不擅自改写知识）。

子命令：
  canonical   校验 knowledge/domains/**/*.md Frontmatter（knowledge.schema.json
              + verified 门禁 + Freshness + 来源锚点复核状态）
  candidates  校验 knowledge/candidates/*.md（无 Frontmatter、三态、Related/Source、
              引用真实性）
  duplicates  检测同一 domain 下 active Canonical 的潜在 Owner 冲突（交 Owner 裁决）
  search      按 keyword 检索 Canonical Frontmatter（中英关键词同文档命中）

规则来源：Knowledge Lifecycle 设计 v0.2 §4/§6/§9/§10；BASELINE §5。
退出码：0 无问题；1 存在 Failed（提示仅供复核，脚本不改写任何文件）。
"""
from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pks_bootstrap_common import (  # noqa: E402
    load_schema, load_yaml, print_zh, validate_against,
)

CANDIDATE_STATES = ("proposed", "promoted", "rejected")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_frontmatter(md: Path) -> tuple[dict | None, str]:
    text = md.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return None, text
    try:
        import yaml
        return yaml.safe_load(m.group(1)), text[m.end():]
    except Exception:
        return None, text


def iter_canonical(instance: Path):
    root = instance / "knowledge" / "domains"
    if not root.exists():
        return
    for md in sorted(root.rglob("*.md")):
        yield md


def iter_candidates(instance: Path):
    root = instance / "knowledge" / "candidates"
    if not root.exists():
        return
    for md in sorted(root.glob("*.md")):
        yield md


def git_changed_since(repo: Path, anchor: str) -> str:
    """返回 'changed' / 'unchanged' / 'unverifiable'（绝不静默 PASS）。"""
    try:
        r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", anchor],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return "unverifiable"
        n = subprocess.run(["git", "-C", str(repo), "log", "--oneline", f"{anchor}..HEAD"],
                           capture_output=True, text=True)
        return "changed" if n.stdout.strip() else "unchanged"
    except Exception:
        return "unverifiable"


def cmd_canonical(instance: Path, today: str, check_anchor: bool) -> int:
    failures = 0
    found = 0
    for md in iter_canonical(instance):
        found += 1
        rel = md.relative_to(instance).as_posix()
        fm, _ = parse_frontmatter(md)
        if fm is None:
            print_zh(f"[Failed] {rel}: Frontmatter 缺失或不可解析")
            failures += 1
            continue
        errs = validate_against(fm, "knowledge.schema.json")
        if errs:
            print_zh(f"[Failed] {rel}: {'; '.join(errs[:3])}")
            failures += 1
            continue
        # verified 门禁（schema 已含 required；此处做一致性）
        if fm.get("verification") == "verified":
            vi, ra, ri = fm.get("verified_at"), fm.get("review_after"), fm.get("review_interval_days")
            if DATE_RE.match(str(vi)) and DATE_RE.match(str(ra)) and isinstance(ri, int):
                expected = (datetime.date.fromisoformat(vi)
                            + datetime.timedelta(days=ri)).isoformat()
                if expected != ra:
                    print_zh(f"[Failed] {rel}: review_after({ra}) != verified_at+interval({expected})")
                    failures += 1
                    continue
                if ra < today:
                    print_zh(f"[Review] {rel}: Freshness 过期（review_after={ra}）→ 提示复审，不自动改写")
                # 来源锚点复核（KL-T25/T28）
                if check_anchor:
                    cfg_path = instance / ".pks" / "config.yaml"
                    if cfg_path.exists():
                        cfg = load_yaml(cfg_path)
                        repos = cfg.get("repositories", {})
                        anchor_changed = False
                        unverifiable = False
                        for src in fm.get("source") or []:
                            if not isinstance(src, dict):
                                continue
                            rid = src.get("repository_id")
                            anchor = src.get("commit")
                            if not anchor:
                                probe = str(src.get("locator") or "") + str(src.get("note") or "")
                                m = re.search(r"commit:([0-9a-f]{6,40})", probe)
                                anchor = m.group(1) if m else None
                            if anchor and rid in repos:
                                repo = instance / repos[rid]["path"]
                                status = git_changed_since(repo, str(anchor))
                                if status == "changed":
                                    anchor_changed = True
                                elif status == "unverifiable":
                                    unverifiable = True
                        if anchor_changed:
                            print_zh(f"[Review] {rel}: 来源锚点后源码已变化 → 进入复核，不自动改写")
                        elif unverifiable:
                            print_zh(f"[Failed] {rel}: Git 来源不可访问 → unverifiable（不能静默 PASS）")
                            failures += 1
            else:
                print_zh(f"[Failed] {rel}: verified 缺少 verified_at/review_after/review_interval_days")
                failures += 1
                continue
        else:
            for k in ("verified_at", "review_after", "review_interval_days"):
                if fm.get(k) not in (None, "null"):
                    print_zh(f"[Failed] {rel}: 非 verified 知识不应携带 {k}")
                    failures += 1
                    continue
    if found == 0:
        print_zh("[Info] 未发现 Canonical Knowledge（knowledge/domains/ 为空或不存在——按需创建，不算失败）")
    print_zh(f"CANONICAL CHECK: {found} files | failures: {failures}")
    return 0 if failures == 0 else 1


def cmd_candidates(instance: Path) -> int:
    """Candidate 校验：无 Frontmatter、仅三态、Related/Source 非空、引用真实。"""
    failures = 0
    found = 0
    for md in iter_candidates(instance):
        found += 1
        rel = md.relative_to(instance).as_posix()
        text = md.read_text(encoding="utf-8")
        fm, _ = parse_frontmatter(md)
        if fm is not None:
            print_zh(f"[Failed] {rel}: Candidate 添加了 YAML Frontmatter——不得被 Canonical 校验器识别")
            failures += 1
            continue
        m = re.search(r"^\|\s*Status\s*\|\s*([A-Za-z_]+)\s*\|", text, re.M)
        status = m.group(1).lower() if m else None
        if status not in CANDIDATE_STATES:
            print_zh(f"[Failed] {rel}: Status={status} 非法——Candidate 仅允许 {CANDIDATE_STATES}")
            failures += 1
            continue
        rel_row = re.search(r"^\|\s*Related\s*\|\s*(.*?)\s*\|\s*$", text, re.M | re.S)
        related = (rel_row.group(1) if rel_row else "").strip()
        if not related or related in ("—", "-"):
            print_zh(f"[Failed] {rel}: Related 为空——至少关联一个可定位对象")
            failures += 1
            continue
        src_row = re.search(r"^\|\s*Source\s*\|\s*(.*?)\s*\|\s*$", text, re.M | re.S)
        if not src_row or not src_row.group(1).strip() or src_row.group(1).strip() in ("—", "-"):
            print_zh(f"[Failed] {rel}: Source 为空——必须记录真实来源")
            failures += 1
            continue
        # 引用真实性：Related 中出现的 BUG-/FEAT-/KNOW- ID 必须存在于实例记录中
        for ref in re.findall(r"(BUG|FEAT|KNOW|KC)-[A-Z][A-Z0-9]*-\d{3,}", related):
            full = re.search(rf"{ref}-[A-Z][A-Z0-9]*-\d{{3,}}", related)
            if not full:
                continue
            ident = full.group(0)
            exists = any(ident in p.name for p in (instance / "work").rglob("*")) if (instance / "work").exists() else False
            exists = exists or any(ident in c.name for c in iter_candidates(instance)) or \
                any(ident in p.name for p in iter_canonical(instance))
            if not exists:
                print_zh(f"[Failed] {rel}: Related 引用不存在的记录 {ident}（不得虚构 ID）")
                failures += 1
    if found == 0:
        print_zh("[Info] 未发现 Candidate（knowledge/candidates/ 为空或不存在）")
    print_zh(f"CANDIDATE CHECK: {found} files | failures: {failures}")
    return 0 if failures == 0 else 1


def cmd_duplicates(instance: Path) -> int:
    """同一 domain 内 active Canonical 的潜在 Owner 冲突 → 交 Owner 裁决。"""
    by_domain: dict[str, list] = {}
    for md in iter_canonical(instance):
        fm, _ = parse_frontmatter(md)
        if not fm or fm.get("status") != "active":
            continue
        by_domain.setdefault(fm.get("domain", ""), []).append((md, fm))
    conflicts = 0
    for domain, items in sorted(by_domain.items()):
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (fa, ma), (fb, mb) = items[i], items[j]
                ka = set(map(str.lower, ma.get("keywords") or [])) | {ma.get("title", "").lower()}
                kb = set(map(str.lower, mb.get("keywords") or [])) | {mb.get("title", "").lower()}
                overlap = ka & kb - {""}
                if overlap:
                    conflicts += 1
                    print_zh(f"[Conflict] {domain}: {fa.name} 与 {fb.name} 关键词重叠 {sorted(overlap)[:3]}"
                             f" → 交 Owner 裁决，不自动合并")
    print_zh(f"DUPLICATE CHECK: conflicts: {conflicts}")
    return 0 if conflicts == 0 else 1


def cmd_search(instance: Path, keyword: str) -> int:
    """按关键词检索 Canonical Frontmatter（中英同文档命中，KL-T36）。"""
    hits = 0
    kw = keyword.lower()
    for md in iter_canonical(instance):
        fm, _ = parse_frontmatter(md)
        if not fm:
            continue
        hay = " ".join(map(str, fm.get("keywords") or [])) + " " + str(fm.get("title", ""))
        if kw in hay.lower():
            hits += 1
            print_zh(f"[Hit] {md.relative_to(instance).as_posix()} "
                     f"keywords={fm.get('keywords')}（同一权威文档命中中英任一词）")
    print_zh(f"SEARCH '{keyword}': {hits} hits")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS Knowledge Lifecycle 校验器（只读）")
    ap.add_argument("command", choices=["canonical", "candidates", "duplicates", "search"])
    ap.add_argument("--instance", required=True)
    ap.add_argument("--keyword", help="search 子命令的关键词")
    ap.add_argument("--check-anchor", action="store_true",
                    help="canonical 校验时复核来源 commit 锚点后的源码变化")
    args = ap.parse_args(argv)
    instance = Path(args.instance).resolve()
    today = datetime.date.today().isoformat()
    try:
        if args.command == "canonical":
            return cmd_canonical(instance, today, args.check_anchor)
        if args.command == "candidates":
            return cmd_candidates(instance)
        if args.command == "duplicates":
            return cmd_duplicates(instance)
        if args.command == "search":
            return cmd_search(instance, args.keyword or "")
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e}")
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
