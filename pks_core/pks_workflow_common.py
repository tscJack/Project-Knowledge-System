# -*- coding: utf-8 -*-
"""Shared Markdown/frontmatter helpers used by BUG and Feature workflows."""
from __future__ import annotations

import re
from pathlib import Path


def load_yaml_text(text: str):
    import yaml
    return yaml.safe_load(text)


def dump_yaml_text(data) -> str:
    import yaml
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def split_markdown_frontmatter(text: str) -> tuple[dict, str, str]:
    """Return (frontmatter mapping, raw YAML text, Markdown body)."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not match:
        return {}, "", text
    raw_yaml = match.group(1)
    return load_yaml_text(raw_yaml), raw_yaml, text[match.end():]


def save_markdown_frontmatter(path: Path, frontmatter: dict, body: str) -> None:
    path.write_text(
        f"---\n{dump_yaml_text(frontmatter)}---\n{body}",
        encoding="utf-8",
        newline="\n",
    )


def find_markdown_section(
    body: str, *headings: str, allow_heading_suffix: bool = False
) -> re.Match[str] | None:
    """Find a level-two Markdown section while preserving each workflow's title rule."""
    heading_pattern = r"[^\n]*" if allow_heading_suffix else r"[ \t]*"
    for heading in headings:
        match = re.search(
            rf"^## {re.escape(heading)}{heading_pattern}\n(.*?)(?=^## |\Z)",
            body,
            re.S | re.M,
        )
        if match:
            return match
    return None
