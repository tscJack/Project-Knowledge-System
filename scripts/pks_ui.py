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


def _windows_vt_enabled(stream) -> bool:
    """Windows：检测并尝试启用控制台虚拟终端（VT）处理，避免 ANSI 原样打印。

    Windows 10 1511+ 的 conhost / Windows Terminal 支持 VT，但默认可能未开启
    ENABLE_VIRTUAL_TERMINAL_PROCESSING。仅当该标志可用（原有或成功启用）时才
    输出 ANSI；否则返回 False，走纯文本。非 Windows 或非控制台句柄返回 False。
    仅使用标准库 ctypes，不引入第三方依赖。
    """
    if os.name != "nt":
        return True  # 非 Windows 由 TERM / isatty 判断
    try:
        import ctypes
        from ctypes import wintypes
        # 仅对真实控制台流尝试；管道/重定向/字符串流无控制台句柄
        if getattr(stream, "fileno", None) is None:
            return False
        handle = ctypes.windll.kernel32.GetStdHandle(
            -11 if stream is sys.stdout else -12)  # STD_OUTPUT_HANDLE=-11, STD_ERROR=-12
        if handle in (None, 0, -1):  # INVALID_HANDLE_VALUE / 无句柄
            return False
        mode = wintypes.DWORD()
        if not ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False  # 非控制台（管道/文件）→ 不输出 ANSI
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        if mode.value & ENABLE_VIRTUAL_TERMINAL_PROCESSING:
            return True
        new_mode = mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if ctypes.windll.kernel32.SetConsoleMode(handle, new_mode):
            return True
        return False
    except Exception:  # noqa: BLE001
        return False  # 任何异常一律降级为纯文本，绝不把 ANSI 原样打印


def supports_color(stream=None) -> bool:
    """判断是否可安全输出 ANSI 颜色。

    规则（任一不满足即纯文本）：
    - NO_COLOR / PKS_NO_COLOR 非空 → 关闭；
    - 非 TTY（管道 / 重定向 / 捕获） → 关闭；
    - TERM=dumb → 关闭；
    - Windows：必须通过 ctypes 确认控制台 VT 处理可用（防止 ANSI 原样打印）。
    颜色仅为辅助，状态含义始终由中文文字表达。
    """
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
    if term == "dumb":
        return False
    if os.name == "nt":
        return _windows_vt_enabled(s)
    return True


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


def highlight(text: str, color: str = "36", *, bold: bool = True, stream=None) -> str:
    """对关键字段、输入项或辅助标签做轻量强调；不支持颜色时原样返回。"""
    if not supports_color(stream):
        return text
    style = f"1;{color}" if bold else color
    return f"\033[{style}m{text}{ANSI_RESET}"


def muted(text: str, stream=None) -> str:
    """将次要提示显示为低强调度文字。"""
    return highlight(text, "90", bold=False, stream=stream)


def colorize(text: str, status: str, stream=None) -> str:
    key = normalize_status(status)
    if not supports_color(stream):
        return text
    style = STATUS_STYLES.get(key)
    if not style:
        return text
    return f"\033[{style}m{text}{ANSI_RESET}"


def format_prompt(prompt: str, stream=None) -> str:
    """突出当前输入问题，并用另一种颜色标出选项、默认值或回车提示。"""
    if not supports_color(stream):
        return prompt
    start = prompt.find("[")
    if start < 0:
        return highlight(prompt, "36", stream=stream)
    end = prompt.find("]", start + 1)
    if end < 0:
        return highlight(prompt[:start], "36", stream=stream) + highlight(
            prompt[start:], "33", stream=stream
        )
    return (
        highlight(prompt[:start], "36", stream=stream)
        + highlight(prompt[start:end + 1], "33", stream=stream)
        + prompt[end + 1:]
    )


def format_navigation_hint(text: str, stream=None) -> str:
    """突出导航帮助中的操作命令，其他说明保持正常阅读强度。"""
    if not supports_color(stream):
        return text
    prefix, sep, body = text.partition("：")
    if not sep:
        return highlight(text, "36", stream=stream)
    body = body.replace(":back", highlight(":back", "33", stream=stream))
    body = body.replace(":cancel", highlight(":cancel", "33", stream=stream))
    body = body.replace("back", highlight("back", "33", stream=stream))
    body = body.replace("cancel", highlight("cancel", "33", stream=stream))
    return highlight(prefix + sep, "36", stream=stream) + body


def format_note(text: str, stream=None) -> str:
    """降低辅助说明标题的视觉权重，避免与当前问题争夺注意力。"""
    prefix, sep, body = text.partition("：")
    if not sep:
        return muted(text, stream=stream)
    return muted(prefix + sep, stream=stream) + body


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


def terminal_width(default: int = 78) -> int:
    """读取终端列宽；COLUMNS 优先，失败回退 default（40–240 之外视为无效）。"""
    raw = os.environ.get("COLUMNS")
    if raw:
        try:
            width = int(raw)
            if 40 <= width <= 240:
                return width
        except ValueError:
            pass
    try:
        import shutil
        width = shutil.get_terminal_size((default, 20)).columns
        return width if 40 <= width <= 240 else default
    except Exception:  # noqa: BLE001
        return default


def rule_line(stream=None, width: int | None = None) -> str:
    """单条水平分隔线（替代多重边框）。宽度按终端自适应。"""
    c = _box_chars(stream)
    use = width if width is not None else min(BOX_WIDTH, max(24, terminal_width() - 4))
    return c["h"] * use


