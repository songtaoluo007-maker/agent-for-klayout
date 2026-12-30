"""KLayout Vertical Agent Dock v3 — clean modular streaming orchestrator."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any, Optional

import pya

from host_compat import log_host_version

from .acp_client import AcpClient
from .backends import (
    backend_supports_thinking,
    default_backend_index,
    format_clock,
    format_elapsed,
    format_token_count,
    list_backends,
    model_display_name,
)
from .ui.composer import (
    ComposerInput,
    extract_mime_paths,
    save_clipboard_image,
    show_add_custom_api_dialog,
)
from .ui.doctor_dialog import open_doctor_dialog
from .ui.memory_drawer import open_memory_drawer
from .ui.theme import ROOT_QSS, chat_qfont, enable_radius, qt_enum, qt_get, set_responsive_width
from .ui.timeline import (
    AskUserCard,
    MemoryProposalBar,
    PreviewPermissionCard,
    build_timeline_row,
    update_timeline_row,
)

_HOLD: dict[str, Any] = {"dock": None, "timers": []}

STARTER_PROMPTS = [
    ("摸底版图与工艺", "请先摸底当前打开版图的图层、DBU、单元层次与配套工艺文件（.lyp/.lyt/.drc），总结关键设计约束与空闲区。"),
    ("流片前全面体检", "请调用 tapeout_audit 对当前版图做一次流片前全面体检（标记层泄露、动态 PCell、空单元、制造网格与逐层密度），给出计分板与改进建议。"),
    ("一键 DRC 体检", "请对当前版图运行一次 DRC 检查，把违例按空间聚簇标出并给出修复建议。"),
    ("就地分析选区", "请查看我当前在画布上框选的对象，给出图层、类型和尺寸摘要，方便我后续就地修改或提取端口。"),
]

SLASH_COMMANDS: list[tuple[str, str, str, str]] = [
    ("/inspect", "摸底版图、工艺文件与空闲区", "prompt", "请先摸底当前打开版图的图层、DBU、单元层次与配套工艺文件（.lyp/.lyt/.drc），总结关键设计约束与空闲区。"),
    ("/audit", "流片前 6 项全面体检 (tapeout_audit)", "prompt", "请调用 tapeout_audit 对当前版图做一次流片前全面体检（标记层泄露、动态 PCell、空单元、制造网格与逐层密度），给出清晰计分板与改进建议。"),
    ("/drc", "一键 DRC 体检与聚簇修复", "prompt", "请对当前版图运行一次 DRC 检查，把违例按空间聚簇标出并给出有界修复建议。"),
    ("/lvs", "原生 LVS 网表拓扑对比", "prompt", "请协助我运行 lvs_run 对当前版图做网表拓扑对比：先检查当前工艺导体/过孔栈与子单元结构，再确认参考 SPICE 或网表定义。"),
    ("/net", "跨层开短路连通追踪 (net_trace)", "prompt", "请协助我用 net_trace 检查跨层网络连通性或开短路风险：先确认当前导体与过孔层，再按我给出的坐标或选区追踪。"),
    ("/fill", "KLayout 原生虚拟金属填充", "prompt", "请先查看当前版图空闲区与图层，再帮我用 fill_region 规划并执行可撤销的虚拟金属填充（Dummy Fill，避让已有电路层）。"),
    ("/diff", "ECO 版图差异对比 (layout_diff)", "prompt", "请使用 layout_diff 对比两个单元或外部参考 GDS 的几何/结构差异，并在画布高亮差异区域。"),
    ("/25d", "打开 2.5D 立体层叠视图", "prompt", "请调用 view_navigate(action='show_25d') 按当前工艺或图层顺序打开 KLayout 2.5D 立体堆叠预览。"),
    ("/doctor", "打开 6 项环境体检与脱敏排障包", "action", "doctor"),
    ("/export", "导出本次对话工程报告 (.md)", "action", "export"),
    ("/new", "清空界面开始新对话", "action", "new"),
]


def _pya_is_editable() -> Optional[bool]:
    """Detect whether KLayout was launched in edit mode (`-e`)."""
    try:
        app = pya.Application.instance()
        if app is not None and hasattr(app, "is_editable"):
            val = app.is_editable
            return bool(val() if callable(val) else val)
    except Exception:
        pass
    return None


def _host_klink_port() -> str:
    """Bind this sidebar to the exact klink TCP port of its owning KLayout window."""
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


def _resolve_unsaved_doc_id(view: Any, cv: Any) -> str:
    """Derive a stable per-document identifier for an unsaved KLayout layout/view.

    Switching cells within the same unsaved layout keeps the exact same `doc_id`;
    switching to a different unsaved tab or layout always yields a distinct `doc_id`.
    """
    if cv is not None:
        layout_obj = None
        try:
            layout_obj = qt_get(cv, "layout", None)
        except Exception:
            layout_obj = None
        if layout_obj is not None:
            explicit = getattr(layout_obj, "_agent_doc_id", None)
            if explicit:
                return str(explicit)
            return "unsaved_ly_%x" % id(layout_obj)
    if view is not None:
        explicit_v = getattr(view, "_agent_doc_id", None)
        if explicit_v:
            return str(explicit_v)
        cv_idx = None
        if cv is not None:
            try:
                raw_idx = qt_get(cv, "index", None)
                if isinstance(raw_idx, int) and raw_idx >= 0:
                    cv_idx = raw_idx
            except Exception:
                cv_idx = None
        if cv_idx is not None:
            return "unsaved_vw_%x_cv%d" % (id(view), cv_idx)
        return "unsaved_vw_%x" % id(view)
    return ""


def _pya_canvas_state() -> dict[str, Any]:
    """Read authoritative live canvas state directly from this owning KLayout MainWindow."""
    out: dict[str, Any] = {"has_view": False, "file": "", "doc_id": "", "cell": "", "views": 0}
    try:
        app = pya.Application.instance()
        mw = app.main_window() if app is not None else None
        if mw is None:
            return out
        try:
            out["views"] = int(qt_get(mw, "views", 0) or 0)
        except Exception:
            out["views"] = 0
        view = mw.current_view()
        if view is None:
            return out
        out["has_view"] = True
        cv = view.active_cellview()
        if cv is not None:
            valid = True
            try:
                if hasattr(cv, "is_valid"):
                    valid = bool(qt_get(cv, "is_valid", True))
            except Exception:
                valid = True
            if valid:
                fn = qt_get(cv, "filename", "")
                out["file"] = str(fn or "").strip()
                if not out["file"]:
                    resolver = globals().get("_resolve_unsaved_doc_id")
                    if callable(resolver):
                        out["doc_id"] = str(resolver(view, cv) or "")
                    else:
                        ly_obj = qt_get(cv, "layout", None)
                        out["doc_id"] = ("unsaved_ly_%x" % id(ly_obj)) if ly_obj is not None else ("unsaved_vw_%x" % id(view))
                try:
                    cell_obj = qt_get(cv, "cell", None)
                    if cell_obj is not None:
                        out["cell"] = str(qt_get(cell_obj, "name", "") or "").strip()
                except Exception:
                    pass
                if not out["cell"]:
                    try:
                        out["cell"] = str(qt_get(cv, "cell_name", "") or "").strip()
                    except Exception:
                        pass
        elif out["has_view"]:
            resolver = globals().get("_resolve_unsaved_doc_id")
            out["doc_id"] = str(resolver(view, None) or "") if callable(resolver) else ("unsaved_vw_%x" % id(view))
    except Exception:
        pass
    return out


def _pya_layout_path() -> str:
    return str(_pya_canvas_state().get("file") or "")


class _ResponsiveScrollArea(pya.QScrollArea):
    """QScrollArea that strictly clamps its inner widget to viewport width so content never clips."""

    def __init__(self, parent=None, on_resized: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._on_resized = on_resized

    def sync_inner_width(self) -> int:
        vp = self.viewport() if callable(getattr(self, "viewport", None)) else self
        w = max(200, int(qt_get(vp, "width", 360) or 360))
        inner = self.widget() if callable(getattr(self, "widget", None)) else None
        if inner is not None:
            try:
                inner.setMinimumWidth(w)
                inner.setMaximumWidth(w)
            except Exception:
                pass
        return w

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.sync_inner_width()
        if callable(self._on_resized):
            try:
                self._on_resized(w)
            except Exception:
                pass


class _PopupContainer(pya.QWidget):
    """Native Qt.Popup wrapper that auto-dismisses when clicking anywhere outside or pressing Esc."""

    def __init__(self, parent=None, on_hidden: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._on_hidden = on_hidden
        self.closed_at: float = 0.0
        popup_flag = qt_enum(pya.Qt, "WindowType", "Popup", 0x00000009)
        frameless_flag = qt_enum(pya.Qt, "WindowType", "FramelessWindowHint", 0x00000800)
        try:
            self.setWindowFlags(popup_flag | frameless_flag)
        except Exception:
            try:
                self.setWindowFlags(popup_flag)
            except Exception:
                pass
        trans_bg = qt_enum(pya.Qt, "WidgetAttribute", "WA_TranslucentBackground")
        if trans_bg is not None:
            try:
                self.setAttribute(trans_bg, True)
            except Exception:
                pass
        outer = pya.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.card = pya.QFrame(self)
        self.card.setObjectName("pickerPopup")
        enable_radius(self.card)
        outer.addWidget(self.card)
        self.setStyleSheet(ROOT_QSS)

    def hideEvent(self, event):
        self.closed_at = time.monotonic()
        if callable(self._on_hidden):
            try:
                self._on_hidden()
            except Exception:
                pass
        super().hideEvent(event)


class AgentChannelWidget(pya.QWidget):
    """Main vertical KLayout Agent panel (timeline + streaming + interactive cards)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("agentChannelRoot")
        self.client = AcpClient()
        self.client.on_event = self._on_client_event

        self._backends = list_backends()
        self._backend_id = self._load_saved_backend()
        self._access_mode = self._load_saved_access()
        self._effort_id = self._load_saved_effort()

        self._blocks: list[dict[str, Any]] = []
        self._row_widgets: list[dict[str, Any]] = []
        self._attachments: list[dict[str, Any]] = []
        self._pending_prompt: Optional[str] = None
        self._pending_attachments: Optional[list[dict[str, Any]]] = None
        self._last_payload = ""
        self._last_atts: list[dict[str, Any]] = []

        self._has_messages = False
        self._working = False
        self._agent_open = False
        self._turn_started: Optional[float] = None
        self._turn_tokens: Optional[dict[str, Any]] = None
        self._stick_bottom = True
        self._scrolling_us = False
        self._render_timer: Optional[Any] = None
        self._scroll_timer: Optional[Any] = None
        self._reflow_timer: Optional[Any] = None
        self._sel_timer: Optional[Any] = None
        self._last_feed_w = 0
        self._poll_tick = 0
        self._connect_retries = 0
        self._last_canvas_sig: tuple[bool, str, str, str, str] = (False, "", "", "", "")
        self._seq = 0

        self._build_ui()
        self._setup_timers()
        self._poll_canvas_context(force_sync=True)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return "%s_%d" % (prefix, self._seq)

    def _load_saved_backend(self) -> str:
        fallback = str((self._backends[default_backend_index()] or {}).get("id") or "deepseek")
        try:
            from access_policy import load_selected_backend

            saved = load_selected_backend()
            if saved and any(str(b.get("id") or "") == saved for b in self._backends):
                return saved
        except Exception:
            pass
        return fallback

    def _load_saved_access(self) -> str:
        try:
            from access_policy import load_access_mode

            return load_access_mode()
        except Exception:
            return "approve"

    def _load_saved_effort(self) -> str:
        try:
            from access_policy import load_thinking_effort

            return load_thinking_effort()
        except Exception:
            return "none"

    def _setup_timers(self) -> None:
        self._render_timer = pya.QTimer()
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout += self._flush_render

        self._scroll_timer = pya.QTimer()
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout += self._scroll_feed_now

        self._reflow_timer = pya.QTimer()
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout += self._reflow_timeline

        self._sel_timer = pya.QTimer()
        self._sel_timer.timeout += self._poll_canvas_context
        self._sel_timer.start(800)

        # Also hook MainWindow view-change signal when available so tab switches sync instantaneously.
        try:
            mw = pya.Application.instance().main_window()
            if mw is not None and hasattr(mw, "on_current_view_changed"):
                mw.on_current_view_changed += lambda *_a: self._poll_canvas_context(force_sync=True)
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.setStyleSheet(ROOT_QSS)
        try:
            self.setFont(chat_qfont(14))
        except Exception:
            pass
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Minimal clean header bar
        header = pya.QFrame(self)
        header.setObjectName("headerBar")
        hl = pya.QHBoxLayout(header)
        hl.setContentsMargins(10, 6, 10, 6)
        hl.setSpacing(6)
        self.status_btn = pya.QPushButton("●  未连接", header)
        self.status_btn.setObjectName("statusPill")
        self.status_btn.setToolTip("点击查看连接端口或重新连接")
        self.status_btn.clicked += self._on_status_clicked
        self.layout_badge = pya.QLabel("", header)
        self.layout_badge.setObjectName("layoutBadge")
        try:
            self.layout_badge.setMaximumWidth(175)
        except Exception:
            pass
        self.layout_badge.setVisible(False)
        self.btn_doctor = pya.QPushButton("诊断", header)
        self.btn_doctor.setObjectName("ghostBtn")
        self.btn_doctor.setToolTip("一键体检 KLayout 编辑模式、klink 端口、依赖与 API 连通性，并支持导出脱敏排障包")
        self.btn_doctor.clicked += self._open_doctor_dialog
        self.btn_memory = pya.QPushButton("记忆", header)
        self.btn_memory.setObjectName("ghostBtn")
        self.btn_memory.setToolTip("查看/管理个人习惯、工艺经验、团队工艺包、专属技能与本地存储治理")
        self.btn_memory.clicked += self._open_memory_drawer
        self.btn_new = pya.QPushButton("新对话", header)
        self.btn_new.setObjectName("ghostBtn")
        self.btn_new.clicked += self._new_conversation
        hl.addWidget(self.status_btn)
        hl.addWidget(self.layout_badge)
        hl.addStretch(1)
        hl.addWidget(self.btn_doctor)
        hl.addWidget(self.btn_memory)
        hl.addWidget(self.btn_new)
        root.addWidget(header)

        # 2. Responsive timeline scroll feed (strictly clamps inner width to viewport)
        scroll = _ResponsiveScrollArea(self, on_resized=self._on_feed_resized)
        scroll.setObjectName("chatFeed")
        scroll.setWidgetResizable(True)
        no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
        scroll.setFrameShape(no_frame)
        sb_off = qt_enum(pya.Qt, "ScrollBarPolicy", "ScrollBarAlwaysOff")
        if sb_off is not None:
            try:
                scroll.setHorizontalScrollBarPolicy(sb_off)
            except Exception:
                pass
        inner = pya.QWidget(scroll)
        inner.setObjectName("chatFeedInner")
        set_responsive_width(inner)
        flay = pya.QVBoxLayout(inner)
        flay.setContentsMargins(10, 10, 10, 14)
        flay.setSpacing(8)
        flay.addStretch(1)
        scroll.setWidget(inner)
        self.feed = scroll
        self.feed_inner = inner
        self._feed_layout = flay
        self._bind_scroll()

        # 3. Clean empty state with domain-native starters
        self.empty = pya.QFrame(self)
        self.empty.setObjectName("emptyState")
        el = pya.QVBoxLayout(self.empty)
        el.setContentsMargins(18, 24, 18, 12)
        el.setSpacing(10)
        align_c = qt_enum(pya.Qt, "AlignmentFlag", "AlignCenter", 0x84)
        title = pya.QLabel("KLayout 垂直版图设计助手", self.empty)
        title.setObjectName("emptyTitle")
        title.setAlignment(align_c)
        hint = pya.QLabel("工艺自动感知 · 避障与等长布线 · DRC 坐标级自动修复 · 隔离层视觉巡检", self.empty)
        hint.setObjectName("emptyHint")
        hint.setWordWrap(True)
        hint.setAlignment(align_c)
        grid = pya.QGridLayout()
        grid.setSpacing(8)
        for i, (lbl, prompt) in enumerate(STARTER_PROMPTS):
            btn = pya.QPushButton(lbl, self.empty)
            btn.setObjectName("chipBtn")
            btn.setToolTip(prompt)
            btn.clicked += lambda *_a, p=prompt: self._send_text(p)
            grid.addWidget(btn, i // 2, i % 2)
        util_row = pya.QHBoxLayout()
        util_row.setSpacing(8)
        btn_quick_doc = pya.QPushButton("一键环境体检", self.empty)
        btn_quick_doc.setObjectName("ghostBtn")
        btn_quick_doc.setToolTip("首次使用推荐：检查编辑模式、klink、依赖与接口连通性")
        btn_quick_doc.clicked += self._open_doctor_dialog
        btn_quick_api = pya.QPushButton("配置大模型接口", self.empty)
        btn_quick_api.setObjectName("ghostBtn")
        btn_quick_api.setToolTip("填入或切换 OpenAI 兼容接口与 API Key")
        btn_quick_api.clicked += self._open_add_api
        util_row.addStretch(1)
        util_row.addWidget(btn_quick_doc)
        util_row.addWidget(btn_quick_api)
        util_row.addStretch(1)
        el.addStretch(1)
        el.addWidget(title)
        el.addWidget(hint)
        el.addSpacing(6)
        el.addLayout(grid)
        el.addSpacing(6)
        el.addLayout(util_row)
        el.addStretch(2)

        self.stage = pya.QStackedWidget(self)
        self.stage.addWidget(self.empty)
        self.stage.addWidget(self.feed)
        self.stage.setCurrentWidget(self.empty)
        root.addWidget(self.stage, 1)

        # 4. Interactive cards docked above composer (Preview Permission + Ask User + Memory Toast)
        cards_wrap = pya.QWidget(self)
        cl = pya.QVBoxLayout(cards_wrap)
        cl.setContentsMargins(10, 4, 10, 0)
        cl.setSpacing(6)
        self.perm_card = PreviewPermissionCard(cards_wrap, self._on_permission_answer)
        self.ask_card = AskUserCard(cards_wrap, self._on_ask_user_answer)
        self.memory_bar = MemoryProposalBar(
            cards_wrap,
            on_memory_action=self._on_memory_proposal_action,
            on_skill_action=self._on_skill_proposal_action,
            on_migration_action=self._on_moved_project_action,
        )
        cl.addWidget(self.perm_card)
        cl.addWidget(self.ask_card)
        cl.addWidget(self.memory_bar)
        root.addWidget(cards_wrap)

        # 5. Composer dock
        bottom = pya.QWidget(self)
        bl = pya.QVBoxLayout(bottom)
        bl.setContentsMargins(10, 6, 10, 10)
        bl.setSpacing(4)

        # Live selection + attachment strip
        self.ctx_strip = pya.QWidget(bottom)
        self.ctx_strip_lay = pya.QHBoxLayout(self.ctx_strip)
        self.ctx_strip_lay.setContentsMargins(2, 0, 2, 2)
        self.ctx_strip_lay.setSpacing(6)
        self.sel_chip = pya.QPushButton("", self.ctx_strip)
        self.sel_chip.setObjectName("selChip")
        self.sel_chip.setVisible(False)
        self.sel_chip.clicked += lambda *_a: self._send_text("请查看我当前选中的对象详情。")
        self.ctx_strip_lay.addWidget(self.sel_chip)
        self.ctx_strip_lay.addStretch(1)
        self.ctx_strip.setVisible(False)
        bl.addWidget(self.ctx_strip)

        # Inline non-focus-stealing '/' Slash-Command quick launcher panel
        self.slash_box = pya.QFrame(bottom)
        self.slash_box.setObjectName("slashMenu")
        enable_radius(
            self.slash_box,
            "QFrame#slashMenu { background:#FFFFFF; border:1px solid #DDD9CE; border-radius:10px; }",
        )
        self.slash_lay = pya.QVBoxLayout(self.slash_box)
        self.slash_lay.setContentsMargins(6, 5, 6, 5)
        self.slash_lay.setSpacing(2)
        self.slash_box.setVisible(False)
        self._slash_matches: list[tuple[str, str, str, str]] = []
        bl.addWidget(self.slash_box)

        composer = pya.QFrame(bottom)
        composer.setObjectName("composerBox")
        enable_radius(composer)
        c_lay = pya.QVBoxLayout(composer)
        c_lay.setContentsMargins(8, 6, 8, 6)
        c_lay.setSpacing(4)

        self.attach_row = pya.QWidget(composer)
        self.attach_lay = pya.QHBoxLayout(self.attach_row)
        self.attach_lay.setContentsMargins(0, 0, 0, 2)
        self.attach_lay.setSpacing(6)
        self.attach_row.setVisible(False)
        c_lay.addWidget(self.attach_row)

        self.input = ComposerInput(self._send, composer, self._on_paste, on_escape=self._dismiss_slash_or_pickers)
        try:
            self.input.textChanged += self._on_composer_text_changed
        except Exception:
            pass
        c_lay.addWidget(self.input)

        bar = pya.QHBoxLayout()
        bar.setSpacing(6)
        self.btn_attach = pya.QPushButton("+", composer)
        self.btn_attach.setObjectName("attachBtn")
        self.btn_attach.setToolTip("导入文本/图片（也可 Ctrl+V 粘贴或拖入）")
        self.btn_attach.clicked += self._pick_files

        self.btn_model = pya.QPushButton("", composer)
        self.btn_model.setObjectName("pillBtn")
        try:
            self.btn_model.setMaximumWidth(185)
        except Exception:
            pass
        self.btn_model.setToolTip("切换模型、思考强度或添加自定义 API 接口")
        self.btn_model.clicked += self._toggle_model_picker

        self.btn_access = pya.QPushButton("", composer)
        self.btn_access.setObjectName("pillBtn")
        try:
            self.btn_access.setMaximumWidth(105)
        except Exception:
            pass
        self.btn_access.setToolTip("权限级别：完全本地 / 审批访问 / 安全访问")
        self.btn_access.clicked += self._toggle_access_picker

        self.btn_send = pya.QPushButton("发送", composer)
        self.btn_send.setObjectName("sendBtn")
        self.btn_send.clicked += self._on_send_or_stop

        bar.addWidget(self.btn_attach)
        bar.addWidget(self.btn_model)
        bar.addWidget(self.btn_access)
        bar.addStretch(1)
        bar.addWidget(self.btn_send)
        c_lay.addLayout(bar)
        bl.addWidget(composer)
        root.addWidget(bottom)

        self._build_pickers()
        self._refresh_pills()

    def _build_pickers(self) -> None:
        # Dual-column Model + Thinking Effort native Qt.Popup (auto-closes on outside click or Esc)
        p_wrap = _PopupContainer(self)
        p = p_wrap.card
        outer = pya.QHBoxLayout(p)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)
        left = pya.QWidget(p)
        ll = pya.QVBoxLayout(left)
        ll.setContentsMargins(2, 2, 2, 2)
        ll.setSpacing(2)
        lh = pya.QLabel("模型", left)
        lh.setObjectName("pickerHeading")
        ll.addWidget(lh)
        self._model_list_w = pya.QWidget(left)
        self._model_list_l = pya.QVBoxLayout(self._model_list_w)
        self._model_list_l.setContentsMargins(0, 0, 0, 0)
        self._model_list_l.setSpacing(2)
        ll.addWidget(self._model_list_w)
        add_btn = pya.QPushButton("+  添加 OpenAI 兼容接口", left)
        add_btn.setObjectName("pickerAdd")
        add_btn.clicked += self._open_add_api
        ll.addWidget(add_btn)

        split = pya.QFrame(p)
        split.setObjectName("pickerSplit")
        split.setFixedWidth(1)

        right = pya.QWidget(p)
        rl = pya.QVBoxLayout(right)
        rl.setContentsMargins(2, 2, 2, 2)
        rl.setSpacing(2)
        rh = pya.QLabel("思考强度", right)
        rh.setObjectName("pickerHeading")
        rl.addWidget(rh)
        self._effort_list_w = pya.QWidget(right)
        self._effort_list_l = pya.QVBoxLayout(self._effort_list_w)
        self._effort_list_l.setContentsMargins(0, 0, 0, 0)
        self._effort_list_l.setSpacing(2)
        rl.addWidget(self._effort_list_w)
        rl.addStretch(1)

        outer.addWidget(left, 1)
        outer.addWidget(split)
        outer.addWidget(right)
        self._model_picker = p_wrap
        self._model_picker_split = split
        self._model_picker_right = right
        p_wrap.hide()

        # Access picker native Qt.Popup (auto-closes on outside click or Esc)
        ap_wrap = _PopupContainer(self)
        ap = ap_wrap.card
        al = pya.QVBoxLayout(ap)
        al.setContentsMargins(8, 8, 8, 8)
        al.setSpacing(2)
        ah = pya.QLabel("工具权限模式", ap)
        ah.setObjectName("pickerHeading")
        al.addWidget(ah)
        self._access_list_w = pya.QWidget(ap)
        self._access_list_l = pya.QVBoxLayout(self._access_list_w)
        self._access_list_l.setContentsMargins(0, 0, 0, 0)
        self._access_list_l.setSpacing(2)
        al.addWidget(self._access_list_w)
        self._access_picker = ap_wrap
        ap_wrap.hide()

    def _clear_layout(self, lay) -> None:
        while lay is not None and int(lay.count()) > 0:
            item = lay.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _hide_pickers(self) -> None:
        self._model_picker.hide()
        self._access_picker.hide()

    def _place_popup(self, popup, anchor) -> None:
        try:
            popup.card.adjustSize()
            popup.adjustSize()
        except Exception:
            pass
        hint = qt_get(popup, "sizeHint", None)
        pw = max(int(qt_get(hint, "width", 260) if hint is not None else 260), 230)
        ph = max(int(qt_get(hint, "height", 150) if hint is not None else 150), 120)
        gx, gy = 100, 100
        try:
            pt = anchor.mapToGlobal(pya.QPoint(0, 0))
            gx = int(qt_get(pt, "x", 100) or 100)
            gy = int(qt_get(pt, "y", 100) or 100)
        except Exception:
            pass
        # Keep popup inside dock horizontal bounds & screen vertical bounds
        try:
            dock_tl = self.mapToGlobal(pya.QPoint(0, 0))
            dock_x = int(qt_get(dock_tl, "x", gx) or gx)
            dock_w = int(qt_get(self, "width", 380) or 380)
            left = max(dock_x + 8, min(gx, max(dock_x + 8, dock_x + dock_w - pw - 8)))
        except Exception:
            left = max(8, gx)
        top = max(8, gy - ph - 8)
        try:
            popup.resize(pw, ph)
            popup.move(left, top)
            popup.show()
            popup.raise_()
        except Exception:
            pass

    def _selected_backend(self) -> dict[str, Any]:
        for spec in self._backends:
            if spec.get("id") == self._backend_id:
                return spec
        return self._backends[0] if self._backends else {}

    def _model_label(self, spec: Optional[dict] = None) -> str:
        return model_display_name(spec or self._selected_backend(), backend_id=self.client.backend_id)

    def _refresh_pills(self) -> None:
        spec = self._selected_backend()
        name = self._model_label(spec)
        short_eff = {"none": "", "low": "· 低", "high": "· 高", "max": "· 最强"}.get(self._effort_id, "")
        if backend_supports_thinking(spec) and short_eff:
            name = "%s %s" % (name, short_eff)
        self.btn_model.setText(name + " ▾")
        access_map = {"local": "完全本地", "approve": "审批访问", "secure": "安全访问"}
        self.btn_access.setText(access_map.get(self._access_mode, "审批访问") + " ▾")

    def _toggle_model_picker(self, *_args) -> None:
        self._access_picker.hide()
        if qt_get(self._model_picker, "isVisible", False):
            self._model_picker.hide()
            return
        if time.monotonic() - getattr(self._model_picker, "closed_at", 0.0) < 0.22:
            return
        self._backends = list_backends()
        self._clear_layout(self._model_list_l)
        cur = self._backend_id
        cur_spec = self._selected_backend()
        for spec in self._backends:
            ident = str(spec.get("id") or "")
            mark = "✓ " if ident == cur else "   "
            if ident.startswith("custom_"):
                row_w = pya.QWidget(self._model_list_w)
                rl = pya.QHBoxLayout(row_w)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(3)
                btn = pya.QPushButton(mark + model_display_name(spec), row_w)
                btn.setObjectName("pickerRow")
                btn.setCheckable(True)
                btn.setChecked(ident == cur)
                btn.clicked += lambda *_a, sid=ident: self._pick_backend(sid)
                btn_ed = pya.QPushButton("改", row_w)
                btn_ed.setObjectName("ghostBtn")
                btn_ed.setToolTip("编辑此自定义接口的 URL / 模型 / 密钥")
                try:
                    btn_ed.setMaximumWidth(32)
                except Exception:
                    pass
                btn_ed.clicked += lambda *_a, sid=ident: self._edit_custom_api(sid)
                btn_del = pya.QPushButton("×", row_w)
                btn_del.setObjectName("ghostBtn")
                btn_del.setToolTip("删除此自定义接口")
                try:
                    btn_del.setMaximumWidth(28)
                except Exception:
                    pass
                btn_del.clicked += lambda *_a, sid=ident: self._delete_custom_api(sid)
                rl.addWidget(btn, 1)
                rl.addWidget(btn_ed, 0)
                rl.addWidget(btn_del, 0)
                self._model_list_l.addWidget(row_w)
            else:
                btn = pya.QPushButton(mark + model_display_name(spec), self._model_list_w)
                btn.setObjectName("pickerRow")
                btn.setCheckable(True)
                btn.setChecked(ident == cur)
                btn.clicked += lambda *_a, sid=ident: self._pick_backend(sid)
                self._model_list_l.addWidget(btn)
        show_eff = backend_supports_thinking(cur_spec)
        self._model_picker_split.setVisible(show_eff)
        self._model_picker_right.setVisible(show_eff)
        self._clear_layout(self._effort_list_l)
        for key, lbl in (("none", "关"), ("low", "低"), ("high", "高"), ("max", "最强")):
            mark = "✓ " if key == self._effort_id else "   "
            btn = pya.QPushButton(mark + lbl, self._effort_list_w)
            btn.setObjectName("pickerEffort")
            btn.setCheckable(True)
            btn.setChecked(key == self._effort_id)
            btn.clicked += lambda *_a, e=key: self._pick_effort(e)
            self._effort_list_l.addWidget(btn)
        self._place_popup(self._model_picker, self.btn_model)

    def _toggle_access_picker(self, *_args) -> None:
        self._model_picker.hide()
        if qt_get(self._access_picker, "isVisible", False):
            self._access_picker.hide()
            return
        if time.monotonic() - getattr(self._access_picker, "closed_at", 0.0) < 0.22:
            return
        self._clear_layout(self._access_list_l)
        items = (
            ("local", "完全本地访问（整轮自动执行）"),
            ("approve", "审批访问（写图前画布预览审批）"),
            ("secure", "安全访问（禁止出网与外发截图）"),
        )
        for key, lbl in items:
            mark = "✓ " if key == self._access_mode else "   "
            btn = pya.QPushButton(mark + lbl, self._access_list_w)
            btn.setObjectName("pickerRow")
            btn.setCheckable(True)
            btn.setChecked(key == self._access_mode)
            btn.clicked += lambda *_a, m=key: self._pick_access(m)
            self._access_list_l.addWidget(btn)
        self._place_popup(self._access_picker, self.btn_access)

    def _pick_backend(self, ident: str) -> None:
        self._backend_id = ident
        try:
            from access_policy import save_selected_backend

            save_selected_backend(ident)
        except Exception:
            pass
        self._refresh_pills()
        self._hide_pickers()
        if self.client.backend_id != ident:
            self.client.stop()
            self._append_block({"kind": "sys", "text": "已切换至 %s" % self._model_label()})
            self._connect()

    def _pick_effort(self, effort: str) -> None:
        self._effort_id = effort
        try:
            from access_policy import save_thinking_effort

            save_thinking_effort(effort)
        except Exception:
            pass
        self.client.thinking_effort = effort
        self.client.thinking = effort != "none"
        self._refresh_pills()
        self._hide_pickers()

    def _pick_access(self, mode: str) -> None:
        self._access_mode = mode
        try:
            from access_policy import save_access_mode

            save_access_mode(mode)
        except Exception:
            pass
        self.client.access_mode = mode
        self._refresh_pills()
        self._hide_pickers()

    def _open_add_api(self, *_args) -> None:
        self._hide_pickers()

        def _on_saved(ident: str) -> None:
            self._backends = list_backends()
            self._pick_backend(ident)

        show_add_custom_api_dialog(
            self,
            _on_saved,
            lambda msg: self._append_block({"kind": "error", "text": msg}),
            access_mode=self._access_mode,
        )

    def _edit_custom_api(self, ident: str) -> None:
        self._hide_pickers()
        existing = None
        try:
            from access_policy import load_custom_apis

            for item in load_custom_apis():
                if str(item.get("id") or "") == ident:
                    existing = item
                    break
        except Exception:
            existing = None

        def _on_saved(saved_id: str) -> None:
            self._backends = list_backends()
            if self._backend_id == saved_id:
                self.client.stop()
                self._refresh_pills()
                self._connect()
            else:
                self._pick_backend(saved_id)

        show_add_custom_api_dialog(
            self,
            _on_saved,
            lambda msg: self._append_block({"kind": "error", "text": msg}),
            existing=existing,
            access_mode=self._access_mode,
        )

    def _delete_custom_api(self, ident: str) -> None:
        self._hide_pickers()
        try:
            from access_policy import delete_custom_api

            if not delete_custom_api(ident):
                return
        except Exception:
            return
        self._backends = list_backends()
        if self._backend_id == ident:
            fallback = str((self._backends[default_backend_index()] or {}).get("id") or "deepseek")
            self._pick_backend(fallback)
        else:
            self._refresh_pills()
        self._append_block({"kind": "sys", "text": "已删除自定义模型接口"})

    # --- Connection & Canvas Sync ---

    def _set_status(self, text: str, dot_color: str = "#9CA3AF") -> None:
        self.status_btn.setText("●  %s" % text)
        self.status_btn.setStyleSheet(
            "QPushButton#statusPill { color:%s; background:transparent; border:none; border-radius:7px; padding:3px 6px; font-size:12px; }"
            " QPushButton#statusPill:hover { background:#EAE7DF; }" % dot_color
        )

    def _on_status_clicked(self, *_args) -> None:
        menu = pya.QMenu(self)
        port = _host_klink_port() or "8765"
        info_act = menu.addAction("klink 端口: %s" % port)
        info_act.setEnabled(False)
        menu.addSeparator()
        act_exp = menu.addAction("导出本次对话报告 (.md)")
        act_exp.triggered += self._export_markdown_report
        menu.addSeparator()
        if self.client.running():
            act_recon = menu.addAction("重新连接")
            act_disc = menu.addAction("断开连接")
            act_recon.triggered += lambda *_a: self._connect()
            act_disc.triggered += lambda *_a: self._disconnect()
        else:
            act_conn = menu.addAction("立即连接")
            act_conn.triggered += lambda *_a: self._connect()
        try:
            menu.exec_(pya.QCursor.pos())
        except Exception:
            menu.exec(pya.QCursor.pos())

    def _connect(self) -> None:
        spec = dict(self._selected_backend())
        if not spec:
            return
        port = _host_klink_port()
        if not port and self._connect_retries < 5:
            # Wait briefly for klink_server to finish binding its window-specific port
            # so a second KLayout window never accidentally connects to port 8765.
            self._connect_retries += 1
            self._set_status("等待 klink 就绪…", "#D97706")
            t = pya.QTimer()
            t.setSingleShot(True)
            t.timeout += lambda *_a: self._connect()
            _HOLD["timers"].append(t)
            t.start(400)
            return
        self._connect_retries = 0
        state = _pya_canvas_state()
        self.client.layout_path = str(state.get("file") or "")
        self.client.klink_port = port
        self.client.access_mode = self._access_mode
        eff = self._effort_id if backend_supports_thinking(spec) else "none"
        self.client.thinking_effort = eff
        self.client.thinking = eff != "none"
        extra = dict(spec.get("env") or {})
        extra["AGENT_CHANNEL_ACCESS"] = self._access_mode
        extra["AGENT_CHANNEL_THINKING"] = "1" if self.client.thinking else "0"
        extra["AGENT_CHANNEL_EFFORT"] = eff
        if port:
            extra["AGENT_CHANNEL_KLINK_PORT"] = port
        spec["env"] = extra
        self._set_status("正在连接…", "#D97706")
        self.client.start(spec)

    def _disconnect(self) -> None:
        self.client.stop()
        self._set_working(False)
        self.perm_card.setVisible(False)
        self.ask_card.setVisible(False)
        self.memory_bar.clear_all()
        self._set_status("未连接", "#9CA3AF")

    def _poll_canvas_context(self, *_args, force_sync: bool = False) -> None:
        self._poll_tick += 1
        state = _pya_canvas_state()
        has_view = bool(state.get("has_view"))
        path = str(state.get("file") or "")
        doc_id = "" if path else str(state.get("doc_id") or "")
        cell = str(state.get("cell") or "")
        port = _host_klink_port()

        sig = (has_view, path, doc_id, cell, port)
        prev_sig = self._last_canvas_sig
        if len(prev_sig) == 5:
            prev_has_view, prev_path, prev_doc_id, _prev_cell, _prev_port = prev_sig
        else:
            prev_has_view, prev_path, _prev_cell, _prev_port = prev_sig[:4]
            prev_doc_id = ""
        changed = force_sync or (sig != prev_sig)

        if changed:
            self._last_canvas_sig = sig
            self.client.layout_path = path
            self.client.doc_id = doc_id
            if port:
                self.client.klink_port = port
            if path:
                name = Path(path).name
                short = name if len(name) <= 22 else (name[:12] + "…" + name[-8:])
                label = ("%s · %s" % (short, cell)) if cell else short
                self.layout_badge.setObjectName("layoutBadge")
                self.layout_badge.setText(label)
                self.layout_badge.setToolTip("当前版图：%s%s" % (path, ("\n活动单元：" + cell) if cell else ""))
                self.layout_badge.setVisible(True)
            elif has_view:
                label = ("未保存版图 · %s" % cell) if cell else "未保存版图"
                self.layout_badge.setObjectName("layoutBadge")
                self.layout_badge.setText(label)
                self.layout_badge.setToolTip("当前为新建未保存版图" + (("\n活动单元：" + cell) if cell else ""))
                self.layout_badge.setVisible(True)
            else:
                self.layout_badge.setObjectName("layoutBadgeEmpty")
                self.layout_badge.setText("未打开版图")
                self.layout_badge.setToolTip("在 KLayout 中打开或新建 GDS 后将自动同步")
                self.layout_badge.setVisible(True)
            try:
                self.layout_badge.style().unpolish(self.layout_badge)
                self.layout_badge.style().polish(self.layout_badge)
            except Exception:
                pass
            self.client.sync_context(layout_path=path, active_cell=cell, klink_port=port, doc_id=doc_id)
            # Isolate timelines cleanly per document — covering BOTH saved GDS files AND distinct unsaved tabs!
            cur_doc_key = path or doc_id
            prev_doc_key = prev_path or prev_doc_id
            if not self._working and cur_doc_key and prev_doc_key and cur_doc_key != prev_doc_key:
                self.perm_card.setVisible(False)
                self.ask_card.setVisible(False)
                self.memory_bar.clear_all()
                self._blocks = []
                self._clear_feed_rows()
                self._has_messages = False
                self._agent_open = False
                self._restore_transcript()
                if not self._blocks:
                    self.stage.setCurrentWidget(self.empty)
                else:
                    disp_name = Path(path).name if path else "未保存版图"
                    self._append_block(
                        {
                            "kind": "sys",
                            "text": "已切换至版图：%s%s" % (disp_name, (" [%s]" % cell) if cell else ""),
                        }
                    )
            elif self._has_messages and not self._working and path and path != prev_path and prev_has_view:
                self._append_block(
                    {
                        "kind": "sys",
                        "text": "已同步当前版图：%s%s" % (Path(path).name, (" [%s]" % cell) if cell else ""),
                    }
                )

        if (self._poll_tick % 3 == 0) and self.client.session_id and not self._working:
            self.client.peek_selection(self._on_selection_peek)

    def _on_selection_peek(self, msg: dict) -> None:
        res = msg.get("result") if isinstance(msg, dict) else None
        if not isinstance(res, dict) or not res.get("ok"):
            return
        count = int(res.get("count") or 0)
        if count <= 0:
            self.sel_chip.setVisible(False)
            self.ctx_strip.setVisible(False)
            return
        cells = res.get("cells") or []
        label = "已选中：%s ×%d" % (cells[0], count) if cells else ("已选中 %d 个对象" % count)
        self.sel_chip.setText(label)
        self.sel_chip.setVisible(True)
        self.ctx_strip.setVisible(True)

    # --- Attachments & Paste ---

    def _pick_files(self, *_args) -> None:
        filt = "文件 (*.md *.txt *.py *.drc *.lydrc *.lyp *.lyt *.sp *.spice *.cir *.cdl *.json *.xml *.lym *.csv *.yml *.yaml *.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)"
        start = str(Path(self.client.layout_path).parent) if self.client.layout_path else str(Path.home())
        try:
            res = pya.QFileDialog.getOpenFileNames(self, "导入参考文件或图片", start, filt)
        except Exception:
            res = None
        paths = []
        if isinstance(res, (tuple, list)) and res:
            first = res[0]
            paths = [str(p) for p in (first if isinstance(first, (list, tuple)) else res) if p and "*" not in str(p)]
        elif res:
            paths = [str(res)]
        self._import_paths(paths)

    def _on_paste(self, source=None) -> bool:
        paths = extract_mime_paths(source)
        if paths:
            return bool(self._import_paths(paths))
        img = save_clipboard_image(source)
        if img:
            return bool(self._import_paths([img]))
        return False

    def _import_paths(self, paths: list[str]) -> list[str]:
        from project_files import load_user_attachment

        added = []
        for raw in paths or []:
            if len(self._attachments) >= 4:
                break
            att = load_user_attachment(str(raw))
            if not att.get("ok"):
                self._append_block({"kind": "sys", "text": "未导入 %s：%s" % (att.get("name"), att.get("error"))})
                continue
            if any(x.get("path") == att.get("path") for x in self._attachments):
                continue
            self._attachments.append(att)
            added.append(str(att.get("name") or ""))
        self._refresh_attach_row()
        return added

    def _refresh_attach_row(self) -> None:
        self._clear_layout(self.attach_lay)
        for att in self._attachments:
            name = str(att.get("name") or "file")
            shown = name if len(name) <= 18 else (name[:10] + "…" + name[-6:])
            btn = pya.QPushButton(shown + "  ×", self.attach_row)
            btn.setObjectName("fileChip")
            p = str(att.get("path") or "")
            btn.clicked += lambda *_a, path=p: self._drop_attachment(path)
            self.attach_lay.addWidget(btn)
        self.attach_lay.addStretch(1)
        self.attach_row.setVisible(bool(self._attachments))

    def _drop_attachment(self, path: str) -> None:
        self._attachments = [a for a in self._attachments if str(a.get("path") or "") != path]
        self._refresh_attach_row()

    # --- Sending, Stopping, Retrying ---

    def _set_working(self, on: bool) -> None:
        self._working = bool(on)
        if on:
            self.btn_send.setObjectName("stopBtn")
            self.btn_send.setText("■")
            self.btn_send.setToolTip("停止当前推理与工具调用（不丢失会话）")
            self._set_status("正在执行…", "#2563EB")
        else:
            self.btn_send.setObjectName("sendBtn")
            self.btn_send.setText("发送")
            self.btn_send.setToolTip("发送 (Enter)")
            if self.client.session_id:
                self._set_status("已连接 · %s" % self._model_label(), "#15803D")
            else:
                self._set_status("未连接", "#9CA3AF")
        self.setStyleSheet(ROOT_QSS)

    def _on_send_or_stop(self, *_args) -> None:
        if self._working or self.client.busy:
            self._cancel()
        else:
            self._send()

    def _send_text(self, text: str) -> None:
        if self._working or self.client.busy:
            return
        self.input.setPlainText(text)
        self._send()

    def _dismiss_slash_or_pickers(self) -> bool:
        dismissed = False
        try:
            if self._slash_matches or (not qt_get(self.slash_box, "isHidden", True)):
                self.slash_box.setVisible(False)
                self._slash_matches = []
                dismissed = True
        except Exception:
            pass
        self._hide_pickers()
        return dismissed

    def _on_composer_text_changed(self, *_args) -> None:
        raw = str(qt_get(self.input, "toPlainText", "") or "")
        if not raw.startswith("/") or "\n" in raw or " " in raw:
            if self._slash_matches or (not qt_get(self.slash_box, "isHidden", True)):
                self.slash_box.setVisible(False)
                self._slash_matches = []
            return
        q = raw.strip().lower()
        matches = [c for c in SLASH_COMMANDS if c[0].startswith(q) or (len(q) > 1 and q[1:] in c[1].lower())]
        self._slash_matches = matches[:7]
        self._clear_layout(self.slash_lay)
        if not self._slash_matches:
            self.slash_box.setVisible(False)
            return
        hdr = pya.QLabel("快捷工程命令（点击执行，Enter 确认首位，Esc 收起）", self.slash_box)
        hdr.setObjectName("pickerHeading")
        self.slash_lay.addWidget(hdr)
        for cmd, desc, kind, val in self._slash_matches:
            btn = pya.QPushButton("%s   %s" % (cmd, desc), self.slash_box)
            btn.setObjectName("pickerRow")
            btn.clicked += lambda *_a, c=cmd, k=kind, v=val: self._execute_slash_command(c, k, v)
            self.slash_lay.addWidget(btn)
        self.slash_box.setVisible(True)

    def _execute_slash_command(self, cmd: str, kind: str, val: str) -> None:
        self.slash_box.setVisible(False)
        self._slash_matches = []
        self.input.record_history(cmd)
        self.input.setPlainText("")
        if kind == "action":
            if val == "doctor":
                self._open_doctor_dialog()
            elif val == "export":
                self._export_markdown_report()
            elif val == "new":
                self._new_conversation()
            return
        self._send_text(val)

    def _send(self) -> None:
        if self._working or self.client.busy:
            return
        text = str(qt_get(self.input, "toPlainText", "") or "").strip()
        atts = list(self._attachments)
        if not text and not atts:
            return
        # Resolve exact /command (or unique filtered slash match) before sending
        if text.startswith("/") and not atts:
            parts = text.split(None, 1)
            head = parts[0].lower()
            extra = parts[1].strip() if len(parts) > 1 else ""
            exact = [c for c in SLASH_COMMANDS if c[0] == head]
            chosen = exact[0] if exact else (self._slash_matches[0] if len(self._slash_matches) == 1 and not extra else None)
            if chosen is not None:
                cmd, _desc, kind, val = chosen
                if kind == "action":
                    self._execute_slash_command(cmd, kind, val)
                    return
                self.slash_box.setVisible(False)
                self._slash_matches = []
                self.input.record_history(text)
                text = (val + ("\n补充要求：" + extra if extra else ""))
        else:
            if text:
                self.input.record_history(text)
        self.slash_box.setVisible(False)
        self._slash_matches = []
        payload = text
        if atts:
            try:
                from project_files import format_attachments_for_prompt

                payload = format_attachments_for_prompt(text, atts)
            except Exception:
                payload = text
        display = text or "（已导入参考文件）"
        if atts:
            display += "\n📎 " + "、".join(str(a.get("name") or "") for a in atts)

        self._last_payload = payload
        self._last_atts = atts
        self._hide_pickers()
        self.input.setPlainText("")
        self._attachments = []
        self._refresh_attach_row()

        self._agent_open = False
        self._turn_started = time.monotonic()
        self._turn_tokens = None
        self._stick_bottom = True
        self._append_block({"kind": "user", "text": display})
        self._set_working(True)

        state = _pya_canvas_state()
        self.client.layout_path = str(state.get("file") or "")
        port = _host_klink_port()
        if port:
            self.client.klink_port = port
        if not self.client.session_id or self.client.backend_id != self._backend_id:
            self._pending_prompt = payload
            self._pending_attachments = atts
            self._connect()
            return
        self.client.send_prompt(payload, attachments=atts)

    def _retry_last(self) -> None:
        if self._working or not self._last_payload:
            return
        self._agent_open = False
        self._turn_started = time.monotonic()
        self._turn_tokens = None
        self._stick_bottom = True
        self._append_block({"kind": "sys", "text": "正在重试上一轮…"})
        self._set_working(True)
        if not self.client.session_id:
            self._pending_prompt = self._last_payload
            self._pending_attachments = list(self._last_atts)
            self._connect()
            return
        self.client.send_prompt(self._last_payload, attachments=self._last_atts)

    def _cancel(self) -> None:
        self._pending_prompt = None
        self._pending_attachments = None
        self.perm_card.setVisible(False)
        self.ask_card.setVisible(False)
        self.client.cancel()
        self._set_status("正在停止…", "#D97706")

    def _new_conversation(self, *_args) -> None:
        if self._working:
            self._cancel()
        self.perm_card.setVisible(False)
        self.ask_card.setVisible(False)
        self.memory_bar.clear_all()
        self._set_working(False)
        self._attachments = []
        self._refresh_attach_row()
        try:
            from agent_core.session_store import SessionStore

            SessionStore(
                _pya_layout_path() or self.client.layout_path,
                doc_id=getattr(self.client, "doc_id", "") or None,
            ).clear_transcript()
        except Exception:
            pass
        self._blocks = []
        self._clear_feed_rows()
        self._has_messages = False
        self._agent_open = False
        self.stage.setCurrentWidget(self.empty)

    # --- Timeline Rendering & Smart Scroll ---

    def _callbacks(self) -> dict[str, Any]:
        return {
            "toggle_thought": self._toggle_block_expanded,
            "toggle_plan": self._toggle_block_expanded,
            "toggle_tool": self._toggle_block_expanded,
            "toggle_memory_used": self._toggle_block_expanded,
            "disable_memory": self._on_disable_memory,
            "focus_checkpoint": self._focus_checkpoint,
            "revert_checkpoint": self._revert_checkpoint,
            "focus_bbox": self._focus_raw_bbox,
            "drc_auto_fix": self._trigger_drc_auto_fix,
            "copy_agent": self._copy_agent_block,
            "retry": self._retry_last,
        }

    def _copy_agent_block(self, block_id: str) -> None:
        for idx, blk in enumerate(self._blocks):
            if str(blk.get("id") or "") == block_id:
                txt = str(blk.get("text") or "").strip()
                if not txt:
                    return
                try:
                    cb = pya.QApplication.clipboard()
                    if cb is not None:
                        cb.setText(txt)
                except Exception:
                    return
                blk["copied"] = True
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                t = pya.QTimer()
                t.setSingleShot(True)

                def _reset(*_a, b=blk, bid=block_id):
                    b["copied"] = False
                    for j, cur_b in enumerate(self._blocks):
                        if str(cur_b.get("id") or "") == bid and j < len(self._row_widgets):
                            update_timeline_row(self._row_widgets[j], cur_b, self._feed_width())
                            break

                t.timeout += _reset
                _HOLD["timers"].append(t)
                t.start(1500)
                return

    def _focus_raw_bbox(self, bbox_um: list[float]) -> None:
        if isinstance(bbox_um, list) and len(bbox_um) == 4:
            self.client.focus_bbox(bbox_um)

    def _trigger_drc_auto_fix(self) -> None:
        if self._working or self.client.busy:
            return
        self._send_text(
            "请针对刚才检出的 DRC 违例簇，优先调用 drc_apply_fix(cluster_id='ALL') 执行有界批量闭环修复并验证至 0 违例；对跳过或子单元内的违例请给出明确说明。"
        )

    def _send_text_direct(self, text: str) -> None:
        self._send_text(text)

    def _export_markdown_report(self, *_args) -> None:
        if not self._blocks:
            self._append_block({"kind": "sys", "text": "当前对话为空，暂无可导出的分析报告。"})
            return
        lp = _pya_layout_path() or self.client.layout_path or ""
        stem = Path(lp).stem if lp and lp not in ("unsaved", "(未保存)") else "layout"
        default_name = str(Path.home() / ("klayout_agent_report_%s.md" % stem))
        try:
            res = pya.QFileDialog.getSaveFileName(self, "导出对话与版图巡检报告 (.md)", default_name, "Markdown 文档 (*.md)")
            out_path = res[0] if isinstance(res, tuple) else str(res or "")
        except Exception:
            return
        if not out_path:
            return
        if not str(out_path).lower().endswith(".md"):
            out_path = str(out_path) + ".md"
        try:
            from agent_core.session_store import render_transcript_markdown

            md = render_transcript_markdown(self._blocks, layout_path=lp)
            Path(out_path).write_text(md, encoding="utf-8")
            self._append_block({"kind": "sys", "text": "📄 已导出对话与版图报告至：%s" % out_path})
        except Exception as exc:
            self._append_block({"kind": "error", "text": "导出报告失败：%s" % exc, "retry": False})

    def _open_doctor_dialog(self, *_args) -> None:
        self._hide_pickers()
        open_doctor_dialog(
            self,
            self.client,
            edit_mode=_pya_is_editable(),
            klink_port=_host_klink_port() or self.client.klink_port,
            layout_path=_pya_layout_path() or self.client.layout_path,
            backend_id=self._backend_id,
            access_mode=self._access_mode,
            on_open_api_config=self._open_add_api,
            on_status_updated=self._update_doctor_badge,
        )

    def _update_doctor_badge(self, overall: str) -> None:
        mark = {"ok": "● 诊断", "warn": "● 诊断", "fail": "! 诊断"}.get(overall, "诊断")
        try:
            self.btn_doctor.setText(mark)
        except Exception:
            pass

    def _open_memory_drawer(self, *_args) -> None:
        self._hide_pickers()
        open_memory_drawer(self, self.client, current_layout_path=_pya_layout_path() or self.client.layout_path)

    def _on_disable_memory(self, block_id: str, entry_id: str) -> None:
        self.client.memory_call("set_state", {"id": entry_id, "state": "discarded", "markHarmful": True})
        for idx, blk in enumerate(self._blocks):
            if str(blk.get("id") or "") == block_id:
                for it in blk.get("items") or []:
                    if isinstance(it, dict) and str(it.get("id") or "") == entry_id:
                        it["disabled"] = True
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                break

    def _on_memory_proposal_action(self, action: str, entry: dict[str, Any]) -> None:
        eid = str(entry.get("id") or "")
        if not eid:
            return
        if action == "confirm":
            self.client.memory_call("confirm", {"id": eid})
            self._append_block({"kind": "sys", "text": "✓ 已确认记住：%s" % str(entry.get("title") or "")})
        elif action == "confirm_project":
            self.client.memory_call("confirm", {"id": eid, "scope": "project"})
            self._append_block({"kind": "sys", "text": "✓ 已仅在当前版图记住：%s" % str(entry.get("title") or "")})
        elif action == "confirm_global":
            self.client.memory_call("confirm", {"id": eid, "scope": "global"})
            self._append_block({"kind": "sys", "text": "✓ 已在全局记住：%s" % str(entry.get("title") or "")})
        elif action == "discard":
            self.client.memory_call("set_state", {"id": eid, "state": "discarded"})

    def _on_skill_proposal_action(self, action: str, prop: dict[str, Any]) -> None:
        if action != "save":
            return
        self.client.memory_call(
            "save_skill",
            {
                "scope": str(prop.get("scope") or "global"),
                "scopeId": str(prop.get("scope_id") or "global"),
                "slug": str(prop.get("slug") or "custom_skill"),
                "title": str(prop.get("title") or "自定义技能"),
                "markdownBody": str(prop.get("markdown_body") or ""),
            },
            lambda r: self._append_block(
                {
                    "kind": "sys",
                    "text": "✨ 已沉淀专属技能：%s（下轮对话将自动可用）" % str(prop.get("title") or ""),
                }
            )
            if isinstance(r, dict) and (r.get("result") or {}).get("ok")
            else None,
        )

    def _on_moved_project_action(self, action: str, payload: dict[str, Any]) -> None:
        if action != "migrate":
            return
        self.client.memory_call(
            "migrate_project",
            {
                "fromProjectId": str(payload.get("fromProjectId") or ""),
                "toProjectId": str(payload.get("toProjectId") or ""),
            },
            lambda r: self._append_block(
                {
                    "kind": "sys",
                    "text": "📂 已从历史版图继承 %d 条单图记忆" % int(((r or {}).get("result") or {}).get("moved") or 0),
                }
            ),
        )

    def _toggle_block_expanded(self, block_id: str) -> None:
        for idx, blk in enumerate(self._blocks):
            if str(blk.get("id") or "") == block_id:
                blk["expanded"] = not bool(blk.get("expanded", False))
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                return

    def _focus_checkpoint(self, block_id: str) -> None:
        for blk in self._blocks:
            if str(blk.get("id") or "") == block_id:
                bb = blk.get("target_bbox_um")
                if isinstance(bb, list) and len(bb) == 4:
                    self.client.focus_bbox(bb)
                return

    def _revert_checkpoint(self, block_id: str) -> None:
        for idx, blk in enumerate(self._blocks):
            if str(blk.get("id") or "") == block_id and not blk.get("reverted"):
                if blk.get("stale_reason"):
                    self._append_block({"kind": "error", "text": "无法直接撤回该历史轮次：%s" % blk["stale_reason"], "retry": False})
                    return
                steps = int(blk.get("undo_steps") or 1)
                turn_id = str(blk.get("turn_id") or "")
                layout_p = str(
                    blk.get("layout_path")
                    or getattr(self.client, "layout_path", "")
                    or (_pya_layout_path() if "_pya_layout_path" in globals() else "")
                    or ""
                )
                doc_id = str(blk.get("doc_id") or (getattr(self.client, "doc_id", "") if not layout_p or layout_p == "unsaved" else "") or "")
                exp_label = str(blk.get("undo_top_label") or "")

                def _done(msg: dict, b=blk, i=idx, req_steps=steps, forced: bool = False) -> None:
                    res = (msg or {}).get("result") or {}
                    undone = int(res.get("undone", 0) if res.get("undone") is not None else 0)
                    st = str(res.get("status") or ("completed" if res.get("ok") else "error"))
                    stack_verified = res.get("stackVerified", True) is not False
                    turn_reverted = res.get("turnReverted", stack_verified) is not False
                    if res.get("ok") and undone == req_steps and undone > 0 and stack_verified and turn_reverted and st != "forced_unverified":
                        b["reverted"] = True
                        b["stale_reason"] = ""
                        if i < len(self._row_widgets):
                            update_timeline_row(self._row_widgets[i], b, self._feed_width())
                        # Re-enable the immediately preceding un-reverted checkpoint ONLY when this turn's revert was verified
                        for prev_i in range(i - 1, -1, -1):
                            pb = self._blocks[prev_i]
                            if pb.get("kind") == "checkpoint" and not pb.get("reverted"):
                                if pb.get("stale_reason"):
                                    pb["stale_reason"] = ""
                                    if prev_i < len(self._row_widgets):
                                        update_timeline_row(self._row_widgets[prev_i], pb, self._feed_width())
                                break
                        self._append_block({"kind": "sys", "text": "已核实撤回本轮 %d 步版图改动" % undone})
                    elif res.get("ok") and undone == req_steps and undone > 0 and (st == "forced_unverified" or not stack_verified or not turn_reverted):
                        # Forced undo on unverified stack: report actual steps honestly WITHOUT marking this card reverted
                        # or re-enabling earlier cards (because the popped transaction may have been a manual edit!).
                        warn_txt = str(
                            res.get("warning")
                            or ("已按手工确认执行 %d 步撤销，但无法核实所撤事务是否属于本轮（未标为已撤回，请核对画布）。" % undone)
                        )
                        self._append_block({"kind": "sys", "text": warn_txt})
                    elif st in (
                        "blocked_unverified_stack",
                        "blocked_canvas_changed",
                        "blocked_interleaved_edit",
                        "blocked_transaction_mismatch",
                    ) and res.get("requiresConfirm") and not forced:
                        # Pause automatic undo when stack ownership or canvas geometry cannot be verified; offer manual confirmation
                        confirmed = False
                        try:
                            yes_btn = qt_enum(pya.QMessageBox, "StandardButton", "Yes", 0x00004000)
                            no_btn = qt_enum(pya.QMessageBox, "StandardButton", "No", 0x00010000)
                            if hasattr(pya, "QMessageBox") and hasattr(pya.QMessageBox, "question"):
                                ans = pya.QMessageBox.question(
                                    self,
                                    "无法核实撤销栈顶归属",
                                    "%s\n\n是否仍要按 %d 步强制执行撤回？（若不确定，请选择「否」并在 KLayout 中用 Ctrl+Z 手工核对）"
                                    % (str(res.get("error") or "宿主未返回可核验的事务或几何状态"), req_steps),
                                    yes_btn | no_btn,
                                    no_btn,
                                )
                                confirmed = ans == yes_btn
                        except Exception:
                            confirmed = False
                        if confirmed:
                            self.client.revert_turn(
                                req_steps,
                                lambda m: _done(m, forced=True),
                                turn_id=turn_id,
                                layout_path=layout_p,
                                doc_id=doc_id,
                                expected_undo_label=exp_label,
                                force=True,
                            )
                        else:
                            err_txt = str(res.get("error") or "无法核实栈顶事务归属，已暂停自动撤回。")
                            self._append_block({"kind": "error", "text": "已暂停撤回：%s" % err_txt, "retry": False})
                    else:
                        if st.startswith("blocked_") and st not in (
                            "blocked_unverified_stack",
                            "blocked_canvas_changed",
                            "blocked_interleaved_edit",
                            "blocked_transaction_mismatch",
                        ):
                            b["stale_reason"] = str(res.get("error") or "该轮已不在撤销栈顶")
                            if i < len(self._row_widgets):
                                update_timeline_row(self._row_widgets[i], b, self._feed_width())
                        err_txt = str(res.get("error") or ("撤回未完成（实际 %d/%d 步）" % (undone, req_steps)))
                        progress_tag = "%d/%d" % (undone, req_steps)
                        undone_confirmed = res.get("undoneConfirmed", True) is not False and str(res.get("canvasState") or "") != "unknown"
                        if undone_confirmed and undone > 0 and progress_tag not in err_txt and ("净撤回 %d 步" % undone) not in err_txt:
                            err_txt = "已累计执行 %s 步，请先核对画布避免重复撤回；%s" % (progress_tag, err_txt)
                        self._append_block({"kind": "error", "text": "撤回未完成：%s" % err_txt, "retry": False})

                self.client.revert_turn(
                    steps,
                    _done,
                    turn_id=turn_id,
                    layout_path=layout_p,
                    doc_id=doc_id,
                    expected_undo_label=exp_label,
                )
                return

    def _show_feed(self) -> None:
        if not self._has_messages:
            self._has_messages = True
            self.stage.setCurrentWidget(self.feed)
            try:
                self.feed.sync_inner_width()
            except Exception:
                pass

    def _feed_width(self) -> int:
        vp = self.feed.viewport() if callable(getattr(self.feed, "viewport", None)) else self.feed
        w = int(qt_get(vp, "width", 0) or 0)
        if w < 180:
            w = int(qt_get(self, "width", 380) or 380) - 18
        return max(200, w)

    def _on_feed_resized(self, width: int) -> None:
        if abs(int(width) - self._last_feed_w) < 4:
            return
        self._last_feed_w = int(width)
        if self._reflow_timer is not None:
            self._reflow_timer.start(45)

    def _reflow_timeline(self, *_args) -> None:
        try:
            w = self.feed.sync_inner_width()
        except Exception:
            w = self._feed_width()
        for idx, blk in enumerate(self._blocks):
            if idx < len(self._row_widgets):
                update_timeline_row(self._row_widgets[idx], blk, w)
        if self._stick_bottom:
            self._schedule_scroll()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            w = self.feed.sync_inner_width()
            self._on_feed_resized(w)
        except Exception:
            pass

    def _clear_feed_rows(self) -> None:
        self._clear_layout(self._feed_layout)
        self._row_widgets = []
        self._feed_layout.addStretch(1)

    def _append_block(self, block: dict[str, Any]) -> dict[str, Any]:
        self._show_feed()
        if "id" not in block:
            block["id"] = self._next_id(str(block.get("kind") or "b"))
        self._blocks.append(block)
        w = self._feed_width()
        try:
            self.feed.sync_inner_width()
        except Exception:
            pass
        row = build_timeline_row(self.feed_inner, block, self._callbacks(), max_width=w)
        idx = max(0, int(self._feed_layout.count()) - 1)
        self._feed_layout.insertWidget(idx, row["widget"])
        self._row_widgets.append(row)
        self._schedule_scroll()
        return block

    def _schedule_render(self) -> None:
        if self._render_timer is not None and not qt_get(self._render_timer, "isActive", False):
            self._render_timer.start(35)

    def _flush_render(self, *_args) -> None:
        w = self._feed_width()
        if self._blocks and self._row_widgets:
            for idx in range(max(0, len(self._blocks) - 3), len(self._blocks)):
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], self._blocks[idx], w)
        self._schedule_scroll()

    def _feed_bar(self):
        return qt_get(self.feed, "verticalScrollBar", None)

    def _bind_scroll(self) -> None:
        bar = self._feed_bar()
        if bar is None:
            return
        try:
            bar.valueChanged += self._on_scroll_value
            bar.rangeChanged += self._on_scroll_range
        except Exception:
            pass

    def _on_scroll_value(self, *_args) -> None:
        if self._scrolling_us:
            return
        bar = self._feed_bar()
        if bar is None:
            return
        val = int(qt_get(bar, "value", 0) or 0)
        mx = int(qt_get(bar, "maximum", 0) or 0)
        self._stick_bottom = mx <= 0 or val >= mx - 36

    def _on_scroll_range(self, *_args) -> None:
        if self._stick_bottom:
            self._scroll_feed_now()

    def _schedule_scroll(self) -> None:
        if self._stick_bottom and self._scroll_timer is not None:
            self._scroll_timer.start(25)

    def _scroll_feed_now(self, *_args) -> None:
        if self._scrolling_us or not self._stick_bottom:
            return
        self._scrolling_us = True
        try:
            bar = self._feed_bar()
            if bar is not None:
                bar.setValue(int(qt_get(bar, "maximum", 0) or 0))
        except Exception:
            pass
        finally:
            self._scrolling_us = False

    def shutdown(self) -> None:
        for t in (self._render_timer, self._scroll_timer, self._reflow_timer, self._sel_timer):
            if t is not None:
                try:
                    t.stop()
                except Exception:
                    pass
        try:
            self.client.stop()
        except Exception:
            pass

    # --- ACP Event Dispatch ---

    def _on_permission_answer(self, option_id: str) -> None:
        self.perm_card.setVisible(False)
        self.client.answer_permission(option_id)

    def _on_ask_user_answer(self, selected: list[str], answer: str, cancelled: bool) -> None:
        self.ask_card.setVisible(False)
        self.client.answer_ask_user(selected, answer, cancelled=cancelled)

    def _close_open_thought(self, elapsed_ms: int = 0) -> None:
        for idx in range(len(self._blocks) - 1, -1, -1):
            blk = self._blocks[idx]
            if blk.get("kind") == "user":
                break
            if blk.get("kind") == "thought" and blk.get("streaming"):
                blk["streaming"] = False
                blk["expanded"] = False  # Auto-collapse finished thinking cleanly!
                if elapsed_ms > 0:
                    blk["elapsedMs"] = elapsed_ms
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                break

    def _close_open_agent_bubbles(self) -> None:
        self._agent_open = False
        for idx in range(len(self._blocks) - 1, -1, -1):
            blk = self._blocks[idx]
            if blk.get("kind") == "user":
                break
            if blk.get("kind") == "agent" and blk.get("streaming"):
                blk["streaming"] = False
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())

    def _upsert_tool_event(self, payload: dict[str, Any]) -> None:
        self._close_open_agent_bubbles()
        call_id = str(payload.get("toolCallId") or "")
        gid = str(payload.get("groupId") or "")
        title = str(payload.get("title") or payload.get("name") or "工具")
        status = str(payload.get("status") or "pending")
        summary = str(payload.get("summary") or "")
        detail = str(payload.get("detail") or "")
        args_prev = str(payload.get("argsPreview") or "")
        elapsed_ms = int(payload.get("elapsedMs") or 0)

        # 1. Try to update an existing tool item by call_id
        for idx in range(len(self._blocks) - 1, -1, -1):
            blk = self._blocks[idx]
            if blk.get("kind") == "user":
                break
            if blk.get("kind") == "tool_group":
                for item in blk.get("items") or []:
                    if call_id and item.get("callId") == call_id:
                        item["status"] = status
                        if title and title != "工具":
                            item["title"] = title
                        if summary:
                            item["summary"] = summary
                        if detail:
                            item["detail"] = detail
                        if elapsed_ms:
                            item["elapsedMs"] = elapsed_ms
                        if idx < len(self._row_widgets):
                            update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                        self._schedule_scroll()
                        return

        new_item = {
            "callId": call_id,
            "title": title,
            "status": status,
            "summary": summary,
            "detail": detail,
            "argsPreview": args_prev,
            "elapsedMs": elapsed_ms,
        }

        # 2. If sharing groupId with the immediately preceding tool_group, aggregate into it!
        if gid and self._blocks and self._blocks[-1].get("kind") == "tool_group" and self._blocks[-1].get("groupId") == gid:
            self._blocks[-1]["items"].append(new_item)
            idx = len(self._blocks) - 1
            if idx < len(self._row_widgets):
                update_timeline_row(self._row_widgets[idx], self._blocks[idx], self._feed_width())
            self._schedule_scroll()
            return

        self._append_block(
            {
                "kind": "tool_group",
                "groupId": gid,
                "expanded": False,
                "items": [new_item],
            }
        )

    def _upsert_plan_event(self, payload: dict[str, Any]) -> None:
        steps = payload.get("steps") or []
        summary = str(payload.get("summary") or "设计施工计划")
        for idx in range(len(self._blocks) - 1, -1, -1):
            blk = self._blocks[idx]
            if blk.get("kind") == "user":
                break
            if blk.get("kind") == "plan":
                blk["steps"] = steps
                if summary:
                    blk["summary"] = summary
                if idx < len(self._row_widgets):
                    update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                self._schedule_scroll()
                return
        self._append_block({"kind": "plan", "summary": summary, "steps": steps, "expanded": True})

    def _restore_transcript(self) -> None:
        if self._blocks:
            return
        try:
            from agent_core.session_store import SessionStore

            turns = SessionStore(
                _pya_layout_path() or self.client.layout_path,
                doc_id=getattr(self.client, "doc_id", "") or None,
            ).display_turns(24)
        except Exception:
            return
        if not turns:
            return
        for item in turns:
            kind = item.get("kind")
            if kind == "tool":
                self._append_block(
                    {
                        "kind": "tool_group",
                        "groupId": item.get("groupId") or "",
                        "expanded": False,
                        "items": [
                            {
                                "callId": "",
                                "title": item.get("title") or "工具",
                                "status": item.get("status") or "completed",
                                "summary": item.get("summary") or "",
                                "detail": item.get("detail") or "",
                                "elapsedMs": item.get("elapsedMs") or 0,
                            }
                        ],
                    }
                )
            else:
                self._append_block(dict(item, streaming=False))
        self._append_block({"kind": "sys", "text": "已恢复本图近期对话"})

    def _on_client_event(self, kind: str, payload: Any) -> None:
        if kind == "status":
            txt = str(payload or "")
            if txt == "未连接":
                self._set_status("未连接", "#9CA3AF")
            elif not self._working:
                self._set_status(
                    ("已连接 · %s" % self._model_label()) if txt.startswith("已连接") else txt,
                    "#15803D" if txt.startswith("已连接") else "#D97706",
                )
            return

        if kind == "ready":
            self._poll_canvas_context(force_sync=True)
            self._restore_transcript()
            if self._pending_prompt:
                p, a = self._pending_prompt, self._pending_attachments
                self._pending_prompt = None
                self._pending_attachments = None
                self._set_working(True)
                self.client.send_prompt(p, attachments=a)
            elif not self._working:
                self._set_status("已连接 · %s" % self._model_label(), "#15803D")
            return

        if kind == "agent_thought":
            self._close_open_agent_bubbles()
            piece = str(payload or "")
            if self._blocks and self._blocks[-1].get("kind") == "thought" and self._blocks[-1].get("streaming"):
                self._blocks[-1]["text"] += piece
                self._schedule_render()
            else:
                self._append_block({"kind": "thought", "text": piece, "streaming": True, "expanded": False})
            return

        if kind == "thought_done":
            elapsed = int((payload or {}).get("elapsedMs") or 0) if isinstance(payload, dict) else 0
            self._close_open_thought(elapsed_ms=elapsed)
            return

        if kind == "agent_text":
            self._close_open_thought()
            piece = str(payload or "")
            if self._agent_open and self._blocks and self._blocks[-1].get("kind") == "agent":
                self._blocks[-1]["text"] += piece
                self._blocks[-1]["streaming"] = True
                self._schedule_render()
            else:
                self._agent_open = True
                self._append_block(
                    {"kind": "agent", "text": piece, "streaming": True, "model": self._model_label()}
                )
            return

        if kind == "plan_update" and isinstance(payload, dict):
            self._upsert_plan_event(payload)
            return

        if kind in ("tool", "tool_update") and isinstance(payload, dict):
            self._upsert_tool_event(payload)
            return

        if kind == "status_notice" and isinstance(payload, dict):
            if self._working and payload.get("text"):
                self._set_status(str(payload["text"]), "#2563EB")
            return

        if kind == "permission" and isinstance(payload, dict):
            self.perm_card.show_request(payload)
            self._set_status("等待审批确认", "#D97706")
            return

        if kind == "permission_clear":
            self.perm_card.setVisible(False)
            if self._working:
                self._set_status("正在执行…", "#2563EB")
            return

        if kind == "ask_user" and isinstance(payload, dict):
            self.ask_card.show_question(payload)
            self._set_status("等待你确认参数", "#2563EB")
            return

        if kind == "ask_user_clear":
            self.ask_card.setVisible(False)
            if self._working:
                self._set_status("正在执行…", "#2563EB")
            return

        if kind == "turn_checkpoint" and isinstance(payload, dict):
            self._agent_open = False
            # Any earlier un-reverted checkpoint is no longer at the top of KLayout's linear undo stack!
            if int(payload.get("writes_count") or 0) > 0 or int(payload.get("undo_steps") or 0) > 0:
                for prev_i, pb in enumerate(self._blocks):
                    if pb.get("kind") == "checkpoint" and not pb.get("reverted") and not pb.get("stale_reason"):
                        pb["stale_reason"] = "之后已有更新改动，请先从最新轮次依次撤回"
                        if prev_i < len(self._row_widgets):
                            update_timeline_row(self._row_widgets[prev_i], pb, self._feed_width())
            self._append_block({"kind": "checkpoint", **payload})
            return

        if kind == "usage" and isinstance(payload, dict):
            self._turn_tokens = payload
            return

        if kind == "memory_used" and isinstance(payload, dict):
            items = payload.get("items") or []
            if items:
                self._append_block({"kind": "memory_used", "expanded": False, "items": items})
            return

        if kind == "drc_clusters" and isinstance(payload, dict):
            clusters = payload.get("clusters") or []
            if clusters:
                self._append_block(
                    {
                        "kind": "drc_clusters",
                        "totalViolations": int(payload.get("totalViolations") or len(clusters)),
                        "totalClusters": int(payload.get("totalClusters") or len(clusters)),
                        "shownClusters": int(payload.get("shownClusters") or len(clusters)),
                        "countIsLowerBound": bool(payload.get("countIsLowerBound", False)),
                        "unverifiedSubcategories": bool(payload.get("unverifiedSubcategories", False)),
                        "clustersIsLowerBound": bool(payload.get("clustersIsLowerBound", False)),
                        "clusters": clusters,
                    }
                )
            return

        if kind in ("memory_proposal", "skill_proposal", "moved_project_notice") and isinstance(payload, dict):
            self.memory_bar.enqueue(kind, payload)
            return

        if kind == "stop":
            self._close_open_thought()
            self._close_open_agent_bubbles()
            self.perm_card.setVisible(False)
            self.ask_card.setVisible(False)
            self._agent_open = False
            elapsed = max(0.0, time.monotonic() - self._turn_started) if self._turn_started else 0.0
            self._turn_started = None
            clock = format_clock()
            dur = format_elapsed(elapsed)
            toks = format_token_count(self._turn_tokens)
            for idx in range(len(self._blocks) - 1, -1, -1):
                blk = self._blocks[idx]
                if blk.get("kind") == "user":
                    break
                if blk.get("kind") == "agent":
                    blk["streaming"] = False
                    blk["ended"] = clock
                    blk["elapsed"] = dur
                    blk["tokens"] = toks
                    if idx < len(self._row_widgets):
                        update_timeline_row(self._row_widgets[idx], blk, self._feed_width())
                    break
            if str(payload) == "cancelled":
                self._append_block({"kind": "sys", "text": "已停止本轮执行"})
            self._set_working(False)
            self._schedule_scroll()
            return

        if kind == "error":
            self._close_open_thought()
            self._close_open_agent_bubbles()
            self.perm_card.setVisible(False)
            self.ask_card.setVisible(False)
            self._set_working(False)
            self._set_status("执行出错", "#DC2626")
            self._append_block({"kind": "error", "text": str(payload or "未知错误"), "retry": bool(self._last_payload)})
            return


