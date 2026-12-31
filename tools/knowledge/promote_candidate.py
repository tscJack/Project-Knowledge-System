# -*- coding: utf-8 -*-
"""Candidate → Canonical 处置执行器（Merge 默认 / Promote 例外 / Reject 保留）。

实现 Knowledge Lifecycle 设计 §6.6–§6.9 与 BASELINE §5：
  - 敏感政策门禁：business_rule / security / data / deployment / contract 需 --authorized；
  - 来源冲突禁止晋升；
  - 事务顺序：先成功写入 Canonical（并提交），成功后才把 Candidate 状态置为
    promoted（写入失败或尚无 commit → 保持 proposed）；
  - Merge 默认（更新现有 Owner）；Promote 仅在无现有 Owner 承载时新建；
  - Reject 写明理由并保留文件，不删除、不移动。

用法：
  python tools/knowledge/promote_candidate.py --instance <实例根> --candidate KC-...-slug.md \
      --action merge   --target KNOW-...  [--kind security --authorized] [--simulate-write-failure]
  python tools/knowledge/promote_candidate.py --instance <实例根> --candidate KC-...-slug.md \
      --action promote --domain backend [--kind ... --authorized] [--simulate-write-failure]
  python tools/knowledge/promote_candidate.py --instance <实例根> --candidate KC-...-slug.md \
      --action reject --reason "..."

退出码：0 成功；3 条件不满足（保持 proposed）；4 阻断；1 错误。
"""
from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, EXIT_PAUSED, exclusive_write_text, print_zh, today,
)

KNOWLEDGE_TEMPLATE = PRODUCT_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "KNOWLEDGE-TEMPLATE.md"
CANDIDATE_STATES = ("proposed", "promoted", "rejected")
SENSITIVE_KINDS = ("business_rule", "security", "data", "deployment", "contract")


