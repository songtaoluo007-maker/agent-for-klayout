"""Composer input widget, clipboard image/file paste, attachment row, and clean pickers."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import time
from typing import Callable, Optional
import urllib.error
import urllib.request

import pya

from .theme import chat_qfont, enable_radius, plain_label, qt_enum, qt_get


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

    PLACEHOLDER_TEXT = "描述你要画的结构、修改或输入 / 快捷命令（Enter 发送，↑/↓ 历史）"

    def __init__(
        self,
        on_send: Callable,
        parent=None,
        on_paste: Optional[Callable] = None,
        on_escape: Optional[Callable] = None,
    ) -> None:
        super().__init__(parent)
        self._on_send = on_send
        self._on_paste = on_paste
        self._on_escape = on_escape
        self._focused = False
        self._history: list[str] = []
        self._hist_idx: int = -1
        self._hist_draft: str = ""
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

    def record_history(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        if not self._history or self._history[-1] != clean:
            self._history.append(clean)
            if len(self._history) > 60:
                self._history = self._history[-60:]
        self._hist_idx = -1
        self._hist_draft = ""

    def _move_cursor_end(self) -> None:
        try:
            cur = self.textCursor()
            end_op = qt_enum(pya.QTextCursor, "MoveOperation", "End", 11)
            cur.movePosition(end_op)
            self.setTextCursor(cur)
        except Exception:
            pass

    def _browse_history(self, direction: int) -> bool:
        if not self._history:
            return False
        cur_txt = str(qt_get(self, "toPlainText", "") or "")
        # Only hijack Up/Down when input is single-line or already browsing history
        if self._hist_idx == -1 and "\n" in cur_txt:
            return False
        if direction < 0:  # Up -> older
            if self._hist_idx == -1:
                self._hist_draft = cur_txt
                self._hist_idx = len(self._history) - 1
            elif self._hist_idx > 0:
                self._hist_idx -= 1
            else:
                return True
            self.setPlainText(self._history[self._hist_idx])
            self._move_cursor_end()
            return True
        # Down -> newer / restore draft
        if self._hist_idx == -1:
            return False
        if self._hist_idx < len(self._history) - 1:
            self._hist_idx += 1
            self.setPlainText(self._history[self._hist_idx])
        else:
            self._hist_idx = -1
            self.setPlainText(self._hist_draft)
        self._move_cursor_end()
        return True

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
            key_up = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_Up", 0x01000013), 0x01000013)
            key_dn = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_Down", 0x01000015), 0x01000015)
            key_esc = _to_int_flag(qt_enum(pya.Qt, "Key", "Key_Escape", 0x01000000), 0x01000000)
            if key == key_esc and self._on_escape is not None:
                if self._on_escape():
                    event.accept()
                    return
            if not (mods & (shift | ctrl)) and key == key_up:
                if self._browse_history(-1):
                    event.accept()
                    return
            if not (mods & (shift | ctrl)) and key == key_dn:
                if self._browse_history(1):
                    event.accept()
                    return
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
    base_home = os.environ.get("AGENT_CHANNEL_HOME")
    folder = (Path(base_home) if base_home else (Path.home() / "KLayout" / "agent_channel")) / "paste"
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


def _probe_custom_api(base_url: str, api_key: str, *, access_mode: str = "approve") -> tuple[bool, str]:
    """Quick connectivity test for the Add/Edit Custom API dialog (respecting secure mode)."""
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        return False, "请先填写接口地址 (Base URL)"
    low = url.lower()
    is_loopback = any(
        low.startswith(p)
        for p in ("http://127.0.0.1", "http://localhost", "http://[::1]", "https://127.0.0.1", "https://localhost")
    )
    if access_mode == "secure" and not is_loopback:
        return True, "安全模式已跳过外网探测（可先保存，切换审批/本地模式后再测）"
    probe_url = url + ("/models" if url.endswith("/v1") or "deepseek" in low else "/v1/models")
    headers = {"Authorization": "Bearer " + api_key.strip()} if api_key.strip() else {}
    t0 = time.monotonic()
    req = urllib.request.Request(probe_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            ms = int(round((time.monotonic() - t0) * 1000))
            return True, "✓ 连通正常（HTTP %d · %d ms）" % (int(getattr(resp, "status", 200) or 200), ms)
    except urllib.error.HTTPError as exc:
        ms = int(round((time.monotonic() - t0) * 1000))
        code = int(exc.code or 0)
        if code in (401, 403):
            return False, "✕ 鉴权失败（HTTP %d，请核对 API 密钥）" % code
        if code in (404, 405):
            return True, "✓ 端点可达（HTTP %d · %d ms；接口未开放 /models 列表属正常）" % (code, ms)
        return False, "✕ 接口返回 HTTP %d（%d ms）" % (code, ms)
    except Exception as exc:
        return False, "✕ 无法连接：%s" % str(exc)[:120]


def show_add_custom_api_dialog(
    parent,
    on_saved: Callable[[str], None],
    on_error: Callable[[str], None],
    *,
    existing: Optional[dict] = None,
    access_mode: str = "approve",
) -> None:
    is_edit = isinstance(existing, dict) and bool(existing.get("id"))
    dlg = pya.QDialog(parent)
    dlg.setWindowTitle("编辑自定义 OpenAI 兼容接口" if is_edit else "添加自定义 OpenAI 兼容接口")
    try:
        dlg.resize(410, 320)
    except Exception:
        pass
    lay = pya.QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 12)
    lay.setSpacing(7)
    hint = pya.QLabel(
        "支持 DeepSeek / 通义千问 / OpenAI / 本地 vLLM / 企业网关等 OpenAI Chat Completions 接口；密钥仅存于本机 config.json。",
        dlg,
    )
    hint.setWordWrap(True)
    hint.setObjectName("pickerHeading")
    lay.addWidget(hint)

    specs = (
        ("显示名", False, "如：公司千问 / DeepSeek 官方 / 本地 vLLM", str((existing or {}).get("short") or "")),
        ("接口地址 (Base URL)", False, "如：https://api.deepseek.com 或 http://127.0.0.1:8000/v1", str((existing or {}).get("base_url") or "")),
        ("模型名", False, "如：deepseek-chat / qwen-max / qwen2.5-vl", str((existing or {}).get("model") or "")),
        (
            "API 密钥（编辑留空则保留原密钥；本地无密钥服务可留空）" if is_edit else "API 密钥（本地/内网无密钥服务可留空）",
            True,
            "保留原密钥请留空" if is_edit else "sk-...",
            "",
        ),
    )
    fields = []
    for title, is_pwd, ph, init_val in specs:
        lay.addWidget(pya.QLabel(title, dlg))
        edit = pya.QLineEdit(dlg)
        try:
            edit.setPlaceholderText(ph)
        except Exception:
            pass
        if init_val:
            edit.setText(init_val)
        if is_pwd:
            mode = qt_enum(pya.QLineEdit, "EchoMode", "Password")
            if mode is not None:
                try:
                    edit.setEchoMode(mode)
                except Exception:
                    pass
        lay.addWidget(edit)
        fields.append(edit)

    think = pya.QCheckBox("启用思考强度（DeepSeek / 思考模型）", dlg)
    if is_edit:
        try:
            think.setChecked(bool((existing or {}).get("thinking")))
        except Exception:
            pass
    lay.addWidget(think)

    test_lbl = pya.QLabel("", dlg)
    plain_label(test_lbl, "QLabel { color:#71717A; background:transparent; }", px=12)
    test_lbl.setWordWrap(True)
    test_lbl.setVisible(False)
    lay.addWidget(test_lbl)

    row = pya.QHBoxLayout()
    btn_test = pya.QPushButton("测试连通", dlg)
    btn_test.setObjectName("ghostBtn")
    row.addWidget(btn_test)
    row.addStretch(1)
    cancel = pya.QPushButton("取消", dlg)
    cancel.setObjectName("ghostBtn")
    ok = pya.QPushButton("保存修改" if is_edit else "保存并切换", dlg)
    ok.setObjectName("sendBtn")
    row.addWidget(cancel)
    row.addWidget(ok)
    lay.addLayout(row)

    def _close(*_a):
        try:
            dlg.reject()
        except Exception:
            dlg.hide()

    def _test(*_a):
        url = str(qt_get(fields[1], "text", "") or "").strip()
        key = str(qt_get(fields[3], "text", "") or "").strip()
        if not key and is_edit:
            key = str((existing or {}).get("api_key") or "").strip()
        test_lbl.setVisible(True)
        test_lbl.setText("正在探测接口连通性…")
        plain_label(test_lbl, "QLabel { color:#52525B; background:transparent; }", px=12)
        try:
            pya.QApplication.processEvents()
        except Exception:
            pass
        ok_p, msg = _probe_custom_api(url, key, access_mode=access_mode)
        test_lbl.setText(msg)
        plain_label(test_lbl, "QLabel { color:%s; background:transparent; }" % ("#15803D" if ok_p else "#B91C1C"), px=12)

    def _save(*_a):
        name = str(qt_get(fields[0], "text", "") or "").strip()
        url = str(qt_get(fields[1], "text", "") or "").strip()
        model = str(qt_get(fields[2], "text", "") or "").strip()
        key = str(qt_get(fields[3], "text", "") or "").strip()
        if not name or not url or not model:
            test_lbl.setVisible(True)
            test_lbl.setText("请完整填写显示名、接口地址和模型名")
            plain_label(test_lbl, "QLabel { color:#B91C1C; background:transparent; }", px=12)
            return
        try:
            from access_policy import save_custom_api

            checked = bool(qt_get(think, "isChecked", False))
            payload = {
                "short": name,
                "base_url": url,
                "model": model,
                "api_key": key,
                "thinking": checked if is_edit else (checked or ("deepseek" in url.lower())),
            }
            if is_edit:
                payload["id"] = str(existing["id"])
            ident = save_custom_api(payload)
            on_saved(ident)
            try:
                dlg.accept()
            except Exception:
                dlg.hide()
        except Exception as exc:
            on_error("无法保存接口：%s" % exc)

    btn_test.clicked += _test
    cancel.clicked += _close
    ok.clicked += _save
    try:
        dlg.exec_()
    except Exception:
        try:
            dlg.exec()
        except Exception:
            dlg.show()
