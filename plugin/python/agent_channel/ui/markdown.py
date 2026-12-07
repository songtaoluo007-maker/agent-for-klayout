"""Streaming-safe Markdown to Qt RichText renderer (tables, fenced code, lists, headings)."""

from __future__ import annotations

import re

from .theme import CHAT_MONO_FACE


def escape_html(text: str) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def render_inline_md(text: str) -> str:
    # Protect inline code spans first so ** inside `code` is untouched.
    placeholders: list[str] = []

    def _stash_code(match):
        code = escape_html(match.group(1))
        idx = len(placeholders)
        placeholders.append(
            "<span style=\"font-family:'%s',Consolas,monospace; background:#EFECE4; "
            "color:#1E3A8A; padding:1px 4px;\">%s</span>" % (CHAT_MONO_FACE, code)
        )
        return "\x00CODE%d\x00" % idx

    raw = re.sub(r"`([^`\n]+)`", _stash_code, str(text or ""))
    s = escape_html(raw)

    def _link(match):
        label = match.group(1)
        href = match.group(2).replace("&amp;", "&").replace("'", "")
        href = href.replace("&", "&amp;")
        return "<a href='%s' style='color:#2563EB; text-decoration:underline;'>%s</a>" % (href, label)

    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", _link, s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*([^\*\n]+)\*(?!\*)", r"<i>\1</i>", s)

    for idx, html in enumerate(placeholders):
        s = s.replace("\x00CODE%d\x00" % idx, html)
    return s


def _is_table_sep(line: str) -> bool:
    stripped = line.strip().strip("|")
    if not stripped or "-" not in stripped:
        return False
    parts = [p.strip() for p in stripped.split("|")]
    return all(bool(re.match(r"^:?-{2,}:?$", p)) for p in parts if p != "")


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _render_table(header_line: str, body_lines: list[str]) -> str:
    headers = _split_table_row(header_line)
    rows = [_split_table_row(r) for r in body_lines]
    parts = [
        "<table cellspacing='0' cellpadding='5' width='100%' "
        "style='border-collapse:collapse; margin:6px 0; border:1px solid #DFDCD2; font-size:13px;'>"
    ]
    parts.append("<tr bgcolor='#F1EFE8'>")
    for h in headers:
        parts.append(
            "<th align='left' style='border:1px solid #DFDCD2; padding:4px 7px; color:#27272A;'>%s</th>"
            % render_inline_md(h)
        )
    parts.append("</tr>")
    for row in rows:
        parts.append("<tr bgcolor='#FFFFFF'>")
        for idx in range(len(headers)):
            cell = row[idx] if idx < len(row) else ""
            parts.append(
                "<td style='border:1px solid #E8E5DC; padding:4px 7px; color:#27272A;'>%s</td>"
                % render_inline_md(cell)
            )
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def _render_code_block(code_lines: list[str], lang: str = "") -> str:
    body = escape_html("\n".join(code_lines))
    head = (
        "<div style='color:#71717A; font-size:11px; margin-bottom:2px;'>%s</div>" % escape_html(lang)
        if lang
        else ""
    )
    return (
        "<table width='100%' cellspacing='0' cellpadding='8' bgcolor='#F3F1EB' "
        "style='margin:6px 0; border:1px solid #E4E1D8;'><tr><td>"
        + head
        + "<pre style=\"margin:0; font-family:'%s',Consolas,monospace; font-size:12px; "
        "color:#1E293B; white-space:pre-wrap;\">%s</pre>" % (CHAT_MONO_FACE, body)
        + "</td></tr></table>"
    )


def render_markdown_html(text: str, *, streaming: bool = False) -> str:
    """Convert Markdown text into rich Qt-safe HTML (supports tables, code, lists, quotes)."""
    lines = str(text or "").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        # Fenced code block (handles unclosed fence during live streaming)
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n and lines[i].strip().startswith("```"):
                i += 1
            out.append(_render_code_block(code_lines, lang))
            continue

        # Markdown table
        if "|" in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            header = line
            i += 2
            t_rows: list[str] = []
            while i < n and "|" in lines[i].strip() and lines[i].strip() != "":
                t_rows.append(lines[i])
                i += 1
            out.append(_render_table(header, t_rows))
            continue

        if stripped == "":
            if out and not out[-1].endswith("<div style='height:6px;'></div>"):
                out.append("<div style='height:6px;'></div>")
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            out.append("<hr style='border:none; border-top:1px solid #E4E1D8; margin:6px 0;'/>")
            i += 1
            continue

        if stripped.startswith("### "):
            out.append("<div style='font-weight:600; font-size:14px; margin:6px 0 2px 0;'>%s</div>" % render_inline_md(stripped[4:]))
            i += 1
            continue
        if stripped.startswith("## "):
            out.append("<div style='font-weight:600; font-size:15px; margin:8px 0 3px 0;'>%s</div>" % render_inline_md(stripped[3:]))
            i += 1
            continue
        if stripped.startswith("# "):
            out.append("<div style='font-weight:700; font-size:16px; margin:8px 0 4px 0;'>%s</div>" % render_inline_md(stripped[2:]))
            i += 1
            continue

        if stripped.startswith("> "):
            out.append(
                "<div style='border-left:3px solid #93C5FD; padding-left:8px; color:#52525B; margin:3px 0;'>%s</div>"
                % render_inline_md(stripped[2:])
            )
            i += 1
            continue

        if stripped.startswith(("- ", "* ", "• ")):
            out.append("<div style='margin:2px 0 2px 4px;'>• %s</div>" % render_inline_md(stripped[2:]))
            i += 1
            continue

        if re.match(r"^\d+\.\s+", stripped):
            out.append("<div style='margin:2px 0 2px 4px;'>%s</div>" % render_inline_md(stripped))
            i += 1
            continue

        out.append("<div style='margin:2px 0;'>%s</div>" % render_inline_md(line))
        i += 1

    html = "".join(out) or "&nbsp;"
    if streaming:
        html += "<span style='color:#93C5FD; font-weight:700;'>▍</span>"
    return html
