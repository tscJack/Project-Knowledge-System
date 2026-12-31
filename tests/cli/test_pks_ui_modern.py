# -*- coding: utf-8 -*-
"""PKS CLI 初始化界面专业化改造的 UI 单元测试。

覆盖：
- 品牌区 / 欢迎语 / 步骤导航 / 字段说明 / 状态清单 / 页脚；
- Unicode 与 ASCII 降级；颜色支持与 NO_COLOR / PKS_NO_COLOR；
- 中文显示宽度、中英文混排对齐、长路径 / 长 URL、窄终端宽度；
- LHM 仅低调展示一次且无作者前缀；
- 初始化关键文案（向后兼容契约）仍在输出中。

运行方式（零第三方测试框架依赖，仅 Python 标准库 unittest）：
  python -m unittest discover -s tests/cli -p "test_pks_ui_modern.py" -v
"""
from __future__ import annotations

import io
import os
import re
import unittest
from unittest import mock

from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
import pks_ui as ui  # noqa: E402
sys.path.insert(0, str(PRODUCT_ROOT))
import pks  # noqa: E402


class _FakeStream:
    def __init__(self, encoding: str = "utf-8", tty: bool = False):
        self.encoding = encoding
        self._tty = tty
        self.buf = io.StringIO()

    def isatty(self):
        return self._tty

    def write(self, s):
        self.buf.write(s)

    def flush(self):
        pass

    def getvalue(self):
        return self.buf.getvalue()


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class TestBrandAndWelcome(unittest.TestCase):
    def test_brand_header_has_brand_english_and_version(self):
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            text = ui.brand_header("0.1.0-dev", stream=_FakeStream())
        self.assertIn("PKS  项目知识系统", text)
        self.assertIn("Project Knowledge System", text)
        self.assertIn("0.1.0-dev", text)
        self.assertNotIn("╔", text)  # 不再是双线大框

    def test_brand_header_no_heavy_box_or_long_rule(self):
        text = ui.brand_header("1.0", stream=_FakeStream())
        lines = text.splitlines()
        self.assertEqual(len(lines), 2)  # 仅两行，无长分隔线（避免窄终端折行）
        for ch in "╔╗╚╝─":
            self.assertNotIn(ch, text)

    def test_welcome_block_concise_and_chinese(self):
        text = ui.welcome_block(stream=_FakeStream())
        self.assertIn("初始化项目", text)
        self.assertIn("AI Agent", text)
        self.assertIn("项目知识环境", text)
        self.assertLess(len(text.splitlines()), 4)  # 精简为两行

    def test_no_redundant_project_init_title(self):
        text = ui.welcome_block(stream=_FakeStream())
        self.assertNotIn("欢迎使用 PKS", text)  # 去掉冗长欢迎


class TestStepNav(unittest.TestCase):
    def test_three_steps_and_current_marked(self):
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            t1 = ui.step_nav(1, stream=_FakeStream())
            t2 = ui.step_nav(2, stream=_FakeStream())
            t3 = ui.step_nav(3, stream=_FakeStream())
        for text in (t1, t2, t3):
            for name in ("项目配置", "仓库配置", "确认初始化"):
                self.assertIn(name, text)
        self.assertIn("1 项目配置", t1)
        self.assertIn("▶ 1 项目配置", t1)
        self.assertIn("▶ 2 仓库配置", t2)
        self.assertIn("▶ 3 确认初始化", t3)
        self.assertNotIn("▶ 1 项目配置", t2)

    def test_uses_arrow_separator_not_repeated_title(self):
        text = ui.step_nav(1, stream=_FakeStream())
        self.assertIn(" > ", text)
        self.assertNotIn("───", text)  # 不再用长分隔线
        self.assertNotIn("项目初始化配置", text)  # 不与内容标题重复

    def test_no_fake_completed_steps(self):
        text = ui.step_nav(1, stream=_FakeStream())
        self.assertNotIn("✓", text)  # 未执行步骤不虚报完成


