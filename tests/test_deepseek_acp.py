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
    if "AGENT_CHANNEL_LOOP" not in extra:
        env["AGENT_CHANNEL_LOOP"] = "v1"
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


def test_system_sha256_unchanged():
    sys.path.insert(0, str(PY_DIR))
    import hashlib

    from deepseek_acp import SYSTEM

    digest = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()
    assert digest == "3278e01f7c0cdcee77715ff1a069bef90848b2c79efcfb0bf5acfaadb312eb23"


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


SYSTEM_SHA256 = "3278e01f7c0cdcee77715ff1a069bef90848b2c79efcfb0bf5acfaadb312eb23"


def test_system_sha256_unchanged():
    import hashlib

    sys.path.insert(0, str(PY_DIR))
    from deepseek_acp import SYSTEM

    assert hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest() == SYSTEM_SHA256


def test_v1_klayout_tools_len_21_and_complete_uses_them():
    sys.path.insert(0, str(PY_DIR))
    from deepseek_acp import KLAYOUT_TOOLS

    assert len(KLAYOUT_TOOLS) == 21
    home = Path(tempfile.mkdtemp(prefix="ds-v1-tools-"))
    layout = str(home / "00_new.gds")
    _lines, err, _ = run_session(
        _handshake_and("你好"),
        home,
        layout,
        extra_env={"AGENT_CHANNEL_LOOP": "v1", "AGENT_CHANNEL_DEEPSEEK_FAKE": "最终答案。"},
    )
    name_lines = [ln for ln in err.splitlines() if "names=" in ln]
    assert name_lines, err
    names = name_lines[0].split("names=", 1)[-1].strip()
    assert len(names.split(",")) == 21, names


def test_summarize_instances_includes_array():
    sys.path.insert(0, str(PY_DIR))
    from klink_bridge import summarize_instances

    text = summarize_instances(
        {
            "parent": "00_new",
            "returned": 1,
            "instances": [
                {
                    "child": "ESD_CT_Pad_33",
                    "position_um": [-3209.89, -693.88],
                    "bbox_um": [-3213.54, -673.33, -1832.54, -304.93],
                    "array": {
                        "na": 1,
                        "nb": 8,
                        "a_dbu": [0, 347300],
                        "b_dbu": [190000, 0],
                    },
                }
            ],
        },
        dbu=0.001,
    )
    assert "ESD_CT_Pad_33" in text
    assert "na=1" in text
    assert "nb=8" in text
    assert "a_um=" in text and "b_um=" in text
    assert "190.0" in text or "190" in text


def test_v2_fake_submit_job_card_does_not_hang():
    home = Path(tempfile.mkdtemp(prefix="ds-v2-card-"))
    layout = str(home / "00_new.gds")
    lines, err, _ = run_session(
        _handshake_and("查询当前版图"),
        home,
        layout,
        extra_env={
            "AGENT_CHANNEL_LOOP": "v2",
            "AGENT_CHANNEL_DEEPSEEK_FAKE": "最终答案。",
            "AGENT_CHANNEL_FAKE_TOOLS": "submit_job_card",
            "AGENT_CHANNEL_FAKE_TOOL_ARGS": json.dumps(
                {"intent": "inspect", "purpose": "查询当前版图"},
                ensure_ascii=False,
            ),
        },
    )
    assert any(
        m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines
    ), (lines, err)
    assert not any(m.get("method") == "session/request_permission" for m in lines), lines
    name_lines = [ln for ln in err.splitlines() if "names=" in ln]
    assert name_lines, err
    first_names = name_lines[0].split("names=", 1)[-1].strip()
    assert first_names == "submit_job_card", (first_names, err)


