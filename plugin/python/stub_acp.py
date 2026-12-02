"""Offline ACP Agent for the KLayout channel (v1).

Speaks Agent Client Protocol v1 over stdio JSON-RPC. After the designer
allows a tool, this process calls klink itself. agy/codex/grok replace
this binary; the dock does not change.
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Optional

from klink_bridge import call_klink, summarize_layout_info

PROTOCOL_VERSION = 1


def _log(msg: str) -> None:
    sys.stderr.write("[stub-acp] " + msg + "\n")
    sys.stderr.flush()


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(req_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _notify(method: str, params: dict) -> None:
    _write({"jsonrpc": "2.0", "method": method, "params": params})


class StubAgent:
    def __init__(self) -> None:
        self._next_id = 1000
        self.session_id: Optional[str] = None
        self._pending: dict[int, dict] = {}

    def _agent_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def handle(self, msg: dict) -> None:
        if "method" not in msg:
            req_id = msg.get("id")
            waiter = self._pending.pop(req_id, None) if req_id is not None else None
            if waiter is not None:
                waiter["response"] = msg
            return

        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            _result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "agentCapabilities": {
                        "loadSession": False,
                        "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                    },
                    "agentInfo": {
                        "name": "klayout-stub-acp",
                        "title": "KLayout stub Agent",
                        "version": "0.1.0",
                    },
                    "authMethods": [],
                },
            )
            return

        if method == "session/new":
            self.session_id = "sess_stub_1"
            _result(req_id, {"sessionId": self.session_id})
            return

        if method == "session/prompt":
            self._on_prompt(req_id, params)
            return

        if method == "session/cancel":
            return

        if req_id is not None:
            _error(req_id, -32601, "method not found: %s" % method)

    def _update(self, update: dict) -> None:
        sid = self.session_id or "sess_stub_1"
        _notify("session/update", {"sessionId": sid, "update": update})

    def _say(self, text: str) -> None:
        self._update(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": text},
            }
        )

    def _classify(self, text: str) -> str:
        t = (text or "").lower()
        if any(k in t for k in ("高亮", "标一下", "highlight")):
            return "highlight"
        if any(k in t for k in ("看全图", "zoom", "适应窗口", "zoom_fit")):
            return "zoom"
        if any(k in t for k in ("版图", "layout", "查询", "klink", "单元", "图层", "hello", "ping")):
            return "info"
        return "chat"

    def _on_prompt(self, req_id: Any, params: dict) -> None:
        prompt = params.get("prompt") or []
        text_parts = []
        for block in prompt:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(block.get("text") or "")
            elif isinstance(block, str):
                text_parts.append(block)
        text = "\n".join(text_parts).strip()
        kind = self._classify(text)

        if kind == "chat":
            self._say(
                "通道已接通。我是嵌在 KLayout 里的助手，不会打开外面的聊天窗。"
                "可以说「查询当前版图」「看全图」或「高亮当前视口」。"
                "涉及 klink 的操作会先出现允许/拒绝。"
            )
            _result(req_id, {"stopReason": "end_turn"})
            return

        spec = {
            "info": {
                "title": "查询当前版图 (klink layout.info)",
                "name": "klink.layout.info",
                "kind": "read",
                "method": "layout.info",
                "params": {"verbosity": "normal"},
            },
            "zoom": {
                "title": "视口适应全图 (klink view.zoom_fit)",
                "name": "klink.view.zoom_fit",
                "kind": "other",
                "method": "view.zoom_fit",
                "params": {},
            },
            "highlight": {
                "title": "高亮当前视口（不改 GDS）",
                "name": "klink.view.highlight",
                "kind": "other",
                "method": "view.highlight",
                "params": None,
            },
        }[kind]

        call_id = "call_%s" % kind
        self._update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "title": spec["title"],
                "name": spec["name"],
                "kind": spec["kind"],
                "status": "pending",
                "rawInput": {"method": spec["method"], "params": spec["params"]},
            }
        )
        self._say("需要你允许这次 klink 调用，我不会在未授权时改图。")

        option = self._request_permission(call_id, spec)
        if option not in ("allow-once", "allow-always"):
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": "已拒绝或取消"},
                        }
                    ],
                }
            )
            self._say("已取消，版图未改。")
            _result(req_id, {"stopReason": "cancelled" if option == "cancelled" else "end_turn"})
            return

        self._update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call_id,
                "status": "in_progress",
            }
        )
        try:
            params_out = spec["params"]
            if kind == "highlight":
                viewport = call_klink("view.viewport", {})
                bbox = viewport.get("bbox_um")
                if not bbox:
                    raise RuntimeError("view.viewport 没有 bbox_um")
                params_out = {
                    "boxes_um": [bbox],
                    "color": "#2F6FED",
                    "line_width": 3,
                    "halo": True,
                    "expire_s": 12,
                }
            result = call_klink(spec["method"], params_out)
            if kind == "info":
                spoken = summarize_layout_info(result)
            elif kind == "zoom":
                spoken = "已经把视口缩放到整张版图。"
            else:
                spoken = "已在当前视口画了高亮框，不写入 GDS，约 12 秒后消失。"
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "completed",
                    "rawOutput": result,
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": spoken},
                        }
                    ],
                }
            )
            self._say(spoken)
        except Exception as exc:
            _log(traceback.format_exc())
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": str(exc)},
                        }
                    ],
                }
            )
            self._say("klink 调用失败：%s。请确认 KLayout 以编辑模式打开且 klink 在 127.0.0.1:8765。" % exc)

        _result(req_id, {"stopReason": "end_turn"})

    def _request_permission(self, call_id: str, spec: dict) -> str:
        req_id = self._agent_id()
        waiter: dict = {}
        self._pending[req_id] = waiter
        _write(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "session/request_permission",
                "params": {
                    "sessionId": self.session_id or "sess_stub_1",
                    "toolCall": {
                        "toolCallId": call_id,
                        "title": spec["title"],
                        "kind": spec["kind"],
                        "status": "pending",
                        "rawInput": {"method": spec["method"]},
                    },
                    "options": [
                        {"optionId": "allow-once", "name": "允许这次", "kind": "allow_once"},
                        {"optionId": "reject-once", "name": "拒绝", "kind": "reject_once"},
                    ],
                },
            }
        )
        while "response" not in waiter:
            line = sys.stdin.readline()
            if not line:
                return "cancelled"
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                _log("bad json while waiting permission: " + line[:200])
                continue
            if msg.get("id") == req_id and "method" not in msg:
                waiter["response"] = msg
                continue
            self.handle(msg)

        resp = waiter.get("response") or {}
        if "error" in resp:
            return "cancelled"
        outcome = ((resp.get("result") or {}).get("outcome")) or {}
        if outcome.get("outcome") == "cancelled":
            return "cancelled"
        return str(outcome.get("optionId") or "reject-once")


def main() -> None:
    agent = StubAgent()
    _log("ready on stdio")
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
            _log("skip non-json: " + line[:200])
            continue
        try:
            agent.handle(msg)
        except Exception:
            _log(traceback.format_exc())
            if msg.get("id") is not None:
                _error(msg.get("id"), -32603, "internal error")


if __name__ == "__main__":
    main()
