"""Composer input widget, clipboard image/file paste, attachment row, and clean pickers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import pya

from .theme import chat_qfont, enable_radius, qt_enum, qt_get


def _to_int_flag(val, fallback: int = 0) -> int:
    if val is None:
        return fallback
    to_i = getattr(val, "to_i", None)
    if callable(to_i):
        try:
            return int(to_i())
        except Exception:
            pass
    try:
        return int(val)
    except Exception:
        return fallback


class ComposerInput(pya.QPlainTextEdit):
    """Multi-line input: Enter sends, Shift+Enter adds newline, Ctrl+V pastes images/files.

    Uses a dedicated muted QLabel overlay for placeholder text so:
    1) Color stays soft gray (#9CA3AF) on both Qt5 and Qt6 (never turns black via QSS).
    2) Clicking / focusing the input immediately hides the placeholder; blurring restores it if empty.
    """

    PLACEHOLDER_TEXT = "描述你要画的结构、修改或版图问题（Enter 发送，Shift+Enter 换行）"

    def __init__(self, on_send: Callable, parent=None, on_paste: Optional[Callable] = None) -> None:
        super().__init__(parent)
        self._on_send = on_send
        self._on_paste = on_paste
        self._focused = False
        self.setObjectName("composerInput")
        try:
            self.setFont(chat_qfont(14))
        except Exception:
            pass
        try:
            # Keep Qt's native placeholder empty so it never conflicts with our focus-aware overlay.
            self.setPlaceholderText("")
        except Exception:
            pass
        try:
            self.setMinimumHeight(56)
            self.setMaximumHeight(130)
            self.setAcceptDrops(True)
        except Exception:
            pass

        self._placeholder = pya.QLabel(self.PLACEHOLDER_TEXT, self)
        self._placeholder.setObjectName("composerPlaceholder")
        try:
            self._placeholder.setFont(chat_qfont(14))
            self._placeholder.setWordWrap(True)
            self._placeholder.setStyleSheet(
                "QLabel#composerPlaceholder { color:#9CA3AF; background:transparent; border:none; padding:0; }"
            )
            trans = qt_enum(pya.Qt, "WidgetAttribute", "WA_TransparentForMouseEvents")
            if trans is not None:
                self._placeholder.setAttribute(trans, True)
            align = qt_enum(pya.Qt, "AlignmentFlag", "AlignLeft", 0x0001) | qt_enum(
                pya.Qt, "AlignmentFlag", "AlignTop", 0x0020
            )
            self._placeholder.setAlignment(align)
        except Exception:
            pass
        try:
            self.textChanged += self._refresh_placeholder
        except Exception:
            pass
        self._layout_placeholder()
        self._refresh_placeholder()

    def _layout_placeholder(self) -> None:
        try:
            w = max(80, int(qt_get(self, "width", 260) or 260) - 22)
            h = max(28, int(qt_get(self, "height", 56) or 56) - 16)
            self._placeholder.setGeometry(12, 10, w, h)
        except Exception:
            pass

    def _refresh_placeholder(self, *_args) -> None:
        try:
            text = str(qt_get(self, "toPlainText", "") or "")
            self._placeholder.setVisible((not self._focused) and (len(text) == 0))
        except Exception:
            pass

    def setPlainText(self, text: str) -> None:
        super().setPlainText(text)
        self._refresh_placeholder()

    def focusInEvent(self, event):
        self._focused = True
        self._refresh_placeholder()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._focused = False
        self._refresh_placeholder()
        super().focusOutEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_placeholder()

    def keyPressEvent(self, event):
        try:
            key = _to_int_flag(qt_get(event, "key", 0), 0)
            # In KLayout pya, event.modifiers is a property (Qt_QFlags_KeyboardModifier), not a method!
            mods = _to_int_flag(qt_get(event, "modifiers", 0), 0)
            shift = _to_int_flag(qt_enum(pya.Qt, "KeyboardModifier", "ShiftModifier", 0x02000000), 0x02000000)
            ctrl = _to_int_flag(qt_enum(pya.Qt, "KeyboardModifier", "ControlModifier", 0x04000000), 0x04000000)
            ret = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_Return", 0x01000004), 0x01000004)
            ent = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_Enter", 0x01000005), 0x01000005)
            key_v = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_V", 0x56), 0x56)
            if (mods & ctrl) and key == key_v and self._on_paste is not None:
                if self._on_paste():
                    event.accept()
                    return
            if key in (ret, ent, 0x01000004, 0x01000005) and not (mods & shift):
                event.accept()
                self._on_send()
                return
        except Exception:
            pass
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        if self._on_paste is not None:
            try:
                if self._on_paste(source):
                    return
            except Exception:
                pass
        super().insertFromMimeData(source)

    def dropEvent(self, event):
        if self._on_paste is not None:
            try:
                md = qt_get(event, "mimeData", None)
                if md is not None and self._on_paste(md):
                    event.acceptProposedAction()
                    return
            except Exception:
                pass
        super().dropEvent(event)


def save_clipboard_image(md=None) -> str:
    img = None
    try:
        if md is not None and callable(getattr(md, "hasImage", None)) and md.hasImage():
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
        w = int(qt_get(img, "width", 0) or 0)
        h = int(qt_get(img, "height", 0) or 0)
        if w < 2 or h < 2:
            return ""
        if max(w, h) > 1600:
            keep = qt_enum(pya.Qt, "AspectRatioMode", "KeepAspectRatio", 1)
            smooth = qt_enum(pya.Qt, "TransformationMode", "SmoothTransformation", 1)
            if callable(getattr(img, "scaled", None)):
                img = img.scaled(1600, 1600, keep, smooth)
    except Exception:
        pass
    folder = Path.home() / "KLayout" / "agent_channel" / "paste"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    path = folder / ("paste-%s.png" % datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    try:
        if img.save(str(path), "PNG") is False:
            return ""
    except Exception:
        return ""
    return str(path) if path.is_file() else ""


def extract_mime_paths(md) -> list[str]:
    paths: list[str] = []
    if md is None:
        try:
            clip = pya.QApplication.instance().clipboard()
            getter = getattr(clip, "mimeData", None)
            md = getter() if callable(getter) else getter
        except Exception:
            md = None
    if md is None:
        return paths
    try:
        has_urls_fn = getattr(md, "hasUrls", None)
        has_urls = bool(has_urls_fn() if callable(has_urls_fn) else has_urls_fn)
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
            try:
                to_local = getattr(url, "toLocalFile", None)
                local = str(to_local() if callable(to_local) else (to_local or ""))
            except Exception:
                local = str(url or "")
            local = local.replace("file:///", "").replace("file://", "")
            if local:
                paths.append(local)
    return paths


def show_add_custom_api_dialog(parent, on_saved: Callable[[str], None], on_error: Callable[[str], None]) -> None:
    dlg = pya.QDialog(parent)
    dlg.setWindowTitle("添加自定义 OpenAI 兼容接口")
    try:
        dlg.resize(360, 260)
    except Exception:
        pass
    lay = pya.QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 12)
    lay.setSpacing(8)
    hint = pya.QLabel("支持任意 OpenAI Chat Completions 接口，密钥仅保存在本机 config.json。", dlg)
    hint.setWordWrap(True)
    hint.setObjectName("pickerHeading")
    lay.addWidget(hint)

    fields = []
    for title, is_pwd in (("显示名", False), ("接口地址 (Base URL)", False), ("模型名", False), ("API 密钥", True)):
        lay.addWidget(pya.QLabel(title, dlg))
        edit = pya.QLineEdit(dlg)
        if is_pwd:
            mode = qt_enum(pya.QLineEdit, "EchoMode", "Password")
            if mode is not None:
                try:
                    edit.setEchoMode(mode)
                except Exception:
                    pass
        lay.addWidget(edit)
        fields.append(edit)

    think = pya.QCheckBox("启用思考强度（DeepSeek 等思考模型）", dlg)
    lay.addWidget(think)

    row = pya.QHBoxLayout()
    row.addStretch(1)
    cancel = pya.QPushButton("取消", dlg)
    ok = pya.QPushButton("保存并切换", dlg)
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
        name = str(qt_get(fields[0], "text", "") or "").strip()
        url = str(qt_get(fields[1], "text", "") or "").strip()
        model = str(qt_get(fields[2], "text", "") or "").strip()
        key = str(qt_get(fields[3], "text", "") or "").strip()
        if not name or not url or not model:
            return
        try:
            from access_policy import save_custom_api

            checked = bool(qt_get(think, "isChecked", False))
            ident = save_custom_api(
                {
                    "short": name,
                    "base_url": url,
                    "model": model,
                    "api_key": key,
                    "thinking": checked or ("deepseek" in url.lower()),
                }
            )
            on_saved(ident)
            try:
                dlg.accept()
            except Exception:
                dlg.hide()
        except Exception as exc:
            on_error("无法保存接口：%s" % exc)

    cancel.clicked += _close
    ok.clicked += _save
    try:
        dlg.exec_()
    except Exception:
        try:
            dlg.exec()
        except Exception:
            dlg.show()
