"""MCP initialize/list smoke for klink_mcp.py (does not need KLayout)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MCP = ROOT / "plugin" / "python" / "klink_mcp.py"


def test_initialize_and_list():
    proc = subprocess.Popen(
        [sys.executable, "-u", str(MCP)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT / "plugin" / "python"),
    )
    payload = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t"}}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    out, err = proc.communicate(payload, timeout=8)
    lines = [json.loads(x) for x in out.splitlines() if x.strip()]
    assert any(m.get("id") == 1 and "result" in m for m in lines), (lines, err)
    listed = next(m for m in lines if m.get("id") == 2)
    names = [t["name"] for t in listed["result"]["tools"]]
    assert names == [
        "klink_hello",
        "klink_layout_info",
        "klink_zoom_fit",
        "klink_highlight_viewport",
        "klink_selection_get",
        "klink_zoom_selection",
        "klink_undo",
    ]


if __name__ == "__main__":
    test_initialize_and_list()
    print("ok")
