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
from agent_core.harness import AgentHarness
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
        self.registry = build_default_registry()
        self.session_id: Optional[str] = None
        self.access_mode: str = mode_from_params(None)
        self.effort: str = normalize_effort(os.environ.get("AGENT_CHANNEL_EFFORT") or "none")

        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_requests: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._next_outgoing_id = 10_000

        self._worker_lock = threading.Lock()
        self._active_cancel: Optional[threading.Event] = None
        self._active_thread: Optional[threading.Thread] = None

    def _build_provider(self):
        if self.provider_kind == "ollama":
            return OllamaProvider()
        settings = load_provider_settings(self.profile)
        return OpenAICompatProvider(
            api_key=settings.get("api_key") or "",
            base_url=settings.get("base_url") or "https://api.deepseek.com",
            model=settings.get("model") or "deepseek-flash",
            supports_thinking=settings.get("thinking"),
            user_id="klayout-" + self.store.project_id,
            name=self.profile or "deepseek",
        )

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
            self.store = self.store.rebind(raw)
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
                    },
                    "agentInfo": {
                        "name": "klayout-vertical-agent",
                        "title": "KLayout Vertical Agent v3",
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

        if req_id is not None:
            self._send_error(req_id, -32601, "method not found: %s" % method)

    def _handle_revert_turn(self, req_id: Any, params: dict[str, Any]) -> None:
        steps = max(1, min(30, int(params.get("steps") or 1)))
        done = 0
        try:
            for _ in range(steps):
                r = call_klink("edit.undo", {}) or {}
                if r.get("undone") is False and not r.get("has_undo"):
                    break
                done += 1
            self._send_result(req_id, {"ok": True, "undone": done, "requested": steps})
        except Exception as exc:
            self._send_result(req_id, {"ok": False, "error": str(exc), "undone": done})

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
                )
                out = harness.run_turn(
                    user_text,
                    access_mode=self.access_mode,
                    effort=self.effort,
                    image_data_urls=img_urls,
                    cancel_event=cancel_ev,
                )
                self._send_result(req_id, {"stopReason": out.get("stopReason") or "end_turn"})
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
    provider_kind = "ollama" if "--ollama" in sys.argv else "openai_compat"
    server = AcpAgentServer(provider_kind=provider_kind)
    server.serve_forever()


if __name__ == "__main__":
    main()
