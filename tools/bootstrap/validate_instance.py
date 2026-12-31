# -*- coding: utf-8 -*-
"""实例配置与状态校验（validate_instance）。

校验 .pks/config.yaml、.pks/bootstrap-state.yaml、project/PROFILE.yaml（若存在）
是否符合对应 JSON Schema，并核对 overall_status 是否等于由阶段状态派生的值
（Bootstrap 设计 §4.2：overall_status 是派生摘要，不得手写为别的值）。

用法：python tools/bootstrap/validate_instance.py --instance <实例根>
退出码：0 全部通过；1 存在 Failed。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_bootstrap_common import (  # noqa: E402
    derive_overall_status, load_yaml, print_zh, validate_against,
)
from pks_paths import lifecycle_consistency_errors  # noqa: E402
import pks_ui as ui  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS 实例配置/状态/Profile 校验")
    ap.add_argument("--instance", required=True)
    args = ap.parse_args(argv)
    instance = Path(args.instance).resolve()
    failures = 0
    passed = 0
    skipped = 0

    def check(label, ok, detail="", skipped_row: bool = False):
        nonlocal failures, passed, skipped
        if skipped_row:
            status = "skipped"
            skipped += 1
        elif ok:
            status = "passed"
            passed += 1
        else:
            status = "failed"
            failures += 1
        print_zh(ui.format_status(status, label) + (f" — {detail}" if detail else ""))

    # config.yaml
    config = None
    config_path = instance / ".pks" / "config.yaml"
    if config_path.exists():
        config = load_yaml(config_path)
        errs = validate_against(config, "config.schema.json")
        check(".pks/config.yaml -> config.schema.json", not errs, "; ".join(errs[:3]))
    else:
        check(".pks/config.yaml exists", False, "未找到（B0 必建）")

    # bootstrap-state.yaml + overall_status 派生核对
    state_path = instance / ".pks" / "bootstrap-state.yaml"
    if state_path.exists():
        state = load_yaml(state_path)
        errs = validate_against(state, "bootstrap-state.schema.json")
        check(".pks/bootstrap-state.yaml -> bootstrap-state.schema.json", not errs, "; ".join(errs[:3]))
        if not errs:
            derived = derive_overall_status(state["bootstrap"]["stages"])
            written = state["bootstrap"]["overall_status"]
            check("overall_status == derived(stages)", derived == written,
                  f"derived={derived} written={written}")
    else:
        check(".pks/bootstrap-state.yaml exists", False, "未找到（B0 必建）")

    # project/PROFILE.yaml（B1 产物，可选）
    profile = None
    profile_path = instance / "project" / "PROFILE.yaml"
    if profile_path.exists():
        profile = load_yaml(profile_path)
        errs = validate_against(profile, "project-profile.schema.json")
        check("project/PROFILE.yaml -> project-profile.schema.json", not errs, "; ".join(errs[:3]))
    else:
        check("project/PROFILE.yaml exists", True, "B1 未执行（可选，跳过不计失败）",
              skipped_row=True)

    # Repository 生命周期一致性（Config 为操作依据，Profile 为可读投影）
    if isinstance(config, dict):
        lc_errs = lifecycle_consistency_errors(config, profile if isinstance(profile, dict) else None)
        check("Config / Profile Repository 生命周期一致", not lc_errs, "; ".join(lc_errs[:3]))

    print_zh()
    print_zh(f"实例配置校验摘要：通过={passed} 失败={failures} 跳过={skipped}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
