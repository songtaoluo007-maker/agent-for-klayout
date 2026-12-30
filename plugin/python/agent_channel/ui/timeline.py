"""Modular Qt Timeline row widgets, Preview Permission Card, and Ask-User Card."""

from __future__ import annotations

from typing import Any, Callable, Optional

import pya

from ..backends import format_turn_footer
from .markdown import escape_html, render_markdown_html
from .theme import (
    CHAT_FONT_QSS,
    CHAT_MONO_FACE,
    chat_qfont,
    enable_radius,
    plain_label,
    qt_enum,
    qt_get,
    set_responsive_width,
    set_rich_label,
)


def _pointing_cursor():
    return qt_enum(pya.Qt, "CursorShape", "PointingHandCursor")


def _set_cursor(widget) -> None:
    c = _pointing_cursor()
    if c is not None:
        try:
            widget.setCursor(c)
        except Exception:
            pass


def _make_frame(parent, css: str, name: str = "") -> Any:
    frame = pya.QFrame(parent)
    if name:
        frame.setObjectName(name)
    enable_radius(frame, css)
    set_responsive_width(frame)
    no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
    try:
        frame.setFrameShape(no_frame)
    except Exception:
        pass
    return frame


def _fit_button_text(text: str, max_px: int, px_per_char: float = 11.5) -> str:
    """Keep single-line QPushButton headers within available dock width cleanly."""
    s = str(text or "")
    max_chars = max(14, int(max_px / max(6.0, px_per_char)))
    if len(s) <= max_chars:
        return s
    return s[: max(10, max_chars - 3)] + "…  " + (s[-1] if s and s[-1] in ("▸", "▾") else "")


def _clear_layout(lay) -> None:
    if lay is None:
        return
    while True:
        try:
            n = int(lay.count())
        except Exception:
            break
        if n <= 0:
            break
        item = lay.takeAt(0)
        w = item.widget() if item is not None else None
        if w is not None:
            try:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            except Exception:
                pass


