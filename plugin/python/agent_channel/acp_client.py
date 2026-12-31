"""ACP JSON-RPC client over QProcess stdio (v3: cooperative cancel, ask_user, checkpoints)."""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

import pya

from .backends import klink_mcp_server

CLIENT_INFO = {
    "name": "klayout-agent-channel",
    "title": "KLayout Vertical Agent Dock",
    "version": "0.5.10",
}

EXTERNAL_SYSTEM_PROMPT = (
    "你是嵌在 KLayout 侧栏的垂直版图设计助手。使用 klink MCP 查询、规划、参数化绘制并验证当前版图。"
    "坐标统一使用 µm，重复结构优先建子单元再实例化，绝不编造客户 PDK，默认不自动存盘。用简体中文回复。"
)


class AcpClient:
    def __init__(self) -> None:
        self.proc: Optional[pya.QProcess] = None
        self._buf = ""
        self._err = ""
        self._next_id = 1
        self._pending: dict[int, dict[str, Any]] = {}
        self.session_id: Optional[str] = None
        self.busy = False
        self.backend_id = ""
        self.layout_path = ""
        self.doc_id = ""
        self.klink_port = ""
        self.access_mode = "approve"
        self.thinking = False
        self.thinking_effort = "none"
        self._stopping = False
        self._timers: list[Any] = []
        self.on_event: Optional[Callable[[str, Any], None]] = None

    def _emit(self, kind: str, payload: Any = None) -> None:
        if self.on_event is not None:
            self.on_event(kind, payload)

    def running(self) -> bool:
        if self.proc is None:
            return False
        try:
            state = self.proc.state
            if callable(state):
                state = state()
            return int(state) != 0
        except Exception:
            return False

    def start(self, spec: dict) -> None:
        self.stop()
        self.backend_id = spec.get("id") or ""
        self.session_id = None
        self._buf = ""
        self._err = ""
        proc = pya.QProcess()
        try:
            proc.setProcessChannelMode(pya.QProcess.SeparateChannels)
        except Exception:
            pass
        try:
            env = pya.QProcessEnvironment.systemEnvironment()
            for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE", "PYTHONNOUSERSITE"):
                try:
                    env.remove(key)
                except Exception:
                    pass
            env.insert("PYTHONUNBUFFERED", "1")
            env.insert("PYTHONIOENCODING", "utf-8")
            extra_env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
            layout = str(self.layout_path or extra_env.get("AGENT_CHANNEL_LAYOUT") or "")
            if layout:
                self.layout_path = layout
                env.insert("AGENT_CHANNEL_LAYOUT", layout)
            access = str(self.access_mode or extra_env.get("AGENT_CHANNEL_ACCESS") or "approve")
            self.access_mode = access
            env.insert("AGENT_CHANNEL_ACCESS", access)
            env.insert("AGENT_CHANNEL_THINKING", "1" if self.thinking else "0")
            env.insert("AGENT_CHANNEL_EFFORT", str(self.thinking_effort or "none"))
            for key, value in extra_env.items():
                if not key or value is None:
                    continue
                if str(key).upper() in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
                    continue
                env.insert(str(key), str(value))
            try:
                # Never hardcode a personal local proxy (breaks external teams without local proxy!).
                # Always preserve user/system proxy env vars while ensuring loopback bypasses any proxy.
                existing_no_proxy = str(env.value("NO_PROXY") or env.value("no_proxy") or "").strip()
                loopback_hosts = ["localhost", "127.0.0.1", "::1"]
                parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
                for host in loopback_hosts:
                    if host not in parts:
                        parts.append(host)
                merged_no_proxy = ",".join(parts)
                env.insert("NO_PROXY", merged_no_proxy)
                env.insert("no_proxy", merged_no_proxy)
            except Exception:
                pass
            proc.setProcessEnvironment(env)
        except Exception:
            pass
        cwd = spec.get("cwd")
        if cwd:
            proc.setWorkingDirectory(str(cwd))

        proc.readyReadStandardOutput += self._on_stdout
        proc.readyReadStandardError += self._on_stderr
        proc.finished += self._on_finished
        self.proc = proc
        self._stopping = False

        program = spec["program"]
        args = list(spec.get("args") or [])
        try:
            qargs = pya.QStringList()
            for item in args:
                qargs.append(str(item))
            proc.start(program, qargs)
        except Exception:
            try:
                proc.start(program, args)
            except Exception as exc:
                self._emit("error", "无法启动 Agent：%s" % exc)
                return
        self._emit("status", "正在连接…")
        self._later(350, self._handshake)

    def _later(self, ms: int, fn) -> None:
        timer = pya.QTimer()
        timer.setSingleShot(True)

        def _fire(*_args):
            try:
                self._timers.remove(timer)
            except ValueError:
                pass
            fn()

        timer.timeout += _fire
        self._timers.append(timer)
        timer.start(int(ms))

    def stop(self) -> None:
        self._stopping = True
        proc = self.proc
        self.proc = None
        self.session_id = None
        self.busy = False
        self._pending.clear()
        if proc is None:
            return
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.waitForFinished(800)
        except Exception:
            pass

    def send_prompt(self, text: str, attachments: Optional[list] = None) -> None:
        if not self.session_id:
            self._emit("error", "尚未建立会话，请先连接。")
            return
        if self.busy:
            self._emit("error", "上一轮还在进行中，请先停止或等待完成。")
            return
        self.busy = True
        params: dict[str, Any] = {
            "sessionId": self.session_id,
            "prompt": [{"type": "text", "text": text}],
            "layoutPath": self.layout_path or "",
        }
        if self.doc_id and not self.layout_path:
            params["docId"] = self.doc_id
        if self.klink_port:
            params["klinkPort"] = self.klink_port
        if self.access_mode:
            params["accessMode"] = self.access_mode
        params["thinking"] = "1" if self.thinking else "0"
        params["reasoning_effort"] = str(self.thinking_effort or ("high" if self.thinking else "none"))
        if attachments:
            slim = [
                {
                    "kind": str(item.get("kind") or "file"),
                    "name": str(item.get("name") or ""),
                    "path": str(item.get("path") or ""),
                }
                for item in attachments
                if isinstance(item, dict) and item.get("path")
            ]
            if slim:
                params["attachments"] = slim
        self._request("session/prompt", params, self._on_prompt_done)

    def cancel(self) -> None:
        """Cooperative cancellation: notifies server without killing subprocess."""
        if self.session_id and self.running():
            try:
                self._notify("session/cancel", {"sessionId": self.session_id})
            except Exception:
                pass
        for req_id, waiter in list(self._pending.items()):
            method = waiter.get("method")
            if method == "session/request_permission":
                try:
                    self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"outcome": {"outcome": "cancelled"}},
                        }
                    )
                except Exception:
                    pass
                self._pending.pop(req_id, None)
            elif method == "session/ask_user":
                try:
                    self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"cancelled": True},
                        }
                    )
                except Exception:
                    pass
                self._pending.pop(req_id, None)
        self._emit("permission_clear", None)
        self._emit("ask_user_clear", None)
        # External agy backend may not honor cooperative cancel; fallback if still busy after 3s
        if self.backend_id == "agy":
            self.busy = False
            self.stop()
            self._emit("cancelled", None)

    def answer_permission(self, option_id: str) -> None:
        target = None
        for req_id, waiter in list(self._pending.items()):
            if waiter.get("method") == "session/request_permission":
                target = req_id
                break
        if target is None:
            return
        self._pending.pop(target, None)
        self._write(
            {
                "jsonrpc": "2.0",
                "id": target,
                "result": {"outcome": {"outcome": "selected", "optionId": option_id}},
            }
        )
        self._emit("permission_clear", None)

    def answer_ask_user(self, selected: list[str], answer: str = "", cancelled: bool = False) -> None:
        target = None
        for req_id, waiter in list(self._pending.items()):
            if waiter.get("method") == "session/ask_user":
                target = req_id
                break
        if target is None:
            return
        self._pending.pop(target, None)
        result = {"cancelled": True} if cancelled else {"cancelled": False, "selected": list(selected), "answer": answer}
        self._write({"jsonrpc": "2.0", "id": target, "result": result})
        self._emit("ask_user_clear", None)

    def revert_turn(
        self,
        steps: int,
        callback: Optional[Callable[[dict], None]] = None,
        *,
        turn_id: str = "",
        layout_path: str = "",
        doc_id: str = "",
        expected_undo_label: str = "",
        force: bool = False,
    ) -> None:
        if not self.running():
            if callback:
                callback({"result": {"ok": False, "status": "disconnected", "undone": 0, "requested": int(max(1, steps)), "error": "Agent 未连接"}})
            return
        params: dict[str, Any] = {"steps": int(max(1, steps))}
        if turn_id:
            params["turnId"] = str(turn_id)
        if layout_path:
            params["layoutPath"] = str(layout_path)
        eff_doc_id = str(doc_id or (self.doc_id if not layout_path else "")).strip()
        if eff_doc_id:
            params["docId"] = eff_doc_id
        if expected_undo_label:
            params["expectedUndoLabel"] = str(expected_undo_label)
        if force:
            params["force"] = True
        self._request("session/revert_turn", params, callback or (lambda _m: None))

    def focus_bbox(self, bbox_um: list[float], callback: Optional[Callable[[dict], None]] = None) -> None:
        if not self.running():
            return
        self._request("session/focus_bbox", {"bbox_um": list(bbox_um)}, callback or (lambda _m: None))

    def sync_context(
        self,
        *,
        layout_path: str = "",
        active_cell: str = "",
        klink_port: str = "",
        doc_id: str = "",
    ) -> None:
        """Push live KLayout canvas file/doc_id/cell/port changes immediately to the backend."""
        self.layout_path = str(layout_path or "").strip()
        self.doc_id = "" if self.layout_path else str(doc_id or "").strip()
        if klink_port:
            self.klink_port = str(klink_port).strip()
        if not self.running() or not self.session_id or self.backend_id == "agy":
            return
        params: dict[str, Any] = {
            "sessionId": self.session_id,
            "layoutPath": self.layout_path,
            "activeCell": str(active_cell or "").strip(),
        }
        if self.doc_id:
            params["docId"] = self.doc_id
        if self.klink_port:
            params["klinkPort"] = self.klink_port
        try:
            self._notify("session/sync_context", params)
        except Exception:
            pass

    def peek_selection(self, callback: Callable[[dict], None]) -> None:
        if not self.running() or self.backend_id == "agy":
            return
        self._request("session/selection_peek", {}, callback)

    def memory_call(
        self,
        action: str,
        params: Optional[dict[str, Any]] = None,
        callback: Optional[Callable[[dict], None]] = None,
    ) -> bool:
        if not self.running() or self.backend_id == "agy":
            return False
        self._request("memory/" + str(action), dict(params or {}), callback or (lambda _m: None))
        return True

    def diagnostics_call(
        self,
        action: str,
        params: Optional[dict[str, Any]] = None,
        callback: Optional[Callable[[dict], None]] = None,
    ) -> bool:
        if not self.running() or self.backend_id == "agy":
            return False
        self._request("diagnostics/" + str(action), dict(params or {}), callback or (lambda _m: None))
        return True

    def _handshake(self) -> None:
        if not self.running():
            extra = self._err.strip()
            self._emit("error", "Agent 进程启动失败。" + (("\n" + extra[-400:]) if extra else ""))
            return
        self._request(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": CLIENT_INFO},
            self._on_initialized,
        )

    def _on_initialized(self, msg: dict) -> None:
        if "error" in msg:
            self._emit("error", "initialize 失败：%s" % msg["error"])
            return
        spec_mcp = bool(self.backend_id == "agy")
        params: dict[str, Any] = {
            "cwd": self.proc.workingDirectory() if self.proc else ".",
            "mcpServers": [klink_mcp_server()] if spec_mcp else [],
            "layoutPath": self.layout_path or "",
        }
        if self.doc_id and not self.layout_path:
            params["docId"] = self.doc_id
        if self.klink_port:
            params["klinkPort"] = self.klink_port
        if self.access_mode:
            params["accessMode"] = self.access_mode
        if spec_mcp:
            params["systemPrompt"] = {
                "mode": "append",
                "content": [{"type": "text", "text": EXTERNAL_SYSTEM_PROMPT}],
            }
        self._request("session/new", params, lambda m: self._on_session(m, params))

    def _on_session(self, msg: dict, params: dict) -> None:
        if "error" in msg and "systemPrompt" in params:
            retry = dict(params)
            retry.pop("systemPrompt", None)
            self._request("session/new", retry, lambda m: self._on_session(m, retry))
            return
        if "error" in msg:
            self._emit("error", "session/new 失败：%s" % msg["error"])
            return
        result = msg.get("result") or {}
        self.session_id = result.get("sessionId")
        if not self.session_id:
            self._emit("error", "Agent 没有返回 sessionId")
            return
        self._emit("status", "已连接")
        self._emit("ready", self.session_id)

    def _on_prompt_done(self, msg: dict) -> None:
        self.busy = False
        if "error" in msg:
            err = msg["error"]
            detail = err.get("message") if isinstance(err, dict) else str(err)
            self._emit("error", str(detail or "执行失败"))
            return
        result = msg.get("result") or {}
        self._emit("stop", result.get("stopReason") or "end_turn")

    def _request(self, method: str, params: dict, callback: Callable[[dict], None]) -> None:
        req_id = self._next_id
        self._next_id += 1
        self._pending[req_id] = {"callback": callback, "method": method}
        self._write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

    def _notify(self, method: str, params: dict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _write(self, obj: dict) -> None:
        if self.proc is None:
            return
        payload = json.dumps(obj, ensure_ascii=False) + "\n"
        raw = payload.encode("utf-8")
        for candidate in (payload, raw):
            try:
                self.proc.write(candidate)
                return
            except Exception:
                pass
        try:
            self.proc.write(pya.QByteArray(raw))
        except Exception as exc:
            self._emit("error", "写入 Agent 失败：%s" % exc)

    def _on_stdout(self, *_args) -> None:
        if self.proc is None:
            return
        try:
            chunk = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        except Exception:
            try:
                chunk = str(self.proc.readAllStandardOutput())
            except Exception:
                return
        self._buf += chunk
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._emit("stderr", line)
                continue
            self._dispatch(msg)

    def _on_stderr(self, *_args) -> None:
        if self.proc is None:
            return
        try:
            chunk = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        except Exception:
            return
        self._err += chunk
        text = chunk.strip()
        if text:
            self._emit("stderr", text)

    def _on_finished(self, *_args) -> None:
        if self._stopping:
            return
        proc = self.proc
        if proc is None:
            return
        try:
            state = proc.state() if callable(proc.state) else proc.state
            if int(state) != 0:
                return
        except Exception:
            pass
        code = None
        try:
            code = int(proc.exitCode())
        except Exception:
            pass
        self.session_id = None
        self.busy = False
        extra = self._err.strip()
        msg = "Agent 已退出" + (("（code %s）" % code) if code is not None else "")
        if extra:
            msg += "\n" + extra[-600:]
        self._emit("status", "未连接")
        self._emit("error", msg)

    def _dispatch(self, msg: dict) -> None:
        method = msg.get("method")
        req_id = msg.get("id")
        if method == "session/update":
            self._on_session_update(msg.get("params") or {})
            return
        if method == "session/request_permission":
            self._pending[req_id] = {"method": method}
            self._emit("permission", msg.get("params") or {})
            return
        if method == "session/ask_user":
            self._pending[req_id] = {"method": method}
            self._emit("ask_user", msg.get("params") or {})
            return
        if method and req_id is not None:
            self._write(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": "client method not implemented: %s" % method},
                }
            )
            return
        if req_id in self._pending:
            waiter = self._pending.pop(req_id)
            cb = waiter.get("callback")
            if cb:
                cb(msg)

    def _on_session_update(self, params: dict) -> None:
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            text = content.get("text") if isinstance(content, dict) else ""
            if text:
                self._emit("agent_text", text)
            return
        if kind == "agent_thought_chunk":
            content = update.get("content") or {}
            text = content.get("text") if isinstance(content, dict) else ""
            if text:
                self._emit("agent_thought", text)
            return
        if kind == "thought_done":
            self._emit("thought_done", update)
            return
        if kind == "plan_update":
            self._emit("plan_update", update)
            return
        if kind == "tool_call":
            self._emit("tool", update)
            return
        if kind == "tool_call_update":
            self._emit("tool_update", update)
            return
        if kind == "turn_checkpoint":
            self._emit("turn_checkpoint", update)
            return
        if kind == "usage_update":
            self._emit("usage", update)
            return
        if kind == "status_notice":
            self._emit("status_notice", update)
            return
        if kind == "memory_used":
            self._emit("memory_used", update)
            return
        if kind == "memory_proposal":
            self._emit("memory_proposal", update)
            return
        if kind == "skill_proposal":
            self._emit("skill_proposal", update)
            return
        if kind == "moved_project_notice":
            self._emit("moved_project_notice", update)
            return
        if kind == "drc_clusters":
            self._emit("drc_clusters", update)
            return
