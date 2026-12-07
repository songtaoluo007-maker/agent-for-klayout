"""End-to-end tests for autonomous AgentHarness loop and live threaded ACP stdio server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.harness import AgentHarness
from agent_core.providers.base import BaseProvider, ProviderTurn, ProviderUsage
from agent_core.session_store import SessionStore
from agent_core.tools.registry import build_default_registry


class _ScriptedProvider(BaseProvider):
    """Deterministic multi-turn provider verifying interleaved thinking + tool loops."""

    def __init__(self, turns: list[ProviderTurn]) -> None:
        self._turns = list(turns)
        self.recorded_messages: list[list[dict]] = []

    def stream_turn(self, messages, *, tools=None, effort="none", on_chunk=None, cancel_event=None, max_tokens=None):
        self.recorded_messages.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        turn = self._turns.pop(0)
        if on_chunk:
            if turn.reasoning:
                on_chunk("thought", turn.reasoning)
            if turn.content:
                on_chunk("text", turn.content)
            for idx, tc in enumerate(turn.tool_calls):
                on_chunk("tool_call_start", {"index": idx, "id": tc["id"], "name": tc["function"]["name"]})
        return turn


def test_harness_multi_step_autonomous_draw_with_plan_ask_and_verify(tmp_path):
    klink_log = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_log.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "file": "D:/work/test.gds", "cell": "TOP", "dbu": 0.001, "layers": [{"layer": 1, "datatype": 0}]}
        if method == "view.viewport":
            return {"bbox_um": [0, 0, 500, 500], "width_px": 800, "height_px": 600}
        if method == "layer.list":
            return {"layers": [{"layer": 1, "datatype": 0, "name": "M1"}]}
        if method == "cell.list":
            return {"total": 1, "cells": [{"name": "TOP", "bbox_um": [0, 0, 200, 100], "is_top": True}]}
        if method == "instance.query":
            return {"instances": []}
        if method == "cell.create":
            return {"name": params["name"], "cell_index": 2}
        if method == "view.screenshot":
            return {"width_px": 800, "height_px": 600, "data_url": "data:image/png;base64,iVBORw0KGgo="}
        return {"ok": True}

    turns = [
        # Round 1: parallel read-only observe (grouped!) + plan + ask_user
        ProviderTurn(
            reasoning="先摸底检查图层与空闲区，再立施工计划并向用户确认焊盘尺寸。",
            tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": "layout_inspect", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "region_occupancy", "arguments": '{"needed_width_um":400,"needed_height_um":120,"margin_um":50}'}},
                {
                    "id": "c3",
                    "type": "function",
                    "function": {
                        "name": "update_plan",
                        "arguments": json.dumps(
                            {
                                "summary": "在东侧空地建 4 焊盘 + 护环",
                                "steps": [
                                    {"title": "摸底与空地定位", "status": "done"},
                                    {"title": "确认参数并绘制", "status": "in_progress"},
                                    {"title": "视觉与防撞自检", "status": "pending"},
                                ],
                            },
                            ensure_ascii=False,
                        ),
                    },
                },
                {
                    "id": "c4",
                    "type": "function",
                    "function": {
                        "name": "ask_user",
                        "arguments": json.dumps(
                            {
                                "question": "焊盘尺寸与图层确认",
                                "options": [{"label": "80x80 µm, pitch 120 µm, 层 1/0（推荐）"}],
                            },
                            ensure_ascii=False,
                        ),
                    },
                },
            ],
            finish_reason="tool_calls",
            usage=ProviderUsage(prompt_tokens=300, completion_tokens=80, total_tokens=380),
        ),
        # Round 2: parametric draw + verify + screenshot
        ProviderTurn(
            reasoning="用户已确认参数，现在按 Cell-First 生成 PAD_ROW4 并做防撞自检与截图巡检。",
            tool_calls=[
                {
                    "id": "c5",
                    "type": "function",
                    "function": {
                        "name": "draw_parametric",
                        "arguments": json.dumps(
                            {
                                "primitive": "pad_array",
                                "cell_name": "PAD_ROW4",
                                "place_at_um": [300, 50],
                                "params": {"cols": 4, "pad_w_um": 80, "pitch_x_um": 120, "layer": "1/0"},
                            }
                        ),
                    },
                },
                {
                    "id": "c6",
                    "type": "function",
                    "function": {"name": "layout_verify", "arguments": '{"min_gap_um": 40}'},
                },
                {
                    "id": "c7",
                    "type": "function",
                    "function": {"name": "view_screenshot", "arguments": "{}"},
                },
            ],
            finish_reason="tool_calls",
            usage=ProviderUsage(prompt_tokens=600, completion_tokens=110, total_tokens=710),
        ),
        # Round 3: final summary after inspecting screenshot
        ProviderTurn(
            reasoning="截图比例正常、间隙满足要求，可以清晰交付。",
            content="已完成 `PAD_ROW4` 4 焊盘结构绘制并通过防撞与视觉自检。",
            tool_calls=[],
            finish_reason="stop",
            usage=ProviderUsage(prompt_tokens=900, completion_tokens=50, total_tokens=950),
        ),
    ]

    provider = _ScriptedProvider(turns)
    store = SessionStore("D:/work/test.gds", root=tmp_path)
    events = []
    ask_calls = []

    harness = AgentHarness(
        provider=provider,
        registry=build_default_registry(),
        store=store,
        klink_call=fake_klink,
        emit_update=events.append,
        request_permission=lambda _p: "allow-once",
        ask_user=lambda p: (ask_calls.append(p) or {"selected": ["80x80 µm, pitch 120 µm, 层 1/0（推荐）"], "answer": "按推荐方案"}),
    )
    out = harness.run_turn("帮我在空地画 4 焊盘测试结构", access_mode="local", effort="high")

    assert out["stopReason"] == "end_turn"
    assert "PAD_ROW4" in out["reply"]
    assert len(ask_calls) == 1

    # Verify DeepSeek Interleaved Thinking contract: round 2 messages MUST carry round 1's reasoning_content!
    r2_assistant = [m for m in provider.recorded_messages[1] if m.get("role") == "assistant"][0]
    assert r2_assistant["reasoning_content"].startswith("先摸底")

    # Verify Round 3 received transient visual screenshot image_url
    r3_user = provider.recorded_messages[2][-1]
    assert isinstance(r3_user["content"], list)
    assert any(p.get("type") == "image_url" for p in r3_user["content"])

    # Verify grouped read-only tools shared a groupId, and checkpoint was emitted!
    tool_events = [e for e in events if e.get("sessionUpdate") == "tool_call"]
    read_gids = [e.get("groupId") for e in tool_events if e.get("name") in ("layout_inspect", "region_occupancy")]
    assert len(read_gids) == 2 and read_gids[0] == read_gids[1] and read_gids[0].startswith("grp_")

    cp_events = [e for e in events if e.get("sessionUpdate") == "turn_checkpoint"]
    assert len(cp_events) == 1
    assert cp_events[0]["undo_steps"] == 3
    assert cp_events[0]["created_cells"] == ["PAD_ROW4"]
    assert cp_events[0]["verify_status"] == "passed"
    assert cp_events[0]["saved"] is False

    # Verify screenshot data_url was NEVER written to disk session.jsonl!
    raw_jsonl = store.session_path.read_text(encoding="utf-8")
    assert "data:image" not in raw_jsonl


def test_approve_mode_highlights_canvas_preview_and_clears_on_reject(tmp_path):
    klink_log = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_log.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        return {"ok": True}

    turns = [
        ProviderTurn(
            tool_calls=[
                {
                    "id": "c_draw",
                    "type": "function",
                    "function": {
                        "name": "draw_shapes",
                        "arguments": json.dumps({"layer": "2/0", "bbox_um": [0, 0, 50, 50]}),
                    },
                }
            ],
            finish_reason="tool_calls",
        ),
        ProviderTurn(content="好的，已取消写入。", finish_reason="stop"),
    ]

    perm_payloads = []
    harness = AgentHarness(
        provider=_ScriptedProvider(turns),
        registry=build_default_registry(),
        store=SessionStore("D:/work/approve.gds", root=tmp_path),
        klink_call=fake_klink,
        emit_update=lambda _e: None,
        request_permission=lambda p: (perm_payloads.append(p) or "reject-once"),
    )
    out = harness.run_turn("画一个 50um 方块", access_mode="approve")
    assert out["checkpoint"]["writes_count"] == 0
    assert len(perm_payloads) == 1
    assert perm_payloads[0]["toolCall"]["preview"]["preview_bbox_um"] == [0.0, 0.0, 50.0, 50.0]
    # Amber highlight preview before approval + cleared on rejection!
    methods = [m for m, _ in klink_log]
    assert "view.highlight" in methods
    assert "view.highlight_clear" in methods
    assert "shape.insert_many" not in methods


def test_acp_stdio_server_streaming_and_graceful_cancel(tmp_path):
    script = Path(__file__).resolve().parent.parent / "plugin" / "python" / "agent_core" / "acp_server.py"
    env = dict(os.environ)
    env["AGENT_CHANNEL_HOME"] = str(tmp_path)
    env["AGENT_CHANNEL_DEEPSEEK_FAKE"] = "这是一条真流式测试回复，分成多个片段到达。"
    proc = subprocess.Popen(
        [sys.executable, "-u", str(script)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        def send(obj):
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()

        def read_until_id(target_id, timeout=6.0):
            msgs = []
            deadline = time.time() + timeout
            while time.time() < deadline:
                line = proc.stdout.readline()
                if not line:
                    break
                msg = json.loads(line)
                msgs.append(msg)
                if msg.get("id") == target_id:
                    return msgs
            raise AssertionError("timeout waiting for id=%s, got %s" % (target_id, msgs))

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}})
        r1 = read_until_id(1)[-1]
        assert r1["result"]["agentCapabilities"]["streaming"] is True

        send({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"layoutPath": "D:/demo.gds", "accessMode": "local"}})
        r2 = read_until_id(2)[-1]
        sid = r2["result"]["sessionId"]
        assert sid.startswith("sess_v3_")

        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {
                    "sessionId": sid,
                    "prompt": [{"type": "text", "text": "你好"}],
                    "reasoning_effort": "high",
                },
            }
        )
        frames = read_until_id(3)
        updates = [f["params"]["update"] for f in frames if f.get("method") == "session/update"]
        text_chunks = [u["content"]["text"] for u in updates if u.get("sessionUpdate") == "agent_message_chunk"]
        thought_chunks = [u["content"]["text"] for u in updates if u.get("sessionUpdate") == "agent_thought_chunk"]
        assert len(text_chunks) >= 2  # Genuinely streamed in multiple chunks!
        assert "".join(text_chunks) == "这是一条真流式测试回复，分成多个片段到达。"
        assert len(thought_chunks) >= 1
        assert any(u.get("sessionUpdate") == "thought_done" for u in updates)

        # Cooperative cancel works without killing the process!
        send({"jsonrpc": "2.0", "id": 4, "method": "session/cancel", "params": {"sessionId": sid}})
        r4 = read_until_id(4)[-1]
        assert r4["result"]["cancelled"] is True
        assert proc.poll() is None  # Still alive!
    finally:
        proc.kill()
        proc.wait(timeout=3)