def build_timeline_row(parent, block: dict[str, Any], callbacks: dict[str, Callable], max_width: int = 340) -> dict[str, Any]:
    kind = str(block.get("kind") or "sys")
    wrap = pya.QWidget(parent)
    set_responsive_width(wrap)
    row: dict[str, Any] = {"kind": kind, "widget": wrap}

    if kind == "user":
        h = pya.QHBoxLayout(wrap)
        h.setContentsMargins(42, 0, 0, 0)
        h.setSpacing(0)
        h.addStretch(1)
        bubble = _make_frame(wrap, "QFrame#userBubble { background:#E8E5DC; border:none; border-radius:14px; }", "userBubble")
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(13, 8, 13, 8)
        inner.setSpacing(0)
        label = pya.QLabel(bubble)
        plain_label(label, "QLabel { color:#18181B; background:transparent; }", px=14)
        inner.addWidget(label)
        h.addWidget(bubble, 0)
        row["body"] = label
        row["bubble"] = bubble

    elif kind == "thought":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#thoughtBubble { background:#EFECE4; border:none; border-left:3px solid #C8C3B6; border-radius:8px; }",
            "thoughtBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(6, 4, 8, 6)
        inner.setSpacing(2)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
        set_responsive_width(toggle)
        _set_cursor(toggle)
        toggle.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#71717A; font-family:%s; "
            "font-size:12px; text-align:left; padding:3px 4px; }" % CHAT_FONT_QSS
        )
        body = pya.QLabel(bubble)
        plain_label(body, "QLabel { color:#636059; background:transparent; padding:2px 6px 4px 6px; }", px=12)
        inner.addWidget(toggle)
        inner.addWidget(body)
        v.addWidget(bubble)
        row["toggle"] = toggle
        row["body"] = body
        ident = str(block.get("id") or "")
        if callbacks.get("toggle_thought"):
            toggle.clicked += lambda *_a, i=ident: callbacks["toggle_thought"](i)

    elif kind == "plan":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#planCard { background:#FFFFFF; border:1px solid #DFDCD2; border-radius:12px; }",
            "planCard",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(10, 8, 10, 8)
        inner.setSpacing(4)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
        set_responsive_width(toggle)
        _set_cursor(toggle)
        toggle.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#1E40AF; font-family:%s; "
            "font-size:12px; font-weight:600; text-align:left; padding:2px 0; }" % CHAT_FONT_QSS
        )
        body = pya.QLabel(bubble)
        plain_label(body, "QLabel { color:#27272A; background:transparent; padding-top:2px; }", px=13)
        inner.addWidget(toggle)
        inner.addWidget(body)
        v.addWidget(bubble)
        row["toggle"] = toggle
        row["body"] = body
        ident = str(block.get("id") or "")
        if callbacks.get("toggle_plan"):
            toggle.clicked += lambda *_a, i=ident: callbacks["toggle_plan"](i)

    elif kind == "tool_group":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#toolGroupBubble { background:#F0EDE5; border:1px solid #E4E1D8; border-radius:10px; }",
            "toolGroupBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(8, 5, 8, 6)
        inner.setSpacing(2)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
        set_responsive_width(toggle)
        _set_cursor(toggle)
        toggle.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#3F3F46; font-family:%s; "
            "font-size:13px; text-align:left; padding:2px 2px; }" % CHAT_FONT_QSS
        )
        sub = pya.QLabel(bubble)
        plain_label(sub, "QLabel { color:#71717A; background:transparent; padding-left:16px; }", px=12)
        detail = pya.QLabel(bubble)
        plain_label(
            detail,
            "QLabel { color:#3F3F46; background:#FAF9F5; border-radius:6px; padding:6px 8px; margin-top:4px; }",
            px=12,
        )
        inner.addWidget(toggle)
        inner.addWidget(sub)
        inner.addWidget(detail)
        v.addWidget(bubble)
        row["toggle"] = toggle
        row["sub"] = sub
        row["detail"] = detail
        ident = str(block.get("id") or "")
        if callbacks.get("toggle_tool"):
            toggle.clicked += lambda *_a, i=ident: callbacks["toggle_tool"](i)

    elif kind == "agent":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#agentBubble { background:#FFFFFF; border:1px solid #E7E4DC; border-radius:14px; }",
            "agentBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(14, 10, 14, 10)
        inner.setSpacing(4)
        tag = pya.QLabel(str(block.get("model") or "KLayout Agent"), bubble)
        plain_label(tag, "QLabel { color:#8A8578; background:transparent; }", px=11)
        body = pya.QLabel(bubble)
        plain_label(body, "QLabel { color:#18181B; background:transparent; }", px=14)
        foot_wrap = pya.QWidget(bubble)
        foot_lay = pya.QHBoxLayout(foot_wrap)
        foot_lay.setContentsMargins(0, 4, 0, 0)
        foot_lay.setSpacing(6)
        foot = pya.QLabel(foot_wrap)
        plain_label(foot, "QLabel { color:#A1A1AA; background:transparent; }", px=11)
        copy_btn = pya.QPushButton("复制", foot_wrap)
        copy_btn.setObjectName("agentCopyBtn")
        copy_btn.setFlat(True)
        _set_cursor(copy_btn)
        copy_btn.setToolTip("复制本段回复原文（Markdown）到剪贴板")
        copy_btn.setStyleSheet(
            "QPushButton#agentCopyBtn { background:transparent; border:1px solid #E5E2D9; border-radius:5px; "
            "color:#71717A; font-family:%s; font-size:11px; padding:1px 7px; min-height:18px; }"
            " QPushButton#agentCopyBtn:hover { background:#F3F1EB; color:#18181B; }" % CHAT_FONT_QSS
        )
        foot_lay.addWidget(foot, 1)
        foot_lay.addWidget(copy_btn, 0)
        foot_wrap.setVisible(False)
        inner.addWidget(tag)
        inner.addWidget(body)
        inner.addWidget(foot_wrap)
        v.addWidget(bubble)
        row["bubble"] = bubble
        row["tag"] = tag
        row["body"] = body
        row["foot_wrap"] = foot_wrap
        row["foot"] = foot
        row["copy_btn"] = copy_btn
        ident = str(block.get("id") or "")
        if callbacks.get("copy_agent"):
            copy_btn.clicked += lambda *_a, i=ident: callbacks["copy_agent"](i)

    elif kind == "checkpoint":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#checkpointCard { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }",
            "checkpointCard",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(12, 8, 12, 8)
        inner.setSpacing(6)
        head = pya.QLabel(bubble)
        plain_label(head, "QLabel { color:#166534; font-weight:600; background:transparent; }", px=13)
        meta = pya.QLabel(bubble)
        plain_label(meta, "QLabel { color:#3F3F46; background:transparent; }", px=12)
        btn_row = pya.QHBoxLayout()
        btn_row.setContentsMargins(0, 2, 0, 0)
        btn_row.setSpacing(8)
        btn_focus = pya.QPushButton("定位查看", bubble)
        btn_focus.setObjectName("allowTurnBtn")
        _set_cursor(btn_focus)
        btn_revert = pya.QPushButton("撤回本轮", bubble)
        btn_revert.setObjectName("denyBtn")
        _set_cursor(btn_revert)
        btn_row.addWidget(btn_focus)
        btn_row.addWidget(btn_revert)
        btn_row.addStretch(1)
        inner.addWidget(head)
        inner.addWidget(meta)
        inner.addLayout(btn_row)
        v.addWidget(bubble)
        row["bubble"] = bubble
        row["head"] = head
        row["meta"] = meta
        row["btn_focus"] = btn_focus
        row["btn_revert"] = btn_revert
        ident = str(block.get("id") or "")
        if callbacks.get("focus_checkpoint"):
            btn_focus.clicked += lambda *_a, i=ident: callbacks["focus_checkpoint"](i)
        if callbacks.get("revert_checkpoint"):
            btn_revert.clicked += lambda *_a, i=ident: callbacks["revert_checkpoint"](i)

    elif kind == "memory_used":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#memoryProvCard { background:#F5F3FF; border:1px solid #E0E7FF; border-radius:10px; }",
            "memoryProvCard",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(8, 4, 8, 5)
        inner.setSpacing(4)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
        set_responsive_width(toggle)
        _set_cursor(toggle)
        toggle.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#4F46E5; font-family:%s; "
            "font-size:12px; font-weight:500; text-align:left; padding:2px 2px; }" % CHAT_FONT_QSS
        )
        items_box = pya.QWidget(bubble)
        items_box.setObjectName("memProvItemsBox")
        set_responsive_width(items_box)
        items_box.setStyleSheet("QWidget#memProvItemsBox { background:transparent; }")
        items_lay = pya.QVBoxLayout(items_box)
        items_lay.setContentsMargins(4, 2, 2, 2)
        items_lay.setSpacing(4)
        items_box.setVisible(False)
        inner.addWidget(toggle)
        inner.addWidget(items_box)
        v.addWidget(bubble)
        row["toggle"] = toggle
        row["items_box"] = items_box
        row["items_lay"] = items_lay
        row["callbacks"] = callbacks
        ident = str(block.get("id") or "")
        if callbacks.get("toggle_memory_used"):
            toggle.clicked += lambda *_a, i=ident: callbacks["toggle_memory_used"](i)

    elif kind == "drc_clusters":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#drcClusterCard { background:#FEF2F2; border:1px solid #FECACA; border-radius:12px; }",
            "drcClusterCard",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(10, 8, 10, 8)
        inner.setSpacing(6)
        head = pya.QLabel(bubble)
        plain_label(head, "QLabel { color:#991B1B; font-weight:600; background:transparent; }", px=13)
        head.setWordWrap(True)
        items_box = pya.QWidget(bubble)
        items_box.setObjectName("drcClusterItems")
        set_responsive_width(items_box)
        items_box.setStyleSheet("QWidget#drcClusterItems { background:transparent; }")
        items_lay = pya.QVBoxLayout(items_box)
        items_lay.setContentsMargins(0, 0, 0, 0)
        items_lay.setSpacing(4)
        foot = pya.QHBoxLayout()
        foot.setSpacing(6)
        btn_fix_all = pya.QPushButton("一键尝试自动修复", bubble)
        btn_fix_all.setObjectName("approveBtn")
        btn_fix_all.setStyleSheet(
            "QPushButton#approveBtn { background:#2563EB; color:#FFFFFF; border:none; "
            "border-radius:6px; padding:4px 12px; font-size:12px; font-weight:600; }"
            "QPushButton#approveBtn:hover { background:#1D4ED8; }"
        )
        _set_cursor(btn_fix_all)
        foot.addWidget(btn_fix_all)
        foot.addStretch(1)
        inner.addWidget(head)
        inner.addWidget(items_box)
        inner.addLayout(foot)
        v.addWidget(bubble)
        row["bubble"] = bubble
        row["head"] = head
        row["items_box"] = items_box
        row["items_lay"] = items_lay
        row["btn_fix_all"] = btn_fix_all
        row["callbacks"] = callbacks
        if callbacks.get("drc_auto_fix"):
            btn_fix_all.clicked += lambda *_a: callbacks["drc_auto_fix"]()

    elif kind == "error":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame#errorBubble { background:#FEF2F2; border:1px solid #FECACA; border-radius:12px; }",
            "errorBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(12, 8, 12, 8)
        inner.setSpacing(6)
        body = pya.QLabel(bubble)
        plain_label(body, "QLabel { color:#991B1B; background:transparent; }", px=13)
        btn_row = pya.QHBoxLayout()
        retry = pya.QPushButton("重试", bubble)
        retry.setObjectName("denyBtn")
        _set_cursor(retry)
        btn_row.addWidget(retry)
        btn_row.addStretch(1)
        inner.addWidget(body)
        inner.addLayout(btn_row)
        v.addWidget(bubble)
        row["body"] = body
        row["retry"] = retry
        if callbacks.get("retry"):
            retry.clicked += lambda *_a: callbacks["retry"]()

    else:
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        label = pya.QLabel(wrap)
        plain_label(label, "QLabel { color:#8A8578; background:transparent; padding:2px 6px; }", px=12)
        align = qt_enum(pya.Qt, "AlignmentFlag", "AlignCenter", 0x84)
        try:
            label.setAlignment(align)
        except Exception:
            pass
        v.addWidget(label)
        row["body"] = label

    update_timeline_row(row, block, max_width=max_width)
    return row


