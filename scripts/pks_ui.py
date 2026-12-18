# -*- coding: utf-8 -*-
"""PKS CLI 统一终端输出工具（仅 Python 标准库）。

职责：
- 统一中文状态标识（内部保留英文枚举 / 常量，显示时映射为简体中文）；
- 颜色仅在支持颜色的交互终端启用，遵循 NO_COLOR；无颜色时仍可读；
- Unicode 框线在终端编码不支持时自动降级为 ASCII；
- Banner、信息区块、键值行与状态行的统一布局（中文字符宽度按双宽计算）。

约定：本模块不读写业务数据、不访问网络、不依赖第三方库。
"""
from __future__ import annotations

import os
import sys
import unicodedata

# 内部状态枚举（英文）→ 显示中文
STATUS_LABELS = {
    "running": "执行中",
    "done": "完成",
    "passed": "通过",
    "success": "完成",
    "warning": "警告",
    "warn": "警告",
    "failed": "失败",
    "error": "失败",
    "skipped": "跳过",
    "pending": "待确认",
    "blocked": "阻断",
    "paused": "暂停",
    "info": "提示",
}

# 兼容子脚本内部沿用的英文状态词（如 pks_check / validate_instance）
STATUS_ALIASES = {
    "pass": "passed", "Passed": "passed", "passed": "passed",
    "fail": "failed", "Failed": "failed", "failed": "failed",
    "skip": "skipped", "Skipped": "skipped", "skipped": "skipped",
    "block": "blocked", "Blocked": "blocked", "blocked": "blocked",
    "DONE": "done", "RUNNING": "running", "WARNING": "warning",
    "FAILED": "failed", "SKIPPED": "skipped",
}

STATUS_STYLES = {
    "running": "36",   # 青色
    "done": "32",      # 绿色
    "passed": "32",    # 绿色
    "success": "32",
    "warning": "33",   # 黄色
    "warn": "33",
    "pending": "33",
    "paused": "33",
    "failed": "31",    # 红色
    "error": "31",
    "blocked": "31",
    "skipped": "90",   # 灰色
    "info": "36",
}

BOX_WIDTH = 62
ANSI_RESET = "\033[0m"


def normalize_status(status: str) -> str:
    """把内部/别名状态词归一化为内部小写枚举。"""
    if status in STATUS_LABELS:
        return status
    return STATUS_ALIASES.get(status, str(status).strip().lower())


def status_label(status: str) -> str:
    """返回状态的中文显示文字（不使用颜色或图标表达唯一状态）。"""
    key = normalize_status(status)
    return STATUS_LABELS.get(key, "提示")


def supports_color(stream=None) -> bool:
    """颜色仅在交互终端启用；遵循 NO_COLOR 环境变量与 PKS_NO_COLOR。"""
    if os.environ.get("NO_COLOR") not in (None, ""):
        return False
    if os.environ.get("PKS_NO_COLOR") not in (None, ""):
        return False
    s = stream if stream is not None else sys.stdout
    try:
        if not (hasattr(s, "isatty") and s.isatty()):
            return False
    except Exception:  # noqa: BLE001
        return False
    term = os.environ.get("TERM", "")
    return term != "dumb"


def supports_unicode(stream=None) -> bool:
    """判断当前输出流能否安全显示 Unicode 框线；PKS_ASCII=1 强制 ASCII 降级。"""
    if os.environ.get("PKS_ASCII") not in (None, "", "0"):
        return False
    s = stream if stream is not None else sys.stdout
    enc = getattr(s, "encoding", None) or "utf-8"
    try:
        "╔═║╗╚╝│┌┐└┘─".encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def colorize(text: str, status: str, stream=None) -> str:
    key = normalize_status(status)
    if not supports_color(stream):
        return text
    style = STATUS_STYLES.get(key)
    if not style:
        return text
    return f"\033[{style}m{text}{ANSI_RESET}"


def format_status(status: str, text: str = "", stream=None) -> str:
    """格式化为 `[中文状态] 文本`；颜色只修饰状态标识，不替代文字。"""
    label = colorize(f"[{status_label(status)}]", status, stream)
    return f"{label} {text}" if text else label


def display_width(text: str) -> int:
    """终端显示宽度（CJK 宽字符按 2 列计算）。"""
    width = 0
    for ch in str(text):
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def pad_display(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐（不截断超长内容）。"""
    pad = max(0, width - display_width(text))
    if align == "right":
        return " " * pad + text
    if align == "center":
        left = pad // 2
        return " " * left + text + " " * (pad - left)
    return text + " " * pad


def _box_chars(stream=None) -> dict:
    if supports_unicode(stream):
        return {"tl": "┌", "tr": "┐", "bl": "└", "br": "┘",
                "h": "─", "v": "│",
                "dtl": "╔", "dtr": "╗", "dbl": "╚", "dbr": "╝",
                "dh": "═", "dv": "║"}
    return {"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|",
            "dtl": "+", "dtr": "+", "dbl": "+", "dbr": "+", "dh": "=", "dv": "|"}


def banner_box(lines: list[str], stream=None, width: int = BOX_WIDTH,
               center: bool = False, double: bool = True) -> str:
    """绘制单线/双线文本盒，返回完整字符串（含框线）。"""
    c = _box_chars(stream)
    if double:
        tl, tr, bl, br, h, v = c["dtl"], c["dtr"], c["dbl"], c["dbr"], c["dh"], c["dv"]
    else:
        tl, tr, bl, br, h, v = c["tl"], c["tr"], c["bl"], c["br"], c["h"], c["v"]
    top = tl + h * (width + 2) + tr
    bottom = bl + h * (width + 2) + br
    rows = [top]
    for line in lines:
        rows.append(v + " " + pad_display(line, width, "center" if center else "left") + " " + v)
    rows.append(bottom)
    return "\n".join(rows)


def section(title: str, stream=None, width: int = BOX_WIDTH) -> str:
    """信息区块标题框（三行单线框）。"""
    c = _box_chars(stream)
    top = c["tl"] + c["h"] * (width + 2) + c["tr"]
    mid = c["v"] + " " + pad_display(title, width) + " " + c["v"]
    bottom = c["bl"] + c["h"] * (width + 2) + c["br"]
    return "\n".join([top, mid, bottom])


def product_banner(version: str, stream=None) -> str:
    """PKS CLI 统一 Banner；版本号由调用方从产品 Manifest 读取。"""
    lines = [
        "",
        "  PKS  项目知识系统",
        "  PROJECT KNOWLEDGE SYSTEM",
        "",
        "  项目初始化",
        "  PROJECT INITIALIZATION",
        "",
        f"  产品版本：{version}",
        "",
    ]
    return banner_box(lines, stream=stream, center=False, double=True)


def completion_banner(text: str = "初始化完成", stream=None) -> str:
    return banner_box(["", f"{text}", ""], stream=stream, center=True, double=True)
