# -*- coding: utf-8 -*-
"""BUG Workflow（L1 缺陷工作流）。

运行时规则依据（产品受管资产）：retrieval/TASK-ROUTING.md §2.1（bug-workflow
执行入口与正式记录保障条款）、agent-system/CORE-RULES.md §1/§2（Canonical
Path、分轴原则与验收四态）、schemas/bug.schema.json（记录机器契约）。历史
设计出处（Bug Workflow 设计 v0.2）仅作追溯，不构成运行时依赖。实现范围
（对应历史设计 §3/§6/§7/§9，仅追溯）：
  - intake：先判定是不是 Bug（未确认疑点/新需求/重构/文档 → 不建 BUG）；
  - create：已确认偏离才创建，ID 由 Canonical Path 扫描分配，feature_id 必须真实存在；
  - evidence：回归证据行（真实运行 Passed 才可用于 fixed；静态阅读只是静态证据）；
  - root-cause：多根因分开 RC-xx 编号（confirmed 才能支撑 fixed）；
  - transition：状态机门禁（禁止 reported→fixed/closed、fixed→closed、in_fix→verified；
    P0/P1 需非提交者复核或单人 ≥1 工作日冷却的等价自查；wont_fix/duplicate 旁路完整记录；
    reopened 重置 verification）；
  - closeout：复用 Knowledge Closeout 决策（引用结论，不复制正文）；
  - index：生成 state/ACTIVE-BUGS.md（Active Processing 与 Disposition/Reference 两分区，
    wont_fix/duplicate 不自动 closed）；
  - integrity：敏感信息、duplicate_of/feature_id 存在性、ID 唯一性检查。

正文简体中文；状态枚举/机器字段/章节锚点英文。退出码：0 成功；3 条件不满足；4 阻断；1 错误。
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
    EXIT_BLOCKED, EXIT_ERROR, EXIT_PAUSED, load_yaml, print_zh, today,
    validate_against,
)

BUGS_DIR = "work/bugs"
TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "BUG-TEMPLATE.md"
ID_RE = re.compile(r"^(BUG|FEAT|KNOW|KC)-[A-Z][A-Z0-9]*-[0-9]{3,}$")
SENSITIVE_RE = re.compile(
    r"token\s*=|Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9]{10,}"
    r"|\d{17}[0-9Xx]|BEGIN [A-Z ]*PRIVATE KEY|password\s*[=:]\s*\S+")
MAIN_PATH = ["reported", "triaged", "in_fix", "fixed", "verified", "closed"]
ALLOWED = {
    "reported": {"triaged", "duplicate", "wont_fix"},
    "triaged": {"in_fix", "duplicate", "wont_fix"},
    "in_fix": {"fixed"},
    "fixed": {"verified", "in_fix"},
    "verified": {"closed", "reopened", "in_fix"},
    "closed": {"reopened"},
    "reopened": {"triaged", "in_fix"},
    "wont_fix": {"reopened"},
    "duplicate": {"reopened"},
}
ACTIVE_STATUSES = {"reported", "triaged", "in_fix", "fixed", "verified", "reopened"}
DISPOSITION_STATUSES = {"wont_fix", "duplicate"}


# ---------- BUG 文件读写 ----------

def bugs_dir(instance: Path) -> Path:
    return instance / BUGS_DIR


def load_bug(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    fm = load_yaml_from_text(m.group(1)) if m else {}
    return fm, (text[m.end():] if m else text)


def load_yaml_from_text(text: str):
    import yaml
    return yaml.safe_load(text)


def set_fm(fm: dict, field: str, value) -> None:
    fm[field] = value


def save_bug(path: Path, fm: dict, body: str) -> None:
    import yaml
    header = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)
    path.write_text(f"---\n{header}---\n{body}", encoding="utf-8", newline="\n")


def append_changelog(fm: dict, body: str, note: str, actor: str) -> str:
    line = f"| {today()} | {note} | {actor} |"
    anchor = "| 日期 | 状态变更 | 说明 | 操作人 |"
    m = re.search(re.escape(anchor) + r"\n\|[-| ]+\|\n", body)
    if m:
        body = body[:m.end()] + line + "\n" + body[m.end():]
    else:
        hm = None
        for heading in ("变更记录", "Change log"):
            hm = re.search(rf"^## {re.escape(heading)}[^\n]*\n", body, re.M)
            if hm:
                break
        if hm:
            body = body[:hm.end()] + f"\n{anchor}\n|---|---|---|---|\n{line}\n" + body[hm.end():]
        else:
            body += f"\n## 变更记录\n\n{anchor}\n|---|---|---|---|\n{line}\n"
    return body


def bug_files(instance: Path) -> list[Path]:
    d = bugs_dir(instance)
    return sorted(d.glob("BUG-*.md")) if d.exists() else []


def find_bug(instance: Path, bug_id: str) -> Path | None:
    for p in bug_files(instance):
        if p.name.startswith(bug_id + "-") or p.name.startswith(bug_id + "."):
            return p
    return None


REGRESSION_SECTIONS = ("回归验证", "Regression evidence")
FIX_SECTIONS = ("修复方案", "Fix")
KNOWLEDGE_UPDATE_SECTIONS = ("知识更新", "Knowledge update")
CHANGELOG_SECTIONS = ("变更记录", "Change log")


def _md_section(body: str, *headings: str):
    """定位 `## <heading>` 章节正文（至下一个 `## ` 或文末）；支持中文标题与历史英文标题。"""
    for heading in headings:
        m = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)",
                      body, re.S | re.M)
        if m:
            return m
    return None


def regression_rows(body: str) -> list[dict]:
    """解析回归验证（Regression evidence）表格为行字典。"""
    sec = _md_section(body, *REGRESSION_SECTIONS)
    rows = []
    if not sec:
        return rows
    for line in sec.group(1).splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not cells:
            continue
        first = cells[0]
        if first in ("Scenario", "场景") or re.fullmatch(r"[-: ]+", first):
            continue
        if len(cells) >= 6:
            rows.append({
                "scenario": cells[0], "command": cells[1],
                "env_commit": cells[2], "expected": cells[3],
                "actual": cells[4], "result": cells[5],
                "evidence": cells[6] if len(cells) > 6 else "",
            })
    return rows


def real_passed_regression(body: str) -> bool:
    """至少一条真实运行回归 Passed（静态阅读/未执行不算，B-09.3）。"""
    for row in regression_rows(body):
        if row["result"] == "Passed":
            cmd = row["command"].lower()
            if row["command"] in ("未执行", "—", "") or "static" in cmd or "lint" in cmd:
                continue
            if re.search(r"静态|源码阅读", row["scenario"] + row["evidence"]):
                continue
            return True
    return False


def root_causes(body: str) -> list[dict]:
    """解析 RC-xx 小节；返回 [{'id','status'}]。模板占位（多选项行）不计入。"""
    out = []
    for m in re.finditer(r"### (RC-\d{2})：[^\n]*\n(?:(?!### RC-|## ).)*", body, re.S):
        sec = m.group(0)
        st = re.search(r"^- 状态：`?([a-z_]+)`?\s*$", sec, re.M)
        if st:
            out.append({"id": m.group(1), "status": st.group(1)})
    return out


def has_confirmed_root_cause(body: str) -> bool:
    return any(rc["status"] == "confirmed" for rc in root_causes(body))


def sensitive_scan(text: str) -> list[str]:
    return [m.group(0)[:40] for m in SENSITIVE_RE.finditer(text)]


# ---------- 子命令：intake ----------

def cmd_intake(args) -> int:
    """B-01/B-02：分流判定——先判定是不是 Bug，再创建记录（§2.1/§3）。"""
    result = {"request": args.request[:120]}
    # §7.2 变更性质分流顺序：L0 文档 → L2 重构 → L3 行为变化 →（L1 需确认偏离）
    if args.doc_only:
        result.update({"disposition": "route_quick_log", "record_type": "quick-log",
                       "change_class": "L0",
                       "rationale": "不改变行为的文档/注释/配置调整 → L0 quick log，不建 BUG"})
    elif args.behavior_preserved:
        result.update({"disposition": "route_handoff", "record_type": "handoff",
                       "change_class": "L2",
                       "rationale": "内部结构调整且外部行为不变 → L2 / Handoff，不建 BUG"})
    elif args.behavior_change:
        result.update({"disposition": "route_feature", "record_type": "feature",
                       "change_class": "L3",
                       "rationale": "新增或改变可观察行为 → L3 / Feature；不得把新需求伪装成缺陷"})
    elif args.similar_bug:
        result.update({"disposition": "update_existing_bug",
                       "record_type": "none",
                       "rationale": f"查重命中同类 BUG {args.similar_bug}：更新原记录，不重复创建"})
    elif not args.confirmed_deviation:
        result.update({"disposition": "clarify_needed", "record_type": "none",
                       "rationale": "期望/实际差异未确认：属于未确认疑点，不创建正式 BUG（§3.2）；先向用户提出唯一关键澄清问题"})
    else:
        result.update({"disposition": "create_bug", "record_type": "bug",
                       "change_class": "L1",
                       "risk_overlay": "L4" if args.risk_overlay else "N/A",
                       "rationale": "既有已确认行为偏离 → L1 / BUG" +
                                    ("；缺陷修复涉及数据订正等高风险操作，保留 BUG + L4 控制，生产执行须单独授权"
                                     if args.risk_overlay else "")})
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


# ---------- 子命令：create ----------

def cmd_create(args) -> int:
    instance = Path(args.instance).resolve()
    if not args.confirmed_deviation:
        print_zh("[阻断] 期望/实际差异未确认：未确认疑点不创建正式 BUG（§3.2）。")
        return EXIT_BLOCKED
    d = bugs_dir(instance)
    # T28：敏感信息检查（创建前阻止提交）
    scan_targets = [args.symptom or "", args.impact or "", args.repro or ""]
    leaks = [leak for t in scan_targets for leak in sensitive_scan(t)]
    if leaks and not args.redacted:
        print_zh(f"[阻断] 检测到疑似敏感信息 {leaks[:2]}：请脱敏后使用 --redacted 重新提交（§2.5）。")
        return EXIT_BLOCKED
    # T29：feature_id 必须真实存在
    if args.feature_id and args.feature_id != "N/A":
        feat_dir = instance / "work" / "features"
        if not feat_dir.exists() or not list(feat_dir.glob(args.feature_id + "*")):
            print_zh(f"[阻断] feature_id {args.feature_id} 指向不存在的 Feature：Checker 拒绝（§3.4）。")
            return EXIT_BLOCKED
    # T08：duplicate_of 必须指向存在的主记录
    if args.duplicate_of:
        if not find_bug(instance, args.duplicate_of):
            print_zh(f"[阻断] duplicate_of {args.duplicate_of} 指向不存在的 BUG。")
            return EXIT_BLOCKED
    # ID 分配：扫描最大序号（不得按文件数猜测）
    existing = [int(m.group(1)) for f in bug_files(instance)
                for m in [re.search(r"BUG-[A-Z][A-Z0-9]*-(\d{3,})", f.name)] if m]
    seq = (max(existing) + 1) if existing else 1
    profile = load_yaml(instance / "project" / "PROFILE.yaml")
    code = profile["project"]["id"].replace("-", "").upper()
    if not ("A" <= code[0] <= "Z"):
        code = "P" + code
    bug_id = f"BUG-{code}-{seq:03d}"

    template = TEMPLATE.read_text(encoding="utf-8")
    text = template.replace("BUG-MYAPP-001", bug_id)
    fm, body = load_bug_from_text(text)
    set_fm(fm, "id", bug_id)
    set_fm(fm, "title", args.title)
    set_fm(fm, "severity", args.severity)
    set_fm(fm, "owner", args.owner or "待分配")
    set_fm(fm, "reporter", args.reporter)
    set_fm(fm, "created_at", today())
    set_fm(fm, "updated_at", today())
    set_fm(fm, "next_action", args.next_action or "确认复现条件并分诊")
    if args.feature_id:
        set_fm(fm, "feature_id", args.feature_id)
    if args.risk_overlay:
        set_fm(fm, "risk_overlay", "L4")
    related = []
    if args.related:
        related = [x.strip() for x in args.related.split(",") if x.strip()]
        set_fm(fm, "related", related)
    # 正文锚点填充
    body = body.replace(f"# {bug_id}：缺陷现象标题", f"# {bug_id}：{args.title}", 1)
    body = re.sub(r"(- 期望行为：).*", rf"\g<1>{args.expected or '待确认'}", body, count=1)
    body = re.sub(r"(- 实际行为：).*", rf"\g<1>{args.actual or '待确认'}", body, count=1)
    body = re.sub(r"(- 影响范围：).*", rf"\g<1>{args.impact or '待确认'}", body, count=1)
    body = re.sub(r"(1\. 前置条件：).*", rf"\g<1>{args.repro or '待确认'}", body, count=1)
    body = body.replace("## Change log", "", 1) if False else body
    body = append_changelog(fm, body, "-> reported（创建缺陷记录）", args.reporter)
    if args.breakpoint:
        body = body.replace("- **正在做：**", f"- **正在做：**{args.breakpoint}", 1)
    errs = validate_against(fm, "bug.schema.json")
    if errs:
        print_zh(f"[错误] 生成的 BUG Frontmatter 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_ERROR
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{bug_id}-{args.slug}.md"
    path.write_text(f"---\n{yaml_dump(fm)}---\n{body}", encoding="utf-8", newline="\n")
    print_zh(f"[OK] 已创建 {bug_id}（status: reported，ID 由 Canonical Path 扫描分配）")
    print_zh(f"     文件：{path.relative_to(instance)}")
    cmd_index(argparse.Namespace(instance=str(instance), quiet=True))
    if args.risk_overlay:
        print_zh("     risk_overlay=L4：仅为风险标记，生产数据操作必须单独取得授权。")
    return 0


def yaml_dump(fm: dict) -> str:
    import yaml
    return yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)


def load_bug_from_text(text: str):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    fm = load_yaml_from_text(m.group(1)) if m else {}
    return fm, text[m.end():] if m else text


# ---------- 子命令：evidence ----------

def cmd_evidence(args) -> int:
    instance = Path(args.instance).resolve()
    path = find_bug(instance, args.bug_id)
    if not path:
        print_zh(f"[阻断] 未找到 {args.bug_id}")
        return EXIT_BLOCKED
    fm, body = load_bug(path)
    if args.result not in ("Passed", "Failed", "Not Run", "Blocked"):
        print_zh("[错误] result 仅允许 Passed/Failed/Not Run/Blocked")
        return EXIT_ERROR
    is_static = bool(args.static)
    row = (f"| {args.scenario} | {args.regression_command or ('静态阅读' if is_static else '未执行')} | "
           f"{args.environment or '—'} | {args.expected or '—'} | {args.actual or '—'} | "
           f"{args.result} | {args.evidence_text or ('静态证据，不作为运行回归' if is_static else '—')} | "
           f"{today()} / {args.by or 'agent'} |")
    sec = _md_section(body, *REGRESSION_SECTIONS)
    if sec is None:
        raise ValueError("缺少 `## 回归验证`（Regression evidence）章节，无法登记回归证据。")
    sec_start = sec.start()
    section = body[sec_start:sec.end()]
    table_lines = [m for m in re.finditer(r"^\|.*$", section, re.M)]
    if table_lines:
        last = table_lines[-1]
        insert_at = sec_start + last.end()
        body = body[:insert_at] + "\n" + row + body[insert_at:]
    else:
        heading_end = body.find("\n", sec_start)
        insert_at = heading_end + 1 if heading_end != -1 else sec.end()
        body = body[:insert_at] + "\n" + row + "\n" + body[insert_at:]
    if is_static:
        print_zh("[记录] 已登记为静态证据：不得声称运行回归通过（B-09.3）。")
    set_fm(fm, "updated_at", today())
    save_bug(path, fm, body)
    print_zh(f"[OK] {args.bug_id} 回归证据已登记（Result={args.result}{'，静态' if is_static else ''}）")
    return 0


# ---------- 子命令：root-cause ----------

def cmd_root_cause(args) -> int:
    instance = Path(args.instance).resolve()
    path = find_bug(instance, args.bug_id)
    if not path:
        return EXIT_BLOCKED
    fm, body = load_bug(path)
    if args.status not in ("confirmed", "inferred", "pending"):
        print_zh("[错误] status 仅允许 confirmed/inferred/pending")
        return EXIT_ERROR
    section = (f"- 分类：{args.category or '待确认'}\n"
               f"- 状态：`{args.status}`\n- 触发条件：{args.trigger or '待确认'}\n"
               f"- 具体机制：{args.mechanism or '待确认'}\n"
               f"- 代码 / 数据锚点：{args.anchor or '待确认'}\n"
               f"- 证据：{args.evidence or '待确认'}\n- 已排除假设：待确认\n")
    # 模板占位 RC-01（根因标题 + 多选项状态行）→ 直接替换为第一个真实根因
    ph = re.search(r"### RC-01：根因标题\n(?:(?!### RC-|## ).)*- 状态：`confirmed` / `inferred` / `pending`(?:.(?!\n\n### RC-|\n## ))*",
                   body, re.S)
    if ph:
        body = body[:ph.start()] + f"### RC-01：{args.title}\n\n" + section + body[ph.end():]
        rc_id = "RC-01"
    else:
        n = len(root_causes(body)) + 1
        rc_id = f"RC-{n:02d}"
        fix_m = None
        for heading in FIX_SECTIONS:
            fix_m = re.search(rf"^## {re.escape(heading)}[ \t]*$", body, re.M)
            if fix_m:
                break
        if fix_m is None:
            body = body.rstrip() + f"\n\n### {rc_id}：{args.title}\n\n" + section
        else:
            anchor_idx = fix_m.start()
            body = body[:anchor_idx] + f"\n### {rc_id}：{args.title}\n\n" + section + "\n" + body[anchor_idx:]
    set_fm(fm, "updated_at", today())
    save_bug(path, fm, body)
    if args.status == "confirmed":
        print_zh(f"[OK] {args.bug_id} {rc_id} 已登记（confirmed：有触发条件/机制/锚点/证据）")
    else:
        print_zh(f"[OK] {args.bug_id} {rc_id} 已登记（{args.status}：仅推断/待查，不足以支撑 fixed）")
    return 0


# ---------- 子命令：transition ----------

def working_days_between(d1: str, d2: str) -> int:
    d1 = datetime.date.fromisoformat(d1)
    d2 = datetime.date.fromisoformat(d2)
    days = 0
    cur = d1
    while cur < d2:
        cur += datetime.timedelta(days=1)
        if cur.weekday() < 5:
            days += 1
    return days


def last_transition_date(body: str, status: str) -> str | None:
    for line in body.splitlines():
        if f"-> {status}" in line:
            m = re.match(r"\| (\d{4}-\d{2}-\d{2}) \|", line.strip())
            if m:
                return m.group(1)
    return None


def cmd_transition(args) -> int:
    instance = Path(args.instance).resolve()
    path = find_bug(instance, args.bug_id)
    if not path:
        print_zh(f"[阻断] 未找到 {args.bug_id}")
        return EXIT_BLOCKED
    fm, body = load_bug(path)
    cur = fm.get("status")
    to = args.to

    # 状态机（§6.3/§6.4）
    if to not in ALLOWED.get(cur, set()):
        print_zh(f"[阻断] 非法状态跳转 {cur} -> {to}（§6.3 禁止；状态机仅允许 {sorted(ALLOWED.get(cur, set()))}）。")
        return EXIT_BLOCKED

    if to == "triaged":
        if not (args.evidence_note and args.owner):
            print_zh("[暂停] triaged 需要：可复现或足够可靠证据（--evidence-note）+ severity/owner/next_action 已填写。")
            return EXIT_PAUSED
        set_fm(fm, "owner", args.owner)
        set_fm(fm, "next_action", args.next_action or "调查根因")

    elif to == "in_fix":
        if not args.plan:
            print_zh("[暂停] in_fix 需要调查/修复计划（--plan）；未定位根因时不得假装已确认。")
            return EXIT_PAUSED
        plan = args.plan[:80]
        set_fm(fm, "next_action", plan if len(plan) >= 5 else plan + "（详见正文）")
        if args.breakpoint:
            body = re.sub(r"(- \*\*正在做：\*\*).*", rf"\g<1>{args.breakpoint}", body, count=1)
            body = re.sub(r"(- \*\*下一步：\*\*).*", r"\g<1>按计划推进；中断后新 Agent 按本节续作", body, count=1)

    elif to == "fixed":
        # 门禁：根因 confirmed + 真实运行回归 Passed（T13/T15/T16）
        if not has_confirmed_root_cause(body):
            print_zh("[暂停] fixed 需要至少一个 confirmed 根因（含触发条件/机制/锚点/证据）；"
                     "仅推断（inferred/pending）不得 fixed（T13）。")
            return EXIT_PAUSED
        if not real_passed_regression(body):
            print_zh("[暂停] fixed 需要至少一条真实运行回归证据 Passed；"
                     "静态阅读/静态检查不得冒充运行回归（T15/T16）。请先用 evidence 子命令登记。")
            return EXIT_PAUSED
        set_fm(fm, "next_action", "提交独立复核（P0/P1 非提交者；单人模式走等价自查）")

    elif to == "verified":
        # verification 门禁 + 知识/契约处置 + P0/P1 复核规则（T17/T18）
        sev = fm.get("severity")
        reporter = str(fm.get("reporter") or "")
        if not args.knowledge_disposition:
            print_zh("[暂停] verified 需要 knowledge/contract 处置记录（--knowledge-disposition，"
                     "如 'updated KNOW-...' 或 'not-needed: 理由'）。")
            return EXIT_PAUSED
        if sev in ("P0", "P1"):
            if args.solo:
                fixed_date = last_transition_date(body, "fixed") or fm.get("updated_at")
                check_date = args.self_check_date or today()
                if not args.reviewer or args.reviewer != "solo-selfcheck":
                    print_zh("[暂停] 单人等价复核必须标记 reviewed_by: solo-selfcheck。")
                    return EXIT_PAUSED
                if working_days_between(fixed_date, check_date) < 1:
                    print_zh("[暂停] 单人模式冷却不足：等价自查须在 fixed 后至少一个工作日（T18）。")
                    return EXIT_PAUSED
                reviewer = f"solo-selfcheck@{check_date}"
            else:
                if not args.reviewer:
                    print_zh("[暂停] P0/P1 需要非提交者复核（--reviewer）。")
                    return EXIT_PAUSED
                if args.reviewer == reporter:
                    print_zh("[暂停] P0/P1 复核人不能与提交者相同（T17）；单人模式请用 --solo。")
                    return EXIT_PAUSED
                reviewer = args.reviewer
        else:
            reviewer = args.reviewer or f"self@{today()}"
        if (fm.get("api_ids") or []) and not args.contract_disposition:
            print_zh("[暂停] BUG 关联 API Contract：verified 需要契约处置说明（--contract-disposition）。")
            return EXIT_PAUSED
        body = re.sub(r"(- 修复方案：)", rf"\g<1>\n- 复核人：{reviewer}\n- 知识处置：{args.knowledge_disposition}"
                      + (f"\n- 契约处置：{args.contract_disposition}" if args.contract_disposition else ""),
                      body, count=1)
        set_fm(fm, "verification", "verified")
        set_fm(fm, "next_action", "无未决 follow-up 后关闭")
        print_zh(f"[OK] 复核通过（reviewer={reviewer}）。")

    elif to == "closed":
        if cur != "verified":
            print_zh("[阻断] 仅 verified 可 closed（T19：fixed 直接 closed 为非法跳转）。")
            return EXIT_BLOCKED
        if not args.followups_resolved:
            print_zh("[暂停] closed 需要未决 follow-up 已转出或被接受（--followups-resolved）。")
            return EXIT_PAUSED
        set_fm(fm, "next_action", "缺陷处理完成并关闭")

    elif to == "reopened":
        if not args.reason:
            print_zh("[暂停] reopened 必须说明回归原因与复现条件（T20）。")
            return EXIT_PAUSED
        set_fm(fm, "reopened_reason", args.reason)
        set_fm(fm, "verification", "pending")  # 重开必须重置验证轴
        set_fm(fm, "next_action", "重新调查并回归验证")
        print_zh("[OK] verification 已重置为 pending，重新执行回归与复核。")

    elif to == "wont_fix":
        if not (args.reason and args.acceptor and args.risk_accepted):
            print_zh("[暂停] wont_fix 需要：理由 + 风险接受者 + 风险已接受（T21）。")
            return EXIT_PAUSED
        na = f"不修复：{args.reason[:60]}；接受者 {args.acceptor}"
        set_fm(fm, "next_action", na if len(na) >= 5 else na + "。")

    elif to == "duplicate":
        if not args.duplicate_of:
            print_zh("[暂停] duplicate 必须填写 duplicate_of（T08）。")
            return EXIT_PAUSED
        if not find_bug(instance, args.duplicate_of):
            print_zh(f"[阻断] duplicate_of {args.duplicate_of} 指向不存在的 BUG。")
            return EXIT_BLOCKED
        set_fm(fm, "duplicate_of", args.duplicate_of)
        set_fm(fm, "next_action", f"合并至 {args.duplicate_of}，保留本记录")

    # 公共收尾
    set_fm(fm, "status", to)
    set_fm(fm, "updated_at", today())
    body = append_changelog(fm, body, f"-> {to}" +
                            (f"（{args.reason[:40]}）" if args.reason else ""), args.actor or "agent")
    if to in ("wont_fix", "duplicate"):
        body += f"\n> 处置说明：{to} 状态保留展示于 ACTIVE-BUGS 的 Disposition/Reference 分区；不自动 closed。\n"
    errs = validate_against(fm, "bug.schema.json")
    if errs:
        print_zh(f"[错误] 转换后 Frontmatter 未通过 Schema：{'; '.join(errs[:3])}")
        return EXIT_ERROR
    save_bug(path, fm, body)
    # 索引投影同步（B-03.7/B-12：生成区委托给脚本）
    cmd_index(argparse.Namespace(instance=str(instance), quiet=True))
    print_zh(f"[OK] {args.bug_id}: {cur} -> {to}")
    return 0


# ---------- 子命令：closeout ----------

def cmd_closeout(args) -> int:
    """B-11：复用 Knowledge Lifecycle 统一决策（引用结论，不复制正文）。"""
    from knowledge_closeout import decide
    ns = argparse.Namespace(
        finding=args.finding, reusable=args.reusable, claim_clear=args.claim_clear,
        reuse_value=args.reuse_value, cannot_enter_canonical=args.cannot_enter_canonical,
        not_duplicate=not args.duplicate_canonical,
        evidence_complete=args.evidence_complete, scope_clear=args.scope_clear,
        owner_unique=args.owner_unique, no_new_policy=args.no_new_policy,
        duplicate_canonical=args.duplicate_canonical, source_conflict=args.source_conflict,
        sensitive_kind=args.sensitive_kind, authorized=args.authorized,
        invented_source=False)
    result = decide(ns)
    result["bug_id"] = args.bug_id
    instance = Path(args.instance).resolve()
    path = find_bug(instance, args.bug_id)
    if path:
        fm, body = load_bug(path)
        block_body = (f"- 处置结论：{result['disposition']}\n"
                      f"- 依据：{result['rationale']}\n"
                      f"- 关联：{result.get('duplicate_canonical') or args.knowledge_id or '—'}\n")
        replaced = False
        for heading in KNOWLEDGE_UPDATE_SECTIONS:
            m = re.search(rf"^## {re.escape(heading)}[ \t]*\n", body, re.M)
            if m:
                rest = body[m.end():]
                nxt = re.search(r"^## ", rest, re.M)
                end = m.end() + (nxt.start() if nxt else len(rest))
                body = body[:m.end()] + "\n" + block_body + "\n" + body[end:]
                replaced = True
                break
        if not replaced:
            block = f"## 知识更新\n\n{block_body}\n"
            cl_m = None
            for heading in CHANGELOG_SECTIONS:
                cl_m = re.search(rf"^## {re.escape(heading)}[^\n]*$", body, re.M)
                if cl_m:
                    break
            if cl_m:
                body = body[:cl_m.start()] + block + body[cl_m.start():]
            else:
                body = body.rstrip() + "\n\n" + block
        set_fm(fm, "updated_at", today())
        save_bug(path, fm, body)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print_zh("Closeout 仅引用知识 ID/路径与结论，不复制正文（KL-T32）。")
    print_zh("Profile Impact Check：按 CORE-RULES §7 判断本次是否改变 project/PROFILE.yaml 项目级事实；无影响则跳过，不写入、不更新 updated_at。")
    return 0


# ---------- 子命令：index ----------

def cmd_index(args) -> int:
    instance = Path(args.instance).resolve()
    from pks_index import IndexWriteBlocked, render_active_bugs, write_generated
    try:
        status = write_generated(instance / "state" / "ACTIVE-BUGS.md", "ACTIVE-BUGS",
                                 render_active_bugs(instance))
    except IndexWriteBlocked as e:
        print_zh(f"[阻断] {e}")
        return EXIT_BLOCKED
    if not args.quiet:
        print_zh(f"[OK] state/ACTIVE-BUGS.md 已生成（{status}；只改生成区域，保留用户维护区）。")
    return 0


# ---------- 子命令：integrity ----------

def cmd_integrity(args) -> int:
    instance = Path(args.instance).resolve()
    failures = 0
    ids = set()
    for p in bug_files(instance):
        fm, body = load_bug(p)
        bid = fm.get("id", "")
        rel = p.relative_to(instance).as_posix()
        if bid in ids:
            print_zh(f"[Failed] {rel}: BUG ID 重复 {bid}")
            failures += 1
        ids.add(bid)
        if not p.name.startswith(bid + "-") and not p.name.startswith(bid + "."):
            print_zh(f"[Failed] {rel}: 文件名与 Frontmatter ID 不一致")
            failures += 1
        if fm.get("status") == "duplicate" and not find_bug(instance, str(fm.get("duplicate_of") or "")):
            print_zh(f"[Failed] {rel}: duplicate_of {fm.get('duplicate_of')} 不存在")
            failures += 1
        fid = fm.get("feature_id")
        if fid and fid != "N/A":
            feat_dir = instance / "work" / "features"
            if not feat_dir.exists() or not list(feat_dir.glob(f"{fid}*")):
                print_zh(f"[Failed] {rel}: feature_id {fid} 指向不存在的 Feature（T29）")
                failures += 1
        leaks = sensitive_scan(body)
        if leaks:
            print_zh(f"[Failed] {rel}: 疑似敏感信息 {leaks[:2]}（需脱敏，T28）")
            failures += 1
    if not bug_files(instance):
        print_zh("[Info] 无 BUG 记录（work/bugs/ 为空或不存在——按需创建）")
    print_zh(f"BUG INTEGRITY: {len(bug_files(instance))} files | failures: {failures}")
    return 0 if failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS BUG Workflow")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("intake", help="B-01/B-02 分流判定")
    p.add_argument("--request", required=True)
    p.add_argument("--confirmed-deviation", action="store_true")
    p.add_argument("--doc-only", action="store_true")
    p.add_argument("--behavior-change", action="store_true")
    p.add_argument("--behavior-preserved", action="store_true")
    p.add_argument("--risk-overlay", action="store_true", help="叠加 L4 风险")
    p.add_argument("--similar-bug", help="查重命中的既有 BUG（更新原记录）")

    p = sub.add_parser("create", help="B-03 创建 BUG（已确认偏离）")
    p.add_argument("--instance", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--severity", choices=["P0", "P1", "P2", "P3"], default="P2")
    p.add_argument("--symptom", default="")
    p.add_argument("--expected", default="")
    p.add_argument("--actual", default="")
    p.add_argument("--impact", default="")
    p.add_argument("--repro", default="")
    p.add_argument("--owner", default="待分配")
    p.add_argument("--reporter", default="开发者反馈")
    p.add_argument("--feature-id", default="N/A")
    p.add_argument("--related", default="")
    p.add_argument("--risk-overlay", action="store_true")
    p.add_argument("--breakpoint", default="")
    p.add_argument("--next-action", default="")
    p.add_argument("--confirmed-deviation", action="store_true")
    p.add_argument("--duplicate-of", default="", help="duplicate 创建时指向主记录")
    p.add_argument("--redacted", action="store_true", help="内容已脱敏")

    p = sub.add_parser("evidence", help="B-09 登记回归证据")
    p.add_argument("--instance", required=True)
    p.add_argument("--bug-id", required=True)
    p.add_argument("--scenario", required=True)
    p.add_argument("--regression-command", dest="regression_command", default="",
                   help="实际执行的回归命令（未执行不得编造）")
    p.add_argument("--environment", default="")
    p.add_argument("--expected", default="")
    p.add_argument("--actual", default="")
    p.add_argument("--result", required=True)
    p.add_argument("--evidence-text", default="")
    p.add_argument("--by", default="")
    p.add_argument("--static", action="store_true", help="静态阅读/静态检查证据")

    p = sub.add_parser("root-cause", help="B-06 登记根因 RC-xx")
    p.add_argument("--instance", required=True)
    p.add_argument("--bug-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--status", required=True, choices=["confirmed", "inferred", "pending"])
    p.add_argument("--category", default="")
    p.add_argument("--trigger", default="")
    p.add_argument("--mechanism", default="")
    p.add_argument("--anchor", default="")
    p.add_argument("--evidence", default="")

    p = sub.add_parser("transition", help="§6 状态转换（带门禁）")
    p.add_argument("--instance", required=True)
    p.add_argument("--bug-id", required=True)
    p.add_argument("--to", required=True,
                   choices=["triaged", "in_fix", "fixed", "verified", "closed",
                            "reopened", "wont_fix", "duplicate"])
    p.add_argument("--plan", default="")
    p.add_argument("--evidence-note", default="")
    p.add_argument("--owner", default="")
    p.add_argument("--next-action", default="")
    p.add_argument("--reviewer", default="")
    p.add_argument("--solo", action="store_true", help="单人模式等价复核")
    p.add_argument("--self-check-date", default=None, help="等价自查日期")
    p.add_argument("--knowledge-disposition", default="")
    p.add_argument("--contract-disposition", default="")
    p.add_argument("--followups-resolved", action="store_true")
    p.add_argument("--reason", default="")
    p.add_argument("--acceptor", default="")
    p.add_argument("--risk-accepted", action="store_true")
    p.add_argument("--duplicate-of", default="")
    p.add_argument("--breakpoint", default="")
    p.add_argument("--actor", default="agent")

    p = sub.add_parser("closeout", help="B-11 知识收尾（复用统一决策）")
    p.add_argument("--instance", required=True)
    p.add_argument("--bug-id", required=True)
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
    p.add_argument("--knowledge-id", default="")
    p.add_argument("--source-conflict", action="store_true")
    p.add_argument("--sensitive-kind", choices=["business_rule", "security", "data", "deployment", "contract"])
    p.add_argument("--authorized", action="store_true")

    p = sub.add_parser("index", help="§9 生成 state/ACTIVE-BUGS.md（两分区投影）")
    p.add_argument("--instance", required=True)
    p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("integrity", help="完整性检查（ID 唯一/引用真实/敏感信息）")
    p.add_argument("--instance", required=True)

    args = ap.parse_args(argv)
    try:
        return {
            "intake": cmd_intake, "create": cmd_create, "evidence": cmd_evidence,
            "root-cause": cmd_root_cause, "transition": cmd_transition,
            "closeout": cmd_closeout, "index": cmd_index, "integrity": cmd_integrity,
        }[args.command](args)
    except ValueError as e:
        print_zh(f"[错误] {e}")
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e.__class__.__name__}: {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
