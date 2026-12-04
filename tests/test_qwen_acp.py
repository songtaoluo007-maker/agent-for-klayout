"""Protocol smoke test for qwen_acp.py (no KLayout GUI, no live Ollama)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QWEN = ROOT / "plugin" / "python" / "qwen_acp.py"
PY_DIR = ROOT / "plugin" / "python"


def _env(**extra):
    env = os.environ.copy()
    env.update(extra)
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("AGENT_CHANNEL_HOME", str(ROOT / "out" / "_qwen_mem_test"))
    return env


def run_session(messages, extra_env=None):
    env = _env(AGENT_CHANNEL_QWEN_FAKE="这是本机千问的测试回复。")
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, "-u", str(QWEN)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env=env,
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


def test_initialize_and_fake_chat():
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
                "params": {"sessionId": "sess_qwen_1", "prompt": [{"type": "text", "text": "你好"}]},
            },
        ]
    )
    info = next(m for m in lines if m.get("id") == 1)
    assert (info.get("result") or {}).get("agentInfo", {}).get("name") == "klayout-qwen-acp", (lines, err)
    sid = (next(m for m in lines if m.get("id") == 2).get("result") or {}).get("sessionId") or ""
    assert str(sid).startswith("sess_qwen_"), (lines, err)
    chunks = [
        ((m.get("params") or {}).get("update") or {}).get("content", {}).get("text")
        for m in lines
        if m.get("method") == "session/update"
    ]
    text = "".join(t or "" for t in chunks)
    assert "本机千问" in text, (text, err)
    assert "这是本机千问的测试回复。" in text, (text, err)
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)


def test_tool_permission_still_asks():
    env = _env(AGENT_CHANNEL_QWEN_FAKE="unused")
    proc = subprocess.Popen(
        [sys.executable, "-u", str(QWEN)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env=env,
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
                "params": {"sessionId": "sess_qwen_1", "prompt": [{"type": "text", "text": "查询当前版图"}]},
            },
        ):
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        perm = None
        agent_bits = []
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("method") == "session/request_permission":
                perm = msg
                break
            if msg.get("method") == "session/update":
                upd = (msg.get("params") or {}).get("update") or {}
                if upd.get("sessionUpdate") == "agent_message_chunk":
                    agent_bits.append(((upd.get("content") or {}).get("text") or ""))
        assert perm is not None, "no permission request"
        assert "需要你允许" not in "".join(agent_bits)
        title = ((perm.get("params") or {}).get("toolCall") or {}).get("title") or ""
        assert "版图" in title, perm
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


def test_web_search_asks_permission_then_fake():
    env = _env(AGENT_CHANNEL_QWEN_FAKE="unused", AGENT_CHANNEL_WEB_FAKE="KLayout 文档（测试）")
    proc = subprocess.Popen(
        [sys.executable, "-u", str(QWEN)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env=env,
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
                "params": {"sessionId": "sess_qwen_1", "prompt": [{"type": "text", "text": "搜索 KLayout 文档"}]},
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
        assert perm is not None
        title = ((perm.get("params") or {}).get("toolCall") or {}).get("title") or ""
        assert "搜索" in title, perm
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": perm["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": "allow-once"}},
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        texts = []
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("method") == "session/update":
                upd = (msg.get("params") or {}).get("update") or {}
                if upd.get("sessionUpdate") == "agent_message_chunk":
                    texts.append(((upd.get("content") or {}).get("text") or ""))
            if msg.get("id") == 3:
                break
        blob = "".join(texts)
        assert "KLayout 文档（测试）" in blob, blob
    finally:
        proc.kill()


def test_start_improve_is_limit_not_tool():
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
                "params": {
                    "sessionId": "sess_qwen_1",
                    "prompt": [{"type": "text", "text": "那么开始改进吧"}],
                },
            },
        ]
    )
    assert not any(m.get("method") == "session/request_permission" for m in lines), lines
    chunks = [
        ((m.get("params") or {}).get("update") or {}).get("content", {}).get("text")
        for m in lines
        if m.get("method") == "session/update"
    ]
    text = "".join(t or "" for t in chunks)
    assert "做不到" in text, (text, err)
    assert "看全图" in text
    assert "高亮当前视口" in text
    assert "哪方面" not in text


def test_qwen_reads_disk_memory():
    import tempfile

    home = Path(tempfile.mkdtemp(prefix="qwen-mem-"))
    layout = str(home / "00_new.gds")
    extra = {"AGENT_CHANNEL_HOME": str(home), "AGENT_CHANNEL_LAYOUT": layout}
    run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": ".", "mcpServers": [], "layoutPath": layout}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": "x", "layoutPath": layout, "prompt": [{"type": "text", "text": "你好，我是罗松涛"}]},
            },
        ],
        extra_env=extra,
    )
    lines, err, _ = run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": ".", "mcpServers": [], "layoutPath": layout}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": "x", "layoutPath": layout, "prompt": [{"type": "text", "text": "我是谁"}]},
            },
        ],
        extra_env=extra,
    )
    text = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in lines
        if m.get("method") == "session/update"
    )
    assert "罗松涛" in text, (text, err)
    assert "DeepSeek" not in text
    assert "密钥" not in text


def test_list_backends_has_qwen():
    sys.path.insert(0, str(PY_DIR / "agent_channel"))
    from backends import list_backends

    ids = [s["id"] for s in list_backends()]
    assert "qwen" in ids and "deepseek" in ids, ids
    assert ids.index("deepseek") == 0, ids
    qwen = next(s for s in list_backends() if s["id"] == "qwen")
    assert qwen["short"] == "千问 本地"
    assert qwen["args"][-1].endswith("qwen_acp.py")


if __name__ == "__main__":
    test_initialize_and_fake_chat()
    test_tool_permission_still_asks()
    test_web_search_asks_permission_then_fake()
    test_start_improve_is_limit_not_tool()
    test_qwen_reads_disk_memory()
    test_list_backends_has_qwen()
    print("ok")
