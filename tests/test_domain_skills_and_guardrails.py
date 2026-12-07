"""Tests for pluggable vertical domain skills, project tech profiles, and action-aware guardrails."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.context_engine import ContextEngine
from agent_core.events import RISK_DESTRUCTIVE, RISK_MUTATE, RISK_PERSIST, RISK_READ, RISK_VIEW
from agent_core.harness import AgentHarness
from agent_core.knowledge.skills import list_available_skills, load_skill
from agent_core.providers.base import BaseProvider, ProviderTurn
from agent_core.session_store import SessionStore
from agent_core.tools.registry import build_default_registry


def test_builtin_and_project_custom_domain_skills(tmp_path):
    # Create a fake GDS project root with a real project tech profile and custom skill
    proj = tmp_path / "pic_project"
    proj.mkdir()
    (proj / "README.md").write_text("# PIC Project\n", encoding="utf-8")
    (proj / "klayout_tech.json").write_text(
        json.dumps({"process": "SOI-220nm", "layers": {"WG_CORE": "1/0", "HEATER": "10/0"}}),
        encoding="utf-8",
    )
    skill_dir = proj / ".klayout-agent" / "skills"
    skill_dir.mkdir(parents=True)
    (skill_dir / "euler_bend.md").write_text("Euler bend min radius = 5 um.", encoding="utf-8")
    gds = proj / "chip.gds"
    gds.write_bytes(b"")

    avail = list_available_skills(str(gds))
    ids = [s["id"] for s in avail]
    assert "ic_analog_teg" in ids
    assert "silicon_photonics" in ids
    assert "mems_nanodevice" in ids
    assert "project:klayout_tech" in ids
    assert "project:euler_bend" in ids

    pic = load_skill("silicon_photonics", str(gds))
    assert pic is not None and "127 µm" in pic["content"]

    tech = load_skill("project:klayout_tech", str(gds))
    assert tech is not None and "SOI-220nm" in tech["content"]

    custom = load_skill("project:euler_bend", str(gds))
    assert custom is not None and "Euler bend" in custom["content"]

    # ContextEngine surfaces project custom skills in <workspace_context> without changing L0 system prompt
    store = SessionStore(str(gds), root=tmp_path / "store")
    msgs = ContextEngine(store).assemble("设计光栅耦合器")
    assert "project:klayout_tech" in msgs[-1]["content"]
    assert "project:euler_bend" in msgs[-1]["content"]


def test_action_aware_risk_tiers_and_allow_turn_never_bypasses_destructive_or_save(tmp_path):
    reg = build_default_registry()
    assert reg.get("cell_manage").effective_risk({"action": "create"}) == RISK_MUTATE
    assert reg.get("cell_manage").effective_risk({"action": "delete"}) == RISK_DESTRUCTIVE
    assert reg.get("place_pcell").effective_risk({"action": "list"}) == RISK_READ
    assert reg.get("place_pcell").effective_risk({"action": "insert"}) == RISK_MUTATE
    assert reg.get("edit_modify").effective_risk({"action": "transform_shapes"}) == RISK_MUTATE
    assert reg.get("edit_modify").effective_risk({"action": "delete_shapes"}) == RISK_DESTRUCTIVE
    assert reg.get("edit_modify").effective_risk({"action": "delete_shapes", "dry_run": True}) == RISK_MUTATE
    assert reg.get("port_anchor_mark").effective_risk({"action": "list_rulers"}) == RISK_READ
    assert reg.get("port_anchor_mark").effective_risk({"action": "add_ruler"}) == RISK_VIEW
    assert reg.get("port_anchor_mark").effective_risk({"action": "mark_port"}) == RISK_MUTATE
    assert reg.get("save_layout").effective_risk({}) == RISK_PERSIST

    # Verify in harness: even after user grants `allow-turn` on draw_shapes,
    # a subsequent destructive delete or save_layout STILL triggers an explicit approval card!
    class _TwoStepProvider(BaseProvider):
        def __init__(self):
            self.step = 0

        def stream_turn(self, messages, **kwargs):
            self.step += 1
            if self.step == 1:
                return ProviderTurn(
                    tool_calls=[
                        {"id": "t1", "type": "function", "function": {"name": "draw_shapes", "arguments": '{"layer":"1/0","bbox_um":[0,0,10,10]}'}},
                        {"id": "t2", "type": "function", "function": {"name": "draw_shapes", "arguments": '{"layer":"1/0","bbox_um":[20,0,30,10]}'}},
                        {"id": "t3", "type": "function", "function": {"name": "cell_manage", "arguments": '{"action":"delete","cell":"OLD"}'}},
                        {"id": "t4", "type": "function", "function": {"name": "save_layout", "arguments": '{}'}},
                    ],
                    finish_reason="tool_calls",
                )
            return ProviderTurn(content="完成。", finish_reason="stop")

    perm_calls = []

    def fake_perm(payload):
        tc = payload["toolCall"]
        perm_calls.append((tc["name"], tc["risk"], [o["optionId"] for o in payload["options"]]))
        if tc["name"] == "draw_shapes":
            return "allow-turn"
        return "reject-once"

    harness = AgentHarness(
        provider=_TwoStepProvider(),
        registry=reg,
        store=SessionStore("D:/work/guard.gds", root=tmp_path),
        klink_call=lambda m, p=None, t=20: {"has_view": True, "cell": "TOP", "dbu": 0.001, "file": "D:/work/guard.gds"}
        if m == "layout.info"
        else {"ok": True},
        emit_update=lambda _e: None,
        request_permission=fake_perm,
    )
    out = harness.run_turn("画两个方块，然后删 OLD 单元并保存", access_mode="approve")

    # t1 asked (got allow-turn) -> t2 skipped prompt automatically -> t3(delete) MUST ask -> t4(save) MUST ask!
    assert [c[0] for c in perm_calls] == ["draw_shapes", "cell_manage", "save_layout"]
    assert perm_calls[0][1] == RISK_MUTATE and "allow-turn" in perm_calls[0][2]
    assert perm_calls[1][1] == RISK_DESTRUCTIVE and "allow-turn" not in perm_calls[1][2]
    assert perm_calls[2][1] == RISK_PERSIST and "allow-turn" not in perm_calls[2][2]
    assert out["checkpoint"]["saved"] is False