class AgentDock(pya.QDockWidget):
    def __init__(self, parent=None) -> None:
        super().__init__("Agent", parent)
        self.setObjectName("agent_for_klayout_channel")
        areas = qt_enum(pya.Qt, "DockWidgetArea", "LeftDockWidgetArea", 1) | qt_enum(
            pya.Qt, "DockWidgetArea", "RightDockWidgetArea", 2
        )
        try:
            self.setAllowedAreas(areas)
        except Exception:
            pass
        self.panel = AgentChannelWidget(self)
        self.setWidget(self.panel)
        try:
            self.setMinimumWidth(340)
        except Exception:
            pass


def _find_docks(mw) -> list:
    widgets = []
    try:
        widgets.extend(list(pya.QApplication.instance().allWidgets()))
    except Exception:
        pass
    seen = set()
    out = []
    for w in widgets:
        if id(w) in seen:
            continue
        seen.add(id(w))
        name = str(qt_get(w, "objectName", "") or "")
        panel_obj = getattr(w, "panel", None)
        is_our_panel = panel_obj is not None and type(panel_obj).__name__ == "AgentChannelWidget"
        if name == "agent_for_klayout_channel" or is_our_panel:
            out.append(w)
    return out


def _place_layout(mw, dock) -> None:
    right = qt_enum(pya.Qt, "DockWidgetArea", "RightDockWidgetArea", 2)
    left = qt_enum(pya.Qt, "DockWidgetArea", "LeftDockWidgetArea", 1)
    vertical = qt_enum(pya.Qt, "Orientation", "Vertical", 2)
    horizontal = qt_enum(pya.Qt, "Orientation", "Horizontal", 1)
    try:
        mw.addDockWidget(right, dock)
    except Exception:
        pass
    # Keep Layers / Layer Toolbox neatly docked on the left so Agent gets full right height
    named = {}
    try:
        for w in pya.QApplication.instance().allWidgets():
            oname = str(qt_get(w, "objectName", "") or "")
            if oname in ("lp_dock_widget", "lt_dock_widget", "hp_dock_widget"):
                named[oname] = w
    except Exception:
        pass
    layers = named.get("lp_dock_widget")
    toolbox = named.get("lt_dock_widget")
    cells = named.get("hp_dock_widget")
    if layers is not None:
        try:
            mw.addDockWidget(left, layers)
            if cells is not None:
                mw.splitDockWidget(cells, layers, vertical)
        except Exception:
            pass
    if toolbox is not None and layers is not None:
        try:
            mw.addDockWidget(left, toolbox)
            mw.tabifyDockWidget(layers, toolbox)
            layers.raise_()
        except Exception:
            pass
    try:
        mw.resizeDocks([dock], [420], horizontal)
    except Exception:
        pass
    dock.show()
    dock.raise_()


