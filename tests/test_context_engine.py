"""Tests for prefix-cache-stable ContextEngine, L1/L2 compaction, and SessionStore."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.context_engine import (
    ContextEngine,
    apply_l1_tool_result_clearing,
    strip_prior_turn_reasoning,
)
from agent_core.knowledge.designer_tenets import SYSTEM_PROMPT
from agent_core.session_store import SessionStore


def test_prefix_system_prompt_is_byte_stable_across_turns(tmp_path):
    store = SessionStore("D:/proj/chip_a.gds", root=tmp_path)
    ctx = ContextEngine(store)

    m1 = ctx.assemble("查一下图层", live_info={"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": [{"layer": 1, "datatype": 0}]})
    store.append_record("user", "记住我是张三")
    store.append_record("assistant", "好的，张三。")
    m2 = ctx.assemble("画个护环", live_info={"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": [{"layer": 1, "datatype": 0}, {"layer": 2, "datatype": 0}]})

    # L0 system message must be byte-identical so KV prefix cache hits
    assert m1[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert m2[0] == m1[0]
    # Dynamic context and facts live in the latest user turn
    assert "<workspace_context>" in m2[-1]["content"]
    assert "用户称呼：张三" in m2[-1]["content"]
    assert "2/0" in m2[-1]["content"]


def test_interleaved_thinking_keeps_active_turn_reasoning_only():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "content": "done", "reasoning_content": "old thought"},
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "content": None, "reasoning_content": "active thought", "tool_calls": []},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    cleaned = strip_prior_turn_reasoning(msgs, keep_from_index=3)
    assert "reasoning_content" not in cleaned[2]
    assert cleaned[4]["reasoning_content"] == "active thought"


def test_l1_tool_result_clearing_folds_old_bulky_outputs():
    bulky = "LINE1_SUMMARY\n" + ("x" * 1000)
    msgs = [{"role": "system", "content": "s"}]
    for i in range(10):
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": bulky})
    cleared = apply_l1_tool_result_clearing(msgs)
    assert cleared[1]["content"].startswith("[早期工具输出已折叠: LINE1_SUMMARY")
    assert cleared[-1]["content"] == bulky


def test_session_store_isolation_and_clear_keeps_facts(tmp_path):
    s1 = SessionStore("D:/proj/a.gds", root=tmp_path)
    s2 = SessionStore("D:/proj/b.gds", root=tmp_path)
    assert s1.project_id != s2.project_id

    s1.append_record("user", "我是李四")
    s1.append_record("assistant", "你好李四")
    assert len(s1.display_turns()) == 2
    assert len(s2.display_turns()) == 0
    assert any("李四" in f["text"] for f in s1.load_facts())

    s1.clear_transcript()
    assert s1.display_turns() == []
    assert any("李四" in f["text"] for f in s1.load_facts())
