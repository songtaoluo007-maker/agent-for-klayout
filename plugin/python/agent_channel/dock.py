"""Right-side Agent Channel dock. ACP client UI, not a model."""

from __future__ import annotations

import os
from pathlib import Path

import pya

from .acp_client import AcpClient
from .backends import list_backends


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

_HOLD = {"dock": None, "timers": []}


def _right_area():
    qt = pya.Qt
    if hasattr(qt, "RightDockWidgetArea"):
        return qt.RightDockWidgetArea
    dwa = getattr(qt, "DockWidgetArea", None)
    if dwa is not None and hasattr(dwa, "RightDockWidgetArea"):
        return dwa.RightDockWidgetArea
    return 2


class AgentChannelWidget(pya.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.client = AcpClient()
        self.client.on_event = self._on_client_event
        self._backends = list_backends()
        self._build()

    def _build(self):
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        title = pya.QLabel("Agent Channel", self)
        title.setStyleSheet("font-weight: 700;")
        root.addWidget(title)

        row = pya.QHBoxLayout()
        self.combo = pya.QComboBox(self)
        for spec in self._backends:
            try:
                self.combo.addItem(spec["title"])
            except Exception:
                self.combo.addItem(str(spec["title"]))
        row.addWidget(self.combo, 1)
        self.btn_connect = pya.QPushButton("连接", self)
        self.btn_disconnect = pya.QPushButton("断开", self)
        self.btn_disconnect.setEnabled(False)
        row.addWidget(self.btn_connect)
        row.addWidget(self.btn_disconnect)
        root.addLayout(row)

        self.status = pya.QLabel("未连接 · 插件只代理对话，模型在子进程里", self)
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.log = pya.QTextEdit(self)
        self.log.setReadOnly(True)
        try:
            self.log.setPlaceholderText("对话记录")
        except Exception:
            pass
        root.addWidget(self.log, 1)

        self.perm_box = pya.QGroupBox("待授权的 klink 调用", self)
        perm_l = pya.QVBoxLayout(self.perm_box)
        self.perm_label = pya.QLabel("无", self.perm_box)
        self.perm_label.setWordWrap(True)
        perm_l.addWidget(self.perm_label)
        perm_btns = pya.QHBoxLayout()
        self.btn_allow = pya.QPushButton("允许这次", self.perm_box)
        self.btn_deny = pya.QPushButton("拒绝", self.perm_box)
        perm_btns.addWidget(self.btn_allow)
        perm_btns.addWidget(self.btn_deny)
        perm_l.addLayout(perm_btns)
        self.perm_box.setVisible(False)
        root.addWidget(self.perm_box)

        composer = pya.QHBoxLayout()
        self.input = pya.QLineEdit(self)
        try:
            self.input.setPlaceholderText("用中文说，例如：查询当前版图")
        except Exception:
            pass
        self.btn_send = pya.QPushButton("发送", self)
        self.btn_cancel = pya.QPushButton("取消", self)
        self.btn_send.setEnabled(False)
        composer.addWidget(self.input, 1)
        composer.addWidget(self.btn_send)
        composer.addWidget(self.btn_cancel)
        root.addLayout(composer)

        hint = pya.QLabel("版图仍由 klink 执行。这里只显示提议，人点允许才动。", self)
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.btn_connect.clicked += self._connect
        self.btn_disconnect.clicked += self._disconnect
        self.btn_send.clicked += self._send
        self.btn_cancel.clicked += self._cancel
        self.btn_allow.clicked += lambda: self.client.answer_permission("allow-once")
        self.btn_deny.clicked += lambda: self.client.answer_permission("reject-once")
        self.input.returnPressed += self._send

    def _append(self, html: str) -> None:
        self.log.append(html)
        try:
            bar = self.log.verticalScrollBar
            if callable(bar):
                bar = bar()
            bar.setValue(_qt_get(bar, "maximum", 0) or 0)
        except Exception:
            pass

    def _connect(self) -> None:
        idx = int(_qt_get(self.combo, "currentIndex", 0) or 0)
        if idx < 0 or idx >= len(self._backends):
            return
        spec = self._backends[idx]
        self._append("<i>启动 %s …</i>" % spec["title"])
        self.client.start(spec)
        self.btn_disconnect.setEnabled(True)
        self.btn_connect.setEnabled(False)

    def _disconnect(self) -> None:
        self.client.stop()
        self.btn_connect.setEnabled(True)
        self.btn_disconnect.setEnabled(False)
        self.btn_send.setEnabled(False)
        self.perm_box.setVisible(False)
        self.status.setText("未连接")
        self._append("<i>已断开</i>")

    def _send(self) -> None:
        text = str(_qt_get(self.input, "text", "") or "").strip()
        if not text:
            return
        self._append("<b>你</b>  %s" % _escape(text))
        self.input.setText("")
        self.client.send_prompt(text)

    def _cancel(self) -> None:
        self.client.cancel()
        self.perm_box.setVisible(False)
        self._append("<i>已取消本轮</i>")

    def _on_client_event(self, kind: str, payload) -> None:
        if kind == "status":
            self.status.setText(str(payload))
            return
        if kind == "ready":
            self.btn_send.setEnabled(True)
            self._append("<i>会话就绪。可以在下面输入。</i>")
            if _smoke_mode() == "chat":
                self.input.setText("你好")
                self._send()
            return
        if kind == "agent_text":
            self._append("<b>Agent</b>  %s" % _escape(str(payload)))
            return
        if kind == "tool":
            title = payload.get("title") or payload.get("name") or "tool"
            self._append("<span style='color:#1d4ed8'>工具提议</span>  %s" % _escape(str(title)))
            return
        if kind == "tool_update":
            status = payload.get("status") or ""
            title = payload.get("title") or payload.get("toolCallId") or ""
            self._append("<span style='color:#64748b'>工具 %s</span>  %s" % (_escape(status), _escape(str(title))))
            return
        if kind == "permission":
            tool = payload.get("toolCall") or {}
            title = tool.get("title") or tool.get("toolCallId") or "klink 调用"
            raw = tool.get("rawInput")
            extra = ""
            if raw:
                extra = "<br/>" + _escape(str(raw))
            self.perm_label.setText("%s%s" % (title, extra))
            self.perm_box.setVisible(True)
            self._append("<span style='color:#b45309'>等待授权</span>  %s" % _escape(str(title)))
            return
        if kind == "permission_clear":
            self.perm_box.setVisible(False)
            return
        if kind == "stop":
            self.status.setText("已连接 · 上一轮结束（%s）" % payload)
            return
        if kind == "error":
            self.status.setText("出错")
            self.btn_connect.setEnabled(True)
            self.btn_disconnect.setEnabled(self.client.running())
            self._append("<span style='color:#b91c1c'>错误</span>  %s" % _escape(str(payload)))
            return
        if kind == "stderr":
            text = str(payload)
            if len(text) > 400:
                text = text[-400:]
            self._append("<span style='color:#94a3b8'>%s</span>" % _escape(text))


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )


class AgentDock(pya.QDockWidget):
    def __init__(self, parent=None):
        super().__init__("Agent Channel", parent)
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
            self.setMinimumWidth(280)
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
        if name == "agent_for_klayout_channel" or title == "Agent Channel":
            found.append(dock)
    return found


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

    for old in _find_channel_docks(mw):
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
            old.setParent(None)
            old.deleteLater()
        except Exception:
            pass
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
    dock.show()
    _HOLD["dock"] = dock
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
    action.title = "Agent Channel"
    action.icon_text = "Agent"
    action.tool_tip = "Show or hide the Agent Channel dock"

    def _toggle(*_args):
        visible = True
        try:
            visible = bool(dock.isVisible())
        except Exception:
            pass
        dock.setVisible(not visible)

    action.on_triggered = _toggle
    menu.insert_item("@toolbar.end", item_id, action)