def update_timeline_row(row: dict[str, Any], block: dict[str, Any], max_width: int = 340) -> None:
    kind = str(block.get("kind") or "sys")
    avail = max(180, int(max_width or 340) - 24)
    inner_w = max(140, avail - 28)

    if kind == "user":
        text = str(block.get("text") or "")
        body = row["body"]
        max_user = max(140, int(avail * 0.82))
        wrap = ("\n" in text) or (len(text) > max(14, int(max_user / 14)))
        try:
            body.setMaximumWidth(max_user if wrap else 16777215)
        except Exception:
            pass
        set_rich_label(body, escape_html(text).replace("\n", "<br/>"), wrap=wrap, px=14)

    elif kind == "thought":
        text = str(block.get("text") or "")
        expanded = bool(block.get("expanded"))
        streaming = bool(block.get("streaming"))
        elapsed_ms = int(block.get("elapsedMs") or 0)
        mark = "▾" if expanded else "▸"
        if streaming:
            title = "%s  正在思考…" % mark
        elif elapsed_ms > 0:
            title = "%s  已思考 %.1fs" % (mark, elapsed_ms / 1000.0)
        else:
            title = "%s  思考过程" % mark
        row["toggle"].setText(_fit_button_text(title, inner_w))
        body = row["body"]
        try:
            body.setMaximumWidth(inner_w)
        except Exception:
            pass
        if expanded and text.strip():
            html = escape_html(text).replace("\n", "<br/>")
            if streaming:
                html += "<span style='color:#93C5FD;'>▍</span>"
            set_rich_label(body, html, wrap=True, px=12)
            body.setVisible(True)
        elif streaming and text.strip():
            # Show compact live tail preview (last 2 lines) even if not fully expanded
            tail = "\n".join(text.strip().splitlines()[-2:])[-160:]
            set_rich_label(body, escape_html(tail).replace("\n", "<br/>") + "<span style='color:#93C5FD;'>▍</span>", wrap=True, px=12)
            body.setVisible(True)
        else:
            body.setVisible(False)

    elif kind == "plan":
        steps = block.get("steps") or []
        expanded = bool(block.get("expanded", True))
        done_n = sum(1 for s in steps if str(s.get("status")) == "done")
        summary = str(block.get("summary") or "设计施工计划")
        mark = "▾" if expanded else "▸"
        full_title = "%s  %s（%d/%d）" % (mark, summary, done_n, len(steps))
        row["toggle"].setText(_fit_button_text(full_title, inner_w))
        row["toggle"].setToolTip(full_title)
        body = row["body"]
        try:
            body.setMaximumWidth(inner_w)
        except Exception:
            pass
        if not expanded:
            body.setVisible(False)
            return
        lines = []
        for s in steps:
            st = str(s.get("status") or "pending")
            t = escape_html(str(s.get("title") or ""))
            if st == "done":
                lines.append("<span style='color:#15803D;'>✓</span>  <span style='color:#71717A;'>%s</span>" % t)
            elif st == "in_progress":
                lines.append("<span style='color:#2563EB;'>◉</span>  <b>%s</b>" % t)
            elif st == "failed":
                lines.append("<span style='color:#DC2626;'>✕</span>  <span style='color:#991B1B;'>%s</span>" % t)
            else:
                lines.append("<span style='color:#A1A1AA;'>○</span>  %s" % t)
        set_rich_label(body, "<br/>".join(lines), wrap=True, px=13)
        body.setVisible(True)

    elif kind == "tool_group":
        items = block.get("items") or []
        expanded = bool(block.get("expanded", False))
        statuses = [str(it.get("status") or "pending") for it in items]
        if any(s == "in_progress" for s in statuses):
            icon, color = "◉", "#2563EB"
        elif any(s == "pending" for s in statuses):
            icon, color = "○", "#D97706"
        elif any(s == "failed" for s in statuses):
            icon, color = "✕", "#DC2626"
        else:
            icon, color = "✓", "#15803D"

        total_ms = sum(int(it.get("elapsedMs") or 0) for it in items)
        dur_s = (" · %.2fs" % (total_ms / 1000.0)) if total_ms >= 50 else ""
        mark = "▾" if expanded else "▸"
        if len(items) == 1:
            it = items[0]
            head = "%s  %s%s  %s" % (icon, str(it.get("title") or "工具"), dur_s, mark)
            sub_text = str(it.get("summary") or it.get("argsPreview") or "")
        else:
            titles = "、".join(dict.fromkeys(str(it.get("title") or "工具") for it in items[:3]))
            head = "%s  已执行 %d 项检查（%s）%s  %s" % (icon, len(items), titles, dur_s, mark)
            sub_text = "；".join(str(it.get("summary") or "") for it in items if it.get("summary"))[:140]

        row["toggle"].setText(_fit_button_text(head, inner_w))
        row["toggle"].setToolTip(head)
        row["toggle"].setStyleSheet(
            "QPushButton { background:transparent; border:none; color:%s; font-family:%s; "
            "font-size:13px; font-weight:500; text-align:left; padding:2px 2px; }" % (color, CHAT_FONT_QSS)
        )
        sub = row["sub"]
        try:
            sub.setMaximumWidth(inner_w)
            sub.setWordWrap(True)
        except Exception:
            pass
        if sub_text and not expanded:
            sub.setText(sub_text)
            sub.setVisible(True)
        else:
            sub.setVisible(False)

        detail_lbl = row["detail"]
        try:
            detail_lbl.setMaximumWidth(inner_w)
        except Exception:
            pass
        if expanded:
            parts = []
            for it in items:
                st = str(it.get("status") or "")
                ic = "✓" if st == "completed" else ("✕" if st == "failed" else "◉")
                t = escape_html(str(it.get("title") or ""))
                ap = escape_html(str(it.get("argsPreview") or ""))
                sm = escape_html(str(it.get("summary") or ""))
                dt = escape_html(str(it.get("detail") or "")[:900])
                line = "<b>%s %s</b>" % (ic, t)
                if ap:
                    line += " <span style='color:#71717A;'>(%s)</span>" % ap
                if sm:
                    line += "<br/>" + sm
                if dt and dt != sm:
                    line += (
                        "<pre style=\"margin:3px 0; font-family:'%s',Consolas,monospace; "
                        "font-size:11px; color:#52525B; white-space:pre-wrap;\">%s</pre>" % (CHAT_MONO_FACE, dt)
                    )
                parts.append(line)
            set_rich_label(detail_lbl, "<br/>".join(parts), wrap=True, px=12)
            detail_lbl.setVisible(True)
        else:
            detail_lbl.setVisible(False)

    elif kind == "agent":
        text = str(block.get("text") or "")
        streaming = bool(block.get("streaming"))
        body = row["body"]
        try:
            body.setMaximumWidth(inner_w)
            row["tag"].setMaximumWidth(inner_w)
            row["foot"].setMaximumWidth(inner_w)
        except Exception:
            pass
        set_rich_label(body, render_markdown_html(text, streaming=streaming, max_width=inner_w), wrap=True, px=14)
        row["tag"].setText(str(block.get("model") or "KLayout Agent"))
        foot = row["foot"]
        foot_wrap = row.get("foot_wrap")
        copy_btn = row.get("copy_btn")
        show_foot = (not streaming) and (bool(block.get("ended")) or bool(text.strip()))
        line = format_turn_footer(block.get("ended"), block.get("elapsed"), tokens=block.get("tokens"))
        foot.setText(line)
        foot.setVisible(bool(line))
        if copy_btn is not None:
            copy_btn.setText("已复制 ✓" if block.get("copied") else "复制")
            copy_btn.setVisible((not streaming) and bool(text.strip()))
        if foot_wrap is not None:
            foot_wrap.setVisible(show_foot)
        else:
            foot.setVisible(show_foot and bool(line))

    elif kind == "checkpoint":
        writes = int(block.get("writes_count") or 0)
        undo_steps = int(block.get("undo_steps") or 0)
        cells = block.get("created_cells") or []
        layers = block.get("touched_layers") or []
        v_status = str(block.get("verify_status") or "none")
        reverted = bool(block.get("reverted", False))

        if reverted:
            head_txt = "↺  本轮版图改动已撤回"
            css = "QFrame#checkpointCard { background:#F4F4F5; border:1px solid #D4D4D8; border-radius:12px; }"
            h_color = "#52525B"
        elif v_status == "failed":
            head_txt = "✕  已写入 %d 处，但自检发现问题" % writes
            css = "QFrame#checkpointCard { background:#FEF2F2; border:1px solid #FECACA; border-radius:12px; }"
            h_color = "#991B1B"
        elif v_status in ("warning", "incomplete"):
            head_txt = "⚠  已写入 %d 处（%s，未存盘）" % (writes, "检查未完成/抽检" if v_status == "incomplete" else "含提示")
            css = "QFrame#checkpointCard { background:#FFFBEB; border:1px solid #FDE68A; border-radius:12px; }"
            h_color = "#92400E"
        elif v_status == "passed":
            head_txt = "✓  已写入 %d 处 · 几何自检通过（未存盘）" % writes
            css = "QFrame#checkpointCard { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }"
            h_color = "#166534"
        else:
            head_txt = "✓  已写入 %d 处（可一键撤回，未存盘）" % writes
            css = "QFrame#checkpointCard { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }"
            h_color = "#166534"

        enable_radius(row["bubble"], css)
        row["head"].setText(head_txt)
        row["head"].setWordWrap(True)
        plain_label(row["head"], "QLabel { color:%s; font-weight:600; background:transparent; }" % h_color, px=13)

        meta_bits = []
        if cells:
            meta_bits.append("新建单元：" + ", ".join(str(c) for c in cells[:4]))
        if layers:
            meta_bits.append("涉及图层：" + ", ".join(str(l) for l in layers[:6]))
        if block.get("verify_summary"):
            meta_bits.append(str(block["verify_summary"]))
        stale_reason = str(block.get("stale_reason") or "").strip()
        if stale_reason and not reverted:
            meta_bits.append("撤回已锁定：" + stale_reason)
        row["meta"].setText(" · ".join(meta_bits) if meta_bits else "所有改动仅在内存画布中，未覆盖磁盘文件")
        row["meta"].setWordWrap(True)
        try:
            row["head"].setMaximumWidth(inner_w)
            row["meta"].setMaximumWidth(inner_w)
        except Exception:
            pass

        has_bb = isinstance(block.get("target_bbox_um"), list) and len(block["target_bbox_um"]) == 4
        row["btn_focus"].setVisible(has_bb and not reverted)
        row["btn_revert"].setVisible(undo_steps > 0)
        can_revert = (not reverted) and (not stale_reason)
        row["btn_revert"].setEnabled(can_revert)
        if reverted:
            row["btn_revert"].setText("已撤回")
        elif stale_reason:
            row["btn_revert"].setText("已有新改动（不可直撤）")
            row["btn_revert"].setToolTip(stale_reason)
        else:
            row["btn_revert"].setText("撤回本轮 (%d步)" % undo_steps)
            row["btn_revert"].setToolTip("仅撤回当前栈顶的本轮改动")

    elif kind == "memory_used":
        items = block.get("items") or []
        expanded = bool(block.get("expanded", False))
        mark = "▾" if expanded else "▸"
        head = "📎  参考了 %d 条你的个人/工艺经验  %s" % (len(items), mark)
        row["toggle"].setText(_fit_button_text(head, inner_w))
        row["toggle"].setToolTip(head)
        box = row["items_box"]
        lay = row["items_lay"]
        if not expanded:
            box.setVisible(False)
            return
        _clear_layout(lay)
        cbs = row.get("callbacks") or {}
        bid = str(block.get("id") or "")
        scope_map = {"global": "全局", "tech": "本工艺", "project": "本图"}
        kind_map = {"lexicon": "术语", "preference": "偏好", "lesson": "经验", "skill": "技能"}
        for it in items:
            if not isinstance(it, dict):
                continue
            eid = str(it.get("id") or "")
            disabled = bool(it.get("disabled", False))
            item_w = pya.QWidget(box)
            set_responsive_width(item_w)
            ih = pya.QHBoxLayout(item_w)
            ih.setContentsMargins(0, 2, 0, 2)
            ih.setSpacing(6)
            sc = scope_map.get(str(it.get("scope") or ""), str(it.get("scope") or ""))
            kd = kind_map.get(str(it.get("kind") or ""), "记忆")
            title_s = escape_html(str(it.get("title") or ""))
            cont_s = escape_html(str(it.get("content") or ""))
            txt = "<b>[%s·%s] %s</b>：%s" % (sc, kd, title_s, cont_s)
            if disabled:
                txt = "<span style='color:#9CA3AF; text-decoration:line-through;'>%s</span>" % txt
            lbl = pya.QLabel(item_w)
            plain_label(lbl, "QLabel { color:#312E81; background:transparent; }", px=12)
            try:
                lbl.setMaximumWidth(max(120, inner_w - 64))
            except Exception:
                pass
            set_rich_label(lbl, txt, wrap=True, selectable=False, px=12)
            btn = pya.QPushButton("已停用" if disabled else "停用", item_w)
            btn.setObjectName("memTinyBtn")
            btn.setEnabled(not disabled)
            _set_cursor(btn)
            if cbs.get("disable_memory") and eid and not disabled:
                btn.clicked += lambda *_a, b_id=bid, e_id=eid: cbs["disable_memory"](b_id, e_id)
            ih.addWidget(lbl, 1)
            ih.addWidget(btn, 0)
            lay.addWidget(item_w)
        box.setVisible(True)

    elif kind == "drc_clusters":
        total = int(block.get("totalViolations") or 0)
        clusters = [c for c in (block.get("clusters") or []) if isinstance(c, dict)]
        shown_list = clusters[:8]
        shown_n = len(shown_list)
        total_clusters = int(block.get("totalClusters") or len(clusters))
        if total_clusters < shown_n:
            total_clusters = shown_n
        is_lb = bool(block.get("countIsLowerBound") or block.get("unverifiedSubcategories"))
        clusters_lb = bool(block.get("clustersIsLowerBound") or is_lb)
        viol_str = ("至少 %d 项违例（总数待核实）" % total) if is_lb else ("%d 项违例" % total)
        if total_clusters > shown_n:
            cluster_prefix = ("至少 %d 个违例簇" % total_clusters) if clusters_lb else ("共 %d 个违例簇" % total_clusters)
            cluster_str = "%s，当前展示前 %d 个" % (cluster_prefix, shown_n)
        else:
            cluster_str = ("至少 %d 个可定位违例簇" % total_clusters) if clusters_lb else ("聚为 %d 个可定位违例簇" % total_clusters)
        row["head"].setText("⚠  DRC 检出 %s（%s）" % (viol_str, cluster_str))
        try:
            row["head"].setMaximumWidth(inner_w)
        except Exception:
            pass
        box = row["items_box"]
        lay = row["items_lay"]
        _clear_layout(lay)
        cbs = row.get("callbacks") or {}
        kind_cn = {
            "min_space": "间距不足",
            "separation": "异层间距不足",
            "min_width": "线宽不足",
            "enclosure": "包边不足",
            "min_area": "面积不足",
        }
        for c in shown_list:
            cid = str(c.get("cluster_id") or "")
            k_lbl = kind_cn.get(str(c.get("primary_kind") or ""), str(c.get("primary_kind") or "DRC"))
            cats = "/".join(str(x) for x in (c.get("categories") or [])[:2])
            lys = ",".join(str(x) for x in (c.get("layers") or [])[:2])
            detail_bits = ["<b>%s</b> [%s]" % (escape_html(cid), escape_html(k_lbl))]
            if cats:
                detail_bits.append(escape_html(cats))
            if lys:
                detail_bits.append("层 %s" % escape_html(lys))
            if c.get("worst_actual_um") is not None and c.get("required_um") is not None:
                detail_bits.append("%.2f&lt;%.2fµm" % (float(c["worst_actual_um"]), float(c["required_um"])))
            elif c.get("count"):
                detail_bits.append("%d 处" % int(c["count"]))
            item_w = pya.QWidget(box)
            set_responsive_width(item_w)
            ih = pya.QHBoxLayout(item_w)
            ih.setContentsMargins(0, 2, 0, 2)
            ih.setSpacing(6)
            lbl = pya.QLabel(item_w)
            plain_label(lbl, "QLabel { color:#7F1D1D; background:transparent; padding:1px 0; }", px=12)
            try:
                lbl.setMaximumWidth(max(140, inner_w - 58))
            except Exception:
                pass
            set_rich_label(lbl, " · ".join(detail_bits), wrap=True, selectable=False, px=12)
            ih.addWidget(lbl, 1)
            bb = c.get("bbox_um")
            if isinstance(bb, list) and len(bb) == 4:
                btn_loc = pya.QPushButton("定位", item_w)
                btn_loc.setObjectName("memTinyBtn")
                btn_loc.setStyleSheet(
                    "QPushButton#memTinyBtn { background:#FFFFFF; color:#991B1B; border:1px solid #FCA5A5; "
                    "border-radius:6px; padding:2px 8px; font-size:11px; min-width:38px; }"
                    "QPushButton#memTinyBtn:hover { background:#FEE2E2; }"
                )
                _set_cursor(btn_loc)
                btn_loc.clicked += lambda *_a, box_um=list(bb): (
                    cbs["focus_bbox"](box_um) if cbs.get("focus_bbox") else None
                )
                ih.addWidget(btn_loc, 0)
            lay.addWidget(item_w)
        box.setVisible(bool(clusters))

    elif kind == "error":
        try:
            row["body"].setMaximumWidth(inner_w)
        except Exception:
            pass
        set_rich_label(row["body"], escape_html(str(block.get("text") or "")).replace("\n", "<br/>"), wrap=True, px=13)
        row["retry"].setVisible(bool(block.get("retry", True)))

    else:
        try:
            row["body"].setMaximumWidth(avail)
        except Exception:
            pass
        set_rich_label(
            row["body"],
            escape_html(str(block.get("text") or "")).replace("\n", "<br/>"),
            wrap=True,
            selectable=False,
            px=12,
        )