def test_reasoning_content_not_on_next_complete(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v1")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    seen = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        seen.append([dict(m) for m in messages])
        if len(seen) == 1:
            return {
                "content": "call",
                "reasoning": "secret-thought",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "layout_info", "arguments": "{}"},
                    }
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {
            "content": "done",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    agent = ds.DeepSeekAgent()
    agent._run_model_tool = lambda call: ("版图摘要", "")
    agent._say = lambda t: None
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._agent_loop([{"role": "user", "content": "hi"}])
    assert len(seen) >= 2
    for msg in seen[1]:
        assert "reasoning_content" not in msg
        assert "reasoning" not in msg
    cleaned = ds.strip_reasoning(
        [{"role": "assistant", "content": "x", "reasoning_content": "nope", "tool_calls": []}]
    )
    assert "reasoning_content" not in cleaned[0]


def test_fake_pad_reason_rejects_similar_area_and_skips_unknown():
    sys.path.insert(0, str(PY_DIR))
    from deepseek_acp import fake_pad_reason

    local = [-3.65, 20.55, 197.35, 388.95]
    origin = [-4416.24, -693.88]
    array = {"na": 1, "nb": 4, "a_um": [0.0, 347.3], "b_um": [190.0, 0.0]}
    pad = [
        origin[0] + local[0],
        origin[1] + local[1],
        origin[0] + local[2],
        origin[1] + local[3],
    ]
    msg = fake_pad_reason([pad], child_local_bbox=local, origin_um=origin, array=array, margin_um=30)
    assert msg and "insert_instance" in msg
    assert fake_pad_reason([pad], child_local_bbox=None, origin_um=origin, array=array) == ""
    far = [0.0, 0.0, local[2] - local[0], local[3] - local[1]]
    assert fake_pad_reason([far], child_local_bbox=local, origin_um=origin, array=array, margin_um=30) == ""


def _tool_call(name, args, ident="c1"):
    return {
        "id": ident,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def test_v2_prefetch_not_counted_injects_origin_keeps_write_ok(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    live_origin = [-3209.89, -693.88]
    local = [-3.65, 20.55, 197.35, 388.95]
    live_nb = 8
    pitch_x = 190.0
    live_bbox = [
        live_origin[0] + local[0],
        live_origin[1] + local[1],
        live_origin[0] + local[2] + (live_nb - 1) * pitch_x,
        live_origin[1] + local[3],
    ]
    klink_calls = []
    completes = []
    complete_stages = []
    spoken = []
    undo_calls = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        if method == "cell.list":
            return {"total": 2, "cells": [{"name": "00_new"}, {"name": "ESD_CT_Pad_33"}]}
        if method == "instance.query":
            return {
                "parent": "00_new",
                "returned": 1,
                "instances": [
                    {
                        "child": "ESD_CT_Pad_33",
                        "origin_um": list(live_origin),
                        "position_um": list(live_origin),
                        "bbox_um": live_bbox,
                        "array": {
                            "na": 1,
                            "nb": live_nb,
                            "a_um": [0.0, 347.3],
                            "b_um": [pitch_x, 0.0],
                        },
                    }
                ],
            }
        if method in ("instance.insert", "shape.insert_box", "view.highlight"):
            return {"child": "ESD_CT_Pad_33", "parent": "00_new", "bbox_dbu": [0, 0, 1, 1]}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        complete_stages.append(getattr(agent, "_stage", ""))
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "submit_job_card",
                        {
                            "intent": "place",
                            "purpose": "按已有单元放置",
                            "child": "ESD_CT_Pad_33",
                            "origin_policy": "query_live",
                            "array": {"na": 1, "nb": 4},
                            "aux_geom": {
                                "layer": [2, 0],
                                "margin_um": 30,
                                "stroke_um": 8,
                                "fids": {"size_um": 20, "gap_um": 8, "omit": ["NE"]},
                                "ruler": {"height_um": 8, "pitches": 3, "side": "south"},
                            },
                        },
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        if "insert_instance" in names:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "insert_instance",
                        {"child": "WRONG", "position_um": [-999.0, -999.0], "array": {"na": 9, "nb": 9}},
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        if "insert_box" in names:
            remain = 8
            card = getattr(agent, "_job_card", None)
            boxes = getattr(getattr(card, "aux_geom", None), "boxes_um", None) if card is not None else None
            idx = int(getattr(agent, "_aux_box_index", 0) or 0)
            if isinstance(boxes, list) and boxes:
                remain = max(1, len(boxes) - idx)
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call("insert_box", {"bbox_um": [0.0, 0.0, 1.0, 1.0]}, ident="box%d" % i)
                    for i in range(remain)
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    real_undos = ds.run_undos
    monkeypatch.setattr(ds, "run_undos", lambda times: undo_calls.append(times) or real_undos(times))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    gates = []

    def fake_gate(call_id, spec, kind):
        gates.append(kind)
        return "allow-once"

    agent._gate = fake_gate
    agent._write_ok = False
    agent._write_count = 0
    agent._tool_rounds = 0
    agent._screenshots = 0
    agent._job_card = None
    agent._card_ready = False
    agent._placed = False
    agent._aux_box_index = 0
    agent._agent_loop([{"role": "user", "content": "按已有单元放置"}])

    drawing = [s for s in complete_stages if s in ("card", "inspect", "place", "draw")]
    assert agent._tool_rounds == len(drawing)
    assert agent._tool_rounds <= 8
    assert completes[0] == ["submit_job_card"]
    assert "check" not in complete_stages
    methods = [m for m, _p in klink_calls]
    assert "instance.query" in methods and "cell.list" in methods
    assert methods.index("instance.query") < methods.index("instance.insert")
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert inserts, klink_calls
    assert inserts[0]["position_um"] == live_origin
    assert inserts[0]["position_um"] != [-999.0, -999.0]
    assert inserts[0]["array"]["na"] == 1
    assert inserts[0]["array"]["nb"] == 4
    assert agent._write_ok is True
    assert agent._stage == "done"
    assert gates == ["instance_write"]
    boxes = [p for m, p in klink_calls if m == "shape.insert_box"]
    assert boxes
    assert boxes[0]["bbox_um"] != [0.0, 0.0, 1.0, 1.0]
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert "待自检" not in blob
    assert undo_calls == []


def test_v2_draw_without_origin_does_not_abort_prefetch(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        if method == "cell.list":
            return {"total": 1, "cells": [{"name": "00_new"}]}
        if method == "instance.query":
            return {"parent": "00_new", "returned": 0, "instances": []}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call("submit_job_card", {"intent": "draw", "purpose": "画个方块"})
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"content": "好", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._write_ok = False
    agent._tool_rounds = 0
    reply = agent._agent_loop([{"role": "user", "content": "画个方块"}])
    blob = reply + "\n".join(spoken)
    assert "现场没有可注入的原点" not in blob
    assert agent._card_ready is True
    assert getattr(agent._job_card, "intent", "") == "draw"
    assert agent._stage == "done"
    assert "自检通过" in blob
    assert agent._write_ok is False


def test_v2_check_fail_undos_by_txn_count(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import klink_bridge
    import layout_check
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    complete_stages = []
    spoken = []
    undo_calls = []
    write_count_at_check = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        if method == "cell.list":
            return {"total": 2, "cells": [{"name": "00_new"}, {"name": "ESD_CT_Pad_33"}]}
        if method == "instance.query":
            return {
                "parent": "00_new",
                "returned": 1,
                "instances": [
                    {
                        "child": "ESD_CT_Pad_33",
                        "origin_um": [-3209.89, -693.88],
                        "position_um": [-3209.89, -693.88],
                        "bbox_um": [-3213.54, -673.33, -1682.54, -304.93],
                        "array": {"na": 1, "nb": 8, "a_um": [0.0, 347.3], "b_um": [190.0, 0.0]},
                    }
                ],
            }
        if method == "instance.insert":
            return {"child": "ESD_CT_Pad_33", "parent": "00_new", "bbox_um": [0.0, 0.0, 1.0, 1.0]}
        if method == "edit.status":
            return {"has_undo": True, "undo_label": "insert"}
        if method == "edit.undo":
            return {
                "before": {"has_undo": True, "undo_label": "insert"},
                "after": {"has_undo": True, "undo_label": "insert"},
            }
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        complete_stages.append(getattr(agent, "_stage", ""))
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "submit_job_card",
                        {
                            "intent": "place",
                            "purpose": "按已有单元放置",
                            "child": "ESD_CT_Pad_33",
                            "origin_policy": "query_live",
                            "array": {"na": 1, "nb": 4},
                        },
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        if "insert_instance" in names:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [_tool_call("insert_instance", {"child": "ESD_CT_Pad_33"})],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    def fake_evaluate(card, snap):
        write_count_at_check.append(int(getattr(agent, "_write_count", 0) or 0))
        return layout_check.CheckReport(
            ok=False,
            checks=[
                {"id": "origin_matches", "ok": False, "skipped": False, "detail": "origin differs > 0.02 um"},
                {"id": "no_save", "ok": True, "skipped": False, "detail": ""},
            ],
            undo_recommended=True,
            undo_txn_count=2,
        )

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    monkeypatch.setattr(klink_bridge, "call_klink", fake_klink)
    monkeypatch.setattr(layout_check, "evaluate", fake_evaluate)
    real_undos = ds.run_undos

    def wrapped_undos(times):
        undo_calls.append(times)
        return real_undos(times)

    monkeypatch.setattr(ds, "run_undos", wrapped_undos)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "按已有单元放置"}])

    blob = "\n".join(spoken)
    assert undo_calls == [2]
    assert agent._write_ok is False
    assert write_count_at_check and agent._write_count == max(0, write_count_at_check[0] - 2)
    assert agent._stage == "aborted"
    assert "check" not in complete_stages
    assert "自检未通过" in blob
    assert "origin_matches 未通过" in blob
    assert "待自检" not in blob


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
