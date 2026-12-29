# -*- coding: utf-8 -*-
"""Workspace Agent 入口定位契约的纯标准库检查。

此模块只判断入口文本是否明确描述了可执行的 Workspace → Instance → AGENTS 链。
它不能证明某个 Agent / Harness 运行时确实读取了这些文件。
"""
from __future__ import annotations

import re


_ACTION_RE = re.compile(
    r"(?:读取|解析|加载|打开|进入|跟随|read|resolve|load|open|enter|follow)",
    re.IGNORECASE,
)
_POINTER_RE = re.compile(r"\.pks-workspace\.yaml", re.IGNORECASE)
_INSTANCE_FIELD_RE = re.compile(r"\bpks_instance_path\b", re.IGNORECASE)
_INSTANCE_AGENT_RE = re.compile(
    r"project-pks[\\/]+AGENTS\.md", re.IGNORECASE
)


def agent_entry_is_linked(text: str) -> bool:
    """判断入口是否包含显式定位链；注释、代码块和普通目录名不算有效引用。

    当前契约：
    1. 读取 Workspace 的 .pks-workspace.yaml 并解析 pks_instance_path；
    2. 按该字段进入 Instance，并读取 Instance 的 AGENTS.md。

    兼容旧式固定目录引用：明确执行读取 project-pks/AGENTS.md。
    """
    if not isinstance(text, str) or not text.strip():
        return False

    content = re.sub(r"(?s)<!--.*?-->", " ", text)
    content = re.sub(r"(?ms)^\s*```.*?^\s*```\s*$", " ", content)

    pointer_step = any(
        _POINTER_RE.search(line)
        and _INSTANCE_FIELD_RE.search(line)
        and _ACTION_RE.search(line)
        for line in content.splitlines()
    )
    instance_step = any(
        _INSTANCE_FIELD_RE.search(line)
        and re.search(r"\bAGENTS\.md\b", line, re.IGNORECASE)
        and _ACTION_RE.search(line)
        for line in content.splitlines()
    )
    legacy_step = any(
        _INSTANCE_AGENT_RE.search(line) and _ACTION_RE.search(line)
        for line in content.splitlines()
    )
    return (pointer_step and instance_step) or legacy_step
