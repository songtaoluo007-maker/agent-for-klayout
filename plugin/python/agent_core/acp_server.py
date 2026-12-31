"""Threaded ACP JSON-RPC stdio server with cooperative cancellation and interactive cards.

Architecture highlight:
- Main thread continuously reads stdin JSON-RPC frames so `session/cancel`,
  permission replies, and `ask_user` replies arrive IMMEDIATELY even while an
  LLM SSE stream or klink tool call is executing on the worker thread.
- Eliminates the old v1/v2 `proc.kill()` hack on Stop!
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import traceback
from typing import Any, Optional

# Ensure plugin/python is on sys.path when invoked as a script or module.
_PLUGIN_PYTHON = str(Path(__file__).resolve().parent.parent)
if _PLUGIN_PYTHON not in sys.path:
    sys.path.insert(0, _PLUGIN_PYTHON)

from access_policy import mode_from_params, normalize_effort
from klink_bridge import call_klink, file_to_data_url, set_klink_port

from agent_core import __version__
from agent_core.events import make_memory_proposal, make_skill_proposal
from agent_core.harness import AgentHarness
from agent_core.memory.reflector import run_post_turn_reflection
from agent_core.memory.schema import SCOPE_GLOBAL, SCOPE_PROJECT, SCOPE_TECH, STATE_CONFIRMED
from agent_core.memory.store import MemoryStore
from agent_core.providers.ollama import OllamaProvider
from agent_core.providers.openai_compat import OpenAICompatProvider
from agent_core.session_store import SessionStore, load_provider_settings
from agent_core.tools.registry import build_default_registry

PROTOCOL_VERSION = 1


def _log(msg: str) -> None:
    sys.stderr.write("[klayout-agent] " + msg + "\n")
    sys.stderr.flush()


class AcpAgentServer:
    """ACP JSON-RPC server hosting the KLayout Vertical Agent Harness."""

    def __init__(self, provider_kind: str = "openai_compat", profile: Optional[str] = None) -> None:
        self.provider_kind = provider_kind
        self.profile = (profile or os.environ.get("AGENT_CHANNEL_API_PROFILE") or "deepseek").strip()
        self.store = SessionStore(os.environ.get("AGENT_CHANNEL_LAYOUT") or "")
        self.memory = MemoryStore(self.store.root)
        self.registry = build_default_registry()
        self.session_id: Optional[str] = None
        self.access_mode: str = mode_from_params(None)
        self.effort: str = normalize_effort(os.environ.get("AGENT_CHANNEL_EFFORT") or "none")
        self.current_tech_id: str = ""
        self.current_tech_label: str = ""

        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_requests: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._next_outgoing_id = 10_000

        self._worker_lock = threading.Lock()
        self._active_cancel: Optional[threading.Event] = None
        self._active_thread: Optional[threading.Thread] = None
        self._reflect_cancel: Optional[threading.Event] = None
        self._recent_errors: list[str] = []
        self._last_doctor_report: dict[str, Any] = {}
        self._turn_undo_stack: dict[str, list[dict[str, Any]]] = {}
        self._session_drc_cache: dict[str, dict[str, Any]] = {}

    def _build_provider(self, override_profile: str = ""):
        if self.provider_kind == "ollama":
            return OllamaProvider()
        prof = (override_profile or self.profile or "deepseek").strip()
        settings = load_provider_settings(prof)
        return OpenAICompatProvider(
            api_key=settings.get("api_key") or "",
            base_url=settings.get("base_url") or "https://api.deepseek.com",
            model=settings.get("model") or "deepseek-flash",
            supports_thinking=settings.get("thinking"),
            user_id="klayout-" + self.store.project_id,
            name=prof,
        )

    def _build_reflector_provider(self):
        cfg = self.memory.load_settings()
        return self._build_provider(override_profile=str(cfg.get("reflector_profile") or ""))

    def _build_vision_critic_fn(self):
        """Build an optional dedicated Vision Critic callable respecting `secure` privacy boundaries."""
        cfg = self.memory.load_settings()
        vp = str(cfg.get("vision_profile") or os.environ.get("AGENT_CHANNEL_VISION_PROFILE") or "").strip()
        if not vp or vp in ("none", "off", "follow"):
            return None
        is_ollama = vp.lower() in ("ollama", "qwen", "local")
        is_local_only = is_ollama
        if not is_ollama:
            try:
                settings = load_provider_settings(vp)
                burl = str(settings.get("base_url") or "").strip().lower()
                is_local_only = any(
                    burl.startswith(p)
                    for p in ("http://127.0.0.1", "http://localhost", "http://[::1]", "https://127.0.0.1", "https://localhost")
                )
            except Exception:
                is_local_only = False
        if self.access_mode == "secure" and not is_local_only:
            return None

        from agent_core.tools.vision_critic import VISION_CRITIC_SYSTEM_PROMPT, parse_critic_json

        def _critic(image_data_url: str, question: str) -> dict[str, Any]:
            if self.access_mode == "secure" and not is_local_only:
                return {"ok": False, "pass": True, "summary": "安全模式下已禁止向外网视觉模型发送截图", "findings": []}
            prov = OllamaProvider() if is_ollama else self._build_provider(override_profile=vp)
            msgs = [
                {"role": "system", "content": VISION_CRITIC_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url", "image_url": {"url": image_data_url}},
                    ],
                },
            ]
            turn = prov.stream_turn(msgs, tools=None, effort="none")
            return parse_critic_json(turn.content)

        _critic._local_only = is_local_only  # type: ignore[attr-defined]
        return _critic

    def _write_json(self, obj: dict[str, Any]) -> None:
        line = json.dumps(obj, ensure_ascii=False) + "\n"
        with self._write_lock:
            sys.stdout.write(line)
            sys.stdout.flush()

    def _send_result(self, req_id: Any, result: Any) -> None:
        self._write_json({"jsonrpc": "2.0", "id": req_id, "result": result})

    def _send_error(self, req_id: Any, code: int, message: str) -> None:
        self._write_json({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})

    def _emit_update(self, update: dict[str, Any]) -> None:
        self._write_json(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": self.session_id or "sess_v3", "update": update},
            }
        )

    def _call_client(self, method: str, params: dict[str, Any], cancel_event: Optional[threading.Event] = None) -> dict[str, Any]:
        ev = threading.Event()
        holder: dict[str, Any] = {}
        with self._pending_lock:
            out_id = self._next_outgoing_id
            self._next_outgoing_id += 1
            self._pending_requests[out_id] = (ev, holder)
        self._write_json({"jsonrpc": "2.0", "id": out_id, "method": method, "params": params})
        while not ev.wait(timeout=0.15):
            if cancel_event is not None and cancel_event.is_set():
                with self._pending_lock:
                    self._pending_requests.pop(out_id, None)
                return {"cancelled": True}
        return holder.get("response") or {}

    def _request_permission(self, payload: dict[str, Any], cancel_event: threading.Event) -> str:
        params = dict(payload)
        params["sessionId"] = self.session_id or "sess_v3"
        resp = self._call_client("session/request_permission", params, cancel_event=cancel_event)
        if resp.get("cancelled"):
            return "cancelled"
        outcome = ((resp.get("result") or {}).get("outcome") or {})
        if outcome.get("outcome") == "selected":
            return str(outcome.get("optionId") or "reject-once")
        return "cancelled"

    def _ask_user(self, payload: dict[str, Any], cancel_event: threading.Event) -> dict[str, Any]:
        params = dict(payload)
        params["sessionId"] = self.session_id or "sess_v3"
        resp = self._call_client("session/ask_user", params, cancel_event=cancel_event)
        if resp.get("cancelled"):
            return {"cancelled": True}
        if "error" in resp:
            return {"cancelled": True}
        return resp.get("result") if isinstance(resp.get("result"), dict) else {}

    def _bind_layout(self, params: dict[str, Any]) -> None:
        if "klinkPort" in params or "klink_port" in params:
            raw_port = params.get("klinkPort") if "klinkPort" in params else params.get("klink_port")
            if raw_port:
                set_klink_port(raw_port)
        has_layout_key = ("layoutPath" in params) or ("layout_path" in params)
        if has_layout_key:
            raw = str(params.get("layoutPath") if "layoutPath" in params else params.get("layout_path") or "").strip()
            raw_doc_id = str(params.get("docId") or params.get("doc_id") or "").strip() or None
            self.store = self.store.rebind(raw, doc_id=raw_doc_id)
        if params.get("accessMode") or params.get("access_mode"):
            self.access_mode = mode_from_params(params)
        if params.get("reasoning_effort") not in (None, ""):
            self.effort = normalize_effort(params.get("reasoning_effort"))
        elif "thinking" in params:
            val = str(params.get("thinking") or "").strip().lower()
            self.effort = "high" if val in ("1", "true", "yes", "on") else "none"

    def handle_message(self, msg: dict[str, Any]) -> None:
        # 1. Response to an outgoing client request (permission / ask_user)
        if "method" not in msg and msg.get("id") is not None:
            req_id = msg.get("id")
            with self._pending_lock:
                waiter = self._pending_requests.pop(req_id, None)
            if waiter is not None:
                ev, holder = waiter
                holder["response"] = msg
                ev.set()
            return

        method = str(msg.get("method") or "")
        req_id = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if method == "initialize":
            self._send_result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "agentCapabilities": {
                        "loadSession": False,
                        "promptCapabilities": {"image": True, "audio": False, "embeddedContext": False},
                        "streaming": True,
                        "plan": True,
                        "askUser": True,
                        "turnCheckpoint": True,
                        "memory": True,
                    },
                    "agentInfo": {
                        "name": "klayout-vertical-agent",
                        "title": "KLayout Vertical Agent v5",
                        "version": __version__,
                    },
                    "authMethods": [],
                },
            )
            return

        if method == "session/new":
            self._bind_layout(params)
            self.session_id = "sess_v3_" + self.store.project_id
            self._send_result(req_id, {"sessionId": self.session_id})
            return

        if method == "session/cancel":
            with self._worker_lock:
                if self._active_cancel is not None:
                    self._active_cancel.set()
            # Also wake any pending interactive cards immediately
            with self._pending_lock:
                for _oid, (ev, holder) in list(self._pending_requests.items()):
                    holder["response"] = {"cancelled": True}
                    ev.set()
                self._pending_requests.clear()
            if req_id is not None:
                self._send_result(req_id, {"cancelled": True})
            return

        if method == "session/revert_turn":
            self._handle_revert_turn(req_id, params)
            return

        if method == "session/focus_bbox":
            self._handle_focus_bbox(req_id, params)
            return

        if method == "session/sync_context":
            self._bind_layout(params)
            if req_id is not None:
                self._send_result(
                    req_id,
                    {"ok": True, "projectId": self.store.project_id, "layoutPath": self.store.layout_path},
                )
            return

        if method == "session/selection_peek":
            self._handle_selection_peek(req_id)
            return

        if method == "session/prompt":
            self._start_prompt_worker(req_id, params)
            return

        if method.startswith("memory/"):
            self._handle_memory_rpc(method, req_id, params)
            return

        if method.startswith("diagnostics/"):
            self._handle_diagnostics_rpc(method, req_id, params)
            return

        if req_id is not None:
            self._send_error(req_id, -32601, "method not found: %s" % method)

    def _handle_memory_rpc(self, method: str, req_id: Any, params: dict[str, Any]) -> None:
        try:
            if method == "memory/list":
                if not self.current_tech_id and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                    try:
                        live_info = call_klink("layout.info", {"verbosity": "normal"}, timeout=1.5)
                        if isinstance(live_info, dict) and live_info.get("has_view"):
                            tinfo = self.memory.register_tech_context(live_info, layout_path=self.store.layout_path)
                            if tinfo.get("tech_id"):
                                self.current_tech_id = str(tinfo["tech_id"])
                                self.current_tech_label = str(tinfo.get("label") or tinfo["tech_id"])
                    except Exception:
                        pass
                tech_id = str(params.get("techId") or self.current_tech_id or "")
                entries = [e.to_dict() for e in self.memory.all_entries(include_inactive=True)]
                entries.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
                self._send_result(
                    req_id,
                    {
                        "ok": True,
                        "entries": entries,
                        "techProfiles": self.memory.list_tech_profiles(),
                        "techIngest": self.memory.load_tech_ingest(tech_id),
                        "currentTechId": self.current_tech_id,
                        "currentTechLabel": self.current_tech_label,
                        "projectId": self.store.project_id,
                        "layoutPath": self.store.layout_path,
                        "skills": self.memory.list_custom_skills(tech_id=tech_id),
                        "settings": self.memory.load_settings(),
                        "storage": self.memory.storage_stats(),
                    },
                )
                return

            if method == "memory/confirm":
                eid = str(params.get("id") or "")
                new_scope = params.get("scope")
                new_sid = params.get("scopeId")
                if new_scope == SCOPE_TECH and not new_sid:
                    new_sid = self.current_tech_id or "default"
                elif new_scope == SCOPE_PROJECT and not new_sid:
                    new_sid = self.store.project_id or "unsaved"
                updated = self.memory.confirm_entry(
                    eid,
                    new_scope=str(new_scope) if new_scope else None,
                    new_scope_id=str(new_sid) if new_sid is not None else None,
                    new_title=params.get("title"),
                    new_content=params.get("content"),
                )
                self._send_result(
                    req_id,
                    {"ok": updated is not None, "entry": updated.to_dict() if updated else None},
                )
                return

            if method == "memory/upsert":
                scope = str(params.get("scope") or SCOPE_GLOBAL).strip().lower()
                if scope == SCOPE_GLOBAL:
                    sid = "global"
                elif scope == SCOPE_TECH:
                    sid = str(params.get("scopeId") or self.current_tech_id or "default")
                else:
                    sid = str(params.get("scopeId") or self.store.project_id or "unsaved")
                entry, _ = self.memory.upsert_entry(
                    kind=str(params.get("kind") or "preference"),
                    scope=scope,
                    scope_id=sid,
                    title=str(params.get("title") or ""),
                    content=str(params.get("content") or ""),
                    aliases=list(params.get("aliases") or []),
                    tags=list(params.get("tags") or []),
                    avoid=str(params.get("avoid") or ""),
                    situation=str(params.get("situation") or ""),
                    provenance="user_stated",
                    initial_state=STATE_CONFIRMED,
                )
                self._send_result(req_id, {"ok": True, "entry": entry.to_dict()})
                return

            if method == "memory/set_state":
                ok = self.memory.set_entry_state(
                    str(params.get("id") or ""),
                    str(params.get("state") or "discarded"),
                    mark_harmful=bool(params.get("markHarmful", False)),
                )
                self._send_result(req_id, {"ok": ok})
                return

            if method == "memory/delete":
                ok = self.memory.delete_entry(str(params.get("id") or ""))
                self._send_result(req_id, {"ok": ok})
                return

            if method == "memory/rename_tech":
                ok = self.memory.rename_tech_label(
                    str(params.get("techId") or ""),
                    str(params.get("label") or ""),
                )
                if ok and str(params.get("techId") or "") == self.current_tech_id:
                    self.current_tech_label = str(params.get("label") or "").strip()
                self._send_result(req_id, {"ok": ok})
                return

            if method == "memory/save_skill":
                scope = str(params.get("scope") or SCOPE_GLOBAL)
                sid = str(params.get("scopeId") or (self.current_tech_id if scope == SCOPE_TECH else "global"))
                path = self.memory.save_skill_markdown(
                    scope=scope,
                    scope_id=sid,
                    slug=str(params.get("slug") or "custom_skill"),
                    title=str(params.get("title") or "自定义技能"),
                    markdown_body=str(params.get("markdownBody") or params.get("markdown_body") or ""),
                )
                self._send_result(req_id, {"ok": True, "path": str(path)})
                return

            if method == "memory/settings":
                if isinstance(params.get("patch"), dict):
                    cur = self.memory.save_settings(params["patch"])
                else:
                    cur = self.memory.load_settings()
                self._send_result(req_id, {"ok": True, "settings": cur})
                return

            if method == "memory/clear_paste":
                res = self.memory.clear_paste_cache()
                self._send_result(req_id, {**res, "storage": self.memory.storage_stats()})
                return

            if method == "memory/purge":
                res = self.memory.purge_sensitive_history(
                    include_projects=bool(params.get("includeProjects", True)),
                    include_paste=bool(params.get("includePaste", True)),
                    include_tech=bool(params.get("includeTech", False)),
                )
                self._send_result(req_id, {**res, "storage": self.memory.storage_stats()})
                return

            if method == "memory/export":
                res = self.memory.export_memory_bundle(Path(str(params.get("path") or "")))
                self._send_result(req_id, res)
                return

            if method == "memory/import":
                res = self.memory.import_memory_bundle(Path(str(params.get("path") or "")))
                self._send_result(req_id, res)
                return

            if method == "memory/export_team_pack":
                tid = str(params.get("techId") or self.current_tech_id or "")
                res = self.memory.export_team_tech_pack(tid, Path(str(params.get("path") or "")))
                self._send_result(req_id, res)
                return

            if method == "memory/import_team_pack":
                res = self.memory.import_team_tech_pack(
                    Path(str(params.get("path") or "")),
                    target_tech_id=str(params.get("targetTechId") or ""),
                )
                self._send_result(req_id, res)
                return

            if method == "memory/init_team_dir":
                from agent_core.memory.store import scaffold_project_team_dir

                proj_dir = Path(str(params.get("projectDir") or ""))
                tid = str(params.get("techId") or self.current_tech_id or "")
                lbl = str(params.get("label") or self.current_tech_label or "")
                entries_payload: list[dict[str, Any]] = []
                if tid:
                    for e in self.memory.list_entries(scope=SCOPE_TECH, scope_id=tid):
                        if e.state == STATE_CONFIRMED:
                            entries_payload.append({"title": e.title, "content": e.content})
                res = scaffold_project_team_dir(
                    proj_dir,
                    label=lbl,
                    tech_entries=entries_payload,
                    overwrite=bool(params.get("overwrite", False)),
                )
                self._send_result(req_id, res)
                return

            if method == "memory/rebuild_index":
                n = self.memory.rebuild_index()
                self._send_result(req_id, {"ok": True, "indexed": n})
                return

            if method == "memory/rescan_tech":
                from agent_core.knowledge.tech_ingest import discover_and_ingest_tech

                live_dl = None
                if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                    try:
                        dl = call_klink("layer.display_list", {}, timeout=2.0) or {}
                        live_dl = dl.get("layers") if isinstance(dl, dict) else (dl if isinstance(dl, list) else None)
                    except Exception:
                        live_dl = None
                ingested = discover_and_ingest_tech(layout_path=self.store.layout_path, live_display_list=live_dl)
                tid = str(params.get("techId") or self.current_tech_id or "")
                if not tid and ingested.get("layers"):
                    synth_info = {
                        "dbu": float((ingested.get("tech_meta") or {}).get("dbu") or 0.001),
                        "layers": list((ingested.get("layers") or {}).keys()),
                    }
                    tinfo = self.memory.register_tech_context(synth_info, layout_path=self.store.layout_path)
                    tid = str(tinfo.get("tech_id") or "")
                    if tid:
                        self.current_tech_id = tid
                        tname = str((ingested.get("tech_meta") or {}).get("name") or "").strip()
                        cur_lbl = str(tinfo.get("label") or "")
                        if tname and (tinfo.get("created") or cur_lbl.startswith("自动工艺")):
                            self.memory.rename_tech_label(tid, tname)
                            self.current_tech_label = tname
                        else:
                            self.current_tech_label = cur_lbl or tid
                if tid and (ingested.get("layers") or ingested.get("rules")):
                    self.memory.save_tech_ingest(tid, ingested)
                self._send_result(req_id, {"ok": True, "techId": tid, "techIngest": ingested})
                return

            if method == "memory/migrate_project":
                moved = self.memory.migrate_project_entries(
                    str(params.get("fromProjectId") or ""),
                    str(params.get("toProjectId") or self.store.project_id),
                )
                self._send_result(req_id, {"ok": True, "moved": moved})
                return

            self._send_error(req_id, -32601, "method not found: %s" % method)
        except Exception as exc:
            tb = traceback.format_exc()
            self._recent_errors = (self._recent_errors + [tb])[-25:]
            _log(tb)
            self._send_result(req_id, {"ok": False, "error": str(exc)})

    def _handle_diagnostics_rpc(self, method: str, req_id: Any, params: dict[str, Any]) -> None:
        from agent_core.diagnostics import export_support_bundle, run_environment_doctor

        try:
            kport = str(params.get("klinkPort") or "")
            if kport:
                set_klink_port(kport)
            layout_p = str(params.get("layoutPath") or self.store.layout_path or "")
            if method == "diagnostics/doctor":
                rep = run_environment_doctor(
                    edit_mode=params.get("editMode"),
                    klink_port=kport,
                    klink_call=call_klink,
                    layout_path=layout_p,
                    provider_kind=self.provider_kind,
                    profile=self.profile,
                    access_mode=self.access_mode,
                    memory_store=self.memory,
                    probe_network=bool(params.get("probeNetwork", True)),
                )
                self._last_doctor_report = rep
                self._send_result(req_id, rep)
                return

            if method == "diagnostics/export_bundle":
                rep = self._last_doctor_report or run_environment_doctor(
                    edit_mode=params.get("editMode"),
                    klink_port=kport,
                    klink_call=call_klink,
                    layout_path=layout_p,
                    provider_kind=self.provider_kind,
                    profile=self.profile,
                    access_mode=self.access_mode,
                    memory_store=self.memory,
                    probe_network=False,
                )
                res = export_support_bundle(
                    Path(str(params.get("path") or "")),
                    doctor_report=rep,
                    recent_errors=list(self._recent_errors),
                    memory_store=self.memory,
                    access_mode=self.access_mode,
                    extra_meta={"provider_kind": self.provider_kind, "profile": self.profile},
                )
                self._send_result(req_id, res)
                return

            self._send_error(req_id, -32601, "method not found: %s" % method)
        except Exception as exc:
            tb = traceback.format_exc()
            self._recent_errors = (self._recent_errors + [tb])[-25:]
            _log(tb)
            self._send_result(req_id, {"ok": False, "error": str(exc)})

    def _schedule_post_turn_reflection(self, turn_out: dict[str, Any]) -> None:
        episode = turn_out.get("episode")
        if episode is None:
            return
        reflect_ev = threading.Event()
        with self._worker_lock:
            if self._reflect_cancel is not None:
                self._reflect_cancel.set()
            self._reflect_cancel = reflect_ev

        def _reflect() -> None:
            try:
                res = run_post_turn_reflection(
                    episode=episode,
                    previous_episode=turn_out.get("previous_episode"),
                    recent_episodes=list(turn_out.get("recent_episodes") or []),
                    memory_store=self.memory,
                    access_mode=self.access_mode,
                    provider_factory=self._build_reflector_provider,
                    cancel_check=lambda: reflect_ev.is_set() or self._active_cancel is not None,
                )
                if reflect_ev.is_set():
                    return
                for prop in res.get("proposals") or []:
                    if prop.get("propose") or prop.get("auto_confirmed"):
                        self._emit_update(
                            make_memory_proposal(
                                prop["entry"],
                                auto_confirmed=bool(prop.get("auto_confirmed")),
                            )
                        )
                if res.get("skill_proposal"):
                    self._emit_update(make_skill_proposal(res["skill_proposal"]))
            except Exception:
                _log("post-turn reflection skipped:\n" + traceback.format_exc())

        threading.Thread(target=_reflect, name="agent-reflect", daemon=True).start()

    def _handle_revert_turn(self, req_id: Any, params: dict[str, Any]) -> None:
        from agent_core.session_store import normalize_layout_path
        from agent_core.tools.verify import capture_cell_geometry_fingerprint, execute_verified_edit_steps

        steps = max(1, min(30, int(params.get("steps") or 1)))
        turn_id = str(params.get("turnId") or params.get("turn_id") or "").strip()
        req_layout = str(params.get("layoutPath") or params.get("layout_path") or "").strip()
        req_doc_id = str(params.get("docId") or params.get("doc_id") or "").strip()
        expected_label = str(params.get("expectedUndoLabel") or params.get("expected_undo_label") or "").strip()
        expected_geom_hash = str(params.get("expectedGeomHash") or params.get("expected_geom_hash") or "").strip()
        req_cell = str(params.get("cell") or params.get("activeCell") or "").strip()
        force = bool(params.get("force", False))

        # 1. Verify active document still matches requested checkpoint document
        live_layout = ""
        if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
            try:
                li = call_klink("layout.info", {"verbosity": "summary"}, timeout=2.0) or {}
                if isinstance(li, dict) and li.get("file"):
                    live_layout = normalize_layout_path(str(li.get("file") or ""))
            except Exception:
                live_layout = ""
        cur_layout = live_layout or normalize_layout_path(self.store.layout_path)
        if req_layout:
            norm_req = normalize_layout_path(req_layout)
            if norm_req and cur_layout and norm_req.lower() != cur_layout.lower():
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_layout_mismatch",
                        "undone": 0,
                        "requested": steps,
                        "error": "当前活动文档已切换（当前：%s，目标：%s），已拦截撤回以防误撤其他版图。"
                        % (Path(cur_layout).name if cur_layout != "unsaved" else cur_layout, Path(norm_req).name if norm_req != "unsaved" else norm_req),
                    },
                )
                return
        if req_doc_id and self.store.layout_path == "unsaved" and self.store.doc_id and req_doc_id != self.store.doc_id:
            self._send_result(
                req_id,
                {
                    "ok": False,
                    "status": "blocked_layout_mismatch",
                    "undone": 0,
                    "requested": steps,
                    "error": "当前活动未保存文档已切换，已拦截撤回以防误撤另一份未保存版图。",
                },
            )
            return

        # 2. Verify target turn is still at the top of this document's tracked write stack
        stack_key = self.store.project_id
        doc_stack = self._turn_undo_stack.get(stack_key) or []
        active_turns = [t for t in doc_stack if not t.get("reverted")]
        tracked_entry: Optional[dict[str, Any]] = None
        if turn_id and active_turns:
            idx_match = -1
            for i, rec in enumerate(active_turns):
                if rec.get("turn_id") == turn_id:
                    idx_match = i
                    tracked_entry = rec
                    break
            if idx_match != -1 and idx_match < len(active_turns) - 1:
                blocking = [str(r.get("turn_id") or "") for r in active_turns[idx_match + 1 :]]
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_not_latest",
                        "undone": 0,
                        "requested": steps,
                        "blockingTurns": blocking,
                        "error": "该轮之后已有 %d 轮更新的版图改动（%s），不能跳过后续改动直接撤回旧轮；请先从最新轮次依次撤回。"
                        % (len(blocking), ", ".join(blocking)),
                    },
                )
                return
        elif not turn_id and active_turns:
            tracked_entry = active_turns[-1]

        if tracked_entry is not None:
            if not expected_label:
                expected_label = str(tracked_entry.get("undo_top_label") or "")
            if not expected_geom_hash and tracked_entry.get("post_geom_complete"):
                expected_geom_hash = str(tracked_entry.get("post_geom_hash") or "")
            if not req_cell:
                req_cell = str(tracked_entry.get("cell") or "")

        # 2b. If an unverified force-undo was ALREADY attempted on this turn, never trust label matching on retry!
        if tracked_entry is not None and tracked_entry.get("force_attempted") and not force:
            self._send_result(
                req_id,
                {
                    "ok": False,
                    "status": "blocked_unverified_stack",
                    "undone": 0,
                    "requested": steps,
                    "requiresConfirm": True,
                    "stackVerified": False,
                    "turnReverted": False,
                    "error": "本轮此前已执行过未核实归属的强制撤回，当前栈顶可能已指向更早轮次（即使事务描述同名）；已暂停自动撤回以防误撤，请核对画布后决定是否继续。",
                },
            )
            return

        # 2c. Block multi-step turns where an interleaved manual edit or external undo occurred mid-turn!
        if tracked_entry is not None and tracked_entry.get("turn_contiguous") is False and not force:
            self._send_result(
                req_id,
                {
                    "ok": False,
                    "status": "blocked_interleaved_edit",
                    "undone": 0,
                    "requested": steps,
                    "requiresConfirm": True,
                    "stackVerified": False,
                    "turnReverted": False,
                    "error": "检测到本轮多次写入之间穿插了外部手工编辑或撤销，撤销栈区间不连续，直接整轮撤回会误删穿插的手工修改或本轮前图形；已拦截自动撤回（0 步），请在 KLayout 中用 Ctrl+Z 逐步核对。",
                },
            )
            return

        # 3. Inspect KLayout's live undo stack top before popping to detect manual edits, empty stack, or unverifiable ownership
        try:
            st = call_klink("edit.status", {}, timeout=3.0)
        except Exception:
            st = None
        pre_revert_esig: Optional[tuple[bool, bool, str, str]] = (
            (
                bool(st.get("has_undo", False)),
                bool(st.get("has_redo", False)),
                str(st.get("undo_label") or "").strip(),
                str(st.get("redo_label") or "").strip(),
            )
            if isinstance(st, dict) and any(k in st for k in ("has_undo", "has_redo", "undo_label", "redo_label"))
            else None
        )
        stack_verified = False
        if isinstance(st, dict):
            if st.get("has_undo") is False:
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "noop",
                        "undone": 0,
                        "requested": steps,
                        "error": "当前 KLayout 撤销栈为空，未能撤回任何操作（0/%d 步）。" % steps,
                    },
                )
                return
            cur_top_label = str(st.get("undo_label") or "").strip()
            if expected_label and cur_top_label:
                if cur_top_label != expected_label:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_manual_edit",
                            "undone": 0,
                            "requested": steps,
                            "expectedUndoLabel": expected_label,
                            "currentUndoLabel": cur_top_label,
                            "error": "检测到本轮之后存在新的画布操作（当前栈顶：「%s」，预期：「%s」），已拦截撤回以防误撤后续手工编辑。"
                            % (cur_top_label, expected_label),
                        },
                    )
                    return
                stack_verified = True
            elif not force:
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_unverified_stack",
                        "undone": 0,
                        "requested": steps,
                        "requiresConfirm": True,
                        "expectedUndoLabel": expected_label,
                        "currentUndoLabel": cur_top_label,
                        "error": "当前宿主未提供可核验的撤销栈顶事务标签，无法证明栈顶仍是本轮改动；已暂停自动撤回以防误撤后续手工编辑（请核对画布后手工确认或使用 Ctrl+Z）。",
                    },
                )
                return
        elif not force:
            self._send_result(
                req_id,
                {
                    "ok": False,
                    "status": "blocked_unverified_stack",
                    "undone": 0,
                    "requested": steps,
                    "requiresConfirm": True,
                    "error": "无法读取 KLayout 撤销栈状态，无法核实栈顶事务归属；已暂停自动撤回以防误撤手工编辑。",
                },
            )
            return

        # 3b. Disambiguate identical transaction labels (e.g. two turns both titled `klink: insert 1 mixed shapes on TOP`!)
        #     via live recursive geometry fingerprint, fail-closed timeout check, redo-state drift, duplicate-label guard,
        #     interleaved-turn lock, prior order-mismatch lock on force, and prior force-undo lock.
        if tracked_entry is not None and (
            tracked_entry.get("force_attempted")
            or tracked_entry.get("turn_contiguous") is False
            or (force and tracked_entry.get("order_mismatch_detected"))
        ):
            stack_verified = False

        req_extra_cells: list[str] = []
        if tracked_entry is not None:
            for _ws in tracked_entry.get("write_steps") or []:
                if isinstance(_ws, dict):
                    for _ec in _ws.get("extra_cells") or []:
                        if _ec and _ec not in req_extra_cells:
                            req_extra_cells.append(str(_ec))

        pre_revert_fp: Optional[dict[str, Any]] = None
        if expected_geom_hash:
            live_fp = capture_cell_geometry_fingerprint(call_klink, req_cell, extra_cells=req_extra_cells)
            pre_revert_fp = live_fp
            if not live_fp.get("available"):
                # Fail closed on shape.query timeout / RPC failure when post_geom_hash exists!
                stack_verified = False
                if not force:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_unverified_stack",
                            "undone": 0,
                            "requested": steps,
                            "requiresConfirm": True,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": "撤回前读取画布几何快照失败或超时，无法核验当前画布是否与本轮结束状态一致；已暂停自动撤回以防误撤其他轮次或手工修改。",
                        },
                    )
                    return
            elif not live_fp.get("complete"):
                stack_verified = False
                if not force:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_unverified_stack",
                            "undone": 0,
                            "requested": steps,
                            "requiresConfirm": True,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": "当前单元或子单元层次无法完整生成几何指纹（可能超出上限或实例查询失败），无法核验撤回前的画布几何状态，已暂停自动撤回。",
                        },
                    )
                    return
            elif live_fp.get("hash") != expected_geom_hash:
                stack_verified = False
                if not force:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_canvas_changed",
                            "undone": 0,
                            "requested": steps,
                            "requiresConfirm": True,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": "检测到当前画布几何与本轮写入结束时不一致（可能已在主窗口撤销、或外部写入了同名事务），已拦截撤回以防误撤其他轮次或手工修改。",
                        },
                    )
                    return
        else:
            if tracked_entry is not None and tracked_entry.get("post_geom_incomplete"):
                stack_verified = False
                if not force:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_unverified_stack",
                            "undone": 0,
                            "requested": steps,
                            "requiresConfirm": True,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": "本轮写入结束时未能生成完整几何指纹（例如子实例查询失败或图形超限），无法核验撤销栈归属，已暂停自动撤回。",
                        },
                    )
                    return
            # No geometry fingerprint captured (e.g. mock host without shape.query):
            # Guard against (a) native undo leaving has_redo=True when end-of-turn had has_redo=False,
            # and (b) multiple un-reverted turns sharing the exact same undo_label!
            exp_redo = tracked_entry.get("expected_has_redo") if tracked_entry is not None else None
            if isinstance(st, dict) and exp_redo is False and st.get("has_redo") is True:
                stack_verified = False
                if not force:
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": "blocked_canvas_changed",
                            "undone": 0,
                            "requested": steps,
                            "requiresConfirm": True,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": "检测到主窗口已执行过撤销操作（存在可重做记录），无法确认栈顶仍属于本轮，已拦截撤回以防误撤更早轮次。",
                        },
                    )
                    return
            if expected_label and len(active_turns) >= 2:
                same_lbl_cnt = sum(1 for r in active_turns if str(r.get("undo_top_label") or "").strip() == expected_label)
                if same_lbl_cnt >= 2:
                    stack_verified = False
                    if not force:
                        self._send_result(
                            req_id,
                            {
                                "ok": False,
                                "status": "blocked_unverified_stack",
                                "undone": 0,
                                "requested": steps,
                                "requiresConfirm": True,
                                "stackVerified": False,
                                "turnReverted": False,
                                "error": "多轮写入共用相同事务描述「%s」且缺少几何指纹核验，无法唯一确认栈顶归属，已暂停自动撤回以防误撤其他轮次。"
                                % expected_label,
                            },
                        )
                        return

        # 4. Execute verified undo steps via KLink before/after receipt.
        #    When `stack_verified` is True and per-step or turn pre-state fingerprints exist,
        #    verify each step's post-undo geometry against its recorded `pre_geom_hash`.
        #    CRITICAL P0 GUARD: If this host supports geometry snapshots (e.g. `post_geom_complete` /
        #    `post_geom_available` is True) yet ANY write step is missing its `pre_geom_hash` (e.g.
        #    pre-write `shape.query` timed out!), we CANNOT verify post-undo ownership against
        #    delete+redraw/reorder attacks -> FAIL CLOSED BEFORE POPPING ANYTHING!
        raw_write_steps = list(tracked_entry.get("write_steps") or []) if tracked_entry is not None else []
        top_pre_hash = (
            str(tracked_entry.get("pre_geom_hash") or "")
            if (tracked_entry is not None and tracked_entry.get("pre_geom_complete"))
            else ""
        )
        missing_pre_evidence = False
        if raw_write_steps:
            host_has_geom = bool(
                expected_geom_hash
                or any(
                    ws.get("post_geom_available")
                    or ws.get("post_geom_complete")
                    or ws.get("post_geom_error")
                    or ws.get("pre_geom_available")
                    or ws.get("pre_geom_error")
                    for ws in raw_write_steps
                )
            )
            if host_has_geom and any(
                not (ws.get("pre_geom_complete") and ws.get("pre_geom_hash")) for ws in raw_write_steps
            ):
                missing_pre_evidence = True
        elif (
            tracked_entry is not None
            and expected_geom_hash
            and "pre_geom_complete" in tracked_entry
            and not top_pre_hash
        ):
            missing_pre_evidence = True

        if missing_pre_evidence:
            stack_verified = False
            if not force:
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_unverified_stack",
                        "undone": 0,
                        "requested": steps,
                        "requiresConfirm": True,
                        "stackVerified": False,
                        "turnReverted": False,
                        "error": "本轮写入前未能读取完整画布几何快照（可能发生读图超时或图形超限），缺少撤后前态核验依据，无法排除删除重画或事务顺序变化；已暂停自动撤回以防误撤其他图形，请核对画布后决定是否继续。",
                    },
                )
                return

        use_step_chain = (
            stack_verified
            and not force
            and bool(raw_write_steps)
            and sum(max(1, int(ws.get("undo_steps") or 1)) for ws in raw_write_steps) == steps
            and all(bool(ws.get("pre_geom_complete") and ws.get("pre_geom_hash")) for ws in raw_write_steps)
        )

        def _invalidate_drc_cache() -> None:
            revs = self._session_drc_cache.setdefault("revisions", {})
            revs[stack_key] = int(revs.get(stack_key) or 0) + 1
            drc_cache_map = self._session_drc_cache.setdefault("drc_cache", {})
            bucket = drc_cache_map.get(stack_key)
            if isinstance(bucket, dict):
                if isinstance(bucket.get("by_cell"), dict):
                    for crec in bucket["by_cell"].values():
                        if isinstance(crec, dict):
                            crec["report"] = None
                            crec["stale"] = True
                bucket["report"] = None
                bucket["stale"] = True

        def _auto_redo_and_reply(
            popped_n: int,
            cause_msg: str,
            *,
            pre_redo_hash: str = "",
            chain_hashes: Optional[dict[int, str]] = None,
        ) -> None:
            """Attempt lossless `edit.redo` recovery after a post-undo ownership mismatch.

            Full 3-outcome reconciliation covering ALL redo receipt anomalies
            (`timeout`, `error`, `partial`, `noop`, malformed `{}`, AND `completed` with failed readback):
            1. Proven restored (`chk_hash == pre_rev_hash` AND `stack_top_matches`, regardless of redo receipt error/noop/timeout!)
               -> `blocked_transaction_mismatch, undone=0, restoredViaRedo=True, undoneConfirmed=True`.
            2. Proven exact non-zero net undone (`chk_hash` uniquely matches `chain_hashes[m]` for `1 <= m <= popped_n`)
               -> `recovery_failed, undone=m, undoneConfirmed=True, canvasState="changed"`.
            3. Every other case (readback failed/incomplete, stack mismatch, anomalous receipt without proof, or unknown hash)
               -> `recovery_failed, undoneConfirmed=False, canvasState="unknown"`, NEVER fabricating an exact count or
               contradicting `"实际净撤回 0 步，画布已发生变动"`!
            """
            from agent_core.tools.verify import read_edit_status_sig

            if tracked_entry is not None:
                tracked_entry["order_mismatch_detected"] = True
            if popped_n <= 0:
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_transaction_mismatch",
                        "undone": 0,
                        "requested": steps,
                        "requiresConfirm": True,
                        "restoredViaRedo": True,
                        "undoneConfirmed": True,
                        "canvasState": "restored",
                        "stackVerified": False,
                        "turnReverted": False,
                        "error": "%s；未执行任何撤回（净撤回 0 步，未标为已撤回）。" % cause_msg,
                    },
                )
                return

            pre_rev_hash = (
                str(pre_revert_fp.get("hash") or "")
                if (isinstance(pre_revert_fp, dict) and pre_revert_fp.get("available") and pre_revert_fp.get("complete"))
                else expected_geom_hash
            )
            if not pre_redo_hash and pre_rev_hash:
                _pr_fp = capture_cell_geometry_fingerprint(call_klink, req_cell, extra_cells=req_extra_cells)
                if _pr_fp.get("available") and _pr_fp.get("complete"):
                    pre_redo_hash = str(_pr_fp.get("hash") or "")

            known_hashes: dict[int, str] = {}
            if pre_rev_hash:
                known_hashes[0] = pre_rev_hash
            if isinstance(chain_hashes, dict):
                for k_step, h_val in chain_hashes.items():
                    if isinstance(k_step, int) and 0 <= k_step <= popped_n and str(h_val or ""):
                        known_hashes[k_step] = str(h_val)
            if pre_redo_hash:
                known_hashes[popped_n] = pre_redo_hash

            redo_res = execute_verified_edit_steps(call_klink, "redo", popped_n, timeout=10.0)
            redone = int(redo_res.get("done") or 0)
            redo_ok = bool(redo_res.get("ok")) and redone == popped_n
            redo_status = str(redo_res.get("status") or "error")
            receipt_anomalous = bool(redo_res.get("receipt_anomalous"))

            # ALWAYS perform live post-redo readback when pre_rev_hash is known (essential whenever redo succeeded
            # on KLayout yet its receipt timed out, raised an error, or came back malformed/noop!).
            chk_fp = (
                capture_cell_geometry_fingerprint(call_klink, req_cell, extra_cells=req_extra_cells)
                if pre_rev_hash
                else {"available": False, "complete": False, "hash": ""}
            )
            chk_esig = read_edit_status_sig(call_klink) if pre_revert_esig is not None else None
            chk_complete = bool(chk_fp.get("available") and chk_fp.get("complete"))
            chk_hash = str(chk_fp.get("hash") or "") if chk_complete else ""

            stack_top_matches = True
            if pre_revert_esig is not None:
                if chk_esig is None:
                    stack_top_matches = False
                else:
                    stack_top_matches = (
                        bool(chk_esig[0]) == bool(pre_revert_esig[0])
                        and str(chk_esig[2]) == str(pre_revert_esig[2])
                        and bool(chk_esig[1]) == bool(pre_revert_esig[1])
                    )

            restored = False
            receipt_lost_reconciled = False
            readback_reason = ""
            if pre_rev_hash:
                if chk_complete and chk_hash == pre_rev_hash and stack_top_matches:
                    restored = True
                    receipt_lost_reconciled = not redo_ok
                elif redo_ok:
                    if not chk_complete:
                        readback_reason = "重做后画布几何回读失败或超时，无法确认恢复状态"
                    elif chk_hash == pre_rev_hash and not stack_top_matches:
                        readback_reason = "重做后画布几何虽接近原状，但撤销/重做栈顶状态与点击前不一致"
                    else:
                        readback_reason = "重做后画布几何与点击前状态不一致"
                elif chk_complete and chk_hash == pre_rev_hash and not stack_top_matches:
                    readback_reason = "重做后撤销/重做栈顶状态核验未通过"
            elif redo_ok and stack_top_matches:
                restored = True
            elif redo_ok and not stack_top_matches:
                readback_reason = "重做后撤销/重做栈顶状态核验未通过"

            if restored:
                msg_restored = (
                    "%s；自动重做回执虽发生异常/超时（%s），但经实时画布与撤销栈回读核实已恢复原状（净撤回 0 步，未标为已撤回）。"
                    % (cause_msg, redo_status)
                    if receipt_lost_reconciled
                    else "%s；已自动重做并经画布读回核实恢复原状（净撤回 0 步，未标为已撤回）。" % cause_msg
                )
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "blocked_transaction_mismatch",
                        "undone": 0,
                        "requested": steps,
                        "requiresConfirm": True,
                        "restoredViaRedo": True,
                        "receiptLostReconciled": receipt_lost_reconciled,
                        "undoneConfirmed": True,
                        "canvasState": "restored",
                        "stackVerified": False,
                        "turnReverted": False,
                        "error": msg_restored,
                    },
                )
                return

            # Recovery did NOT restore the pre-click canvas (or could not be confirmed).
            _invalidate_drc_cache()
            if tracked_entry is not None:
                tracked_entry["force_attempted"] = True
            redo_err = str(redo_res.get("error") or readback_reason or ("重做状态：%s" % redo_status))

            # Outcome 2: Determine whether we have PROOF of exact non-zero net undone (`1 <= m <= popped_n`).
            proven_net_undone: Optional[int] = None
            if pre_rev_hash:
                if chk_complete and chk_hash and chk_hash != pre_rev_hash:
                    matched_steps = [
                        m for m, h in known_hashes.items() if 1 <= m <= popped_n and h == chk_hash
                    ]
                    if len(matched_steps) == 1:
                        proven_net_undone = matched_steps[0]
            else:
                # Legacy host without geometry fingerprints: only trust deterministic stack-empty `noop`/`partial`
                if (
                    redo_status in ("noop", "partial")
                    and not receipt_anomalous
                    and 0 <= redone < popped_n
                ):
                    proven_net_undone = popped_n - redone

            if proven_net_undone is not None and 1 <= proven_net_undone <= popped_n:
                actual_redone = popped_n - proven_net_undone
                self._send_result(
                    req_id,
                    {
                        "ok": False,
                        "status": "recovery_failed",
                        "undone": proven_net_undone,
                        "requested": steps,
                        "restoredViaRedo": False,
                        "undoneConfirmed": True,
                        "canvasState": "changed",
                        "stackVerified": False,
                        "turnReverted": False,
                        "error": "%s；尝试自动重做恢复失败（%s），当前实际净撤回 %d 步（已撤回 %d 步、重做恢复 %d 步），画布已发生变动且未标为已撤回，请立即在 KLayout 中核对画布与撤销栈！"
                        % (cause_msg, redo_err, proven_net_undone, popped_n, actual_redone),
                    },
                )
                return

            # Outcome 3: Unconfirmed / ambiguous / contradictory state — NEVER fabricate an exact confirmed count!
            net_est = max(0, popped_n - redone)
            self._send_result(
                req_id,
                {
                    "ok": False,
                    "status": "recovery_failed",
                    "undone": net_est,
                    "requested": steps,
                    "restoredViaRedo": False,
                    "undoneConfirmed": False,
                    "canvasState": "unknown",
                    "stackVerified": False,
                    "turnReverted": False,
                    "error": "%s；自动重做恢复未通过完整回读核验（%s），当前实际净撤回步数未知（可能为 0 至 %d 步），未标为已撤回，请立即在 KLayout 中核对画布与撤销栈！"
                    % (cause_msg, redo_err, popped_n),
                },
            )

        if use_step_chain:
            popped_total = 0
            cur_chain_hash = (
                str(pre_revert_fp.get("hash") or "")
                if (isinstance(pre_revert_fp, dict) and pre_revert_fp.get("available") and pre_revert_fp.get("complete"))
                else expected_geom_hash
            )
            step_chain_hashes: dict[int, str] = {}
            if cur_chain_hash:
                step_chain_hashes[0] = cur_chain_hash
            for step_idx in range(len(raw_write_steps) - 1, -1, -1):
                ws = raw_write_steps[step_idx]
                ws_steps = max(1, int(ws.get("undo_steps") or 1))
                ws_cell = str(ws.get("cell") or req_cell or "")
                ws_extra = list(ws.get("extra_cells") or [])
                ws_post_lbl = str(ws.get("post_undo_label") or "").strip()
                ws_post_hash = str(ws.get("post_geom_hash") or "").strip()
                ws_post_complete = bool(ws.get("post_geom_complete", False))
                ws_pre_hash = str(ws.get("pre_geom_hash") or "").strip()
                ws_pre_complete = bool(ws.get("pre_geom_complete", False))

                # Re-verify stack top & geometry before each intermediate step in a multi-step turn
                if step_idx < len(raw_write_steps) - 1:
                    try:
                        mid_st = call_klink("edit.status", {}, timeout=3.0)
                    except Exception:
                        mid_st = None
                    if not isinstance(mid_st, dict) or mid_st.get("has_undo") is False:
                        _auto_redo_and_reply(
                            popped_total,
                            "多步撤回中途撤销栈已空或不可读",
                            pre_redo_hash=cur_chain_hash,
                            chain_hashes=step_chain_hashes,
                        )
                        return
                    mid_lbl = str(mid_st.get("undo_label") or "").strip()
                    if ws_post_lbl and mid_lbl and mid_lbl != ws_post_lbl:
                        _auto_redo_and_reply(
                            popped_total,
                            "多步撤回中途检测到栈顶事务不匹配（当前：「%s」，预期：「%s」）"
                            % (mid_lbl, ws_post_lbl),
                            pre_redo_hash=cur_chain_hash,
                            chain_hashes=step_chain_hashes,
                        )
                        return
                    if ws_post_complete and ws_post_hash:
                        mid_fp = capture_cell_geometry_fingerprint(call_klink, ws_cell, extra_cells=ws_extra)
                        if (not mid_fp.get("available")) or (not mid_fp.get("complete")) or (mid_fp.get("hash") != ws_post_hash):
                            _auto_redo_and_reply(
                                popped_total,
                                "多步撤回中途检测到画布几何与预期中间态不符（可能存在穿插编辑或事务顺序变化）",
                                pre_redo_hash=str(mid_fp.get("hash") or cur_chain_hash) if mid_fp.get("available") else cur_chain_hash,
                                chain_hashes=step_chain_hashes,
                            )
                            return
                        cur_chain_hash = str(mid_fp.get("hash") or cur_chain_hash)

                before_step_hash = cur_chain_hash or ws_post_hash
                step_res = execute_verified_edit_steps(call_klink, "undo", ws_steps, timeout=10.0)
                step_done = int(step_res.get("done") or 0)
                popped_total += step_done
                if not (bool(step_res.get("ok")) and step_done == ws_steps):
                    st_fail = str(step_res.get("status") or "error")
                    step_num = len(raw_write_steps) - step_idx
                    sub_err = str(step_res.get("error") or "").strip()

                    # Lost-receipt reconciliation for `edit.undo` timeout/error:
                    # Check live canvas geometry to determine whether KLayout ACTUALLY executed this step!
                    reconciled_after_timeout = False
                    undone_confirmed = True
                    canvas_state = "changed" if popped_total > 0 else "unchanged"
                    if st_fail in ("timeout", "error") and step_done < ws_steps:
                        to_fp = capture_cell_geometry_fingerprint(call_klink, ws_cell, extra_cells=ws_extra)
                        if to_fp.get("available") and to_fp.get("complete"):
                            to_hash = str(to_fp.get("hash") or "")
                            if before_step_hash and to_hash == before_step_hash:
                                # Proven 0 effect on this failing step!
                                undone_confirmed = True
                            elif ws_pre_complete and ws_pre_hash and to_hash == ws_pre_hash:
                                # Lost receipt: this step ACTUALLY executed cleanly on KLayout!
                                extra_done = ws_steps - step_done
                                popped_total += extra_done
                                reconciled_after_timeout = True
                                undone_confirmed = True
                                canvas_state = "changed"
                            elif before_step_hash and to_hash != before_step_hash and ws_pre_complete and ws_pre_hash and to_hash != ws_pre_hash:
                                # Lost receipt AND popped the WRONG transaction -> auto-redo recovery immediately!
                                popped_total += max(1, ws_steps - step_done)
                                _auto_redo_and_reply(
                                    popped_total,
                                    "撤回回执超时且实时画布回读发现已弹出非预期事务（画布与本轮写入前状态不符）",
                                    pre_redo_hash=to_hash,
                                    chain_hashes=step_chain_hashes,
                                )
                                return
                            else:
                                undone_confirmed = False
                                canvas_state = "unknown"
                        else:
                            undone_confirmed = False
                            canvas_state = "unknown"

                    if popped_total > 0 or not undone_confirmed:
                        _invalidate_drc_cache()
                        if tracked_entry is not None:
                            tracked_entry["force_attempted"] = True

                    if reconciled_after_timeout:
                        err_fail = (
                            "整轮撤回因回执超时中断，但经实时画布回读确认实际已累计完成 %d/%d 步（画布已变动，请先核对画布避免重复撤回；第 %d/%d 写步：%s）"
                            % (popped_total, steps, step_num, len(raw_write_steps), sub_err or "回执超时")
                        )
                    elif not undone_confirmed:
                        err_fail = (
                            "整轮撤回中断（已确认 %d/%d 步，第 %d/%d 写步撤回%s且无法回读确认是否已生效，画布状态未知，可能已执行至 %d/%d 步，请立即在 KLayout 中核对画布避免重复撤回：%s）"
                            % (
                                popped_total,
                                steps,
                                step_num,
                                len(raw_write_steps),
                                "超时" if st_fail == "timeout" else "失败",
                                min(steps, popped_total + (ws_steps - step_done)),
                                steps,
                                sub_err or "状态未知",
                            )
                        )
                    else:
                        err_fail = (
                            "整轮撤回中断（已累计完成 %d/%d 步%s；第 %d/%d 写步撤回%s：%s）"
                            % (
                                popped_total,
                                steps,
                                "，画布已变动，请先核对画布避免重复撤回" if popped_total > 0 else "",
                                step_num,
                                len(raw_write_steps),
                                "超时" if st_fail == "timeout" else "失败",
                                sub_err or ("本步仅确认 %d/%d 步" % (step_done, ws_steps)),
                            )
                        )
                    self._send_result(
                        req_id,
                        {
                            "ok": False,
                            "status": st_fail,
                            "undone": popped_total,
                            "requested": steps,
                            "undoneConfirmed": undone_confirmed,
                            "receiptLostReconciled": reconciled_after_timeout,
                            "canvasState": canvas_state,
                            "stackVerified": False,
                            "turnReverted": False,
                            "error": err_fail,
                        },
                    )
                    return

                # Verify canvas geometry AFTER popping this step matches recorded `pre_geom_hash`!
                if ws_pre_complete and ws_pre_hash:
                    after_fp = capture_cell_geometry_fingerprint(call_klink, ws_cell, extra_cells=ws_extra)
                    if (not after_fp.get("available")) or (not after_fp.get("complete")):
                        _auto_redo_and_reply(
                            popped_total,
                            "撤回后读取画布几何快照失败或超时，无法确认撤回对象归属",
                            chain_hashes=step_chain_hashes,
                        )
                        return
                    after_h = str(after_fp.get("hash") or "")
                    if after_h != ws_pre_hash:
                        _auto_redo_and_reply(
                            popped_total,
                            "检测到撤回后画布与本轮写入前状态不符（事务顺序可能已改变、或原图形曾被删除重画）",
                            pre_redo_hash=after_h,
                            chain_hashes=step_chain_hashes,
                        )
                        return
                    cur_chain_hash = after_h
                    step_chain_hashes[popped_total] = after_h

            if tracked_entry is not None:
                tracked_entry["order_mismatch_detected"] = False
            res = {"ok": True, "status": "completed", "done": popped_total}
        else:
            if force and (raw_write_steps or top_pre_hash):
                # Explicit `force=True` bypasses post-undo pre-state verification -> never claim stackVerified=True!
                stack_verified = False
            before_raw_hash = (
                str(pre_revert_fp.get("hash") or "")
                if (isinstance(pre_revert_fp, dict) and pre_revert_fp.get("available") and pre_revert_fp.get("complete"))
                else expected_geom_hash
            )
            res = execute_verified_edit_steps(call_klink, "undo", steps, timeout=10.0)
            if stack_verified and not force and bool(res.get("ok")) and int(res.get("done") or 0) == steps and top_pre_hash:
                after_fp = capture_cell_geometry_fingerprint(call_klink, req_cell, extra_cells=req_extra_cells)
                if (not after_fp.get("available")) or (not after_fp.get("complete")):
                    _auto_redo_and_reply(
                        int(res.get("done") or 0),
                        "撤回后读取画布几何快照失败或超时，无法确认撤回对象归属",
                    )
                    return
                after_h = str(after_fp.get("hash") or "")
                if after_h != top_pre_hash:
                    _auto_redo_and_reply(
                        int(res.get("done") or 0),
                        "检测到撤回后画布与本轮写入前状态不符（事务顺序可能已改变、或原图形曾被删除重画）",
                        pre_redo_hash=after_h,
                    )
                    return
            elif str(res.get("status") or "") in ("timeout", "error") and before_raw_hash:
                # Reconcile lost-receipt timeout/error on non-chain path too
                to_fp = capture_cell_geometry_fingerprint(call_klink, req_cell, extra_cells=req_extra_cells)
                _invalidate_drc_cache()
                if tracked_entry is not None:
                    tracked_entry["force_attempted"] = True
                if to_fp.get("available") and to_fp.get("complete"):
                    to_h = str(to_fp.get("hash") or "")
                    if top_pre_hash and to_h == top_pre_hash and to_h != before_raw_hash:
                        res["done"] = steps
                        res["undoneConfirmed"] = True
                        res["receiptLostReconciled"] = True
                        res["canvasState"] = "changed"
                        res["error"] = "撤回回执异常/超时，但经实时画布回读确认实际已执行 %d/%d 步（画布已变动，请核对画布避免重复撤回）。" % (steps, steps)
                    elif to_h == before_raw_hash:
                        res["undoneConfirmed"] = True
                        res["canvasState"] = "unchanged"
                    elif to_h != before_raw_hash and top_pre_hash and to_h != top_pre_hash and stack_verified and not force:
                        _auto_redo_and_reply(
                            steps,
                            "撤回回执超时且实时画布回读发现已弹出非预期事务（画布与本轮写入前状态不符）",
                            pre_redo_hash=to_h,
                        )
                        return
                    else:
                        res["undoneConfirmed"] = False
                        res["canvasState"] = "unknown"
                else:
                    res["undoneConfirmed"] = False
                    res["canvasState"] = "unknown"

        done = int(res.get("done") or 0)
        status = str(res.get("status") or "error")
        ok = bool(res.get("ok")) and done == steps

        # Any executed undo step mutates canvas geometry -> immediately bump document revision & invalidate DRC cache!
        if done > 0:
            _invalidate_drc_cache()

        if ok:
            if stack_verified:
                if tracked_entry is not None:
                    tracked_entry["reverted"] = True
                elif active_turns and not turn_id:
                    active_turns[-1]["reverted"] = True
                try:
                    self.memory.mark_last_episode_undone(self.store.project_id, turn_id=turn_id)
                except Exception:
                    pass
                self._send_result(
                    req_id,
                    {
                        "ok": True,
                        "status": "completed",
                        "undone": done,
                        "requested": steps,
                        "turnId": turn_id,
                        "stackVerified": True,
                        "turnReverted": True,
                    },
                )
                return

            # Force-undo executed without verifiable stack-top ownership:
            # Mark force_attempted so subsequent retries cannot falsely verify via same-label match,
            # report actual popped steps honestly, and NEVER mark this turn reverted or unblock earlier turns!
            if tracked_entry is not None:
                tracked_entry["force_attempted"] = True
            self._send_result(
                req_id,
                {
                    "ok": True,
                    "status": "forced_unverified",
                    "undone": done,
                    "requested": steps,
                    "turnId": turn_id,
                    "stackVerified": False,
                    "turnReverted": False,
                    "warning": "已按手工确认从撤销栈执行 %d 步撤销，但无法核实所撤步骤是否属于本轮；未将本轮标为已撤回，请核对画布。"
                    % done,
                },
            )
            return

        err_msg = str(res.get("error") or "")
        if not err_msg:
            if status == "partial":
                err_msg = "仅实际撤回 %d/%d 步（撤销栈已耗尽），请核对画布几何状态。" % (done, steps)
            elif status == "noop":
                err_msg = "未能撤回任何步骤（实际 0/%d 步，撤销栈为空或未变化）。" % steps
            else:
                err_msg = "撤回未完成（状态：%s，已确认 %d/%d 步）。" % (status, done, steps)
        fail_payload: dict[str, Any] = {
            "ok": False,
            "status": status,
            "undone": done,
            "requested": steps,
            "error": err_msg,
        }
        if "undoneConfirmed" in res:
            fail_payload["undoneConfirmed"] = bool(res["undoneConfirmed"])
        if "canvasState" in res:
            fail_payload["canvasState"] = str(res["canvasState"])
        if "receiptLostReconciled" in res:
            fail_payload["receiptLostReconciled"] = bool(res["receiptLostReconciled"])
        self._send_result(req_id, fail_payload)

    def _handle_focus_bbox(self, req_id: Any, params: dict[str, Any]) -> None:
        bb = params.get("bbox_um")
        if not isinstance(bb, list) or len(bb) != 4:
            self._send_result(req_id, {"ok": False, "error": "invalid bbox_um"})
            return
        try:
            b = [float(v) for v in bb]
            w, h = max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1])
            padded = [b[0] - w * 0.2, b[1] - h * 0.2, b[2] + w * 0.2, b[3] + h * 0.2]
            call_klink("view.zoom_box", {"bbox_um": padded})
            call_klink(
                "view.highlight",
                {"boxes_um": [b], "color": "#2563EB", "line_width": 3, "halo": True, "expire_s": 8},
            )
            self._send_result(req_id, {"ok": True})
        except Exception as exc:
            self._send_result(req_id, {"ok": False, "error": str(exc)})

    def _handle_selection_peek(self, req_id: Any) -> None:
        try:
            sel = call_klink("selection.get", {"limit": 20}, timeout=2.0) or {}
            count = int(sel.get("count") or len(sel.get("objects") or []))
            objs = sel.get("objects") or []
            cells = list(
                dict.fromkeys(
                    str(o.get("target_cell") or o.get("cell") or "")
                    for o in objs
                    if isinstance(o, dict) and (o.get("target_cell") or o.get("cell"))
                )
            )
            self._send_result(req_id, {"ok": True, "count": count, "cells": cells[:4]})
        except Exception:
            self._send_result(req_id, {"ok": False, "count": 0, "cells": []})

    def _start_prompt_worker(self, req_id: Any, params: dict[str, Any]) -> None:
        self._bind_layout(params)
        cancel_ev = threading.Event()
        with self._worker_lock:
            if self._active_cancel is not None:
                self._active_cancel.set()
            if self._reflect_cancel is not None:
                self._reflect_cancel.set()
            self._active_cancel = cancel_ev

        def _run() -> None:
            try:
                prompt_blocks = params.get("prompt") or []
                parts = []
                for blk in prompt_blocks:
                    if isinstance(blk, dict) and blk.get("type") == "text":
                        parts.append(str(blk.get("text") or ""))
                    elif isinstance(blk, str):
                        parts.append(blk)
                user_text = "\n".join(parts).strip() or "请分析我发来的图片或当前版图。"

                img_urls: list[str] = []
                for att in params.get("attachments") or []:
                    if isinstance(att, dict) and att.get("kind") == "image":
                        url = file_to_data_url(str(att.get("path") or ""))
                        if url:
                            img_urls.append(url)

                provider = self._build_provider()
                harness = AgentHarness(
                    provider=provider,
                    registry=self.registry,
                    store=self.store,
                    klink_call=call_klink,
                    emit_update=self._emit_update,
                    request_permission=lambda p: self._request_permission(p, cancel_ev),
                    ask_user=lambda p: self._ask_user(p, cancel_ev),
                    memory_store=self.memory,
                    vision_critic_fn=self._build_vision_critic_fn(),
                    session_state=self._session_drc_cache,
                )
                out = harness.run_turn(
                    user_text,
                    access_mode=self.access_mode,
                    effort=self.effort,
                    image_data_urls=img_urls,
                    cancel_event=cancel_ev,
                )
                self.store = harness.store
                cp = out.get("checkpoint") or {}
                if int(cp.get("writes_count") or 0) > 0 or int(cp.get("undo_steps") or 0) > 0:
                    self._turn_undo_stack.setdefault(self.store.project_id, []).append(
                        {
                            "turn_id": str(cp.get("turn_id") or ""),
                            "layout_path": str(cp.get("layout_path") or self.store.layout_path),
                            "cell": str(cp.get("active_cell") or ""),
                            "undo_steps": int(cp.get("undo_steps") or 1),
                            "undo_top_label": str(cp.get("undo_top_label") or ""),
                            "expected_has_redo": cp.get("expected_has_redo"),
                            "pre_geom_hash": str(cp.get("pre_geom_hash") or ""),
                            "pre_geom_complete": bool(cp.get("pre_geom_complete", False)),
                            "post_geom_hash": str(cp.get("post_geom_hash") or ""),
                            "post_geom_complete": bool(cp.get("post_geom_complete", False)),
                            "post_geom_incomplete": bool(cp.get("post_geom_incomplete", False)),
                            "turn_contiguous": bool(cp.get("turn_contiguous", True)),
                            "write_steps": [dict(ws) for ws in (cp.get("write_steps") or []) if isinstance(ws, dict)],
                            "force_attempted": False,
                            "reverted": False,
                        }
                    )
                tinfo = out.get("tech_info") or {}
                if tinfo.get("tech_id"):
                    self.current_tech_id = str(tinfo["tech_id"])
                    self.current_tech_label = str(tinfo.get("label") or tinfo["tech_id"])
                self._send_result(req_id, {"stopReason": out.get("stopReason") or "end_turn"})
                if out.get("stopReason") != "cancelled":
                    self._schedule_post_turn_reflection(out)
            except Exception as exc:
                _log(traceback.format_exc())
                self._send_error(req_id, -32000, str(exc))
            finally:
                with self._worker_lock:
                    if self._active_cancel is cancel_ev:
                        self._active_cancel = None

        th = threading.Thread(target=_run, name="agent-turn", daemon=True)
        with self._worker_lock:
            self._active_thread = th
        th.start()

    def serve_forever(self) -> None:
        _log(
            "ready v%s provider=%s profile=%s project=%s"
            % (__version__, self.provider_kind, self.profile, self.store.project_id)
        )
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                _log("skip non-json line: " + line[:160])
                continue
            if not isinstance(msg, dict):
                continue
            try:
                self.handle_message(msg)
            except Exception:
                _log(traceback.format_exc())
                if msg.get("id") is not None:
                    self._send_error(msg.get("id"), -32603, "internal error")


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    provider_kind = "ollama" if "--ollama" in sys.argv else "openai_compat"
    server = AcpAgentServer(provider_kind=provider_kind)
    server.serve_forever()


if __name__ == "__main__":
    main()
