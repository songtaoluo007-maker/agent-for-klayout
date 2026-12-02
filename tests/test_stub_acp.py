"""Protocol smoke test for stub_acp.py (no KLayout GUI)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUB = ROOT / "plugin" / "python" / "stub_acp.py"


def run_session(messages):
    proc = subprocess.Popen(
        [sys.executable, "-u", str(STUB)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT / "plugin" / "python"),
    )
    payload = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
    out, err = proc.communicate(payload, timeout=8)
    lines = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return lines, err, proc.returncode


def test_initialize_and_chat():
    lines, err, code = run_session(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "test"}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": ".", "mcpServers": []}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": "sess_stub_1", "prompt": [{"type": "text", "text": "你好"}]},
            },
        ]
    )
    assert any(m.get("id") == 1 and "result" in m for m in lines), (lines, err)
    assert any(m.get("id") == 2 and (m.get("result") or {}).get("sessionId") for m in lines), (lines, err)
    chunks = [
        ((m.get("params") or {}).get("update") or {}).get("content", {}).get("text")
        for m in lines
        if m.get("method") == "session/update"
    ]
    text = "".join(t or "" for t in chunks)
    assert "通道已接通" in text, (text, err)
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)


def test_tool_permission_without_klink():
    # Permission request must appear before the process waits forever.
    proc = subprocess.Popen(
        [sys.executable, "-u", str(STUB)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT / "plugin" / "python"),
        bufsize=1,
    )
    try:
        for msg in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": ".", "mcpServers": []}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": "sess_stub_1", "prompt": [{"type": "text", "text": "查询当前版图"}]},
            },
        ):
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()

        perm = None
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("method") == "session/request_permission":
                perm = msg
                break
        assert perm is not None, "no permission request"
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": perm["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": "reject-once"}},
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        saw_stop = False
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 3:
                assert (msg.get("result") or {}).get("stopReason") in ("end_turn", "cancelled")
                saw_stop = True
                break
        assert saw_stop
    finally:
        proc.kill()


if __name__ == "__main__":
    test_initialize_and_chat()
    test_tool_permission_without_klink()
    print("ok")
