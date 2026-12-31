"""Comprehensive v4 white-box, anti-contamination red-team, and ACP RPC tests."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PY = ROOT / "plugin" / "python"
if str(PLUGIN_PY) not in sys.path:
    sys.path.insert(0, str(PLUGIN_PY))

from agent_core.context_engine import ContextEngine
from agent_core.harness import AgentHarness
from agent_core.knowledge.designer_tenets import SYSTEM_PROMPT
from agent_core.knowledge.skills import list_available_skills, load_skill
from agent_core.memory import (
    KIND_LESSON,
    KIND_LEXICON,
    KIND_PREF,
    SCOPE_GLOBAL,
    SCOPE_PROJECT,
    SCOPE_TECH,
    STATE_CANDIDATE,
    STATE_CONFIRMED,
    STATE_DECAYED,
    STATE_SUPERSEDED,
    EpisodeRecord,
    MemoryStore,
)
from agent_core.memory.diff_observer import capture_region_snapshot, compute_canvas_delta
from agent_core.memory.reflector import (
    detect_repeated_workflow_skill,
    extract_deterministic_proposals,
    is_ephemeral_utterance,
    run_post_turn_reflection,
)
from agent_core.memory.schema import sanitize_memory_text
from agent_core.providers.base import BaseProvider, ProviderTurn, ProviderUsage
from agent_core.session_store import SessionStore
from agent_core.tools.registry import build_default_registry


PANEL_LIVE_INFO = {
    "has_view": True,
    "file": "C:/designs/panel_a.gds",
    "cell": "00_Panel",
    "dbu": 0.01,
    "top_cells": ["00_Panel"],
    "layers": [
        {"layer": 74, "datatype": 0, "name": "AL_PAD"},
        {"layer": 73, "datatype": 0, "name": "PV_OPEN"},
        {"layer": 11, "datatype": 0, "name": "M1"},
        {"layer": 12, "datatype": 0, "name": "M2"},
        {"layer": 13, "datatype": 0, "name": "VIA1"},
    ],
}

PHOTONICS_LIVE_INFO = {
    "has_view": True,
    "file": "C:/designs/pic_mzi.gds",
    "cell": "TOP_PIC",
    "dbu": 0.001,
    "top_cells": ["TOP_PIC"],
    "layers": [
        {"layer": 1, "datatype": 0, "name": "SI_CORE"},
        {"layer": 2, "datatype": 0, "name": "SI_SLAB"},
        {"layer": 10, "datatype": 0, "name": "TI_HEATER"},
    ],
}


def test_cross_pdk_zero_bleed_red_team(tmp_path: Path):
    """Red-team: Tech A confirmed rules MUST NEVER leak into Tech B retrieval."""
    ms = MemoryStore(tmp_path)
    tech_a = ms.register_tech_context(PANEL_LIVE_INFO)
    tech_b = ms.register_tech_context(PHOTONICS_LIVE_INFO)
    assert tech_a["tech_id"] != tech_b["tech_id"]

    # Add confirmed rules in Tech A, Project A, and Global
    e_tech_a, _ = ms.upsert_entry(
        kind=KIND_LEXICON,
        scope=SCOPE_TECH,
        scope_id=tech_a["tech_id"],
        title="铝垫开窗",
        content="面板工艺使用 74/0 铝层 + 73/0 开窗内缩 5µm",
        tags=["74/0", "73/0", "焊盘"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    e_proj_a, _ = ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_PROJECT,
        scope_id="proj_panel_a",
        title="面板测试区位置",
        content="本图测试结构放西侧 74/0 铝垫旁",
        tags=["74/0", "焊盘"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    e_global, _ = ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="子单元命名习惯",
        content="所有新建焊盘测试子单元统一加 SUB_ 前缀",
        tags=["焊盘", "子单元"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    # Query under Tech A + Project A -> sees Global + Tech A + Project A
    res_a = ms.retrieve_for_turn("帮我画一个 74/0 铝垫开窗焊盘测试子单元", tech_id=tech_a["tech_id"], project_id="proj_panel_a")
    ids_a = {e.id for e in res_a["entries"]}
    assert e_tech_a.id in ids_a
    assert e_global.id in ids_a
    assert e_proj_a.id in ids_a

    # Query under Tech B + Project B with the EXACT SAME prompt -> ZERO bleed from Tech A or Project A!
    res_b = ms.retrieve_for_turn("帮我画一个 74/0 铝垫开窗焊盘测试子单元", tech_id=tech_b["tech_id"], project_id="proj_pic_b")
    ids_b = {e.id for e in res_b["entries"]}
    assert e_tech_a.id not in ids_b
    assert e_proj_a.id not in ids_b
    assert e_global.id in ids_b

    # Direct SQL index assertion as well
    raw_hits = ms.index.search_ids("74/0 铝垫开窗", tech_id=tech_b["tech_id"], project_id="proj_pic_b")
    assert all(eid != e_tech_a.id and eid != e_proj_a.id for eid, _ in raw_hits)


def test_tech_fingerprint_jaccard_and_rename(tmp_path: Path):
    """Slight layer variation in the same PDK (Jaccard >= 0.75, same dbu) resolves to the SAME tech_id."""
    ms = MemoryStore(tmp_path)
    t1 = ms.register_tech_context(PANEL_LIVE_INFO)
    assert ms.rename_tech_label(t1["tech_id"], "6代面板产线")

    # Second GDS on same PDK adds one extra auxiliary layer (5/6 = 0.833 >= 0.75)
    variant = dict(PANEL_LIVE_INFO, file="C:/designs/panel_b.gds")
    variant["layers"] = list(PANEL_LIVE_INFO["layers"]) + [{"layer": 99, "datatype": 0, "name": "AUX"}]
    t2 = ms.register_tech_context(variant)
    assert t2["tech_id"] == t1["tech_id"]
    assert t2["label"] == "6代面板产线"


def test_gds_move_rename_fingerprint_migration(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    fp1 = ms.record_layout_fingerprint("proj_old_111", "C:/work/v1/chip.gds", PANEL_LIVE_INFO)
    assert fp1
    ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_PROJECT,
        scope_id="proj_old_111",
        title="东侧禁布区",
        content="x > 8000µm 为切割道禁布区",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    # Same GDS moved/renamed to new path -> different project_id, identical structural fingerprint
    fp2 = ms.record_layout_fingerprint("proj_new_222", "D:/archive/v2/chip_final.gds", PANEL_LIVE_INFO)
    assert fp2 == fp1
    found = ms.find_moved_project_by_fingerprint("proj_new_222", fp2)
    assert found is not None and found["project_id"] == "proj_old_111"

    moved = ms.migrate_project_entries("proj_old_111", "proj_new_222")
    assert moved == 1
    res = ms.retrieve_for_turn("切割道禁布区在哪", tech_id="", project_id="proj_new_222")
    assert any("8000" in e.content for e in res["entries"])


def test_fts5_lossless_rebuild_and_latency(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    for i in range(40):
        ms.upsert_entry(
            kind=KIND_LESSON,
            scope=SCOPE_GLOBAL,
            scope_id="global",
            title="规则_%d" % i,
            content="示例版图经验编号 %d，涉及层 %d/0 与焊盘间距" % (i, i + 1),
            tags=["%d/0" % (i + 1), "焊盘"],
            provenance="user_stated",
            initial_state=STATE_CONFIRMED,
        )
    ms.upsert_entry(
        kind=KIND_LEXICON,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="铝垫开窗",
        content="特指 74/0 与 73/0 组合开窗",
        tags=["74/0", "73/0"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    # Delete SQLite index completely and verify lossless rebuild from JSON files
    assert ms.index_path.exists()
    ms.index_path.unlink()
    rebuilt = ms.rebuild_index()
    assert rebuilt == 41

    t0 = time.perf_counter()
    res = ms.retrieve_for_turn("帮我查一下 74/0 铝垫开窗怎么画", tech_id="", project_id="")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert any(e.title == "铝垫开窗" for e in res["entries"])
    assert elapsed_ms < 250.0


def test_anti_pollution_ephemeral_supersede_decay_and_l0_kv_cache(tmp_path: Path):
    ms = MemoryStore(tmp_path)

    # 1. Ephemeral guard
    assert is_ephemeral_utterance("这次先临时画成 200um，下次改回来")
    assert is_ephemeral_utterance("仅此一次用 99/0")
    ep_temp = EpisodeRecord(turn_id="t1", project_id="p1", tech_id="tech_1", user_text="记住这次先临时把线宽改成 99um")
    props = extract_deterministic_proposals(episode=ep_temp, previous_episode=None, memory_store=ms)
    assert props == []

    # 2. Secret & raw polygon sanitization
    assert "[REDACTED]" in sanitize_memory_text("api key is sk-1234567890abcdef123456")
    assert sanitize_memory_text("data:image/png;base64,iVBORw0KGgo=") == ""
    assert sanitize_memory_text("raw points_dbu: [[0,0],[10,10]]") == ""

    # 3. Bi-temporal non-destructive superseding
    e1, _ = ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_TECH,
        scope_id="tech_1",
        title="默认焊盘层",
        content="使用 11/0",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    e2, _ = ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_TECH,
        scope_id="tech_1",
        title="默认焊盘层",
        content="已更新为 74/0",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    old_reloaded = ms.get_entry(e1.id)
    assert old_reloaded is not None
    assert old_reloaded.state == STATE_SUPERSEDED
    assert old_reloaded.superseded_by == e2.id
    assert old_reloaded.valid_until is not None
    res = ms.retrieve_for_turn("默认焊盘层是哪一层", tech_id="tech_1", project_id="p1")
    assert [e.id for e in res["entries"]] == [e2.id]

    # 4. ACE harmful auto-decay
    ms.record_usage_feedback([e2.id], helpful=False)
    ms.record_usage_feedback([e2.id], helpful=False)
    decayed = ms.get_entry(e2.id)
    assert decayed is not None and decayed.state == STATE_DECAYED
    res_after = ms.retrieve_for_turn("默认焊盘层", tech_id="tech_1", project_id="p1")
    assert res_after["entries"] == []

    # 5. L0 SYSTEM_PROMPT byte-identical KV-cache guarantee
    sstore = SessionStore("C:/tmp/a.gds", root=tmp_path)
    ce = ContextEngine(sstore)
    m_plain = ce.assemble("画一个焊盘")
    m_mem = ce.assemble("画一个焊盘", personalized_memory_block="<personalized_memory>\n- [全局·偏好] 命名：SUB_\n</personalized_memory>")
    h_base = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    assert hashlib.sha256(m_plain[0]["content"].encode("utf-8")).hexdigest() == h_base
    assert hashlib.sha256(m_mem[0]["content"].encode("utf-8")).hexdigest() == h_base
    assert "<personalized_memory>" in m_mem[-1]["content"]


def test_all_learning_signals_canvas_diff_and_skill_distiller(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    ms = MemoryStore(tmp_path)

    # A. Explicit lexicon + explicit rule
    ep_lex = EpisodeRecord(
        turn_id="t_lex",
        project_id="p1",
        tech_id="tech_panel",
        user_text="我说的铝垫开窗就是 74/0 铝层 + 73/0 开窗内缩 5um",
    )
    p_lex = extract_deterministic_proposals(episode=ep_lex, previous_episode=None, memory_store=ms)
    assert len(p_lex) == 1 and p_lex[0]["auto_confirmed"] is True
    assert p_lex[0]["entry"]["kind"] == KIND_LEXICON
    assert p_lex[0]["entry"]["state"] == STATE_CONFIRMED

    # B. ask_user candidate proposal
    ep_ask = EpisodeRecord(
        turn_id="t_ask",
        project_id="p1",
        tech_id="tech_panel",
        user_text="帮我画护环",
        ask_user_qa=[{"question": "护环金属层选择？", "answer": "优先使用 12/0 金属层，间距 4um", "cancelled": False}],
    )
    p_ask = extract_deterministic_proposals(episode=ep_ask, previous_episode=None, memory_store=ms)
    assert len(p_ask) == 1 and p_ask[0]["auto_confirmed"] is False
    assert p_ask[0]["entry"]["state"] == STATE_CANDIDATE

    # C. Undo + Retry contrast pair
    prev_undone = {"user_text": "往东放一排焊盘", "undone": True, "writes_count": 4}
    ep_retry = EpisodeRecord(
        turn_id="t_retry",
        project_id="p1",
        tech_id="tech_panel",
        user_text="改到西侧空地放一排焊盘",
        touched_layers=["74/0"],
        writes_count=4,
        verify_status="passed",
    )
    p_retry = extract_deterministic_proposals(episode=ep_retry, previous_episode=prev_undone, memory_store=ms)
    assert any(p["entry"]["provenance"] == "undo_retry" for p in p_retry)

    # D. Verified DRC repair loop
    ep_drc = EpisodeRecord(
        turn_id="t_drc",
        project_id="p1",
        tech_id="tech_panel",
        user_text="画并检查间距",
        primitives_used=["pad_array"],
        touched_layers=["74/0"],
        writes_count=8,
        drc_events=[
            {"tool": "drc_run", "passed": False, "summary": "74/0 间距违例 2 处 (<3um)"},
            {"tool": "drc_run", "passed": True, "summary": "0 违例"},
        ],
        verify_status="passed",
    )
    p_drc = extract_deterministic_proposals(episode=ep_drc, previous_episode=None, memory_store=ms)
    assert any(p["entry"]["provenance"] == "drc_repair" for p in p_drc)

    # E. CanvasDiffObserver (metadata-only, zero polygon vertices) + reflector proposal
    state_turn = {"phase": 0}

    def fake_klink(method, params, timeout=3.0):
        if method == "shape.query":
            if state_turn["phase"] == 0:
                return {"total": 4, "shapes": [{"layer": 74, "datatype": 0}] * 4}
            return {"total": 4, "shapes": [{"layer": 2, "datatype": 0}] * 4}
        if method == "instance.query":
            if state_turn["phase"] == 0:
                return {"instances": [{"child": "SUB_PAD", "origin_um": [100.0, 200.0]}]}
            return {"instances": [{"child": "SUB_PAD", "origin_um": [125.0, 200.0]}]}
        return {}

    snap_before = capture_region_snapshot(fake_klink, cell="TOP", bbox_um=[0, 0, 200, 200], dbu=0.001)
    assert "points_dbu" not in json.dumps(snap_before)
    state_turn["phase"] = 1
    snap_after = capture_region_snapshot(fake_klink, cell="TOP", bbox_um=[0, 0, 200, 200], dbu=0.001)
    delta = compute_canvas_delta(snap_before, snap_after)
    assert delta is not None
    assert delta["layer_swaps"] == [{"from_layer": "74/0", "to_layer": "2/0", "count": 4}]
    assert delta["moved_instances"] == [{"cell": "SUB_PAD", "dx_um": 25.0, "dy_um": 0.0}]

    ep_diff = EpisodeRecord(turn_id="t_diff", project_id="p1", tech_id="tech_panel", user_text="继续", canvas_delta=delta)
    p_diff = extract_deterministic_proposals(episode=ep_diff, previous_episode=None, memory_store=ms)
    assert any(p["entry"]["provenance"] == "canvas_diff" and "74/0 → 2/0" in p["entry"]["title"] for p in p_diff)

    # F. Declarative Workflow Skill Auto-Distiller (>= 2 repeated successful composite runs)
    ep_wf1 = EpisodeRecord(
        turn_id="wf1",
        project_id="p1",
        tech_id="tech_panel",
        user_text="画 4 焊盘加护环",
        primitives_used=["pad_array", "guard_ring"],
        touched_layers=["74/0", "11/0"],
        writes_count=12,
        verify_status="passed",
        workflow_signature="pad_array+guard_ring",
    )
    ep_wf2 = EpisodeRecord(
        turn_id="wf2",
        project_id="p1",
        tech_id="tech_panel",
        user_text="再画一套 4 焊盘加护环",
        primitives_used=["pad_array", "guard_ring"],
        touched_layers=["74/0", "11/0"],
        writes_count=12,
        verify_status="passed",
        workflow_signature="pad_array+guard_ring",
    )
    recent = [ep_wf1.to_dict(), ep_wf2.to_dict()]
    sk = detect_repeated_workflow_skill(episode=ep_wf2, recent_episodes=recent, memory_store=ms)
    assert sk is not None
    assert sk.scope == SCOPE_TECH and sk.scope_id == "tech_panel"
    saved = ms.save_skill_markdown(
        scope=sk.scope, scope_id=sk.scope_id, slug=sk.slug, title=sk.title, markdown_body=sk.markdown_body
    )
    assert saved.is_file()

    # Verify progressive-disclosure skill discovery in knowledge/skills.py picks it up!
    avail = list_available_skills("", tech_id="tech_panel")
    assert any(item["id"] == "tech:" + sk.slug for item in avail)
    loaded = load_skill("tech:" + sk.slug, "", tech_id="tech_panel")
    assert loaded is not None and "pad_array" in loaded["content"]


def test_secure_mode_reflector_zero_egress(tmp_path: Path):
    """Red-team: In secure mode, background reflector MUST NEVER instantiate or call an LLM provider."""
    ms = MemoryStore(tmp_path)
    called = {"count": 0}

    def forbidden_provider():
        called["count"] += 1
        raise AssertionError("Provider MUST NOT be called in secure mode!")

    ep = EpisodeRecord(
        turn_id="t_sec",
        project_id="p1",
        tech_id="tech_1",
        user_text="调整一下位置",
        rejected_tools=[{"tool": "draw_shapes", "title": "画图形"}],
    )
    res = run_post_turn_reflection(
        episode=ep,
        previous_episode=None,
        recent_episodes=[ep.to_dict()],
        memory_store=ms,
        access_mode="secure",
        provider_factory=forbidden_provider,
    )
    assert called["count"] == 0
    assert isinstance(res, dict)


def test_storage_governance_key_free_export_import_and_purge(tmp_path: Path):
    src_home = tmp_path / "src_home"
    dst_home = tmp_path / "dst_home"
    ms = MemoryStore(src_home)

    # Plant secret config.json + paste image + project history + global/tech memories
    (src_home / "config.json").write_text(json.dumps({"api_key": "sk-SUPERSECRETKEY1234567890"}), encoding="utf-8")
    (src_home / "paste").mkdir(parents=True, exist_ok=True)
    (src_home / "paste" / "clip1.png").write_bytes(b"PNGDATA" * 20)
    (src_home / "projects" / "secret_chip").mkdir(parents=True, exist_ok=True)
    (src_home / "projects" / "secret_chip" / "session.jsonl").write_text('{"role":"user","content":"secret"}\n', encoding="utf-8")

    ms.upsert_entry(
        kind=KIND_LEXICON,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="我的开窗简称",
        content="73/0 内缩 5µm",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    ms.save_skill_markdown(scope=SCOPE_GLOBAL, scope_id="global", slug="my_flow", title="我的模板", markdown_body="步骤1")

    stats = ms.storage_stats()
    assert stats["buckets"]["paste"]["files"] == 1
    assert stats["buckets"]["config"]["files"] == 1

    # Key-free export
    bundle = tmp_path / "backup.zip"
    exp = ms.export_memory_bundle(bundle)
    assert exp["ok"] is True and exp["files"] >= 2
    with zipfile.ZipFile(bundle, "r") as zf:
        names = zf.namelist()
        assert not any("config.json" in n.lower() for n in names)
        for n in names:
            assert b"SUPERSECRETKEY" not in zf.read(n)

    # Import into fresh machine home
    ms_dst = MemoryStore(dst_home)
    imp = ms_dst.import_memory_bundle(bundle)
    assert imp["ok"] is True and imp["imported_files"] >= 2
    hits = ms_dst.retrieve_for_turn("我的开窗简称是什么", tech_id="", project_id="")
    assert any(e.title == "我的开窗简称" for e in hits["entries"])

    # Paste cleanup keeps everything else
    cp = ms.clear_paste_cache()
    assert cp["removed_files"] == 1
    assert (src_home / "config.json").is_file()

    # Confidentiality purge clears projects & paste while keeping config.json and global memory
    (src_home / "paste" / "clip2.png").write_bytes(b"PNG2")
    pg = ms.purge_sensitive_history(include_projects=True, include_paste=True, include_tech=False)
    assert pg["ok"] is True and pg["removed_dirs"] >= 1 and pg["paste_removed"] == 1
    assert not (src_home / "projects" / "secret_chip").exists()
    assert (src_home / "config.json").is_file()
    assert len(ms.list_entries(scope=SCOPE_GLOBAL)) == 1


class _StubProvider(BaseProvider):
    def __init__(self) -> None:
        self.seen_messages: list[dict] = []

    def stream_turn(self, messages, *, tools=None, effort="none", on_chunk=None, cancel_event=None):
        self.seen_messages = list(messages)
        if on_chunk:
            on_chunk("text", "已按你的个人习惯处理。")
        return ProviderTurn(content="已按你的个人习惯处理。", usage=ProviderUsage(10, 5, 15))


def test_harness_emits_memory_used_and_updates_utility(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_SKIP_KLINK", "1")
    ms = MemoryStore(tmp_path)
    entry, _ = ms.upsert_entry(
        kind=KIND_PREF,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="焊盘前缀",
        content="焊盘子单元一律以 SUB_PAD_ 开头",
        tags=["焊盘"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    store = SessionStore("C:/demo/test.gds", root=tmp_path)
    provider = _StubProvider()
    updates: list[dict] = []

    harness = AgentHarness(
        provider=provider,
        registry=build_default_registry(),
        store=store,
        klink_call=lambda m, p=None, t=10.0: {},
        emit_update=lambda u: updates.append(u),
        request_permission=lambda _p: "allow-once",
        memory_store=ms,
    )
    out = harness.run_turn("帮我规划一个焊盘子单元", access_mode="local")
    assert out["stopReason"] == "end_turn"
    assert any(u.get("sessionUpdate") == "memory_used" for u in updates)
    assert "<personalized_memory>" in provider.seen_messages[-1]["content"]
    assert "SUB_PAD_" in provider.seen_messages[-1]["content"]
    # Positive ACE utility feedback incremented
    reloaded = ms.get_entry(entry.id)
    assert reloaded is not None and reloaded.helpful_count == 1
    assert len(ms.load_recent_episodes(store.project_id)) == 1


def test_acp_stdio_memory_rpc_e2e(tmp_path: Path):
    env = dict(os.environ)
    env["AGENT_CHANNEL_HOME"] = str(tmp_path)
    env["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.Popen(
        [sys.executable, str(PLUGIN_PY / "agent_core" / "acp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        def rpc(req_id: int, method: str, params: dict) -> dict:
            assert proc.stdin and proc.stdout
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                assert line, "ACP server closed unexpectedly"
                msg = json.loads(line)
                if msg.get("id") == req_id:
                    return msg

        init = rpc(1, "initialize", {"protocolVersion": 1})
        assert init["result"]["agentInfo"]["version"] == "0.5.10"
        assert init["result"]["agentCapabilities"]["memory"] is True

        up = rpc(
            2,
            "memory/upsert",
            {"kind": "lexicon", "scope": "global", "title": "测试铝垫", "content": "74/0 铝层"},
        )
        assert up["result"]["ok"] is True
        eid = up["result"]["entry"]["id"]

        ls = rpc(3, "memory/list", {})
        assert ls["result"]["ok"] is True
        assert any(e["id"] == eid for e in ls["result"]["entries"])
        assert "storage" in ls["result"]

        st = rpc(4, "memory/set_state", {"id": eid, "state": "discarded"})
        assert st["result"]["ok"] is True

        dl = rpc(5, "memory/delete", {"id": eid})
        assert dl["result"]["ok"] is True
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def test_v4_ui_qss_never_uses_unscoped_qframe():
    """Guardrail: unscoped `QFrame {` leaks borders onto QLabels; unscoped `QWidget {` overrides child buttons."""
    for rel in (
        "plugin/python/agent_channel/ui/theme.py",
        "plugin/python/agent_channel/ui/timeline.py",
        "plugin/python/agent_channel/ui/memory_drawer.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"(?<![#\w])QFrame\s*\{", text), f"Unscoped QFrame selector found in {rel}"
        assert not re.search(r"(?<![#\w])QWidget\s*\{", text), f"Unscoped QWidget selector found in {rel}"
