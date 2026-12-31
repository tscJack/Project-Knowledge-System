# -*- coding: utf-8 -*-
"""PKS Task Router（确定性任务路由）。

实现 Role Router 设计 v0.2 §3–§10：
  - Task Type 判定优先顺序（显式 ID > 显式动作 > 记录状态 > 证据 > 关键词）；
  - 8 类 Task Type 与 7 个 Workflow 的固定映射（continue-feature → feature-workflow）；
  - 角色选择确定性优先级（显式角色 > 目标范围 > 操作意图 > 证据 > 语言线索）；
  - Full-stack 只在跨端证据时激活；显式角色与目标边界冲突时输出 partial 并说明，不静默覆盖；
  - 最小检索计划（required / conditional / excluded / 停止条件），不全量扫描；
  - 产出符合 schemas/route-result.schema.json 的临时 Route Result，默认不持久化。

用法：
  python tools/routing/route_task.py --request "修复用户列表页面空指针" \
      [--project-shape single-repo] [--capabilities frontend-ui ...] \
      [--explicit-role backend] [--evidence "..."] [--target-path repo=path ...] \
      [--identifiers BUG-... ...] [--existing-record-id FEAT-...] \
      [--task-type bug-incident] [--risk-overlay L4] [--instance <实例根>] \
      [--project-id slug] [--out <文件>]

默认只输出到 stdout（临时计划，不写文件）；--out 仅在用户显式要求时持久化。
退出码：0 成功；1 错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import load_yaml, print_zh, validate_against  # noqa: E402

WORKFLOW_MAP = {
    "quick-change": "quick-change",
    "bug-incident": "bug-workflow",
    "new-feature": "feature-workflow",
    "continue-feature": "feature-workflow",
    "refactoring": "refactoring-handoff",
    "research-decision": "research",
    "test-verification": "test-verification",
    "build-deploy": "build-deploy",
}
TASK_TYPES = list(WORKFLOW_MAP)

FEAT_RE = re.compile(r"FEAT-[A-Za-z0-9\-]+")
BUG_RE = re.compile(r"BUG-[A-Za-z0-9\-]+")
API_RE = re.compile(r"API-[A-Za-z0-9\-]+")

RE_FRONTEND = re.compile(r"页面|前端|UI|组件|路由|表格|菜单|按钮|表单|展示|列标题|样式")
RE_BACKEND = re.compile(r"后端|接口|服务端|Controller|Service|响应")
RE_DATA = re.compile(r"数据库|数据表|事务|并发|索引|SQL|历史数据|数据\s*BUG")
RE_API = re.compile(r"API\s*Contract|契约|contract")
RE_FIELD = re.compile(r"字段.{0,4}变更|响应字段|新字段")
RE_CROSS = re.compile(r"前后端|两端|都要改|前端.{0,8}后端|后端.{0,8}前端|跨端")
RE_SECURITY = re.compile(r"权限|安全|鉴权|支付|敏感")
RE_EXTERNAL = re.compile(r"外部|回调|第三方|支付|消息")
RE_E2E = re.compile(r"端到端|联调|集成验收")
RE_BIZRULE = re.compile(r"状态.{0,6}规则|业务规则|规则改变|流程规则")
RE_TESTKW = re.compile(r"测试|验收|编译失败|构建失败")
RE_L4 = re.compile(r"生产环境|生产数据|回填|历史数据|数据迁移|回滚|直接执行.{0,8}生产")
RE_CONSUMER_ONLY = re.compile(r"已有接口满足|不改提供端|不涉及前端")
RE_PROVIDER_ONLY = re.compile(r"调用方无影响|不涉及调用方|不改调用方")
RE_UNCERTAIN = re.compile(r"不确定根因|根因不明|先排查|是不是.{0,12}问题")
RE_DOC = re.compile(r"文档|README|知识文件|润色")


def _historical_terms(value: str) -> set[str]:
    """提取轻量中英文检索词；中文按相邻双字切分，不引入分词依赖。"""
    value = str(value or "").lower()
    terms = set(re.findall(r"[a-z0-9_]{2,}", value))
    # 通用模板词不参与历史匹配，避免 FEATURE/BUG 模板样板正文制造伪相关。
    stop = {"之前", "上次", "昨天", "继续", "调整", "处理", "功能", "问题", "一个", "现在", "这个", "相关", "逻辑", "系统", "用户", "页面", "接口", "数据", "状态", "测试", "角色"}
    for run in re.findall(r"[\u4e00-\u9fff]+", value):
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(run[i:i + 2] for i in range(len(run) - 1))
    return {term for term in terms if term not in stop and len(term) >= 2}

def _record_metadata(path: Path) -> tuple[dict, str]:
    """读取工作记录 Frontmatter 与有限正文；不读取 TASKS 或大段证据。"""
    raw = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", raw, re.S)
    if not match:
        return {}, raw[:1200]
    try:
        import yaml
        metadata = yaml.safe_load(match.group(1))
    except Exception:
        return {}, raw[:1200]
    if not isinstance(metadata, dict):
        return {}, raw[:1200]
    return metadata, raw[match.end():match.end() + 1800]

def discover_historical_records(instance: Path, request: str, task_type: str) -> dict:
    """在实例 Canonical Path 做有限历史发现，返回候选及其生命周期状态。"""
    terms = _historical_terms(request)
    history_intent = bool(
        re.search(r"之前|上次|昨天|继续|续作|类似|再次|复发|重现|既有|历史|原来|重复|复用|previous|prior|continue|similar|recurrent|regression|duplicate", request, re.I)
        or BUG_RE.search(request)
        or FEAT_RE.search(request)
    )
    want_features = task_type == "continue-feature" or history_intent
    want_bugs = history_intent
    want_apis = bool(RE_API.search(request) or RE_FIELD.search(request) or re.search(r"API|接口|端点|请求|响应|字段|错误码|分页|兼容|调用方|提供方", request, re.I))
    roots = {
        "features": (instance / "work" / "features", want_features, "FEATURE.md"),
        "bugs": (instance / "work" / "bugs", want_bugs, "*.md"),
        "api_contracts": (instance / "work" / "api-contracts", want_apis, "*.md"),
    }
    result = {}
    for kind, (root, enabled, pattern) in roots.items():
        candidates = []
        if enabled and root.exists():
            if kind == "features":
                files = sorted(root.glob("FEAT-*/FEATURE.md"))
            else:
                files = sorted(root.rglob(pattern))
            for path in files:
                try:
                    metadata, body = _record_metadata(path)
                except (OSError, UnicodeError):
                    continue
                if kind == "api_contracts" and not metadata:
                    raw_contract = path.read_text(encoding="utf-8")
                    id_match = re.search(r"\*\*ID[：:]\*\*\s*[\x60]?(API-[A-Z0-9-]+)", raw_contract)
                    title_match = re.search(r"^#\s*API Contract[：:]\s*(.+)$", raw_contract, re.M)
                    status_match = re.search(r"\*\*状态[：:]\*\*\s*[\x60]?([a-z_]+)", raw_contract, re.I)
                    if id_match and title_match:
                        metadata = {"id": id_match.group(1), "title": title_match.group(1).strip(),
                                    "status": status_match.group(1) if status_match else "unknown"}
                record_id = str(metadata.get("id") or "")
                title = str(metadata.get("title") or "")
                if not record_id or not title:
                    continue
                keywords = metadata.get("keywords") or []
                if isinstance(keywords, str):
                    keywords = [keywords]
                searchable = _historical_terms(title) | _historical_terms(" ".join(map(str, keywords)))
                body_terms = _historical_terms(body[:1800])
                score = len(terms & searchable) * 4 + len(terms & body_terms)
                if score < 6:
                    continue
                state = (metadata.get("lifecycle_status") or metadata.get("status") or metadata.get("state") or "unknown")
                verification = metadata.get("verification") or "unknown"
                candidates.append({
                    "id": record_id, "title": title, "status": str(state),
                    "verification": str(verification), "path": path.relative_to(instance).as_posix(),
                    "score": score,
                })
        candidates.sort(key=lambda item: (-item["score"], item["id"]))
        candidates = candidates[:5]
        if not enabled:
            status = "not_checked"
        elif not candidates:
            status = "none"
        elif len(candidates) == 1:
            status = "unique"
        else:
            status = "ambiguous"
        if kind == "features" and status == "unique":
            candidate = candidates[0]
            if candidate["status"] not in ("archived", "cancelled"):
                tasks_path = instance / candidate["path"]
                tasks_path = tasks_path.parent / "TASKS.md"
                if tasks_path.exists():
                    try:
                        task_meta, _ = _record_metadata(tasks_path)
                        if not isinstance(task_meta, dict):
                            raise ValueError("TASKS Frontmatter must be a mapping")
                        if task_meta.get("feature_id") != candidate["id"]:
                            raise ValueError("TASKS feature_id does not match the Feature record")
                        if not isinstance(task_meta.get("tasks"), list):
                            raise ValueError("TASKS must contain a list-valued tasks field")
                        task_errors = validate_against(task_meta, "tasks.schema.json")
                        if task_errors:
                            raise ValueError("TASKS does not satisfy tasks.schema.json: " + "; ".join(task_errors[:3]))
                        tasks = task_meta["tasks"]
                        open_tasks = [
                            {"id": str(task["task_id"]), "title": str(task["title"]),
                             "status": str(task["status"]), "workstream": str(task["workstream"])}
                            for task in tasks
                            if task["status"] not in ("done", "not_applicable")
                        ][:5]
                        candidate["task_summary"] = {
                            "available": True, "total": len(tasks),
                            "done": sum(1 for task in tasks if task["status"] == "done"),
                            "open_tasks": open_tasks,
                        }
                    except Exception:
                        candidate["task_summary"] = {"available": False, "total": 0, "done": 0, "open_tasks": []}
                else:
                    candidate["task_summary"] = {"available": False, "total": 0, "done": 0, "open_tasks": []}
        result[kind] = {"status": status, "candidates": candidates}
    return result

def classify_task_type(request: str, identifiers: list,
                       explicit: str | None, explicit_role: str | None) -> tuple[str, str | None]:
    """按 §3.2 优先顺序判定 Task Type；返回 (task_type, existing_record_id)。"""
    existing = next((i for i in identifiers if i.upper().startswith("FEAT-")), None)
    m = FEAT_RE.search(request)
    if (m or existing) and re.search(r"继续|续作|接着", request):
        return "continue-feature", existing or (m.group(0) if m else None)
    if re.search(r"继续.{0,12}(功能|Feature|特性|需求|开发)|续作|接着.{0,12}(功能|Feature|特性)|昨天没完成|上次未完成", request):
        return "continue-feature", existing
    if explicit:
        return explicit, existing
    # 历史问题复发应进入 BUG 工作流，以便先发现并复用既有 BUG 记录。
    if re.search(r"又出现.{0,12}(类似|同样|相同)|再次出现|再次发生|复发|重现|之前.{0,20}(问题|故障|异常|BUG|bug)", request):
        return "bug-incident", existing
    # 无修改意图 / 调查类（先于修复判定，§3.3）
    if re.search(r"先报告", request):
        return "research-decision", existing
    if explicit_role and re.search(r"分析", request):
        return "research-decision", existing
    if re.search(r"比较|只给建议", request):
        return "research-decision", existing
    if re.search(r"不修改代码", request) and re.search(r"失败", request):
        return "test-verification", existing
    if re.search(r"调查", request):
        return "research-decision", existing
    if re.search(r"整体分析", request):
        return "research-decision", existing
    if re.search(r"验收|端到端", request):
        return "test-verification", existing
    if re.search(r"修复|错误|故障|BUG|bug|异常|出错了", request):
        return "bug-incident", existing
    if re.search(r"重构", request):
        return "refactoring", existing
    if re.search(r"新增|增加|调整.{0,25}对齐|字段.{0,4}变更|响应字段|规则.{0,4}改变|处理能力|支持", request):
        return "new-feature", existing
    if re.search(r"测试", request):
        return "test-verification", existing
    if re.search(r"构建|部署|发布|回滚", request):
        return "build-deploy", existing
    if (re.search(r"修改|只改|调整|更新|润色|补充", request)
            or re.search(r"(?:标题|文案|提示语|说明文字|按钮文字|标签|名称).{0,12}(?:改成|改为|替换为|更名为|改名为)", request)):
        return "quick-change", existing
    return "research-decision", existing  # 保守默认：先调查再动手（TASK-ROUTING §1.3）


def detect_overlays(request: str, task_type: str) -> list:
    overlays = []
    if RE_API.search(request):
        overlays.append("api-contract")
    if re.search(r"联调|真实运行|跨服务|跨组件联调", request):
        overlays.append("integration")
    if RE_DOC.search(request):
        overlays.append("documentation")
    if task_type == "build-deploy" and re.search(r"发布|上线", request):
        overlays.append("release")
    return overlays


def boundary_hits(request: str) -> dict:
    cross = bool(RE_CROSS.search(request))
    return {
        "frontend": bool(RE_FRONTEND.search(request)) or cross,
        "backend": bool(RE_BACKEND.search(request)) or cross,
        "data": bool(RE_DATA.search(request)),
        "api": bool(RE_API.search(request) or RE_FIELD.search(request)),
        "security": bool(RE_SECURITY.search(request)),
        "external": bool(RE_EXTERNAL.search(request)),
        "e2e": bool(RE_E2E.search(request)),
        "bizrule": bool(RE_BIZRULE.search(request)),
        "test": bool(RE_TESTKW.search(request)),
    }


def select_role(request: str, evidence: str, explicit_role: str | None,
                task_type: str, capabilities: list,
                consumer_only: bool, provider_only: bool) -> tuple:
    """按 §5.1 确定性优先级；返回 (primary, secondary, source, conflict)。"""
    capability_ids = normalize_capabilities(capabilities)
    hit = boundary_hits(request)
    # 单端裁剪：provider/consumer-only 时另一端不算目标边界（跨端词不算）
    has_frontend = hit["frontend"] and not (provider_only or (consumer_only and not RE_CROSS.search(request)))
    has_backend = hit["backend"] and not (consumer_only or (provider_only and not RE_CROSS.search(request)))
    both_caps = bool({"frontend-ui", "frontend-api-consumer"} & capability_ids) and \
        bool({"backend-api-provider"} & capability_ids)
    cross = (bool(RE_CROSS.search(request)) or (RE_FIELD.search(request) and both_caps)) \
        and not provider_only and not consumer_only
    # Full-stack 激活条件（§5.2）：端到端验收 / 跨端执行证据，先于单端边界判定
    if task_type == "test-verification" and RE_E2E.search(request):
        return "fullstack", ["frontend", "backend"], "task_intent", False

    # 1. 用户显式角色（最高优先级；冲突只报告，不覆盖）
    if explicit_role in ("frontend", "backend", "fullstack"):
        conflict = False
        if explicit_role == "backend" and re.search(r"前端目标路径|前端.{0,4}路径", request) \
                and re.search(r"处理|修改|实现", request):
            conflict = True
        if explicit_role == "frontend" and re.search(r"后端目标路径|后端.{0,4}路径", request) \
                and re.search(r"处理|修改|实现", request):
            conflict = True
        return explicit_role, [], "user_explicit", conflict

    # 2. 证据驱动的根因定位（§10.3：现象在一端、根因证据指向另一端）
    if evidence and re.search(r"后端", evidence):
        sec = ["frontend"] if re.search(r"页面|前端", request) else []
        return "backend", sec, "evidence", False

    # 3. 目标范围边界（单端证据）
    if has_frontend and not has_backend:
        return "frontend", [], "target_scope", False
    if has_backend and not has_frontend:
        return "backend", [], "target_scope", False

    # 4. 操作意图 / 跨端证据（Full-stack 激活条件：任务证据需要跨端）
    if cross and task_type in ("new-feature", "test-verification", "refactoring", "build-deploy"):
        return "fullstack", ["frontend", "backend"], "task_intent", False
    if task_type == "continue-feature":
        m = re.search(r"(Backend|Frontend)\s*Workstream", request, re.I)
        if m:
            return m.group(1).lower(), [], "target_scope", False
        if has_frontend and not has_backend:
            return "frontend", [], "target_scope", False
        if has_backend and not has_frontend:
            return "backend", [], "target_scope", False
        return None, [], "fallback", False
    if task_type == "research-decision" and both_caps and \
            re.search(r"接口|API|分页|方案|契约", request):
        return "fullstack", [], "task_intent", False
    if provider_only and task_type in ("new-feature", "refactoring"):
        return "backend", [], "task_intent", False
    if consumer_only and task_type == "new-feature":
        return "frontend", [], "task_intent", False
    # 5. 兜底：仅当 Profile 只有一个可用工程视角时才用 Capability 兜底。
    # 多仓库同时具备前后端能力，不代表当前任务同时涉及两端；证据不足时保持未决。
    frontend_cap = bool({"frontend-ui", "frontend-api-consumer"} & capability_ids)
    backend_cap = "backend-api-provider" in capability_ids
    if has_frontend and not has_backend:
        return "frontend", [], "target_scope", False
    if has_backend and not has_frontend:
        return "backend", [], "target_scope", False
    # 外部集成与数据/事务关键词本身是后端工程边界证据，不是多仓库 Capability 猜测。
    if RE_EXTERNAL.search(request) or RE_DATA.search(request):
        return "backend", [], "fallback", False
    if frontend_cap and not backend_cap:
        return "frontend", [], "fallback", False
    if backend_cap and not frontend_cap:
        return "backend", [], "fallback", False
    return None, [], "fallback", False


def detect_domains(request: str, evidence: str, task_type: str, primary, explicit_role,
                   capabilities: list, consumer_only: bool, provider_only: bool) -> tuple:
    """返回 (required, conditional, excluded, boundary_types)。按 §7 映射规则。"""
    required: set = set()
    conditional: set = set()
    excluded: set = set()
    text = request + " " + (evidence or "")
    hit = boundary_hits(text)
    boundary: list = []
    cross = bool(RE_CROSS.search(request) or (RE_FIELD.search(request) and both_caps(capabilities)))
    e2e = RE_E2E.search(request) is not None

    # ---- 内容关键词 → 域（§7.3 按需，不全量）----
    if hit["frontend"] and not provider_only:
        required.add("frontend")
        boundary.append("frontend-ui")
    if hit["backend"] and not consumer_only:
        required.add("backend")
        boundary.append("backend-api-provider")
    if hit["data"]:
        (conditional if (e2e and task_type == "test-verification") else required).add("data")
        boundary.append("data-persistence")
    # api-contracts：显式契约 / 跨端执行 / 字段变更 / research-API 级 / E2E 验收
    api_required = (hit["api"] or cross
                    or (task_type == "research-decision" and re.search(r"接口|API|分页|方案|契约", request))
                    or (task_type == "test-verification" and e2e))
    if api_required:
        required.add("api-contracts")
        boundary.append("frontend-api-consumer" if RE_FRONTEND.search(request) else "backend-api-provider")
    if hit["security"] or "L4" in text:
        required.add("security")
    if hit["external"]:
        required.add("external-integration")
    if e2e:
        required.add("integration")
    if hit["bizrule"]:
        required.add("business-domain")

    # ---- Task Type 域 ----
    if task_type == "bug-incident":
        required.add("bugs-incidents")
    if task_type in ("new-feature", "continue-feature"):
        required.add("feature-work")
    if task_type in ("test-verification", "refactoring"):
        required.add("testing-quality")
    if task_type == "build-deploy":
        required.add("build-deployment")
    if task_type == "test-verification" and e2e:
        required.add("feature-work")  # 端到端验收验证的是既有功能

    # ---- 角色域（§7.2）----
    if primary == "frontend":
        required.add("frontend")
        boundary = ["frontend-ui"] if not boundary else boundary
    elif primary == "backend":
        required.add("backend")
        boundary = ["backend-api-provider"] if not boundary else boundary
    elif primary == "fullstack":
        if explicit_role == "fullstack":
            required |= {"frontend", "backend"}  # 用户要求端到端整体视角（RT-021）
        elif task_type in ("new-feature", "bug-incident", "test-verification",
                           "refactoring", "build-deploy"):
            required |= {"frontend", "backend"}
        # 推断 fullstack 的 research：不自动拉两端（RT-011），仅按关键词
    elif primary is None:
        # 角色未决不应抹掉任务本身需要的工作域（例如 bugs-incidents / feature-work）。
        boundary = ["unknown"]

    # ---- 条件扩展（只在真实不确定性时）----
    if task_type == "bug-incident" and RE_UNCERTAIN.search(request) and primary == "frontend" \
            and "backend-api-provider" in capabilities:
        conditional |= {"api-contracts", "backend"}  # 根因未明，才预备扩展另一端
    if task_type == "continue-feature":
        conditional.add("api-contracts")
    if task_type == "bug-incident" and RE_DATA.search(request) and "data-persistence" in capabilities:
        conditional.add("data")

    # ---- 证据覆盖（RT-008：现象在页面、根因在后端 Contract）----
    if evidence and re.search(r"后端", evidence) and RE_API.search(evidence):
        required.add("api-contracts")
    if evidence and re.search(r"前端.{0,6}正常", evidence):
        required.discard("frontend")
        excluded.add("frontend")

    # ---- 单端裁剪（§7.4：只改一端时不加载另一端实现）----
    if consumer_only:
        required.discard("backend")
        excluded.add("backend")
    if provider_only:
        required.discard("frontend")
        excluded.add("frontend")
    if primary == "backend" and not RE_FRONTEND.search(request):
        excluded.add("frontend")
    if primary == "frontend" and not RE_BACKEND.search(request):
        excluded.add("backend")

    if not boundary:
        if primary == "frontend":
            boundary.append("frontend-ui")
        elif primary == "backend":
            boundary.append("backend-api-provider")
        elif primary == "fullstack":
            boundary.extend(["frontend-ui", "backend-api-provider"])
        elif task_type == "test-verification":
            boundary.append("test-only")
        else:
            boundary.append("unknown")
    seen, uniq = set(), []
    for b in boundary:
        if b not in seen:
            seen.add(b)
            uniq.append(b)
    return required, conditional, excluded, uniq


def normalize_capabilities(capabilities) -> set:
    """Profile 的粗粒度 capability（backend/frontend）等价于对应的能力标识。

    B1 Profile 可能只观察到 'backend' / 'frontend'；路由应据此仍能判定 Developer Role，
    不做目录名推断，仅做已知能力键的等价映射。
    """
    caps = set(capabilities or [])
    if "backend" in caps:
        caps.add("backend-api-provider")
    if "frontend" in caps:
        caps.add("frontend-ui")
    return caps


def both_caps(capabilities: list) -> bool:
    caps = normalize_capabilities(capabilities)
    return bool({"frontend-ui", "frontend-api-consumer"} & caps) and \
        bool({"backend-api-provider"} & caps)


def make_stop_when(task_type: str) -> str:
    return {
        "bug-incident": "定位现象入口与根因边界，取得可复现与修复证据；根因指向另一端时再扩展该端",
        "new-feature": "明确需求范围与契约影响，取得实现和验收所需最小权威证据",
        "continue-feature": "读取目标 Feature 当前阶段与未完成任务，明确本次续作范围",
        "refactoring": "确认行为保持等价证据与影响范围，不扩展无关实现",
        "research-decision": "取得支持方案比较或问题结论的最小权威证据",
        "test-verification": "按验收标准取得真实执行结果证据（未执行不得标 Passed）",
        "build-deploy": "确认构建/发布步骤、环境与回滚条件",
        "quick-change": "完成局部修改并取得对应验证证据",
    }[task_type]


def route(request: str, project_shape: str = "unknown", capabilities: list | None = None,
          explicit_role: str | None = None, evidence: str = "",
          target_paths: list | None = None, identifiers: list | None = None,
          existing_record_id: str | None = None, explicit_task_type: str | None = None,
          risk_overlay: str = "not_assessed", project_id: str = "unknown-project",
          instance: Path | None = None) -> dict:
    capabilities = sorted(set(capabilities or []))
    identifiers = list(identifiers or [])
    repo_ids: list = []
    component_ids: list = []
    resolved_paths: list = []

    # §4.3：物理路径只来自 config；仓库/组件身份来自 Profile；unknown Capability 不当存在
    # Repository Lifecycle：Retired 不参与当前开发目标；Pending 不作为正常开发目标。
    if instance:
        from pks_paths import (available_profile_capabilities, config_repo_sets)
        cfg_path = instance / ".pks" / "config.yaml"
        config = None
        sets = {"active": set(), "pending": set(), "retired": set(), "known": set()}
        if cfg_path.exists():
            config = load_yaml(cfg_path)
            sets = config_repo_sets(config)
            repo_ids = sorted(sets["active"])
        prof_path = instance / "project" / "PROFILE.yaml"
        if prof_path.exists():
            profile = load_yaml(prof_path)
            project_id = profile.get("project", {}).get("id", project_id)
            caps_usable = (available_profile_capabilities(profile, config)
                           if config is not None
                           else (profile.get("capabilities") or {}))
            for cap, meta in caps_usable.items():
                if meta.get("status") in ("observed", "user_confirmed", "verified"):
                    capabilities.append(cap)
            for comp in (profile.get("topology", {}).get("components") or []):
                if config is not None and comp.get("repository_id") in (
                        sets["pending"] | sets["retired"]):
                    continue
                component_ids.append(comp.get("id"))
    capabilities = sorted(set(capabilities))

    scope_status = "resolved"
    for tp in target_paths or []:
        rid, _, p = tp.partition("=")
        rid = rid or "unknown"
        resolved_paths.append({"repository_id": rid, "path": p})
        if rid != "unknown" and repo_ids and rid not in repo_ids:
            scope_status = "partial"

    task_type, feat_id = classify_task_type(
        request, identifiers + ([existing_record_id] if existing_record_id else []),
        explicit_task_type, explicit_role)
    if existing_record_id:
        feat_id = existing_record_id
    historical_discovery = discover_historical_records(instance, request, task_type) if instance else {
        "features": {"status": "not_checked", "candidates": []},
        "bugs": {"status": "not_checked", "candidates": []},
        "api_contracts": {"status": "not_checked", "candidates": []},
    }
    feature_reference_intent = bool(
        re.search(
            r"(?:之前|上次|原来).{0,12}(?:做过|实现过|开发过|完成过|上线过)"
            r"|(?:既有|原有).{0,12}(?:功能|模块|需求|业务)"
            r"|(?:调整|修改|扩展).{0,8}(?:既有|原有).{0,12}(?:功能|模块|需求|业务)",
            request,
        )
    )
    if (not feat_id and task_type not in ("continue-feature", "bug-incident", "test-verification", "build-deploy")
            and feature_reference_intent
            and historical_discovery["features"]["status"] == "unique"
            and historical_discovery["features"]["candidates"][0]["status"] not in ("archived", "cancelled")
            and historical_discovery["features"]["candidates"][0].get("task_summary", {}).get("available") is True):
        # 历史语义明确且只有一个活动候选时，作为既有 Feature 关联，不改变原 Task Type。
        feat_id = historical_discovery["features"]["candidates"][0]["id"]
    if task_type == "continue-feature" and not feat_id:
        feature_result = historical_discovery["features"]
        if (feature_result["status"] == "unique"
                and feature_result["candidates"][0]["status"] not in ("archived", "cancelled")
                and feature_result["candidates"][0].get("task_summary", {}).get("available") is True):
            feat_id = feature_result["candidates"][0]["id"]
        elif feature_result["status"] == "ambiguous":
            choices = ", ".join(f"{x['id']} ({x['title']}; {x['status']})" for x in feature_result["candidates"])
            raise ValueError("发现多个可能的历史 Feature，需用户确认后再续作：" + choices)
        else:
            raise ValueError("continue-feature 未发现可唯一确认的活动历史 Feature；请先确认是否新建或按现有状态机恢复。")
    if historical_discovery["bugs"]["status"] == "unique":
        identifiers.extend(x["id"] for x in historical_discovery["bugs"]["candidates"][:1])
    if historical_discovery["api_contracts"]["status"] == "unique":
        identifiers.extend(x["id"] for x in historical_discovery["api_contracts"]["candidates"][:1])
    # Gold case 可能使用抽象简写（如 FEAT-123）：按 project.code 规范化为
    # FEAT-<PROJECT-CODE>-<seq>，原始引用保留在 exact_identifiers。
    if feat_id and not re.fullmatch(r"FEAT-[A-Z][A-Z0-9]*-[0-9]{3,}", feat_id):
        code = re.sub(r"[^A-Za-z0-9]+", "", project_id.split("-")[0] if project_id else "UNKNOWN").upper() or "UNKNOWN"
        if not ("A" <= code[0] <= "Z"):
            code = "P" + code
        seq = re.search(r"(\d{3,})$", feat_id)
        feat_id = f"FEAT-{code}-{seq.group(1) if seq else '001'}"

    consumer_only = bool(RE_CONSUMER_ONLY.search(request))
    provider_only = bool(RE_PROVIDER_ONLY.search(request))
    overlays = detect_overlays(request, task_type)

    doc_only = (task_type == "quick-change" and "documentation" in overlays
                and re.search(r"产品\s*README|产品文档|PKS 产品", request)
                and not RE_FRONTEND.search(request) and not RE_BACKEND.search(request))
    if doc_only:
        primary, secondary, source, conflict = None, [], "not_applicable", False
    else:
        primary, secondary, source, conflict = select_role(
            request, evidence, explicit_role, task_type, capabilities,
            consumer_only, provider_only)

    required, conditional, excluded, boundary = detect_domains(
        request, evidence, task_type, primary, explicit_role, capabilities,
        consumer_only, provider_only)
    if doc_only:
        required, conditional, excluded, boundary = {"project-context"}, set(), set(), ["documentation-only"]
        excluded |= {"frontend", "backend"}
    if conflict:
        scope_status = "partial"
        excluded.add("silent-role-override")
        excluded.add("frontend")
        required.discard("frontend")  # 显式角色与目标边界冲突：只按用户角色视角调查，目标端不强制必读
    if any(str(c).endswith("-unknown") for c in capabilities) and RE_EXTERNAL.search(request):
        scope_status = "partial"
        excluded.add("assumed-integration-knowledge")

    if risk_overlay == "L4":
        required.add("security")
    if RE_L4.search(request):
        risk_overlay = "L4"
        required.add("security")

    reasons: list = []
    if explicit_role:
        reasons.append(f"用户显式指定角色 {explicit_role}" +
                       ("；与目标边界冲突，按用户角色为主视角，冲突已标记 partial" if conflict else ""))
    elif primary is None:
        if doc_only:
            reasons.append("任务无实质工程视角（纯产品文档维护），Developer Role 不适用")
        else:
            reasons.append("当前请求不足以区分前端与后端目标；不按多仓库 Capability 默认选择角色，需补充目标模块、路径或工程边界")
    elif source == "evidence":
        reasons.append("证据显示根因边界，角色按证据定位")
    else:
        reasons.append(f"目标边界命中 {'/'.join(boundary[:2])}（{source}）")
    reasons.append(f"任务意图判定为 {task_type}，主工作流 {WORKFLOW_MAP[task_type]}")
    if conflict:
        reasons.append("显式角色与目标路径冲突：只报告冲突，不静默覆盖用户指定")

    recheck: list = []
    if task_type == "bug-incident" and primary == "frontend":
        recheck.append("发现错误由后端响应或数据层产生")
    if task_type == "new-feature" and RE_FIELD.search(request):
        recheck.append("发现契约影响未确认的调用方")
    if task_type == "quick-change":
        quick_risks = set()
        if "api-contracts" in required or "api-contract" in overlays:
            quick_risks.add("API / Contract")
        if "data" in required:
            quick_risks.add("数据 / 持久化")
        if "security" in required:
            quick_risks.add("安全 / 权限")
        if "external-integration" in required or "integration" in overlays:
            quick_risks.add("外部 / 集成")
        if {"frontend", "backend"}.issubset(required) or primary == "fullstack":
            quick_risks.add("跨端 / 跨组件")
        if scope_status != "resolved":
            quick_risks.add("目标范围未完全解析")
        if primary is None and not doc_only:
            quick_risks.add("目标角色未确定")
        if quick_risks:
            recheck.append(
                "初判 quick-change，但检测到 " + "、".join(sorted(quick_risks))
                + " 信号；先复核实际影响并升级到适用的完整工作流，不得直接按轻量路径收尾"
            )
    if risk_overlay == "L4":
        recheck.append("L4 仅为风险标记，不构成执行授权；生产数据/权限操作必须先取得用户明确授权")

    result = {
        "route_version": 1,
        "project_id": project_id,
        "task": {
            "type": task_type,
            "intent_summary": request[:120],
            **({"existing_record_id": feat_id} if feat_id else {}),
        },
        "role": {
            "primary": primary,
            "secondary": secondary,
            "confidence": ("high" if (explicit_role or source in ("target_scope", "evidence", "not_applicable"))
                           else ("low" if primary is None else "medium")),
            "source": source,
            "explicit_override": bool(explicit_role),
        },
        "scope": {
            "repository_ids": repo_ids,
            "component_ids": component_ids,
            "boundary_types": boundary,
            "status": scope_status,
            **({"paths": resolved_paths} if resolved_paths else {}),
        },
        "workflow": {"primary": WORKFLOW_MAP[task_type], "overlays": sorted(set(overlays))},
        "risk": {"change_class": "not_assessed", "risk_overlay": risk_overlay},
        "retrieval": {
            "required_domains": sorted(required),
            "conditional_domains": sorted(conditional - required),
            "excluded_domains": sorted(excluded),
            "exact_identifiers": sorted(set(
                identifiers + ([feat_id] if feat_id else []) +
                BUG_RE.findall(request) + API_RE.findall(request))),
            "stop_when": make_stop_when(task_type),
        },
        "reasons": reasons[:3],
        "recheck_triggers": recheck,
        "historical_discovery": historical_discovery,
    }
    errs = validate_against(result, "route-result.schema.json")
    if errs:
        raise ValueError("Route Result 未通过 Schema 校验: " + "; ".join(errs[:3]))
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS 确定性任务路由（临时 Route Result，默认不持久化）")
    ap.add_argument("--request", required=True)
    ap.add_argument("--project-shape", default="unknown")
    ap.add_argument("--capabilities", action="append", default=[])
    ap.add_argument("--explicit-role", choices=["frontend", "backend", "fullstack", "auto"], default=None)
    ap.add_argument("--evidence", default="")
    ap.add_argument("--target-path", action="append", default=[], metavar="repo=path")
    ap.add_argument("--identifiers", action="append", default=[])
    ap.add_argument("--existing-record-id", default=None)
    ap.add_argument("--task-type", choices=TASK_TYPES, default=None)
    ap.add_argument("--risk-overlay", choices=["L4", "N/A", "not_assessed"], default="not_assessed")
    ap.add_argument("--instance", default=None)
    ap.add_argument("--project-id", default=None)
    ap.add_argument("--out", default=None, help="仅用户显式要求时持久化；默认只输出 stdout")
    args = ap.parse_args(argv)
    try:
        result = route(
            request=args.request, project_shape=args.project_shape,
            capabilities=args.capabilities,
            explicit_role=None if args.explicit_role in (None, "auto") else args.explicit_role,
            evidence=args.evidence, target_paths=args.target_path,
            identifiers=args.identifiers, existing_record_id=args.existing_record_id,
            explicit_task_type=args.task_type, risk_overlay=args.risk_overlay,
            project_id=args.project_id or "unknown-project",
            instance=Path(args.instance) if args.instance else None,
        )
    except ValueError as e:
        print_zh(f"[错误] {e}")
        return 1
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    # §8.3 用户可见最小路由说明
    primary = result["role"]["primary"] or "（无角色视角）"
    print_zh(f"路由：{result['task']['type']} / {primary} / {result['risk']['risk_overlay']}")
    print_zh(f"先查：{'、'.join(result['retrieval']['required_domains'])}；停止条件：{result['retrieval']['stop_when']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
