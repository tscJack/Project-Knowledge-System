# -*- coding: utf-8 -*-
"""实例配置与状态校验（validate_instance）。

校验 .pks/config.yaml、.pks/bootstrap-state.yaml、project/PROFILE.yaml（若存在）
是否符合对应 JSON Schema，并核对 overall_status 是否等于由阶段状态派生的值
（Bootstrap 设计 §4.2：overall_status 是派生摘要，不得手写为别的值）。

用法：python scripts/validate_instance.py --instance <实例根>
退出码：0 全部通过；1 存在 Failed。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pks_bootstrap_common import (  # noqa: E402
    derive_overall_status, load_yaml, print_zh, validate_against,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PKS 实例配置/状态/Profile 校验")
    ap.add_argument("--instance", required=True)
    args = ap.parse_args(argv)
    instance = Path(args.instance).resolve()
    failures = 0

    def check(label, ok, detail=""):
        nonlocal failures
        print_zh(f"[{'Passed' if ok else 'Failed'}] {label}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures += 1

    # config.yaml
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
    profile_path = instance / "project" / "PROFILE.yaml"
    if profile_path.exists():
        profile = load_yaml(profile_path)
        errs = validate_against(profile, "project-profile.schema.json")
        check("project/PROFILE.yaml -> project-profile.schema.json", not errs, "; ".join(errs[:3]))
    else:
        check("project/PROFILE.yaml exists", True, "B1 未执行（可选，跳过不计失败）")

    print_zh()
    print_zh(f"SUMMARY: {'ALL Passed' if failures == 0 else f'{failures} Failed'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
