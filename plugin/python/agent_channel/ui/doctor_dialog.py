"""Environment Doctor & Sanitized Support Bundle Dialog (KLayout Python 3.11 Qt)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

import pya

from .theme import chat_qfont, enable_radius, plain_label, qt_enum, qt_get

_DOCTOR_QSS = """
QDialog#doctorDialog {
  background: #F7F6F2;
  color: #18181B;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  font-size: 13px;
}
QPushButton#docPrimaryBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  padding: 6px 14px;
  font-size: 12px;
  font-weight: 600;
  min-height: 26px;
}
QPushButton#docPrimaryBtn:hover { background: #1D4ED8; }
QPushButton#docGhostBtn {
  background: #FFFFFF;
  color: #3F3F46;
  border: 1px solid #DDD9CE;
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 12px;
  min-height: 24px;
}
QPushButton#docGhostBtn:hover { background: #ECEAE3; }
QFrame#docBannerOk {
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  border-radius: 10px;
}
QFrame#docBannerWarn {
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  border-radius: 10px;
}
QFrame#docBannerFail {
  background: #FEF2F2;
  border: 1px solid #FECACA;
  border-radius: 10px;
}
QFrame#docItemCard {
  background: #FFFFFF;
  border: 1px solid #E5E2D9;
  border-radius: 10px;
}
"""


def _clear_layout(lay) -> None:
    if lay is None:
        return
    while lay.count() > 0:
        item = lay.takeAt(0)
        w = item.widget() if item is not None else None
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _copy_to_clipboard(text: str) -> bool:
    try:
        cb = pya.QApplication.clipboard()
        if cb is not None:
            cb.setText(str(text or ""))
            return True
    except Exception:
        pass
    return False


class DoctorDialog(pya.QDialog):
    """One-click Environment Doctor & Sanitized Support Bundle exporter."""

    def __init__(
        self,
        parent,
        client,
        *,
        edit_mode: Optional[bool] = None,
        klink_port: str = "",
        layout_path: str = "",
        backend_id: str = "deepseek",
        access_mode: str = "approve",
        on_open_api_config: Optional[Callable[[], None]] = None,
        on_status_updated: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self._edit_mode = edit_mode
        self._klink_port = str(klink_port or "")
        self._layout_path = str(layout_path or "")
        self._backend_id = str(backend_id or "deepseek")
        self._access_mode = str(access_mode or "approve")
        self._on_open_api_config = on_open_api_config
        self._on_status_updated = on_status_updated
        self._last_report: dict[str, Any] = {}

        self.setObjectName("doctorDialog")
        self.setWindowTitle("KLayout Agent 环境体检与排障诊断")
        self.resize(640, 560)
        self.setStyleSheet(_DOCTOR_QSS)
        try:
            self.setFont(chat_qfont(13))
        except Exception:
            pass
        self._build_ui()
        self._run_check()

    def _build_ui(self) -> None:
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = pya.QHBoxLayout()
        title = pya.QLabel("环境体检与一键排障", self)
        plain_label(title, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=16)
        self.notice_lbl = pya.QLabel("", self)
        plain_label(self.notice_lbl, "QLabel { color:#15803D; background:transparent; }", px=12)
        head.addWidget(title)
        head.addWidget(self.notice_lbl, 1)
        root.addLayout(head)

        self.banner = pya.QFrame(self)
        self.banner.setObjectName("docBannerWarn")
        enable_radius(self.banner)
        bl = pya.QVBoxLayout(self.banner)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(2)
        self.banner_title = pya.QLabel("正在执行 6 项环境体检…", self.banner)
        plain_label(self.banner_title, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=13)
        self.banner_sub = pya.QLabel("检查 KLayout 编辑模式、klink 端口、依赖、大模型连通性、隐私策略与当前工艺文件", self.banner)
        plain_label(self.banner_sub, "QLabel { color:#52525B; background:transparent; }", px=12)
        self.banner_sub.setWordWrap(True)
        bl.addWidget(self.banner_title)
        bl.addWidget(self.banner_sub)
        root.addWidget(self.banner)

        sc = pya.QScrollArea(self)
        sc.setWidgetResizable(True)
        no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
        try:
            sc.setFrameShape(no_frame)
            sb_off = qt_enum(pya.Qt, "ScrollBarPolicy", "ScrollBarAlwaysOff")
            if sb_off is not None:
                sc.setHorizontalScrollBarPolicy(sb_off)
        except Exception:
            pass
        inner = pya.QWidget(sc)
        inner.setObjectName("docListInner")
        inner.setStyleSheet("QWidget#docListInner { background:transparent; }")
        self._cards_lay = pya.QVBoxLayout(inner)
        self._cards_lay.setContentsMargins(0, 0, 4, 0)
        self._cards_lay.setSpacing(8)
        self._cards_lay.addStretch(1)
        sc.setWidget(inner)
        root.addWidget(sc, 1)

        foot = pya.QHBoxLayout()
        foot.setSpacing(8)
        btn_recheck = pya.QPushButton("重新体检", self)
        btn_recheck.setObjectName("docPrimaryBtn")
        btn_recheck.clicked += lambda *_a: self._run_check()
        btn_api = pya.QPushButton("添加/配置接口", self)
        btn_api.setObjectName("docGhostBtn")
        btn_api.clicked += self._handle_open_api
        btn_export = pya.QPushButton("导出脱敏排障包 (.zip)", self)
        btn_export.setObjectName("docGhostBtn")
        btn_export.setToolTip("自动剔除 API Key、对话原文与版图坐标，放心发给维护团队定位问题")
        btn_export.clicked += self._export_bundle
        btn_close = pya.QPushButton("关闭", self)
        btn_close.setObjectName("docGhostBtn")
        btn_close.clicked += lambda *_a: self.close()

        foot.addWidget(btn_recheck)
        foot.addWidget(btn_api)
        foot.addWidget(btn_export)
        foot.addStretch(1)
        foot.addWidget(btn_close)
        root.addLayout(foot)

    def _set_notice(self, text: str, ok: bool = True) -> None:
        self.notice_lbl.setText("  " + text if text else "")
        color = "#15803D" if ok else "#B91C1C"
        plain_label(self.notice_lbl, "QLabel { color:%s; background:transparent; }" % color, px=12)

    def _handle_open_api(self, *_args) -> None:
        if callable(self._on_open_api_config):
            self._on_open_api_config()

    def _call_doctor_backend(self, action: str, params: dict[str, Any], on_done: Callable[[dict[str, Any]], None]) -> None:
        def _on_rpc(msg: dict) -> None:
            res = msg.get("result") if isinstance(msg, dict) and isinstance(msg.get("result"), dict) else {"ok": False}
            on_done(res)

        if self.client is not None and self.client.diagnostics_call(action, params, _on_rpc):
            return

        # Offline direct fallback (works even if ACP subprocess failed to start!)
        try:
            from agent_core.diagnostics import export_support_bundle, run_environment_doctor
            from agent_core.memory.store import MemoryStore
            from agent_core.session_store import SessionStore
            from klink_bridge import call_klink, set_klink_port

            if self._klink_port:
                try:
                    set_klink_port(self._klink_port)
                except Exception:
                    pass
            sstore = SessionStore(self._layout_path or "")
            mstore = MemoryStore(sstore.root)
            if action == "doctor":
                provider_kind = "ollama" if self._backend_id in ("ollama", "qwen") else "openai_compat"
                profile = self._backend_id.split(":", 1)[1] if self._backend_id.startswith("custom:") else self._backend_id
                rep = run_environment_doctor(
                    edit_mode=self._edit_mode,
                    klink_port=self._klink_port,
                    klink_call=call_klink,
                    layout_path=self._layout_path,
                    provider_kind=provider_kind,
                    profile=profile,
                    access_mode=self._access_mode,
                    memory_store=mstore,
                    probe_network=bool(params.get("probeNetwork", True)),
                )
                on_done(rep)
            elif action == "export_bundle":
                res = export_support_bundle(
                    Path(str(params.get("path") or "")),
                    doctor_report=self._last_report,
                    recent_errors=[],
                    memory_store=mstore,
                    access_mode=self._access_mode,
                    extra_meta={"offline_fallback": True},
                )
                on_done(res)
            else:
                on_done({"ok": False, "error": "unsupported diagnostics action"})
        except Exception as exc:
            on_done({"ok": False, "error": str(exc)})

    def _run_check(self) -> None:
        self._set_notice("体检中…")
        req = {
            "editMode": self._edit_mode,
            "klinkPort": self._klink_port,
            "layoutPath": self._layout_path,
            "probeNetwork": True,
        }
        self._call_doctor_backend("doctor", req, self._render_report)

    def _render_report(self, rep: dict[str, Any]) -> None:
        if not rep.get("ok"):
            self._set_notice("体检失败：%s" % rep.get("error", ""), ok=False)
            return
        self._last_report = rep
        overall = str(rep.get("overall") or "warn")
        if callable(self._on_status_updated):
            try:
                self._on_status_updated(overall)
            except Exception:
                pass
        b_name = {"ok": "docBannerOk", "warn": "docBannerWarn", "fail": "docBannerFail"}.get(overall, "docBannerWarn")
        self.banner.setObjectName(b_name)
        try:
            self.banner.style().unpolish(self.banner)
            self.banner.style().polish(self.banner)
        except Exception:
            pass
        self.banner_title.setText(str(rep.get("summary") or "体检完成"))
        self.banner_sub.setText(
            "Agent 版本 v%s · 检测时间 %s" % (str(rep.get("version") or "0.5.1"), str(rep.get("checked_at") or ""))
        )
        self._set_notice("体检已完成", ok=(overall != "fail"))

        _clear_layout(self._cards_lay)
        badge_map = {
            "ok": ("✓ 正常", "#15803D"),
            "warn": ("! 提醒", "#B45309"),
            "fail": ("✕ 异常", "#B91C1C"),
        }
        for chk in rep.get("checks") or []:
            if not isinstance(chk, dict):
                continue
            card = pya.QFrame(self)
            card.setObjectName("docItemCard")
            enable_radius(card)
            vl = pya.QVBoxLayout(card)
            vl.setContentsMargins(12, 9, 12, 9)
            vl.setSpacing(4)

            st = str(chk.get("status") or "warn")
            st_lbl, st_col = badge_map.get(st, ("! 提醒", "#B45309"))

            h = pya.QHBoxLayout()
            t = pya.QLabel(str(chk.get("title") or ""), card)
            plain_label(t, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=13)
            b = pya.QLabel(st_lbl, card)
            plain_label(b, "QLabel { color:%s; font-weight:600; background:transparent; }" % st_col, px=12)
            h.addWidget(t, 1)
            h.addWidget(b, 0)
            vl.addLayout(h)

            s = pya.QLabel(str(chk.get("summary") or ""), card)
            plain_label(s, "QLabel { color:#27272A; background:transparent; }", px=12)
            s.setWordWrap(True)
            vl.addWidget(s)

            detail = str(chk.get("detail") or "").strip()
            hint = str(chk.get("fix_hint") or "").strip()
            if detail or hint:
                sub_text = detail + (("\n建议：" + hint) if hint else "")
                d = pya.QLabel(sub_text, card)
                plain_label(d, "QLabel { color:#71717A; background:transparent; }", px=11)
                d.setWordWrap(True)
                vl.addWidget(d)

            fix_cmd = str(chk.get("fix_cmd") or "").strip()
            if fix_cmd:
                frow = pya.QHBoxLayout()
                cmd_lbl = pya.QLabel(fix_cmd, card)
                plain_label(
                    cmd_lbl,
                    "QLabel { color:#1E3A8A; background:#EFF6FF; border:1px solid #BFDBFE; border-radius:6px; padding:3px 7px; }",
                    px=11,
                )
                cmd_lbl.setWordWrap(True)
                btn_copy = pya.QPushButton("复制命令", card)
                btn_copy.setObjectName("docGhostBtn")
                btn_copy.clicked += lambda *_a, c=fix_cmd: self._copy_cmd(c)
                frow.addWidget(cmd_lbl, 1)
                frow.addWidget(btn_copy, 0)
                vl.addLayout(frow)

            self._cards_lay.addWidget(card)
        self._cards_lay.addStretch(1)

    def _copy_cmd(self, cmd: str) -> None:
        if _copy_to_clipboard(cmd):
            self._set_notice("修复命令已复制到剪贴板")
        else:
            self._set_notice("复制失败，请手动选中命令", ok=False)

    def _export_bundle(self, *_args) -> None:
        default_name = str(Path.home() / "klayout_agent_support_bundle.zip")
        try:
            res = pya.QFileDialog.getSaveFileName(self, "导出脱敏故障排障包 (.zip)", default_name, "Zip 归档 (*.zip)")
            path = res[0] if isinstance(res, tuple) else str(res or "")
        except Exception:
            return
        if not path:
            return
        if not str(path).lower().endswith(".zip"):
            path = str(path) + ".zip"
        self._call_doctor_backend(
            "export_bundle",
            {"path": path, "editMode": self._edit_mode, "klinkPort": self._klink_port, "layoutPath": self._layout_path},
            lambda r: self._set_notice(
                "已导出脱敏排障包（%d 个文件，零密钥零顶点）" % int(r.get("files", 0))
                if r.get("ok")
                else ("导出失败：%s" % r.get("error", "")),
                ok=bool(r.get("ok")),
            ),
        )


def open_doctor_dialog(
    parent,
    client,
    *,
    edit_mode: Optional[bool] = None,
    klink_port: str = "",
    layout_path: str = "",
    backend_id: str = "deepseek",
    access_mode: str = "approve",
    on_open_api_config: Optional[Callable[[], None]] = None,
    on_status_updated: Optional[Callable[[str], None]] = None,
) -> None:
    dlg = DoctorDialog(
        parent,
        client,
        edit_mode=edit_mode,
        klink_port=klink_port,
        layout_path=layout_path,
        backend_id=backend_id,
        access_mode=access_mode,
        on_open_api_config=on_open_api_config,
        on_status_updated=on_status_updated,
    )
    try:
        dlg.exec_()
    except Exception:
        try:
            dlg.exec()
        except Exception:
            dlg.show()