def _install_toolbar(mw, dock) -> None:
    menu = mw.menu()
    item_id = "agent_channel_toggle"
    try:
        menu.delete_item("@toolbar.%s" % item_id)
    except Exception:
        pass
    action = pya.Action()
    action.title = "Agent"
    action.icon_text = "Agent"
    action.tool_tip = "显示或隐藏 KLayout Vertical Agent 侧栏"
    action.on_triggered = lambda *_a: dock.setVisible(not bool(dock.isVisible()))
    menu.insert_item("@toolbar.end", item_id, action)


def start() -> None:
    try:
        log_host_version()
    except Exception:
        pass
    app = pya.Application.instance()
    mw = app.main_window() if app is not None else None
    if mw is None:
        t = pya.QTimer()
        t.setSingleShot(True)
        t.timeout += lambda *_a: start()
        _HOLD["timers"].append(t)
        t.start(400)
        return

    existing = _find_docks(mw)
    for old in existing[1:]:
        try:
            old.panel.client.stop()
            mw.removeDockWidget(old)
            old.deleteLater()
        except Exception:
            pass

    if existing:
        dock = existing[0]
        try:
            dock.panel.shutdown()
        except Exception:
            pass
        dock.panel = AgentChannelWidget(dock)
        dock.setWidget(dock.panel)
        dock.setWindowTitle("Agent")
    else:
        dock = AgentDock(mw)

    _HOLD["dock"] = dock
    _place_layout(mw, dock)
    _install_toolbar(mw, dock)

    t = pya.QTimer()
    t.setSingleShot(True)
    t.timeout += lambda *_a: dock.panel._connect()
    _HOLD["timers"].append(t)
    t.start(600)
    print("[agent-channel] v3 dock ready")


def stop() -> None:
    dock = _HOLD.get("dock")
    if dock is None:
        return
    try:
        dock.panel.shutdown()
    except Exception:
        pass
    try:
        mw = pya.Application.instance().main_window()
        if mw is not None:
            mw.removeDockWidget(dock)
    except Exception:
        pass
    _HOLD["dock"] = None
