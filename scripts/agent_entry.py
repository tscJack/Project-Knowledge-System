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
    r"(?:不(?:要|应|得|可|能|会)?|禁止|避免|"
    r"\b(?:never|not)\b|do\s+not|don't|cannot\s+|must\s+not|should\s+not|avoid\s+)",
    re.IGNORECASE,
)
_POINTER_RE = re.compile(r"\.pks-workspace\.yaml", re.IGNORECASE)
_INSTANCE_FIELD_RE = re.compile(r"\bpks_instance_path\b", re.IGNORECASE)
_AGENTS_FILE_RE = re.compile(r"\bAGENTS\.md\b", re.IGNORECASE)
_INSTANCE_AGENT_RE = re.compile(r"project-pks[\\/]+AGENTS\.md", re.IGNORECASE)


def _active_instruction_text(text: str) -> str:
    """移除 HTML 注释和围栏代码块，避免示例或注释被误认作真实指令。"""
    content = re.sub(r"(?s)<!--.*?-->", " ", text)
    return re.sub(
        r"(?ms)^\s*(?P<fence>(?:\x60{3,}|~{3,})).*?^\s*(?P=fence)\s*$",
        " ",
        content,
    )


def _has_positive_action_before(line: str, target_start: int) -> bool:
    """目标路径前必须存在直接相关的正向动作；忽略被否定的动作。

    只检查目标前 32 个字符，并以最近的动作词为准，避免同一行中
    与路径无关的其他动作把否定指令误判为有效定位。
    """
    prefix = line[max(0, target_start - 32):target_start]
    actions = list(_ACTION_RE.finditer(prefix))
    if not actions:
        return False
    action = actions[-1]
    if re.search(r"[，,；;。.!?！？]", prefix[action.end():]):
        return False
    action_prefix = prefix[max(0, action.start() - 32):action.start()]
    return not _NEGATED_ACTION_RE.search(action_prefix)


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
    pointer_step = False
    instance_step = False
    legacy_step = False
    for line in lines:
        pointer = _POINTER_RE.search(line)
        instance_field = _INSTANCE_FIELD_RE.search(line)
        agents_file = _AGENTS_FILE_RE.search(line)
        legacy_agent = _INSTANCE_AGENT_RE.search(line)

        if pointer and instance_field and pointer.start() < instance_field.start():
            pointer_step = (
                _has_positive_action_before(line, pointer.start())
                and _has_positive_action_before(line, instance_field.start())
            )
        if instance_field and agents_file and instance_field.start() < agents_file.start():
            instance_step = _has_positive_action_before(line, agents_file.start())
        if legacy_agent:
            legacy_step = _has_positive_action_before(line, legacy_agent.start())

        if pointer_step and instance_step:
            break
    return (pointer_step and instance_step) or legacy_step


def claude_entry_delegates_to_agents(text: str) -> bool:
    """仅接受有效文本中的独立 @AGENTS.md 委托指令。"""
    if not isinstance(text, str) or not text.strip():
        return False
    content = _active_instruction_text(text)
    return any(line.strip().casefold() == "@agents.md" for line in content.splitlines())
