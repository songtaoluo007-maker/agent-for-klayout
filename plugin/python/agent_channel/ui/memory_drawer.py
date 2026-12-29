"""4-Tab Glass-Box Memory & Local Storage Governance Dialog (v4).

Works both live over ACP `memory/*` RPC and offline via direct local `MemoryStore`
fallback so designers can inspect, edit, export, or purge memory at any time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

import pya

from .theme import CHAT_FONT_QSS, chat_qfont, enable_radius, plain_label, qt_enum, qt_get, set_responsive_width

DRAWER_QSS = """
QDialog#memoryDrawer {
  background: #F7F6F2;
  color: #18181B;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  font-size: 13px;
}
QTabWidget#memTabs::pane {
  border: 1px solid #E2DFD6;
  border-radius: 10px;
  background: #FAF9F6;
  padding: 6px;
}
QTabBar::tab {
  background: #ECEAE3;
  color: #52525B;
  border: 1px solid #E2DFD6;
  border-bottom: none;
  border-top-left-radius: 8px;
  border-top-right-radius: 8px;
  padding: 6px 12px;
  margin-right: 4px;
  font-size: 12px;
}
QTabBar::tab:selected {
  background: #FAF9F6;
  color: #18181B;
  font-weight: 600;
}
QFrame#memItemCard {
  background: #FFFFFF;
  border: 1px solid #E5E2D9;
  border-radius: 10px;
}
QFrame#memItemCard QLabel { border: none; background: transparent; }
QFrame#memFormBox {
  background: #F3F1EB;
  border: 1px solid #E2DFD6;
  border-radius: 10px;
}
QFrame#memFormBox QLabel { border: none; background: transparent; }
QFrame#memStatCard {
  background: #FFFFFF;
  border: 1px solid #E5E2D9;
  border-radius: 10px;
}
QFrame#memStatCard QLabel { border: none; background: transparent; }
QLineEdit, QPlainTextEdit, QComboBox {
  background: #FFFFFF;
  border: 1px solid #DCD8CE;
  border-radius: 7px;
  padding: 4px 8px;
  color: #18181B;
  font-size: 12px;
}
QPushButton#memPrimaryBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: 1px solid #2563EB;
  border-radius: 7px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
}
QPushButton#memPrimaryBtn:hover { background: #1D4ED8; border-color: #1D4ED8; }
QPushButton#memGhostBtn {
  background: #FFFFFF;
  color: #3F3F46;
  border: 1px solid #DCD8CE;
  border-radius: 7px;
  padding: 4px 10px;
  font-size: 12px;
}
QPushButton#memGhostBtn:hover { background: #F1EFE8; }
QPushButton#memDangerBtn {
  background: #FEF2F2;
  color: #B91C1C;
  border: 1px solid #FECACA;
  border-radius: 7px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 600;
}
QPushButton#memDangerBtn:hover { background: #FEE2E2; }
"""


def _fmt_bytes(num: int) -> str:
    n = float(max(0, int(num or 0)))
    if n < 1024:
        return "%d B" % int(n)
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / (1024.0 * 1024.0))


def _clear_lay(lay) -> None:
    if lay is None:
        return
    while True:
        try:
            cnt = int(lay.count())
        except Exception:
            break
        if cnt <= 0:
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


def _make_card(parent, name: str, css: str) -> Any:
    fr = pya.QFrame(parent)
    fr.setObjectName(name)
    enable_radius(fr, css)
    set_responsive_width(fr)
    no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
    try:
        fr.setFrameShape(no_frame)
    except Exception:
        pass
    return fr


def _inline_label(label, css: str = "", px: int = 12) -> None:
    """Plain borderless QLabel preserving natural horizontal width inside QHBoxLayout."""
    no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
    try:
        label.setFrameShape(no_frame)
        label.setLineWidth(0)
        label.setFont(chat_qfont(px))
    except Exception:
        pass
    base = "QLabel { border: none; }"
    try:
        label.setStyleSheet((base + " " + css) if css else base)
    except Exception:
        pass


def _exec_dialog(dlg) -> int:
    try:
        return int(dlg.exec_())
    except Exception:
        try:
            return int(dlg.exec())
        except Exception:
            return 0


def _ask_yes_no(parent, title: str, text: str) -> bool:
    yes_btn = qt_enum(pya.QMessageBox, "StandardButton", "Yes", 0x00004000)
    no_btn = qt_enum(pya.QMessageBox, "StandardButton", "No", 0x00010000)
    try:
        res = pya.QMessageBox.question(parent, title, text, yes_btn | no_btn, no_btn)
        return res == yes_btn
    except Exception:
        try:
            res = pya.QMessageBox.question(parent, title, text)
            return res == yes_btn
        except Exception:
            return False


class MemoryDrawerDialog(pya.QDialog):
    """Glass-box 4-Tab dialog for browsing, editing, exporting, and governing Agent memories."""

    def __init__(self, parent, client, *, current_layout_path: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("memoryDrawer")
        self.setWindowTitle("记忆与本地数据治理 — KLayout Vertical Agent v5")
        self.setStyleSheet(DRAWER_QSS)
        try:
            self.setFont(chat_qfont(13))
            self.resize(680, 560)
            self.setMinimumWidth(520)
            self.setMinimumHeight(440)
        except Exception:
            pass

        self.client = client
        self._layout_path = current_layout_path
        self._state: dict[str, Any] = {
            "entries": [],
            "techProfiles": [],
            "currentTechId": "",
            "currentTechLabel": "",
            "projectId": "",
            "skills": [],
            "settings": {"learning_enabled": True, "require_confirmation": True},
            "storage": {},
        }
        self._selected_tech_id = ""
        self._latest_rescan_ingest: Optional[dict[str, Any]] = None
        self._vision_options: list[dict[str, Any]] = []
        self._syncing_controls = False

        self._build_ui()
        self._refresh_all()

    # --- Dual-path Backend Dispatch (Live ACP RPC or Offline Direct MemoryStore) ---

    def _call_backend(self, action: str, params: Optional[dict[str, Any]], on_done: Callable[[dict[str, Any]], None]) -> None:
        req = dict(params or {})

        def _on_rpc(msg: dict) -> None:
            res = msg.get("result") if isinstance(msg, dict) and isinstance(msg.get("result"), dict) else {"ok": False}
            on_done(res)

        if self.client is not None and self.client.memory_call(action, req, _on_rpc):
            return

        # Offline direct fallback when Agent subprocess isn't started yet
        try:
            from agent_core.memory.schema import SCOPE_GLOBAL, SCOPE_PROJECT, SCOPE_TECH, STATE_CONFIRMED
            from agent_core.memory.store import MemoryStore
            from agent_core.session_store import SessionStore

            sstore = SessionStore(self._layout_path or "")
            mstore = MemoryStore(sstore.root)
            if action == "list":
                tid = str(req.get("techId") or self._selected_tech_id or "")
                entries = [e.to_dict() for e in mstore.all_entries(include_inactive=True)]
                entries.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
                on_done(
                    {
                        "ok": True,
                        "entries": entries,
                        "techProfiles": mstore.list_tech_profiles(),
                        "techIngest": mstore.load_tech_ingest(tid),
                        "currentTechId": tid,
                        "currentTechLabel": "",
                        "projectId": sstore.project_id,
                        "skills": mstore.list_custom_skills(tech_id=tid),
                        "settings": mstore.load_settings(),
                        "storage": mstore.storage_stats(),
                    }
                )
            elif action == "confirm":
                upd = mstore.confirm_entry(
                    str(req.get("id") or ""),
                    new_scope=req.get("scope"),
                    new_scope_id=req.get("scopeId"),
                )
                on_done({"ok": upd is not None, "entry": upd.to_dict() if upd else None})
            elif action == "upsert":
                sc = str(req.get("scope") or SCOPE_GLOBAL)
                sid = "global" if sc == SCOPE_GLOBAL else str(req.get("scopeId") or (sstore.project_id if sc == SCOPE_PROJECT else "default"))
                e, _ = mstore.upsert_entry(
                    kind=str(req.get("kind") or "preference"),
                    scope=sc,
                    scope_id=sid,
                    title=str(req.get("title") or ""),
                    content=str(req.get("content") or ""),
                    tags=list(req.get("tags") or []),
                    provenance="user_stated",
                    initial_state=STATE_CONFIRMED,
                )
                on_done({"ok": True, "entry": e.to_dict()})
            elif action == "set_state":
                ok = mstore.set_entry_state(
                    str(req.get("id") or ""),
                    str(req.get("state") or "discarded"),
                    mark_harmful=bool(req.get("markHarmful", False)),
                )
                on_done({"ok": ok})
            elif action == "delete":
                on_done({"ok": mstore.delete_entry(str(req.get("id") or ""))})
            elif action == "rename_tech":
                on_done({"ok": mstore.rename_tech_label(str(req.get("techId") or ""), str(req.get("label") or ""))})
            elif action == "save_skill":
                p = mstore.save_skill_markdown(
                    scope=str(req.get("scope") or SCOPE_GLOBAL),
                    scope_id=str(req.get("scopeId") or "global"),
                    slug=str(req.get("slug") or "custom_skill"),
                    title=str(req.get("title") or "自定义技能"),
                    markdown_body=str(req.get("markdownBody") or ""),
                )
                on_done({"ok": True, "path": str(p)})
            elif action == "settings":
                cur = mstore.save_settings(req["patch"]) if isinstance(req.get("patch"), dict) else mstore.load_settings()
                on_done({"ok": True, "settings": cur})
            elif action == "clear_paste":
                res = mstore.clear_paste_cache()
                on_done({"ok": True, **res, "storage": mstore.storage_stats()})
            elif action == "purge":
                res = mstore.purge_sensitive_history(
                    include_projects=bool(req.get("includeProjects", True)),
                    include_paste=bool(req.get("includePaste", True)),
                    include_tech=bool(req.get("includeTech", False)),
                )
                on_done({**res, "storage": mstore.storage_stats()})
            elif action == "export":
                on_done(mstore.export_memory_bundle(Path(str(req.get("path") or ""))))
            elif action == "import":
                on_done(mstore.import_memory_bundle(Path(str(req.get("path") or ""))))
            elif action == "export_team_pack":
                tid = str(req.get("techId") or self._selected_tech_id or "")
                on_done(mstore.export_team_tech_pack(tid, Path(str(req.get("path") or ""))))
            elif action == "import_team_pack":
                on_done(
                    mstore.import_team_tech_pack(
                        Path(str(req.get("path") or "")),
                        target_tech_id=str(req.get("targetTechId") or ""),
                    )
                )
            elif action == "init_team_dir":
                from agent_core.memory.store import scaffold_project_team_dir

                tid = str(req.get("techId") or self._selected_tech_id or "")
                entries_payload = [
                    {"title": e.title, "content": e.content}
                    for e in (mstore.list_entries(scope=SCOPE_TECH, scope_id=tid) if tid else [])
                    if e.state == STATE_CONFIRMED
                ]
                on_done(
                    scaffold_project_team_dir(
                        Path(str(req.get("projectDir") or "")),
                        label=str(req.get("label") or ""),
                        tech_entries=entries_payload,
                        overwrite=bool(req.get("overwrite", False)),
                    )
                )
            elif action == "rescan_tech":
                from agent_core.knowledge.tech_ingest import discover_and_ingest_tech

                tid = str(req.get("techId") or self._selected_tech_id or "")
                ingested = discover_and_ingest_tech(layout_path=self._layout_path or "")
                if not tid and ingested.get("layers"):
                    synth_info = {
                        "dbu": float((ingested.get("tech_meta") or {}).get("dbu") or 0.001),
                        "layers": list((ingested.get("layers") or {}).keys()),
                    }
                    tinfo = mstore.register_tech_context(synth_info, layout_path=self._layout_path or "")
                    tid = str(tinfo.get("tech_id") or "")
                    tname = str((ingested.get("tech_meta") or {}).get("name") or "").strip()
                    cur_lbl = str(tinfo.get("label") or "")
                    if tid and tname and (tinfo.get("created") or cur_lbl.startswith("自动工艺")):
                        mstore.rename_tech_label(tid, tname)
                if tid and (ingested.get("layers") or ingested.get("rules")):
                    mstore.save_tech_ingest(tid, ingested)
                on_done({"ok": True, "techId": tid, "techIngest": ingested})
            elif action == "rebuild_index":
                on_done({"ok": True, "indexed": mstore.rebuild_index()})
            else:
                on_done({"ok": False, "error": "unsupported action"})
        except Exception as exc:
            on_done({"ok": False, "error": str(exc)})

    # --- UI Layout ---

    def _build_ui(self) -> None:
        root = pya.QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = pya.QHBoxLayout()
        title_lbl = pya.QLabel("玻璃盒记忆与本地数据治理", self)
        _inline_label(title_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=16)
        self.status_lbl = pya.QLabel("", self)
        plain_label(self.status_lbl, "QLabel { color:#15803D; background:transparent; }", px=12)
        btn_refresh = pya.QPushButton("刷新", self)
        btn_refresh.setObjectName("memGhostBtn")
        btn_refresh.clicked += lambda *_a: self._refresh_all()
        head.addWidget(title_lbl)
        head.addWidget(self.status_lbl, 1)
        head.addWidget(btn_refresh)
        root.addLayout(head)

        self.tabs = pya.QTabWidget(self)
        self.tabs.setObjectName("memTabs")
        self.tabs.addTab(self._build_global_tab(), "话语与偏好")
        self.tabs.addTab(self._build_tech_tab(), "工艺与避坑")
        self.tabs.addTab(self._build_skills_tab(), "专属技能")
        self.tabs.addTab(self._build_storage_tab(), "硬盘与隐私治理")
        root.addWidget(self.tabs, 1)

        foot = pya.QHBoxLayout()
        foot.addStretch(1)
        btn_close = pya.QPushButton("关闭", self)
        btn_close.setObjectName("memGhostBtn")
        btn_close.clicked += lambda *_a: self.close()
        foot.addWidget(btn_close)
        root.addLayout(foot)

    def _make_scroll_list(self, parent) -> tuple[Any, Any, Any]:
        sc = pya.QScrollArea(parent)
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
        inner.setObjectName("memScrollInner")
        inner.setStyleSheet("QWidget#memScrollInner { background:transparent; }")
        lay = pya.QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 4, 4)
        lay.setSpacing(8)
        lay.addStretch(1)
        sc.setWidget(inner)
        return sc, inner, lay

    def _build_global_tab(self) -> Any:
        w = pya.QWidget(self)
        lay = pya.QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # Search + quick add form
        top = pya.QHBoxLayout()
        self.global_search = pya.QLineEdit(w)
        self.global_search.setPlaceholderText("搜索全局术语 / 习惯…")
        self.global_search.textChanged += lambda *_a: self._render_global_list()
        top.addWidget(self.global_search, 1)
        lay.addLayout(top)

        form = _make_card(w, "memFormBox", "QFrame#memFormBox { background:#F3F1EB; border:1px solid #E2DFD6; border-radius:10px; }")
        fl = pya.QHBoxLayout(form)
        fl.setContentsMargins(8, 6, 8, 6)
        fl.setSpacing(6)
        self.global_kind = pya.QComboBox(form)
        self.global_kind.addItem("术语", "lexicon")
        self.global_kind.addItem("偏好", "preference")
        self.global_kind.addItem("经验", "lesson")
        self.global_title = pya.QLineEdit(form)
        self.global_title.setPlaceholderText("术语词或简短标题（如：铝垫开窗）")
        self.global_content = pya.QLineEdit(form)
        self.global_content.setPlaceholderText("具体含义或规则（如：74/0 铝层 + 73/0 开窗内缩 5µm）")
        btn_add = pya.QPushButton("添加", form)
        btn_add.setObjectName("memPrimaryBtn")
        btn_add.clicked += self._add_global_entry
        fl.addWidget(self.global_kind, 0)
        fl.addWidget(self.global_title, 1)
        fl.addWidget(self.global_content, 2)
        fl.addWidget(btn_add, 0)
        lay.addWidget(form)

        sc, self._global_inner, self._global_lay = self._make_scroll_list(w)
        lay.addWidget(sc, 1)
        return w

    def _build_tech_tab(self) -> Any:
        w = pya.QWidget(self)
        lay = pya.QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        bar = pya.QHBoxLayout()
        lbl = pya.QLabel("工艺域：", w)
        _inline_label(lbl, "QLabel { color:#52525B; font-weight:600; background:transparent; }", px=12)
        self.tech_combo = pya.QComboBox(w)
        try:
            self.tech_combo.currentIndexChanged += self._on_tech_changed
        except Exception:
            pass
        btn_rename = pya.QPushButton("重命名工艺", w)
        btn_rename.setObjectName("memGhostBtn")
        btn_rename.clicked += self._rename_current_tech
        btn_rescan = pya.QPushButton("扫描 .lyp/.drc", w)
        btn_rescan.setObjectName("memGhostBtn")
        btn_rescan.clicked += self._rescan_current_tech
        bar.addWidget(lbl)
        bar.addWidget(self.tech_combo, 1)
        bar.addWidget(btn_rescan)
        bar.addWidget(btn_rename)
        lay.addLayout(bar)

        team_bar = pya.QHBoxLayout()
        team_bar.setSpacing(6)
        team_hint = pya.QLabel("团队共享（仅含当前工艺层表、已确认避坑规则与工艺技能，绝不含密钥与个人记录）：", w)
        plain_label(team_hint, "QLabel { color:#71717A; background:transparent; }", px=11)
        team_hint.setWordWrap(True)
        btn_exp_team = pya.QPushButton("导出团队工艺包 (.zip)", w)
        btn_exp_team.setObjectName("memGhostBtn")
        btn_exp_team.clicked += self._export_team_pack
        btn_imp_team = pya.QPushButton("导入团队工艺包 (.zip)", w)
        btn_imp_team.setObjectName("memGhostBtn")
        btn_imp_team.clicked += self._import_team_pack
        btn_init_dir = pya.QPushButton("初始化工程规范目录", w)
        btn_init_dir.setObjectName("memGhostBtn")
        btn_init_dir.setToolTip("在团队 Git 工程根目录生成 .klayout-agent/（含 team_rules.md、team_pack.json 与示例技能）")
        btn_init_dir.clicked += self._init_team_project_dir
        team_bar.addWidget(team_hint, 1)
        team_bar.addWidget(btn_exp_team)
        team_bar.addWidget(btn_imp_team)
        team_bar.addWidget(btn_init_dir)
        lay.addLayout(team_bar)

        self.tech_ingest_lbl = pya.QLabel("", w)
        plain_label(self.tech_ingest_lbl, "QLabel { color:#3F3F46; background:#F3F1EB; border:1px solid #E2DFD6; border-radius:8px; padding:6px 10px; }", px=12)
        self.tech_ingest_lbl.setWordWrap(True)
        self.tech_ingest_lbl.hide()
        lay.addWidget(self.tech_ingest_lbl)

        form = _make_card(w, "memFormBox", "QFrame#memFormBox { background:#F3F1EB; border:1px solid #E2DFD6; border-radius:10px; }")
        fl = pya.QHBoxLayout(form)
        fl.setContentsMargins(8, 6, 8, 6)
        fl.setSpacing(6)
        self.tech_kind = pya.QComboBox(form)
        self.tech_kind.addItem("避坑经验", "lesson")
        self.tech_kind.addItem("工艺偏好", "preference")
        self.tech_kind.addItem("工艺术语", "lexicon")
        self.tech_title = pya.QLineEdit(form)
        self.tech_title.setPlaceholderText("标题（如：74/0 铝层过孔包边）")
        self.tech_content = pya.QLineEdit(form)
        self.tech_content.setPlaceholderText("规范或避坑规则（仅在当前工艺生效，绝不串工艺）")
        btn_add = pya.QPushButton("添加到本工艺", form)
        btn_add.setObjectName("memPrimaryBtn")
        btn_add.clicked += self._add_tech_entry
        fl.addWidget(self.tech_kind, 0)
        fl.addWidget(self.tech_title, 1)
        fl.addWidget(self.tech_content, 2)
        fl.addWidget(btn_add, 0)
        lay.addWidget(form)

        sc, self._tech_inner, self._tech_lay = self._make_scroll_list(w)
        lay.addWidget(sc, 1)
        return w

    def _build_skills_tab(self) -> Any:
        w = pya.QWidget(self)
        lay = pya.QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        hint = pya.QLabel("已沉淀的声明式 Markdown 技能会自动进入 load_domain_skill 目录，可跨会话复用。", w)
        plain_label(hint, "QLabel { color:#71717A; background:transparent; }", px=12)
        hint.setWordWrap(True)
        lay.addWidget(hint)

        sc, self._skills_inner, self._skills_lay = self._make_scroll_list(w)
        lay.addWidget(sc, 1)

        form = _make_card(w, "memFormBox", "QFrame#memFormBox { background:#F3F1EB; border:1px solid #E2DFD6; border-radius:10px; }")
        fl = pya.QVBoxLayout(form)
        fl.setContentsMargins(10, 8, 10, 8)
        fl.setSpacing(6)
        r1 = pya.QHBoxLayout()
        self.skill_scope = pya.QComboBox(form)
        self.skill_scope.addItem("全局技能", "global")
        self.skill_scope.addItem("当前工艺技能", "tech")
        self.skill_slug = pya.QLineEdit(form)
        self.skill_slug.setPlaceholderText("英文标识（如 my_gsg_pad）")
        self.skill_title = pya.QLineEdit(form)
        self.skill_title.setPlaceholderText("技能名称（如 我的 GSG 焊盘标准流程）")
        r1.addWidget(self.skill_scope, 0)
        r1.addWidget(self.skill_slug, 1)
        r1.addWidget(self.skill_title, 2)
        self.skill_body = pya.QPlainTextEdit(form)
        self.skill_body.setPlaceholderText("输入步骤与规范（Markdown 格式）…")
        try:
            self.skill_body.setMaximumHeight(92)
        except Exception:
            pass
        r2 = pya.QHBoxLayout()
        r2.addStretch(1)
        btn_save = pya.QPushButton("保存专属技能 (.md)", form)
        btn_save.setObjectName("memPrimaryBtn")
        btn_save.clicked += self._save_custom_skill
        r2.addWidget(btn_save)
        fl.addLayout(r1)
        fl.addWidget(self.skill_body)
        fl.addLayout(r2)
        lay.addWidget(form)
        return w

    def _build_storage_tab(self) -> Any:
        w = pya.QWidget(self)
        lay = pya.QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        # Path + clean reminder
        info_card = _make_card(w, "memStatCard", "QFrame#memStatCard { background:#FFFFFF; border:1px solid #E5E2D9; border-radius:10px; }")
        il = pya.QVBoxLayout(info_card)
        il.setContentsMargins(12, 10, 12, 10)
        il.setSpacing(4)
        self.storage_root_lbl = pya.QLabel("存储位置：读取中…", info_card)
        plain_label(self.storage_root_lbl, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=12)
        self.storage_root_lbl.setWordWrap(True)
        tip = pya.QLabel(
            "硬盘清理提示：本目录默认位于系统盘用户目录下（与版图工程解耦，不污染 GDS 目录）。"
            "清理或重装电脑前，请使用下方「导出个人记忆包」备份；亦可通过环境变量 AGENT_CHANNEL_HOME 迁移至 D 盘。",
            info_card,
        )
        plain_label(tip, "QLabel { color:#71717A; background:transparent; }", px=12)
        tip.setWordWrap(True)
        self.storage_detail_lbl = pya.QLabel("", info_card)
        plain_label(self.storage_detail_lbl, "QLabel { color:#3F3F46; background:transparent; }", px=12)
        self.storage_detail_lbl.setWordWrap(True)
        il.addWidget(self.storage_root_lbl)
        il.addWidget(tip)
        il.addWidget(self.storage_detail_lbl)
        lay.addWidget(info_card)

        # Learning toggles
        opt_card = _make_card(w, "memStatCard", "QFrame#memStatCard { background:#FFFFFF; border:1px solid #E5E2D9; border-radius:10px; }")
        ol = pya.QVBoxLayout(opt_card)
        ol.setContentsMargins(12, 8, 12, 8)
        ol.setSpacing(6)
        self.chk_learning = pya.QCheckBox("启用后台经验学习与流程提炼（安全访问模式下严格离线零出网）", opt_card)
        self.chk_confirm = pya.QCheckBox("隐式学习的新经验需经我点击确认后才生效（推荐，防止记忆污染）", opt_card)
        self.chk_learning.toggled += self._on_settings_toggled
        self.chk_confirm.toggled += self._on_settings_toggled
        ol.addWidget(self.chk_learning)
        ol.addWidget(self.chk_confirm)

        vrow = pya.QHBoxLayout()
        vlbl = pya.QLabel("视觉巡检批评家（Vision Critic）：", opt_card)
        _inline_label(vlbl, "QLabel { color:#3F3F46; background:transparent; }", px=12)
        self.vision_combo = pya.QComboBox(opt_card)
        self._populate_vision_combo()
        try:
            self.vision_combo.currentIndexChanged += self._on_settings_toggled
        except Exception:
            pass
        vrow.addWidget(vlbl)
        vrow.addWidget(self.vision_combo, 1)
        ol.addLayout(vrow)
        lay.addWidget(opt_card)

        # Action buttons
        row1 = pya.QHBoxLayout()
        row1.setSpacing(8)
        btn_paste = pya.QPushButton("清理临时截图缓存 (paste/)", w)
        btn_paste.setObjectName("memGhostBtn")
        btn_paste.clicked += self._clear_paste
        btn_rebuild = pya.QPushButton("重建本地检索索引", w)
        btn_rebuild.setObjectName("memGhostBtn")
        btn_rebuild.clicked += self._rebuild_index
        row1.addWidget(btn_paste)
        row1.addWidget(btn_rebuild)
        row1.addStretch(1)
        lay.addLayout(row1)

        row2 = pya.QHBoxLayout()
        row2.setSpacing(8)
        btn_export = pya.QPushButton("导出个人记忆包 (.zip，不含密钥)", w)
        btn_export.setObjectName("memPrimaryBtn")
        btn_export.clicked += self._export_bundle
        btn_import = pya.QPushButton("导入个人记忆包 (.zip)", w)
        btn_import.setObjectName("memGhostBtn")
        btn_import.clicked += self._import_bundle
        btn_purge = pya.QPushButton("一键涉密清痕", w)
        btn_purge.setObjectName("memDangerBtn")
        btn_purge.clicked += self._purge_sensitive
        row2.addWidget(btn_export)
        row2.addWidget(btn_import)
        row2.addStretch(1)
        row2.addWidget(btn_purge)
        lay.addLayout(row2)
        lay.addStretch(1)
        return w

    # --- Data Refresh & Rendering ---

    def _set_notice(self, text: str, ok: bool = True) -> None:
        self.status_lbl.setText("  " + text if text else "")
        color = "#15803D" if ok else "#B91C1C"
        plain_label(self.status_lbl, "QLabel { color:%s; background:transparent; }" % color, px=12)

    def _refresh_all(self, notice: str = "") -> None:
        def _done(res: dict[str, Any]) -> None:
            if not res.get("ok"):
                self._set_notice("加载失败：%s" % res.get("error", ""), ok=False)
                return
            self._state = res
            if not self._selected_tech_id:
                self._selected_tech_id = str(res.get("currentTechId") or "")
            self._populate_tech_combo()
            self._render_global_list()
            self._render_tech_list()
            self._render_skills_list()
            self._render_storage_tab()
            if notice:
                self._set_notice(notice, ok=True)

        self._call_backend("list", {"techId": self._selected_tech_id}, _done)

    def _populate_tech_combo(self) -> None:
        self._syncing_controls = True
        try:
            self.tech_combo.clear()
            profiles = self._state.get("techProfiles") or []
            if not profiles:
                self.tech_combo.addItem("（尚未识别到工艺，打开任意 GDS 后自动建档）", "")
                self._selected_tech_id = ""
                return
            pick_idx = 0
            for idx, prof in enumerate(profiles):
                tid = str(prof.get("tech_id") or "")
                lbl = str(prof.get("label") or tid)
                layers_n = len(prof.get("layers") or [])
                display = "%s（%d 层 · dbu=%s）" % (lbl, layers_n, prof.get("dbu", 0.001))
                self.tech_combo.addItem(display, tid)
                if tid == self._selected_tech_id:
                    pick_idx = idx
            self.tech_combo.setCurrentIndex(pick_idx)
            self._selected_tech_id = str(profiles[pick_idx].get("tech_id") or "")
        finally:
            self._syncing_controls = False

    def _on_tech_changed(self, *_args) -> None:
        if self._syncing_controls:
            return
        try:
            idx = int(qt_get(self.tech_combo, "currentIndex", 0) or 0)
            profiles = self._state.get("techProfiles") or []
            if 0 <= idx < len(profiles):
                self._selected_tech_id = str(profiles[idx].get("tech_id") or "")
        except Exception:
            pass
        self._render_tech_list()
        self._refresh_all()

    def _build_entry_card(self, parent, entry: dict[str, Any], *, allow_promote_tech: bool = False) -> Any:
        card = _make_card(
            parent,
            "memItemCard",
            "QFrame#memItemCard { background:#FFFFFF; border:1px solid #E5E2D9; border-radius:10px; }",
        )
        vl = pya.QVBoxLayout(card)
        vl.setContentsMargins(10, 8, 10, 8)
        vl.setSpacing(4)

        eid = str(entry.get("id") or "")
        kind_map = {"lexicon": "术语", "preference": "偏好", "lesson": "避坑经验", "skill": "技能"}
        scope_map = {"global": "全局", "tech": "本工艺", "project": "仅本图"}
        state_map = {
            "confirmed": ("已生效", "#15803D"),
            "candidate": ("待确认", "#D97706"),
            "observed": ("观察中", "#64748B"),
            "superseded": ("已被新规替代", "#9CA3AF"),
            "decayed": ("已自动衰减", "#9CA3AF"),
            "discarded": ("已停用", "#9CA3AF"),
        }
        st = str(entry.get("state") or "candidate")
        st_lbl, st_color = state_map.get(st, (st, "#71717A"))

        hrow = pya.QHBoxLayout()
        prov_tag = " · 团队规范" if str(entry.get("provenance") or "") == "team_pack" else ""
        head = pya.QLabel(
            "[%s·%s%s]  %s"
            % (
                scope_map.get(str(entry.get("scope") or ""), ""),
                kind_map.get(str(entry.get("kind") or ""), ""),
                prov_tag,
                str(entry.get("title") or ""),
            ),
            card,
        )
        plain_label(head, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=13)
        head.setWordWrap(True)
        badge = pya.QLabel(
            "%s  ·  ✓%d / ✕%d" % (st_lbl, int(entry.get("helpful_count") or 0), int(entry.get("harmful_count") or 0)),
            card,
        )
        _inline_label(badge, "QLabel { color:%s; background:transparent; }" % st_color, px=11)
        hrow.addWidget(head, 1)
        hrow.addWidget(badge, 0)
        vl.addLayout(hrow)

        body_txt = str(entry.get("content") or "")
        if entry.get("avoid"):
            body_txt += "\n避坑：" + str(entry["avoid"])
        body = pya.QLabel(body_txt, card)
        plain_label(body, "QLabel { color:#3F3F46; background:transparent; }", px=12)
        body.setWordWrap(True)
        vl.addWidget(body)

        brow = pya.QHBoxLayout()
        brow.setSpacing(6)
        if st != "confirmed":
            btn_ok = pya.QPushButton("确认生效", card)
            btn_ok.setObjectName("memPrimaryBtn")
            btn_ok.clicked += lambda *_a, i=eid: self._call_backend("confirm", {"id": i}, lambda _r: self._refresh_all("已确认生效"))
            brow.addWidget(btn_ok)
        else:
            btn_off = pya.QPushButton("停用", card)
            btn_off.setObjectName("memGhostBtn")
            btn_off.clicked += lambda *_a, i=eid: self._call_backend(
                "set_state", {"id": i, "state": "discarded"}, lambda _r: self._refresh_all("已停用该条记忆")
            )
            brow.addWidget(btn_off)
        if allow_promote_tech and entry.get("scope") == "project" and self._selected_tech_id:
            btn_pro = pya.QPushButton("升为本工艺共享", card)
            btn_pro.setObjectName("memGhostBtn")
            btn_pro.clicked += lambda *_a, i=eid, t=self._selected_tech_id: self._call_backend(
                "confirm", {"id": i, "scope": "tech", "scopeId": t}, lambda _r: self._refresh_all("已提升至当前工艺库")
            )
            brow.addWidget(btn_pro)
        btn_del = pya.QPushButton("删除", card)
        btn_del.setObjectName("memDangerBtn")
        btn_del.clicked += lambda *_a, i=eid: self._call_backend("delete", {"id": i}, lambda _r: self._refresh_all("已删除"))
        brow.addWidget(btn_del)
        brow.addStretch(1)
        vl.addLayout(brow)
        return card

    def _render_global_list(self) -> None:
        _clear_lay(self._global_lay)
        q = str(qt_get(self.global_search, "text", "") or "").strip().lower()
        entries = [e for e in (self._state.get("entries") or []) if e.get("scope") == "global"]
        if q:
            entries = [
                e
                for e in entries
                if q in (str(e.get("title") or "") + " " + str(e.get("content") or "")).lower()
            ]
        if not entries:
            lbl = pya.QLabel("暂无全局术语或习惯。你可以在上方手动添加，或在对话中说「记住：…」。", self._global_inner)
            plain_label(lbl, "QLabel { color:#71717A; padding:12px; background:transparent; }", px=12)
            lbl.setWordWrap(True)
            self._global_lay.addWidget(lbl)
        else:
            for e in entries[:60]:
                self._global_lay.addWidget(self._build_entry_card(self._global_inner, e))
        self._global_lay.addStretch(1)

    def _render_tech_list(self) -> None:
        _clear_lay(self._tech_lay)
        tid = self._selected_tech_id
        pid = str(self._state.get("projectId") or "")

        ing = self._state.get("techIngest") or self._latest_rescan_ingest or {}
        if isinstance(ing, dict) and (ing.get("layer_count") or ing.get("rule_count")):
            ly_map = ing.get("layers") or {}
            sample_layers = [
                "%s(%s)" % (ld, info.get("name"))
                for ld, info in list(ly_map.items())[:8]
                if isinstance(info, dict) and info.get("name") and info.get("name") != ld
            ]
            src_names = [str(s.get("file") or "") for s in (ing.get("sources") or []) if isinstance(s, dict)]
            txt = "自动工艺解析（%s）：%d 个层、%d 条显式 DRC 规则" % (
                "、".join(src_names[:3]) or "当前视图",
                int(ing.get("layer_count") or 0),
                int(ing.get("rule_count") or 0),
            )
            if sample_layers:
                txt += "\n图层映射：" + "  ".join(sample_layers)
            rules = ing.get("rules") or []
            if rules:
                r_parts = []
                for r in rules[:6]:
                    if not isinstance(r, dict):
                        continue
                    val = r.get("value_um") if r.get("value_um") is not None else r.get("value_um2")
                    unit = "µm²" if r.get("kind") == "min_area" else "µm"
                    r_parts.append("%s(%s %s %s%s)" % (r.get("rule_id"), r.get("layer"), r.get("kind"), val, unit))
                if r_parts:
                    txt += "\n规则摘要：" + "；".join(r_parts)
            self.tech_ingest_lbl.setText(txt)
            self.tech_ingest_lbl.show()
        else:
            self.tech_ingest_lbl.hide()

        entries = [
            e
            for e in (self._state.get("entries") or [])
            if (e.get("scope") == "tech" and tid and e.get("scope_id") == tid)
            or (e.get("scope") == "project" and pid and e.get("scope_id") == pid)
        ]
        if not entries:
            lbl = pya.QLabel("当前工艺与本图暂无记录。不同工艺之间严格隔离，不会发生图层或规则串台。", self._tech_inner)
            plain_label(lbl, "QLabel { color:#71717A; padding:12px; background:transparent; }", px=12)
            lbl.setWordWrap(True)
            self._tech_lay.addWidget(lbl)
        else:
            for e in entries[:60]:
                self._tech_lay.addWidget(self._build_entry_card(self._tech_inner, e, allow_promote_tech=True))
        self._tech_lay.addStretch(1)

    def _render_skills_list(self) -> None:
        _clear_lay(self._skills_lay)
        skills = self._state.get("skills") or []
        if not skills:
            lbl = pya.QLabel("暂无自定义专属技能。当你重复完成同类复合结构 2 次以上时，Agent 也会主动提示一键沉淀。", self._skills_inner)
            plain_label(lbl, "QLabel { color:#71717A; padding:12px; background:transparent; }", px=12)
            lbl.setWordWrap(True)
            self._skills_lay.addWidget(lbl)
        else:
            for sk in skills:
                card = _make_card(
                    self._skills_inner,
                    "memItemCard",
                    "QFrame#memItemCard { background:#FFFFFF; border:1px solid #E5E2D9; border-radius:10px; }",
                )
                vl = pya.QVBoxLayout(card)
                vl.setContentsMargins(10, 8, 10, 8)
                vl.setSpacing(3)
                sc_lbl = "当前工艺" if sk.get("scope") == "tech" else "全局"
                h = pya.QLabel("[%s]  %s  (%s)" % (sc_lbl, sk.get("name", ""), _fmt_bytes(sk.get("size_bytes", 0))), card)
                plain_label(h, "QLabel { color:#18181B; font-weight:600; background:transparent; }", px=13)
                p = pya.QLabel(str(sk.get("preview") or "").strip(), card)
                plain_label(p, "QLabel { color:#52525B; background:transparent; }", px=12)
                p.setWordWrap(True)
                vl.addWidget(h)
                vl.addWidget(p)
                self._skills_lay.addWidget(card)
        self._skills_lay.addStretch(1)

    def _populate_vision_combo(self, selected_id: str = "") -> None:
        try:
            from ..backends import list_vision_critic_profiles

            opts = list_vision_critic_profiles()
        except Exception:
            opts = [
                {"id": "", "label": "跟随主模型（不单独路由）", "local_only": False},
                {"id": "ollama", "label": "本地 Ollama 千问视觉（qwen2.5vl · 离线 · 安全模式可用）", "local_only": True},
            ]
        self._vision_options = list(opts)
        self.vision_combo.clear()
        pick = 0
        for idx, opt in enumerate(self._vision_options):
            oid = str(opt.get("id") or "")
            self.vision_combo.addItem(str(opt.get("label") or oid), oid)
            if oid == selected_id:
                pick = idx
        self.vision_combo.setCurrentIndex(pick)

    def _render_storage_tab(self) -> None:
        st = self._state.get("storage") or {}
        self.storage_root_lbl.setText(
            "本地记忆目录：%s（总计 %s）" % (st.get("root") or "", _fmt_bytes(st.get("total_bytes", 0)))
        )
        buckets = st.get("buckets") or {}
        lines = []
        for key in ("config", "global", "tech", "projects", "paste", "index"):
            b = buckets.get(key)
            if not isinstance(b, dict):
                continue
            tag = "可安全清理" if b.get("safe_to_clear") else "建议备份"
            lines.append("• %s：%s（%d 个文件 · %s）" % (b.get("label", key), _fmt_bytes(b.get("bytes", 0)), int(b.get("files", 0)), tag))
        self.storage_detail_lbl.setText("\n".join(lines))

        cfg = self._state.get("settings") or {}
        self._syncing_controls = True
        try:
            self.chk_learning.setChecked(bool(cfg.get("learning_enabled", True)))
            self.chk_confirm.setChecked(bool(cfg.get("require_confirmation", True)))
            vp = str(cfg.get("vision_profile") or "")
            self._populate_vision_combo(selected_id=vp)
        finally:
            self._syncing_controls = False

    # --- Actions ---

    def _add_global_entry(self, *_args) -> None:
        title = str(qt_get(self.global_title, "text", "") or "").strip()
        content = str(qt_get(self.global_content, "text", "") or "").strip()
        if not title and not content:
            return
        idx = int(qt_get(self.global_kind, "currentIndex", 0) or 0)
        kind = ["lexicon", "preference", "lesson"][max(0, min(2, idx))]
        self._call_backend(
            "upsert",
            {"kind": kind, "scope": "global", "scopeId": "global", "title": title, "content": content},
            lambda r: self._after_add(r, self.global_title, self.global_content),
        )

    def _add_tech_entry(self, *_args) -> None:
        if not self._selected_tech_id:
            self._set_notice("请先在 KLayout 中打开一个 GDS 以自动建档当前工艺", ok=False)
            return
        title = str(qt_get(self.tech_title, "text", "") or "").strip()
        content = str(qt_get(self.tech_content, "text", "") or "").strip()
        if not title and not content:
            return
        idx = int(qt_get(self.tech_kind, "currentIndex", 0) or 0)
        kind = ["lesson", "preference", "lexicon"][max(0, min(2, idx))]
        self._call_backend(
            "upsert",
            {"kind": kind, "scope": "tech", "scopeId": self._selected_tech_id, "title": title, "content": content},
            lambda r: self._after_add(r, self.tech_title, self.tech_content),
        )

    def _after_add(self, res: dict[str, Any], t_edit, c_edit) -> None:
        if res.get("ok"):
            t_edit.setText("")
            c_edit.setText("")
            self._refresh_all("已添加并立即生效")
        else:
            self._set_notice("添加失败：%s" % res.get("error", ""), ok=False)

    def _rename_current_tech(self, *_args) -> None:
        if not self._selected_tech_id:
            return
        try:
            res = pya.QInputDialog.getText(self, "重命名工艺域", "输入便于识别的工艺名称（如：6代面板产线 / 硅光220nm）：")
            if isinstance(res, tuple):
                text, ok = res[0], bool(res[1])
            else:
                text, ok = str(res or ""), bool(res)
        except Exception:
            return
        if not ok or not str(text or "").strip():
            return
        self._call_backend(
            "rename_tech",
            {"techId": self._selected_tech_id, "label": str(text).strip()},
            lambda r: self._refresh_all("工艺名称已更新" if r.get("ok") else "重命名失败"),
        )

    def _save_custom_skill(self, *_args) -> None:
        slug = str(qt_get(self.skill_slug, "text", "") or "").strip()
        title = str(qt_get(self.skill_title, "text", "") or "").strip()
        body = str(qt_get(self.skill_body, "toPlainText", "") or "").strip()
        if not slug or not body:
            self._set_notice("请填写英文标识和技能内容", ok=False)
            return
        idx = int(qt_get(self.skill_scope, "currentIndex", 0) or 0)
        scope = "tech" if idx == 1 and self._selected_tech_id else "global"
        sid = self._selected_tech_id if scope == "tech" else "global"
        self._call_backend(
            "save_skill",
            {"scope": scope, "scopeId": sid, "slug": slug, "title": title or slug, "markdownBody": body},
            lambda r: self._after_skill_saved(r),
        )

    def _after_skill_saved(self, res: dict[str, Any]) -> None:
        if res.get("ok"):
            self.skill_slug.setText("")
            self.skill_title.setText("")
            self.skill_body.setPlainText("")
            self._refresh_all("专属技能已保存，下轮对话可直接调用")
        else:
            self._set_notice("保存失败：%s" % res.get("error", ""), ok=False)

    def _init_team_project_dir(self, *_args) -> None:
        start = str(Path(self._layout_path).parent) if self._layout_path else str(Path.home())
        try:
            chosen = pya.QFileDialog.getExistingDirectory(self, "选择要初始化 .klayout-agent/ 的团队工程根目录", start)
            proj_dir = chosen[0] if isinstance(chosen, tuple) else str(chosen or "")
        except Exception:
            return
        if not proj_dir:
            return
        lbl = ""
        try:
            lbl = str(qt_get(self.tech_combo, "currentText", "") or "").split(" (", 1)[0].strip()
        except Exception:
            lbl = ""
        self._call_backend(
            "init_team_dir",
            {"projectDir": proj_dir, "techId": self._selected_tech_id, "label": lbl},
            lambda r: self._set_notice(
                "已初始化 %s（新建 %d 份规范模板，可直接提交至团队 Git）" % (r.get("dir"), len(r.get("created") or []))
                if r.get("ok")
                else ("初始化失败：%s" % r.get("error", "")),
                ok=bool(r.get("ok")),
            ),
        )

    def _rescan_current_tech(self, *_args) -> None:
        def _after_rescan(r: dict[str, Any]) -> None:
            if not r.get("ok"):
                self._set_notice("工艺扫描失败：%s" % r.get("error", ""), ok=False)
                return
            if isinstance(r.get("techIngest"), dict):
                self._latest_rescan_ingest = r["techIngest"]
            if r.get("techId"):
                self._selected_tech_id = str(r["techId"])
            self._refresh_all(
                "已刷新工艺解析（%d 层 / %d 条规则）"
                % (
                    int((r.get("techIngest") or {}).get("layer_count") or 0),
                    int((r.get("techIngest") or {}).get("rule_count") or 0),
                )
            )

        self._call_backend("rescan_tech", {"techId": self._selected_tech_id}, _after_rescan)

    def _export_team_pack(self, *_args) -> None:
        if not self._selected_tech_id:
            self._set_notice("请先打开 GDS 或扫描工艺文件以选定工艺域", ok=False)
            return
        default_name = str(Path.home() / ("klayout_team_tech_%s.zip" % self._selected_tech_id[:16]))
        try:
            res = pya.QFileDialog.getSaveFileName(self, "导出当前工艺团队分享包 (.zip，不含密钥)", default_name, "Zip 归档 (*.zip)")
            path = res[0] if isinstance(res, tuple) else str(res or "")
        except Exception:
            return
        if not path:
            return
        if not str(path).lower().endswith(".zip"):
            path = str(path) + ".zip"
        self._call_backend(
            "export_team_pack",
            {"techId": self._selected_tech_id, "path": path},
            lambda r: self._set_notice(
                "已导出团队工艺包「%s」（%d 条规范 / %d 个技能）"
                % (str(r.get("label") or ""), int(r.get("entries", 0)), int(r.get("skills", 0)))
                if r.get("ok")
                else ("导出失败：%s" % r.get("error", "")),
                ok=bool(r.get("ok")),
            ),
        )

    def _import_team_pack(self, *_args) -> None:
        try:
            res = pya.QFileDialog.getOpenFileName(self, "导入团队工艺共享包 (.zip)", str(Path.home()), "Zip 归档 (*.zip)")
            path = res[0] if isinstance(res, tuple) else str(res or "")
        except Exception:
            return
        if not path:
            return

        def _after_imp(r: dict[str, Any]) -> None:
            if not r.get("ok"):
                self._set_notice("导入失败：%s" % r.get("error", ""), ok=False)
                return
            if r.get("tech_id"):
                self._selected_tech_id = str(r["tech_id"])
            self._refresh_all(
                "已导入团队工艺包「%s」（%d 条规范 / %d 个技能）"
                % (str(r.get("label") or ""), int(r.get("imported_entries", 0)), int(r.get("imported_skills", 0)))
            )

        self._call_backend(
            "import_team_pack",
            {"path": path, "targetTechId": ""},
            _after_imp,
        )

    def _on_settings_toggled(self, *_args) -> None:
        if self._syncing_controls:
            return
        vidx = int(qt_get(self.vision_combo, "currentIndex", 0) or 0)
        if 0 <= vidx < len(self._vision_options):
            vp = str(self._vision_options[vidx].get("id") or "")
        else:
            vp = ""
        patch = {
            "learning_enabled": bool(qt_get(self.chk_learning, "isChecked", True)),
            "require_confirmation": bool(qt_get(self.chk_confirm, "isChecked", True)),
            "vision_profile": vp,
        }
        self._call_backend("settings", {"patch": patch}, lambda _r: self._set_notice("记忆与视觉巡检设置已保存"))

    def _clear_paste(self, *_args) -> None:
        def _done(r: dict[str, Any]) -> None:
            if r.get("ok", True):
                self._refresh_all(
                    "已清理 %d 张临时截图（释放 %s）"
                    % (int(r.get("removed_files", 0)), _fmt_bytes(r.get("freed_bytes", 0)))
                )
            else:
                self._refresh_all()
                self._set_notice(
                    "清理未完全完成：%s" % (r.get("error") or "部分文件被占用"),
                    ok=False,
                )

        self._call_backend("clear_paste", {}, _done)

    def _rebuild_index(self, *_args) -> None:
        self._call_backend(
            "rebuild_index",
            {},
            lambda r: self._refresh_all("已重建 FTS5 本地索引（%d 条记忆）" % int(r.get("indexed", 0))),
        )

    def _export_bundle(self, *_args) -> None:
        default_path = str(Path.home() / "klayout_agent_memory_backup.zip")
        try:
            res = pya.QFileDialog.getSaveFileName(self, "导出个人记忆包（不含 API 密钥）", default_path, "ZIP 压缩包 (*.zip)")
            path = str(res[0] if isinstance(res, (tuple, list)) else (res or "")).strip()
        except Exception:
            path = ""
        if not path:
            return
        self._call_backend(
            "export",
            {"path": path},
            lambda r: self._set_notice(
                "已导出 %d 个记忆文件到 %s（已剔除 API Key）" % (int(r.get("files", 0)), Path(path).name)
                if r.get("ok")
                else ("导出失败：%s" % r.get("error", "")),
                ok=bool(r.get("ok")),
            ),
        )

    def _import_bundle(self, *_args) -> None:
        try:
            res = pya.QFileDialog.getOpenFileName(self, "导入个人记忆包 (.zip)", str(Path.home()), "ZIP 压缩包 (*.zip)")
            path = str(res[0] if isinstance(res, (tuple, list)) else (res or "")).strip()
        except Exception:
            path = ""
        if not path:
            return
        self._call_backend(
            "import",
            {"path": path},
            lambda r: self._refresh_all(
                "已导入 %d 个记忆文件并重建索引" % int(r.get("imported_files", 0))
                if r.get("ok")
                else ("导入失败：%s" % r.get("error", ""))
            ),
        )

    def _purge_sensitive(self, *_args) -> None:
        ok = _ask_yes_no(
            self,
            "一键涉密清痕确认",
            "此操作将彻底清空所有单图历史对话、绘版轨迹 (projects/) 及临时剪贴板截图 (paste/)。\n"
            "你的接口配置 (config.json) 与个人通用习惯将保留。\n\n确认立即执行吗？",
        )
        if not ok:
            return
        def _after_purge(r: dict[str, Any]) -> None:
            if r.get("ok", True):
                self._refresh_all(
                    "涉密清痕完成：已移除 %d 个工程历史目录与 %d 张临时截图"
                    % (int(r.get("removed_dirs", 0)), int(r.get("paste_removed", 0)))
                )
            else:
                self._refresh_all()
                self._set_notice(
                    "涉密清痕未完全完成（仅移除 %d 个目录）：%s"
                    % (int(r.get("removed_dirs", 0)), r.get("error") or "部分目录被占用"),
                    ok=False,
                )

        self._call_backend(
            "purge",
            {"includeProjects": True, "includePaste": True, "includeTech": False},
            _after_purge,
        )


def open_memory_drawer(parent, client, *, current_layout_path: str = "") -> None:
    dlg = MemoryDrawerDialog(parent, client, current_layout_path=current_layout_path)
    _exec_dialog(dlg)
