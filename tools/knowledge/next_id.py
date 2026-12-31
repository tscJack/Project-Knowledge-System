# -*- coding: utf-8 -*-
"""最小 ID 创建辅助（供 B04–B06 的知识 / BUG / Feature 记录使用）。

实现统一 ID 分配规则（运行时权威：agent-system/CORE-RULES.md §1.3；
历史出处：统一实施基线 §6.3，仅追溯）：
  1. 从对应 Canonical Path 扫描现有记录的最大序号；
  2. 目标文件/目录采用独占创建（open "x" / mkdir exist_ok=False）；
  3. 发现冲突则重新扫描并尝试下一个序号；绝不覆盖；
  4. 不建立第二份可编辑的序号数据库（.pks/id-sequences.yaml 为可选本地缓存，
     本脚本不读写它，权威始终是 Canonical Path 本身）。

用法：
  python tools/knowledge/next_id.py --instance <实例根> --type bug --slug short-title
  python tools/knowledge/next_id.py --instance <实例根> --type feature --slug short-title

--type 取值：bug / feature / know / kc / api / adr / int / handoff。
PROJECT-CODE 由 project/PROFILE.yaml 的 project.id 派生（去连字符、大写、
首字符非 A-Z 加 P、不截断）。模板占位 ID 会一并替换。
退出码：0 成功；1 错误；4 重复尝试上限。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    EXIT_BLOCKED, EXIT_ERROR, exclusive_write_text, load_yaml, print_zh,
)

TYPES = {
    # type: (记录 ID 前缀, Canonical Path 相对实例根, 模板文件, 记录形态)
    "bug":     ("BUG",     "work/bugs",          "BUG-TEMPLATE.md",       "file"),
    "feature": ("FEAT",    "work/features",      None,                    "dir"),
    "know":    ("KNOW",    "knowledge/domains",  None,                    "file_in_domain"),
    "kc":      ("KC",      "knowledge/candidates", "CANDIDATE-TEMPLATE.md", "file"),
    "api":     ("API",     "work/api-contracts", "API-CONTRACT-TEMPLATE.md", "file"),
    "adr":     ("ADR",     "work/decisions",     "ADR-TEMPLATE.md",       "file"),
    "int":     ("INT",     "work/integration",   "INTEGRATION-TEMPLATE.md", "file"),
    "handoff": ("HANDOFF", "work/handoffs",      "HANDOFF-TEMPLATE.md",   "file"),
}
MAX_RETRY = 100
PRODUCT_ROOT = Path(__file__).resolve().parents[2]


def derive_project_code(profile: dict) -> str:
    pid = profile["project"]["id"]
    code = pid.replace("-", "").upper()
    if not code or not ("A" <= code[0] <= "Z"):
        code = "P" + code
    return code


def fill_template(template: Path, record_id: str) -> str:
    """把模板 Frontmatter / 标题中的占位 ID 替换为真实 ID（其余内容保持模板原样）。"""
    text = template.read_text(encoding="utf-8")
    # 模板 Frontmatter 使用示例 ID（如 BUG-MYAPP-001 / FEAT-MYAPP-001）
    text = re.sub(r"^id:\s*[A-Z]+-[A-Z0-9]*-[0-9]{3,}\s*$",
                  f"id: {record_id}", text, count=1, flags=re.M)
    text = re.sub(r"^feature_id:\s*FEAT-[A-Z0-9]*-[0-9]{3,}\s*$",
                  f"feature_id: {record_id}", text, count=1, flags=re.M)
    text = re.sub(r"^# (BUG|FEAT)-[A-Z0-9]*-[0-9]{3,}",
                  rf"# {record_id}", text, count=1, flags=re.M)
    return text


def run(args: argparse.Namespace) -> int:
    instance = Path(args.instance).resolve()
    profile_path = instance / "project" / "PROFILE.yaml"
    if not profile_path.exists():
        print_zh("[阻断] 未找到 project/PROFILE.yaml；PROJECT-CODE 依赖 project.id（先完成 B1）。")
        return EXIT_BLOCKED
    profile = load_yaml(profile_path)
    code = derive_project_code(profile)
    prefix, rel_dir, template_name, shape = TYPES[args.type]
    directory = instance / rel_dir
    if args.type == "know":
        domain = args.domain or "general"
        directory = directory / domain
    if args.type == "feature":
        directory = directory  # feature 目录本身按 <FEAT-ID>-<slug> 创建

    for attempt in range(MAX_RETRY):
        seq = scan_and_next(directory, prefix, code)
        record_id = f"{prefix}-{code}-{seq:03d}"
        if shape == "dir":
            target = directory / f"{record_id}-{args.slug}"
            try:
                target.mkdir(parents=True)
                feat_tpl = PRODUCT_ROOT / "templates" / "FEATURE-TEMPLATE.md"
                tasks_tpl = PRODUCT_ROOT / "templates" / "TASKS-TEMPLATE.md"
                if feat_tpl.exists():
                    (target / "FEATURE.md").write_text(fill_template(feat_tpl, record_id), encoding="utf-8")
                if tasks_tpl.exists():
                    tasks_text = fill_template(tasks_tpl, record_id)
                    tasks_text = re.sub(r"^id:\s*FEAT-[A-Z0-9]*-[0-9]{3,}\s*$",
                                        f"id: {record_id}", tasks_text, count=1, flags=re.M)
                    (target / "TASKS.md").write_text(tasks_text, encoding="utf-8")
                print_zh(f"[OK] Feature 目录已创建（独占）：{target.relative_to(instance)}")
                print_zh(f"     记录 ID：{record_id}（序号由 Canonical Path 扫描得出，未建第二份序号库）")
                return 0
            except FileExistsError:
                continue  # 冲突：重新扫描下一个序号
        else:
            template = PRODUCT_ROOT / "templates" / template_name if template_name else None
            suffix = args.slug
            if shape == "file_in_domain":
                target = directory / f"{record_id}-{args.slug}.md"
            else:
                target = directory / f"{record_id}-{args.slug}.md"
            content = fill_template(template, record_id) if template and template.exists() \
                else f"# {record_id}：{args.slug}\n"
            if exclusive_write_text(target, content):
                print_zh(f"[OK] 记录文件已创建（独占）：{target.relative_to(instance)}")
                print_zh(f"     记录 ID：{record_id}（序号由 Canonical Path 扫描得出，未建第二份序号库）")
                return 0
            continue  # 已存在：重新扫描下一个序号
    print_zh(f"[阻断] 连续 {MAX_RETRY} 次序号冲突，请检查 {directory} 是否存在异常文件名。")
    return EXIT_BLOCKED


def scan_and_next(directory: Path, prefix: str, code: str) -> int:
    pat = re.compile(rf"^{re.escape(prefix)}-{re.escape(code)}-(\d{{3,}})")
    max_seq = 0
    if directory.exists():
        for entry in directory.iterdir():
            m = pat.match(entry.name)
            if m:
                max_seq = max(max_seq, int(m.group(1)))
    return max_seq + 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS 最小 ID 创建辅助（独占创建，序号从 Canonical Path 扫描）")
    ap.add_argument("--instance", required=True)
    ap.add_argument("--type", required=True, choices=sorted(TYPES))
    ap.add_argument("--slug", required=True, help="记录文件名短标题（kebab-case）")
    ap.add_argument("--domain", help="know 类型所需的知识域 ID（knowledge/domains/<domain-id>/）")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", args.slug):
        print_zh("[错误] slug 必须是 kebab-case（小写字母/数字/连字符）。")
        return EXIT_ERROR
    try:
        return run(args)
    except Exception as e:  # noqa: BLE001
        print_zh(f"[错误] {e}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
