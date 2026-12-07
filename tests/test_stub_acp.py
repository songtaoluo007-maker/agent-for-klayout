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


def test_industrial_brief_stub_does_not_invent_a_box():
    lines, err, code = run_session(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": ".", "mcpServers": []}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {
                    "sessionId": "sess_stub_1",
                    "prompt": [
                        {
                            "type": "text",
                            "text": "按规格画\n层 2/0 矩形 0,0,40,8\n层 113/0 矩形 0,0,4,4",
                        }
                    ],
                },
            },
        ]
    )
    assert code == 0, err
    assert not any(m.get("method") == "session/request_permission" for m in lines)
    chunks = [
        ((m.get("params") or {}).get("update") or {}).get("content", {}).get("text")
        for m in lines
        if m.get("method") == "session/update"
    ]
    text = "".join(t or "" for t in chunks)
    assert "没有写入" in text or "不" in text and "写入" in text
    assert "2/0" in text and "113/0" in text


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


def test_canvas_question_is_info():
    import sys

    sys.path.insert(0, str(ROOT / "plugin" / "python"))
    from stub_acp import StubAgent
    from klink_bridge import public_tool_payload, summarize_layout_info

    agent = StubAgent()
    assert agent._classify("目前画布上你看到了什么") == "project"
    assert agent._classify("当前画布里是什么") == "see"
    assert agent._classify("你能告诉我当前画布里的是什么东西吗") == "project"
    assert agent._classify("读一下当前工程源码") == "project"
    assert agent._classify("识别当前视口") == "see"
    assert agent._classify("截图") == "see"
    assert agent._classify("查询当前版图") == "info"
    assert agent._classify("你觉得当前的项目有没有什么可以改进的地方？") == "info"
    assert agent._classify("就是当前打开的项目") == "info"
    shot = {
        "mode": "base64",
        "width_px": 800,
        "height_px": 600,
        "bytes": 12,
        "data_url": "data:image/png;base64,QUJD",
    }
    public = public_tool_payload(shot)
    assert "data_url" not in public
    assert public["width_px"] == 800
    assert agent._classify("那么开始改进吧") == "limit"
    assert agent._classify("你不是已经给出建议了吗") == "limit"
    assert agent._classify("当前选中了什么") == "selection"
    assert agent._classify("看选中") == "selection"
    assert agent._classify("缩放到选中") == "zoom_sel"
    assert agent._classify("撤销") == "undo"
    assert agent._classify("搜索 KLayout 文档") == "web"
    assert agent._classify("你能看到软件内容吗") == "chat"
    assert agent._classify("你好") == "chat"
    spoken = summarize_layout_info(
        {
            "has_view": True,
            "cell": "00_new",
            "file": r"C:\tmp\00_new.gds",
            "dbu": 0.001,
            "top_cells": ["00_new"],
            "layers": [{"layer": 1, "datatype": 0}, {"layer": 2, "datatype": 0}],
        }
    )
    assert "00_new" in spoken and "1/0" in spoken and "多边形" in spoken
    assert "C:\\tmp" not in spoken


if __name__ == "__main__":
    test_initialize_and_chat()
    test_tool_permission_without_klink()
    test_canvas_question_is_info()
    print("ok")