class PreviewPermissionCard(pya.QFrame):
    """Canvas-linked pre-write approval card showing affected cell, layers, count, and bbox."""

    def __init__(self, parent, on_answer: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.setObjectName("permCard")
        enable_radius(self)
        set_responsive_width(self)
        self._on_answer = on_answer
        lay = pya.QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        self.badge = pya.QLabel("审批确认", self)
        plain_label(self.badge, "QLabel { color:#92400E; font-weight:600; background:transparent; }", px=12)
        self.title_lbl = pya.QLabel("", self)
        plain_label(self.title_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=14)
        self.title_lbl.setWordWrap(True)
        self.detail_lbl = pya.QLabel("", self)
        plain_label(self.detail_lbl, "QLabel { color:#52525B; background:transparent; }", px=12)
        self.detail_lbl.setWordWrap(True)

        btn_row = pya.QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addStretch(1)
        self.btn_deny = pya.QPushButton("拒绝", self)
        self.btn_deny.setObjectName("denyBtn")
        _set_cursor(self.btn_deny)
        self.btn_turn = pya.QPushButton("本轮同类均允许", self)
        self.btn_turn.setObjectName("allowTurnBtn")
        _set_cursor(self.btn_turn)
        self.btn_allow = pya.QPushButton("允许本次", self)
        self.btn_allow.setObjectName("allowBtn")
        _set_cursor(self.btn_allow)
        btn_row.addWidget(self.btn_deny)
        btn_row.addWidget(self.btn_turn)
        btn_row.addWidget(self.btn_allow)

        lay.addWidget(self.badge)
        lay.addWidget(self.title_lbl)
        lay.addWidget(self.detail_lbl)
        lay.addLayout(btn_row)

        self.btn_deny.clicked += lambda *_a: self._on_answer("reject-once")
        self.btn_turn.clicked += lambda *_a: self._on_answer("allow-turn")
        self.btn_allow.clicked += lambda *_a: self._on_answer("allow-once")
        self.setVisible(False)

    def show_request(self, payload: dict[str, Any]) -> None:
        tool = payload.get("toolCall") or {}
        risk = str(tool.get("risk") or "mutate")
        title = str(tool.get("title") or tool.get("name") or "工具调用")
        preview = tool.get("preview") if isinstance(tool.get("preview"), dict) else {}
        options = payload.get("options") or []
        has_turn = any(str(o.get("optionId")) == "allow-turn" for o in options if isinstance(o, dict))

        is_danger = risk in ("destructive", "persist")
        card_id = "permCardDanger" if is_danger else "permCard"
        self.setObjectName(card_id)
        enable_radius(
            self,
            "QFrame#%s { background:%s; border:1px solid %s; border-radius:14px; }"
            % (card_id, "#FEF2F2" if is_danger else "#FFFBEB", "#FCA5A5" if is_danger else "#FCD34D"),
        )
        if is_danger:
            self.badge.setText("高风险确认 · 请核对目标范围")
            plain_label(self.badge, "QLabel { color:#991B1B; font-weight:600; background:transparent; }", px=12)
        elif preview.get("preview_bbox_um"):
            self.badge.setText("画布已琥珀色高亮预览拟写入区域 · 允许后可撤销")
            plain_label(self.badge, "QLabel { color:#92400E; font-weight:600; background:transparent; }", px=12)
        else:
            self.badge.setText("审批确认 · 允许后执行")
            plain_label(self.badge, "QLabel { color:#92400E; font-weight:600; background:transparent; }", px=12)

        self.title_lbl.setText(title)
        detail_bits = []
        if preview.get("summary"):
            detail_bits.append(str(preview["summary"]))
        elif tool.get("argsPreview"):
            detail_bits.append("参数：" + str(tool["argsPreview"]))
        if preview.get("preview_bbox_um"):
            bb = preview["preview_bbox_um"]
            detail_bits.append("范围：[%.2f, %.2f, %.2f, %.2f] µm" % tuple(float(v) for v in bb[:4]))
        self.detail_lbl.setText("\n".join(detail_bits))
        self.detail_lbl.setVisible(bool(detail_bits))
        self.btn_turn.setVisible(has_turn)
        self.setVisible(True)


class _FocusLineEdit(pya.QLineEdit):
    """Single-line input whose muted placeholder clears immediately on focus."""

    def __init__(self, placeholder: str, parent=None) -> None:
        super().__init__(parent)
        self._ph_text = placeholder
        self._focused = False
        try:
            self.setPlaceholderText("")
        except Exception:
            pass
        self._ph = pya.QLabel(placeholder, self)
        try:
            self._ph.setFont(chat_qfont(13))
            self._ph.setStyleSheet("QLabel { color:#9CA3AF; background:transparent; border:none; }")
            trans = qt_enum(pya.Qt, "WidgetAttribute", "WA_TransparentForMouseEvents")
            if trans is not None:
                self._ph.setAttribute(trans, True)
            align = qt_enum(pya.Qt, "AlignmentFlag", "AlignLeft", 0x0001) | qt_enum(
                pya.Qt, "AlignmentFlag", "AlignVCenter", 0x0080
            )
            self._ph.setAlignment(align)
        except Exception:
            pass
        try:
            self.textChanged += self._refresh_ph
        except Exception:
            pass
        self._layout_ph()
        self._refresh_ph()

    def _layout_ph(self) -> None:
        try:
            w = max(60, int(qt_get(self, "width", 180) or 180) - 20)
            h = max(20, int(qt_get(self, "height", 30) or 30))
            self._ph.setGeometry(10, 0, w, h)
        except Exception:
            pass

    def _refresh_ph(self, *_args) -> None:
        try:
            txt = str(qt_get(self, "text", "") or "")
            self._ph.setVisible((not self._focused) and (len(txt) == 0))
        except Exception:
            pass

    def setText(self, text: str) -> None:
        super().setText(text)
        self._refresh_ph()

    def focusInEvent(self, event):
        self._focused = True
        self._refresh_ph()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._focused = False
        self._refresh_ph()
        super().focusOutEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_ph()


class _AskOptionRow(pya.QFrame):
    """Multi-line clickable option card (index pill + wrapped title + wrapped description)."""

    def __init__(self, index: int, label: str, description: str, on_pick: Callable[[str], None], parent=None) -> None:
        super().__init__(parent)
        self._label = label
        self._on_pick = on_pick
        self.setObjectName("askOptionCard")
        enable_radius(self)
        set_responsive_width(self)
        _set_cursor(self)
        no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
        try:
            self.setFrameShape(no_frame)
        except Exception:
            pass

        row = pya.QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(10)

        trans = qt_enum(pya.Qt, "WidgetAttribute", "WA_TransparentForMouseEvents")
        align_c = qt_enum(pya.Qt, "AlignmentFlag", "AlignCenter", 0x84)
        align_top = qt_enum(pya.Qt, "AlignmentFlag", "AlignTop", 0x0020)

        badge = pya.QLabel(str(index), self)
        badge.setObjectName("askOptionIndex")
        try:
            badge.setAlignment(align_c)
            if trans is not None:
                badge.setAttribute(trans, True)
        except Exception:
            pass
        row.addWidget(badge, 0, align_top)

        text_col = pya.QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        title_lbl = pya.QLabel(label, self)
        plain_label(title_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=13)
        title_lbl.setWordWrap(True)
        if trans is not None:
            try:
                title_lbl.setAttribute(trans, True)
            except Exception:
                pass
        text_col.addWidget(title_lbl)

        if description:
            desc_lbl = pya.QLabel(description, self)
            plain_label(desc_lbl, "QLabel { color:#64748B; background:transparent; }", px=12)
            desc_lbl.setWordWrap(True)
            if trans is not None:
                try:
                    desc_lbl.setAttribute(trans, True)
                except Exception:
                    pass
            text_col.addWidget(desc_lbl)

        row.addLayout(text_col, 1)

    def mouseReleaseEvent(self, event):
        try:
            left_btn = qt_enum(pya.Qt, "MouseButton", "LeftButton", 1)
            btn = qt_get(event, "button", None)
            if btn is None or btn == left_btn:
                event.accept()
                self._on_pick(self._label)
                return
        except Exception:
            pass
        super().mouseReleaseEvent(event)


class AskUserCard(pya.QFrame):
    """Modern interactive decision card: clean header, wrapped multi-line option cards, custom input."""

    def __init__(self, parent, on_answer: Callable[[list[str], str, bool], None]) -> None:
        super().__init__(parent)
        self.setObjectName("askCard")
        enable_radius(self, "QFrame#askCard { background:#FFFFFF; border:1px solid #DCD8CE; border-radius:14px; }")
        set_responsive_width(self)
        self._on_answer = on_answer
        lay = pya.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        # Header row: subtle pill badge + right-aligned skip button
        head_row = pya.QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(6)
        self.badge = pya.QLabel("需要你确认", self)
        self.badge.setObjectName("askBadgePill")
        try:
            self.badge.setFont(chat_qfont(11))
        except Exception:
            pass
        self.btn_cancel = pya.QPushButton("跳过", self)
        self.btn_cancel.setObjectName("askSkipBtn")
        _set_cursor(self.btn_cancel)
        head_row.addWidget(self.badge, 0)
        head_row.addStretch(1)
        head_row.addWidget(self.btn_cancel, 0)
        lay.addLayout(head_row)

        # Question heading
        self.question_lbl = pya.QLabel("", self)
        plain_label(self.question_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=14)
        self.question_lbl.setWordWrap(True)
        lay.addWidget(self.question_lbl)

        # Optional soft-tinted context note box (never gets ugly borders)
        self.ctx_frame = _make_frame(
            self,
            "QFrame#askCtxBox { background:#F7F6F2; border:none; border-radius:8px; }",
            "askCtxBox",
        )
        ctx_lay = pya.QVBoxLayout(self.ctx_frame)
        ctx_lay.setContentsMargins(10, 7, 10, 7)
        ctx_lay.setSpacing(0)
        self.ctx_lbl = pya.QLabel("", self.ctx_frame)
        plain_label(self.ctx_lbl, "QLabel { color:#52525B; background:transparent; }", px=12)
        self.ctx_lbl.setWordWrap(True)
        ctx_lay.addWidget(self.ctx_lbl)
        self.ctx_frame.setVisible(False)
        lay.addWidget(self.ctx_frame)

        # Scrollable container for rich multi-line option cards
        self.options_scroll = pya.QScrollArea(self)
        self.options_scroll.setObjectName("askOptionsScroll")
        self.options_scroll.setWidgetResizable(True)
        no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
        try:
            self.options_scroll.setFrameShape(no_frame)
            sb_off = qt_enum(pya.Qt, "ScrollBarPolicy", "ScrollBarAlwaysOff")
            if sb_off is not None:
                self.options_scroll.setHorizontalScrollBarPolicy(sb_off)
            self.options_scroll.setMaximumHeight(220)
        except Exception:
            pass
        self.options_box = pya.QWidget(self.options_scroll)
        self.options_box.setObjectName("askOptionsBox")
        self.options_box.setStyleSheet("QWidget#askOptionsBox { background:transparent; }")
        self.options_lay = pya.QVBoxLayout(self.options_box)
        self.options_lay.setContentsMargins(0, 0, 2, 0)
        self.options_lay.setSpacing(6)
        self.options_scroll.setWidget(self.options_box)
        lay.addWidget(self.options_scroll)

        # Compact custom reply bar
        custom_row = pya.QHBoxLayout()
        custom_row.setContentsMargins(0, 2, 0, 0)
        custom_row.setSpacing(6)
        self.custom_input = _FocusLineEdit("或直接输入自定义参数 / 指令…", self)
        self.custom_input.setObjectName("askCustomInput")
        self.btn_submit = pya.QPushButton("确认", self)
        self.btn_submit.setObjectName("allowBtn")
        _set_cursor(self.btn_submit)
        custom_row.addWidget(self.custom_input, 1)
        custom_row.addWidget(self.btn_submit)
        lay.addLayout(custom_row)

        self.btn_submit.clicked += self._submit_custom
        self.btn_cancel.clicked += lambda *_a: self._on_answer([], "", True)
        try:
            self.custom_input.returnPressed += self._submit_custom
        except Exception:
            pass
        self.setVisible(False)

    def _submit_custom(self, *_args) -> None:
        txt = str(qt_get(self.custom_input, "text", "") or "").strip()
        if not txt:
            return
        self.custom_input.setText("")
        self._on_answer([], txt, False)

    def show_question(self, payload: dict[str, Any]) -> None:
        self.question_lbl.setText(str(payload.get("question") or "请确认参数"))
        ctx = str(payload.get("context") or "").strip()
        self.ctx_lbl.setText(ctx)
        self.ctx_frame.setVisible(bool(ctx))
        _clear_layout(self.options_lay)
        count = 0
        for opt in payload.get("options") or []:
            if not isinstance(opt, dict):
                continue
            label = str(opt.get("label") or "").strip()
            desc = str(opt.get("description") or "").strip()
            if not label:
                continue
            count += 1
            card = _AskOptionRow(
                count,
                label,
                desc,
                lambda chosen: self._on_answer([chosen], chosen, False),
                self.options_box,
            )
            self.options_lay.addWidget(card)
        self.options_scroll.setVisible(count > 0)
        try:
            # Size scroll viewport nicely to content up to 220px so short lists stay compact
            est_h = min(220, max(54, count * 64))
            self.options_scroll.setMinimumHeight(min(est_h, 140) if count else 0)
            self.options_scroll.setMaximumHeight(220)
        except Exception:
            pass
        allow_custom = bool(payload.get("allowCustom", True))
        self.custom_input.setVisible(allow_custom)
        self.btn_submit.setVisible(allow_custom)
        self.setVisible(True)


class MemoryProposalBar(pya.QFrame):
    """Non-blocking glass-box toast above composer for memory confirmations, skill drafts & project migration."""

    def __init__(
        self,
        parent,
        *,
        on_memory_action: Callable[[str, dict[str, Any]], None],
        on_skill_action: Callable[[str, dict[str, Any]], None],
        on_migration_action: Callable[[str, dict[str, Any]], None],
    ) -> None:
        super().__init__(parent)
        self.setObjectName("memoryToast")
        enable_radius(self, "QFrame#memoryToast { background:#FFFDF5; border:1px solid #E7DEC6; border-radius:12px; }")
        set_responsive_width(self)
        self._on_memory_action = on_memory_action
        self._on_skill_action = on_skill_action
        self._on_migration_action = on_migration_action
        self._queue: list[tuple[str, dict[str, Any]]] = []
        self._current: Optional[tuple[str, dict[str, Any]]] = None

        lay = pya.QVBoxLayout(self)
        lay.setContentsMargins(11, 8, 11, 8)
        lay.setSpacing(6)

        self.title_lbl = pya.QLabel("", self)
        plain_label(self.title_lbl, "QLabel { color:#78350F; font-weight:600; background:transparent; }", px=12)
        self.title_lbl.setWordWrap(True)

        self.body_lbl = pya.QLabel("", self)
        plain_label(self.body_lbl, "QLabel { color:#27272A; background:transparent; }", px=12)
        self.body_lbl.setWordWrap(True)

        self.btn_box = pya.QWidget(self)
        self.btn_lay = pya.QHBoxLayout(self.btn_box)
        self.btn_lay.setContentsMargins(0, 0, 0, 0)
        self.btn_lay.setSpacing(6)

        lay.addWidget(self.title_lbl)
        lay.addWidget(self.body_lbl)
        lay.addWidget(self.btn_box)
        self.setVisible(False)

    def enqueue(self, kind: str, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        self._queue.append((kind, payload))
        if self._current is None:
            self._show_next()

    def clear_all(self) -> None:
        self._queue.clear()
        self._current = None
        self.setVisible(False)

    def _finish_current(self) -> None:
        self._current = None
        self._show_next()

    def _show_next(self) -> None:
        if not self._queue:
            self._current = None
            self.setVisible(False)
            return
        kind, payload = self._queue.pop(0)
        self._current = (kind, payload)
        _clear_layout(self.btn_lay)

        if kind == "memory_proposal":
            entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else {}
            auto = bool(payload.get("autoConfirmed", False))
            scope = str(entry.get("scope") or "tech")
            scope_lbl = {"global": "全局", "tech": "本工艺", "project": "仅本图"}.get(scope, scope)
            title = str(entry.get("title") or "")
            content = str(entry.get("content") or "")

            self.setObjectName("memoryToast")
            enable_radius(
                self,
                "QFrame#memoryToast { background:#FFFDF5; border:1px solid #E7DEC6; border-radius:12px; }",
            )
            if auto:
                self.title_lbl.setText("✓ 已记住这条习惯（%s）" % scope_lbl)
                plain_label(self.title_lbl, "QLabel { color:#166534; font-weight:600; background:transparent; }", px=12)
                self.body_lbl.setText("%s：%s" % (title, content) if title and title not in content else (content or title))
                self._add_btn("知道了", "memGhostBtn", lambda: self._finish_current())
                self._add_btn("撤销", "memDangerBtn", lambda e=entry: self._emit_mem("discard", e))
            else:
                self.title_lbl.setText("💡 学到一条习惯（建议存为：%s）" % scope_lbl)
                plain_label(self.title_lbl, "QLabel { color:#92400E; font-weight:600; background:transparent; }", px=12)
                self.body_lbl.setText("%s：%s" % (title, content) if title and title not in content else (content or title))
                self._add_btn("✓ 记住", "memPrimaryBtn", lambda e=entry: self._emit_mem("confirm", e))
                if scope != "project":
                    self._add_btn("仅本图", "memGhostBtn", lambda e=entry: self._emit_mem("confirm_project", e))
                if scope != "global":
                    self._add_btn("全局生效", "memGhostBtn", lambda e=entry: self._emit_mem("confirm_global", e))
                self._add_btn("× 忽略", "memGhostBtn", lambda e=entry: self._emit_mem("discard", e))

        elif kind == "skill_proposal":
            prop = payload.get("proposal") if isinstance(payload.get("proposal"), dict) else {}
            self.setObjectName("skillToast")
            enable_radius(
                self,
                "QFrame#skillToast { background:#F0F9FF; border:1px solid #BAE6FD; border-radius:12px; }",
            )
            self.title_lbl.setText("✨ 检测到可复用设计流程")
            plain_label(self.title_lbl, "QLabel { color:#075985; font-weight:600; background:transparent; }", px=12)
            self.body_lbl.setText(str(prop.get("summary") or prop.get("title") or "可沉淀为专属技能模板"))
            self._add_btn("沉淀为专属技能", "memPrimaryBtn", lambda p=prop: self._emit_skill("save", p))
            self._add_btn("暂不需要", "memGhostBtn", lambda p=prop: self._emit_skill("ignore", p))

        elif kind == "moved_project_notice":
            from_path = str(payload.get("fromLayoutPath") or "")
            from_name = from_path.replace("\\", "/").rsplit("/", 1)[-1] if from_path else str(payload.get("fromProjectId") or "")
            self.setObjectName("skillToast")
            enable_radius(
                self,
                "QFrame#skillToast { background:#F0F9FF; border:1px solid #BAE6FD; border-radius:12px; }",
            )
            self.title_lbl.setText("📂 检测到同结构历史版图记忆")
            plain_label(self.title_lbl, "QLabel { color:#075985; font-weight:600; background:transparent; }", px=12)
            self.body_lbl.setText("当前版图与历史文件「%s」结构一致，是否继承其单图经验？" % (from_name or "历史版本"))
            self._add_btn("继承记忆", "memPrimaryBtn", lambda p=payload: self._emit_mig("migrate", p))
            self._add_btn("忽略", "memGhostBtn", lambda p=payload: self._emit_mig("ignore", p))

        self.btn_lay.addStretch(1)
        self.setVisible(True)

    def _add_btn(self, label: str, obj_name: str, fn: Callable[[], None]) -> None:
        btn = pya.QPushButton(label, self.btn_box)
        btn.setObjectName(obj_name)
        _set_cursor(btn)
        btn.clicked += lambda *_a: fn()
        self.btn_lay.addWidget(btn)

    def _emit_mem(self, action: str, entry: dict[str, Any]) -> None:
        self._on_memory_action(action, entry)
        self._finish_current()

    def _emit_skill(self, action: str, prop: dict[str, Any]) -> None:
        self._on_skill_action(action, prop)
        self._finish_current()

    def _emit_mig(self, action: str, payload: dict[str, Any]) -> None:
        self._on_migration_action(action, payload)
        self._finish_current()
