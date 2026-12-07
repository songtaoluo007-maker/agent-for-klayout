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
    no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
    try:
        frame.setFrameShape(no_frame)
    except Exception:
        pass
    return frame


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


def build_timeline_row(parent, block: dict[str, Any], callbacks: dict[str, Callable]) -> dict[str, Any]:
    kind = str(block.get("kind") or "sys")
    wrap = pya.QWidget(parent)
    row: dict[str, Any] = {"kind": kind, "widget": wrap}

    if kind == "user":
        h = pya.QHBoxLayout(wrap)
        h.setContentsMargins(42, 0, 0, 0)
        h.setSpacing(0)
        h.addStretch(1)
        bubble = _make_frame(wrap, "QFrame { background:#E8E5DC; border:none; border-radius:14px; }", "userBubble")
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
            "QFrame { background:#EFECE4; border-left:3px solid #C8C3B6; border-radius:8px; }",
            "thoughtBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(6, 4, 8, 6)
        inner.setSpacing(2)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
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
            "QFrame { background:#FFFFFF; border:1px solid #DFDCD2; border-radius:12px; }",
            "planCard",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(10, 8, 10, 8)
        inner.setSpacing(4)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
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
            "QFrame { background:#F0EDE5; border:1px solid #E4E1D8; border-radius:10px; }",
            "toolGroupBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(8, 5, 8, 6)
        inner.setSpacing(2)
        toggle = pya.QPushButton(bubble)
        toggle.setFlat(True)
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
            "QFrame { background:#FFFFFF; border:1px solid #E7E4DC; border-radius:14px; }",
            "agentBubble",
        )
        inner = pya.QVBoxLayout(bubble)
        inner.setContentsMargins(14, 10, 14, 10)
        inner.setSpacing(4)
        tag = pya.QLabel(str(block.get("model") or "KLayout Agent"), bubble)
        plain_label(tag, "QLabel { color:#8A8578; background:transparent; }", px=11)
        body = pya.QLabel(bubble)
        plain_label(body, "QLabel { color:#18181B; background:transparent; }", px=14)
        foot = pya.QLabel(bubble)
        plain_label(foot, "QLabel { color:#A1A1AA; background:transparent; padding-top:4px; }", px=11)
        foot.setVisible(False)
        inner.addWidget(tag)
        inner.addWidget(body)
        inner.addWidget(foot)
        v.addWidget(bubble)
        row["tag"] = tag
        row["body"] = body
        row["foot"] = foot

    elif kind == "checkpoint":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }",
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

    elif kind == "error":
        v = pya.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        bubble = _make_frame(
            wrap,
            "QFrame { background:#FEF2F2; border:1px solid #FECACA; border-radius:12px; }",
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

    update_timeline_row(row, block, max_width=320)
    return row


def update_timeline_row(row: dict[str, Any], block: dict[str, Any], max_width: int = 320) -> None:
    kind = str(block.get("kind") or "sys")

    if kind == "user":
        text = str(block.get("text") or "")
        body = row["body"]
        wrap = ("\n" in text) or (len(text) > 22)
        try:
            body.setMaximumWidth(max(150, int(max_width * 0.80)) if wrap else 16777215)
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
        row["toggle"].setText(title)
        body = row["body"]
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
        row["toggle"].setText("%s  %s（%d/%d）" % (mark, summary, done_n, len(steps)))
        body = row["body"]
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

        row["toggle"].setText(head)
        row["toggle"].setStyleSheet(
            "QPushButton { background:transparent; border:none; color:%s; font-family:%s; "
            "font-size:13px; font-weight:500; text-align:left; padding:2px 2px; }" % (color, CHAT_FONT_QSS)
        )
        sub = row["sub"]
        if sub_text and not expanded:
            sub.setText(sub_text)
            sub.setVisible(True)
        else:
            sub.setVisible(False)

        detail_lbl = row["detail"]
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
        set_rich_label(row["body"], render_markdown_html(text, streaming=streaming), wrap=True, px=14)
        row["tag"].setText(str(block.get("model") or "KLayout Agent"))
        foot = row["foot"]
        show_foot = (not streaming) and bool(block.get("ended"))
        line = format_turn_footer(block.get("ended"), block.get("elapsed"), tokens=block.get("tokens"))
        foot.setText(line)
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
            css = "QFrame { background:#F4F4F5; border:1px solid #D4D4D8; border-radius:12px; }"
            h_color = "#52525B"
        elif v_status == "failed":
            head_txt = "✕  已写入 %d 处，但自检发现问题" % writes
            css = "QFrame { background:#FEF2F2; border:1px solid #FECACA; border-radius:12px; }"
            h_color = "#991B1B"
        elif v_status == "warning":
            head_txt = "⚠  已写入 %d 处（含提示，未存盘）" % writes
            css = "QFrame { background:#FFFBEB; border:1px solid #FDE68A; border-radius:12px; }"
            h_color = "#92400E"
        elif v_status == "passed":
            head_txt = "✓  已写入 %d 处 · 几何自检通过（未存盘）" % writes
            css = "QFrame { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }"
            h_color = "#166534"
        else:
            head_txt = "✓  已写入 %d 处（可一键撤回，未存盘）" % writes
            css = "QFrame { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:12px; }"
            h_color = "#166534"

        enable_radius(row["bubble"], css)
        row["head"].setText(head_txt)
        plain_label(row["head"], "QLabel { color:%s; font-weight:600; background:transparent; }" % h_color, px=13)

        meta_bits = []
        if cells:
            meta_bits.append("新建单元：" + ", ".join(str(c) for c in cells[:4]))
        if layers:
            meta_bits.append("涉及图层：" + ", ".join(str(l) for l in layers[:6]))
        if block.get("verify_summary"):
            meta_bits.append(str(block["verify_summary"]))
        row["meta"].setText(" · ".join(meta_bits) if meta_bits else "所有改动仅在内存画布中，未覆盖磁盘文件")
        row["meta"].setWordWrap(True)

        has_bb = isinstance(block.get("target_bbox_um"), list) and len(block["target_bbox_um"]) == 4
        row["btn_focus"].setVisible(has_bb and not reverted)
        row["btn_revert"].setVisible(undo_steps > 0)
        row["btn_revert"].setEnabled(not reverted)
        row["btn_revert"].setText("已撤回" if reverted else ("撤回本轮 (%d步)" % undo_steps))

    elif kind == "error":
        set_rich_label(row["body"], escape_html(str(block.get("text") or "")).replace("\n", "<br/>"), wrap=True, px=13)
        row["retry"].setVisible(bool(block.get("retry", True)))

    else:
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
        self.setObjectName("permCardDanger" if is_danger else "permCard")
        enable_radius(
            self,
            "QFrame { background:%s; border:1px solid %s; border-radius:12px; }"
            % (("#FEF2F2", "#FCA5A5") if is_danger else ("#FFFBEB", "#FCD34D")),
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


class AskUserCard(pya.QFrame):
    """Structured interactive clarification card (clickable recommendations + custom input)."""

    def __init__(self, parent, on_answer: Callable[[list[str], str, bool], None]) -> None:
        super().__init__(parent)
        self.setObjectName("askCard")
        enable_radius(self, "QFrame { background:#EFF6FF; border:1px solid #93C5FD; border-radius:12px; }")
        self._on_answer = on_answer
        lay = pya.QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        self.badge = pya.QLabel("需要你确认设计参数", self)
        plain_label(self.badge, "QLabel { color:#1D4ED8; font-weight:600; background:transparent; }", px=12)
        self.question_lbl = pya.QLabel("", self)
        plain_label(self.question_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=14)
        self.question_lbl.setWordWrap(True)
        self.ctx_lbl = pya.QLabel("", self)
        plain_label(self.ctx_lbl, "QLabel { color:#52525B; background:transparent; }", px=12)
        self.ctx_lbl.setWordWrap(True)

        self.options_box = pya.QWidget(self)
        self.options_lay = pya.QVBoxLayout(self.options_box)
        self.options_lay.setContentsMargins(0, 2, 0, 2)
        self.options_lay.setSpacing(5)

        custom_row = pya.QHBoxLayout()
        custom_row.setSpacing(6)
        self.custom_input = pya.QLineEdit(self)
        self.custom_input.setPlaceholderText("或直接输入自定义参数…")
        self.custom_input.setStyleSheet(
            "QLineEdit { background:#FFFFFF; border:1px solid #BFDBFE; border-radius:8px; padding:5px 8px; font-size:13px; }"
        )
        self.btn_submit = pya.QPushButton("确认", self)
        self.btn_submit.setObjectName("allowBtn")
        _set_cursor(self.btn_submit)
        self.btn_cancel = pya.QPushButton("跳过", self)
        self.btn_cancel.setObjectName("denyBtn")
        _set_cursor(self.btn_cancel)
        custom_row.addWidget(self.custom_input, 1)
        custom_row.addWidget(self.btn_submit)
        custom_row.addWidget(self.btn_cancel)

        lay.addWidget(self.badge)
        lay.addWidget(self.question_lbl)
        lay.addWidget(self.ctx_lbl)
        lay.addWidget(self.options_box)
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
        self.ctx_lbl.setVisible(bool(ctx))
        _clear_layout(self.options_lay)
        for opt in payload.get("options") or []:
            if not isinstance(opt, dict):
                continue
            label = str(opt.get("label") or "").strip()
            desc = str(opt.get("description") or "").strip()
            if not label:
                continue
            shown = ("%s  —  %s" % (label, desc)) if desc else label
            btn = pya.QPushButton(shown, self.options_box)
            btn.setObjectName("askOptionBtn")
            _set_cursor(btn)
            btn.clicked += lambda *_a, l=label: self._on_answer([l], l, False)
            self.options_lay.addWidget(btn)
        allow_custom = bool(payload.get("allowCustom", True))
        self.custom_input.setVisible(allow_custom)
        self.btn_submit.setVisible(allow_custom)
        self.setVisible(True)
