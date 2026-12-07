"""Right-side Agent Channel dock. ACP client UI, not a model."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path

import pya

from host_compat import log_host_version
from job_card import ACCEPT_LAST_CHIP, SUGGESTIONS

from .acp_client import AcpClient
from .backends import (
    backend_supports_thinking,
    default_backend_index,
    format_clock,
    format_elapsed,
    format_token_count,
    format_turn_footer,
    list_backends,
    model_display_name,
)

_HOLD = {"dock": None, "timers": []}

# T3/VS Code chat on Windows: YaHei UI first. Segoe-first makes Qt CJK fall back to SimSun (刺眼).
CHAT_FONT_FAMILY = "Microsoft YaHei UI"
CHAT_FONT_QSS = "'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif"
CHAT_MONO_FACE = "Cascadia Code"

ROOT_QSS = """
QWidget#agentChannelRoot {
  background: #F5F4F0;
  color: #191917;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  font-size: 16px;
}
QWidget#agentChannelRoot QLabel, QWidget#agentChannelRoot QPushButton,
QWidget#agentChannelRoot QPlainTextEdit, QWidget#agentChannelRoot QTextEdit,
QWidget#agentChannelRoot QLineEdit, QWidget#agentChannelRoot QMenu {
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
}
QFrame#headerBar {
  background: #F5F4F0;
  border: none;
  border-bottom: 1px solid #E8E6DC;
}
QLabel#statusDot { font-size: 12px; }
QLabel#statusText {
  color: #6B7280;
  font-size: 13px;
}
QComboBox#backendCombo, QComboBox#accessCombo, QComboBox#effortCombo {
  background: #F3F4F6;
  border: none;
  border-radius: 8px;
  padding: 4px 8px;
  min-height: 32px;
  max-height: 36px;
  color: #191917;
  font-size: 14px;
  combobox-popup: 0;
}
QComboBox#backendCombo::drop-down, QComboBox#accessCombo::drop-down, QComboBox#effortCombo::drop-down {
  border: none;
  width: 20px;
}
QComboBox#backendCombo QAbstractItemView, QComboBox#accessCombo QAbstractItemView, QComboBox#effortCombo QAbstractItemView {
  background: #FFFFFF;
  color: #191917;
  font-size: 14px;
  padding: 4px;
  outline: none;
  min-width: 140px;
}
QComboBox#backendCombo QAbstractItemView::item, QComboBox#accessCombo QAbstractItemView::item, QComboBox#effortCombo QAbstractItemView::item {
  min-height: 30px;
  padding: 6px 10px;
}
QLabel#accessLabel {
  color: #6B7280;
  font-size: 13px;
}
QPushButton#attachBtn {
  background: #F3F4F6;
  border: none;
  border-radius: 8px;
  min-width: 36px;
  max-width: 44px;
  min-height: 32px;
  max-height: 36px;
  color: #111827;
  font-size: 20px;
  font-weight: 600;
  padding: 0 4px;
}
QPushButton#attachBtn:hover { background: #E5E7EB; }
QPushButton#fileChip {
  background: #EEF2FF;
  border: 1px solid #C7D2FE;
  border-radius: 8px;
  padding: 2px 8px;
  color: #1F4E79;
  min-height: 24px;
  font-size: 12px;
}
QPushButton#fileChip:hover { background: #E0E7FF; }
QPushButton#ghostBtn {
  background: transparent;
  border: 1px solid #E5E7EB;
  border-radius: 7px;
  padding: 2px 8px;
  color: #374151;
  min-height: 24px;
  max-height: 26px;
  font-size: 13px;
}
QPushButton#ghostBtn:hover { background: #EEF2FF; }
QPushButton#ghostBtn:disabled { color: #9CA3AF; }
QTextBrowser#chatFeed, QTextEdit#chatFeed, QScrollArea#chatFeed {
  background: #F5F4F0;
  border: none;
  padding: 0;
  font-size: 16px;
}
QWidget#chatFeedInner {
  background: #F5F4F0;
}
QFrame#emptyState {
  background: #F5F4F0;
  border: none;
}
QFrame#userBubble {
  background: #E8E6DC;
  border: none;
  border-radius: 18px;
}
QLabel#userBubbleText {
  color: #191917;
  font-size: 16px;
  padding: 10px 16px;
  background: transparent;
}
QFrame#agentBubble {
  background: #FFFEFA;
  border: none;
  border-radius: 18px;
}
QLabel#agentTag {
  color: #9A9588;
  font-size: 12px;
  padding: 10px 16px 0 16px;
  background: transparent;
}
QLabel#agentFoot {
  color: #B0AAA0;
  font-size: 11px;
  padding: 6px 0 0 0;
  background: transparent;
  border: none;
}
QLabel#agentBubbleText {
  color: #191917;
  font-size: 16px;
  padding: 4px 16px 14px 16px;
  background: transparent;
}
QFrame#thoughtBubble {
  background: #EEECE6;
  border: none;
  border-radius: 14px;
}
QPushButton#thoughtToggle {
  background: transparent;
  border: none;
  color: #8A8578;
  font-size: 12px;
  text-align: left;
  padding: 8px 12px 6px 12px;
}
QPushButton#thoughtToggle:hover { color: #5F5A52; }
QLabel#thoughtBody {
  color: #6B6560;
  font-size: 13px;
  padding: 0 12px 10px 12px;
  background: transparent;
}
QFrame#toolBubble {
  background: #EEEBE3;
  border: none;
  border-radius: 14px;
}
QLabel#toolBubbleText {
  font-size: 14px;
  padding: 8px 12px;
  background: transparent;
}
QFrame#errorBubble {
  background: #F6E4E4;
  border: none;
  border-radius: 14px;
}
QLabel#errorBubbleText {
  color: #842029;
  font-size: 15px;
  padding: 10px 14px;
  background: transparent;
}
QLabel#sysText {
  color: #9A9588;
  font-size: 13px;
  padding: 2px 8px;
  background: transparent;
}
QFrame#composerBox {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 16px;
}
QFrame#attachRow {
  background: transparent;
  border: none;
}
QPlainTextEdit#composerInput, QTextEdit#composerInput, QLineEdit#composerInput {
  background: transparent;
  border: none;
  color: #111827;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  font-size: 16px;
  padding: 8px 10px;
}
QPushButton#sendBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  padding: 6px 14px;
  font-weight: 600;
  min-height: 32px;
  max-height: 36px;
  min-width: 56px;
  font-size: 14px;
}
QPushButton#sendBtn:hover { background: #1D4ED8; }
QPushButton#sendBtn:disabled { background: #93C5FD; }
QPushButton#stopBtn {
  background: #DC2626;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  min-width: 36px;
  max-width: 36px;
  min-height: 36px;
  max-height: 36px;
  font-size: 15px;
  font-weight: 700;
  padding: 0;
}
QPushButton#stopBtn:hover { background: #B91C1C; }
QPushButton#retryBtn {
  background: #FFFFFF;
  color: #991B1B;
  border: 1px solid #F1C0C5;
  border-radius: 8px;
  padding: 4px 14px;
  margin: 0;
  min-height: 28px;
  max-height: 30px;
  min-width: 56px;
  font-size: 13px;
  font-weight: 600;
}
QPushButton#retryBtn:hover { background: #FEF2F2; }
QPushButton#thinkBtn {
  background: #F3F4F6;
  border: none;
  border-radius: 8px;
  padding: 4px 10px;
  min-height: 32px;
  max-height: 36px;
  color: #6B7280;
  font-size: 14px;
}
QPushButton#thinkBtn:hover { background: #E5E7EB; }
QPushButton#thinkBtn:checked {
  background: #EEF2FF;
  color: #1F4E79;
}
QPushButton#cancelBtn {
  background: transparent;
  border: none;
  color: #6B7280;
  padding: 6px 8px;
}
QPushButton#allowBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  padding: 6px 12px;
  font-weight: 600;
}
QPushButton#denyBtn {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  padding: 6px 12px;
  color: #374151;
}
QFrame#permCard {
  background: #FFF7ED;
  border: 1px solid #FDBA74;
  border-radius: 10px;
}
QLabel#emptyTitle {
  color: #111827;
  font-size: 20px;
  font-weight: 600;
}
QLabel#emptyHint {
  color: #6B7280;
  font-size: 13px;
}
QPushButton#chipBtn {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 14px;
  padding: 4px 14px;
  color: #374151;
  min-width: 96px;
  min-height: 28px;
  max-height: 32px;
  font-size: 13px;
}
QPushButton#chipBtn:hover { background: #F3F4F6; }
QPushButton#chipBtn:disabled { color: #9CA3AF; background: #F3F4F6; }
QFrame#chipRow {
  background: transparent;
  border: none;
}
QPushButton#backendCombo, QPushButton#accessCombo, QPushButton#effortCombo, QPushButton#recipeCombo {
  background: #F3F4F6;
  border: none;
  border-radius: 8px;
  padding: 4px 10px;
  min-height: 32px;
  max-height: 36px;
  color: #191917;
  font-size: 14px;
  text-align: left;
}
QPushButton#backendCombo:hover, QPushButton#accessCombo:hover, QPushButton#effortCombo:hover, QPushButton#recipeCombo:hover {
  background: #E8E6DC;
}
QPushButton#backendCombo:disabled, QPushButton#accessCombo:disabled, QPushButton#effortCombo:disabled, QPushButton#recipeCombo:disabled {
  color: #9CA3AF;
}
QPushButton#recipeCombo:checked {
  background: #EEF2FF;
  color: #1F4E79;
}
QFrame#pickerPopup {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 16px;
}
QLabel#pickerHeading {
  color: #9A9588;
  font-size: 12px;
  padding: 2px 4px 6px 4px;
  background: transparent;
}
QWidget#pickerCol {
  background: transparent;
}
QFrame#pickerSplit {
  background: #E8E6DC;
  border: none;
  max-width: 1px;
  min-width: 1px;
}
QPushButton#pickerRow, QPushButton#pickerEffort {
  background: transparent;
  border: none;
  border-radius: 10px;
  text-align: left;
  padding: 8px 12px;
  font-size: 14px;
  min-height: 34px;
  color: #191917;
}
QPushButton#pickerRow:hover, QPushButton#pickerEffort:hover {
  background: #F5F4F0;
}
QPushButton#pickerRow:checked, QPushButton#pickerEffort:checked {
  background: #F5F4F0;
}
QPushButton#pickerChevron {
  background: transparent;
  border: none;
  border-radius: 8px;
  color: #9A9588;
  font-size: 16px;
  min-width: 28px;
  max-width: 32px;
  min-height: 34px;
}
QPushButton#pickerChevron:hover { background: #F5F4F0; color: #191917; }
QPushButton#pickerAdd {
  background: transparent;
  border: none;
  border-radius: 10px;
  text-align: left;
  padding: 8px 12px;
  font-size: 13px;
  min-height: 32px;
  color: #6B7280;
}
QPushButton#pickerAdd:hover { background: #F5F4F0; color: #191917; }
"""

MENU_QSS = """
QMenu {
  font-size: 15px;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  background: #FFFFFF;
  color: #191917;
  padding: 6px;
  border: 1px solid #E8E6DC;
}
QMenu::item {
  padding: 8px 22px 8px 16px;
  min-height: 30px;
}
QMenu::item:selected { background: #F3F4F6; }
QMenu::item:disabled { color: #9CA3AF; }
QMenu::separator { height: 1px; background: #E8E6DC; margin: 4px 10px; }
"""

PLACEHOLDER = "有什么需要帮忙的"

_V1_ROUND_CAP = 24
_V2_ROUND_CAP = 8
_CAP_STRIKE_HINT = "连续 3 轮已达工具轮次上限。可关掉配方模式，改走扁平 21 工具循环。"


def _escape(text: str) -> str:
    body = (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )
    return body.replace("\\", "\\&#8203;")


def _escape_inline(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inline_md(text: str) -> str:
    s = _escape_inline(text)

    def _link(match):
        label = match.group(1)
        href = match.group(2).replace("&amp;", "&").replace("'", "")
        href = href.replace("&", "&amp;")
        return "<a href='" + href + "'><font color='#1F4E79'><u>" + label + "</u></font></a>"

    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", _link, s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(
        r"`(.+?)`",
        r"<font face='Cascadia Code' color='#1F4E79'>\1</font>",
        s,
    )
    return s


def _chat_qfont(px=16):
    font = pya.QFont()
    try:
        font.setFamily(CHAT_FONT_FAMILY)
    except Exception:
        pass
    try:
        font.setPixelSize(int(px))
    except Exception:
        try:
            font.setPointSize(11)
        except Exception:
            pass
    try:
        strat = getattr(pya.QFont, "PreferAntialias", None)
        if strat is None:
            inner = getattr(pya.QFont, "StyleStrategy", None)
            strat = getattr(inner, "PreferAntialias", None) if inner is not None else None
        if strat is not None:
            font.setStyleStrategy(strat)
    except Exception:
        pass
    try:
        hint = getattr(pya.QFont, "PreferNoHinting", None)
        if hint is None:
            inner = getattr(pya.QFont, "HintingPreference", None)
            hint = getattr(inner, "PreferNoHinting", None) if inner is not None else None
        if hint is not None:
            font.setHintingPreference(hint)
    except Exception:
        pass
    return font


def _wrap_chat_html(html: str, px: int = 16) -> str:
    return (
        "<font face='%s'><span style=\"font-family:%s; font-size:%spx; font-weight:400;\">%s</span></font>"
        % (CHAT_FONT_FAMILY, CHAT_FONT_QSS, int(px), html or "")
    )


def _agent_body_html(text: str) -> str:
    lines = str(text or "").split("\n")
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("- ", "* ", "• ")):
            out.append("• " + _inline_md(stripped[2:]) + "<br/>")
        elif re.match(r"^\d+\.\s+", stripped):
            out.append(_inline_md(stripped) + "<br/>")
        elif stripped.startswith("### "):
            out.append("<b>" + _inline_md(stripped[4:]) + "</b><br/>")
        elif stripped.startswith("## "):
            out.append("<b>" + _inline_md(stripped[3:]) + "</b><br/>")
        elif stripped.startswith("# "):
            out.append("<b>" + _inline_md(stripped[2:]) + "</b><br/>")
        elif stripped == "":
            out.append("<br/>")
        else:
            out.append(_inline_md(stripped) + "<br/>")
    html = "".join(out)
    if html.endswith("<br/>"):
        html = html[: -len("<br/>")]
    return html or "&nbsp;"


def _host_klink_port() -> str:
    """This window's klink port. A second KLayout does not stay on 8765."""
    try:
        import klink_server

        srv = klink_server.instance()
        port = getattr(srv, "port", None) if srv is not None else None
        if port:
            number = int(port)
            if 1 <= number <= 65535:
                return str(number)
    except Exception:
        return ""
    return ""


def _pya_layout_path() -> str:
    try:
        mw = pya.Application.instance().main_window()
        view = mw.current_view() if mw is not None else None
        if view is None:
            return ""
        cv = view.active_cellview()
        fn = _qt_get(cv, "filename", "") if cv is not None else ""
        return str(fn or "").strip()
    except Exception:
        return ""


def _qt_get(obj, name, default=None):
    val = getattr(obj, name, default)
    if callable(val):
        try:
            return val()
        except TypeError:
            return val
    return val


def _smoke_mode() -> str:
    mode = os.environ.get("AGENT_CHANNEL_SMOKE") or ""
    if mode:
        return mode
    home = os.environ.get("USERPROFILE") or str(Path.home())
    flag = Path(home) / "KLayout" / "agent_channel_smoke.txt"
    if flag.exists():
        try:
            return flag.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
    return ""


def _dock_area(name, default):
    qt = pya.Qt
    if hasattr(qt, name):
        return getattr(qt, name)
    dwa = getattr(qt, "DockWidgetArea", None)
    if dwa is not None and hasattr(dwa, name):
        return getattr(dwa, name)
    return default


def _left_area():
    return _dock_area("LeftDockWidgetArea", 1)


def _right_area():
    return _dock_area("RightDockWidgetArea", 2)


def _no_frame():
    shape = getattr(pya.QFrame, "NoFrame", None)
    if shape is None:
        inner = getattr(pya.QFrame, "Shape", None)
        if inner is not None:
            shape = getattr(inner, "NoFrame", 0)
    return 0 if shape is None else shape


def _qsize(w, h):
    try:
        return pya.QSize(int(w), int(h))
    except Exception:
        return None


BUBBLE_QSS = {
    "userBubble": "QFrame { background-color:#E8E6DC; border:none; border-radius:18px; }",
    "agentBubble": "QFrame { background-color:#FFFFFF; border:1px solid #EDEBE3; border-radius:18px; }",
    "thoughtBubble": "QFrame { background-color:#EEECE6; border:none; border-radius:14px; }",
    "toolBubble": "QFrame { background-color:#EEEBE3; border:none; border-radius:14px; }",
    "errorBubble": "QFrame { background-color:#F6E4E4; border:none; border-radius:14px; }",
}


def _enable_radius(widget, css=""):
    attr = getattr(pya.Qt, "WA_StyledBackground", None)
    if attr is None:
        inner = getattr(pya.Qt, "WidgetAttribute", None)
        attr = getattr(inner, "WA_StyledBackground", None) if inner is not None else None
    if attr is not None:
        try:
            widget.setAttribute(attr, True)
        except Exception:
            pass
    try:
        widget.setAutoFillBackground(False)
    except Exception:
        pass
    if css:
        try:
            widget.setStyleSheet(css)
        except Exception:
            pass


def _plain_label(label, css="", px=16):
    try:
        label.setFrameShape(_no_frame())
    except Exception:
        pass
    try:
        label.setLineWidth(0)
    except Exception:
        pass
    try:
        label.setFont(_chat_qfont(px))
    except Exception:
        pass
    if css and "font-family" not in css:
        css = css.replace("QLabel {", "QLabel { font-family:%s; " % CHAT_FONT_QSS, 1)
        css = css.replace("QPushButton {", "QPushButton { font-family:%s; " % CHAT_FONT_QSS, 1)
    if css:
        try:
            label.setStyleSheet(css)
        except Exception:
            pass


def _set_rich_label(label, html, wrap=True, selectable=True, px=16):
    fmt = getattr(pya.Qt, "RichText", None)
    if fmt is None:
        inner = getattr(pya.Qt, "TextFormat", None)
        fmt = getattr(inner, "RichText", None) if inner is not None else None
    if fmt is None:
        fmt = getattr(pya.QLabel, "RichText", None)
    if fmt is not None:
        try:
            label.setTextFormat(fmt)
        except Exception:
            pass
    try:
        label.setWordWrap(bool(wrap))
    except Exception:
        pass
    if selectable:
        flags = 0
        for name in ("TextSelectableByMouse", "LinksAccessibleByMouse"):
            val = getattr(pya.Qt, name, None)
            if val is None:
                inner = getattr(pya.Qt, "TextInteractionFlag", None)
                val = getattr(inner, name, None) if inner is not None else None
            if val is not None:
                flags |= int(val)
        if flags:
            try:
                label.setTextInteractionFlags(flags)
            except Exception:
                pass
    try:
        label.setOpenExternalLinks(True)
    except Exception:
        pass
    try:
        label.setFont(_chat_qfont(px))
    except Exception:
        pass
    label.setText(_wrap_chat_html(html or "", px))


class ComposerInput(pya.QPlainTextEdit):
    def __init__(self, on_send, parent=None, on_paste=None):
        super().__init__(parent)
        self._on_send = on_send
        self._on_paste = on_paste
        self._paste_guard = 0.0
        self.setObjectName("composerInput")
        try:
            self.setFont(_chat_qfont(16))
        except Exception:
            pass
        self._show_placeholder()
        try:
            self.setTabChangesFocus(True)
        except Exception:
            pass
        try:
            self.setFixedHeight(60)
        except Exception:
            pass
        try:
            self.setAcceptDrops(True)
        except Exception:
            pass

    def _plain(self) -> str:
        return str(_qt_get(self, "toPlainText", "") or "")

    def _show_placeholder(self):
        try:
            self.setPlaceholderText(PLACEHOLDER)
        except Exception:
            pass
        try:
            self.update()
        except Exception:
            pass

    def _hide_placeholder(self):
        try:
            self.setPlaceholderText("")
        except Exception:
            pass
        try:
            self.update()
        except Exception:
            pass

    def focusInEvent(self, event):
        self._hide_placeholder()
        pya.QPlainTextEdit.focusInEvent(self, event)

    def focusOutEvent(self, event):
        if not self._plain().strip():
            self._show_placeholder()
        pya.QPlainTextEdit.focusOutEvent(self, event)

    def mousePressEvent(self, event):
        self._hide_placeholder()
        pya.QPlainTextEdit.mousePressEvent(self, event)

    def _mime_has_files(self, source) -> bool:
        if source is None or self._on_paste is None:
            return False
        import time as _time

        now = _time.time()
        if now - float(self._paste_guard or 0) < 0.25:
            return True
        try:
            handled = bool(self._on_paste(source))
        except Exception:
            handled = False
        if handled:
            self._paste_guard = now
            self._hide_placeholder()
        return handled

    def insertFromMimeData(self, source):
        if self._mime_has_files(source):
            return
        try:
            pya.QPlainTextEdit.insertFromMimeData(self, source)
        except Exception:
            pass

    def dragEnterEvent(self, event):
        md = getattr(event, "mimeData", None)
        md = md() if callable(md) else md
        has = False
        try:
            fn = getattr(md, "hasUrls", None)
            has = bool(fn() if callable(fn) else fn)
        except Exception:
            has = False
        if not has:
            try:
                fn = getattr(md, "hasImage", None)
                has = bool(fn() if callable(fn) else fn)
            except Exception:
                has = False
        if has:
            try:
                event.acceptProposedAction()
                return
            except Exception:
                pass
        try:
            pya.QPlainTextEdit.dragEnterEvent(self, event)
        except Exception:
            pass

    def dropEvent(self, event):
        md = getattr(event, "mimeData", None)
        md = md() if callable(md) else md
        if self._mime_has_files(md):
            try:
                event.acceptProposedAction()
            except Exception:
                pass
            return
        try:
            pya.QPlainTextEdit.dropEvent(self, event)
        except Exception:
            pass

    def keyPressEvent(self, event):
        key = _qt_get(event, "key", 0)
        mods = _qt_get(event, "modifiers", 0)
        enter_keys = []
        for name in ("Key_Return", "Key_Enter"):
            val = getattr(pya.Qt, name, None)
            if val is not None:
                enter_keys.append(int(val))
        shift = getattr(pya.Qt, "ShiftModifier", 0x02000000)
        ctrl = getattr(pya.Qt, "ControlModifier", 0x04000000)
        key_v = getattr(pya.Qt, "Key_V", 0x56)
        try:
            has_shift = bool(int(mods) & int(shift))
        except Exception:
            has_shift = False
        try:
            has_ctrl = bool(int(mods) & int(ctrl))
        except Exception:
            has_ctrl = False
        if enter_keys and int(key) in enter_keys and not has_shift:
            self._on_send()
            return
        if has_ctrl and key_v is not None and int(key) == int(key_v):
            if self._mime_has_files(None):
                return
        pya.QPlainTextEdit.keyPressEvent(self, event)


class AgentChannelWidget(pya.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("agentChannelRoot")
        self.client = AcpClient()
        self.client.on_event = self._on_client_event
        self._backends = list_backends()
        self._pending_prompt = None
        self._pending_attachments = None
        self._blocks = []
        self._agent_open = False
        self._has_messages = False
        self._render_queued = False
        self._ui_timers = []
        self._attachments = []
        self._feed_mode = "html"
        self._row_widgets = []
        self._working = False
        self._last_payload = ""
        self._last_atts = []
        self._turn_started = None
        self._turn_tokens = None
        self._stick_bottom = True
        self._scrolling_us = False
        self._loop_mode = "v1"
        self._recipe_guard = False
        self._cap_strikes = 0
        self._last_tool_rounds = 0
        self._build()

    def _build(self):
        try:
            self.setStyleSheet(ROOT_QSS)
        except Exception:
            pass
        try:
            self.setFont(_chat_qfont(16))
        except Exception:
            pass
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = pya.QFrame(self)
        header.setObjectName("headerBar")
        h = pya.QHBoxLayout(header)
        h.setContentsMargins(10, 4, 10, 4)
        h.setSpacing(6)
        self.status_dot = pya.QLabel("●", header)
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        self.status_text = pya.QLabel("未连接", header)
        self.status_text.setObjectName("statusText")
        self.btn_connect = pya.QPushButton("接通", header)
        self.btn_connect.setObjectName("ghostBtn")
        self.btn_disconnect = pya.QPushButton("断开", header)
        self.btn_disconnect.setObjectName("ghostBtn")
        self.btn_disconnect.setVisible(False)
        self.btn_new = pya.QPushButton("新对话", header)
        self.btn_new.setObjectName("ghostBtn")
        h.addWidget(self.status_dot)
        h.addWidget(self.status_text)
        h.addStretch(1)
        h.addWidget(self.btn_new)
        h.addWidget(self.btn_connect)
        h.addWidget(self.btn_disconnect)
        root.addWidget(header)

        self.feed = None
        self.feed_inner = None
        self._feed_layout = None
        try:
            scroll = pya.QScrollArea(self)
            scroll.setObjectName("chatFeed")
            try:
                scroll.setWidgetResizable(True)
            except Exception:
                pass
            try:
                scroll.setFrameShape(_no_frame())
            except Exception:
                pass
            off = getattr(pya.Qt, "ScrollBarAlwaysOff", None)
            if off is None:
                inner = getattr(pya.Qt, "ScrollBarPolicy", None)
                off = getattr(inner, "ScrollBarAlwaysOff", None) if inner is not None else None
            if off is not None:
                try:
                    scroll.setHorizontalScrollBarPolicy(off)
                except Exception:
                    pass
            inner = pya.QWidget(scroll)
            inner.setObjectName("chatFeedInner")
            lay = pya.QVBoxLayout(inner)
            lay.setContentsMargins(14, 16, 14, 20)
            lay.setSpacing(12)
            try:
                lay.addStretch(1)
            except Exception:
                pass
            scroll.setWidget(inner)
            try:
                inner.setStyleSheet(
                    "QWidget#chatFeedInner { background:#F5F4F0; }"
                    + "QFrame#userBubble { background-color:#E8E6DC; border:none; border-radius:18px; }"
                    + "QFrame#agentBubble { background-color:#FFFFFF; border:1px solid #EDEBE3; border-radius:18px; }"
                    + "QFrame#thoughtBubble { background-color:#EEECE6; border:none; border-radius:14px; }"
                    + "QFrame#toolBubble { background-color:#EEEBE3; border:none; border-radius:14px; }"
                    + "QFrame#errorBubble { background-color:#F6E4E4; border:none; border-radius:14px; }"
                )
            except Exception:
                pass
            try:
                vp = scroll.viewport() if callable(getattr(scroll, "viewport", None)) else getattr(scroll, "viewport", None)
                if vp is not None:
                    vp.setStyleSheet("background:#F5F4F0;")
            except Exception:
                pass
            self.feed = scroll
            self.feed_inner = inner
            self._feed_layout = lay
            self._feed_mode = "widgets"
            self._bind_feed_scroll()
        except Exception:
            self.feed = None
        if self.feed is None:
            try:
                self.feed = pya.QTextBrowser(self)
            except Exception:
                self.feed = pya.QTextEdit(self)
                self.feed.setReadOnly(True)
            self.feed.setObjectName("chatFeed")
            self._feed_mode = "html"
            try:
                self.feed.setFrameShape(_no_frame())
            except Exception:
                pass
            try:
                self.feed.setOpenExternalLinks(False)
            except Exception:
                pass
            try:
                self.feed.setOpenLinks(False)
            except Exception:
                pass
            try:
                self.feed.anchorClicked += self._on_feed_anchor
            except Exception:
                pass
            try:
                self.feed.setLineWrapMode(pya.QTextEdit.WidgetWidth)
            except Exception:
                pass

        self.empty = pya.QFrame(self)
        self.empty.setObjectName("emptyState")
        empty_l = pya.QVBoxLayout(self.empty)
        empty_l.setContentsMargins(16, 20, 16, 8)
        empty_l.setSpacing(10)
        t = pya.QLabel(PLACEHOLDER, self.empty)
        t.setObjectName("emptyTitle")
        t.setAlignment(pya.Qt.AlignCenter if hasattr(pya.Qt, "AlignCenter") else 0x84)
        u = pya.QLabel("先查图或读工程。写入请直接打中文，不要在空状态摊一排配方。", self.empty)
        u.setObjectName("emptyHint")
        u.setWordWrap(True)
        u.setAlignment(pya.Qt.AlignCenter if hasattr(pya.Qt, "AlignCenter") else 0x84)
        self.chip_row = pya.QFrame(self.empty)
        self.chip_row.setObjectName("chipRow")
        chip_outer = pya.QHBoxLayout(self.chip_row)
        chip_outer.setContentsMargins(0, 4, 0, 0)
        chip_outer.addStretch(1)
        grid = pya.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self._chip_btns = []
        maximum = None
        try:
            maximum = pya.QSizePolicy.Maximum
        except Exception:
            maximum = getattr(getattr(pya, "QSizePolicy", None), "Maximum", None)
        for i, (label, prompt) in enumerate(SUGGESTIONS):
            btn = pya.QPushButton(label, self.chip_row)
            btn.setObjectName("chipBtn")
            if maximum is not None:
                try:
                    btn.setSizePolicy(maximum, pya.QSizePolicy.Fixed)
                except Exception:
                    pass
            try:
                cursor = getattr(pya.Qt, "PointingHandCursor", None)
                if cursor is not None:
                    btn.setCursor(cursor)
            except Exception:
                pass
            self._bind_chip(btn, prompt)
            self._chip_btns.append(btn)
            grid.addWidget(btn, i // 2, i % 2)
        chip_outer.addLayout(grid)
        chip_outer.addStretch(1)
        empty_l.addStretch(1)
        empty_l.addWidget(t)
        empty_l.addWidget(u)
        empty_l.addWidget(self.chip_row)
        empty_l.addStretch(2)

        self.stage = None
        try:
            stacked = pya.QStackedWidget(self)
            stacked.addWidget(self.empty)
            stacked.addWidget(self.feed)
            stacked.setCurrentWidget(self.empty)
            self.stage = stacked
        except Exception:
            self.stage = None
        if self.stage is None:
            self.stage = pya.QWidget(self)
            box = pya.QVBoxLayout(self.stage)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(0)
            box.addWidget(self.feed, 1)
            box.addWidget(self.empty, 1)
            self.feed.setVisible(False)
            self.empty.setVisible(True)
        root.addWidget(self.stage, 1)

        self.perm_box = pya.QFrame(self)
        self.perm_box.setObjectName("permCard")
        perm_l = pya.QVBoxLayout(self.perm_box)
        perm_l.setContentsMargins(10, 8, 10, 8)
        perm_l.setSpacing(6)
        cap = pya.QLabel("审批访问 · 允许后执行 · 不改 GDS", self.perm_box)
        cap.setStyleSheet("color:#9A3412; font-size:13px; font-weight:600;")
        self.perm_cap = cap
        self.perm_label = pya.QLabel("", self.perm_box)
        self.perm_label.setWordWrap(True)
        self.perm_label.setStyleSheet("color:#111827; font-size:15px;")
        perm_btns = pya.QHBoxLayout()
        perm_btns.addStretch(1)
        self.btn_deny = pya.QPushButton("拒绝", self.perm_box)
        self.btn_deny.setObjectName("denyBtn")
        self.btn_allow = pya.QPushButton("允许", self.perm_box)
        self.btn_allow.setObjectName("allowBtn")
        perm_btns.addWidget(self.btn_deny)
        perm_btns.addWidget(self.btn_allow)
        perm_l.addWidget(cap)
        perm_l.addWidget(self.perm_label)
        perm_l.addLayout(perm_btns)
        self.perm_box.setVisible(False)
        root.addWidget(self.perm_box)

        bottom = pya.QWidget(self)
        bottom_l = pya.QVBoxLayout(bottom)
        bottom_l.setContentsMargins(10, 8, 10, 10)
        bottom_l.setSpacing(0)
        composer = pya.QFrame(bottom)
        composer.setObjectName("composerBox")
        c_l = pya.QVBoxLayout(composer)
        c_l.setContentsMargins(10, 8, 10, 8)
        c_l.setSpacing(4)
        self.attach_row = pya.QFrame(composer)
        self.attach_row.setObjectName("attachRow")
        self._attach_layout = pya.QHBoxLayout(self.attach_row)
        self._attach_layout.setContentsMargins(0, 0, 0, 2)
        self._attach_layout.setSpacing(6)
        self.attach_row.setVisible(False)
        c_l.addWidget(self.attach_row)
        try:
            self.input = ComposerInput(self._send, composer, self._on_composer_paste)
        except Exception:
            self.input = pya.QLineEdit(composer)
            self.input.setObjectName("composerInput")
            try:
                self.input.setPlaceholderText(PLACEHOLDER)
            except Exception:
                pass
        c_l.addWidget(self.input)
        tool_row = pya.QHBoxLayout()
        tool_row.setSpacing(8)
        self.btn_attach = pya.QPushButton("+", composer)
        self.btn_attach.setObjectName("attachBtn")
        try:
            self.btn_attach.setToolTip("导入文件，也可在输入框 Ctrl+V 粘贴图片或文件")
        except Exception:
            pass
        self._backend_id = ""
        try:
            self._backend_id = str((self._backends[int(default_backend_index())] or {}).get("id") or "")
        except Exception:
            self._backend_id = "deepseek"
        self._access_ids = []
        self._access_mode = "approve"
        try:
            from access_policy import MODES, load_access_mode

            saved = load_access_mode()
            for key, _label in MODES:
                self._access_ids.append(key)
            if saved in self._access_ids:
                self._access_mode = saved
        except Exception:
            self._access_ids = ["local", "approve", "secure"]
        self._effort_ids = []
        self._effort_id = "none"
        try:
            from access_policy import EFFORTS, load_thinking_effort

            for key, _label in EFFORTS:
                self._effort_ids.append(key)
            self._effort_id = load_thinking_effort()
        except Exception:
            self._effort_ids = ["none", "low", "high", "max"]
        self.combo = self._make_pill_btn(
            "backendCombo",
            composer,
            132,
            200,
            "点开选模型和思考强度；可添加 OpenAI 兼容接口",
            self._toggle_model_picker,
        )
        self.access_combo = self._make_pill_btn(
            "accessCombo",
            composer,
            100,
            140,
            "完全本地：选定后整段任务直接做完，不再弹允许。审批：每一步都问。安全：不出网、不送画面。",
            self._toggle_access_picker,
        )
        try:
            from access_policy import load_loop_mode

            self._loop_mode = load_loop_mode(profile=str(self._backend_id or ""))
        except Exception:
            self._loop_mode = "v1"
        self.recipe_btn = self._make_pill_btn(
            "recipeCombo",
            composer,
            88,
            120,
            "配方模式开=v2 阶段循环，关=v1 扁平 21 工具",
            self._toggle_recipe,
        )
        try:
            self.recipe_btn.setCheckable(True)
        except Exception:
            pass
        try:
            self.recipe_btn.setText("配方模式")
        except Exception:
            pass
        self.effort_combo = None
        self._build_model_picker(composer)
        self._build_access_picker(composer)
        self._refresh_picker_labels()
        self.btn_think = None
        tool_row.addWidget(self.btn_attach)
        tool_row.addWidget(self.combo)
        tool_row.addWidget(self.access_combo)
        tool_row.addWidget(self.recipe_btn)
        tool_row.addStretch(1)
        self.btn_cancel = pya.QPushButton("停止", composer)
        self.btn_cancel.setObjectName("cancelBtn")
        self.btn_cancel.setVisible(False)
        self.btn_send = pya.QPushButton("发送", composer)
        self.btn_send.setObjectName("sendBtn")
        try:
            self.btn_send.setToolTip("发送")
        except Exception:
            pass
        tool_row.addWidget(self.btn_cancel)
        tool_row.addWidget(self.btn_send)
        c_l.addLayout(tool_row)
        bottom_l.addWidget(composer)
        root.addWidget(bottom)

        self.btn_connect.clicked += self._connect
        self.btn_disconnect.clicked += self._disconnect
        self.btn_new.clicked += self._new_conversation
        self.btn_send.clicked += self._on_send_clicked
        self.btn_cancel.clicked += self._cancel
        self.btn_allow.clicked += lambda: self.client.answer_permission("allow-once")
        self.btn_deny.clicked += lambda: self.client.answer_permission("reject-once")
        self.btn_attach.clicked += self._pick_files
        if hasattr(self.input, "returnPressed"):
            try:
                self.input.returnPressed += self._send
            except Exception:
                pass
        try:
            self._on_access_combo()
        except Exception:
            pass
        try:
            self._on_effort_combo()
        except Exception:
            pass

    def _set_status(self, text, color="#9CA3AF"):
        self.status_text.setText(text)
        self.status_dot.setStyleSheet("color: %s; font-size: 12px;" % color)

    def _show_stage(self, which):
        stage = getattr(self, "stage", None)
        if stage is not None and hasattr(stage, "setCurrentWidget"):
            try:
                stage.setCurrentWidget(which)
                return
            except Exception:
                pass
        try:
            self.feed.setVisible(which is self.feed)
            self.empty.setVisible(which is self.empty)
        except Exception:
            pass

    def _show_feed(self):
        if self._has_messages:
            return
        self._has_messages = True
        self._show_stage(self.feed)

    def _show_empty(self):
        self._blocks = []
        self._has_messages = False
        self._agent_open = False
        self._show_stage(self.empty)
        self._clear_feed_rows()
        try:
            if self._feed_mode != "widgets":
                self.feed.setHtml("")
        except Exception:
            pass
        self._set_chips_enabled(True)

    def _bind_chip(self, btn, prompt):
        try:
            btn.setToolTip(str(prompt or ""))
        except Exception:
            pass

        def _go(*_args):
            self._run_suggestion(prompt)

        btn.clicked += _go

    def _run_suggestion(self, prompt):
        if self.client.busy or self._pending_prompt:
            return
        if str(prompt) == ACCEPT_LAST_CHIP:
            self._run_accept_last()
            return
        try:
            self.input.setPlainText(prompt)
        except Exception:
            try:
                self.input.setText(prompt)
            except Exception:
                return
        self._send()

    def _run_accept_last(self):
        self._hide_pickers()
        self._bubble(ACCEPT_LAST_CHIP, "user")
        try:
            from layout_check import report_from_last_check
            from memory_store import MemoryStore

            path = _pya_layout_path() or getattr(self.client, "layout_path", "") or ""
            spoken = report_from_last_check(MemoryStore(path))
        except Exception as exc:
            spoken = "验收失败：%s" % exc
        self._bubble(spoken, "agent")
        if self._blocks and self._blocks[-1].get("kind") == "agent":
            self._blocks[-1]["streaming"] = False
        self._agent_open = False
        self._render()

    def _set_working(self, on):
        self._working = bool(on)
        try:
            self.btn_cancel.setVisible(False)
        except Exception:
            pass
        try:
            if on:
                self.btn_send.setObjectName("stopBtn")
                self.btn_send.setText("■")
                self.btn_send.setStyleSheet(
                    "QPushButton#stopBtn { background:#DC2626; color:#FFFFFF; border:none;"
                    " border-radius:8px; min-width:36px; max-width:36px; min-height:36px;"
                    " max-height:36px; font-size:16px; font-weight:700; padding:0; }"
                    " QPushButton#stopBtn:hover { background:#B91C1C; }"
                )
                self.btn_send.setToolTip("停止这一轮")
                self._set_status("正在处理…", "#DC2626")
            else:
                self.btn_send.setObjectName("sendBtn")
                self.btn_send.setText("发送")
                self.btn_send.setStyleSheet("")
                self.btn_send.setToolTip("发送")
                try:
                    self.setStyleSheet(ROOT_QSS)
                except Exception:
                    pass
            self.btn_send.setEnabled(True)
        except Exception:
            pass
        self._set_chips_enabled(not on)

    def _on_send_clicked(self, *_args):
        if self._working or self.client.busy:
            self._cancel()
            return
        self._send()

    def _set_chips_enabled(self, enabled):
        for btn in getattr(self, "_chip_btns", []) or []:
            try:
                btn.setEnabled(bool(enabled))
            except Exception:
                pass
        try:
            self.btn_attach.setEnabled(bool(enabled))
        except Exception:
            pass

    def _clear_attach_layout(self):
        lay = getattr(self, "_attach_layout", None)
        if lay is None:
            return
        while True:
            try:
                n = lay.count()
            except Exception:
                break
            if not n:
                break
            item = lay.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is None:
                continue
            try:
                widget.hide()
                widget.setParent(None)
            except Exception:
                pass

    def _refresh_attach_row(self):
        self._clear_attach_layout()
        items = getattr(self, "_attachments", None) or []
        for att in items:
            name = str(att.get("name") or "file")
            shown = name if len(name) <= 18 else (name[:10] + "…" + name[-6:])
            btn = pya.QPushButton(shown + "  ×", self.attach_row)
            btn.setObjectName("fileChip")
            self._bind_remove_attach(btn, str(att.get("path") or name))
            self._attach_layout.addWidget(btn)
        try:
            self._attach_layout.addStretch(1)
        except Exception:
            pass
        try:
            self.attach_row.setVisible(bool(items))
        except Exception:
            pass

    def _bind_remove_attach(self, btn, path):
        def _drop(*_args):
            self._attachments = [item for item in self._attachments if str(item.get("path") or "") != path]
            self._refresh_attach_row()

        btn.clicked += _drop

    def _pick_files(self, *_args):
        start = ""
        try:
            from project_files import find_project_root

            root = find_project_root(_pya_layout_path() or self.client.layout_path or "")
            if root is not None:
                start = str(root)
        except Exception:
            start = ""
        if not start:
            start = str(Path.home())
        filt = "文件 (*.md *.txt *.py *.drc *.json *.xml *.lym *.csv *.yml *.yaml *.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)"
        paths = []
        try:
            result = pya.QFileDialog.getOpenFileNames(self, "导入文件", start, filt)
        except Exception:
            result = None
        if result is None:
            try:
                dlg = pya.QFileDialog(self)
                dlg.setWindowTitle("导入文件")
                if start:
                    dlg.setDirectory(start)
                try:
                    dlg.setNameFilter(filt)
                except Exception:
                    pass
                try:
                    mode = getattr(pya.QFileDialog, "ExistingFiles", None)
                    if mode is not None:
                        dlg.setFileMode(mode)
                except Exception:
                    pass
                accepted = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
                if accepted:
                    selected = dlg.selectedFiles()
                    if callable(selected):
                        selected = selected()
                    result = selected
            except Exception as exc:
                self._bubble("无法打开文件选择：%s" % exc, "error")
                return
        if isinstance(result, (tuple, list)) and result:
            first = result[0]
            if isinstance(first, (list, tuple)):
                paths = [str(p) for p in first if p]
            else:
                paths = [str(p) for p in result if p and "*" not in str(p)]
        elif result:
            paths = [str(result)]
        self._import_paths(paths)

    def _import_paths(self, paths):
        try:
            from project_files import load_user_attachment
        except Exception as exc:
            self._bubble("导入失败：%s" % exc, "error")
            return []
        added = []
        errors = []
        for raw in paths or []:
            if len(self._attachments) >= 4:
                errors.append("一次最多 4 个文件")
                break
            att = load_user_attachment(str(raw))
            if not att.get("ok"):
                errors.append("%s：%s" % (att.get("name") or Path(str(raw)).name, att.get("error") or "失败"))
                continue
            path = str(att.get("path") or "")
            if any(str(item.get("path") or "") == path for item in self._attachments):
                continue
            self._attachments.append(att)
            added.append(att.get("name") or path)
        self._refresh_attach_row()
        if errors:
            self._bubble("未导入：" + "；".join(errors[:3]), "sys")
        return added

    def _save_clipboard_image(self, md=None):
        img = None
        try:
            has_img = getattr(md, "hasImage", None) if md is not None else None
            if callable(has_img) and has_img():
                getter = getattr(md, "imageData", None) or getattr(md, "image", None)
                img = getter() if callable(getter) else None
        except Exception:
            img = None
        if img is None:
            try:
                clip = pya.QApplication.instance().clipboard()
                getter = getattr(clip, "image", None)
                img = getter() if callable(getter) else None
            except Exception:
                img = None
        if img is None:
            return ""
        try:
            is_null = getattr(img, "isNull", None)
            if callable(is_null) and is_null():
                return ""
        except Exception:
            pass
        try:
            w = int(_qt_get(img, "width", 0) or 0)
            h = int(_qt_get(img, "height", 0) or 0)
            if w < 2 or h < 2:
                return ""
            if max(w, h) > 1600:
                keep = getattr(pya.Qt, "KeepAspectRatio", 1)
                smooth = getattr(pya.Qt, "SmoothTransformation", 1)
                scaled = getattr(img, "scaled", None)
                if callable(scaled):
                    img = scaled(1600, 1600, keep, smooth)
        except Exception:
            pass
        folder = Path.home() / "KLayout" / "agent_channel" / "paste"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return ""
        path = folder / ("paste-%s.png" % datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
        try:
            ok = img.save(str(path), "PNG")
            if ok is False:
                return ""
        except Exception:
            return ""
        return str(path) if path.is_file() else ""

    def _on_composer_paste(self, source=None):
        md = source
        if md is None:
            try:
                clip = pya.QApplication.instance().clipboard()
                getter = getattr(clip, "mimeData", None)
                md = getter() if callable(getter) else getter
            except Exception:
                md = None
        paths = []
        try:
            fn = getattr(md, "hasUrls", None) if md is not None else None
            has_urls = bool(fn() if callable(fn) else fn)
        except Exception:
            has_urls = False
        if has_urls:
            try:
                raw = md.urls()
                if callable(raw):
                    raw = raw()
            except Exception:
                raw = []
            for url in raw or []:
                local = ""
                try:
                    to_local = getattr(url, "toLocalFile", None)
                    local = str(to_local() if callable(to_local) else (to_local or ""))
                except Exception:
                    local = str(url or "")
                local = local.replace("file:///", "").replace("file://", "")
                if local:
                    paths.append(local)
        if paths:
            added = self._import_paths(paths)
            return bool(added)
        image_path = self._save_clipboard_image(md)
        if image_path:
            added = self._import_paths([image_path])
            return bool(added)
        return False

    def _new_conversation(self, *_args):
        if self.client.busy:
            try:
                self.client.cancel()
            except Exception:
                pass
        self._pending_prompt = None
        self._pending_attachments = None
        self._turn_started = None
        self.perm_box.setVisible(False)
        self._set_working(False)
        self._attachments = []
        self._refresh_attach_row()
        try:
            import importlib
            import memory_store as _memory_store

            importlib.reload(_memory_store)
            layout = _pya_layout_path() or self.client.layout_path or ""
            _memory_store.MemoryStore(layout).clear_transcript()
        except Exception:
            pass
        self._show_empty()
        if self.client.session_id:
            self._set_status(self._connected_status(), "#22C55E")

    def _feed_bar(self):
        bar = getattr(self.feed, "verticalScrollBar", None)
        if callable(bar):
            try:
                bar = bar()
            except Exception:
                return None
        return bar

    def _bind_feed_scroll(self):
        bar = self._feed_bar()
        if bar is None:
            return
        try:
            bar.rangeChanged += self._on_feed_range
        except Exception:
            pass
        try:
            bar.valueChanged += self._on_feed_scroll
        except Exception:
            pass

    def _near_bottom(self) -> bool:
        bar = self._feed_bar()
        if bar is None:
            return True
        val = int(_qt_get(bar, "value", 0) or 0)
        mx = int(_qt_get(bar, "maximum", 0) or 0)
        return mx <= 0 or val >= mx - 32

    def _on_feed_scroll(self, *_args):
        if getattr(self, "_scrolling_us", False):
            return
        self._stick_bottom = self._near_bottom()

    def _on_feed_range(self, *_args):
        if getattr(self, "_stick_bottom", True):
            self._scroll_feed_now()

    def _scroll_feed_now(self):
        if getattr(self, "_scrolling_us", False):
            return
        self._scrolling_us = True
        try:
            bar = self._feed_bar()
            if bar is not None:
                mx = int(_qt_get(bar, "maximum", 0) or 0)
                bar.setValue(mx)
            rows = getattr(self, "_row_widgets", None) or []
            if rows and self._feed_mode == "widgets":
                widget = rows[-1].get("widget")
                if widget is not None and hasattr(self.feed, "ensureWidgetVisible"):
                    try:
                        self.feed.ensureWidgetVisible(widget, 0, 16)
                    except Exception:
                        pass
            return
        except Exception:
            pass
        finally:
            self._scrolling_us = False
        try:
            cursor = self.feed.textCursor()
            if callable(cursor):
                cursor = self.feed.textCursor
            self.feed.moveCursor(pya.QTextCursor.End)
        except Exception:
            pass

    def _arm_scroll_later(self):
        try:
            for ms in (0, 40, 120, 280, 500):
                timer = pya.QTimer()
                timer.setSingleShot(True)
                timer.timeout += lambda *_args: self._scroll_feed_now()
                self._ui_timers.append(timer)
                timer.start(ms)
        except Exception:
            self._scroll_feed_now()

    def _scroll_feed(self, later=False):
        if not getattr(self, "_stick_bottom", True):
            return
        self._scroll_feed_now()
        if later:
            self._arm_scroll_later()

    def _feed_inner_width(self):
        host = getattr(self, "feed_inner", None)
        vp = getattr(self.feed, "viewport", None)
        if callable(vp):
            try:
                vp = vp()
            except Exception:
                vp = None
        w = int(_qt_get(vp or host or self.feed, "width", 0) or 0)
        if w <= 1:
            w = int(_qt_get(self.feed, "width", 360) or 360)
        return max(200, w)

    def _clear_feed_rows(self):
        lay = getattr(self, "_feed_layout", None)
        if lay is None:
            self._row_widgets = []
            return
        while True:
            try:
                n = int(lay.count())
            except Exception:
                break
            if n <= 0:
                break
            item = lay.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is None:
                continue
            try:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            except Exception:
                pass
        self._row_widgets = []
        try:
            lay.addStretch(1)
        except Exception:
            pass

    def _insert_feed_row(self, widget):
        lay = self._feed_layout
        idx = 0
        try:
            idx = max(0, int(lay.count()) - 1)
        except Exception:
            idx = 0
        try:
            lay.insertWidget(idx, widget)
        except Exception:
            lay.addWidget(widget)

    def _bind_thought_toggle(self, btn, ident):
        def _go(*_args):
            for i, block in enumerate(self._blocks):
                if block.get("kind") == "thought" and str(block.get("id") or "") == ident:
                    block["expanded"] = not bool(block.get("expanded"))
                    if i < len(self._row_widgets):
                        self._fill_row(self._row_widgets[i], block)
                    else:
                        self._render()
                    return

        btn.clicked += _go

    def _bind_retry(self, btn):
        def _go(*_args):
            self._retry_last()

        btn.clicked += _go

    def _make_bubble_frame(self, name, parent):
        frame = pya.QFrame(parent)
        frame.setObjectName(name)
        _enable_radius(frame, BUBBLE_QSS.get(name, ""))
        try:
            frame.setFrameShape(_no_frame())
        except Exception:
            pass
        return frame

    def _make_row(self, block):
        kind = block.get("kind")
        wrap = pya.QWidget(self.feed_inner)
        row = {"kind": kind, "widget": wrap, "body": None, "tag": None, "toggle": None}
        if kind == "user":
            h = pya.QHBoxLayout(wrap)
            h.setContentsMargins(48, 0, 0, 0)
            h.setSpacing(0)
            h.addStretch(1)
            bubble = self._make_bubble_frame("userBubble", wrap)
            try:
                pol = pya.QSizePolicy
                bubble.setSizePolicy(pol.Maximum, pol.Preferred)
            except Exception:
                pass
            inner = pya.QVBoxLayout(bubble)
            inner.setContentsMargins(16, 10, 16, 10)
            inner.setSpacing(0)
            constraint = getattr(pya.QLayout, "SetFixedSize", None)
            if constraint is None:
                inner_enum = getattr(pya.QLayout, "SizeConstraint", None)
                constraint = getattr(inner_enum, "SetFixedSize", None) if inner_enum is not None else None
            if constraint is not None:
                try:
                    inner.setSizeConstraint(constraint)
                except Exception:
                    pass
            label = pya.QLabel(bubble)
            label.setObjectName("userBubbleText")
            _plain_label(
                label,
                "QLabel { color:#191917; font-size:16px; background:transparent; border:none; padding:0; }",
                px=16,
            )
            inner.addWidget(label)
            h.addWidget(bubble, 0)
            row["body"] = label
            row["bubble"] = bubble
        elif kind == "agent":
            v = pya.QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(0)
            bubble = self._make_bubble_frame("agentBubble", wrap)
            inner = pya.QVBoxLayout(bubble)
            inner.setContentsMargins(16, 10, 16, 12)
            inner.setSpacing(2)
            tag = pya.QLabel(str(block.get("model") or "AI"), bubble)
            tag.setObjectName("agentTag")
            _plain_label(
                tag,
                "QLabel { color:#9A9588; font-size:12px; background:transparent; border:none; padding:0; }",
                px=12,
            )
            body = pya.QLabel(bubble)
            body.setObjectName("agentBubbleText")
            _plain_label(
                body,
                "QLabel { color:#191917; font-size:16px; background:transparent; border:none; padding:0; }",
                px=16,
            )
            foot = pya.QLabel(bubble)
            foot.setObjectName("agentFoot")
            _plain_label(
                foot,
                "QLabel { color:#B0AAA0; font-size:11px; background:transparent; border:none; padding:6px 0 0 0; }",
                px=11,
            )
            try:
                foot.setVisible(False)
            except Exception:
                pass
            inner.addWidget(tag)
            inner.addWidget(body)
            inner.addWidget(foot)
            v.addWidget(bubble)
            row["body"] = body
            row["tag"] = tag
            row["foot"] = foot
            row["bubble"] = bubble
        elif kind == "thought":
            v = pya.QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            bubble = self._make_bubble_frame("thoughtBubble", wrap)
            inner = pya.QVBoxLayout(bubble)
            inner.setContentsMargins(4, 4, 4, 8)
            inner.setSpacing(0)
            toggle = pya.QPushButton(bubble)
            toggle.setObjectName("thoughtToggle")
            try:
                toggle.setFlat(True)
            except Exception:
                pass
            try:
                cursor = getattr(pya.Qt, "PointingHandCursor", None)
                if cursor is not None:
                    toggle.setCursor(cursor)
            except Exception:
                pass
            try:
                toggle.setStyleSheet(
                    "QPushButton { background:transparent; border:none; color:#8A8578;"
                    " font-family:%s; font-size:12px; text-align:left; padding:6px 10px; }"
                    % CHAT_FONT_QSS
                )
            except Exception:
                pass
            ident = str(block.get("id") or "0")
            self._bind_thought_toggle(toggle, ident)
            body = pya.QLabel(bubble)
            body.setObjectName("thoughtBody")
            _plain_label(
                body,
                "QLabel { color:#6B6560; font-size:13px; background:transparent; border:none; padding:0 10px 6px 10px; }",
                px=13,
            )
            inner.addWidget(toggle)
            inner.addWidget(body)
            v.addWidget(bubble)
            row["body"] = body
            row["toggle"] = toggle
        elif kind == "tool":
            v = pya.QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            bubble = self._make_bubble_frame("toolBubble", wrap)
            inner = pya.QVBoxLayout(bubble)
            inner.setContentsMargins(0, 0, 0, 0)
            label = pya.QLabel(bubble)
            label.setObjectName("toolBubbleText")
            _plain_label(
                label,
                "QLabel { font-size:14px; background:transparent; border:none; padding:8px 12px; }",
                px=14,
            )
            inner.addWidget(label)
            v.addWidget(bubble)
            row["body"] = label
        elif kind == "error":
            v = pya.QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            bubble = self._make_bubble_frame("errorBubble", wrap)
            inner = pya.QVBoxLayout(bubble)
            inner.setContentsMargins(0, 0, 0, 0)
            label = pya.QLabel(bubble)
            label.setObjectName("errorBubbleText")
            _plain_label(
                label,
                "QLabel { color:#842029; font-size:15px; background:transparent; border:none; padding:10px 14px; }",
            )
            inner.addWidget(label)
            retry_btn = pya.QPushButton("重试", bubble)
            retry_btn.setObjectName("retryBtn")
            try:
                retry_btn.setCursor(pya.Qt.PointingHandCursor)
            except Exception:
                pass
            try:
                pol = pya.QSizePolicy
                retry_btn.setSizePolicy(pol.Maximum, pol.Fixed)
            except Exception:
                pass
            row_h = pya.QHBoxLayout()
            row_h.setContentsMargins(12, 0, 12, 10)
            row_h.setSpacing(8)
            row_h.addWidget(retry_btn, 0)
            row_h.addStretch(1)
            inner.addLayout(row_h)
            v.addWidget(bubble)
            row["body"] = label
            row["retry"] = retry_btn
            self._bind_retry(retry_btn)
        else:
            v = pya.QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            label = pya.QLabel(wrap)
            label.setObjectName("sysText")
            _plain_label(
                label,
                "QLabel { color:#9A9588; font-size:13px; background:transparent; border:none; padding:2px 8px; }",
            )
            align = getattr(pya.Qt, "AlignCenter", None)
            if align is None:
                inner = getattr(pya.Qt, "AlignmentFlag", None)
                align = getattr(inner, "AlignCenter", 0x84) if inner is not None else 0x84
            try:
                label.setAlignment(align)
            except Exception:
                pass
            v.addWidget(label)
            row["body"] = label
        self._fill_row(row, block)
        return row

    def _fill_row(self, row, block):
        kind = block.get("kind")
        text = block.get("text") or ""
        body = row.get("body")
        if body is None:
            return
        if kind == "user":
            plain = str(text).replace("\n", " ")
            wrap = ("\n" in str(text)) or (len(plain) > 22)
            max_w = max(160, int(self._feed_inner_width() * 0.78) - 24)
            try:
                body.setMaximumWidth(max_w if wrap else 16777215)
            except Exception:
                pass
            _set_rich_label(body, _escape(text), wrap=wrap, px=16)
        elif kind == "agent":
            html = _agent_body_html(text)
            if block.get("streaming"):
                html += '<font color="#C4BFB3">▍</font>'
            _set_rich_label(body, html, wrap=True, px=16)
            tag = row.get("tag")
            if tag is not None:
                try:
                    tag.setText(str(block.get("model") or self._model_label() or "AI"))
                except Exception:
                    pass
            foot = row.get("foot")
            if foot is not None:
                show_foot = (not block.get("streaming")) and bool(block.get("ended"))
                line = format_turn_footer(
                    block.get("ended"),
                    block.get("elapsed"),
                    tokens=block.get("tokens"),
                )
                try:
                    foot.setText(line)
                    foot.setVisible(show_foot and bool(line))
                except Exception:
                    pass
        elif kind == "thought":
            expanded = bool(block.get("expanded"))
            mark = "▼" if expanded else "▶"
            label = "思考过程"
            if block.get("streaming") and not str(text).strip():
                label = "正在思考"
            toggle = row.get("toggle")
            if toggle is not None:
                try:
                    toggle.setText(mark + "  " + label)
                except Exception:
                    pass
            show = bool(expanded and str(text).strip())
            html = _escape(text)
            if block.get("streaming") and expanded:
                html += '<font color="#C4BFB3">▍</font>'
            _set_rich_label(body, html if show else "", wrap=True, px=13)
            try:
                body.setVisible(show)
            except Exception:
                pass
        elif kind == "tool":
            status = block.get("status") or "pending"
            title = block.get("title") or text or "工具"
            if status == "completed":
                mark, color, label = "✓", "#166534", title
            elif status == "failed":
                mark, color, label = "✕", "#991B1B", title
            elif status == "in_progress":
                mark, color, label = "●", "#1F4E79", title
            else:
                mark, color, label = "○", "#6B7280", title + " · 等待允许"
            _set_rich_label(body, _escape_inline(mark + "  " + label), wrap=True, px=14)
            try:
                body.setStyleSheet(
                    "QLabel { color:%s; font-family:%s; font-size:14px; padding:8px 12px; background:transparent; border:none; }"
                    % (color, CHAT_FONT_QSS)
                )
            except Exception:
                pass
        elif kind == "error":
            _set_rich_label(body, _escape(text), wrap=True, px=15)
            retry_btn = row.get("retry")
            if retry_btn is not None:
                try:
                    retry_btn.setVisible(bool(block.get("retry")))
                except Exception:
                    pass
        else:
            _set_rich_label(body, _escape(text), wrap=True, selectable=False, px=13)

    def _rebuild_feed_widgets(self):
        feed = self.feed
        try:
            feed.setUpdatesEnabled(False)
        except Exception:
            pass
        try:
            self._clear_feed_rows()
            for block in self._blocks:
                row = self._make_row(block)
                self._insert_feed_row(row["widget"])
                self._row_widgets.append(row)
            try:
                self.feed_inner.adjustSize()
            except Exception:
                pass
        finally:
            try:
                feed.setUpdatesEnabled(True)
            except Exception:
                pass

    def _patch_block(self, block) -> bool:
        if self._feed_mode != "widgets":
            return False
        for row, item in zip(self._row_widgets, self._blocks):
            if item is block:
                self._fill_row(row, block)
                return True
        return False

    def _sync_feed_widgets(self, force=False) -> bool:
        """Append/patch in place. Full rebuild only when kinds diverge (avoids white flash)."""
        if self._feed_mode != "widgets":
            return False
        if force or len(self._row_widgets) > len(self._blocks):
            self._rebuild_feed_widgets()
            return True
        for i, row in enumerate(self._row_widgets):
            if i >= len(self._blocks) or row.get("kind") != self._blocks[i].get("kind"):
                self._rebuild_feed_widgets()
                return True
        if self._row_widgets:
            last_i = len(self._row_widgets) - 1
            self._fill_row(self._row_widgets[last_i], self._blocks[last_i])
            if last_i >= 1:
                self._fill_row(self._row_widgets[last_i - 1], self._blocks[last_i - 1])
        for block in self._blocks[len(self._row_widgets) :]:
            row = self._make_row(block)
            self._insert_feed_row(row["widget"])
            self._row_widgets.append(row)
        try:
            self.feed_inner.adjustSize()
        except Exception:
            pass
        return False

    def _block_html(self, block):
        kind = block.get("kind")
        text = block.get("text") or ""
        if kind == "user":
            body = _escape(text)
            return (
                '<table width="100%" cellspacing="0" cellpadding="0">'
                '<tr><td width="22%"></td><td align="right">'
                '<table cellspacing="0" cellpadding="12" bgcolor="#E8E6DC">'
                "<tr><td>"
                '<font face="Microsoft YaHei UI" color="#191917" size="5">' + body + "</font>"
                "</td></tr></table></td></tr></table>"
                '<table width="100%"><tr><td height="8"></td></tr></table>'
            )
        if kind == "thought":
            ident = str(block.get("id") or "0")
            expanded = bool(block.get("expanded"))
            mark = "▼" if expanded else "▶"
            label = "思考过程"
            if block.get("streaming") and not text.strip():
                label = "正在思考"
            cursor = ""
            if block.get("streaming") and expanded:
                cursor = '<font color="#C4BFB3">▍</font>'
            body = ""
            if expanded and text.strip():
                body = (
                    "<br/><font face='Microsoft YaHei UI' color='#6B6560' size='3'>"
                    + _escape(text)
                    + cursor
                    + "</font>"
                )
            return (
                '<table width="100%" cellspacing="0" cellpadding="8" bgcolor="#EEECE6">'
                "<tr><td>"
                "<a href='thought:" + ident + "'>"
                "<font face='Microsoft YaHei UI' color='#8A8578' size='3'>" + mark + "  " + label + "</font>"
                "</a>"
                + body
                + "</td></tr></table>"
                '<table width="100%"><tr><td height="6"></td></tr></table>'
            )
        if kind == "agent":
            body = _agent_body_html(text)
            cursor = ""
            if block.get("streaming"):
                cursor = '<font color="#C4BFB3">▍</font>'
            model = _escape(str(block.get("model") or "AI"))
            foot = ""
            if (not block.get("streaming")) and block.get("ended"):
                line = format_turn_footer(
                    block.get("ended"),
                    block.get("elapsed"),
                    tokens=block.get("tokens"),
                )
                if line:
                    foot = '<br/><font face="Microsoft YaHei UI" color="#B0AAA0" size="2">' + _escape(line) + "</font>"
            return (
                '<table width="100%" cellspacing="0" cellpadding="12" bgcolor="#FFFEFA">'
                '<tr><td width="100%">'
                '<font face="Microsoft YaHei UI" color="#9A9588" size="2">' + model + "</font><br/>"
                '<font face="Microsoft YaHei UI" color="#191917" size="5">' + body + cursor + "</font>"
                + foot
                + "</td></tr></table>"
                '<table width="100%"><tr><td height="8"></td></tr></table>'
            )
        if kind == "tool":
            status = block.get("status") or "pending"
            title = block.get("title") or text or "工具"
            if status == "completed":
                mark, color, label = "✓", "#166534", title
            elif status == "failed":
                mark, color, label = "✕", "#991B1B", title
            elif status == "in_progress":
                mark, color, label = "●", "#1F4E79", title
            else:
                mark, color, label = "○", "#6B7280", title + " · 等待允许"
            return (
                '<table width="100%" cellspacing="0" cellpadding="8" bgcolor="#EEEBE3">'
                "<tr><td>"
                '<font face="Microsoft YaHei UI" color="' + color + '" size="4">' + _escape_inline(mark + "  " + label) + "</font>"
                "</td></tr></table>"
                '<table width="100%"><tr><td height="8"></td></tr></table>'
            )
        if kind == "error":
            body = _escape(text)
            return (
                '<table width="100%" cellspacing="0" cellpadding="12" bgcolor="#F6E4E4">'
                '<tr><td width="100%">'
                '<font face="Microsoft YaHei UI" color="#842029" size="5">' + body + "</font>"
                "</td></tr></table>"
                '<table width="100%"><tr><td height="8"></td></tr></table>'
            )
        return '<p align="center"><font face="Microsoft YaHei UI" color="#9A9588" size="3">' + _escape(text) + "</font></p>"

    def _render(self, force=False):
        self._render_queued = False
        if self._feed_mode == "widgets":
            self._sync_feed_widgets(force=force)
            self._scroll_feed(later=True)
            return
        html = (
            '<html><body style="margin:0; padding:8px; background:#F5F4F0;">'
            + "".join(self._block_html(b) for b in self._blocks)
            + "</body></html>"
        )
        self.feed.setHtml(html)
        self._scroll_feed(later=True)

    def _schedule_render(self):
        if self._render_queued:
            return
        self._render_queued = True
        timer = pya.QTimer()
        timer.setSingleShot(True)

        def _fire(*_args):
            self._render()

        timer.timeout += _fire
        self._ui_timers.append(timer)
        timer.start(40)

    def _close_thought_stream(self):
        if self._blocks and self._blocks[-1].get("kind") == "thought":
            self._blocks[-1]["streaming"] = False

    def _append_thought(self, text):
        self._show_feed()
        self._agent_open = False
        if self._blocks and self._blocks[-1].get("kind") == "thought" and self._blocks[-1].get("streaming"):
            self._blocks[-1]["text"] = (self._blocks[-1].get("text") or "") + text
            self._schedule_render()
            return
        ident = "t%s" % (len(self._blocks) + 1)
        self._blocks.append(
            {
                "kind": "thought",
                "id": ident,
                "text": text,
                "expanded": True,
                "streaming": True,
            }
        )
        self._schedule_render()

    def _on_feed_anchor(self, url):
        raw = str(_qt_get(url, "toString", url) or url or "")
        if "thought:" not in raw:
            try:
                pya.QDesktopServices.openUrl(url)
            except Exception:
                pass
            return
        ident = raw.split("thought:")[-1].split("/")[-1].strip()
        for i, block in enumerate(self._blocks):
            if block.get("kind") == "thought" and str(block.get("id") or "") == ident:
                block["expanded"] = not bool(block.get("expanded"))
                if i < len(self._row_widgets):
                    self._fill_row(self._row_widgets[i], block)
                else:
                    self._render()
                return

    def _bubble(self, text, kind="agent"):
        self._show_feed()
        if kind == "agent":
            self._close_thought_stream()
        if kind == "agent" and self._agent_open and self._blocks and self._blocks[-1]["kind"] == "agent":
            self._blocks[-1]["text"] += text
            self._blocks[-1]["streaming"] = True
            self._schedule_render()
            return
        if kind != "agent":
            self._agent_open = False
        block = {"kind": kind, "text": text}
        if kind == "agent":
            self._agent_open = True
            block["streaming"] = True
            block["model"] = self._model_label()
        self._blocks.append(block)
        if kind == "agent":
            self._schedule_render()
        else:
            self._render()

    def _upsert_tool(self, payload):
        self._show_feed()
        self._agent_open = False
        call_id = str(payload.get("toolCallId") or "")
        title = payload.get("title") or payload.get("name") or ""
        title = str(title)
        if title.startswith("call_") or title == call_id:
            title = ""
        status = payload.get("status") or "pending"
        found = None
        if call_id:
            for block in self._blocks:
                if block.get("kind") == "tool" and block.get("id") == call_id:
                    found = block
                    break
        if found is None:
            found = {"kind": "tool", "id": call_id, "title": title or "工具", "status": status, "text": title or "工具"}
            self._blocks.append(found)
        if title:
            found["title"] = title
            found["text"] = title
        found["status"] = status
        if self._patch_block(found):
            self._scroll_feed(later=False)
            return
        self._render()

    def _composer_text(self) -> str:
        if hasattr(self.input, "toPlainText"):
            return str(_qt_get(self.input, "toPlainText", "") or "").strip()
        return str(_qt_get(self.input, "text", "") or "").strip()

    def _clear_composer(self):
        try:
            self.input.setPlainText("")
        except Exception:
            self.input.setText("")

    def _current_access_mode(self) -> str:
        mode = str(getattr(self, "_access_mode", "") or "")
        if mode:
            return mode
        return "approve"

    def _access_label(self) -> str:
        return dict(self._access_labels()).get(self._current_access_mode(), "审批访问")

    def _make_pill_btn(self, name, parent, width_min, width_max, tooltip, on_click):
        btn = pya.QPushButton(parent)
        btn.setObjectName(name)
        try:
            btn.setMinimumWidth(int(width_min))
            btn.setMaximumWidth(int(width_max))
        except Exception:
            pass
        try:
            btn.setToolTip(tooltip)
        except Exception:
            pass
        try:
            btn.clicked += on_click
        except Exception:
            pass
        return btn

    def _build_model_picker(self, parent):
        popup = pya.QFrame(self)
        popup.setObjectName("pickerPopup")
        _enable_radius(popup)
        try:
            popup.setMinimumWidth(320)
            popup.setMinimumHeight(220)
        except Exception:
            pass
        outer = pya.QHBoxLayout(popup)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)
        left = pya.QWidget(popup)
        left.setObjectName("pickerCol")
        left_l = pya.QVBoxLayout(left)
        left_l.setContentsMargins(4, 2, 4, 2)
        left_l.setSpacing(2)
        head = pya.QLabel("模型", left)
        head.setObjectName("pickerHeading")
        left_l.addWidget(head)
        self._model_list = pya.QWidget(left)
        self._model_list_l = pya.QVBoxLayout(self._model_list)
        self._model_list_l.setContentsMargins(0, 0, 0, 0)
        self._model_list_l.setSpacing(2)
        left_l.addWidget(self._model_list)
        add = pya.QPushButton("+  添加接口", left)
        add.setObjectName("pickerAdd")
        try:
            add.setToolTip("添加 OpenAI 兼容的 Chat Completions 接口，密钥只存在本机")
        except Exception:
            pass
        add.clicked += self._add_custom_api
        left_l.addWidget(add)
        split = pya.QFrame(popup)
        split.setObjectName("pickerSplit")
        try:
            split.setFixedWidth(1)
        except Exception:
            pass
        right = pya.QWidget(popup)
        right.setObjectName("pickerCol")
        right_l = pya.QVBoxLayout(right)
        right_l.setContentsMargins(4, 2, 4, 2)
        right_l.setSpacing(2)
        ehead = pya.QLabel("思考强度", right)
        ehead.setObjectName("pickerHeading")
        right_l.addWidget(ehead)
        self._effort_list = pya.QWidget(right)
        self._effort_list_l = pya.QVBoxLayout(self._effort_list)
        self._effort_list_l.setContentsMargins(0, 0, 0, 0)
        self._effort_list_l.setSpacing(2)
        right_l.addWidget(self._effort_list)
        right_l.addStretch(1)
        outer.addWidget(left, 1)
        outer.addWidget(split)
        outer.addWidget(right)
        self._picker = popup
        self._picker_split = split
        self._picker_effort = right
        self._picker_focus = ""
        popup.hide()

    def _build_access_picker(self, parent):
        popup = pya.QFrame(self)
        popup.setObjectName("pickerPopup")
        _enable_radius(popup)
        try:
            popup.setMinimumWidth(180)
        except Exception:
            pass
        lay = pya.QVBoxLayout(popup)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(2)
        head = pya.QLabel("权限", popup)
        head.setObjectName("pickerHeading")
        lay.addWidget(head)
        self._access_list = pya.QWidget(popup)
        self._access_list_l = pya.QVBoxLayout(self._access_list)
        self._access_list_l.setContentsMargins(0, 0, 0, 0)
        self._access_list_l.setSpacing(2)
        lay.addWidget(self._access_list)
        self._access_picker = popup
        popup.hide()

    def _clear_layout(self, lay):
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
            widget = item.widget() if item is not None else None
            if widget is None:
                continue
            try:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            except Exception:
                pass

    def _place_popup(self, popup, anchor):
        try:
            popup.adjustSize()
        except Exception:
            pass
        pt = None
        try:
            pt = anchor.mapTo(self, pya.QPoint(0, 0))
        except Exception:
            try:
                pt = anchor.pos
                if callable(pt):
                    pt = pt()
            except Exception:
                pt = None
        xattr = getattr(pt, "x", 8) if pt is not None else 8
        yattr = getattr(pt, "y", 8) if pt is not None else 8
        x = xattr() if callable(xattr) else xattr
        y = yattr() if callable(yattr) else yattr
        ph = int(_qt_get(popup, "height", 220) or 220)
        pw = int(_qt_get(popup, "width", 320) or 320)
        ah = int(_qt_get(anchor, "height", 32) or 32)
        parent_w = int(_qt_get(self, "width", 400) or 400)
        top = int(y or 0) - ph - 8
        if top < 8:
            top = int(y or 0) + ah + 6
        left = max(8, min(int(x or 8), max(8, parent_w - pw - 8)))
        try:
            popup.setParent(self)
        except Exception:
            pass
        try:
            popup.move(int(left), int(max(8, top)))
        except Exception:
            pass
        try:
            popup.resize(max(pw, 300), max(ph, 220))
        except Exception:
            pass
        try:
            popup.raise_()
        except Exception:
            pass

    def _toggle_model_picker(self, *_args):
        popup = getattr(self, "_picker", None)
        if popup is None:
            return
        visible = bool(_qt_get(popup, "isVisible", False))
        access = getattr(self, "_access_picker", None)
        if access is not None:
            try:
                access.hide()
            except Exception:
                pass
        if visible:
            try:
                popup.hide()
            except Exception:
                pass
            return
        self._picker_focus = str((self._selected_backend() or {}).get("id") or "")
        self._fill_model_picker()
        self._place_popup(popup, self.combo)
        try:
            popup.show()
            popup.raise_()
        except Exception:
            pass

    def _toggle_access_picker(self, *_args):
        popup = getattr(self, "_access_picker", None)
        if popup is None:
            return
        visible = bool(_qt_get(popup, "isVisible", False))
        picker = getattr(self, "_picker", None)
        if picker is not None:
            try:
                picker.hide()
            except Exception:
                pass
        if visible:
            try:
                popup.hide()
            except Exception:
                pass
            return
        self._fill_access_picker()
        self._place_popup(popup, self.access_combo)
        try:
            popup.show()
            popup.raise_()
        except Exception:
            pass

    def _hide_pickers(self):
        for name in ("_picker", "_access_picker"):
            w = getattr(self, name, None)
            if w is None:
                continue
            try:
                w.hide()
            except Exception:
                pass

    def _effort_labels(self):
        try:
            from access_policy import EFFORTS

            return list(EFFORTS)
        except Exception:
            return [("none", "关"), ("low", "低"), ("high", "高"), ("max", "最强")]

    def _effort_short(self, effort=None):
        effort = effort or self._current_effort()
        mapping = {"none": "", "low": "低", "high": "高", "max": "最强"}
        return mapping.get(effort, "")

    def _access_labels(self):
        try:
            from access_policy import MODES

            return list(MODES)
        except Exception:
            return [("local", "完全本地访问"), ("approve", "审批访问"), ("secure", "安全访问")]

    def _refresh_picker_labels(self):
        spec = self._selected_backend() or {}
        name = self._model_label(spec) or "模型"
        if self._effort_supports_backend(spec):
            extra = self._effort_short()
            if extra:
                name = "%s  %s" % (name, extra)
        try:
            self.combo.setText(name)
        except Exception:
            pass
        access_map = dict(self._access_labels())
        try:
            self.access_combo.setText(str(access_map.get(self._current_access_mode(), "审批访问")))
        except Exception:
            pass
        self._refresh_recipe_btn()

    def _fill_model_picker(self):
        self._backends = list_backends()
        self._clear_layout(self._model_list_l)
        current = str((self._selected_backend() or {}).get("id") or "")
        focus = str(getattr(self, "_picker_focus", "") or current)
        focus_spec = None
        for spec in self._backends:
            ident = str(spec.get("id") or "")
            if ident == focus:
                focus_spec = spec
            row = pya.QWidget(self._model_list)
            h = pya.QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(0)
            mark = "✓  " if ident == current else "    "
            label = model_display_name(spec) or ident
            if ident == current and self._effort_supports_backend(spec):
                extra = self._effort_short()
                if extra:
                    label = "%s  %s" % (label, extra)
            btn = pya.QPushButton(mark + label, row)
            btn.setObjectName("pickerRow")
            try:
                btn.setCheckable(True)
                btn.setChecked(ident == current)
            except Exception:
                pass
            self._bind_pick(btn, lambda sid=ident: self._pick_backend_id(sid, keep_open=self._effort_supports_id(sid)))
            h.addWidget(btn, 1)
            if self._effort_supports_backend(spec):
                chev = pya.QPushButton("›", row)
                chev.setObjectName("pickerChevron")
                self._bind_pick(chev, lambda sid=ident: self._show_effort_for(sid))
                h.addWidget(chev, 0)
            self._model_list_l.addWidget(row)
        show_effort = self._effort_supports_backend(focus_spec)
        try:
            self._picker_effort.setVisible(show_effort)
            self._picker_split.setVisible(show_effort)
        except Exception:
            pass
        self._fill_effort_picker()
        try:
            self._picker.adjustSize()
        except Exception:
            pass

    def _fill_effort_picker(self):
        self._clear_layout(self._effort_list_l)
        current = self._current_effort()
        shorts = {"none": "关", "low": "低", "high": "高", "max": "最强"}
        for key, label in self._effort_labels():
            shown = shorts.get(key) or str(label).replace("思考", "")
            mark = "✓  " if key == current else "    "
            btn = pya.QPushButton(mark + shown, self._effort_list)
            btn.setObjectName("pickerEffort")
            try:
                btn.setCheckable(True)
                btn.setChecked(key == current)
            except Exception:
                pass
            self._bind_pick(btn, lambda effort=key: self._pick_effort(effort, close=True))
            self._effort_list_l.addWidget(btn)

    def _fill_access_picker(self):
        self._clear_layout(self._access_list_l)
        current = self._current_access_mode()
        for key, label in self._access_labels():
            mark = "✓  " if key == current else "    "
            btn = pya.QPushButton(mark + str(label), self._access_list)
            btn.setObjectName("pickerRow")
            try:
                btn.setCheckable(True)
                btn.setChecked(key == current)
            except Exception:
                pass
            self._bind_pick(btn, lambda mode=key: self._pick_access(mode))
            self._access_list_l.addWidget(btn)
        try:
            self._access_picker.adjustSize()
        except Exception:
            pass

    def _bind_pick(self, btn, fn):
        def _go(*_args):
            fn()

        try:
            btn.clicked += _go
        except Exception:
            pass

    def _effort_supports_id(self, ident):
        for spec in self._backends:
            if spec.get("id") == ident:
                return self._effort_supports_backend(spec)
        return False

    def _show_effort_for(self, ident):
        self._picker_focus = str(ident or "")
        if ident and ident != getattr(self, "_backend_id", ""):
            self._pick_backend_id(ident, keep_open=True)
            return
        self._fill_model_picker()
        self._place_popup(self._picker, self.combo)

    def _pick_backend_id(self, ident, keep_open=False):
        ident = str(ident or "")
        if ident:
            self._backend_id = ident
            self._picker_focus = ident
        self._sync_loop_mode()
        self._refresh_picker_labels()
        self._on_backend_combo()
        if keep_open and self._effort_supports_backend():
            self._fill_model_picker()
            self._place_popup(self._picker, self.combo)
            return
        if not keep_open:
            self._hide_pickers()

    def _pick_access(self, mode):
        self._access_mode = str(mode or "approve")
        self._refresh_picker_labels()
        self._on_access_combo()
        self._hide_pickers()

    def _pick_effort(self, effort, close=False):
        if not self._effort_supports_backend():
            return
        self._effort_id = str(effort or "none")
        self._refresh_picker_labels()
        self._on_effort_combo()
        if close:
            self._hide_pickers()
        else:
            self._fill_model_picker()

    def _thinking_on(self) -> bool:
        return self._current_effort() != "none"

    def _current_effort(self) -> str:
        return str(getattr(self, "_effort_id", None) or "none")

    def _effort_supports_backend(self, spec=None) -> bool:
        spec = spec or self._selected_backend() or {}
        try:
            return bool(backend_supports_thinking(spec))
        except Exception:
            return str(spec.get("id") or "") == "deepseek"

    def _add_custom_api(self, *_args):
        self._hide_pickers()
        dlg = pya.QDialog(self)
        dlg.setWindowTitle("添加接口")
        try:
            dlg.resize(360, 240)
        except Exception:
            pass
        lay = pya.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 12)
        lay.setSpacing(8)
        hint = pya.QLabel("OpenAI 兼容的 Chat Completions。密钥只存在本机，不进仓库。", dlg)
        hint.setWordWrap(True)
        hint.setObjectName("pickerHeading")
        lay.addWidget(hint)
        fields = []
        for title, echo in (("显示名", False), ("接口地址", False), ("模型名", False), ("API 密钥", True)):
            lab = pya.QLabel(title, dlg)
            edit = pya.QLineEdit(dlg)
            if echo:
                mode = getattr(pya.QLineEdit, "Password", None)
                if mode is None:
                    inner = getattr(pya.QLineEdit, "EchoMode", None)
                    mode = getattr(inner, "Password", None) if inner is not None else None
                if mode is not None:
                    try:
                        edit.setEchoMode(mode)
                    except Exception:
                        pass
            lay.addWidget(lab)
            lay.addWidget(edit)
            fields.append(edit)
        think = None
        try:
            think = pya.QCheckBox("支持思考强度（DeepSeek 类接口）", dlg)
            lay.addWidget(think)
        except Exception:
            think = None
        row = pya.QHBoxLayout()
        row.addStretch(1)
        cancel = pya.QPushButton("取消", dlg)
        ok = pya.QPushButton("保存", dlg)
        ok.setObjectName("sendBtn")
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

        def _close(*_a):
            try:
                dlg.reject()
            except Exception:
                dlg.hide()

        def _save(*_a):
            name = str(_qt_get(fields[0], "text", "") or "").strip()
            url = str(_qt_get(fields[1], "text", "") or "").strip()
            model = str(_qt_get(fields[2], "text", "") or "").strip()
            key = str(_qt_get(fields[3], "text", "") or "").strip()
            if not name or not url or not model:
                try:
                    fields[0].setFocus()
                except Exception:
                    pass
                return
            try:
                from access_policy import save_custom_api

                checked = bool(_qt_get(think, "isChecked", False)) if think is not None else False
                ident = save_custom_api(
                    {
                        "short": name,
                        "base_url": url,
                        "model": model,
                        "api_key": key,
                        "thinking": checked or ("deepseek" in url.lower()),
                    }
                )
            except Exception as exc:
                self._bubble("无法保存接口：%s" % exc, "error")
                try:
                    dlg.reject()
                except Exception:
                    dlg.hide()
                return
            self._backends = list_backends()
            self._pick_backend_id(ident, keep_open=False)
            try:
                dlg.accept()
            except Exception:
                dlg.hide()

        cancel.clicked += _close
        ok.clicked += _save
        try:
            dlg.exec_()
        except Exception:
            try:
                dlg.exec()
            except Exception:
                dlg.show()

    def _on_effort_combo(self, *_args) -> None:
        if not self._effort_supports_backend():
            self.client.thinking = False
            self.client.thinking_effort = "none"
            return
        effort = self._current_effort()
        try:
            from access_policy import save_thinking_effort

            save_thinking_effort(effort)
        except Exception:
            pass
        self.client.thinking = effort != "none"
        self.client.thinking_effort = effort

    def _on_think_toggle(self, *_args) -> None:
        self._on_effort_combo()

    def _on_access_combo(self, *_args) -> None:
        mode = self._current_access_mode()
        try:
            from access_policy import save_access_mode

            save_access_mode(mode)
        except Exception:
            pass
        self.client.access_mode = mode
        if getattr(self, "perm_cap", None) is not None:
            label = self._access_label()
            self.perm_cap.setText("%s · 允许后执行 · 不改 GDS" % label)

    def _current_loop_mode(self) -> str:
        mode = str(getattr(self, "_loop_mode", "") or "")
        if mode in ("v1", "v2"):
            return mode
        return "v1"

    def _sync_loop_mode(self) -> None:
        try:
            from access_policy import load_loop_mode

            self._loop_mode = load_loop_mode(profile=str(getattr(self, "_backend_id", "") or ""))
        except Exception:
            pass
        self._refresh_recipe_btn()

    def _refresh_recipe_btn(self) -> None:
        btn = getattr(self, "recipe_btn", None)
        if btn is None:
            return
        on = self._current_loop_mode() == "v2"
        self._recipe_guard = True
        try:
            btn.setChecked(on)
            btn.setText("配方模式")
        except Exception:
            pass
        self._recipe_guard = False

    def _toggle_recipe(self, *_args) -> None:
        if getattr(self, "_recipe_guard", False):
            return
        on = self._current_loop_mode() != "v2"
        btn = getattr(self, "recipe_btn", None)
        if btn is not None:
            try:
                on = bool(_qt_get(btn, "isChecked", on))
            except Exception:
                pass
        mode = "v2" if on else "v1"
        self._loop_mode = mode
        try:
            from access_policy import save_loop_mode

            save_loop_mode(mode)
        except Exception:
            pass
        self._hide_pickers()
        self._refresh_recipe_btn()

    def _selected_backend(self):
        ident = str(getattr(self, "_backend_id", "") or "")
        if ident:
            for spec in self._backends:
                if spec.get("id") == ident:
                    return spec
        idx = int(default_backend_index())
        if 0 <= idx < len(self._backends):
            return self._backends[idx]
        return None

    def _model_label(self, spec=None) -> str:
        spec = spec or self._selected_backend() or {}
        return model_display_name(spec, backend_id=str(getattr(self.client, "backend_id", "") or ""))

    def _backend_label(self, spec=None) -> str:
        return self._model_label(spec) or "Agent"

    def _connected_status(self) -> str:
        live = self.client.backend_id
        for spec in self._backends:
            if spec.get("id") == live:
                return "已连接 · %s" % model_display_name(spec)
        return "已连接 · %s" % (self._model_label() or live or "Agent")

    def _mark_turn_start(self) -> None:
        self._turn_started = time.time()
        self._turn_tokens = None
        self._last_tool_rounds = 0
        self._stick_bottom = True

    def _stamp_turn(self) -> None:
        started = getattr(self, "_turn_started", None)
        elapsed = 0.0
        if started:
            try:
                elapsed = max(0.0, time.time() - float(started))
            except (TypeError, ValueError):
                elapsed = 0.0
        self._turn_started = None
        clock = format_clock()
        dur = format_elapsed(elapsed)
        model = self._model_label()
        tokens = format_token_count(getattr(self, "_turn_tokens", None))
        target = None
        for block in reversed(self._blocks):
            kind = block.get("kind")
            if kind == "user":
                break
            if kind == "agent":
                target = block
                break
        if target is None:
            line = format_turn_footer(clock, dur, model, tokens)
            if line:
                self._blocks.append({"kind": "sys", "text": line})
            return
        target["model"] = model
        target["ended"] = clock
        target["elapsed"] = dur
        target["tokens"] = tokens
        target["streaming"] = False
        self._patch_block(target)

    def _on_backend_combo(self, *_args) -> None:
        spec = self._selected_backend()
        if spec is None:
            return
        wanted = spec.get("id") or ""
        if not self.client.running() and not self.client.session_id:
            return
        if self.client.backend_id == wanted:
            return
        self._pending_prompt = None
        self._pending_attachments = None
        self.client.stop()
        self._agent_open = False
        self._bubble("已切换到 %s" % self._backend_label(spec), "sys")
        self._connect()

    def _connect(self) -> None:
        spec = self._selected_backend()
        if spec is None:
            return
        spec = dict(spec)
        self.client.layout_path = _pya_layout_path() or self.client.layout_path
        mode = self._current_access_mode()
        self.client.access_mode = mode
        effort = self._current_effort() if self._effort_supports_backend(spec) else "none"
        self.client.thinking_effort = effort
        self.client.thinking = effort != "none"
        extra = dict(spec.get("env") or {})
        extra["AGENT_CHANNEL_ACCESS"] = mode
        extra["AGENT_CHANNEL_THINKING"] = "1" if self.client.thinking else "0"
        extra["AGENT_CHANNEL_EFFORT"] = effort
        port = _host_klink_port()
        if port:
            extra["AGENT_CHANNEL_KLINK_PORT"] = port
        spec["env"] = extra
        self._set_status("正在接通 · %s…" % self._backend_label(spec), "#F59E0B")
        self.client.start(spec)
        self.btn_connect.setVisible(False)
        self.btn_disconnect.setVisible(True)

    def _disconnect(self) -> None:
        self.client.stop()
        self._pending_prompt = None
        self._pending_attachments = None
        self.btn_connect.setVisible(True)
        self.btn_disconnect.setVisible(False)
        self._set_working(False)
        self.perm_box.setVisible(False)
        self._set_status("未连接", "#9CA3AF")
        self._agent_open = False
        if not any(b.get("kind") == "sys" and b.get("text") == "已断开" for b in self._blocks[-2:]):
            self._bubble("已断开", "sys")

    def _send(self) -> None:
        if self._working or self.client.busy or self._pending_prompt:
            return
        text = self._composer_text()
        atts = list(getattr(self, "_attachments", None) or [])
        if not text and not atts:
            return
        payload = text
        if atts:
            try:
                from project_files import format_attachments_for_prompt

                payload = format_attachments_for_prompt(text, atts)
            except Exception:
                payload = text
        display = text or "（导入文件）"
        if atts:
            names = "、".join(str(item.get("name") or "file") for item in atts)
            display = ((text + "\n") if text else "") + "附 " + names
        self._last_payload = payload
        self._last_atts = list(atts)
        self._hide_pickers()
        self._clear_composer()
        self._attachments = []
        self._refresh_attach_row()
        self._agent_open = False
        self._bubble(display, "user")
        self._mark_turn_start()
        self._set_working(True)
        self.client.layout_path = _pya_layout_path() or self.client.layout_path
        spec = self._selected_backend()
        wanted = (spec or {}).get("id") or ""
        if (not self.client.session_id) or (wanted and self.client.backend_id != wanted):
            self._pending_prompt = payload
            self._pending_attachments = atts
            self._connect()
            return
        self.client.send_prompt(payload, attachments=atts)

    def _retry_last(self) -> None:
        if self._working or self.client.busy:
            return
        payload = self._last_payload
        atts = list(self._last_atts or [])
        if not payload and not atts:
            self._bubble("没有可重试的上一轮。", "sys")
            return
        self._hide_pickers()
        self._agent_open = False
        self._bubble("重试上一轮", "sys")
        self._mark_turn_start()
        self._set_working(True)
        self.client.layout_path = _pya_layout_path() or self.client.layout_path
        spec = self._selected_backend()
        wanted = (spec or {}).get("id") or ""
        if (not self.client.session_id) or (wanted and self.client.backend_id != wanted):
            self._pending_prompt = payload
            self._pending_attachments = atts
            self._connect()
            return
        self.client.send_prompt(payload, attachments=atts)

    def _show_fail(self, text, retry=True):
        detail = str(text or "未知错误").strip() or "未知错误"
        if len(detail) > 500:
            detail = detail[:500] + "…"
        self._turn_started = None
        self._set_working(False)
        self._set_status("处理失败", "#EF4444")
        self._bubble("处理失败：%s" % detail, "error")
        if self._blocks and self._blocks[-1].get("kind") == "error":
            self._blocks[-1]["retry"] = bool(retry and (self._last_payload or self._last_atts))
            self._render()
            self._scroll_feed(later=True)

    def _cancel(self) -> None:
        self._pending_prompt = None
        self._pending_attachments = None
        self._turn_started = None
        self.perm_box.setVisible(False)
        try:
            self.client.cancel()
        except Exception:
            pass
        self._set_working(False)
        if self.client.session_id:
            self._set_status(self._connected_status(), "#22C55E")
        else:
            self._set_status("未连接", "#9CA3AF")
        self._close_thought_stream()
        if self._blocks and self._blocks[-1].get("kind") in ("agent", "thought"):
            self._blocks[-1]["streaming"] = False
            self._render()
        self._bubble("已停止这一轮", "sys")

    def _restore_transcript(self) -> None:
        if any(block.get("kind") == "agent" for block in self._blocks):
            return
        try:
            import importlib
            import memory_store as _memory_store
            importlib.reload(_memory_store)
            MemoryStore = _memory_store.MemoryStore
        except Exception:
            return
        layout = _pya_layout_path() or self.client.layout_path or ""
        try:
            turns = MemoryStore(layout).display_turns(12)
        except Exception:
            return
        if not turns:
            return
        pending = [block for block in self._blocks if block.get("kind") in ("user", "sys")]
        pending_text = [block.get("text") for block in pending if block.get("kind") == "user"]
        restored = []
        for turn in turns:
            text = turn.get("text") or ""
            if turn.get("kind") == "user" and text in pending_text:
                continue
            restored.append(
                {
                    "kind": turn.get("kind") or "agent",
                    "id": "t%s" % (len(restored) + 1),
                    "text": text,
                    "streaming": False,
                    "expanded": False,
                    "status": turn.get("status") or "completed",
                    "title": turn.get("title") or text,
                }
            )
        if not restored:
            return
        self._blocks = restored + [{"kind": "sys", "text": "已恢复本图对话"}] + pending
        self._show_feed()
        self._render()

    def _note_tool_rounds(self, payload) -> None:
        rounds = 0
        if isinstance(payload, dict):
            try:
                rounds = int(payload.get("toolRounds") or 0)
            except (TypeError, ValueError):
                rounds = 0
        self._last_tool_rounds = rounds

    def _maybe_cap_hint(self) -> None:
        cap = _V2_ROUND_CAP if self._current_loop_mode() == "v2" else _V1_ROUND_CAP
        rounds = int(getattr(self, "_last_tool_rounds", 0) or 0)
        if cap > 0 and rounds >= cap:
            self._cap_strikes = int(getattr(self, "_cap_strikes", 0) or 0) + 1
        else:
            self._cap_strikes = 0
        self._last_tool_rounds = 0
        if int(self._cap_strikes or 0) < 3:
            return
        self._cap_strikes = 0
        self._bubble(_CAP_STRIKE_HINT, "sys")

    def _on_client_event(self, kind: str, payload) -> None:
        if kind == "status":
            text = str(payload)
            if text == "未连接":
                self._set_status("未连接", "#9CA3AF")
                return
            if self._working:
                return
            if text.startswith("已连接"):
                self._set_status(self._connected_status(), "#22C55E")
            elif "握手" in text or "正在" in text:
                self._set_status("正在接通…", "#F59E0B")
            else:
                self._set_status(text, "#6B7280")
            return
        if kind == "ready":
            self._restore_transcript()
            pending = self._pending_prompt
            pending_atts = self._pending_attachments
            self._pending_prompt = None
            self._pending_attachments = None
            if pending:
                self._set_working(True)
                self.client.send_prompt(pending, attachments=pending_atts)
            else:
                if not self._working:
                    self._set_working(False)
                    self._set_status(self._connected_status(), "#22C55E")
                if _smoke_mode() == "chat":
                    self.input.setPlainText("你好") if hasattr(self.input, "setPlainText") else self.input.setText("你好")
                    self._send()
            return
        if kind in ("agent_text", "agent_thought", "tool", "tool_update") and not self._working:
            return
        if kind == "agent_text":
            self._bubble(str(payload), "agent")
            return
        if kind == "agent_thought":
            self._append_thought(str(payload))
            return
        if kind == "tool":
            self._upsert_tool(payload if isinstance(payload, dict) else {"title": str(payload)})
            return
        if kind == "tool_update":
            if isinstance(payload, dict):
                self._upsert_tool(payload)
            return
        if kind == "permission":
            tool = payload.get("toolCall") or {}
            title = tool.get("title") or "klink 调用"
            if str(title).startswith("call_"):
                title = "klink 调用"
            self.perm_label.setText(str(title))
            tool_kind = str(tool.get("kind") or "")
            if tool_kind == "edit" or str(title).startswith("写入"):
                self.perm_cap.setText("%s · 允许后写入当前版图 · 可撤销" % self._access_label())
            else:
                self.perm_cap.setText("%s · 允许后执行 · 不改 GDS" % self._access_label())
            self.perm_box.setVisible(True)
            self._set_status("等待确认", "#F59E0B")
            return
        if kind == "permission_clear":
            self.perm_box.setVisible(False)
            if self._working:
                self._set_status("正在处理…", "#DC2626")
            elif self.client.session_id:
                self._set_status(self._connected_status(), "#22C55E")
            return
        if kind == "usage":
            self._turn_tokens = payload if isinstance(payload, dict) else None
            self._note_tool_rounds(payload)
            return
        if kind == "stop":
            self._set_working(False)
            self._set_status(self._connected_status(), "#22C55E")
            self._agent_open = False
            self._close_thought_stream()
            if self._blocks and self._blocks[-1].get("kind") == "agent":
                self._blocks[-1]["streaming"] = False
            self._stick_bottom = True
            self._stamp_turn()
            self._maybe_cap_hint()
            self._render()
            self._scroll_feed(later=True)
            return
        if kind == "cancelled":
            if not self.client.session_id:
                try:
                    self._connect()
                except Exception:
                    pass
            return
        if kind == "error":
            self.btn_connect.setVisible(True)
            self.btn_disconnect.setVisible(self.client.running())
            self._show_fail(payload, retry=True)
            return
        if kind == "stderr":
            return


class AgentDock(pya.QDockWidget):
    def __init__(self, parent=None):
        super().__init__("Agent", parent)
        self.setObjectName("agent_for_klayout_channel")
        try:
            self.setAllowedAreas(
                pya.Qt.LeftDockWidgetArea | pya.Qt.RightDockWidgetArea
            )
        except Exception:
            pass
        self.panel = AgentChannelWidget(self)
        self.setWidget(self.panel)
        try:
            self.setMinimumWidth(320)
        except Exception:
            pass


def _find_channel_docks(mw):
    found = []
    widgets = []
    try:
        app = pya.QApplication.instance()
        widgets = list(app.allWidgets())
    except Exception:
        widgets = []
    try:
        widgets.extend(list(mw.findChildren(pya.QDockWidget)))
    except Exception:
        pass
    held = _HOLD.get("dock")
    if held is not None:
        widgets.append(held)
    seen = set()
    for dock in widgets:
        ident = id(dock)
        if ident in seen:
            continue
        seen.add(ident)
        name = str(_qt_get(dock, "objectName", "") or "")
        title = str(_qt_get(dock, "windowTitle", "") or "")
        if name == "agent_for_klayout_channel" or title in ("Agent Channel", "Agent"):
            found.append(dock)
    return found


def _ensure_chat_height(mw, dock):
    try:
        mw.resizeDocks([dock], [720], getattr(pya.Qt, "Vertical", 2))
    except Exception:
        pass
    try:
        mw.resizeDocks([dock], [400], getattr(pya.Qt, "Horizontal", 1))
    except Exception:
        pass


def _dock_named(mw, titles, names=()):
    titles = {str(item).strip() for item in titles}
    names = {str(item).strip() for item in names}
    for w in _find_named_docks(mw):
        title = str(_qt_get(w, "windowTitle", "") or "").strip()
        name = str(_qt_get(w, "objectName", "") or "").strip()
        if title in titles or name in names:
            return w
    return None


def _move_dock(mw, widget, area):
    if widget is None:
        return
    try:
        mw.addDockWidget(area, widget)
    except Exception:
        try:
            mw.addDockWidget(int(area), widget)
        except Exception:
            return
    try:
        widget.show()
    except Exception:
        pass


def _place_as_chat_column(mw, dock):
    """Layers go left under Cells; Agent keeps the full-height right column."""
    layers = _dock_named(mw, ("Layers", "图层"), ("lp_dock_widget",))
    toolbox = _dock_named(mw, ("Layer Toolbox",), ("lt_dock_widget",))
    cells = _dock_named(mw, ("Cells", "Cell"), ("hp_dock_widget",))
    left = _left_area()
    right = _right_area()
    vertical = getattr(pya.Qt, "Vertical", 2)
    _move_dock(mw, dock, right)
    _move_dock(mw, layers, left)
    if cells is not None and layers is not None:
        try:
            mw.splitDockWidget(cells, layers, vertical)
        except Exception:
            try:
                mw.splitDockWidget(cells, layers, 2)
            except Exception:
                pass
    _move_dock(mw, toolbox, left)
    if layers is not None and toolbox is not None:
        try:
            mw.tabifyDockWidget(layers, toolbox)
        except Exception:
            pass
        try:
            layers.raise_()
        except Exception:
            pass
    if layers is not None:
        try:
            mw.resizeDocks([layers], [240], vertical)
        except Exception:
            pass
    try:
        dock.show()
        dock.raise_()
    except Exception:
        pass


def _find_named_docks(mw):
    widgets = []
    try:
        widgets.extend(list(pya.QApplication.instance().allWidgets()))
    except Exception:
        pass
    out = []
    seen = set()
    for w in widgets:
        if id(w) in seen:
            continue
        seen.add(id(w))
        typ = str(type(w).__name__)
        name = str(_qt_get(w, "objectName", "") or "")
        title = str(_qt_get(w, "windowTitle", "") or "")
        is_dock = "DockWidget" in typ
        try:
            is_dock = is_dock or isinstance(w, pya.QDockWidget)
        except Exception:
            pass
        if not is_dock and not name.endswith("_dock_widget"):
            continue
        if not is_dock and title.strip() not in (
            "Layers",
            "图层",
            "Layer Toolbox",
            "Cells",
            "Cell",
            "Libraries",
            "Navigator",
            "Bookmarks",
            "Tool Options",
            "Agent",
            "Agent Channel",
        ):
            continue
        out.append(w)
    return out


def start():
    try:
        log_host_version()
    except Exception:
        pass
    app = pya.Application.instance()
    mw = app.main_window() if app is not None else None
    if mw is None:
        timer = pya.QTimer()
        timer.setSingleShot(True)

        def _retry(*_args):
            start()

        timer.timeout += _retry
        _HOLD["timers"].append(timer)
        timer.start(400)
        return

    existing = _find_channel_docks(mw)
    keep = existing[0] if existing else None
    for old in existing[1:]:
        try:
            old.panel.client.stop()
        except Exception:
            pass
        try:
            mw.removeDockWidget(old)
        except Exception:
            pass
        try:
            old.hide()
            old.close()
            old.setParent(None)
            old.deleteLater()
        except Exception:
            pass
    try:
        pya.QApplication.instance().processEvents()
    except Exception:
        pass

    if keep is not None:
        try:
            keep.panel.client.stop()
        except Exception:
            pass
        panel = AgentChannelWidget(keep)
        keep.panel = panel
        keep.setWidget(panel)
        try:
            keep.setWindowTitle("Agent")
        except Exception:
            pass
        keep.show()
        _HOLD["dock"] = keep
        _place_as_chat_column(mw, keep)
        _ensure_chat_height(mw, keep)
        _install_toolbar(mw, keep)
        print("[agent-channel] dock reused")
        _schedule_auto_connect(keep.panel)
        return

    _HOLD["dock"] = None
    dock = AgentDock(mw)
    try:
        mw.addDockWidget(_right_area(), dock)
    except Exception:
        try:
            mw.addDockWidget(int(_right_area()), dock)
        except Exception as exc:
            print("[agent-channel] addDockWidget failed:", exc)
            dock.setParent(None)
            dock.show()
    _place_as_chat_column(mw, dock)
    dock.show()
    _HOLD["dock"] = dock
    _ensure_chat_height(mw, dock)
    _install_toolbar(mw, dock)
    print("[agent-channel] dock ready")
    _schedule_auto_connect(dock.panel)


def _schedule_auto_connect(panel):
    timer = pya.QTimer()
    timer.setSingleShot(True)

    def _go(*_args):
        try:
            if panel.client.running() or panel.client.session_id:
                return
            spec = panel._backends[int(default_backend_index())]
            panel._backend_id = str(spec.get("id") or "")
            panel._refresh_picker_labels()
        except Exception:
            pass
        try:
            panel._connect()
        except Exception:
            pass

    timer.timeout += _go
    _HOLD["timers"].append(timer)
    timer.start(700)


def stop():
    dock = _HOLD.get("dock")
    if dock is None:
        return
    try:
        dock.panel.client.stop()
    except Exception:
        pass
    try:
        mw = pya.Application.instance().main_window()
        if mw is not None:
            mw.removeDockWidget(dock)
    except Exception:
        pass
    _HOLD["dock"] = None


def _install_toolbar(mw, dock):
    menu = mw.menu()
    item_id = "agent_channel_toggle"
    try:
        menu.delete_item("@toolbar.%s" % item_id)
    except Exception:
        pass
    action = pya.Action()
    action.title = "Agent"
    action.icon_text = "Agent"
    action.tool_tip = "Show or hide the Agent chat dock"

    def _toggle(*_args):
        visible = True
        try:
            visible = bool(dock.isVisible())
        except Exception:
            pass
        dock.setVisible(not visible)

    action.on_triggered = _toggle
    menu.insert_item("@toolbar.end", item_id, action)