class TestFieldBlock(unittest.TestCase):
    def test_required_marker_default_and_hint(self):
        text = ui.field_block("项目名称", "例如：BJRAEE AMS", required=True,
                              default="自动推导", stream=_FakeStream())
        self.assertIn("项目名称（必填）", text)
        self.assertIn("例如：BJRAEE AMS", text)
        self.assertIn("默认值：自动推导", text)
        self.assertNotIn("\n\n", text)  # 字段名称与说明紧凑排列
        self.assertIn("项目名称（选填）",
                      ui.field_block("项目名称", "提示", stream=_FakeStream()))

    def test_direct_enter_marker_uses_default_value_emphasis(self):
        field = ui.field_block(
            "工作区路径", "PKS 独立工作区。", default=r"D:\Projects\pks",
            mark="可直接回车", stream=_FakeStream()
        )
        self.assertIn("工作区路径（可直接回车）", field)
        self.assertIn(r"默认值：D:\Projects\pks", field)

    def test_auto_hint_distinct_from_default(self):
        text = ui.field_block("项目名称", "例如：BJRAEE AMS",
                              auto="留空时，PKS 将根据工作区或仓库名称自动生成。",
                              stream=_FakeStream())
        self.assertIn("项目名称（选填）", text)
        self.assertIn("留空时，PKS 将根据工作区或仓库名称自动生成。", text)
        self.assertNotIn("默认值：", text)  # 动态生成不写成固定默认值

    def test_optional_field_has_no_required(self):
        text = ui.field_block("PKS 实例目录", "存放目录", stream=_FakeStream())
        self.assertIn("PKS 实例目录（选填）", text)
        self.assertNotIn("（必填）", text)

    def test_long_default_not_broken(self):
        long_default = "D:\\very\\long\\workspace\\path\\" + ("x" * 80)
        text = ui.field_block("Workspace 路径", "工作区", default=long_default,
                              stream=_FakeStream())
        self.assertIn(long_default, text)


