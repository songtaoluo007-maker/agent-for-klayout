"""stdio MCP server dynamically exported from agent_core's unified KLayout ToolRegistry.

Ensures external MCP clients (agy / Claude Code / Codex) share the exact same
vertical KLayout tool schemas and parametric primitives as the built-in Dock Agent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import traceback
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from agent_core.tools.registry import ToolContext, build_default_registry
from klink_bridge import call_klink

_REGISTRY = build_default_registry()
TOOLS = _REGISTRY.mcp_tools()


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(req_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _call_tool(name: str, arguments: dict) -> dict:
    raw_name = str(name or "").strip()
    if raw_name.startswith("klayout_"):
        raw_name = raw_name[len("klayout_") :]
    tool = _REGISTRY.get(raw_name)
    if tool is None or not tool.mcp_exposed:
        raise ValueError("unknown MCP tool: %s" % name)
    ctx = ToolContext(
        klink_call=call_klink,
        layout_path=os.environ.get("AGENT_CHANNEL_LAYOUT") or "",
        access_mode="local",
    )
    res = tool.handler(arguments if isinstance(arguments, dict) else {}, ctx)
    content: list[dict[str, Any]] = [{"type": "text", "text": res.model_text or res.ui_summary}]
    return {"content": content, "isError": not res.ok}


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
                "serverInfo": {"name": "klayout-vertical-mcp", "version": "0.5.10"},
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
