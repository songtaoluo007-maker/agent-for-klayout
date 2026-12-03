"""L2 playbook curator: 3-strike keys, DRC filter, reflector not in tool_rounds."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"
sys.path.insert(0, str(PY_DIR))

from memory_store import MemoryStore, format_playbook  # noqa: E402
from playbook import (  # noqa: E402
    PLAYBOOK_MAX,
    bullet_key,
    forget_key,
    forget_user_phrase,
    record_bullet,
)


def test_bullet_key_whitespace_normalized():
    text = "  origin   偏了  "
    expected = hashlib.sha256("failure|origin 偏了".encode("utf-8")).hexdigest()[:16]
    assert bullet_key("failure", text) == expected
    assert len(expected) == 16
    assert bullet_key("failure", "origin 偏了") == expected
    assert bullet_key("recipe", "origin 偏了") != expected


def test_same_key_increments_strikes_stored_at_three(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    text = "origin 偏了"
    first = record_bullet(store, "failure", text, "execution")
    assert first is not None
    assert first["strikes"] == 1
    assert first["key"] == bullet_key("failure", text)
    second = record_bullet(store, "failure", "  origin   偏了 ", "execution")
    assert second["strikes"] == 2
    assert second["key"] == first["key"]
    assert len(store.load_playbook()) == 1
    third = record_bullet(store, "failure", text, "execution")
    assert third["strikes"] == 3
    loaded = store.load_playbook()
    assert len(loaded) == 1
    assert loaded[0]["strikes"] == 3
    assert loaded[0]["key"] == first["key"]
    raw = json.loads(store.playbook_path.read_text(encoding="utf-8"))
    assert raw["schema"] == 1
    assert raw["bullets"][0]["strikes"] == 3
    injected = format_playbook(loaded)
    assert "origin 偏了" in injected


def test_drc_and_fake_pdk_rejected(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    needles = ("DRC", "设计规则", "层用途", "不得重叠", "客户规则", "PDK", "pdk", "drc error")
    for text in needles:
        assert record_bullet(store, "failure", text, "execution") is None
        assert record_bullet(store, "recipe", text, "user") is None
        assert record_bullet(store, "cell_card", text, "project_file") is None
    assert store.load_playbook() == []
    ok = record_bullet(store, "recipe", "西侧再放一排对齐 origin_y", "execution")
    assert ok is not None
    assert ok["strikes"] == 1
    again = record_bullet(store, "recipe", "西侧再放一排对齐 origin_y 含 DRC", "execution")
    assert again is None
    assert store.load_playbook()[0]["strikes"] == 1


def test_bad_source_and_layer_claim_rejected(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    assert record_bullet(store, "recipe", "对齐现有阵列", "model") is None
    assert record_bullet(store, "recipe", "对齐现有阵列", "klink") is None
    assert record_bullet(store, "recipe", "对齐现有阵列", "") is None
    assert record_bullet(store, "nope", "对齐现有阵列", "execution") is None
    assert record_bullet(store, "failure", "legal spacing 0.1um", "execution") is None
    assert record_bullet(store, "failure", "法定间距 100um", "user") is None
    allowed = record_bullet(store, "recipe", "legal spacing from readme", "project_file")
    assert allowed is not None
    assert allowed["source"] == "project_file"
    assert store.load_playbook()
    assert record_bullet(store, "recipe", "对齐现有阵列", "execution") is not None


def test_forget_by_key_and_user_phrase(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    bullet = record_bullet(store, "recipe", "不要用截图估 pitch", "user")
    key = bullet["key"]
    assert forget_key(store, key) is True
    assert store.load_playbook() == []
    assert forget_key(store, key) is False
    record_bullet(store, "failure", "insert_instance 被拒后勿重试坐标", "execution")
    assert forget_user_phrase(store, "不要记这个") is True
    assert store.load_playbook() == []
    kept = record_bullet(store, "recipe", "先 query 再放", "user")
    other = record_bullet(store, "recipe", "失败则 undo", "execution")
    assert forget_user_phrase(store, "不要记这个 先 query 再放") is True
    left = store.load_playbook()
    assert len(left) == 1
    assert left[0]["key"] == other["key"]
    assert left[0]["key"] != kept["key"]


def test_cap_eight_bullets_fifo(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    for i in range(PLAYBOOK_MAX + 1):
        record_bullet(store, "recipe", "hint-%02d" % i, "user")
    bullets = store.load_playbook()
    assert len(bullets) == 8
    texts = [item.get("text") for item in bullets]
    assert "hint-00" not in texts
    assert "hint-08" in texts
    assert texts[0] == "hint-01"
    assert texts[-1] == "hint-08"


def test_ids_assigned_by_curator_max_plus_one(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    first = record_bullet(store, "recipe", "第一条", "user")
    assert first["id"] == "b001"
    second = record_bullet(store, "failure", "第二条", "execution")
    assert second["id"] == "b002"
    for i in range(6):
        record_bullet(store, "recipe", "more-%d" % i, "user")
    ids = [item["id"] for item in store.load_playbook()]
    assert ids == ["b001", "b002", "b003", "b004", "b005", "b006", "b007", "b008"]
    record_bullet(store, "recipe", "overflow", "user")
    ids = [item["id"] for item in store.load_playbook()]
    assert "b001" not in ids
    assert ids[-1] == "b009"
    assert len(set(ids)) == 8
    forget_key(store, store.load_playbook()[0]["key"])
    nxt = record_bullet(store, "recipe", "after-delete", "user")
    leftover = [item["id"] for item in store.load_playbook()]
    assert nxt["id"] == "b010"
    assert leftover.count("b010") == 1
    assert len(set(leftover)) == len(leftover)
    assert "b002" not in leftover


def test_reflector_not_counted_in_tool_rounds(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    completes = []
    complete_stages = []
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

    def _tool_call(name, args, ident="c1"):
        return {
            "id": ident,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append({"names": names, "effort": effort, "stage": getattr(agent, "_stage", "")})
        complete_stages.append(getattr(agent, "_stage", ""))
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [_tool_call("submit_job_card", {"intent": "draw", "purpose": "画个方块"})],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
        if not names:
            return {
                "content": "recipe: 画框用卡上 boxes 不要手填坐标",
                "reasoning": "",
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
            }
        return {
            "content": "好",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "high"
    agent._tool_rounds = 0
    agent._agent_loop([{"role": "user", "content": "请在视口画一个方块"}])

    drawing = [c for c in completes if c["stage"] in ("card", "inspect", "place", "draw")]
    reflect = [c for c in completes if c["stage"] in ("done", "aborted")]
    assert agent._tool_rounds == len(drawing)
    assert len(reflect) == 1
    assert reflect[0]["effort"] == "none"
    assert reflect[0]["names"] == []
    assert agent._tool_rounds == len(completes) - 1
    assert int(getattr(agent, "_reflect_tokens", 0) or 0) == 60
    bag = getattr(agent, "_turn_usage", None) or {}
    assert int(bag.get("total_tokens") or 0) != 60
    # card + freehand draw (inspect skipped when the card is ready). Reflector 60 is excluded.
    assert int(bag.get("total_tokens") or 0) == 15 + 10
    blob = "\n".join(spoken)
    assert "自检通过" in blob or "自检未通过" in blob
    stored = agent._store.load_playbook()
    assert stored
    assert stored[0]["source"] == "execution"
    assert stored[0]["kind"] in ("recipe", "failure")
    assert "boxes" in stored[0]["text"]


def test_reflector_skips_fake_without_hang(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.setenv("AGENT_CHANNEL_DEEPSEEK_FAKE", "最终答案。")
    import deepseek_acp as ds

    completes = []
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
        completes.append(names)
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "submit_job_card",
                            "arguments": json.dumps({"intent": "draw", "purpose": "画个方块"}),
                        },
                    }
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
    agent._agent_loop([{"role": "user", "content": "请在视口画一个方块"}])
    assert agent._tool_rounds == len(completes)
    assert agent._store.load_playbook() == []
    assert getattr(agent, "_reflect_tokens", 0) == 0


def test_reflector_skips_forget_mark_even_if_playbook_empty(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    called = []

    def fake_complete(*_args, **_kwargs):
        called.append(1)
        return {
            "content": "recipe: should not store",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    agent = ds.DeepSeekAgent()
    agent._last_user = "不要记这个"
    agent._stage = "done"
    agent._job_card = None
    agent._reflect_once("自检通过。")
    assert called == []
    assert agent._store.load_playbook() == []
    record_bullet(agent._store, "recipe", "旧配方", "user")
    agent._reflect_once("自检通过。")
    assert called == []
    assert agent._store.load_playbook() == []


def test_playbook_cross_gds_isolation(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    a = MemoryStore(str(tmp_path / "A.gds"), root=tmp_path)
    b = MemoryStore(str(tmp_path / "B.gds"), root=tmp_path)
    assert a.project_id != b.project_id
    assert a.playbook_path.parent == a.project_dir
    assert a.playbook_path == a.project_dir / "playbook.json"
    assert a.playbook_path.parent == a.session_path.parent
    record_bullet(a, "recipe", "只属于 A 图", "user")
    assert a.load_playbook()
    assert b.load_playbook() == []
    assert not b.playbook_path.exists() or json.loads(b.playbook_path.read_text(encoding="utf-8")).get("bullets") in (
        None,
        [],
    )
    record_bullet(b, "failure", "只属于 B 图", "execution")
    texts_a = [item["text"] for item in a.load_playbook()]
    texts_b = [item["text"] for item in b.load_playbook()]
    assert texts_a == ["只属于 A 图"]
    assert texts_b == ["只属于 B 图"]
    assert a.playbook_path != b.playbook_path