class TestBulletAndFooter(unittest.TestCase):
    def test_bullet_status_word_present_without_unicode(self):
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            ok = ui.bullet("passed", "完成项", stream=_FakeStream())
            warn = ui.bullet("warning", "警告项", stream=_FakeStream())
            fail = ui.bullet("failed", "失败项", stream=_FakeStream())
        self.assertIn("[+]", ok)
        self.assertIn("完成", ok)
        self.assertIn("[!]", warn)
        self.assertIn("[x]", fail)
        self.assertIn("失败", fail)

    def test_bullet_unicode_symbols(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PKS_ASCII", None)
            ok = ui.bullet("passed", "完成项", stream=_FakeStream())
            fail = ui.bullet("failed", "失败项", stream=_FakeStream())
        self.assertIn("✓", ok)
        self.assertIn("×", fail)

    def test_footer_lhm_lowkey_once_no_author_prefix(self):
        text = ui.footer(stream=_FakeStream())
        self.assertIn("PKS", text)
        self.assertIn("项目知识系统", text)
        self.assertEqual(text.count("LHM"), 1)
        self.assertNotIn("作者", text)
        self.assertNotIn("Author", text)
        # LHM 位于行尾辅助位置，不是标题
        self.assertTrue(text.rstrip().endswith("LHM"))

    def test_footer_no_color_when_not_tty(self):
        text = ui.footer(stream=_FakeStream(tty=False))
        self.assertNotIn("\033[", text)


class TestTerminalCompat(unittest.TestCase):
    def test_narrow_terminal_rule_width(self):
        with mock.patch.dict(os.environ, {"COLUMNS": "42", "PKS_ASCII": "1"}):
            rule = ui.rule_line(stream=_FakeStream())
        self.assertEqual(len(rule), 38)  # min(BOX_WIDTH=62, max(24, 42-4))

    def test_display_width_cjk_double(self):
        self.assertEqual(ui.display_width("中文"), 4)
        self.assertEqual(ui.display_width("ab中"), 4)
        self.assertEqual(ui.display_width("abc"), 3)

    def test_pad_display_cjk_alignment(self):
        padded = ui.pad_display("中文", 8)
        self.assertEqual(ui.display_width(padded), 8)

    def test_color_only_when_tty_and_no_color_respected(self):
        tty = _FakeStream(tty=True)
        with mock.patch.object(ui, "_windows_vt_enabled", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            for k in ("NO_COLOR", "PKS_NO_COLOR", "PKS_ASCII", "TERM"):
                os.environ.pop(k, None)
            colored = ui.bullet("passed", "项", stream=tty)
            self.assertIn("\033[", colored)
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                plain = ui.bullet("passed", "项", stream=tty)
            self.assertNotIn("\033[", plain)
        # 无论有无颜色，中文语义都在
        self.assertIn("完成", _ANSI.sub("", colored))

    def test_windows_vt_unavailable_no_ansi_leak(self):
        """P0 回归：Windows 终端 isatty=True 但 VT 不可用时，绝不输出 ANSI。

        复现用户场景：TERM=xterm + isatty=True + VT 检测失败。
        """
        tty_like = _FakeStream(tty=True)  # 无真实控制台句柄
        with mock.patch.dict(os.environ, {"TERM": "xterm"}, clear=False), \
                mock.patch.object(ui.os, "name", "nt"), \
                mock.patch.object(ui, "_windows_vt_enabled", return_value=False):
            self.assertFalse(ui.supports_color(tty_like))
            for text in (ui.step_nav(1, stream=tty_like),
                         ui.format_status("done", "完成", stream=tty_like),
                         ui.bullet("passed", "完成项", stream=tty_like),
                         ui.footer(stream=tty_like)):
                self.assertNotIn("\033[", text)

    def test_ansi_only_when_vt_available(self):
        """VT 可用时颜色正常启用（颜色能力未被完全删除）。"""
        tty_like = _FakeStream(tty=True)
        with mock.patch.dict(os.environ, {"TERM": "xterm"}, clear=False), \
                mock.patch.object(ui.os, "name", "nt"), \
                mock.patch.object(ui, "_windows_vt_enabled", return_value=True):
            self.assertTrue(ui.supports_color(tty_like))
            self.assertIn("\033[", ui.step_nav(1, stream=tty_like))

    def test_non_tty_no_ansi_even_with_vt(self):
        """非 TTY（管道/捕获）即使 VT 可用也不输出 ANSI。"""
        with mock.patch.dict(os.environ, {"TERM": "xterm"}, clear=False), \
                mock.patch.object(ui, "_windows_vt_enabled", return_value=True):
            self.assertNotIn("\033[", ui.step_nav(1, stream=_FakeStream(tty=False)))

    def test_long_url_display_width_still_consistent(self):
        long_url = "https://git.example.com/org/" + ("a" * 90) + ".git"
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            text = ui.product_banner("1.0", stream=_FakeStream())
        self.assertIn("PKS  项目知识系统", text)
        self.assertIn("+", text)
        self.assertIn("|", text)
        self.assertGreater(ui.display_width(long_url), 90)  # 宽度计算正确


class TestBrandCompatibility(unittest.TestCase):
    def test_product_banner_keeps_contract(self):
        stream = _FakeStream()
        text = ui.product_banner("0.1.0-dev", stream=stream)
        for phrase in ("PKS  项目知识系统", "PROJECT KNOWLEDGE SYSTEM",
                       "项目初始化", "产品版本：0.1.0-dev"):
            self.assertIn(phrase, text)
        widths = {ui.display_width(l) for l in text.splitlines()}
        self.assertEqual(len(widths), 1)
        self.assertEqual(len(text.splitlines()[0]) - 2, ui.BOX_WIDTH + 2)

    def test_section_keeps_title_and_single_rule(self):
        with mock.patch.dict(os.environ, {"PKS_ASCII": "1"}):
            text = ui.section("一、项目初始化配置", stream=_FakeStream())
        self.assertIn("一、项目初始化配置", text)
        self.assertNotIn("╔", text)
        self.assertEqual(len(text.splitlines()), 2)

    def test_init_preserves_key_wording(self):
        """初始化输出仍含关键文案（向后兼容契约）。"""
        plan = pks.InitPlan(
            project_name="演示", project_id="demo", workspace="/tmp/demo",
            instance_name=pks.INSTANCE_NAME,
            repositories=[pks.RepositorySpec(
                id="backend", clone_url="https://git.example.com/a/b.git",
                target_name="backend", branch="feature/login")])
        text = pks.render_plan(plan, "AGENTS.md", "will_create", [], resume=False)
        for phrase in ("三、初始化计划", "代码分支    ：feature/login",
                       "项目基本信息：", "代码仓库："):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
