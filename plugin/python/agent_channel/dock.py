"""Right-side Agent Channel dock. ACP client UI, not a model."""

from __future__ import annotations

import os
from pathlib import Path

import pya

from .acp_client import AcpClient
from .backends import list_backends

_HOLD = {"dock": None, "timers": []}

ROOT_QSS = """
QWidget#agentChannelRoot {
  background: #F4F5F7;
  color: #111827;
  font-family: 'Segoe UI', 'Microsoft YaHei UI', sans-serif;
  font-size: 13px;
}
QFrame#headerBar {
  background: #F4F5F7;
  border: none;
  border-bottom: 1px solid #E5E7EB;
}
QLabel#statusDot { font-size: 11px; }
QLabel#statusText {
  color: #6B7280;
  font-size: 12px;
}
QComboBox#backendCombo {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  padding: 2px 8px;
  min-height: 26px;
  color: #111827;
}
QComboBox#backendCombo::drop-down { border: none; width: 18px; }
QPushButton#ghostBtn {
  background: transparent;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  padding: 4px 10px;
  color: #374151;
  min-height: 26px;
}
QPushButton#ghostBtn:hover { background: #EEF2FF; }
QPushButton#ghostBtn:disabled { color: #9CA3AF; }
QListWidget#chatFeed {
  background: #F4F5F7;
  border: none;
  outline: none;
  padding: 8px 0px;
}
QListWidget#chatFeed::item {
  border: none;
  background: transparent;
  padding: 0px;
  margin: 0px;
}
QListWidget#chatFeed::item:selected,
QListWidget#chatFeed::item:hover,
QListWidget#chatFeed::item:focus {
  border: none;
  background: transparent;
  outline: none;
}
QFrame#composerBox {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 14px;
}
QPlainTextEdit#composerInput, QTextEdit#composerInput, QLineEdit#composerInput {
  background: transparent;
  border: none;
  color: #111827;
  font-size: 13px;
  padding: 6px 4px;
}
QPushButton#sendBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  padding: 6px 14px;
  font-weight: 600;
  min-height: 28px;
}
QPushButton#sendBtn:hover { background: #1D4ED8; }
QPushButton#sendBtn:disabled { background: #93C5FD; }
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
  border-radius: 12px;
}
QLabel#emptyTitle {
  color: #111827;
  font-size: 15px;
  font-weight: 600;
}
QLabel#emptyHint {
  color: #6B7280;
  font-size: 12px;
}
"""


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


def _right_area():
    qt = pya.Qt
    if hasattr(qt, "RightDockWidgetArea"):
        return qt.RightDockWidgetArea
    dwa = getattr(qt, "DockWidgetArea", None)
    if dwa is not None and hasattr(dwa, "RightDockWidgetArea"):
        return dwa.RightDockWidgetArea
    return 2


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


