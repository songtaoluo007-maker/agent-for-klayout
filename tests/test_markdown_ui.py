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
