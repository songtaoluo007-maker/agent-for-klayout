"""stdio MCP server wrapping klink TCP. Spawned by agy/codex via session/new.

v1 surface is read + view overlay only. No shape.delete, no exec, no GDS write.
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any

from klink_bridge import call_klink, summarize_layout_info

TOOLS = [
    {
        "name": "klink_hello",
        "description": "Ping the klink RPC bridge inside the running KLayout GUI.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "klink_layout_info",
        "description": (
            "Snapshot of the open layout: cell name, file, dbu, top cells, "
            "layer count. Does not return polygon coordinates."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "verbosity": {
                    "type": "string",
                    "enum": ["summary", "normal"],
                    "default": "normal",
                }
            },
        },
    },
    {
        "name": "klink_zoom_fit",
        "description": "Fit the whole layout into the KLayout viewport.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "klink_highlight_viewport",
        "description": (
            "Draw a transient highlight on the current viewport. "
            "Does not modify GDS."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(req_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _tool_text(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _call_tool(name: str, arguments: dict) -> dict:
    if name == "klink_hello":
        info = call_klink("hello", {"client": "agent-for-klayout/0.1.0", "protocol": 1})
        return _tool_text("klink ok: %s %s" % (info.get("server"), info.get("version")))
    if name == "klink_layout_info":
        verbosity = arguments.get("verbosity") or "normal"
        info = call_klink("layout.info", {"verbosity": verbosity})
        return _tool_text(summarize_layout_info(info))
    if name == "klink_zoom_fit":
        call_klink("view.zoom_fit", {})
        return _tool_text("viewport fitted")
    if name == "klink_highlight_viewport":
        viewport = call_klink("view.viewport", {})
        bbox = viewport.get("bbox_um")
        if not bbox:
            raise RuntimeError("no bbox_um from view.viewport")
        call_klink(
            "view.highlight",
            {
                "boxes_um": [bbox],
                "color": "#2F6FED",
                "line_width": 3,
                "halo": True,
                "expire_s": 12,
            },
        )
        return _tool_text("highlighted current viewport; not written to GDS")
    raise ValueError("unknown tool: %s" % name)


def handle(msg: dict) -> None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        _result(
            req_id,
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "klink-mcp", "version": "0.1.0"},
            },
        )
        return
    if method == "notifications/initialized":
        return
    if method == "tools/list":
        _result(req_id, {"tools": TOOLS})
        return
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            _result(req_id, _call_tool(name, arguments))
        except Exception as exc:
            sys.stderr.write(traceback.format_exc() + "\n")
            _result(req_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        return
    if req_id is not None:
        _error(req_id, -32601, "method not found: %s" % method)


def main() -> None:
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
            continue
        try:
            handle(msg)
        except Exception:
            sys.stderr.write(traceback.format_exc() + "\n")
            if msg.get("id") is not None:
                _error(msg.get("id"), -32603, "internal error")


if __name__ == "__main__":
    main()
