"""ACP JSON-RPC client over QProcess stdio. GUI thread only."""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

import pya

from .backends import klink_mcp_server

CLIENT_INFO = {
    "name": "klayout-agent-channel",
    "title": "KLayout Agent Channel",
    "version": "0.1.0",
}

SYSTEM_PROMPT = (
    "你是嵌在 KLayout 里的版图助手。用 klink MCP 查询或操作当前打开的版图。"
    "不要读取或上传 GDS 多边形坐标。改图或高亮前等用户在侧栏点允许。"
    "用简体中文回答。"
)


class AcpClient:
    def __init__(self) -> None:
        self.proc: Optional[pya.QProcess] = None
        self._buf = ""
        self._err = ""
        self._next_id = 1
        self._pending: dict = {}
        self.session_id: Optional[str] = None
        self.busy = False
        self.backend_id = ""
        self.layout_path = ""
        self.access_mode = "approve"
        self.thinking = False
        self.thinking_effort = "none"
        self._stopping = False
        self._timers = []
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
            for key in (
                "PYTHONHOME",
                "PYTHONPATH",
                "PYTHONSTARTUP",
                "PYTHONEXECUTABLE",
                "PYTHONNOUSERSITE",
            ):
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
                try:
                    env.insert("AGENT_CHANNEL_LAYOUT", layout)
                except Exception:
                    pass
            access = str(self.access_mode or extra_env.get("AGENT_CHANNEL_ACCESS") or "approve")
            self.access_mode = access
            try:
                env.insert("AGENT_CHANNEL_ACCESS", access)
            except Exception:
                pass
            try:
                env.insert("AGENT_CHANNEL_THINKING", "1" if self.thinking else "0")
            except Exception:
                pass
            try:
                env.insert("AGENT_CHANNEL_EFFORT", str(self.thinking_effort or "none"))
            except Exception:
                pass
            for key, value in extra_env.items():
                if not key or value is None:
                    continue
                if str(key).upper() in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
                    continue
                try:
                    env.insert(str(key), str(value))
                except Exception:
                    pass
            try:
                has_proxy = False
                for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
                    try:
                        if env.value(key):
                            has_proxy = True
                            break
                    except Exception:
                        pass
                if not has_proxy:
                    env.insert("HTTP_PROXY", "http://127.0.0.1:7897")
                    env.insert("HTTPS_PROXY", "http://127.0.0.1:7897")
                    env.insert("NO_PROXY", "localhost,127.0.0.1,::1")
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
        started = False
        try:
            qargs = pya.QStringList()
            for item in args:
                qargs.append(str(item))
            proc.start(program, qargs)
            started = True
        except Exception:
            try:
                proc.start(program, args)
                started = True
            except Exception as exc:
                self._emit("error", "无法启动 Agent：%s" % exc)
                return
        if not started:
            self._emit("error", "无法启动 Agent")
            return
        self._emit("status", "正在握手…")
        self._later(400, self._handshake)

    def _later(self, ms: int, fn) -> None:
        timer = pya.QTimer()
        timer.setSingleShot(True)

        def _fire(*_args):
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
            self._emit("error", "上一轮还在进行，先取消或等它结束。")
            return
        self.busy = True
        params = {
            "sessionId": self.session_id,
            "prompt": [{"type": "text", "text": text}],
        }
        if self.layout_path:
            params["layoutPath"] = self.layout_path
        if self.access_mode:
            params["accessMode"] = self.access_mode
        params["thinking"] = "1" if self.thinking else "0"
        params["reasoning_effort"] = str(self.thinking_effort or ("high" if self.thinking else "none"))
        if attachments:
            slim = []
            for item in attachments:
                if not isinstance(item, dict) or not item.get("path"):
                    continue
                slim.append(
                    {
                        "kind": str(item.get("kind") or "file"),
                        "name": str(item.get("name") or ""),
                        "path": str(item.get("path") or ""),
                    }
                )
            if slim:
                params["attachments"] = slim
        self._request(
            "session/prompt",
            params,
            self._on_prompt_done,
        )

    def cancel(self) -> None:
        if self.session_id:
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
        self.busy = False
        self._emit("permission_clear", None)
        proc = self.proc
        if proc is not None:
            self._stopping = True
            self.proc = None
            self.session_id = None
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.waitForFinished(400)
            except Exception:
                pass
            self._stopping = False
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

    def _handshake(self) -> None:
        if not self.running():
            extra = self._err.strip()
            self._emit("error", "Agent 进程没有起来。" + (("\n" + extra) if extra else ""))
            return
        self._request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": CLIENT_INFO,
            },
            self._on_initialized,
        )

    def _on_initialized(self, msg: dict) -> None:
        if "error" in msg:
            self._emit("error", "initialize 失败：%s" % msg["error"])
            return
        spec_mcp = bool(self.backend_id == "agy")
        params = {"cwd": self.proc.workingDirectory() if self.proc else ".", "mcpServers": []}
        if self.layout_path:
            params["layoutPath"] = self.layout_path
        if self.access_mode:
            params["accessMode"] = self.access_mode
        if spec_mcp:
            params["mcpServers"] = [klink_mcp_server()]
            params["systemPrompt"] = {
                "mode": "append",
                "content": [{"type": "text", "text": SYSTEM_PROMPT}],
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
        self._emit("status", "已连接 · session %s" % self.session_id)
        self._emit("ready", self.session_id)

    def _on_prompt_done(self, msg: dict) -> None:
        self.busy = False
        if "error" in msg:
            self._emit("error", "prompt 失败：%s" % msg["error"])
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
        try:
            self.proc.write(payload)
            return
        except Exception:
            pass
        try:
            self.proc.write(raw)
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
            state = proc.state
            if callable(state):
                state = state()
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
        msg = "Agent 已退出"
        if code is not None:
            msg += "（code %s）" % code
        if extra:
            msg += "\n" + extra[-800:]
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
            params = msg.get("params") or {}
            self._emit("permission", params)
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
            callback = waiter.get("callback")
            if callback:
                callback(msg)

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
        if kind == "tool_call":
            self._emit("tool", update)
            return
        if kind == "tool_call_update":
            self._emit("tool_update", update)
            return
        if kind == "usage_update":
            self._emit("usage", update)
            return
        if kind:
            self._emit("notice", kind)
