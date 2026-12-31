# -*- coding: utf-8 -*-
"""Knowledge Closeout（BUG / Feature 收尾知识处置决策）。

实现 Knowledge Lifecycle 设计 §2/§6 的处置决策树（直接回写优先）：
  1. 无新增可复用知识          → no_new_reusable_knowledge
  2. 来源实质冲突              → conflict_pending（禁止晋升）
  3. 已有唯一 Canonical Owner  → merge_existing（不复制、不新建文档）
  4. 敏感政策未授权            → approval_required（未批准不写正式政策）
  5. 直接回写四条件全部满足    → canonical_updated（不建 Candidate）
  6. Candidate 四项准入全满足  → candidate_proposed（直接回写条件不满足时）
  7. 其余                      → no_candidate / no_new_reusable_knowledge

普通简单任务不强制调用本工具；生产 P0/P1、复杂多根因、用户要求沉淀时必须给出处置结论。
本脚本只输出处置结论与依据，不直接写知识文件（写入由 Agent 按结论执行，
Candidate→Canonical 的晋升使用 promote_candidate.py）。

用法：
  python tools/knowledge/knowledge_closeout.py --finding "发现描述" \
      [--reusable] [--claim-clear] [--reuse-value] [--cannot-enter-canonical]
      [--not-duplicate] [--evidence-complete] [--scope-clear] [--owner-unique]
      [--no-new-policy] [--duplicate-canonical KNOW-...] [--source-conflict]
      [--sensitive-kind business_rule|security|data|deployment|contract]
      [--authorized] [--invented-source]

退出码：0 成功（输出 JSON 结论）；1 参数错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import print_zh  # noqa: E402

SENSITIVE_KINDS = ("business_rule", "security", "data", "deployment", "contract")


def decide(a: argparse.Namespace) -> dict:
    # 0. 来源真实性：虚构来源直接拒绝创建
    if a.invented_source:
        return {"disposition": "no_invented_id",
                "rationale": "引用了不存在的记录 ID；必须使用真实 Source Path 并说明"}

    # 1. 无新增可复用知识（普通小任务默认路径，不过度捕获）
    if not a.reusable:
        return {"disposition": "no_new_reusable_knowledge",
                "rationale": "检查后没有新增值得跨任务复用的知识"}

    # 2. 来源实质冲突：禁止晋升，交 Owner 裁决
    if a.source_conflict:
        return {"disposition": "conflict_pending",
                "rationale": "两个可信来源存在实质冲突；记录冲突并交 Owner 裁决，禁止晋升"}

    # 3. 直接回写优先：先查 Canonical Owner（查重在前）
    if a.duplicate_canonical:
        return {"disposition": "merge_existing",
                "rationale": f"主张已存在于 Canonical Owner {a.duplicate_canonical}；直接更新，不复制、不新建文档"}

    # 4. 敏感政策写入需要 Owner / 用户明确授权
    if a.sensitive_kind and not a.authorized:
        return {"disposition": "approval_required",
                "rationale": f"变更 {a.sensitive_kind} 类规则需 Owner / 用户明确授权；未批准不写正式政策"}

    # 5. 直接回写四条件全部满足 → canonical_updated（不创建 Candidate）
    if a.evidence_complete and a.scope_clear and a.owner_unique and a.no_new_policy:
        return {"disposition": "canonical_updated",
                "rationale": "证据充分、范围明确、Owner 唯一且不引入新政策：直接更新 Canonical Owner"}

    # 6. Candidate 四项准入全满足 → candidate_proposed
    if a.claim_clear and a.reuse_value and a.cannot_enter_canonical and a.not_duplicate:
        return {"disposition": "candidate_proposed",
                "rationale": "主张清晰、有跨任务复用价值、暂时不能进入 Canonical、非重复副本：创建 Candidate（状态 proposed）"}

    # 7. 其余：不满足准入 → 不创建
    missing = [name for name, ok in (("主张清晰", a.claim_clear), ("复用价值", a.reuse_value),
                                     ("暂不能入 Canonical", a.cannot_enter_canonical),
                                     ("非重复", a.not_duplicate)) if not ok]
    return {"disposition": "no_candidate",
            "rationale": f"Candidate 准入不满足（缺：{'、'.join(missing) or '条件'}）；不创建知识文件"}


def decide_from_workflow_args(args) -> dict:
    """把 BUG / Feature 共用的 CLI 参数映射到统一 Closeout 决策输入。"""
    decision_args = argparse.Namespace(
        finding=args.finding,
        reusable=args.reusable,
        claim_clear=args.claim_clear,
        reuse_value=args.reuse_value,
        cannot_enter_canonical=args.cannot_enter_canonical,
        not_duplicate=not args.duplicate_canonical,
        evidence_complete=args.evidence_complete,
        scope_clear=args.scope_clear,
        owner_unique=args.owner_unique,
        no_new_policy=args.no_new_policy,
        duplicate_canonical=args.duplicate_canonical,
        source_conflict=args.source_conflict,
        sensitive_kind=args.sensitive_kind,
        authorized=args.authorized,
        invented_source=False,
    )
    return decide(decision_args)



def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS Knowledge Closeout 处置决策（只输出结论）")
    ap.add_argument("--finding", required=True, help="本次发现的简要描述")
    ap.add_argument("--reusable", action="store_true", help="存在跨任务可复用内容")
    ap.add_argument("--claim-clear", action="store_true", help="主张清晰")
    ap.add_argument("--reuse-value", action="store_true", help="跨任务复用价值明确")
    ap.add_argument("--cannot-enter-canonical", action="store_true",
                    help="暂时不能进入 Canonical（证据待补/Owner 待确认等）")
    ap.add_argument("--not-duplicate", action="store_true", help="查重后非重复副本")
    ap.add_argument("--evidence-complete", action="store_true", help="直接回写条件：证据充分")
    ap.add_argument("--scope-clear", action="store_true", help="直接回写条件：范围明确")
    ap.add_argument("--owner-unique", action="store_true", help="直接回写条件：Owner 唯一")
    ap.add_argument("--no-new-policy", action="store_true", help="直接回写条件：不引入新政策")
    ap.add_argument("--duplicate-canonical", metavar="KNOW-ID",
                    help="查重发现的现有 Canonical Owner（直接回写优先）")
    ap.add_argument("--source-conflict", action="store_true", help="来源存在实质冲突")
    ap.add_argument("--sensitive-kind", choices=SENSITIVE_KINDS, help="涉及敏感政策类型")
    ap.add_argument("--authorized", action="store_true", help="已取得 Owner / 用户明确授权")
    ap.add_argument("--invented-source", action="store_true", help="发现引用了不存在的记录 ID")
    args = ap.parse_args(argv)
    result = decide(args)
    result["finding"] = args.finding[:120]
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print_zh(f"处置结论：{result['disposition']}（BUG/Feature 记录只引用本结论与知识 ID/路径，不复制正文）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
