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

from memory_store import (  # noqa: E402
    MemoryStore,
    digest_from_info,
    extract_user_facts,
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
    print("ok")