def section(title: str, stream=None, width: int = BOX_WIDTH) -> str:
    """简洁分区标题：标题 + 单分隔线（替代旧三行框，减少重复边框）。"""
    return f"{title}\n{rule_line(stream, width=min(width, max(24, terminal_width() - 4)))}"


def product_banner(version: str, stream=None) -> str:
    """PKS CLI 统一 Banner（单线框）；版本号由调用方从 Manifest 读取。

    保留等宽框契约与关键文案（PKS / 项目知识系统 / PROJECT KNOWLEDGE SYSTEM /
    项目初始化 / 产品版本），仅将双线降为单线以减轻视觉重量。新向导使用
    brand_header()，本函数保留供 doctor 等既有调用与兼容测试。
    """
    lines = [
        "",
        "  PKS  项目知识系统",
        "  PROJECT KNOWLEDGE SYSTEM",
        "",
        f"  项目初始化 · 产品版本：{version}",
        "",
    ]
    return banner_box(lines, stream=stream, center=False, double=False)


def completion_banner(text: str = "初始化完成", stream=None) -> str:
    """简洁完成标识：分隔线 + 文本 + 分隔线（替代双线盒）。"""
    rule = rule_line(stream)
    return f"{rule}\n{text}\n{rule}"


# ---------------------------------------------------------------- 现代向导 UI
#
# 以下函数只负责展示、排版与终端能力适配，不含任何业务逻辑。
# 颜色/符号仅为辅助，状态含义始终由中文文字表达。

def brand_header(version: str, stream=None) -> str:
    """顶部品牌区：主品牌 + 英文辅助 + 版本，单分隔线，不占用大块终端空间。

    主标题保留 "PKS  项目知识系统" 双空格写法（既有 CLI 契约，效果图亦为
    PKS 与中文名分列），英文辅助名保留 "Project Knowledge System"。
    """
    return "\n".join([
        "PKS  项目知识系统",
        f"Project Knowledge System · 版本 {version}",
    ])


def welcome_block(stream=None) -> str:
    """精简欢迎区：一行标题 + 一行用途说明（不重复宣传、不铺陈原理）。"""
    return "\n".join([
        "初始化项目",
        "配置项目基本信息和代码仓库，为 AI Agent 准备项目知识环境。",
    ])


def step_nav(current: int, stream=None) -> str:
    """步骤导航：1 项目配置 > 2 仓库配置 > 3 确认初始化。

    仅描述整体流程与当前步骤（当前项加 `▶` 标记，支持颜色时用青色强调），
    不承载内容标题职责，避免与「项目基本信息」等分区标题语义重复。
    不提供"上一步/下一步"交互，仅反映真实进度，不虚报完成。
    """
    steps = ("项目配置", "仓库配置", "确认初始化")
    parts: list[str] = []
    for idx, name in enumerate(steps, 1):
        part = f"{idx} {name}"
        if idx == current:
            part = colorize(f"▶ {part}", "running", stream)
        parts.append(part)
    return " > ".join(parts)


def field_block(label: str, hint: str, *, required: bool = False,
                default: str = "", auto: str = "", mark: str = "",
                stream=None) -> str:
    """统一字段说明块：字段名（必填/选填/有默认值）+ 用途 + 默认值说明。

    - `default`：真正存在且固定的默认值 → 显示「默认值：…」；
    - `auto`：留空时由系统动态生成（非固定默认值）→ 单独一行说明；
    - `mark`：自定义字段语义标记（如"有默认值"），缺省按 required 推导；
    - 二者不同时出现，避免把动态推导规则误写成固定默认值。
    不含输入提示符，提示符由调用方的 input() 给出。
    """
    label_mark = mark or ("必填" if required else "选填")
    if required or "必" in label_mark or "至少" in label_mark:
        mark_color = "33"
    elif "默认" in label_mark:
        mark_color = "32"
    elif "选填" in label_mark:
        mark_color = "90"
    else:
        mark_color = "36"
    lines = [
        f"{highlight(label, '36', stream=stream)}"
        f"（{highlight(label_mark, mark_color, stream=stream)}）",
        "",
        hint,
    ]
    if default:
        lines.append(
            f"{highlight('默认值：', '36', stream=stream)}"
            f"{highlight(default, '32', stream=stream)}"
        )
    if auto:
        lines.append(format_note(auto, stream=stream))
    return "\n".join(lines)


def footer(stream=None) -> str:
    """底部页脚：PKS 主品牌 + 低调 LHM（全界面仅此一处，无作者前缀、无装饰）。"""
    left = "PKS · 项目知识系统"
    right = colorize("LHM", "skipped", stream) if supports_color(stream) else "LHM"
    width = min(BOX_WIDTH, max(32, terminal_width() - 4))
    gap = max(1, width - display_width(left) - display_width("LHM"))
    return left + " " * gap + right


def bullet(status: str, text: str, stream=None) -> str:
    """状态清单行：Unicode 用 ✓ / ! / ×，ASCII 用 [+] / [!] / [x]。

    符号只是辅助，状态含义由中文文字（成功/警告/失败）与状态词共同表达。
    """
    key = normalize_status(status)
    unicode_ok = supports_unicode(stream)
    if key in ("passed", "done", "success"):
        mark, word = ("✓", "完成") if unicode_ok else ("[+]", "完成")
    elif key in ("warning", "warn", "paused"):
        mark, word = ("!", "警告") if unicode_ok else ("[!]", "警告")
    elif key in ("failed", "error", "blocked"):
        mark, word = ("×", "失败") if unicode_ok else ("[x]", "失败")
    else:
        mark, word = ("·", "提示") if unicode_ok else ("[*]", "提示")
    body = f"{mark} {word} {text}"
    return colorize(body, key, stream) if supports_color(stream) else body
