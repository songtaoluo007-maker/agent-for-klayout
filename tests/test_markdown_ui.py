"""Tests for v3 rich Markdown renderer (tables, fenced code, streaming safety) and backends."""

from __future__ import annotations

import sys
import types
from pathlib import Path

# Provide minimal stub for `pya` so UI pure-Python helpers can be unit-tested outside KLayout GUI.
if "pya" not in sys.modules:
    sys.modules["pya"] = types.ModuleType("pya")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_channel.backends import format_elapsed, format_token_count, list_backends
from agent_channel.ui.markdown import render_inline_md, render_markdown_html


def test_markdown_renders_tables_and_fenced_code_and_streaming_cursor():
    md = """## 版图检查结果

| 层号 | 图形数 | 说明 |
| --- | --- | --- |
| `1/0` | 12 | **金属互连** |
| `2/0` | 4 | 焊盘 |

```python
box = [0, 0, 50, 50]
```

> 所有坐标已吸附 `0.001 µm` 网格。
"""
    html = render_markdown_html(md, streaming=True)
    assert "<table" in html
    assert "<th" in html and "层号" in html
    assert "<b>金属互连</b>" in html
    assert "<pre" in html and "box = [0, 0, 50, 50]" in html
    assert "border-left:3px solid #93C5FD" in html
    assert "▍" in html


def test_markdown_handles_unclosed_code_fence_during_streaming():
    partial = "正在计算：\n```python\nfor i in range(4):\n    x = i * 10"
    html = render_markdown_html(partial, streaming=True)
    assert "<pre" in html
    assert "for i in range(4):" in html
    assert "▍" in html


def test_inline_md_protects_code_spans_from_bold_and_escapes_html():
    s = render_inline_md("用 `**raw**` 和 <tag> 与 **加粗**")
    assert "&lt;tag&gt;" in s
    assert "**raw**" in s
    assert "<b>加粗</b>" in s


def test_backends_list_excludes_stub_and_formats_cached_tokens():
    ids = [b["id"] for b in list_backends()]
    assert "deepseek" in ids
    assert "qwen" in ids
    assert "agy" in ids
    assert "stub" not in ids

    assert "缓存 800" in format_token_count({"usedTokens": 1200, "cachedTokens": 800})
    assert format_elapsed(1.84) == "1.8s"
    assert format_elapsed(75) == "1分15秒"


def test_markdown_inserts_soft_breaks_for_long_tokens_and_narrow_tables():
    md = (
        "图层列表：`31~37,40~46,48~50,56~59,61,68,132,136,138`\n\n"
        "| 规则项 | 示例文件名 | 用途 |\n"
        "| --- | --- | --- |\n"
        "| 最小线宽 | `Test_Panel_20250603_AI_rules.drc` | `drc_run` 核心规则 |"
    )
    html = render_markdown_html(md, max_width=320)
    assert "\u200b" in html
    assert "font-size:12px" in html
    assert "width='33%'" in html


def test_composer_enter_key_handles_pya_property_modifiers():
    # Regression test: in KLayout pya, QKeyEvent.modifiers is a non-callable property with .to_i().
    pya_mod = sys.modules["pya"]

    class _FakePlainTextEdit:
        def __init__(self, parent=None):
            self.super_keys = []

        def setObjectName(self, _n): pass
        def setFont(self, _f): pass
        def setPlaceholderText(self, _t): pass
        def setMinimumHeight(self, _h): pass
        def setMaximumHeight(self, _h): pass
        def setAcceptDrops(self, _b): pass
        def toPlainText(self): return "hello"
        def keyPressEvent(self, ev): self.super_keys.append(ev)

    class _FakeLabel:
        def __init__(self, *_a): pass
        def setObjectName(self, _n): pass
        def setFont(self, _f): pass
        def setWordWrap(self, _b): pass
        def setStyleSheet(self, _s): pass
        def setAttribute(self, *_a): pass
        def setAlignment(self, _a): pass
        def setGeometry(self, *_a): pass
        def setVisible(self, _v): pass

    class _FakeFlag:
        def __init__(self, value: int):
            self._v = value

        def to_i(self) -> int:
            return self._v

    class _FakeQt:
        ShiftModifier = _FakeFlag(0x02000000)
        ControlModifier = _FakeFlag(0x04000000)
        Key_Return = _FakeFlag(0x01000004)
        Key_Enter = _FakeFlag(0x01000005)
        Key_V = _FakeFlag(0x56)

    pya_mod.QPlainTextEdit = _FakePlainTextEdit
    pya_mod.QLabel = _FakeLabel
    pya_mod.QFont = type("_FakeFont", (), {})
    pya_mod.Qt = _FakeQt

    from agent_channel.ui.composer import ComposerInput

    sent = []
    inp = ComposerInput(lambda: sent.append("sent"))

    class _FakeEvent:
        def __init__(self, key_val: int, mod_val: int):
            self._key = key_val
            self.modifiers = _FakeFlag(mod_val)  # Non-callable property, just like KLayout pya!
            self.accepted = False

        def key(self):
            return self._key

        def accept(self):
            self.accepted = True

    ev_enter = _FakeEvent(0x01000004, 0)
    inp.keyPressEvent(ev_enter)
    assert sent == ["sent"]
    assert ev_enter.accepted is True
    assert len(inp.super_keys) == 0

    ev_shift_enter = _FakeEvent(0x01000004, 0x02000000)
    inp.keyPressEvent(ev_shift_enter)
    assert sent == ["sent"]  # Shift+Enter does NOT send, passes through to newline
    assert len(inp.super_keys) == 1
