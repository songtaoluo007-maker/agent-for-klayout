"""Memory store: GDS isolation, fact extract, no polygon dumps."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"
sys.path.insert(0, str(PY_DIR))

from access_policy import load_loop_mode  # noqa: E402
from memory_store import (  # noqa: E402
    HISTORY_CHAR_BUDGET,
    RECENT_MESSAGES,
    V2_HISTORY_CHAR_BUDGET,
    V2_RECENT_MESSAGES,
    MemoryStore,
    digest_from_info,
    extract_user_facts,
    format_cards,
    is_identity_assistant,
    project_id,
    sanitize_text,
    strip_identity_prefix,
)


def test_gds_isolation(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    a = MemoryStore(str(tmp_path / "A.gds"), root=tmp_path)
    b = MemoryStore(str(tmp_path / "B.gds"), root=tmp_path)
    a.append("user", "你好，我是罗松涛")
    a.append("assistant", "你好。")
    assert a.project_id != b.project_id
    assert any("罗松涛" in (f.get("text") or "") for f in a.load_facts())
    assert b.load_facts() == []
    assert not b.session_path.exists() or b.load_recent() == []


def test_survives_new_store_instance(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    layout = str(tmp_path / "00_new.gds")
    first = MemoryStore(layout, root=tmp_path)
    first.append("user", "我是罗松涛")
    first.append("assistant", "记下了。")
    pid = first.project_id
    second = MemoryStore(layout, root=tmp_path)
    assert second.project_id == pid
    facts = format_join(second)
    assert "罗松涛" in facts
    recent = second.load_recent()
    assert any("罗松涛" in (m.get("content") or "") for m in recent)


def test_thought_is_display_only(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "1+1")
    store.append("thought", "先算加法。")
    store.append("assistant", "等于 2。")
    recent = store.load_recent()
    assert not any("先算加法" in (m.get("content") or "") for m in recent)
    turns = store.display_turns()
    kinds = [t.get("kind") for t in turns]
    assert "thought" in kinds
    thought = next(t for t in turns if t.get("kind") == "thought")
    assert thought.get("text") == "先算加法。"
    assert thought.get("expanded") is False


def test_sanitize_drops_points():
    blob = json.dumps({"count": 1, "objects": [{"points_dbu": [[0, 0], [10, 0], [10, 10]]}]})
    assert "points_dbu" not in sanitize_text(blob)
    assert sanitize_text(blob) == "[已省略坐标]"
    long_nums = "bbox " + ",".join(str(i) for i in range(20))
    assert "已省略" in sanitize_text(long_nums)
    shot = "data:image/png;base64," + ("A" * 200)
    assert sanitize_text(shot) == "[已省略截图]"


def test_jsonl_never_keeps_points(tmp_path: Path):
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("tool", json.dumps({"points_dbu": [[1, 2], [3, 4], [5, 6]]}), {"kind": "selection"})
    raw = store.session_path.read_text(encoding="utf-8")
    assert "points_dbu" not in raw
    assert "[1, 2]" not in raw


def test_extract_name():
    assert extract_user_facts("你好，我是罗松涛") == ["用户自称罗松涛"]
    assert extract_user_facts("我是谁") == []
    assert extract_user_facts("我是嵌在 KLayout 里的助手") == []


def test_digest_uses_basename_only():
    digest = digest_from_info(
        {
            "has_view": True,
            "cell": "00_new",
            "file": r"C:\Users\Administrator\Documents\klayout-panel\samples\00_new.gds",
            "top_cells": ["00_new"],
            "layers": [{"layer": 2, "datatype": 0}, {"layer": 1, "datatype": 0}],
        }
    )
    assert digest["file"] == "00_new.gds"
    assert "Documents" not in digest["file"]
    assert digest["layers"] == ["2/0", "1/0"]


def test_assemble_drops_junk_and_identity_qa(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "这是 DeepSeek 测试回复。")
    store.append("user", "我是谁")
    store.append("assistant", "你叫罗松涛。")
    store.append("user", "我是谁")
    store.append("assistant", "你叫罗松涛。")
    msgs = store.assemble_messages("sys", "现在连的是哪个模型？")
    blob = "\n".join(m["content"] for m in msgs)
    assert "测试回复" not in blob
    hist = [m for m in msgs if m["role"] != "system"]
    assert not any(m["content"] == "我是谁" for m in hist[:-1])
    assert hist[-1]["content"] == "现在连的是哪个模型？"
    assert any("罗松涛" in (m.get("content") or "") for m in msgs if m["role"] == "system")
    assert any("你好，我是罗松涛" in (m.get("content") or "") for m in hist)


def test_display_keeps_identity_drops_junk(tmp_path: Path):
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "这是 DeepSeek 测试回复。")
    store.append("user", "我是谁")
    store.append("assistant", "你叫罗松涛。")
    store.append("user", "我是谁")
    store.append("assistant", "你叫罗松涛。")
    turns = store.display_turns()
    texts = [t["text"] for t in turns]
    assert "这是 DeepSeek 测试回复。" not in texts
    assert "你好，我是罗松涛" not in texts
    assert texts.count("我是谁") == 1
    assert any(t["kind"] == "agent" and "罗松涛" in t["text"] for t in turns)


def test_display_strips_name_leak_and_orphans(tmp_path: Path):
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "这是 DeepSeek 测试回复。")
    store.append("user", "我是谁")
    store.append("user", "我是谁")
    store.append("user", "用一句话证明你已连上 DeepSeek 开放接口，不要提密钥。")
    store.append("assistant", "你叫罗松涛。这句回复由 DeepSeek 开放接口生成，所以能连上。")
    store.append("user", "先别提任何人的名字。现在侧栏连的是哪个后端？只答后端名。")
    store.append("assistant", "后端：DeepSeek。")
    store.append("user", "我是谁")
    store.append("assistant", "你是罗松涛。")
    turns = store.display_turns()
    texts = [t["text"] for t in turns]
    assert not any(t.startswith("你叫罗松涛。这句") for t in texts)
    assert "这是 DeepSeek 测试回复。" not in texts
    assert texts.count("我是谁") == 1
    assert "用一句话证明你已连上 DeepSeek 开放接口，不要提密钥。" in texts
    assert any("这句回复由 DeepSeek 开放接口生成" in t for t in texts)
    assert "后端：DeepSeek。" in texts
    assert any(t["kind"] == "agent" and t["text"] == "你是罗松涛。" for t in turns)


def test_display_collapses_bare_name_reply(tmp_path: Path):
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "记下了。")
    store.append("user", "我是谁")
    store.append("assistant", "你是罗松涛。")
    store.append("user", "我是谁")
    store.append("assistant", "罗松涛。")
    turns = store.display_turns()
    texts = [t["text"] for t in turns]
    assert texts.count("我是谁") == 1
    assert "你是罗松涛。" not in texts
    assert "罗松涛。" in texts


def test_assemble_drops_name_leak(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "记下了。")
    store.append("user", "用一句话证明你已连上 DeepSeek 开放接口，不要提密钥。")
    store.append("assistant", "你叫罗松涛。这句回复由 DeepSeek 开放接口生成，所以能连上。")
    msgs = store.assemble_messages("sys", "现在连的是哪个模型？")
    blob = "\n".join(m["content"] for m in msgs)
    assert "你叫罗松涛。这句回复" not in blob
    assert "这句回复由 DeepSeek" not in blob
    assert any("罗松涛" in (m.get("content") or "") for m in msgs if m["role"] == "system")


def test_strip_identity_prefix():
    assert strip_identity_prefix("你叫罗松涛。") == "你叫罗松涛。"
    assert strip_identity_prefix("你是罗松涛。") == "你是罗松涛。"
    assert (
        strip_identity_prefix("你叫罗松涛。这句回复由 DeepSeek 开放接口生成，所以能连上。")
        == "这句回复由 DeepSeek 开放接口生成，所以能连上。"
    )
    assert strip_identity_prefix("后端：DeepSeek。") == "后端：DeepSeek。"
    assert is_identity_assistant("你叫罗松涛。这句回复由 DeepSeek 开放接口生成，所以能连上。", loose=True)
    assert not is_identity_assistant("你叫罗松涛。这句回复由 DeepSeek 开放接口生成，所以能连上。")
    assert not is_identity_assistant("你叫我怎么帮你？")
    assert not is_identity_assistant("你叫我怎么帮你？", loose=True)
    assert not is_identity_assistant("你是嵌在 KLayout 里的助手", loose=True)


def test_clear_transcript_keeps_facts(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.append("user", "你好，我是罗松涛")
    store.append("assistant", "记下了。")
    store.append("user", "查询当前版图")
    store.append("assistant", "单元 00_new。")
    assert store.display_turns()
    store.clear_transcript()
    assert store.display_turns() == []
    assert store.load_recent() == []
    assert any("罗松涛" in (f.get("text") or "") for f in store.load_facts())
    raw = store.session_path.read_text(encoding="utf-8").strip()
    assert raw == ""


def test_project_id_stable():
    os.environ["USERNAME"] = "Administrator"
    p1 = project_id(r"C:\work\A.gds")
    p2 = project_id(r"C:\work\A.gds")
    p3 = project_id(r"C:\work\B.gds")
    assert p1 == p2
    assert p1 != p3


def _card_by_id(cards, card_id):
    for item in cards:
        if item.get("id") == card_id:
            return item
    return None


def test_layout_cards_roundtrip(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    layout = str(tmp_path / "00_new.gds")
    store = MemoryStore(layout, root=tmp_path)
    assert store.load_cards() == []
    assert _card_by_id(store.load_cards(), "missing") is None
    assert not store.cards_path.exists()
    assert store.cards_path == store.project_dir / "layout_cards.json"
    assert store.cards_path.parent == store.session_path.parent
    card = {
        "id": "teg-esd-ct-pitch-a",
        "intent": "place",
        "purpose": "西侧再放4列",
        "child": "ESD_CT_Pad_33",
        "origin_um": [-4416.24, -693.88],
        "array": {"na": 1, "nb": 4},
    }
    stored = store.upsert_card(card)
    assert stored["id"] == "teg-esd-ct-pitch-a"
    assert store.cards_path.exists()
    raw = store.cards_path.read_text(encoding="utf-8")
    assert "-4416.24" in raw
    loaded = _card_by_id(store.load_cards(), "teg-esd-ct-pitch-a")
    assert loaded["child"] == "ESD_CT_Pad_33"
    assert loaded["origin_um"] == [-4416.24, -693.88]
    assert loaded["array"]["nb"] == 4
    store.upsert_card({"id": "teg-esd-ct-pitch-a", "intent": "place", "purpose": "更新", "child": "ESD_CT_Pad_33"})
    assert len(store.load_cards()) == 1
    assert _card_by_id(store.load_cards(), "teg-esd-ct-pitch-a")["purpose"] == "更新"
    again = MemoryStore(layout, root=tmp_path)
    assert _card_by_id(again.load_cards(), "teg-esd-ct-pitch-a")["child"] == "ESD_CT_Pad_33"
    other = MemoryStore(str(tmp_path / "B.gds"), root=tmp_path)
    assert other.project_id != store.project_id
    assert other.load_cards() == []


def test_layout_cards_cap_keeps_newest_twelve(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    for i in range(13):
        store.upsert_card({"id": "card-%02d" % i, "purpose": "p%d" % i})
    cards = store.load_cards()
    assert len(cards) == 12
    ids = [item.get("id") for item in cards]
    assert "card-00" not in ids
    assert ids[-1] == "card-12"
    injected = format_cards(cards)
    assert "card-00" not in injected
    assert "card-12" in injected
    overflow = format_cards([{"id": "old-%02d" % i} for i in range(13)])
    assert "old-00" not in overflow
    assert "old-12" in overflow
    fresh = MemoryStore(str(tmp_path / "auto.gds"), root=tmp_path)
    for _ in range(12):
        fresh.upsert_card({})
    fresh.upsert_card({})
    fresh.upsert_card({})
    auto_ids = [item.get("id") for item in fresh.load_cards()]
    assert len(auto_ids) == 12
    assert len(set(auto_ids)) == 12
    assert "c001" not in auto_ids
    assert "c002" not in auto_ids
    assert auto_ids[-2] == "c013"
    assert auto_ids[-1] == "c014"


def test_format_cards_skips_inspect_and_chat():
    injected = format_cards(
        [
            {"id": "p1", "intent": "place", "purpose": "西侧再放4列"},
            {"id": "i1", "intent": "inspect", "purpose": "查询版图"},
            {"id": "c1", "intent": "chat", "purpose": "闲聊"},
            {"id": "d1", "intent": "draw", "purpose": "画个方块"},
        ]
    )
    assert "【本图作业卡】" in injected
    assert "p1" in injected
    assert "d1" in injected
    assert "i1" not in injected
    assert "c1" not in injected
    assert '"intent":"inspect"' not in injected
    assert '"intent":"chat"' not in injected
    assert format_cards([{"id": "i2", "intent": "inspect"}]) == ""
    assert format_cards([{"id": "c2", "intent": "chat"}]) == ""
    crowded = [{"id": "place-keep", "intent": "place", "purpose": "西侧"}]
    crowded.extend({"id": "insp-%02d" % i, "intent": "inspect"} for i in range(12))
    injected_keep = format_cards(crowded)
    assert "place-keep" in injected_keep
    assert "insp-" not in injected_keep


def test_layout_cards_drop_inspect_chat_from_cap(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    raw = [{"id": "place-old", "intent": "place", "purpose": "西侧"}]
    raw.extend({"id": "insp-%02d" % i, "intent": "inspect", "purpose": "查询版图"} for i in range(12))
    store.cards_path.parent.mkdir(parents=True, exist_ok=True)
    store.cards_path.write_text(
        json.dumps({"schema": 1, "project_id": store.project_id, "cards": raw}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    assert '"intent": "inspect"' in store.cards_path.read_text(encoding="utf-8")
    loaded = store.load_cards()
    assert [item.get("id") for item in loaded] == ["place-old"]
    assert not any(str(item.get("intent") or "") in ("inspect", "chat") for item in loaded)
    assert "insp-" not in format_cards(loaded)
    assert store.upsert_card({"id": "insp-new", "intent": "inspect"}) is None
    assert store.upsert_card({"id": "chat-new", "intent": "chat"}) is None
    assert [item.get("id") for item in store.load_cards()] == ["place-old"]
    store.upsert_card({"id": "place-new", "intent": "place", "purpose": "北侧"})
    assert [item.get("id") for item in store.load_cards()] == ["place-old", "place-new"]
    disk = store.cards_path.read_text(encoding="utf-8")
    assert '"intent": "inspect"' not in disk
    assert '"intent": "chat"' not in disk
    assert "place-new" in disk


def test_upsert_coords_stay_off_session_jsonl(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.upsert_card(
        {
            "id": "teg-esd-ct-pitch-a",
            "intent": "place",
            "child": "ESD_CT_Pad_33",
            "origin_um": [-4416.24, -693.88],
        }
    )
    assert "-4416.24" in store.cards_path.read_text(encoding="utf-8")
    if store.session_path.exists():
        assert "-4416.24" not in store.session_path.read_text(encoding="utf-8")
    store.append("user", "再放一排")
    store.append("assistant", "已记下作业卡。")
    assert "-4416.24" not in store.session_path.read_text(encoding="utf-8")


def test_last_check_roundtrip_stays_off_session_and_card_inject(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    assert store.load_last_check() is None
    card = {
        "id": "draw-1",
        "intent": "draw",
        "purpose": "画个方块",
        "checks": ["no_save", "box_written"],
    }
    snap = {
        "this_turn_writes": [{"kind": "draw_box", "bbox_um": [0.0, 0.0, 10.0, 10.0]}],
        "undo_txn_count": 1,
    }
    stored = store.save_last_check(card, snap)
    assert stored is not None
    assert store.last_check_path.exists()
    loaded = store.load_last_check()
    assert loaded["card"]["id"] == "draw-1"
    assert loaded["snap"]["undo_txn_count"] == 1
    assert "10.0" in store.last_check_path.read_text(encoding="utf-8")
    if store.session_path.exists():
        assert "10.0" not in store.session_path.read_text(encoding="utf-8")
    injected = format_cards(store.load_cards())
    assert "draw-1" not in injected
    again = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    assert again.load_last_check()["card"]["purpose"] == "画个方块"


def test_system_l0_sha256_pin():
    import hashlib

    from deepseek_acp import SYSTEM

    assert (
        hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()
        == "3278e01f7c0cdcee77715ff1a069bef90848b2c79efcfb0bf5acfaadb312eb23"
    )


def test_clear_playbook(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    store.playbook_path.write_text(
        json.dumps({"schema": 1, "project_id": store.project_id, "bullets": [{"id": "b001", "text": "旧配方"}]}),
        encoding="utf-8",
    )
    assert store.load_playbook()
    store.clear_playbook()
    data = json.loads(store.playbook_path.read_text(encoding="utf-8"))
    assert data["bullets"] == []
    assert store.load_playbook() == []


def test_v1_window_constants_and_v2_assemble(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    os.environ.pop("AGENT_CHANNEL_LOOP", None)
    assert RECENT_MESSAGES == 16
    assert HISTORY_CHAR_BUDGET == 8000
    assert V2_RECENT_MESSAGES == 8
    assert V2_HISTORY_CHAR_BUDGET == 4000
    assert load_loop_mode() == "v1"
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    for i in range(20):
        store.append("user", "用户句-%02d-%s" % (i, "u" * 80))
        store.append("assistant", "助手句-%02d-%s" % (i, "a" * 80))
    l0 = "L0-SYSTEM-MUST-NOT-CHANGE"
    v1 = store.assemble_messages(l0, "当前问题")
    v2 = store.assemble_messages(l0, "当前问题", loop_mode="v2")
    assert v1[0]["content"] == l0
    assert v2[0]["content"] == l0
    assert v1[0]["content"] is l0

    def hist(msgs):
        return [m for m in msgs[1:-1] if m["role"] != "system"]

    h1, h2 = hist(v1), hist(v2)
    assert len(h1) <= RECENT_MESSAGES
    assert len(h2) <= V2_RECENT_MESSAGES
    assert len(h1) > len(h2)
    assert sum(len(m["content"] or "") for m in h2) <= V2_HISTORY_CHAR_BUDGET
    store.upsert_card({"id": "teg", "intent": "place", "child": "ESD_CT_Pad_33", "origin_um": [-4416.24, -693.88]})
    injected = store.assemble_messages(l0, "hello")
    assert injected[0]["content"] == l0
    extra = "\n".join(m["content"] for m in injected[1:] if m["role"] == "system")
    assert "teg" in extra
    assert "ESD_CT_Pad_33" in extra


def test_v2_char_budget_smaller_than_v1(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    store = MemoryStore(str(tmp_path / "wide.gds"), root=tmp_path)
    for i in range(12):
        store.append("user", "U%d " % i + ("u" * 900))
        store.append("assistant", "A%d " % i + ("a" * 900))
    v1 = store.assemble_messages("sys", "now")
    v2 = store.assemble_messages("sys", "now", loop_mode="v2")
    assert v1[0]["content"] == "sys"
    assert v2[0]["content"] == "sys"

    def hist(msgs):
        return [m for m in msgs[1:-1] if m["role"] != "system"]

    h1, h2 = hist(v1), hist(v2)
    size1 = sum(len(m["content"] or "") for m in h1)
    size2 = sum(len(m["content"] or "") for m in h2)
    assert size1 <= HISTORY_CHAR_BUDGET
    assert size2 <= V2_HISTORY_CHAR_BUDGET
    assert size1 > size2
    assert len(h1) <= RECENT_MESSAGES
    assert len(h2) <= V2_RECENT_MESSAGES


def test_load_loop_mode_env_and_config(tmp_path: Path):
    os.environ["AGENT_CHANNEL_HOME"] = str(tmp_path)
    os.environ.pop("AGENT_CHANNEL_LOOP", None)
    assert load_loop_mode() == "v1"
    (tmp_path / "config.json").write_text(json.dumps({"loop_mode": "v2"}), encoding="utf-8")
    assert load_loop_mode() == "v2"
    os.environ["AGENT_CHANNEL_LOOP"] = "v1"
    assert load_loop_mode() == "v1"
    os.environ.pop("AGENT_CHANNEL_LOOP", None)


def format_join(store: MemoryStore) -> str:
    return " ".join(item.get("text") or "" for item in store.load_facts())


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp(prefix="agent-mem-"))
    test_gds_isolation(tmp / "iso")
    test_survives_new_store_instance(tmp / "surv")
    test_sanitize_drops_points()
    test_jsonl_never_keeps_points(tmp / "pts")
    test_extract_name()
    test_digest_uses_basename_only()
    test_assemble_drops_junk_and_identity_qa(tmp / "asm")
    test_display_keeps_identity_drops_junk(tmp / "disp")
    test_display_strips_name_leak_and_orphans(tmp / "leak")
    test_display_collapses_bare_name_reply(tmp / "bare")
    test_assemble_drops_name_leak(tmp / "aleak")
    test_strip_identity_prefix()
    test_clear_transcript_keeps_facts(tmp / "clr")
    test_project_id_stable()
    test_layout_cards_roundtrip(tmp / "cards")
    test_layout_cards_cap_keeps_newest_twelve(tmp / "cap")
    test_format_cards_skips_inspect_and_chat()
    test_layout_cards_drop_inspect_chat_from_cap(tmp / "dropinsp")
    test_upsert_coords_stay_off_session_jsonl(tmp / "nocoord")
    test_last_check_roundtrip_stays_off_session_and_card_inject(tmp / "lastchk")
    test_system_l0_sha256_pin()
    test_clear_playbook(tmp / "play")
    test_v1_window_constants_and_v2_assemble(tmp / "win")
    test_v2_char_budget_smaller_than_v1(tmp / "budget")
    test_load_loop_mode_env_and_config(tmp / "loop")
    print("ok")
