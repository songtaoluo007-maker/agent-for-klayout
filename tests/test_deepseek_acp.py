"""Protocol + persistence tests for deepseek_acp.py (no live API)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "plugin" / "python" / "deepseek_acp.py"
PY_DIR = ROOT / "plugin" / "python"


def _env(home: Path, layout: str, **extra):
    env = os.environ.copy()
    env.update(extra)
    env["PYTHONUNBUFFERED"] = "1"
    env["AGENT_CHANNEL_HOME"] = str(home)
    env["AGENT_CHANNEL_LAYOUT"] = layout
    env.setdefault("AGENT_CHANNEL_DEEPSEEK_FAKE", "这是 DeepSeek 测试回复。")
    return env


def run_session(messages, home: Path, layout: str, extra_env=None):
    env = _env(home, layout)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, "-u", str(AGENT)],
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


def _handshake_and(prompt_text, session_id="sess_ds_x"):
    return [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "test"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/new",
            "params": {"cwd": ".", "mcpServers": [], "layoutPath": ""},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/prompt",
            "params": {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": prompt_text}],
            },
        },
    ]


def test_initialize_and_fake_chat():
    home = Path(tempfile.mkdtemp(prefix="ds-acp-"))
    layout = str(home / "00_new.gds")
    lines, err, code = run_session(_handshake_and("你好"), home, layout)
    info = next(m for m in lines if m.get("id") == 1)
    assert (info.get("result") or {}).get("agentInfo", {}).get("name") == "klayout-deepseek-acp", (lines, err)
    assert any((m.get("result") or {}).get("sessionId") for m in lines if m.get("id") == 2), (lines, err)
    chunks = [
        ((m.get("params") or {}).get("update") or {}).get("content", {}).get("text")
        for m in lines
        if m.get("method") == "session/update"
    ]
    text = "".join(t or "" for t in chunks)
    assert "DeepSeek" in text, (text, err)
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)


def test_kill_process_still_knows_name():
    home = Path(tempfile.mkdtemp(prefix="ds-mem-"))
    layout = str(home / "00_new.gds")
    first, err1, _ = run_session(_handshake_and("你好，我是罗松涛"), home, layout)
    text1 = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in first
        if m.get("method") == "session/update"
    )
    assert "测试回复" in text1 or "罗松涛" in text1, (text1, err1)
    second, err2, _ = run_session(_handshake_and("我刚才说我是谁"), home, layout)
    text2 = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in second
        if m.get("method") == "session/update"
    )
    assert "罗松涛" in text2, (text2, err2)
    assert "points_dbu" not in (home.read_text(encoding="utf-8") if False else "")
    dumped = ""
    for path in home.rglob("*"):
        if path.is_file():
            dumped += path.read_text(encoding="utf-8", errors="replace")
    assert "points_dbu" not in dumped
    assert "罗松涛" in dumped


def test_two_gds_do_not_leak():
    home = Path(tempfile.mkdtemp(prefix="ds-iso-"))
    a = str(home / "A.gds")
    b = str(home / "B.gds")
    run_session(_handshake_and("我是罗松涛，这张是 A 图"), home, a)
    second, err, _ = run_session(_handshake_and("我刚才说我是谁"), home, b)
    text = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in second
        if m.get("method") == "session/update"
    )
    assert "罗松涛" not in text, (text, err)


def test_tool_permission_still_asks():
    home = Path(tempfile.mkdtemp(prefix="ds-perm-"))
    layout = str(home / "00_new.gds")
    env = _env(home, layout, AGENT_CHANNEL_FAKE_TOOLS="layout_info")
    proc = subprocess.Popen(
        [sys.executable, "-u", str(AGENT)],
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
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/new",
                "params": {"cwd": ".", "mcpServers": [], "layoutPath": layout},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {
                    "sessionId": "x",
                    "layoutPath": layout,
                    "prompt": [{"type": "text", "text": "查询当前版图"}],
                },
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


def test_start_improve_is_chat_not_forced_limit():
    home = Path(tempfile.mkdtemp(prefix="ds-lim-"))
    layout = str(home / "00_new.gds")
    lines, err, code = run_session(_handshake_and("那么开始改进吧"), home, layout)
    assert not any(m.get("method") == "session/request_permission" for m in lines), lines
    text = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in lines
        if m.get("method") == "session/update"
    )
    assert "做不到" not in text, (text, err)
    assert "DeepSeek" in text or "测试回复" in text, (text, err)


def test_thinking_chunks_are_separate():
    home = Path(tempfile.mkdtemp(prefix="ds-think-"))
    layout = str(home / "00_new.gds")
    lines, err, _ = run_session(
        _handshake_and("你好"),
        home,
        layout,
        extra_env={
            "AGENT_CHANNEL_THINKING": "1",
            "AGENT_CHANNEL_DEEPSEEK_FAKE": "最终答案。",
        },
    )
    kinds = [
        ((m.get("params") or {}).get("update") or {}).get("sessionUpdate")
        for m in lines
        if m.get("method") == "session/update"
    ]
    assert "agent_thought_chunk" in kinds, (kinds, err)
    thoughts = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in lines
        if m.get("method") == "session/update"
        and ((m.get("params") or {}).get("update") or {}).get("sessionUpdate") == "agent_thought_chunk"
    )
    answers = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in lines
        if m.get("method") == "session/update"
        and ((m.get("params") or {}).get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
    )
    assert "先看问题" in thoughts, (thoughts, err)
    assert "最终答案" in answers, (answers, err)
    assert "先看问题" not in answers, answers
    dumped = ""
    for path in home.rglob("session.jsonl"):
        dumped += path.read_text(encoding="utf-8", errors="replace")
    assert '"role": "thought"' in dumped, dumped


def test_build_chat_payload_effort_is_official():
    sys.path.insert(0, str(PY_DIR))
    from deepseek_acp import KLAYOUT_TOOLS, build_chat_payload, thinking_effort

    none = build_chat_payload([{"role": "user", "content": "q"}], "none")
    assert none["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in none
    assert none["max_tokens"] == 800
    with_tools = build_chat_payload([{"role": "user", "content": "q"}], "none", tools=KLAYOUT_TOOLS)
    assert with_tools["tool_choice"] == "auto"
    assert len(with_tools["tools"]) >= 8
    names = [t["function"]["name"] for t in KLAYOUT_TOOLS]
    assert "insert_box" in names and "viewport" in names
    assert "insert_instance" in names and "cell_list" in names
    assert "transform_shapes" in names and "instance_query" in names
    low = build_chat_payload([{"role": "user", "content": "q"}], "低")
    assert low["thinking"] == {"type": "enabled"}
    assert low["reasoning_effort"] == "low"
    assert low["max_tokens"] == 1600
    high = build_chat_payload([{"role": "user", "content": "q"}], "思考高")
    assert high["reasoning_effort"] == "high"
    mx = build_chat_payload([{"role": "user", "content": "q"}], "最强")
    assert mx["reasoning_effort"] == "max"
    assert mx["max_tokens"] == 8000
    assert thinking_effort({"reasoning_effort": "max", "thinking": "1"}) == "max"
    assert thinking_effort({"thinking": "0"}) == "none"


def test_prompt_effort_max_is_used():
    home = Path(tempfile.mkdtemp(prefix="ds-effort-"))
    layout = str(home / "00_new.gds")
    messages = _handshake_and("你好")
    messages[2]["params"]["thinking"] = "1"
    messages[2]["params"]["reasoning_effort"] = "max"
    _lines, err, _ = run_session(
        messages,
        home,
        layout,
        extra_env={"AGENT_CHANNEL_DEEPSEEK_FAKE": "最终答案。"},
    )
    assert "effort=max" in err, err


def test_thinking_off_has_no_thought_chunk():
    home = Path(tempfile.mkdtemp(prefix="ds-nothink-"))
    layout = str(home / "00_new.gds")
    lines, err, _ = run_session(
        _handshake_and("你好"),
        home,
        layout,
        extra_env={"AGENT_CHANNEL_THINKING": "0", "AGENT_CHANNEL_DEEPSEEK_FAKE": "最终答案。"},
    )
    kinds = [
        ((m.get("params") or {}).get("update") or {}).get("sessionUpdate")
        for m in lines
        if m.get("method") == "session/update"
    ]
    assert "agent_thought_chunk" not in kinds, (kinds, err)
    text = "".join(
        (((m.get("params") or {}).get("update") or {}).get("content") or {}).get("text") or ""
        for m in lines
        if m.get("method") == "session/update"
    )
    assert "最终答案" in text, (text, err)


def test_custom_profile_reads_config(tmp_path: Path):
    sys.path.insert(0, str(PY_DIR))
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    from access_policy import save_custom_api
    from memory_store import load_deepseek_settings

    ident = save_custom_api(
        {
            "short": "演示",
            "base_url": "https://example.invalid/v1",
            "model": "demo-x",
            "api_key": "secret-not-for-repo",
            "thinking": True,
        },
        path=tmp_path / "config.json",
    )
    os.environ["AGENT_CHANNEL_API_PROFILE"] = ident
    settings = load_deepseek_settings()
    os.environ.pop("AGENT_CHANNEL_API_PROFILE", None)
    assert settings["model"] == "demo-x"
    assert settings["base_url"] == "https://example.invalid/v1"
    assert settings["api_key"] == "secret-not-for-repo"
    assert settings.get("profile") == ident


def test_list_backends_default_deepseek():
    sys.path.insert(0, str(PY_DIR / "agent_channel"))
    from backends import default_backend_index, list_backends, model_display_name

    specs = list_backends()
    ids = [s["id"] for s in specs]
    assert ids[0] == "deepseek", ids
    assert "qwen" in ids and "stub" in ids and "agy" in ids
    assert specs[default_backend_index()]["id"] == "deepseek"
    ds = specs[0]
    assert ds["short"] == "DeepSeek"
    assert ds["label"] == "DeepSeek V4.1 Flash"
    assert ds["model"] == "deepseek-flash"
    assert model_display_name(ds) == "DeepSeek V4.1 Flash"
    assert ds["args"][-1].endswith("deepseek_acp.py")
    qwen = next(s for s in specs if s["id"] == "qwen")
    assert qwen["short"] == "千问 本地"
    assert "qwen2.5vl:3b" in qwen["label"]


def test_usage_from_api_and_footer():
    sys.path.insert(0, str(PY_DIR))
    from deepseek_acp import _usage_from_api

    empty = _usage_from_api(None)
    assert empty["total_tokens"] == 0
    bag = _usage_from_api({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    assert bag == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    cached = _usage_from_api({"prompt_cache_hit_tokens": 80, "prompt_cache_miss_tokens": 20, "completion_tokens": 5})
    assert cached["prompt_tokens"] == 100
    assert cached["total_tokens"] == 105


def test_turn_clock_and_elapsed():
    sys.path.insert(0, str(PY_DIR / "agent_channel"))
    from datetime import datetime

    from backends import format_clock, format_elapsed, format_token_count, format_turn_footer, model_display_name

    assert format_elapsed(0) == "0分00秒"
    assert format_elapsed(8) == "0分08秒"
    assert format_elapsed(68) == "1分08秒"
    assert format_elapsed(3725) == "1小时2分05秒"
    assert format_clock(datetime(2026, 12, 2, 21, 43)) == "21:43"
    assert format_turn_footer("21:43", "1分08秒") == "21:43 · 用时 1分08秒"
    assert (
        format_turn_footer("21:43", "0分12秒", "DeepSeek V4.1 Flash")
        == "DeepSeek V4.1 Flash · 21:43 · 用时 0分12秒"
    )
    assert format_token_count(0) == ""
    assert format_token_count(12) == "12 token"
    assert format_token_count({"usedTokens": 1234}) == "1234 token"
    assert format_token_count({"promptTokens": 10, "completionTokens": 5}) == "15 token"
    assert (
        format_turn_footer("21:43", "1分08秒", tokens="1234 token")
        == "21:43 · 用时 1分08秒 · 1234 token"
    )
    assert model_display_name({"id": "deepseek"}) == "DeepSeek V4.1 Flash"
    assert model_display_name({}, api_model="deepseek-flash") == "DeepSeek V4.1 Flash"


if __name__ == "__main__":
    test_initialize_and_fake_chat()
    test_kill_process_still_knows_name()
    test_two_gds_do_not_leak()
    test_tool_permission_still_asks()
    test_start_improve_is_chat_not_forced_limit()
    test_list_backends_default_deepseek()
    test_usage_from_api_and_footer()
    test_turn_clock_and_elapsed()
    print("ok")
