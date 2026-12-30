# -*- coding: utf-8 -*-
"""Feature Workflow（功能需求与交付工作流）。

实现 Feature Workflow 设计 v0.2 §2（准入分流）、§4（生命周期状态机）、§5（F-01～F-10）、
§6（Lightweight / Cross-component）：
  - FEATURE.md 是唯一业务意图/Scope/Acceptance 来源；TASKS.md Frontmatter 是唯一 Task 数据源；
  - 生命周期：draft → discovery → designed → ready → in_development → (integrating) →
    acceptance_testing → verified → released → archived；旁路 cancelled；
  - Ready Gate：验收标准可测试 + Task 五要素齐全 + 依赖无环 + 共享 Contract 已确认；
  - Verified Gate：全部强制 AC Passed + 真实 Integration Passed（如适用）+ 无未接受 P0/P1 BUG
    + 契约/知识处置完成；archived 不改 verification；
  - Scope Change：spec_version 递增 + 影响分析 + 重新确认；禁止静默改验收标准；
  - Integration：单文件追加轮次；静态检查不能标 Passed；Not Run/Blocked 不能证明 Verified；
  - Closeout 复用统一 Knowledge Closeout；ACTIVE-FEATURES 投影可由 Checker 校验一致性。

正文简体中文；枚举/字段/锚点英文。退出码：0 成功；3 条件不满足；4 阻断；1 错误。
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, EXIT_PAUSED, load_yaml, print_zh, today, validate_against,
)
from bug_workflow import sensitive_scan  # noqa: E402

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
FEATURES_DIR = "work/features"
ALLOWED = {
    "draft": {"discovery", "cancelled"},
    "discovery": {"designed", "cancelled"},
    "designed": {"ready", "discovery", "cancelled"},
    "ready": {"in_development", "designed", "cancelled"},
    "in_development": {"integrating", "acceptance_testing", "designed", "ready", "cancelled"},
    "integrating": {"acceptance_testing", "in_development", "cancelled"},
    "acceptance_testing": {"verified", "in_development", "cancelled"},
    "verified": {"released", "acceptance_testing", "cancelled"},
    "released": {"archived", "acceptance_testing"},
    "archived": {"archived"},
    "cancelled": {"cancelled"},
}
ACTIVE_LIFECYCLES = {"draft", "discovery", "designed", "ready", "in_development",
                     "integrating", "acceptance_testing", "verified", "released"}


# ---------- 文件解析 ----------

def split_md(text: str) -> tuple[dict, str, str]:
    """返回 (frontmatter_dict, frontmatter_raw_yaml, body)。"""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}, "", text
    return load_yaml_from(m.group(1)), m.group(1), text[m.end():]


def load_yaml_from(text: str):
    import yaml
    return yaml.safe_load(text)


def dump_yaml(data) -> str:
    import yaml
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def save_md(path: Path, fm: dict, body: str) -> None:
    path.write_text(f"---\n{dump_yaml(fm)}---\n{body}", encoding="utf-8", newline="\n")


def feature_dirs(instance: Path) -> list[Path]:
    d = instance / FEATURES_DIR
    return sorted([p for p in d.iterdir() if p.is_dir() and p.name.startswith("FEAT-")]) if d.exists() else []


def find_feature(instance: Path, feat_id: str) -> Path | None:
    for d in feature_dirs(instance):
        if d.name.startswith(feat_id + "-") or d.name == feat_id:
            return d
    return None


def load_feature(feat_dir: Path) -> tuple[dict, str]:
    fm, _, body = split_md((feat_dir / "FEATURE.md").read_text(encoding="utf-8"))
    return fm, body


def load_tasks(feat_dir: Path) -> tuple[dict, str]:
    text = (feat_dir / "TASKS.md").read_text(encoding="utf-8")
    fm, _, body = split_md(text)
    return fm, body


def save_tasks(feat_dir: Path, fm: dict, body: str) -> None:
    save_md(feat_dir / "TASKS.md", fm, body)


def append_cl(text: str, note: str, heading: str = "工作流变更记录") -> str:
    line = f"| {today()} | {note} |"
    anchor = "| 日期 | 变更 |"
    m = re.search(re.escape(anchor) + r"[^\n]*\n\|[-| ]+\|\n", text)
    if m:
        return text[:m.end()] + line + "\n" + text[m.end():]
    for h in (heading, "Workflow log", "Workflow change log"):
        hm = re.search(rf"^## {re.escape(h)}[^\n]*$", text, re.M)
        if hm:
            table = f"\n\n| 日期 | 变更 |\n|---|---|\n{line}\n"
            return text[:hm.end()] + table + text[hm.end():]
    return text.rstrip() + f"\n\n## {heading}\n\n| 日期 | 变更 |\n|---|---|\n{line}\n"


def _md_section(body: str, *headings: str):
    """定位 `## <heading>` 章节正文（至下一个 `## ` 或文末）；支持中文标题与历史英文标题。"""
    for heading in headings:
        m = re.search(rf"^## {re.escape(heading)}[ \t]*\n(.*?)(?=^## |\Z)",
                      body, re.S | re.M)
        if m:
            return m
    return None


def _md_section_loose(body: str, *prefixes: str):
    """定位带条件后缀的 `## <prefix>…` 章节（中英文标题均可）。"""
    for prefix in prefixes:
        m = re.search(rf"^## {re.escape(prefix)}[^\n]*\n(.*?)(?=^## |\Z)",
                      body, re.S | re.M)
        if m:
            return m
    return None


AC_SECTIONS = ("验收标准", "Acceptance criteria")
VE_SECTIONS = ("验证记录", "Verification evidence")
API_SECTIONS = ("API 接口约定", "API contracts")
RISK_SECTIONS = ("风险与待解决问题", "Risks / open questions")
LINKS_SECTIONS = ("证据与知识关联", "Evidence and knowledge links")


def ac_rows(body: str) -> list[dict]:
    sec = _md_section(body, *AC_SECTIONS)
    rows = []
    if not sec:
        return rows
    for m in re.finditer(r"^\|\s*(AC-\d{2,})\s*\|(.*)\|\s*$", sec.group(1), re.M):
        cells = [c.strip() for c in m.group(2).split("|")]
        if len(cells) >= 5:
            rows.append({"id": m.group(1), "given": cells[0], "when": cells[1],
                         "then": cells[2], "mandatory": cells[3].lower().startswith("yes"),
                         "result": cells[4], "evidence": cells[5] if len(cells) > 5 else ""})
    return rows


class AcSetBlocked(ValueError):
    """ac-set 结构校验失败：返回阻断，不产生部分写盘。"""


AC_ROW_RE = r"^\|\s*(AC-\d{2,})\s*\|(.*)\|[ \t]*$"


def _section_ac_hits(section_text: str, ac_id: str):
    return [m for m in re.finditer(AC_ROW_RE, section_text, re.M)
            if m.group(1) == ac_id]


def set_ac(body: str, ac_id: str, result: str, evidence: str) -> str:
    """按章节隔离更新 AC 结果与证据（F-08）；兼容中文标题与历史英文标题。

    - 验收标准（Acceptance criteria）：只在此章节内更新目标 AC 行的 Result（第 5 列）与 Evidence（第 6 列）；
    - 验证记录（Verification evidence）：只在此章节内更新目标行的 Result（第 4 列）与 Evidence（第 5 列）；
      该章节缺少目标 AC 时补建一行（预期结果取自验收标准的 Then，无法可靠取得的字段用 —，不虚构执行信息）；
    - 章节缺失/目标重复/目标行列数异常 → 抛出 AcSetBlocked，不返回部分结果。
    """
    ev = evidence.replace("|", "/").replace("\n", " ").strip() or "—"
    ac_sec = _md_section(body, *AC_SECTIONS)
    if ac_sec is None:
        raise AcSetBlocked("缺少 `## 验收标准`（Acceptance criteria）章节，无法定位验收标准。")
    ve_sec = _md_section(body, *VE_SECTIONS)
    if ve_sec is None:
        raise AcSetBlocked("缺少 `## 验证记录`（Verification evidence）章节，无法记录验证证据。")

    ac_hits = _section_ac_hits(ac_sec.group(1), ac_id)
    if not ac_hits:
        raise AcSetBlocked(f"{ac_id} 不在验收标准（Acceptance criteria）中；新增验收项必须走 Scope Change（T23）。")
    if len(ac_hits) > 1:
        raise AcSetBlocked(f"验收标准中 {ac_id} 出现 {len(ac_hits)} 次（重复行），拒绝部分更新。")
    ac_row = ac_hits[0]
    ac_cells = [c.strip() for c in ac_row.group(2).split("|")]
    if len(ac_cells) != 6:
        raise AcSetBlocked(
            f"验收标准的 {ac_id} 行应为 7 列（验收项编号 + 6 字段），实际 {len(ac_cells) + 1} 列。")
    then_value = ac_cells[2] or "—"
    ac_cells[4] = result
    ac_cells[5] = ev
    new_ac_row = f"| {ac_id} | " + " | ".join(ac_cells) + " |"
    new_ac_sec = ac_sec.group(1)[:ac_row.start()] + new_ac_row + ac_sec.group(1)[ac_row.end():]

    ve_hits = _section_ac_hits(ve_sec.group(1), ac_id)
    if len(ve_hits) > 1:
        raise AcSetBlocked(f"验证记录中 {ac_id} 出现 {len(ve_hits)} 次（重复行），拒绝部分更新。")
    if ve_hits:
        ve_row = ve_hits[0]
        ve_cells = [c.strip() for c in ve_row.group(2).split("|")]
        if len(ve_cells) != 6:
            raise AcSetBlocked(
                f"验证记录的 {ac_id} 行应为 7 列（验收项编号 + 6 字段），实际 {len(ve_cells) + 1} 列。")
        ve_cells[3] = result
        ve_cells[4] = ev
        new_ve_row = f"| {ac_id} | " + " | ".join(ve_cells) + " |"
        new_ve_sec = ve_sec.group(1)[:ve_row.start()] + new_ve_row + ve_sec.group(1)[ve_row.end():]
    else:
        new_ve_row = f"| {ac_id} | — | {then_value} | — | {result} | {ev} | — |"
        sec_text = ve_sec.group(1)
        rows = list(re.finditer(r"^\|.*AC-\d+.*\|[ \t]*$", sec_text, re.M))
        if rows:
            pos = rows[-1].end()
        else:
            sep = re.search(r"^\|[\-: |]+\|[ \t]*$", sec_text, re.M)
            pos = sep.end() if sep else len(sec_text.rstrip("\n"))
        new_ve_sec = sec_text[:pos] + "\n" + new_ve_row + sec_text[pos:]

    edits = [(ac_sec.start(1), ac_sec.end(1), new_ac_sec),
             (ve_sec.start(1), ve_sec.end(1), new_ve_sec)]
    for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
        body = body[:s] + new + body[e:]
    return body


AC_VALID_RESULTS = ("Passed", "Failed", "Not Run", "Blocked")
AC_ID_FULL_RE = r"AC-\d{2,}"


def ac_integrity_problems(body: str) -> list[str]:
    """验收标准（Acceptance criteria）结构与证据完整性检查（PKS-CORE-DATA-INTEGRITY-001）。

    只检查表格结构与证据可信度，不改变 AC 业务语义，不修改任何文件：
    - 章节与表头存在；
    - AC 编号唯一且符合 AC-##（至少两位数字）编号规则；
    - 每行 7 列（验收项编号 + 6 字段）；
    - 验收结果使用合法枚举（Passed/Failed/Not Run/Blocked）；
    - 结果为 Passed 时验收证据必须为非空真实内容（空值/占位/纯空白不构成证据）。
    兼容中文与历史英文标题；非 Verified/Released 记录不做强制（见 ac_gate_problems 调用点）。
    """
    problems: list[str] = []
    sec = _md_section(body, *AC_SECTIONS)
    if sec is None:
        return ["缺少 `## 验收标准`（Acceptance criteria）章节，无法核验验收证据。"]
    seen: dict[str, int] = {}
    parsed = 0
    header_seen = False
    for line in sec.group(1).splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        first = cells[0] if cells else ""
        if not first or re.fullmatch(r"[-: ]+", first):
            continue
        if "验收项编号" in first or first.upper() == "AC ID":
            header_seen = True
            if len(cells) != 7:
                problems.append(f"验收标准表头应为 7 列（验收项编号 + 6 字段），实际 {len(cells)} 列。")
            continue
        if re.fullmatch(AC_ID_FULL_RE, first):
            parsed += 1
            seen[first] = seen.get(first, 0) + 1
            if len(cells) != 7:
                problems.append(f"验收标准 {first} 行应为 7 列（验收项编号 + 6 字段），实际 {len(cells)} 列。")
            elif cells[5] not in AC_VALID_RESULTS:
                problems.append(f"验收标准 {first} 的验收结果 `{cells[5]}` "
                                "不在合法枚举（Passed/Failed/Not Run/Blocked）中。")
            elif cells[5] == "Passed" and not cells[6].replace("—", "").strip():
                problems.append(f"验收标准 {first} 结果为 Passed 但缺少验收证据"
                                "（空值、占位符或纯空白不构成真实证据）。")
        elif first.startswith("AC"):
            problems.append(f"验收项编号 `{first}` 不符合 AC-## 编号规则（至少两位数字）。")
    if not header_seen:
        problems.append("验收标准缺少表头行（验收项编号 / AC ID）。")
    if parsed == 0:
        problems.append("验收标准中没有任何可解析的 AC 行（验收项编号需为 AC-## 格式）。")
    dups = sorted(k for k, v in seen.items() if v > 1)
    if dups:
        problems.append(f"AC 编号重复：{'、'.join(dups)}（同一验收项编号只能出现一行）。")
    return problems


def ac_gate_problems(body: str) -> list[str]:
    """Verified / Released 共用的验收证据门禁：结构完整性 + 强制 AC 全部 Passed。"""
    problems = ac_integrity_problems(body)
    acs = ac_rows(body)
    mandatory = [a for a in acs if a["mandatory"]]
    if not mandatory:
        problems.append("缺少强制 AC（验收标准中没有任何“是否必需=Yes”的验收项）")
    for a in mandatory:
        if a["result"] != "Passed":
            problems.append(f"强制 {a['id']} 当前 {a['result']}"
                            "（必须全部 Passed；Failed 回实现/建 BUG，Not Run 不得 Verified）")
    return problems


def has_cycle(tasks: list[dict]) -> list[str]:
    ids = {t["task_id"]: set(t.get("depends_on") or []) for t in tasks}
    state: dict[str, int] = {}
    cycle: list[str] = []

    def dfs(n):
        if state.get(n) == 1:
            cycle.append(n)
            return
        if state.get(n) == 2 or n not in ids:
            return
        state[n] = 1
        for dep in ids[n]:
            dfs(dep)
        state[n] = 2
    for n in ids:
        dfs(n)
    return cycle


def ready_gate_problems(fm: dict, body: str, tasks_fm: dict) -> list[str]:
    """Ready Gate 检查：AC 可测试 + Task 五要素 + 依赖无环 + Contract 已确认。"""
    problems = []
    acs = ac_rows(body)
    if not any(a["mandatory"] for a in acs):
        problems.append("缺少强制 Acceptance Criteria（不允许无验收标准进入 ready）")
    tasks = tasks_fm.get("tasks") or []
    for t in tasks:
        tid = t.get("task_id", "?")
        if not t.get("owner") or str(t.get("owner")).strip() in ("待分配", ""):
            problems.append(f"任务 {tid} 缺 Owner")
        if not t.get("scope"):
            problems.append(f"任务 {tid} 缺 Scope")
        if not t.get("done_when"):
            problems.append(f"任务 {tid} 缺 Done When")
        if not (t.get("verification") or {}).get("method"):
            problems.append(f"任务 {tid} 缺验证方式")
    if has_cycle(tasks):
        problems.append(f"任务依赖存在环：{has_cycle(tasks)[:4]}")
    # 共享契约确认（§5.4：有 Contract 时先确认契约再并行实现）
    contracts = contract_states(body)
    for api in (fm.get("api_ids") or []):
        contracts.setdefault(api, "pending")
    unconfirmed = [c for c, s in contracts.items() if s != "confirmed"]
    if unconfirmed:
        problems.append(f"共享 Contract 未确认：{unconfirmed}（禁止双方并行实现）")
    return problems


def contract_states(body: str) -> dict:
    out = {}
    sec = _md_section_loose(body, *API_SECTIONS)
    if sec:
        for m in re.finditer(r"^\|\s*(API-[A-Z0-9\-]+)\s*\|\s*(confirmed|pending)\s*\|", sec.group(1), re.M):
            out[m.group(1)] = m.group(2)
    return out


def integration_file(feat_dir: Path) -> Path | None:
    hits = list(feat_dir.glob("INTEGRATION-*.md"))
    return hits[0] if hits else None


def latest_integration_result(feat_dir: Path) -> str | None:
    f = integration_file(feat_dir)
    if not f:
        return None
    text = f.read_text(encoding="utf-8")
    rounds = re.findall(r"## (?:第 \d+ 轮|Round \d+) — [^\n]*\n(.*?)(?=\n## |\Z)", text, re.S)
    if not rounds:
        return None
    last = rounds[-1]
    m = re.search(r"^\|\s*(?:正常流程|跨组件联调|.*?)\s*\|.*\|\s*(Passed|Failed|Not Run|Blocked)\s*\|", last, re.M)
    return m.group(1) if m else None


def open_blocking_bugs(instance: Path, feat_id: str) -> list[str]:
    out = []
    bugs_dir = instance / "work" / "bugs"
    if not bugs_dir.exists():
        return out
    for p in sorted(bugs_dir.glob("BUG-*.md")):
        fm, _, _ = split_md(p.read_text(encoding="utf-8"))
        if fm.get("feature_id") != feat_id:
            continue
        if fm.get("severity") in ("P0", "P1") and fm.get("status") not in ("closed", "wont_fix", "duplicate"):
            out.append(f"{fm.get('id')}({fm.get('severity')}/{fm.get('status')})")
    return out


# ---------- intake ----------

def cmd_intake(args) -> int:
    if args.defect_of_existing:
        d = {"disposition": "route_bug", "record_type": "bug", "change_class": "L1",
             "rationale": "既有行为缺陷/原契约未实现 → BUG 工作流（bug-incident），不建 Feature"}
    elif args.behavior_preserved:
        cc = "L2"
        d = {"disposition": "route_handoff", "record_type": "handoff", "change_class": cc,
             "rationale": "内部重构且用户行为不变 → L2 Handoff，不建 Feature" +
                          ("（含数据迁移风险叠加 L4 控制，仍走 Handoff）" if args.data_migration else "")}
    elif args.doc_only:
        d = {"disposition": "route_quick_log", "record_type": "quick-log", "change_class": "L0",
             "rationale": "纯文档修改不改变行为 → L0"}
    elif args.post_release and not args.new_capability:
        d = {"disposition": "route_bug", "record_type": "bug", "change_class": "L1",
             "rationale": "发布后发现原规格不满足 → 创建关联 BUG（feature_id 指向原 Feature）"}
    elif args.post_release and args.new_capability:
        d = {"disposition": "create_new_feature", "record_type": "feature", "change_class": "L3",
             "rationale": "发布后新增需求 → 新 Feature 或新版本，不篡改已发布历史"}
    elif args.requirements_unclear:
        d = {"disposition": "stay_discovery", "record_type": "feature", "change_class": "L3",
             "rationale": "目标/规则尚未确认 → 创建后保持在 draft/discovery，等待关键业务规则确认"}
    else:
        d = {"disposition": "create_feature", "record_type": "feature", "change_class": "L3",
             "risk_overlay": "L4" if args.data_migration else "N/A",
             "rationale": "新增或改变可观察行为 → new-feature / feature-workflow" +
                          ("；涉及数据迁移叠加 L4（保留 Feature，增加 ADR/迁移/回滚/复核）"
                           if args.data_migration else "")}
    print(json.dumps(d, ensure_ascii=False, indent=2))
    return 0


# ---------- create ----------

def cmd_create(args) -> int:
    instance = Path(args.instance).resolve()
    features = feature_dirs(instance)
    existing = [int(m.group(1)) for d in features
                for m in [re.search(r"FEAT-[A-Z][A-Z0-9]*-(\d{3,})", d.name)] if m]
    seq = (max(existing) + 1) if existing else 1
    profile = load_yaml(instance / "project" / "PROFILE.yaml")
    code = profile["project"]["id"].replace("-", "").upper()
    if not ("A" <= code[0] <= "Z"):
        code = "P" + code
    feat_id = f"FEAT-{code}-{seq:03d}"
    feat_dir = instance / FEATURES_DIR / f"{feat_id}-{args.slug}"

    if args.data_migration and not (args.adr_note and args.migration_plan and args.rollback_plan):
        print_zh("[阻断] L3+L4（数据迁移）必须同时提供 ADR 说明 / 迁移方案 / 回滚方案（T18）。")
        return EXIT_BLOCKED

    ftext = (TEMPLATES / "FEATURE-TEMPLATE.md").read_text(encoding="utf-8").replace("FEAT-MYAPP-001", feat_id)
    ttext = (TEMPLATES / "TASKS-TEMPLATE.md").read_text(encoding="utf-8").replace("FEAT-MYAPP-001", feat_id)
    fm, _, body = split_md(ftext)
    fm["id"] = feat_id
    fm["title"] = args.title
    fm["owner"] = args.owner or "需求负责人"
    fm["coordinator"] = args.coordinator or args.owner or "待分配"
    fm["created_at"] = today()
    fm["updated_at"] = today()
    fm["spec_version"] = "0.1"
    fm["change_class_reason"] = "新增或改变用户/调用方可观察行为"
    fm["lifecycle_status"] = "discovery" if args.start_at_discovery and not args.requirements_unclear else "draft"
    if args.risk_overlay == "L4" or args.data_migration:
        fm["risk_overlay"] = "L4"
    if args.api_id:
        fm["api_ids"] = [args.api_id]
    if args.related:
        fm["related"] = [x.strip() for x in args.related.split(",") if x.strip()]

    body = re.sub(r"- 待确认事项：.*", f"- 待确认事项：{args.open_questions or '无（业务规则已确认）'}", body, count=1)
    if args.data_migration:
        risk_m = re.search(r"^## (?:风险与待解决问题|Risks / open questions)[ \t]*$", body, re.M)
        if risk_m:
            body = body[:risk_m.end()] + (
                "\n\n- L4 数据迁移：ADR＝" + args.adr_note +
                "；迁移方案＝" + args.migration_plan +
                "；回滚＝" + args.rollback_plan) + body[risk_m.end():]
    body = append_cl(body, f"-> {fm['lifecycle_status']}（创建 Feature：{args.title}）")

    tasks_fm, _, tasks_body = split_md(ttext)
    tasks_fm["coordinator"] = fm["coordinator"]
    tasks_fm["tasks"] = []
    tasks_fm["decisions"] = []

    # 路径默认：Lightweight 单端（Frontend + QA）；跨端按参数加 Workstream 任务骨架
    if args.path == "cross-component":
        add_task_dict(tasks_fm["tasks"], "BE-01", "实现后端能力", "backend",
                      fm["owner"], "仅修改目标服务实现与测试", [], None)
        add_task_dict(tasks_fm["tasks"], "FE-01", "实现前端界面与消费", "frontend",
                      fm["owner"], "仅修改目标页面与 API 消费", [], None)
        add_task_dict(tasks_fm["tasks"], "QA-01", "执行 Feature 统一验收", "qa",
                      fm["owner"], "覆盖 FEATURE.md 全部强制验收标准", ["BE-01", "FE-01"], None)
    else:
        add_task_dict(tasks_fm["tasks"], "FE-01", "实现单端能力", "frontend",
                      fm["owner"], "仅修改目标组件范围", [], None)
        add_task_dict(tasks_fm["tasks"], "QA-01", "执行 Feature 验收", "qa",
                      fm["owner"], "覆盖 FEATURE.md 全部强制验收标准", ["FE-01"], None)

    errs = validate_against(fm, "feature.schema.json")
    if errs:
        print_zh(f"[错误] Feature Frontmatter 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_ERROR
    feat_dir.mkdir(parents=True, exist_ok=False)
    save_md(feat_dir / "FEATURE.md", fm, body)
    save_tasks(feat_dir, tasks_fm, tasks_body)
    print_zh(f"[OK] 已创建 {feat_id}（lifecycle_status: {fm['lifecycle_status']}，spec_version: {fm['spec_version']}）")
    print_zh(f"     目录：work/features/{feat_dir.name}/（FEATURE.md + TASKS.md 各一份）")
    print_zh(f"     约定：FEATURE.md 是唯一业务意图/Scope/Acceptance 来源；TASKS.md Frontmatter 是唯一 Task 数据源")
    if args.path == "lightweight" or args.path == "single":
        print_zh("     单端低复杂度路径：不创建无关 Workstream / Contract / Integration / ADR（T01/T11/T12）")
    cmd_index(argparse.Namespace(instance=str(instance), quiet=True))
    return 0


def add_task_dict(tasks: list, task_id, title, workstream, owner, scope, depends_on, repo_id) -> None:
    tasks.append({
        "task_id": task_id, "title": title, "workstream": workstream, "owner": owner,
        "repository_id": repo_id, "component_id": None, "scope": scope,
        "depends_on": depends_on, "status": "not_started",
        "done_when": ["任务完成且验证证据可追溯"],
        "verification": {"method": "执行相关测试并记录真实结果", "command": None,
                         "result": "Not Run", "evidence": []},
    })


# ---------- task add / task update ----------

def cmd_task_add(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        print_zh(f"[阻断] 未找到 {args.feature_id}")
        return EXIT_BLOCKED
    fm, body = load_tasks(feat_dir)
    tasks = fm.setdefault("tasks", [])
    if any(t["task_id"] == args.task_id for t in tasks):
        print_zh(f"[阻断] task_id {args.task_id} 已存在")
        return EXIT_BLOCKED
    depends = [x.strip() for x in (args.depends_on or "").split(",") if x.strip()]
    missing = [d for d in depends if not any(t["task_id"] == d for t in tasks)]
    if missing:
        print_zh(f"[阻断] depends_on 引用不存在任务：{missing}")
        return EXIT_BLOCKED
    task = {
        "task_id": args.task_id, "title": args.title, "workstream": args.workstream,
        "owner": args.owner, "repository_id": args.repo or None,
        "component_id": args.component or None, "scope": args.scope,
        "depends_on": depends, "status": "not_started",
        "done_when": [x.strip() for x in (args.done_when or "").split(";") if x.strip()],
        "verification": {"method": args.verify_method, "command": args.verify_command,
                         "result": "Not Run", "evidence": []},
    }
    tasks.append(task)
    cyc = has_cycle(tasks)
    if cyc:
        tasks.pop()
        print_zh(f"[阻断] 添加后产生依赖环：{cyc[:4]} → Checker 拒绝（T21）")
        return EXIT_BLOCKED
    errs = validate_against(fm, "tasks.schema.json")
    if errs:
        tasks.pop()
        print_zh(f"[阻断] TASKS 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_BLOCKED
    save_tasks(feat_dir, fm, body)
    print_zh(f"[OK] {args.feature_id} 新增任务 {args.task_id}（{args.workstream}）")
    return 0


def cmd_task_update(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        return EXIT_BLOCKED
    fm, body = load_tasks(feat_dir)
    tasks = fm.get("tasks") or []
    task = next((t for t in tasks if t["task_id"] == args.task_id), None)
    if not task:
        print_zh(f"[阻断] 任务 {args.task_id} 不存在")
        return EXIT_BLOCKED
    if args.status:
        if args.status == "done":
            # T24：无真实测试证据不可 done；不自动全完成
            if args.result != "Passed" or not (args.evidence or "").strip():
                print_zh("[阻断] Task 置 done 需要 verification.result=Passed 且提供真实测试证据（T24）。"
                         "只提交代码路径不算完成。")
                return EXIT_BLOCKED
        task["status"] = args.status
    if args.result:
        task["verification"]["result"] = args.result
    if args.evidence:
        task["verification"].setdefault("evidence", []).append(args.evidence)
    if args.owner:
        task["owner"] = args.owner
    if args.note:
        body = append_cl(body, f"{args.task_id}: {args.note}")
    errs = validate_against(fm, "tasks.schema.json")
    if errs:
        print_zh(f"[阻断] TASKS 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_BLOCKED
    save_tasks(feat_dir, fm, body)
    print_zh(f"[OK] 任务 {args.task_id} 更新：status={task['status']} result={task['verification']['result']}")
    return 0


# ---------- ac-set ----------

def cmd_ac_set(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        return EXIT_BLOCKED
    fm, body = load_feature(feat_dir)
    if args.result not in ("Passed", "Failed", "Not Run", "Blocked"):
        print_zh("[错误] result 仅允许 Passed/Failed/Not Run/Blocked")
        return EXIT_ERROR
    if args.result == "Passed" and not (args.evidence or "").replace("—", "").strip():
        print_zh("[阻断] AC Passed 必须提供真实证据（--evidence）；空值、占位符或纯空白不构成证据。")
        return EXIT_BLOCKED
    try:
        body = set_ac(body, args.ac_id, args.result, args.evidence or "—")
    except AcSetBlocked as e:
        print_zh(f"[阻断] {e}")
        return EXIT_BLOCKED
    fm["updated_at"] = today()
    save_md(feat_dir / "FEATURE.md", fm, body)
    print_zh(f"[OK] {args.ac_id} Result={args.result}")
    return 0


# ---------- contract ----------

def cmd_contract(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        return EXIT_BLOCKED
    fm, body = load_feature(feat_dir)
    line = f"| {args.api_id} | {args.status} | Contract 共享约定（{args.note or '见 api-contracts/'}） |"
    # API Contract 定向更新：只在 API 接口约定章节内定位/替换目标行，
    # 禁止全文件范围替换（避免误改其他章节或其它 Contract 中同 ID 内容）。
    api_heading_re = re.compile(
        r"^## (?:API 接口约定|API contracts)[^\n]*$", re.M)
    headings = list(api_heading_re.finditer(body))
    api_sec = _md_section_loose(body, *API_SECTIONS)
    if api_sec is None or len(headings) != 1:
        print_zh("[阻断] API 接口约定章节缺失或不唯一，无法定向更新 Contract；未修改 Feature。")
        return EXIT_BLOCKED
    sec_text = api_sec.group(1)
    target_re = re.compile(rf"^\|\s*{re.escape(args.api_id)}\s*\|.*$", re.M)
    hits = list(target_re.finditer(sec_text))
    if len(hits) > 1:
        print_zh(f"[阻断] API 接口约定章节中目标 Contract {args.api_id} 匹配不唯一"
                 f"（{len(hits)} 条），未修改 Feature。")
        return EXIT_BLOCKED
    if len(hits) == 1:
        hit = hits[0]
        new_sec = sec_text[:hit.start()] + line + sec_text[hit.end():]
        body = body[:api_sec.start(1)] + new_sec + body[api_sec.end(1):]
    else:
        # 新声明 Contract（既有语义：目标行尚不存在时在章节内追加一行）
        body = body[:api_sec.end()] + line + "\n" + body[api_sec.end():]
    api_ids = set(fm.get("api_ids") or [])
    api_ids.add(args.api_id)
    fm["api_ids"] = sorted(api_ids)
    fm["updated_at"] = today()
    save_md(feat_dir / "FEATURE.md", fm, body)
    print_zh(f"[OK] Contract {args.api_id} → {args.status}")
    return 0


# ---------- integration ----------

def cmd_integration(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        return EXIT_BLOCKED
    if args.result not in ("Passed", "Failed", "Not Run", "Blocked"):
        print_zh("[错误] result 仅允许 Passed/Failed/Not Run/Blocked")
        return EXIT_ERROR
    combined = f"{args.scenario or ''} {args.evidence or ''} {args.actual or ''}"
    leaks = sensitive_scan(combined)
    if leaks and not args.redacted:
        print_zh(f"[阻断] 检测到疑似敏感信息 {leaks[:2]}：脱敏后使用 --redacted 重提（T29）。")
        return EXIT_BLOCKED
    if args.result == "Passed" and args.static:
        print_zh("[阻断] 静态检查/源码阅读不能标 Integration Passed（T13）：必须真实跨组件运行证据。")
        return EXIT_BLOCKED
    if args.result == "Passed" and (not args.command and not args.evidence):
        print_zh("[阻断] Integration Passed 需要真实运行命令与证据（不能凭源码静态推断）。")
        return EXIT_BLOCKED
    f = integration_file(feat_dir)
    if f is None:
        f = feat_dir / f"INTEGRATION-{args.feature_id}.md"
        f.write_text(f"# INTEGRATION-{args.feature_id}\n\n"
                     "> 本文件只记录真实运行过的跨组件/外部联调；未执行写 Not Run，环境不可用写 Blocked。\n"
                     "> 同一 Feature 多轮联调追加日期轮次标题，不另建 v2 文件。\n",
                     encoding="utf-8")
    existing = f.read_text(encoding="utf-8")
    n = len(re.findall(r"^## (?:第 \d+ 轮|Round \d+)", existing, re.M)) + 1
    if args.round_label:
        n = max(n, args.round_label)
    block = (f"\n## 第 {n} 轮 — {today()}\n\n"
             f"| 场景 | 命令 / 操作 | 预期结果 | 实际结果 | 执行结果 | 证据 |\n"
             f"|---|---|---|---|---|---|\n"
             f"| {args.scenario} | {args.command or '—'} | {args.expected or '—'} | {args.actual or '—'} "
             f"| {args.result} | {args.evidence or '—'} |\n")
    f.write_text(existing.rstrip() + "\n" + block, encoding="utf-8", newline="\n")
    print_zh(f"[OK] {args.feature_id} 联调 Round {n} 已追加（Result={args.result}，同一文件追加轮次，T28）")
    return 0


# ---------- advance ----------

def cmd_advance(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        print_zh(f"[阻断] 未找到 {args.feature_id}")
        return EXIT_BLOCKED
    fm, body = load_feature(feat_dir)
    tasks_fm, tasks_body = load_tasks(feat_dir)
    cur = fm.get("lifecycle_status")
    to = args.to

    if to == "cancelled":
        if not (args.cancel_reason and args.impact_disposition):
            print_zh("[暂停] cancelled 需要 cancel_reason 和影响处置说明（已做工作/残余影响，T33）。")
            return EXIT_PAUSED
        fm["cancel_reason"] = args.cancel_reason
        body = append_cl(body, f"-> cancelled：{args.cancel_reason}；影响处置：{args.impact_disposition}")
    elif to == "archived":
        if not args.closeout_done:
            print_zh("[暂停] archived 需要完成关闭核对（--closeout-done：状态/证据/遗留/知识处置）。")
            return EXIT_PAUSED
        # T25：允许无运行验收的历史 Feature 归档，但 verification 保持 pending（不因归档变 verified）
        if fm.get("verification") != "verified":
            print_zh("[记录] 归档但 verification 保持 pending：archived ≠ verified。")
    elif to not in ALLOWED.get(cur, set()):
        print_zh(f"[阻断] 非法生命周期转换 {cur} -> {to}（§4.3/§4.4）。")
        return EXIT_BLOCKED

    if to == "designed":
        if not (args.rules_confirmed and args.design_note):
            print_zh("[暂停] designed 需要业务规则确认（--rules-confirmed）与设计说明（--design-note）。"
                     "关键业务规则未确认时必须停在 discovery（T08）。")
            return EXIT_PAUSED
    elif to == "ready":
        if not args.ac_confirmed:
            print_zh("[暂停] ready 需要验收标准已与需求方确认（--ac-confirmed）。")
            return EXIT_PAUSED
        probs = ready_gate_problems(fm, body, tasks_fm)
        if probs:
            print_zh("[暂停] Ready Gate 不通过：" + "；".join(probs[:3]))
            return EXIT_PAUSED
    elif to == "in_development":
        probs = ready_gate_problems(fm, body, tasks_fm)
        if probs:
            print_zh("[暂停] Ready Gate 不通过：" + "；".join(probs[:3]))
            return EXIT_PAUSED
    elif to == "acceptance_testing":
        if cur == "in_development" and (args.has_integration or fm.get("risk_overlay") == "L4" and args.has_integration):
            print_zh("[暂停] 跨端/联调 Feature 必须经 integrating 并完成真实联调后才能进入验收。")
            return EXIT_PAUSED
        if cur == "integrating" and args.has_integration:
            r = latest_integration_result(feat_dir)
            if r != "Passed":
                print_zh(f"[暂停] 联调最新结果 {r or '无记录'}：Blocked/Not Run/Failed 不能进入统一验收。")
                return EXIT_PAUSED
    elif to == "verified":
        problems = verify_gate_problems(instance, feat_dir, fm, body, args)
        if problems:
            print_zh("[暂停] Verified Gate 不通过：" + "；".join(problems[:3]))
            return EXIT_PAUSED
        fm["verification"] = "verified"
        if args.knowledge_disposition:
            body = append_cl(body, f"知识处置：{args.knowledge_disposition}")
    elif to == "released":
        if not (args.release_version and args.smoke_result == "Passed" and args.rollback_doc):
            print_zh("[暂停] released 需要发布版本、真实 smoke test Passed 与回滚资料（不允许仅代码合并即 released）。")
            return EXIT_PAUSED
        ac_problems = ac_gate_problems(body)
        if ac_problems:
            print_zh("[暂停] released 验收证据门禁不通过：" + "；".join(ac_problems[:3]))
            return EXIT_PAUSED
        body = append_cl(body, f"-> released：{args.release_version}，smoke={args.smoke_result}，回滚={args.rollback_doc}")
    elif to == "discovery" and cur != "draft":
        body = append_cl(body, f"回退 designed -> discovery：{args.reason or '规则/范围仍有关键未知'}")
    elif cur == "acceptance_testing" and to == "in_development":
        body = append_cl(body, f"验收失败回退：{args.reason or '强制 AC Failed，回到实现/建 BUG（T15）'}")
    elif cur == "verified" and to == "acceptance_testing":
        body = append_cl(body, f"重新开启：{args.reason or '验收证据不真实/漏测/回归'}")

    fm["lifecycle_status"] = to
    # status 与 lifecycle_status 联动（feature.schema allOf 约束）
    if to in ("in_development", "integrating", "acceptance_testing", "verified", "released"):
        fm["status"] = "active"
    elif to in ("archived", "cancelled"):
        fm["status"] = "archived"
    else:
        fm["status"] = "draft"
    fm["updated_at"] = today()
    errs = validate_against(fm, "feature.schema.json")
    if errs:
        print_zh(f"[错误] 转换后 Feature 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_ERROR
    if to not in ("cancelled", "released", "discovery") and not (cur == "acceptance_testing" and to == "in_development"):
        body = append_cl(body, f"{cur} -> {to}")
    save_md(feat_dir / "FEATURE.md", fm, body)
    cmd_index(argparse.Namespace(instance=str(instance), quiet=True))
    print_zh(f"[OK] {args.feature_id}: {cur} -> {to}（lifecycle_status 已更新，索引投影同步）")
    return 0


def verify_gate_problems(instance: Path, feat_dir: Path, fm: dict, body: str, args) -> list[str]:
    problems = ac_gate_problems(body)
    if args.has_integration or integration_file(feat_dir) is not None:
        r = latest_integration_result(feat_dir)
        if r != "Passed":
            problems.append(f"Integration 最新结果 {r or '无记录'}：未真实联调通过不可 Verified（T34）")
    bugs = open_blocking_bugs(instance, fm.get("id"))
    if bugs and not args.risk_accepted_by:
        problems.append(f"存在未关闭 P0/P1 BUG：{bugs}（需修复关闭或正式风险接受 --risk-accepted-by）")
    if fm.get("api_ids") and not args.contract_disposition:
        problems.append("外部契约变更必须回写/确认 Contract（--contract-disposition）")
    if fm.get("risk_overlay") == "L4" and not args.data_disposition:
        problems.append("L4 数据/迁移变更必须记录复核与回写处置（--data-disposition）")
    return problems


# ---------- scope-change ----------

def _scope_add_ac(body: str, spec: str) -> tuple[str, str]:
    """校验并定位插入新 AC（返回 (new_body, ac_id)）；任何失败抛 ValueError，不返回部分结果。"""
    ac_id, sep, rest = spec.partition("|")
    ac_id = ac_id.strip()
    if not sep or not re.fullmatch(r"AC-\d{2,}", ac_id):
        raise ValueError("--add-ac 格式非法：应为 AC-##|前置条件|操作条件|预期结果|是否必需")
    cells = [c.strip() for c in rest.split("|")]
    if len(cells) < 4 or any(not c for c in cells[:4]):
        raise ValueError("--add-ac 缺少必要字段（前置条件/操作条件/预期结果/是否必需）")
    mandatory = cells[3]
    row = f"| {ac_id} | {cells[0]} | {cells[1]} | {cells[2]} | {mandatory} | Not Run | — |"

    # 章节必须存在且唯一（中英文标题合计恰好 1 个）
    heading_matches = list(re.finditer(
        r"^## (?:验收标准|Acceptance criteria)[ \t]*$", body, re.M))
    sec = _md_section(body, *AC_SECTIONS)
    if sec is None or len(heading_matches) != 1:
        raise ValueError("验收标准（Acceptance criteria）章节缺失或不唯一，无法定位目标表格")
    sec_text = sec.group(1)
    lines = sec_text.splitlines(keepends=True)
    header_idx = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells_h = [c.strip() for c in s.strip("|").split("|")]
        if cells_h and (cells_h[0] == "验收项编号" or cells_h[0].upper() == "AC ID"):
            if len(cells_h) != 7:
                raise ValueError(f"验收标准表头应为 7 列，实际 {len(cells_h)} 列")
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("验收标准缺少可识别的表头行（验收项编号 / AC ID）")
    sep_idx = header_idx + 1
    while sep_idx < len(lines) and not lines[sep_idx].strip():
        sep_idx += 1
    if sep_idx >= len(lines) or not re.fullmatch(r"\|[\-: |]+\|\s*", lines[sep_idx].strip()):
        raise ValueError("验收标准缺少合法表格分隔行")
    row_indices = []
    existing_ids = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s.startswith("|"):
            continue
        m = re.match(r"^\|\s*(AC-[A-Za-z0-9-]+)\s*\|", s)
        if not m:
            continue
        cells_r = [c.strip() for c in s.strip("|").split("|")]
        if len(cells_r) != 7:
            raise ValueError(f"验收标准表格行 {m.group(1)} 列数异常（应为 7 列）")
        existing_ids.append(m.group(1))
        row_indices.append(i)
    if ac_id in existing_ids:
        raise ValueError(f"AC ID {ac_id} 已存在，拒绝重复插入")
    if len(existing_ids) != len(set(existing_ids)):
        raise ValueError("验收标准表格存在重复 AC ID，无法可靠插入")
    # 定位插入位置：最后一条 AC 行之后；无 AC 行则分隔行之后
    insert_line_idx = (row_indices[-1] + 1) if row_indices else (sep_idx + 1)
    pos_in_sec = sum(len(l) for l in lines[:insert_line_idx])
    if pos_in_sec > 0 and pos_in_sec <= len(sec_text) and not sec_text[:pos_in_sec].endswith("\n"):
        row_prefix = "\n"
    else:
        row_prefix = ""
    new_sec = sec_text[:pos_in_sec] + row_prefix + row + "\n" + sec_text[pos_in_sec:]
    new_body = body[:sec.start(1)] + new_sec + body[sec.end(1):]
    return new_body, ac_id


def cmd_scope_change(args) -> int:
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if not feat_dir:
        return EXIT_BLOCKED
    fm, body = load_feature(feat_dir)
    if not (args.impact and args.reconfirm):
        print_zh("[暂停] Scope Change 需要影响分析（--impact）与需求方重新确认（--reconfirm，T22）。")
        return EXIT_PAUSED
    if fm.get("lifecycle_status") in ("archived", "cancelled"):
        print_zh("[阻断] 已归档/取消的 Feature 不可静默改范围：发布后新增需求走新 Feature（T27）。")
        return EXIT_BLOCKED
    # 先完成新 AC 的全部校验与插入准备；失败时不修改体、版本或变更记录
    new_body = body
    added_ac_id = None
    if args.add_ac:
        try:
            new_body, added_ac_id = _scope_add_ac(body, args.add_ac)
        except ValueError as e:
            print_zh(f"[阻断] {e}；未修改 Feature。")
            return EXIT_BLOCKED
    major, minor = str(fm.get("spec_version", "1.0")).split(".")
    fm["spec_version"] = f"{major}.{int(minor) + 1}"
    new_body = append_cl(new_body, f"Scope Change v{fm['spec_version']}：{args.impact}" +
                         (f"；新增 {added_ac_id}" if added_ac_id else ""))
    fm["updated_at"] = today()
    save_md(feat_dir / "FEATURE.md", fm, new_body)
    print_zh(f"[OK] {args.feature_id} spec_version → {fm['spec_version']}（影响分析已记录，重新确认已记录）")
    return 0


# ---------- closeout ----------

def cmd_closeout(args) -> int:
    from knowledge_closeout import decide
    ns = argparse.Namespace(
        finding=args.finding, reusable=args.reusable, claim_clear=args.claim_clear,
        reuse_value=args.reuse_value, cannot_enter_canonical=args.cannot_enter_canonical,
        not_duplicate=not args.duplicate_canonical, evidence_complete=args.evidence_complete,
        scope_clear=args.scope_clear, owner_unique=args.owner_unique,
        no_new_policy=args.no_new_policy, duplicate_canonical=args.duplicate_canonical,
        source_conflict=args.source_conflict, sensitive_kind=args.sensitive_kind,
        authorized=args.authorized, invented_source=False)
    result = decide(ns)
    instance = Path(args.instance).resolve()
    feat_dir = find_feature(instance, args.feature_id)
    if feat_dir:
        fm, body = load_feature(feat_dir)
        block = (f"\n- Knowledge Closeout：{result['disposition']}（{result['rationale']}）\n")
        links_sec = _md_section_loose(body, *LINKS_SECTIONS)
        if links_sec:
            line_end = body.find("\n", links_sec.start())
            insert_at = line_end + 1 if line_end != -1 else links_sec.end()
            body = body[:insert_at] + block + body[insert_at:]
        else:
            body += block
        fm["updated_at"] = today()
        save_md(feat_dir / "FEATURE.md", fm, body)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print_zh("Profile Impact Check：按 CORE-RULES §7 判断本次是否改变 project/PROFILE.yaml 项目级事实；无影响则跳过，不写入、不更新 updated_at。")
    return 0


# ---------- index ----------

def cmd_index(args) -> int:
    instance = Path(args.instance).resolve()
    from pks_index import IndexWriteBlocked, render_active_features, write_generated
    try:
        status = write_generated(instance / "state" / "ACTIVE-FEATURES.md", "ACTIVE-FEATURES",
                                 render_active_features(instance))
    except IndexWriteBlocked as e:
        print_zh(f"[阻断] {e}")
        return EXIT_BLOCKED
    if not args.quiet:
        print_zh(f"[OK] state/ACTIVE-FEATURES.md 已生成（{status}；只改生成区域，保留用户维护区）。")
    return 0


# ---------- check ----------

def cmd_check(args) -> int:
    instance = Path(args.instance).resolve()
    failures = 0
    for d in feature_dirs(instance):
        fm, body = load_feature(d)
        tasks_fm, tasks_body = load_tasks(d)
        rel = d.relative_to(instance).as_posix()
        errs = validate_against(fm, "feature.schema.json")
        if errs:
            print_zh(f"[Failed] {rel}/FEATURE.md: {'; '.join(errs[:2])}")
            failures += 1
        terrs = validate_against(tasks_fm, "tasks.schema.json")
        if terrs:
            print_zh(f"[Failed] {rel}/TASKS.md: {'; '.join(terrs[:2])}")
            failures += 1
        cyc = has_cycle(tasks_fm.get("tasks") or [])
        if cyc:
            print_zh(f"[Failed] {rel}: 任务依赖环 {cyc[:3]}")
            failures += 1
        if fm.get("lifecycle_status") == "verified" and fm.get("verification") != "verified":
            print_zh(f"[Failed] {rel}: lifecycle=verified 但 verification=pending")
            failures += 1
        if fm.get("lifecycle_status") not in ("verified", "released", "archived") and \
                fm.get("verification") == "verified":
            print_zh(f"[Failed] {rel}: 未 verified 生命周期却标 verification=verified")
            failures += 1
    # T31：索引投影一致性（只比较生成区域）
    idx = instance / "state" / "ACTIVE-FEATURES.md"
    if idx.exists():
        from pks_index import region_status, render_active_features
        st = region_status(idx, "ACTIVE-FEATURES", render_active_features(instance))
        if st != "OK":
            print_zh(f"[Failed] state/ACTIVE-FEATURES.md 与 Feature 记录不一致（{st}；请重新 index 生成）")
            failures += 1
    if not feature_dirs(instance):
        print_zh("[Info] 无 Feature 记录（work/features/ 为空或不存在——按需创建）")
    print_zh(f"FEATURE CHECK: {len(feature_dirs(instance))} features | failures: {failures}")
    return 0 if failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS Feature Workflow")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("intake", help="F-01 准入分流")
    p.add_argument("--request", required=True)
    p.add_argument("--defect-of-existing", action="store_true")
    p.add_argument("--behavior-preserved", action="store_true")
    p.add_argument("--doc-only", action="store_true")
    p.add_argument("--data-migration", action="store_true")
    p.add_argument("--post-release", action="store_true")
    p.add_argument("--new-capability", action="store_true")
    p.add_argument("--requirements-unclear", action="store_true")

    p = sub.add_parser("create", help="F-02 创建 Feature")
    p.add_argument("--instance", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--owner", default="")
    p.add_argument("--coordinator", default="")
    p.add_argument("--path", choices=["single", "lightweight", "cross-component", "monorepo"], default="single")
    p.add_argument("--risk-overlay", choices=["L4", "N/A"], default="N/A")
    p.add_argument("--data-migration", action="store_true")
    p.add_argument("--adr-note", default="")
    p.add_argument("--migration-plan", default="")
    p.add_argument("--rollback-plan", default="")
    p.add_argument("--api-id", default="")
    p.add_argument("--related", default="")
    p.add_argument("--open-questions", default="")
    p.add_argument("--requirements-unclear", action="store_true")
    p.add_argument("--start-at-discovery", action="store_true")

    p = sub.add_parser("task-add", help="F-05 任务拆分（写 TASKS Frontmatter）")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--workstream", required=True)
    p.add_argument("--owner", default="待分配")
    p.add_argument("--scope", default="")
    p.add_argument("--depends-on", default="")
    p.add_argument("--done-when", default="")
    p.add_argument("--verify-method", default="执行相关测试并记录真实结果")
    p.add_argument("--verify-command", default=None)
    p.add_argument("--repo", default=None)
    p.add_argument("--component", default=None)

    p = sub.add_parser("task-update", help="F-06 任务状态/结果更新")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--status", choices=["not_started", "in_progress", "partial", "blocked", "done", "not_applicable"])
    p.add_argument("--result", choices=["Passed", "Failed", "Not Run", "Blocked"])
    p.add_argument("--evidence", default="")
    p.add_argument("--owner", default="")
    p.add_argument("--note", default="")

    p = sub.add_parser("ac-set", help="F-08 验收项结果记录")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--ac-id", required=True)
    p.add_argument("--result", required=True)
    p.add_argument("--evidence", default="")

    p = sub.add_parser("contract", help="F-04 共享接口契约确认")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--api-id", required=True)
    p.add_argument("--status", choices=["confirmed", "pending"], required=True)
    p.add_argument("--note", default="")

    p = sub.add_parser("integration", help="F-07 真实跨组件联调记录")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--scenario", required=True)
    p.add_argument("--command", default="")
    p.add_argument("--expected", default="")
    p.add_argument("--actual", default="")
    p.add_argument("--result", required=True)
    p.add_argument("--evidence", default="")
    p.add_argument("--static", action="store_true", help="仅静态核对（不能标 Passed）")
    p.add_argument("--redacted", action="store_true")
    p.add_argument("--round-label", type=int, default=0)

    p = sub.add_parser("advance", help="§4 生命周期转换（带门禁）")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--rules-confirmed", action="store_true")
    p.add_argument("--design-note", default="")
    p.add_argument("--ac-confirmed", action="store_true")
    p.add_argument("--has-integration", action="store_true", help="本 Feature 需要真实跨组件联调")
    p.add_argument("--contract-disposition", default="")
    p.add_argument("--knowledge-disposition", default="", help="可选：仅在知识处置对后续复用有意义时记录")
    p.add_argument("--data-disposition", default="")
    p.add_argument("--risk-accepted-by", default="")
    p.add_argument("--release-version", default="")
    p.add_argument("--smoke-result", default="")
    p.add_argument("--rollback-doc", default="")
    p.add_argument("--closeout-done", action="store_true")
    p.add_argument("--cancel-reason", default="")
    p.add_argument("--impact-disposition", default="")
    p.add_argument("--reason", default="")

    p = sub.add_parser("scope-change", help="§5.5 Scope Change")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--impact", required=True)
    p.add_argument("--reconfirm", action="store_true")
    p.add_argument("--add-ac", default=None)
    p.add_argument("--reason", default="")

    p = sub.add_parser("closeout", help="F-10 Knowledge Closeout")
    p.add_argument("--instance", required=True)
    p.add_argument("--feature-id", required=True)
    p.add_argument("--finding", required=True)
    p.add_argument("--reusable", action="store_true")
    p.add_argument("--claim-clear", action="store_true")
    p.add_argument("--reuse-value", action="store_true")
    p.add_argument("--cannot-enter-canonical", action="store_true")
    p.add_argument("--evidence-complete", action="store_true")
    p.add_argument("--scope-clear", action="store_true")
    p.add_argument("--owner-unique", action="store_true")
    p.add_argument("--no-new-policy", action="store_true")
    p.add_argument("--duplicate-canonical", default="")
    p.add_argument("--source-conflict", action="store_true")
    p.add_argument("--sensitive-kind", choices=["business_rule", "security", "data", "deployment", "contract"])
    p.add_argument("--authorized", action="store_true")

    p = sub.add_parser("index", help="生成 state/ACTIVE-FEATURES.md 投影")
    p.add_argument("--instance", required=True)
    p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("check", help="Feature Checker（Schema/依赖环/状态一致性/投影同步）")
    p.add_argument("--instance", required=True)

    args = ap.parse_args(argv)
    try:
        return {
            "intake": cmd_intake, "create": cmd_create, "task-add": cmd_task_add,
            "task-update": cmd_task_update, "ac-set": cmd_ac_set, "contract": cmd_contract,
            "integration": cmd_integration, "advance": cmd_advance,
            "scope-change": cmd_scope_change, "closeout": cmd_closeout,
            "index": cmd_index, "check": cmd_check,
        }[args.cmd](args)
    except ValueError as e:
        print_zh(f"[错误] {e}")
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e.__class__.__name__}: {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