def read_candidate(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if re.match(r"^---\s*\n", text):
        raise ValueError("Candidate 不得携带 YAML Frontmatter")
    def row(label):
        m = re.search(rf"^\|\s*{label}\s*\|\s*(.*?)\s*\|\s*$", text, re.M | re.S)
        return (m.group(1).strip() if m else "")
    status_m = re.search(r"^\|\s*Status\s*\|\s*([A-Za-z_]+)\s*\|", text, re.M)
    claim = re.search(r"^## (?:主张与复用价值|Claim and Reuse Value)[ \t]*\n+- (?:知识主张|Knowledge claim)：(.*)$",
                      text, re.M)
    return {
        "text": text,
        "status": status_m.group(1).lower() if status_m else None,
        "kc_id": re.search(r"^#\s*(KC-[A-Z][A-Z0-9]*-\d{3,})", text, re.M),
        "claim": claim.group(1).strip() if claim else "",
        "source": row("Source"),
        "related": row("Related"),
    }


def set_status(text: str, new_status: str, note: str) -> str:
    """更新 Status 行并追加 Change Log；不改写其他内容。"""
    text = re.sub(r"^(\|\s*Status\s*\|\s*)[A-Za-z_]+(\s*\|)",
                  rf"\g<1>{new_status}\g<2>", text, count=1, flags=re.M)
    log_line = f"| {today()} | status -> {new_status}（{note}） | script |"
    headers = ("| 日期 | 变更 | 证据 / 决策 | 操作人 |",
               "| 日期 | Change | Evidence / Decision | By |")
    for header in headers:
        m = re.search(re.escape(header) + r"\n\|[-| ]+\|\n", text)
        if m:
            return text[:m.end()] + log_line + "\n" + text[m.end():]
    return text + f"\n{headers[0]}\n|---|---|---|---|\n{log_line}\n"


def git_commit(instance: Path, message: str) -> str | None:
    """实例为 Git 仓库时提交本次写入，返回短 hash；否则返回 None（候选保持 proposed）。"""
    if not (instance / ".git").exists():
        return None
    subprocess.run(["git", "-C", str(instance), "add", "-A"], capture_output=True)
    r = subprocess.run(["git", "-C", str(instance), "-c", "user.name=pks-lifecycle",
                        "-c", "user.email=pks@local", "commit", "-qm", message],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    h = subprocess.run(["git", "-C", str(instance), "rev-parse", "--short", "HEAD"],
                       capture_output=True, text=True)
    return h.stdout.strip() or None


def extract_claim_body(cand: dict) -> str:
    claim = cand["claim"] or "（未填写主张）"
    source = cand["source"] or "（未记录来源）"
    return f"- 主张：{claim}\n- 来源：{source}\n- 关联：{cand['related'] or '—'}"


def run(args: argparse.Namespace) -> int:
    instance = Path(args.instance).resolve()
    cand_path = instance / "knowledge" / "candidates" / args.candidate
    if not cand_path.exists():
        print_zh(f"[阻断] Candidate 文件不存在：{cand_path}")
        return EXIT_BLOCKED
    cand = read_candidate(cand_path)
    kc_id = cand["kc_id"].group(1) if cand["kc_id"] else args.candidate
    if cand["status"] not in ("proposed",):
        print_zh(f"[暂停] Candidate 当前状态 {cand['status']}：仅 proposed 可执行处置。")
        return EXIT_PAUSED
    if cand["status"] not in CANDIDATE_STATES:
        return EXIT_BLOCKED

    if args.action == "reject":
        text = set_status(cand["text"], "rejected", args.reason[:60])
        cand_path.write_text(text, encoding="utf-8", newline="\n")
        print_zh(f"[OK] {kc_id} → rejected（文件与理由保留，不删除不移动）")
        return 0

    # 敏感政策门禁 + 来源冲突门禁（批准是事件，未落盘保持 proposed）
    if args.kind and args.kind in SENSITIVE_KINDS and not args.authorized:
        print_zh(f"[暂停] {args.kind} 类知识需 Owner / 用户明确授权（--authorized）；未批准不写正式政策。")
        return EXIT_PAUSED
    if args.source_conflict:
        print_zh("[暂停] 来源存在实质冲突：禁止晋升，先交 Owner 裁决。")
        return EXIT_PAUSED
    if args.kind and args.kind not in SENSITIVE_KINDS:
        print_zh(f"[错误] --kind 仅支持 {SENSITIVE_KINDS}")
        return EXIT_ERROR

    claim_body = extract_claim_body(cand)

    # ---- 事务：先写 Canonical，成功并 commit 后才置 promoted ----
    write_ok = False
    target_rel = None
    commit = None
    if args.action == "merge":
        target = None
        for md in (instance / "knowledge" / "domains").rglob("*.md") if (instance / "knowledge" / "domains").exists() else []:
            if args.target in md.name or args.target == read_candidate_id(md):
                target = md
                break
        if target is None:
            print_zh(f"[暂停] 未找到目标 Canonical Owner {args.target}：Merge 需现有 Owner；新建请用 --action promote。")
            return EXIT_PAUSED
        if args.simulate_write_failure:
            print_zh("[模拟] Canonical 写入失败（--simulate-write-failure）。")
        else:
            section = (f"\n## 合并自 {kc_id}（{today()}）\n\n{claim_body}\n\n"
                       f"> 来源 Candidate：{kc_id}（Merge 默认路径；已有 Owner 承载，未新建文档）\n")
            with open(target, "a", encoding="utf-8", newline="\n") as f:
                f.write(section)
            write_ok = True
            target_rel = target.relative_to(instance).as_posix()
    elif args.action == "promote":
        if args.simulate_write_failure:
            print_zh("[模拟] Canonical 写入失败（--simulate-write-failure）。")
        else:
            domain_dir = instance / "knowledge" / "domains" / args.domain
            domain_dir.mkdir(parents=True, exist_ok=True)
            # 复用 next_id 的序号规则：扫描最大序号 + 独占创建
            from pks_bootstrap_common import load_yaml
            profile = load_yaml(instance / "project" / "PROFILE.yaml")
            code = profile["project"]["id"].replace("-", "").upper()
            if not ("A" <= code[0] <= "Z"):
                code = "P" + code
            existing = [int(m.group(1)) for f in domain_dir.glob("KNOW-*")
                        for m in [re.search(r"KNOW-[A-Z][A-Z0-9]*-(\d{3,})", f.name)] if m]
            seq = (max(existing) + 1) if existing else 1
            know_id = f"KNOW-{code}-{seq:03d}"
            target = domain_dir / f"{know_id}-{args.slug}.md"
            content = build_know_file(know_id, args.title, args.domain, args.kind, cand, claim_body)
            if exclusive_write_text(target, content):
                write_ok = True
                target_rel = target.relative_to(instance).as_posix()
            else:
                print_zh(f"[暂停] 目标文件已存在（独占创建失败）：{target.name}；重新扫描序号后重试。")
                return EXIT_PAUSED
    else:
        print_zh(f"[错误] --action 仅支持 merge/promote/reject")
        return EXIT_ERROR

    if not write_ok:
        print_zh("[状态] Canonical 写入未成功：Candidate 保持 proposed（不改状态）。")
        return EXIT_PAUSED

    commit = git_commit(instance, f"knowledge: {args.action} {kc_id} -> {target_rel}")
    if commit is None:
        print_zh("[状态] 尚无 commit（实例非 Git 仓库或提交失败）：Candidate 保持 proposed。")
        return EXIT_PAUSED

    # ---- 写入成功 + 已提交 → 才置 promoted ----
    text = set_status(cand["text"], "promoted", f"{args.action} -> {target_rel} @ {commit}")
    for label in ("Canonical 目标及精确插入/更新位置", "Canonical target and exact insertion/update location"):
        text = text.replace(f"{label}：TBD", f"{label}：{target_rel}")
    for label in ("晋升结果", "Promotion result"):
        text = text.replace(f"{label}：pending", f"{label}：{target_rel} + commit {commit}")
    if "晋升结果" not in text and "Promotion result" not in text:
        text += f"\n- 晋升结果：{target_rel} + commit {commit}\n"
    cand_path.write_text(text, encoding="utf-8", newline="\n")
    print_zh(f"[OK] {kc_id} → promoted（{args.action} -> {target_rel}，commit {commit}）。")
    return 0


def read_candidate_id(md: Path) -> str | None:
    m = re.search(r"^id:\s*(KNOW-[A-Z][A-Z0-9]*-\d{3,})", md.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def build_know_file(know_id: str, title: str, domain: str, kind: str,
                    cand: dict, claim_body: str) -> str:
    tpl = KNOWLEDGE_TEMPLATE.read_text(encoding="utf-8") if KNOWLEDGE_TEMPLATE.exists() else ""
    content = tpl or "# {title}\n"
    content = re.sub(r"^id:\s*KNOW-MYAPP-001\s*$", f"id: {know_id}", content, count=1, flags=re.M)
    content = content.replace('title: "知识标题"', f'title: "{title or cand["claim"][:40]}"')
    content = re.sub(r"^created_at:.*$", f'created_at: "{today()}"', content, count=1, flags=re.M)
    content = re.sub(r"^updated_at:.*$", f'updated_at: "{today()}"', content, count=1, flags=re.M)
    content = re.sub(r"^domain:.*$", f"domain: {domain}", content, count=1, flags=re.M)
    content = re.sub(r"^type:.*$", f"type: {kind or 'implementation'}", content, count=1, flags=re.M)
    heading = f"# {title or cand['claim'][:40]}"
    content = re.sub(r"^# 知识标题$", heading, content, count=1, flags=re.M)
    summary_value = cand["claim"] or "（见详情）"
    details_value = claim_body
    source_line = f"- {cand['source']}\n- 候选来源：{cand['kc_id'].group(1) if cand['kc_id'] else ''}"
    for old, new in (
        ("## Summary\n用一句简体中文说明可复用主张。", f"## 概述\n{summary_value}"),
        ("## 概述\n用一句简体中文说明可复用主张。", f"## 概述\n{summary_value}"),
        ("## Details\n描述事实、条件、边界和可操作说明。", f"## 详情\n{details_value}"),
        ("## 详情\n描述事实、条件、边界和可操作说明。", f"## 详情\n{details_value}"),
        ("## Evidence\n- 证据路径、提交、测试或用户确认范围。", f"## 证据\n{source_line}"),
        ("## 证据\n- 证据路径、提交、测试或用户确认范围。", f"## 证据\n{source_line}"),
    ):
        if old in content:
            content = content.replace(old, new)
    return content


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS Candidate 处置执行器（事务性 promote/merge/reject）")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--candidate", required=True, help="knowledge/candidates/ 下的文件名")
    ap.add_argument("--action", required=True, choices=["merge", "promote", "reject"])
    ap.add_argument("--target", help="merge 目标 Canonical ID（KNOW-...）")
    ap.add_argument("--domain", help="promote 时的新知识域 ID")
    ap.add_argument("--slug", default="from-candidate", help="promote 时文件名短标题")
    ap.add_argument("--title", default="", help="promote 时知识标题")
    ap.add_argument("--kind", choices=SENSITIVE_KINDS, help="知识类型（敏感类型触发授权门禁）")
    ap.add_argument("--authorized", action="store_true", help="已取得 Owner / 用户明确授权")
    ap.add_argument("--source-conflict", action="store_true", help="来源存在实质冲突（禁止晋升）")
    ap.add_argument("--reason", default="主张被证伪或无复用价值", help="reject 理由")
    ap.add_argument("--simulate-write-failure", action="store_true",
                    help="测试用：模拟 Canonical 写入失败，验证状态保持 proposed")
    args = ap.parse_args(argv)
    if args.action == "merge" and not args.target:
        print_zh("[错误] merge 需要 --target KNOW-ID")
        return EXIT_ERROR
    if args.action == "promote" and not args.domain:
        print_zh("[错误] promote 需要 --domain")
        return EXIT_ERROR
    try:
        return run(args)
    except ValueError as e:
        print_zh(f"[错误] {e}")
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