class ComposerInput(pya.QPlainTextEdit):
    def __init__(self, on_send, parent=None):
        super().__init__(parent)
        self._on_send = on_send
        self.setObjectName("composerInput")
        try:
            self.setPlaceholderText("问当前版图，Enter 发送")
        except Exception:
            pass
        try:
            self.setTabChangesFocus(True)
        except Exception:
            pass
        try:
            self.setFixedHeight(56)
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
        try:
            has_shift = bool(int(mods) & int(shift))
        except Exception:
            has_shift = False
        if enter_keys and int(key) in enter_keys and not has_shift:
            self._on_send()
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
        self._last_agent = None
        self._last_agent_text = ""
        self._last_agent_item = None
        self._has_messages = False
        self._items = []
        self._build()

    def _build(self):
        try:
            self.setStyleSheet(ROOT_QSS)
        except Exception:
            pass
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = pya.QFrame(self)
        header.setObjectName("headerBar")
        h = pya.QHBoxLayout(header)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(8)
        self.status_dot = pya.QLabel("●", header)
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setStyleSheet("color: #9CA3AF;")
        self.status_text = pya.QLabel("未连接", header)
        self.status_text.setObjectName("statusText")
        self.combo = pya.QComboBox(header)
        self.combo.setObjectName("backendCombo")
        for spec in self._backends:
            label = "本地 stub" if spec["id"] == "stub" else "Antigravity"
            try:
                self.combo.addItem(label)
            except Exception:
                self.combo.addItem(str(label))
        self.btn_connect = pya.QPushButton("接通", header)
        self.btn_connect.setObjectName("ghostBtn")
        self.btn_disconnect = pya.QPushButton("断开", header)
        self.btn_disconnect.setObjectName("ghostBtn")
        self.btn_disconnect.setVisible(False)
        h.addWidget(self.status_dot)
        h.addWidget(self.status_text)
        h.addStretch(1)
        h.addWidget(self.combo)
        h.addWidget(self.btn_connect)
        h.addWidget(self.btn_disconnect)
        root.addWidget(header)

        self.feed = pya.QListWidget(self)
        self.feed.setObjectName("chatFeed")
        try:
            self.feed.setSpacing(8)
        except Exception:
            pass
        try:
            self.feed.setWordWrap(True)
        except Exception:
            pass
        try:
            self.feed.setFrameShape(_no_frame())
        except Exception:
            pass
        try:
            mode = getattr(pya.QAbstractItemView, "NoSelection", 0)
            self.feed.setSelectionMode(mode)
        except Exception:
            pass
        try:
            self.feed.setHorizontalScrollBarPolicy(getattr(pya.Qt, "ScrollBarAlwaysOff", 1))
        except Exception:
            pass
        try:
            self.feed.setFocusPolicy(getattr(pya.Qt, "NoFocus", 0))
        except Exception:
            pass
        root.addWidget(self.feed, 1)

        self.empty = pya.QFrame(self)
        empty_l = pya.QVBoxLayout(self.empty)
        empty_l.setContentsMargins(24, 28, 24, 12)
        empty_l.setSpacing(8)
        t = pya.QLabel("问当前版图", self.empty)
        t.setObjectName("emptyTitle")
        t.setAlignment(pya.Qt.AlignCenter if hasattr(pya.Qt, "AlignCenter") else 0x84)
        u = pya.QLabel("工具调用会先出现在对话里，你确认后 klink 才执行。", self.empty)
        u.setObjectName("emptyHint")
        u.setWordWrap(True)
        u.setAlignment(pya.Qt.AlignCenter if hasattr(pya.Qt, "AlignCenter") else 0x84)
        empty_l.addStretch(1)
        empty_l.addWidget(t)
        empty_l.addWidget(u)
        empty_l.addStretch(2)
        root.addWidget(self.empty, 1)
        self.feed.setVisible(False)

        self.perm_box = pya.QFrame(self)
        self.perm_box.setObjectName("permCard")
        perm_l = pya.QVBoxLayout(self.perm_box)
        perm_l.setContentsMargins(12, 10, 12, 10)
        perm_l.setSpacing(8)
        cap = pya.QLabel("需要你允许这次调用", self.perm_box)
        cap.setStyleSheet("color:#9A3412; font-size:11px; font-weight:600;")
        self.perm_label = pya.QLabel("", self.perm_box)
        self.perm_label.setWordWrap(True)
        self.perm_label.setStyleSheet("color:#111827; font-size:13px;")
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
        bottom_l.setSpacing(6)
        composer = pya.QFrame(bottom)
        composer.setObjectName("composerBox")
        c_l = pya.QVBoxLayout(composer)
        c_l.setContentsMargins(10, 6, 10, 8)
        c_l.setSpacing(4)
        try:
            self.input = ComposerInput(self._send, composer)
        except Exception:
            self.input = pya.QLineEdit(composer)
            self.input.setObjectName("composerInput")
            try:
                self.input.setPlaceholderText("问当前版图，Enter 发送")
            except Exception:
                pass
        c_l.addWidget(self.input)
        btn_row = pya.QHBoxLayout()
        self.hint = pya.QLabel("不离开画布 · 改图需确认", composer)
        self.hint.setStyleSheet("color:#9CA3AF; font-size:11px;")
        btn_row.addWidget(self.hint)
        btn_row.addStretch(1)
        self.btn_cancel = pya.QPushButton("停止", composer)
        self.btn_cancel.setObjectName("cancelBtn")
        self.btn_cancel.setVisible(False)
        self.btn_send = pya.QPushButton("发送", composer)
        self.btn_send.setObjectName("sendBtn")
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_send)
        c_l.addLayout(btn_row)
        bottom_l.addWidget(composer)
        root.addWidget(bottom)

        self.btn_connect.clicked += self._connect
        self.btn_disconnect.clicked += self._disconnect
        self.btn_send.clicked += self._send
        self.btn_cancel.clicked += self._cancel
        self.btn_allow.clicked += lambda: self.client.answer_permission("allow-once")
        self.btn_deny.clicked += lambda: self.client.answer_permission("reject-once")
        if hasattr(self.input, "returnPressed"):
            try:
                self.input.returnPressed += self._send
            except Exception:
                pass

    def _set_status(self, text, color="#9CA3AF"):
        self.status_text.setText(text)
        self.status_dot.setStyleSheet("color: %s; font-size: 11px;" % color)

    def _show_feed(self):
        if self._has_messages:
            return
        self._has_messages = True
        self.empty.setVisible(False)
        self.feed.setVisible(True)

    def _feed_width(self) -> int:
        w = 0
        try:
            vp = self.feed.viewport()
            if callable(vp):
                vp = vp()
            w = int(_qt_get(vp, "width", 0) or 0)
        except Exception:
            w = 0
        if w < 40:
            w = int(_qt_get(self.feed, "width", 320) or 320)
        return max(w, 240)

    def _push(self, widget, height=None):
        self._show_feed()
        item = pya.QListWidgetItem(self.feed)
        h = int(height or 56)
        sz = _qsize(self._feed_width() - 8, h)
        if sz is not None:
            try:
                item.setSizeHint(sz)
            except Exception:
                pass
        self.feed.addItem(item)
        self.feed.setItemWidget(item, widget)
        try:
            self.feed.setCurrentRow(-1)
        except Exception:
            pass
        try:
            self.feed.scrollToBottom()
        except Exception:
            pass
        self._items.append((item, widget, height or h))
        return item

    def _resize_item(self, item, widget, extra=0):
        if item is None:
            return
        text = ""
        try:
            text = str(_qt_get(widget, "text", "") or "")
        except Exception:
            pass
        width = self._feed_width() - 28
        chars = max(18, width // 8)
        lines = max(1, text.count("\n") + 1 + (len(text) // chars))
        h = 34 + lines * 20 + extra
        sz = _qsize(self._feed_width() - 8, h)
        if sz is not None:
            try:
                item.setSizeHint(sz)
            except Exception:
                pass
        try:
            widget.setMaximumWidth(self._feed_width() - 12)
        except Exception:
            pass
        try:
            self.feed.scrollToBottom()
        except Exception:
            pass

    def resizeEvent(self, event):
        pya.QWidget.resizeEvent(self, event)
        width = self._feed_width() - 8
        for item, widget, base_h in list(self._items):
            try:
                widget.setMaximumWidth(self._feed_width() - 12)
            except Exception:
                pass
            text = ""
            try:
                labels = widget.findChildren(pya.QLabel)
                if labels:
                    text = str(_qt_get(labels[-1], "text", "") or "")
            except Exception:
                pass
            chars = max(18, (self._feed_width() - 28) // 8)
            lines = max(1, text.count("\n") + 1 + (len(text) // chars))
            h = max(int(base_h or 48), 34 + lines * 20)
            sz = _qsize(width, h)
            if sz is not None:
                try:
                    item.setSizeHint(sz)
                except Exception:
                    pass

    def _bubble(self, text, kind="agent"):
        wrap = pya.QWidget(self.feed)
        try:
            wrap.setMaximumWidth(self._feed_width() - 12)
        except Exception:
            pass
        lay = pya.QVBoxLayout(wrap)
        lay.setContentsMargins(12, 4, 12, 4)
        lay.setSpacing(3)
        cap = pya.QLabel("你" if kind == "user" else "Agent", wrap)
        cap.setStyleSheet("color:#9CA3AF; font-size:11px;")
        body = pya.QLabel(text, wrap)
        body.setWordWrap(True)
        try:
            body.setTextInteractionFlags(getattr(pya.Qt, "TextSelectableByMouse", 1))
        except Exception:
            pass
        if kind == "user":
            cap.setAlignment(getattr(pya.Qt, "AlignRight", 0x0002))
            body.setStyleSheet(
                "QLabel { background:#2563EB; color:#FFFFFF; border-radius:14px; "
                "padding:8px 12px; font-size:13px; }"
            )
            lay.addWidget(cap)
            row = pya.QHBoxLayout()
            row.addStretch(1)
            row.addWidget(body, 0)
            lay.addLayout(row)
        elif kind == "tool":
            cap.setText("工具")
            body.setStyleSheet(
                "QLabel { background:#FFFFFF; border:1px solid #E5E7EB; "
                "border-left:3px solid #2563EB; "
                "border-radius:10px; padding:8px 12px; color:#111827; font-size:12px; }"
            )
            lay.addWidget(cap)
            lay.addWidget(body)
        elif kind == "error":
            cap.setText("错误")
            body.setStyleSheet(
                "QLabel { background:#FEF2F2; border:1px solid #FECACA; "
                "border-radius:12px; padding:8px 12px; color:#991B1B; font-size:12px; }"
            )
            lay.addWidget(cap)
            lay.addWidget(body)
        elif kind == "sys":
            cap.setVisible(False)
            body.setAlignment(getattr(pya.Qt, "AlignCenter", 0x0084))
            body.setStyleSheet("color:#9CA3AF; font-size:12px;")
            lay.addWidget(body)
        else:
            cap.setText("Agent")
            body.setStyleSheet(
                "QLabel { color:#111827; font-size:13px; padding:2px 0px; background:transparent; }"
            )
            lay.addWidget(cap)
            lay.addWidget(body)
        width = self._feed_width() - 28
        chars = max(18, width // 8)
        extra = 18 if kind == "user" else 22
        item = self._push(
            wrap,
            height=36 + extra + 20 * max(1, text.count("\n") + 1 + len(text) // chars),
        )
        return wrap, body, item

    def _composer_text(self) -> str:
        if hasattr(self.input, "toPlainText"):
            return str(_qt_get(self.input, "toPlainText", "") or "").strip()
        return str(_qt_get(self.input, "text", "") or "").strip()

    def _clear_composer(self):
        try:
            self.input.setPlainText("")
        except Exception:
            self.input.setText("")

    def _connect(self) -> None:
        idx = int(_qt_get(self.combo, "currentIndex", 0) or 0)
        if idx < 0 or idx >= len(self._backends):
            return
        spec = self._backends[idx]
        self._set_status("正在接通…", "#F59E0B")
        self.client.start(spec)
        self.btn_connect.setVisible(False)
        self.btn_disconnect.setVisible(True)

    def _disconnect(self) -> None:
        self.client.stop()
        self.btn_connect.setVisible(True)
        self.btn_disconnect.setVisible(False)
        self.btn_send.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.perm_box.setVisible(False)
        self._set_status("未连接", "#9CA3AF")
        self._last_agent = None
        self._bubble("已断开", "sys")

    def _send(self) -> None:
        text = self._composer_text()
        if not text:
            return
        self._clear_composer()
        self._last_agent = None
        self._last_agent_text = ""
        self._bubble(text, "user")
        if not self.client.session_id:
            self._pending_prompt = text
            self._connect()
            return
        self.btn_cancel.setVisible(True)
        self.client.send_prompt(text)

    def _cancel(self) -> None:
        self.client.cancel()
        self.perm_box.setVisible(False)
        self.btn_cancel.setVisible(False)
        self._set_status("已连接", "#22C55E")
        self._bubble("已停止这一轮", "sys")

    def _on_client_event(self, kind: str, payload) -> None:
        if kind == "status":
            text = str(payload)
            if text.startswith("已连接"):
                self._set_status("已连接", "#22C55E")
            elif "握手" in text or "正在" in text:
                self._set_status("正在接通…", "#F59E0B")
            elif text == "未连接":
                self._set_status("未连接", "#9CA3AF")
            else:
                self._set_status(text, "#6B7280")
            return
        if kind == "ready":
            self.btn_send.setEnabled(True)
            self._set_status("已连接", "#22C55E")
            pending = self._pending_prompt
            self._pending_prompt = None
            if pending:
                self.btn_cancel.setVisible(True)
                self.client.send_prompt(pending)
            elif _smoke_mode() == "chat":
                self.input.setPlainText("你好") if hasattr(self.input, "setPlainText") else self.input.setText("你好")
                self._send()
            return
        if kind == "agent_text":
            chunk = str(payload)
            if self._last_agent is None:
                _wrap, body, item = self._bubble(chunk, "agent")
                self._last_agent = body
                self._last_agent_item = item
                self._last_agent_text = chunk
            else:
                self._last_agent_text += chunk
                self._last_agent.setText(self._last_agent_text)
                self._resize_item(self._last_agent_item, self._last_agent, extra=28)
            return
        if kind == "tool":
            title = payload.get("title") or payload.get("name") or "tool"
            self._bubble(str(title), "tool")
            return
        if kind == "tool_update":
            status = payload.get("status") or ""
            if status in ("completed", "failed"):
                title = payload.get("title") or payload.get("toolCallId") or ""
                label = "已完成" if status == "completed" else "失败"
                self._bubble("%s  %s" % (label, title), "tool")
            return
        if kind == "permission":
            tool = payload.get("toolCall") or {}
            title = tool.get("title") or tool.get("toolCallId") or "klink 调用"
            raw = tool.get("rawInput")
            lines = [str(title)]
            if isinstance(raw, dict) and raw.get("method"):
                lines.append(str(raw.get("method")))
            elif raw:
                lines.append(str(raw))
            self.perm_label.setText("\n".join(lines))
            self.perm_box.setVisible(True)
            self._set_status("等待确认", "#F59E0B")
            return
        if kind == "permission_clear":
            self.perm_box.setVisible(False)
            if self.client.session_id:
                self._set_status("已连接", "#22C55E")
            return
        if kind == "stop":
            self.btn_cancel.setVisible(False)
            self._set_status("已连接", "#22C55E")
            self._last_agent = None
            return
        if kind == "error":
            self._set_status("出错", "#EF4444")
            self.btn_connect.setVisible(True)
            self.btn_disconnect.setVisible(self.client.running())
            self.btn_cancel.setVisible(False)
            self._bubble(str(payload), "error")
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


def _place_as_chat_column(mw, dock):
    """Put the chat in a full-height column, like Copilot/Cursor."""
    layers = None
    for w in _find_named_docks(mw):
        title = str(_qt_get(w, "windowTitle", "") or "")
        if title.strip() in ("Layers", "图层"):
            layers = w
            break
    if layers is None:
        return
    horizontal = getattr(pya.Qt, "Horizontal", 1)
    try:
        mw.splitDockWidget(layers, dock, horizontal)
    except Exception:
        try:
            mw.splitDockWidget(layers, dock, 1)
        except Exception:
            return
    try:
        mw.resizeDocks([dock], [380], horizontal)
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
        try:
            if str(type(w).__name__).endswith("QDockWidget") or isinstance(w, pya.QDockWidget):
                out.append(w)
        except Exception:
            pass
    return out


def start():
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
        if _smoke_mode():
            timer = pya.QTimer()
            timer.setSingleShot(True)

            def _auto_connect(*_args):
                try:
                    keep.panel.combo.setCurrentIndex(0)
                except Exception:
                    pass
                keep.panel._connect()

            timer.timeout += _auto_connect
            _HOLD["timers"].append(timer)
            timer.start(800)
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
    if _smoke_mode():
        timer = pya.QTimer()
        timer.setSingleShot(True)

        def _auto_connect(*_args):
            try:
                dock.panel.combo.setCurrentIndex(0)
            except Exception:
                pass
            dock.panel._connect()

        timer.timeout += _auto_connect
        _HOLD["timers"].append(timer)
        timer.start(800)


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
