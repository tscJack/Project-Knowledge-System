# -*- coding: utf-8 -*-
"""Workspace Agent 入口定位契约的纯标准库检查。

此模块只判断入口文本是否明确描述了可执行的 Workspace → Instance → AGENTS 链。
它不能证明某个 Agent / Harness 运行时确实读取了这些文件。
"""
from __future__ import annotations

import re


_ACTION_RE = re.compile(
    r"(?:读取|解析|加载|打开|进入|跟随|\b(?:read|resolve|load|open|enter|follow)\b)",
    re.IGNORECASE,
)
_NEGATED_ACTION_RE = re.compile(
    r"(?:不(?:要|应|得|可|能|会)?|禁止|避免|never\s+|do\s+not\s+|don't\s+)",
    re.IGNORECASE,
)
_POINTER_RE = re.compile(r"\.pks-workspace\.yaml", re.IGNORECASE)
_INSTANCE_FIELD_RE = re.compile(r"\bpks_instance_path\b", re.IGNORECASE)
_AGENTS_FILE_RE = re.compile(r"\bAGENTS\.md\b", re.IGNORECASE)
_INSTANCE_AGENT_RE = re.compile(r"project-pks[\\/]+AGENTS\.md", re.IGNORECASE)


def _active_instruction_text(text: str) -> str:
    """移除 HTML 注释和围栏代码块，避免示例或注释被误认作真实指令。"""
    content = re.sub(r"(?s)<!--.*?-->", " ", text)
    return re.sub(r"(?ms)^\s*```.*?^\s*```\s*$", " ", content)


def _has_positive_action(line: str) -> bool:
    """检查动作词；忽略紧邻动作之前的否定表达。"""
    for match in _ACTION_RE.finditer(line):
        prefix = line[max(0, match.start() - 12):match.start()]
        if _NEGATED_ACTION_RE.search(prefix):
            continue
        return True
    return False


def agent_entry_is_linked(text: str) -> bool:
    """入口必须明确定位 Workspace 指针及其 Instance AGENTS.md。

    接受：
    - 同一有效指令行读取 .pks-workspace.yaml 并解析 pks_instance_path；
    - 有效指令行按 pks_instance_path 读取对应 AGENTS.md；
    - 兼容旧式明确读取 project-pks/AGENTS.md 的入口。

    普通目录名 / 指针文件名提及、否定指令、HTML 注释和 fenced code 示例均不算。
    """
    if not isinstance(text, str) or not text.strip():
        return False

    lines = _active_instruction_text(text).splitlines()
    pointer_step = any(
        _POINTER_RE.search(line)
        and _INSTANCE_FIELD_RE.search(line)
        and _has_positive_action(line)
        for line in lines
    )
    instance_step = any(
        _INSTANCE_FIELD_RE.search(line)
        and _AGENTS_FILE_RE.search(line)
        and _has_positive_action(line)
        for line in lines
    )
    legacy_step = any(
        _INSTANCE_AGENT_RE.search(line) and _has_positive_action(line)
        for line in lines
    )
    return (pointer_step and instance_step) or legacy_step


def claude_entry_delegates_to_agents(text: str) -> bool:
    """仅接受有效文本中的独立 @AGENTS.md 委托指令。"""
    if not isinstance(text, str) or not text.strip():
        return False
    content = _active_instruction_text(text)
    return any(line.strip().casefold() == "@agents.md" for line in content.splitlines())
