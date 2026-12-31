"""Comprehensive regression test suite for v0.5.2 Red-Team Remediation.

Covers ALL 12 red-team problem groups documented in `docs/red-team-review-v0.5.1.md`:
  P0-A: Undo stack binding (stale card, manual edit, doc mismatch), exact KLink before/after receipt, UI zero-undone guard
  P0-B: Order-independent per-category verification state, save target lock, backup failure abort, strict layer alias rejection
  P0-C: Fail-closed DRC (missing evidence / truncated XML), repair rollback timeout -> unknown state, tapeout_audit honesty
  P1-A: Cross-turn DRC cache persistence & revision refresh, layout_verify XOR & _aabb_gap, parametric translated/array bbox & guard_ring vias
  P1-B: Direct-coordinate fanout_bundle exact geometry (STRAIGHT / SWAPPED / KEEPOUT / LENGTH), net_trace 1nm/20nm open & truncation honesty
  P2  : Unsaved doc isolation, Chinese tech IDs, rule superseding, append-only >200 episodes, locked purge failure,
        consecutive-verified skill distillation, secure-mode main LLM local-only gate, and _find_docks ownership isolation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = REPO_ROOT / "plugin" / "python"
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

from agent_core.acp_server import AcpAgentServer
from agent_core.harness import AgentHarness, is_local_provider
from agent_core.memory.reflector import detect_repeated_workflow_skill, run_post_turn_reflection
from agent_core.memory.schema import EpisodeRecord, SCOPE_TECH, STATE_CONFIRMED, STATE_SUPERSEDED
from agent_core.memory.store import MemoryStore
from agent_core.memory.tech_fingerprint import resolve_tech_identity
from agent_core.providers.base import BaseProvider, ProviderTurn, ProviderUsage
from agent_core.providers.ollama import OllamaProvider
from agent_core.providers.openai_compat import OpenAICompatProvider
from agent_core.session_store import SessionStore
from agent_core.tools.registry import ToolContext, build_default_registry, resolve_layer_spec
from agent_core.tools.route import compute_length_matched_manhattan_bundle
from agent_core.tools.verify import _aabb_gap, execute_verified_edit_steps


class _ScriptedProvider(BaseProvider):
    """Deterministic multi-round provider for harness tests."""

    def __init__(self, turns: list[ProviderTurn], *, base_url: str = "") -> None:
        self.name = "scripted"
        self.model = "scripted-model"
        if base_url:
            self.base_url = base_url
        self._turns = list(turns)
        self.calls = 0

    def stream_turn(self, messages, *, tools=None, effort="none", on_chunk=None, cancel_event=None, max_tokens=None):
        self.calls += 1
        if not self._turns:
            return ProviderTurn(content="完成", finish_reason="stop", usage=ProviderUsage(10, 5, 15))
        t = self._turns.pop(0)
        if t.content and on_chunk:
            on_chunk("text", t.content)
        return t


def _tc(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


# ---------------------------------------------------------------------------
# P0-A: Undo stack binding, exact KLink before/after receipt & UI zero-undone
# ---------------------------------------------------------------------------


def test_p0_undo_stack_blocks_stale_turn_manual_edit_and_doc_mismatch(tmp_path, monkeypatch):
    gds_a = tmp_path / "ChipA.gds"
    gds_b = tmp_path / "ChipB.gds"
    gds_a.write_bytes(b"A")
    gds_b.write_bytes(b"B")

    # Simulated real KLayout Manager stack with KLink 0.7.0 before/after schema
    active_file = {"path": str(gds_a)}
    undo_stack: list[str] = ["TurnA_box", "TurnB_box"]
    redo_stack: list[str] = []

    def _status_snap() -> dict[str, Any]:
        return {
            "has_undo": bool(undo_stack),
            "has_redo": bool(redo_stack),
            "undo_label": undo_stack[-1] if undo_stack else "",
            "redo_label": redo_stack[-1] if redo_stack else "",
        }

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "file": active_file["path"], "cell": "TOP", "dbu": 0.001}
        if method == "edit.status":
            return _status_snap()
        if method == "edit.undo":
            before = _status_snap()
            if undo_stack:
                redo_stack.append(undo_stack.pop())
            after = _status_snap()
            return {"action": "undo", "before": before, "after": after}
        return {}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    monkeypatch.setattr(acp_mod, "call_klink", fake_klink)

    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds_a))
    replies: list[dict[str, Any]] = []
    srv._send_result = lambda req_id, result: replies.append({"id": req_id, "result": result})  # type: ignore[method-assign]

    srv._turn_undo_stack[srv.store.project_id] = [
        {"turn_id": "turn_A", "layout_path": str(gds_a), "undo_steps": 1, "undo_top_label": "TurnA_box", "reverted": False},
        {"turn_id": "turn_B", "layout_path": str(gds_a), "undo_steps": 1, "undo_top_label": "TurnB_box", "reverted": False},
    ]

    # 1. Clicking stale Turn A while Turn B is still above it MUST be blocked
    srv._handle_revert_turn(1, {"turnId": "turn_A", "steps": 1, "layoutPath": str(gds_a), "expectedUndoLabel": "TurnA_box"})
    r1 = replies[-1]["result"]
    assert r1["ok"] is False
    assert r1["status"] == "blocked_not_latest"
    assert r1["undone"] == 0
    assert undo_stack == ["TurnA_box", "TurnB_box"]  # Nothing popped!

    # 2. Manual edit pushed on top of Turn B -> reverting Turn B MUST be blocked
    undo_stack.append("Manual_User_Polygon")
    srv._handle_revert_turn(2, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds_a), "expectedUndoLabel": "TurnB_box"})
    r2 = replies[-1]["result"]
    assert r2["ok"] is False
    assert r2["status"] == "blocked_manual_edit"
    assert r2["undone"] == 0
    assert undo_stack[-1] == "Manual_User_Polygon"  # Manual edit preserved!

    # Pop manual edit manually so Turn B is back on top
    undo_stack.pop()

    # 3. Active layout switched to ChipB.gds -> reverting Turn B (bound to ChipA.gds) MUST be blocked
    active_file["path"] = str(gds_b)
    srv._handle_revert_turn(3, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds_a), "expectedUndoLabel": "TurnB_box"})
    r3 = replies[-1]["result"]
    assert r3["ok"] is False
    assert r3["status"] == "blocked_layout_mismatch"
    assert r3["undone"] == 0
    assert undo_stack == ["TurnA_box", "TurnB_box"]

    # 4. Switch back to ChipA.gds -> reverting Turn B succeeds, THEN reverting Turn A succeeds!
    active_file["path"] = str(gds_a)
    srv._handle_revert_turn(4, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds_a), "expectedUndoLabel": "TurnB_box"})
    r4 = replies[-1]["result"]
    assert r4["ok"] is True and r4["undone"] == 1
    assert undo_stack == ["TurnA_box"]

    srv._handle_revert_turn(5, {"turnId": "turn_A", "steps": 1, "layoutPath": str(gds_a), "expectedUndoLabel": "TurnA_box"})
    r5 = replies[-1]["result"]
    assert r5["ok"] is True and r5["undone"] == 1
    assert undo_stack == []


def test_p0_undo_redo_tool_receipt_distinguishes_zero_partial_full_and_timeout():
    # Case 0 available steps
    def klink_empty(method: str, params=None, timeout: float = 10.0):
        return {
            "action": "undo",
            "before": {"has_undo": False, "has_redo": False, "undo_label": "", "redo_label": ""},
            "after": {"has_undo": False, "has_redo": False, "undo_label": "", "redo_label": ""},
        }

    r0 = execute_verified_edit_steps(klink_empty, "undo", 2)
    assert r0["ok"] is False and r0["status"] == "noop" and r0["done"] == 0

    # Case 1 of 2 available steps (stack has only 1 entry)
    stack = ["op1"]

    def klink_one(method: str, params=None, timeout: float = 10.0):
        before = {"has_undo": bool(stack), "has_redo": False, "undo_label": stack[-1] if stack else "", "redo_label": ""}
        if stack:
            stack.pop()
        after = {"has_undo": bool(stack), "has_redo": True, "undo_label": stack[-1] if stack else "", "redo_label": "op1"}
        return {"action": "undo", "before": before, "after": after}

    r1 = execute_verified_edit_steps(klink_one, "undo", 2)
    assert r1["ok"] is False and r1["status"] == "partial" and r1["done"] == 1

    # Case 2 of 2 available steps
    stack2 = ["op1", "op2"]

    def klink_two(method: str, params=None, timeout: float = 10.0):
        before = {"has_undo": bool(stack2), "has_redo": False, "undo_label": stack2[-1] if stack2 else "", "redo_label": ""}
        popped = stack2.pop() if stack2 else ""
        after = {"has_undo": bool(stack2), "has_redo": True, "undo_label": stack2[-1] if stack2 else "", "redo_label": popped}
        return {"action": "undo", "before": before, "after": after}

    r2 = execute_verified_edit_steps(klink_two, "undo", 2)
    assert r2["ok"] is True and r2["status"] == "completed" and r2["done"] == 2

    # Case timeout
    def klink_timeout(method: str, params=None, timeout: float = 10.0):
        raise TimeoutError("klink timed out")

    rt = execute_verified_edit_steps(klink_timeout, "undo", 2)
    assert rt["ok"] is False and rt["status"] == "timeout" and rt["done"] == 0

    # Also verify history_undo_redo tool surfaces truthful partial status
    reg = build_default_registry()
    tool = reg.get("history_undo_redo")
    assert tool is not None
    ctx = ToolContext(klink_call=klink_empty, active_cell="TOP")
    tr = tool.handler({"action": "undo", "steps": 2}, ctx)
    assert tr.ok is False
    data = json.loads(tr.model_text)
    assert data["done"] == 0 and data["status"] == "noop"


def test_p0_dock_revert_never_substitutes_zero_undone_with_requested_steps():
    dock_src = (PY_DIR / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    # Ensure the old `res.get("undone") or steps` bug is permanently gone!
    assert 'res.get("undone") or steps' not in dock_src
    assert 'res.get("undone", 0)' in dock_src
    assert "stale_reason" in dock_src


# ---------------------------------------------------------------------------
# P0-B: Per-category verification state, save lock, backup abort, layer alias
# ---------------------------------------------------------------------------


def test_p0_verify_status_order_independence_drc_failure_survives_layout_verify(tmp_path):
    gds = tmp_path / "order_test.gds"
    gds.write_bytes(b"")
    drc_clean = {"flag": False}

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method in ("layer.ensure", "shape.insert_many"):
            return {"ok": True}
        if method == "edit.status":
            return {"has_undo": True, "has_redo": False, "undo_label": "draw_shapes", "redo_label": ""}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 10000, 10000]}], "truncated": False}
        if method == "drc.run":
            if drc_clean["flag"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            return {
                "ok": True,
                "rdb_summary": {
                    "total_items": 1,
                    "categories": [{"name": "M1.S.1", "count": 1}],
                },
            }
        return {}

    reg = build_default_registry()

    # Order 1: draw -> layout_verify(pass) -> drc_run(1 viol)
    prov1 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "1/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "layout_verify", {"cell": "TOP", "layer": "1/0", "checks": ["grid_alignment"], "grid_um": 0.001})]),
            ProviderTurn(tool_calls=[_tc("c3", "drc_run", {"code": "input(1,0).space(2.um).output('M1.S.1')"})]),
            ProviderTurn(content="顺序1完成"),
        ]
    )
    h1 = AgentHarness(provider=prov1, registry=reg, store=SessionStore(str(gds), root=tmp_path / "s1"), klink_call=fake_klink, emit_update=lambda _u: None, request_permission=lambda _p: "allow-once")
    out1 = h1.run_turn("绘制并检查", access_mode="local")
    assert out1["checkpoint"]["verify_status"] == "failed"

    # Order 2: draw -> drc_run(1 viol) -> layout_verify(pass)  — MUST STILL BE FAILED!
    prov2 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "1/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "drc_run", {"code": "input(1,0).space(2.um).output('M1.S.1')"})]),
            ProviderTurn(tool_calls=[_tc("c3", "layout_verify", {"cell": "TOP", "layer": "1/0", "checks": ["grid_alignment"], "grid_um": 0.001})]),
            ProviderTurn(content="顺序2完成"),
        ]
    )
    h2 = AgentHarness(provider=prov2, registry=reg, store=SessionStore(str(gds), root=tmp_path / "s2"), klink_call=fake_klink, emit_update=lambda _u: None, request_permission=lambda _p: "allow-once")
    out2 = h2.run_turn("绘制并检查", access_mode="local")
    assert out2["checkpoint"]["verify_status"] == "failed"
    assert out2["checkpoint"]["verify_by_category"]["drc"]["status"] == "failed"
    assert out2["checkpoint"]["verify_by_category"]["geometry"]["status"] == "passed"

    # Order 3: only fixing + re-running DRC cleanly (0 viols) closes the DRC failure!
    drc_clean["flag"] = True
    prov3 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "1/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "drc_run", {"code": "input(1,0).space(2.um).output('M1.S.1')"})]),
            ProviderTurn(content="修完复检通过"),
        ]
    )
    h3 = AgentHarness(provider=prov3, registry=reg, store=SessionStore(str(gds), root=tmp_path / "s3"), klink_call=fake_klink, emit_update=lambda _u: None, request_permission=lambda _p: "allow-once")
    out3 = h3.run_turn("修完复检", access_mode="local")
    assert out3["checkpoint"]["verify_status"] == "passed"


def test_p0_save_layout_aborts_on_document_switch_during_approval_and_on_backup_failure(tmp_path, monkeypatch):
    gds_a = tmp_path / "A.gds"
    gds_b = tmp_path / "B.gds"
    gds_a.write_bytes(b"ORIG_A")
    gds_b.write_bytes(b"ORIG_B")

    active = {"file": str(gds_a)}
    save_calls: list[dict[str, Any]] = []

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        if method == "layout.info":
            return {"has_view": True, "file": active["file"], "cell": "TOP", "dbu": 0.001}
        if method == "layout.save":
            save_calls.append(dict(params or {}))
            return {"ok": True}
        return {}

    def approve_while_switching(payload: dict[str, Any]) -> str:
        # Simulate user switching active KLayout tab from A.gds to B.gds BEFORE clicking Approve!
        active["file"] = str(gds_b)
        return "allow-once"

    prov = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("s1", "save_layout", {"path": ""})]),
            ProviderTurn(content="已处理"),
        ]
    )
    h = AgentHarness(
        provider=prov,
        registry=build_default_registry(),
        store=SessionStore(str(gds_a), root=tmp_path / "mem"),
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=approve_while_switching,
    )
    h.run_turn("保存当前文件", access_mode="approve")
    assert save_calls == [], "Must NOT call layout.save when active file switched during approval!"

    # Backup failure MUST abort BOTH regular overwrite save AND clean_export!
    reg = build_default_registry()
    save_tool = reg.get("save_layout")
    assert save_tool is not None
    active["file"] = str(gds_a)

    def broken_copy2(*_a, **_kw):
        raise PermissionError("disk full or read-only backup dir")

    monkeypatch.setattr(shutil, "copy2", broken_copy2)
    ctx = ToolContext(klink_call=fake_klink, layout_path=str(gds_a), active_cell="TOP")

    r_reg = save_tool.handler({"path": str(gds_a)}, ctx)
    assert r_reg.ok is False and "备份失败" in r_reg.ui_summary
    assert save_calls == []

    r_clean = save_tool.handler({"path": str(gds_a), "clean_export": True}, ctx)
    assert r_clean.ok is False and "备份失败" in r_clean.ui_summary
    assert save_calls == []


def test_p0_unknown_layer_alias_rejected_without_writing_default_1_0():
    writes: list[str] = []

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": [{"layer": 11, "datatype": 0, "name": "M1"}]}
        if method not in ("layout.info", "layer.list", "cell.list", "shape.query"):
            writes.append(method)
        return {}

    ctx = ToolContext(
        klink_call=fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={"layers": {"11/0": {"name": "M1"}}},
    )
    # Valid alias works
    assert resolve_layer_spec("M1", ctx=ctx) == (11, 0)
    # Typo MUST raise ValueError instead of falling back to (1, 0)
    with pytest.raises(ValueError):
        resolve_layer_spec("M1_typo", ctx=ctx)

    reg = build_default_registry()
    for tname, args in [
        ("draw_shapes", {"cell": "TOP", "layer": "M1_typo", "bbox_um": [0, 0, 10, 10]}),
        ("draw_parametric", {"primitive": "pad_array", "cell": "TOP", "params": {"layer": "M1_typo"}}),
        ("fill_region", {"cell": "TOP", "fill_layer": "M1_typo", "bbox_um": [0, 0, 50, 50]}),
        ("route_auto", {"strategy": "fanout_bundle", "cell": "TOP", "route_layer": "M1_typo", "pairs": [{"net": "N1", "start_um": [0, 0], "end_um": [0, 10]}]}),
        ("geometry_boolean", {"cell": "TOP", "op": "or", "layer_a": "M1_typo", "layer_b": "11/0", "out_layer": "12/0"}),
    ]:
        tool = reg.get(tname)
        assert tool is not None
        res = tool.handler(args, ctx)
        assert res.ok is False, f"{tname} should reject M1_typo, got {res}"
    assert writes == [], f"Unexpected write RPCs for invalid layer alias: {writes}"


# ---------------------------------------------------------------------------
# P0-C: Fail-closed DRC, repair rollback timeout, & tapeout_audit honesty
# ---------------------------------------------------------------------------


def test_p0_drc_run_fails_closed_on_missing_evidence_and_truncated_xml(tmp_path):
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    # 1. Host returns {} with neither .lyrdb file nor rdb_summary
    ctx_empty = ToolContext(
        klink_call=lambda m, p=None, t=10.0: {"has_view": True, "cell": "TOP", "dbu": 0.001} if m == "layout.info" else {},
        active_cell="TOP",
    )
    r_empty = drc_tool.handler({"code": "input(1,0).width(2.um).output('W1')"}, ctx_empty)
    assert r_empty.ok is False
    assert r_empty.verify_status == "failed"

    # 2. Host writes truncated / corrupted XML .lyrdb
    bad_xml = tmp_path / "broken.lyrdb"
    bad_xml.write_text("<?xml version='1.0'?><report-database><items><item><category>M1", encoding="utf-8")

    def klink_bad_xml(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "drc.run":
            out_p = Path((params or {}).get("output_rdb") or bad_xml)
            out_p.write_text(bad_xml.read_text(encoding="utf-8"), encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        return {}

    ctx_xml = ToolContext(klink_call=klink_bad_xml, active_cell="TOP")
    r_xml = drc_tool.handler({"code": "input(1,0).width(2.um).output('W1')", "output_rdb": str(bad_xml)}, ctx_xml)
    assert r_xml.ok is False
    assert r_xml.verify_status == "failed"


def test_p0_drc_apply_fix_rollback_timeout_reports_unknown_canvas_state():
    reg = build_default_registry()
    fix_tool = reg.get("drc_apply_fix")
    assert fix_tool is not None

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 1000, 10000]}], "truncated": False}
        if method in ("shape.delete_in_box", "shape.insert_many", "layer.ensure"):
            return {"ok": True}
        if method == "drc.run":
            # Recheck degrades (more violations than before -> triggers rollback!)
            return {"ok": True, "rdb_summary": {"total_items": 5, "categories": [{"name": "W1", "count": 5}]}}
        if method == "edit.undo":
            raise TimeoutError("undo timed out")
        return {}

    ctx = ToolContext(klink_call=fake_klink, active_cell="TOP", dbu=0.001)
    ctx.last_drc_code = "input(1,0).width(2.um).output('W1')"
    ctx.last_drc_report = {
        "total_items": 1,
        "categories": [{"name": "W1", "count": 1}],
        "clusters": [
            {
                "cluster_id": "C01",
                "category": "W1",
                "count": 1,
                "bbox_um": [0.0, 0.0, 1.0, 10.0],
                "layer_guess": "1/0",
            }
        ],
    }

    res = fix_tool.handler(
        {
            "cluster_id": "C01",
            "strategy": "expand_width",
            "layer": "1/0",
            "delta_um": 0.5,
            "target_bbox_um": [0.0, 0.0, 1.0, 10.0],
        },
        ctx,
    )
    assert res.ok is False
    data = json.loads(res.model_text)
    assert data["rolled_back"] is False
    assert data["canvas_state"] == "unknown"
    assert ctx.last_drc_report is None  # Stale cache cleared!


def test_p0_tapeout_audit_honest_on_timeout_cell_truncation_and_shape_sampling():
    reg = build_default_registry()
    audit_tool = reg.get("tapeout_audit")
    assert audit_tool is not None

    # 1. RPC timeout on layer.list / cell.list -> NEVER reports "passed"
    def klink_timeout(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        raise TimeoutError("rpc timeout")

    r_to = audit_tool.handler({"cell": "TOP"}, ToolContext(klink_call=klink_timeout, active_cell="TOP"))
    assert r_to.verify_status == "incomplete"
    d_to = json.loads(r_to.model_text)
    assert d_to["status"] == "incomplete"

    # 2. cell.list reports total=2001 while returning 2000 cells -> incomplete / sampled!
    def klink_trunc_cells(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "layer.list":
            return {"layers": [{"layer": 1, "datatype": 0, "name": "M1"}]}
        if method == "cell.list":
            return {"total": 2001, "cells": [{"name": "TOP", "shapes": 10, "instances": 0}]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 1000, 1000]}], "truncated": False}
        if method == "geometry.density":
            return {"density": 0.4}
        return {}

    r_tc = audit_tool.handler({"cell": "TOP"}, ToolContext(klink_call=klink_trunc_cells, active_cell="TOP"))
    assert r_tc.verify_status == "incomplete"
    d_tc = json.loads(r_tc.model_text)
    assert d_tc["coverage"] == "sampled"

    # 3. shape.query returns truncated=True -> off-grid check MUST be sampled/incomplete, NEVER full passed!
    def klink_trunc_shapes(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "layer.list":
            return {"layers": [{"layer": 1, "datatype": 0, "name": "M1"}]}
        if method == "cell.list":
            return {"total": 1, "cells": [{"name": "TOP", "shapes": 5000, "instances": 0}]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 1000, 1000]}], "truncated": True, "total": 5000}
        if method == "geometry.density":
            return {"density": 0.4}
        return {}

    r_ts = audit_tool.handler({"cell": "TOP", "mfg_grid_um": 0.005}, ToolContext(klink_call=klink_trunc_shapes, active_cell="TOP"))
    assert r_ts.verify_status == "incomplete"
    d_ts = json.loads(r_ts.model_text)
    assert d_ts["coverage"] == "sampled"


# ---------------------------------------------------------------------------
# P1-A: Cross-turn DRC cache, XOR, _aabb_gap, parametric bbox & guard_ring vias
# ---------------------------------------------------------------------------


def test_p1_drc_repair_plan_persists_across_turns_and_refreshes_after_edit(tmp_path):
    gds = tmp_path / "drc_cache.gds"
    gds.write_bytes(b"")
    drc_runs = {"count": 0}
    rdb_xml = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M1.S.1</name><description>Min space 2.0 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item>
      <category>M1.S.1</category>
      <cell>TOP</cell>
      <values><value>edge-pair: (0,0;0,10)/(1,0;1,10)</value></values>
    </item>
  </items>
</report-database>"""

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method == "drc.run":
            drc_runs["count"] += 1
            out_p = Path(params.get("output_rdb") or (tmp_path / "run.lyrdb"))
            out_p.write_text(rdb_xml, encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 1000, 10000]}], "truncated": False}
        if method in ("layer.ensure", "shape.insert_many"):
            return {"ok": True}
        return {}

    reg = build_default_registry()
    shared_state: dict[str, Any] = {}
    store = SessionStore(str(gds), root=tmp_path / "mem")

    # Turn 1: Run DRC
    h1 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("d1", "drc_run", {"code": "input(1,0).space(2.um).output('M1.S.1')", "output_rdb": str(tmp_path / "t1.lyrdb")})]),
                ProviderTurn(content="发现 1 处违例"),
            ]
        ),
        registry=reg,
        store=store,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h1.run_turn("跑一次 DRC", access_mode="local")
    assert drc_runs["count"] == 1

    # Turn 2: Request repair plan directly in a NEW turn (NO redundant DRC rerun needed!)
    plan_tool_outputs: list[str] = []
    h2 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("p1", "drc_repair_plan", {"cluster_id": "C01"})]),
                ProviderTurn(content="已生成修复建议"),
            ]
        ),
        registry=reg,
        store=store,
        klink_call=fake_klink,
        emit_update=lambda u: plan_tool_outputs.append(json.dumps(u, ensure_ascii=False)),
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h2.run_turn("生成修复计划", access_mode="local")
    assert drc_runs["count"] == 1  # Reused fresh cached DRC report!
    assert any("C01" in s for s in plan_tool_outputs)

    # Turn 3: Mutate layout, then Turn 4 asks for repair plan -> MUST auto-refresh DRC!
    h3 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("w1", "draw_shapes", {"cell": "TOP", "layer": "1/0", "bbox_um": [50, 0, 60, 10]})]),
                ProviderTurn(content="已加图形"),
            ]
        ),
        registry=reg,
        store=store,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h3.run_turn("画一个矩形", access_mode="local")

    h4 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("p2", "drc_repair_plan", {"cluster_id": "C01"})]),
                ProviderTurn(content="已基于最新复检生成修复建议"),
            ]
        ),
        registry=reg,
        store=store,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h4.run_turn("再生成修复计划", access_mode="local")
    assert drc_runs["count"] == 2  # Automatically re-ran DRC after revision bump!


def test_p1_layout_verify_xor_and_aabb_gap_exact_geometry():
    # 1. _aabb_gap for X-touching boxes separated by 100 um on Y MUST be 100.0 (not 0.0!)
    assert _aabb_gap([0.0, 0.0, 10.0, 10.0], [10.0, 110.0, 20.0, 120.0]) == pytest.approx(100.0)
    assert _aabb_gap([0.0, 0.0, 10.0, 10.0], [10.0, 0.0, 20.0, 10.0]) == pytest.approx(0.0)

    # 2. layout_verify clearance check passes when boxes are 100 um apart on Y (even with shared X=10)
    reg = build_default_registry()
    lv = reg.get("layout_verify")
    assert lv is not None

    def klink_verify(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "bbox_dbu": [0, 0, 10000, 10000]},
                    {"type": "box", "bbox_dbu": [10000, 110000, 20000, 120000]},
                ],
                "truncated": False,
            }
        if method == "geometry.cell_xor":
            return {"equal": False, "layers_differing": ["1/0"]}
        return {}

    ctx = ToolContext(klink_call=klink_verify, active_cell="TOP", dbu=0.001)
    r_clr = lv.handler({"cell": "TOP", "layer": "1/0", "checks": ["min_clearance"], "min_clearance_um": 5.0}, ctx)
    assert r_clr.ok is True and r_clr.verify_status == "passed"

    # 3. layout_verify cell_xor MUST fail when KLink returns equal=False / layers_differing!
    r_xor = lv.handler({"cell": "TOP", "xor_cell_a": "TOP", "xor_cell_b": "REF"}, ctx)
    assert r_xor.verify_status == "failed"
    d_xor = json.loads(r_xor.model_text)
    assert d_xor["ok"] is False and d_xor["status"] == "failed"


def test_p1_parametric_translated_array_bbox_and_guard_ring_zero_via_rejection():
    reg = build_default_registry()
    pt = reg.get("draw_parametric")
    assert pt is not None

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        return {"ok": True}

    ctx = ToolContext(klink_call=fake_klink, active_cell="TOP", dbu=0.001)

    # Single 5x5 pad (centered [-2.5,-2.5,2.5,2.5]), placed into subcell at (100, 50) in a 1x3 array with pitch_x=20:
    # Span = 45.0 um (right edge 142.5 um = 100 + 2*20 + 2.5, NOT local unshifted [-2.5..2.5]!)
    args = {
        "primitive": "pad_array",
        "cell_name": "SUB_PAD",
        "place_at_um": [100.0, 50.0],
        "array": {"rows": 1, "cols": 3, "pitch_x_um": 20.0, "pitch_y_um": 0.0},
        "params": {"rows": 1, "cols": 1, "pad_w_um": 5.0, "pad_h_um": 5.0, "layer": "1/0"},
    }
    prev = pt.preview(args, ctx)
    assert prev["preview_bbox_um"] == pytest.approx([97.5, 47.5, 142.5, 52.5])

    res = pt.handler(args, ctx)
    assert res.ok is True
    assert res.written_bboxes[0] == pytest.approx([97.5, 47.5, 142.5, 52.5])

    # Guard ring with ring_width=1.0 um and via_size=2.0 um -> CANNOT fit any via -> MUST FAIL!
    r_bad_gr = pt.handler(
        {
            "primitive": "guard_ring",
            "cell": "TOP",
            "params": {
                "target_bbox_um": [0.0, 0.0, 20.0, 20.0],
                "ring_width_um": 1.0,
                "layer": "1/0",
                "extra_layers": ["2/0"],
                "via_layer": "3/0",
                "via_size_um": 2.0,
            },
        },
        ctx,
    )
    assert r_bad_gr.ok is False and "过孔" in r_bad_gr.ui_summary

    # Control: ring_width=4.0 um with via_size=2.0 um -> fits vias and succeeds!
    r_ok_gr = pt.handler(
        {
            "primitive": "guard_ring",
            "cell": "TOP",
            "params": {
                "target_bbox_um": [0.0, 0.0, 20.0, 20.0],
                "ring_width_um": 4.0,
                "layer": "1/0",
                "extra_layers": ["2/0"],
                "via_layer": "3/0",
                "via_size_um": 2.0,
            },
        },
        ctx,
    )
    assert r_ok_gr.ok is True


# ---------------------------------------------------------------------------
# P1-B: fanout_bundle 4 red-team geometry scenarios & net_trace tolerances
# ---------------------------------------------------------------------------


def test_p1_fanout_bundle_four_redteam_scenarios_exact_metal_audit():
    reg = build_default_registry()
    rt = reg.get("route_auto")
    assert rt is not None

    def _run_case(pairs, *, obstacle_boxes=None, length_match=False, target_length_um=None):
        writes: list[dict[str, Any]] = []
        queried_layers: list[str] = []
        committed_by_layer: dict[str, list[dict[str, Any]]] = {}

        def fake_klink(method: str, params=None, timeout: float = 10.0):
            params = params or {}
            if method == "layout.info":
                return {"has_view": True, "cell": "TOP", "dbu": 0.001}
            if method == "shape.query":
                ly = (params.get("layers") or [""])[0]
                queried_layers.append(ly)
                if ly == "2/0" and obstacle_boxes:
                    return {"shapes": [{"type": "box", "bbox_um": b} for b in obstacle_boxes], "truncated": False}
                return {"shapes": list(committed_by_layer.get(ly, [])), "truncated": False}
            if method == "shape.insert_many":
                writes.append(params)
                for it in params.get("items") or []:
                    ld = "%d/%d" % (int(it.get("layer", 0)), int(it.get("datatype", 0)))
                    committed_by_layer.setdefault(ld, []).append(
                        {
                            "type": it.get("kind", "path"),
                            "layer": ld,
                            "points_um": it.get("points_um"),
                            "width_um": it.get("width_um"),
                        }
                    )
                return {"ok": True}
            return {"ok": True}

        ctx = ToolContext(klink_call=fake_klink, active_cell="TOP", dbu=0.001)
        args: dict[str, Any] = {
            "strategy": "fanout_bundle",
            "cell": "TOP",
            "route_layer": "1/0",
            "width_um": 2.0,
            "spacing_um": 3.0,
            "pairs": pairs,
            "length_match": length_match,
        }
        if obstacle_boxes is not None:
            args["obstacle_layers"] = ["2/0"]
        if target_length_um is not None:
            args["target_length_um"] = target_length_um
        return rt.handler(args, ctx), writes, queried_layers

    # 1. STRAIGHT control -> passes cleanly
    r_str, w_str, _ = _run_case(
        [
            {"net": "N1", "start_um": [0.0, 0.0], "end_um": [0.0, 100.0]},
            {"net": "N2", "start_um": [20.0, 0.0], "end_um": [20.0, 100.0]},
        ]
    )
    assert r_str.ok is True and r_str.verify_status == "passed"
    assert len(w_str) == 1 and len(w_str[0]["items"]) == 2

    # 2. SWAPPED crossing -> FAILS CLOSED before writing ANY metal!
    r_swp, w_swp, _ = _run_case(
        [
            {"net": "N1", "start_um": [0.0, 0.0], "end_um": [20.0, 100.0]},
            {"net": "N2", "start_um": [20.0, 0.0], "end_um": [0.0, 100.0]},
        ]
    )
    assert r_swp.ok is False and r_swp.verify_status == "failed"
    assert w_swp == [], "SWAPPED crossing MUST NOT commit shorted metal!"

    # 3. KEEPOUT obstacle [-5, 40, 5, 60] on 2/0 -> MUST query 2/0, detour cleanly, 0 overlap & >=3 um gap!
    r_kp, w_kp, q_kp = _run_case(
        [{"net": "N1", "start_um": [0.0, 0.0], "end_um": [0.0, 100.0]}],
        obstacle_boxes=[[-5.0, 40.0, 5.0, 60.0]],
    )
    assert "2/0" in q_kp, "Must query obstacle layer 2/0 before routing!"
    assert r_kp.ok is True and r_kp.verify_status == "passed"
    assert len(w_kp) == 1
    pts = w_kp[0]["items"][0]["points_um"]
    assert len(pts) >= 6  # Actively detoured around keepout!
    # Verify exact obstacle clearance on committed path
    from agent_core.tools.route import verify_bundle_geometry

    chk = verify_bundle_geometry(
        [{"net": "N1", "points_um": pts, "length_um": 0.0}],
        width_um=2.0,
        separation_um=3.0,
        obstacles_um=[[-5.0, 40.0, 5.0, 60.0]],
    )
    assert chk["clean"] is True and chk["obstacle_hits"] == []

    # 4. LENGTH 3-trace tight-pitch 140 um target -> FAILS CLOSED (never falsely passes with 100 um middle trace!)
    r_len, w_len, _ = _run_case(
        [
            {"net": "N1", "start_um": [0.0, 0.0], "end_um": [0.0, 100.0]},
            {"net": "N2", "start_um": [8.0, 0.0], "end_um": [8.0, 100.0]},
            {"net": "N3", "start_um": [16.0, 0.0], "end_um": [16.0, 100.0]},
        ],
        length_match=True,
        target_length_um=140.0,
    )
    assert r_len.ok is False and r_len.verify_status == "failed"
    assert w_len == [], "Unmet length-match constraint MUST NOT commit out-of-spec traces!"
    d_len = json.loads(r_len.model_text)
    assert d_len["audit"]["length_violation_count"] >= 1


def test_p1_net_trace_1nm_20nm_open_gaps_and_truncated_inconclusive():
    reg = build_default_registry()
    nt = reg.get("net_trace")
    assert nt is not None

    # 1. 1 nm open gap (dbu=0.001 -> 1 dbu gap: [0..10000] vs [10001..20000]) -> MUST BE OPEN!
    def klink_1nm(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "bbox_dbu": [0, 0, 10000, 2000]},
                    {"type": "box", "bbox_dbu": [10001, 0, 20000, 2000]},
                ],
                "truncated": False,
            }
        return {}

    r_1nm = nt.handler(
        {"conductors": ["1/0"], "start_point_um": [5.0, 1.0], "end_point_um": [15.0, 1.0]},
        ToolContext(klink_call=klink_1nm, active_cell="TOP", dbu=0.001),
    )
    d_1nm = json.loads(r_1nm.model_text)
    assert d_1nm["connected"] is False

    # 2. 20 nm open gap ([0..10000] vs [10020..20000]): moving start_point right onto x=10.0 MUST STILL BE OPEN!
    def klink_20nm(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "bbox_dbu": [0, 0, 10000, 2000]},
                    {"type": "box", "bbox_dbu": [10020, 0, 20000, 2000]},
                ],
                "truncated": False,
            }
        return {}

    for start_x in (5.0, 9.999, 10.0):
        r_20 = nt.handler(
            {"conductors": ["1/0"], "start_point_um": [start_x, 1.0], "end_point_um": [15.0, 1.0]},
            ToolContext(klink_call=klink_20nm, active_cell="TOP", dbu=0.001),
        )
        d_20 = json.loads(r_20.model_text)
        assert d_20["connected"] is False, f"20nm break falsely bridged at start_x={start_x}"

    # 3. Truncated query -> NEVER falsely reports open (connected=None, inconclusive=True, verify_status=incomplete)
    def klink_trunc(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 10000, 2000]}], "truncated": True}
        return {}

    r_tr = nt.handler(
        {"conductors": ["1/0"], "start_point_um": [5.0, 1.0], "end_point_um": [50.0, 1.0]},
        ToolContext(klink_call=klink_trunc, active_cell="TOP", dbu=0.001),
    )
    d_tr = json.loads(r_tr.model_text)
    assert d_tr["connected"] is None
    assert d_tr["inconclusive"] is True
    assert r_tr.verify_status == "incomplete"


# ---------------------------------------------------------------------------
# P2: Unsaved IDs, Chinese tech IDs, rule supersede, episodes, purge, skill,
#     secure main LLM gate & _find_docks ownership
# ---------------------------------------------------------------------------


def test_p2_unsaved_documents_receive_distinct_project_ids(tmp_path):
    s1 = SessionStore("", root=tmp_path)
    s2 = SessionStore("unsaved", root=tmp_path)
    assert s1.layout_path == "unsaved"
    assert s2.layout_path == "unsaved"
    assert s1.project_id != s2.project_id
    s1.append_record("user", "仅属于文档1的秘密")
    assert s2.load_records() == []


def test_p2_chinese_tech_names_never_collide_on_tech_custom(tmp_path):
    ms = MemoryStore(tmp_path / "mem")
    dir_a = tmp_path / "proj_a"
    dir_b = tmp_path / "proj_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "a.gds").write_bytes(b"")
    (dir_b / "b.gds").write_bytes(b"")
    (dir_a / "klayout_tech.json").write_text(json.dumps({"name": "工艺甲"}, ensure_ascii=False), encoding="utf-8")
    (dir_b / "klayout_tech.json").write_text(json.dumps({"name": "工艺乙"}, ensure_ascii=False), encoding="utf-8")

    t_a = resolve_tech_identity({"dbu": 0.001, "layers": ["11/0"]}, layout_path=str(dir_a / "a.gds"))
    t_b = resolve_tech_identity({"dbu": 0.01, "layers": ["74/0"]}, layout_path=str(dir_b / "b.gds"))
    assert t_a["tech_id"] != t_b["tech_id"]
    assert t_a["tech_id"] != "tech_custom" and t_b["tech_id"] != "tech_custom"
    assert t_a["label"] == "工艺甲" and t_b["label"] == "工艺乙"

    # Rules stored in 工艺甲 MUST NOT bleed into 工艺乙!
    ms.upsert_entry(
        kind="preference",
        scope=SCOPE_TECH,
        scope_id=t_a["tech_id"],
        title="甲工艺焊盘规范",
        content="工艺甲焊盘放 11/0",
        initial_state=STATE_CONFIRMED,
    )
    ret_b = ms.retrieve_for_turn("帮我画焊盘", tech_id=t_b["tech_id"], project_id="proj_b")
    assert all("11/0" not in e.content for e in ret_b["entries"])


def test_p2_rule_update_in_same_tech_supersedes_old_rule(tmp_path):
    ms = MemoryStore(tmp_path / "mem")
    tid = "tech_panel_x"
    ep1 = EpisodeRecord(turn_id="t1", project_id="p1", tech_id=tid, user_text="以后焊盘一律放 11/0")
    run_post_turn_reflection(episode=ep1, previous_episode=None, recent_episodes=[], memory_store=ms, access_mode="secure")

    ep2 = EpisodeRecord(turn_id="t2", project_id="p1", tech_id=tid, user_text="以后焊盘改放 74/0")
    run_post_turn_reflection(episode=ep2, previous_episode=None, recent_episodes=[], memory_store=ms, access_mode="secure")

    all_tech = ms.list_entries(scope=SCOPE_TECH, scope_id=tid)
    old_rules = [e for e in all_tech if "11/0" in e.content]
    new_rules = [e for e in all_tech if "74/0" in e.content]
    assert len(old_rules) == 1 and old_rules[0].state == STATE_SUPERSEDED
    assert len(new_rules) == 1 and new_rules[0].state == STATE_CONFIRMED

    ret = ms.retrieve_for_turn("画一组焊盘", tech_id=tid, project_id="p1")
    recalled_contents = [e.content for e in ret["entries"]]
    assert any("74/0" in c for c in recalled_contents)
    assert all("11/0" not in c for c in recalled_contents)


def test_p2_episodes_append_only_201_records_and_locked_purge_reports_failure(tmp_path, monkeypatch):
    ms = MemoryStore(tmp_path / "mem")
    pid = "proj_201"
    for i in range(201):
        ms.append_episode(EpisodeRecord(project_id=pid, turn_id=f"turn_{i}", user_text=f"step {i}", writes_count=1))

    undone_rec = ms.mark_last_episode_undone(pid, turn_id="turn_200")
    assert isinstance(undone_rec, dict) and undone_rec.get("turn_id") == "turn_200"
    loaded = ms.load_recent_episodes(pid, limit=300)
    assert len(loaded) == 201, f"Expected all 201 episodes preserved, got {len(loaded)}"
    assert loaded[-1]["undone"] is True
    assert loaded[-2]["undone"] is False

    # Simulate locked directory during purge_sensitive_history -> MUST report ok=False!
    proj_dir = ms.projects_dir / pid
    proj_dir.mkdir(parents=True, exist_ok=True)
    paste_file = ms.root / "paste" / "shot.png"
    paste_file.parent.mkdir(parents=True, exist_ok=True)
    paste_file.write_bytes(b"PNG")

    def locked_rmtree(path, *a, **kw):
        raise PermissionError("file in use")

    monkeypatch.setattr(shutil, "rmtree", locked_rmtree)
    res_purge = ms.purge_sensitive_history(include_projects=True, include_paste=False)
    assert res_purge["ok"] is False
    assert res_purge["failed"]


def test_p2_skill_distillation_requires_consecutive_verified_passes(tmp_path):
    ms = MemoryStore(tmp_path / "mem")
    sig = "pad_array+drc_run"
    # 1. [passed, failed, passed] -> broken streak -> MUST return None
    ep_pass1 = {
        "workflow_signature": sig,
        "tools_used": ["draw_parametric", "drc_run"],
        "primitives_used": ["pad_array"],
        "writes_count": 1,
        "verify_status": "passed",
        "undone": False,
    }
    ep_fail = {
        "workflow_signature": sig,
        "tools_used": ["draw_parametric", "drc_run"],
        "primitives_used": ["pad_array"],
        "writes_count": 1,
        "verify_status": "failed",
        "undone": False,
    }
    cur_pass = EpisodeRecord(
        turn_id="t3",
        workflow_signature=sig,
        tools_used=["draw_parametric", "drc_run"],
        primitives_used=["pad_array"],
        writes_count=1,
        verify_status="passed",
    )
    assert detect_repeated_workflow_skill(episode=cur_pass, recent_episodes=[ep_pass1, ep_fail], memory_store=ms) is None

    # 2. [none, none] -> unverified -> MUST return None
    ep_none = {
        "workflow_signature": sig,
        "tools_used": ["draw_parametric", "drc_run"],
        "primitives_used": ["pad_array"],
        "writes_count": 1,
        "verify_status": "none",
        "undone": False,
    }
    cur_none = EpisodeRecord(
        turn_id="t4",
        workflow_signature=sig,
        tools_used=["draw_parametric", "drc_run"],
        primitives_used=["pad_array"],
        writes_count=1,
        verify_status="none",
    )
    assert detect_repeated_workflow_skill(episode=cur_none, recent_episodes=[ep_none], memory_store=ms) is None

    # 3. [passed, passed] -> unbroken consecutive verified passes -> produces SkillProposal!
    prop = detect_repeated_workflow_skill(episode=cur_pass, recent_episodes=[ep_pass1], memory_store=ms)
    assert prop is not None and prop.evidence_count >= 2


def test_p2_secure_mode_blocks_remote_cloud_main_llm_before_stream_turn(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    monkeypatch.delenv("AGENT_CHANNEL_QWEN_FAKE", raising=False)

    cloud_prov = OpenAICompatProvider(api_key="sk-test", base_url="https://api.deepseek.com", model="deepseek-chat")
    called = {"n": 0}

    def boom(*_a, **_kw):
        called["n"] += 1
        raise AssertionError("Remote cloud LLM stream_turn MUST NOT be called in secure mode!")

    cloud_prov.stream_turn = boom  # type: ignore[method-assign]
    assert is_local_provider(cloud_prov)[0] is False

    h = AgentHarness(
        provider=cloud_prov,
        registry=build_default_registry(),
        store=SessionStore(str(tmp_path / "sec.gds"), root=tmp_path / "mem"),
        klink_call=lambda m, p=None, t=5.0: {},
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
    )
    out = h.run_turn("检查这个涉密版图", access_mode="secure")
    assert out["stopReason"] == "blocked_secure_mode"
    assert called["n"] == 0

    # Local loopback Ollama & loopback OpenAI-compat are ALLOWED!
    assert is_local_provider(OllamaProvider(host="http://127.0.0.1:11434"))[0] is True
    assert is_local_provider(OpenAICompatProvider(api_key="", base_url="http://localhost:8000/v1"))[0] is True
    assert is_local_provider(OllamaProvider(host="http://10.20.30.40:11434"))[0] is False


def test_p2_find_docks_ignores_foreign_agent_titled_dock(monkeypatch):
    import ast

    dock_src = (PY_DIR / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    tree = ast.parse(dock_src)
    fn_src = ""
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_find_docks":
            fn_src = ast.get_source_segment(dock_src, node) or ""
            break
    assert fn_src, "_find_docks function not found in dock.py"

    class _FakeDock:
        def __init__(self, obj_name: str, title: str, panel: Any = None) -> None:
            self._obj_name = obj_name
            self._title = title
            self.panel = panel

        def objectName(self) -> str:
            return self._obj_name

        def windowTitle(self) -> str:
            return self._title

        def widget(self) -> Any:
            return self.panel

    class AgentChannelWidget:
        pass

    foreign = _FakeDock("third_party_agent_dock", "Agent", object())
    ours_by_name = _FakeDock("agent_for_klayout_channel", "Agent", object())
    ours_by_panel = _FakeDock("", "Agent", AgentChannelWidget())

    class _FakeMW:
        def children(self):
            return [foreign, ours_by_name, ours_by_panel]

        def findChildren(self, cls):
            return [foreign, ours_by_name, ours_by_panel]

    class _FakeApp:
        def topLevelWidgets(self):
            return [foreign, ours_by_name, ours_by_panel]

        def allWidgets(self):
            return [foreign, ours_by_name, ours_by_panel]

    class _FakePya:
        QDockWidget = _FakeDock

        class QApplication:
            @staticmethod
            def instance():
                return _FakeApp()

        class Application:
            @staticmethod
            def instance():
                return _FakeApp()

    ns: dict[str, Any] = {
        "pya": _FakePya,
        "qt_get": lambda obj, name, default="": getattr(obj, name)() if callable(getattr(obj, name, None)) else default,
        "Any": Any,
    }
    exec(fn_src, ns)
    found = ns["_find_docks"](_FakeMW())
    assert ours_by_name in found and ours_by_panel in found
    assert foreign not in found


# ---------------------------------------------------------------------------
# Round-2 Adversarial Red-Team Remediation Regression Suite (v0.5.3)
# Covers all 6 edge cases from `docs/red-team-retest-v0.5.2.md`
# ---------------------------------------------------------------------------


def test_r2_undo_pauses_when_host_omits_undo_label_and_supports_explicit_force(tmp_path, monkeypatch):
    gds = tmp_path / "NoLabel.gds"
    gds.write_bytes(b"")
    undo_calls = {"n": 0}
    stack = ["TurnA", "TurnB", "ManualEdit"]

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001}
        if method == "edit.status":
            # Host omits `undo_label` completely!
            return {"has_undo": bool(stack), "has_redo": False}
        if method == "edit.undo":
            undo_calls["n"] += 1
            before = {"has_undo": bool(stack), "has_redo": False}
            if stack:
                stack.pop()
            after = {"has_undo": bool(stack), "has_redo": True}
            return {"action": "undo", "before": before, "after": after}
        return {}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    monkeypatch.setattr(acp_mod, "call_klink", fake_klink)
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    srv.memory.append_episode(EpisodeRecord(turn_id="turn_B", project_id=srv.store.project_id, user_text="画B", writes_count=1))
    srv._turn_undo_stack[srv.store.project_id] = [
        {"turn_id": "turn_B", "layout_path": str(gds), "undo_steps": 1, "undo_top_label": "", "reverted": False},
    ]
    replies: list[dict[str, Any]] = []
    srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

    # 1. Without `force=True`, missing `undo_label` MUST pause automatic undo!
    srv._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds)})
    r1 = replies[-1]
    assert r1["ok"] is False
    assert r1["status"] == "blocked_unverified_stack"
    assert r1["requiresConfirm"] is True
    assert r1["undone"] == 0
    assert undo_calls["n"] == 0
    assert stack == ["TurnA", "TurnB", "ManualEdit"]  # Manual edit untouched!
    # Zero negative learning feedback recorded
    eps = srv.memory.load_recent_episodes(srv.store.project_id, limit=10)
    assert eps[-1]["undone"] is False

    # 2. Explicit user confirmation (`force=True`) executes undo cleanly WITHOUT attributing negative feedback
    #    AND without falsely claiming Turn B itself was reverted!
    srv._handle_revert_turn(2, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "force": True})
    r2 = replies[-1]
    assert r2["ok"] is True and r2["undone"] == 1
    assert r2["status"] == "forced_unverified"
    assert r2["stackVerified"] is False
    assert r2["turnReverted"] is False
    assert srv._turn_undo_stack[srv.store.project_id][0]["reverted"] is False
    eps2 = srv.memory.load_recent_episodes(srv.store.project_id, limit=10)
    assert eps2[-1]["undone"] is False


def test_r2_unresolved_drc_becomes_needs_recheck_after_unrelated_write_and_blocks_passed(tmp_path):
    gds = tmp_path / "recheck.gds"
    gds.write_bytes(b"")
    drc_viols = {"n": 1}

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method in ("layer.ensure", "shape.insert_many"):
            return {"ok": True}
        if method == "edit.status":
            return {"has_undo": True, "has_redo": False, "undo_label": "draw_shapes", "redo_label": ""}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 10000, 10000]}], "truncated": False}
        if method == "drc.run":
            if drc_viols["n"] == 0:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            return {"ok": True, "rdb_summary": {"total_items": drc_viols["n"], "categories": [{"name": "M3.S", "count": drc_viols["n"]}]}}
        return {}

    reg = build_default_registry()

    # Case 1: Write -> DRC(1 viol) -> Far Write -> layout_verify(pass) => MUST NOT BE "passed"!
    prov1 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})]),
            ProviderTurn(tool_calls=[_tc("c3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [100, 100, 110, 110]})]),
            ProviderTurn(tool_calls=[_tc("c4", "layout_verify", {"cell": "TOP", "layer": "3/0", "checks": ["grid_alignment"], "grid_um": 0.001})]),
            ProviderTurn(content="完成"),
        ]
    )
    h1 = AgentHarness(
        provider=prov1,
        registry=reg,
        store=SessionStore(str(gds), root=tmp_path / "m1"),
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
    )
    out1 = h1.run_turn("写图检查再写远端再网格检", access_mode="local")
    cp1 = out1["checkpoint"]
    assert cp1["verify_status"] == "incomplete", f"Expected incomplete (needs_recheck), got {cp1}"
    assert cp1["verify_by_category"]["drc"]["status"] == "needs_recheck"
    assert cp1["verify_by_category"]["drc"]["prior_status"] == "failed"
    assert cp1["verify_by_category"]["geometry"]["status"] == "passed"

    # Case 2: Write -> DRC(1 viol) -> Far Write -> Re-run DRC(1 viol) -> layout_verify(pass) => "failed"
    prov2 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})]),
            ProviderTurn(tool_calls=[_tc("c3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [100, 100, 110, 110]})]),
            ProviderTurn(tool_calls=[_tc("c4", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})]),
            ProviderTurn(tool_calls=[_tc("c5", "layout_verify", {"cell": "TOP", "layer": "3/0", "checks": ["grid_alignment"], "grid_um": 0.001})]),
            ProviderTurn(content="完成"),
        ]
    )
    h2 = AgentHarness(
        provider=prov2,
        registry=reg,
        store=SessionStore(str(gds), root=tmp_path / "m2"),
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
    )
    out2 = h2.run_turn("写图复查仍失败", access_mode="local")
    assert out2["checkpoint"]["verify_status"] == "failed"

    # Case 3: After fixing + re-running DRC cleanly (0 viols) -> "passed"
    drc_viols["n"] = 0
    prov3 = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("c1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 10, 10]})]),
            ProviderTurn(tool_calls=[_tc("c2", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})]),
            ProviderTurn(tool_calls=[_tc("c3", "layout_verify", {"cell": "TOP", "layer": "3/0", "checks": ["grid_alignment"], "grid_um": 0.001})]),
            ProviderTurn(content="全部通过"),
        ]
    )
    h3 = AgentHarness(
        provider=prov3,
        registry=reg,
        store=SessionStore(str(gds), root=tmp_path / "m3"),
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
    )
    out3 = h3.run_turn("修复后复查通过", access_mode="local")
    assert out3["checkpoint"]["verify_status"] == "passed"


def test_r2_empty_rdb_summary_dict_rejected_not_zero_violations():
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    # 1. Empty `{}` rdb_summary MUST FAIL CLOSED (NEVER 0 violations!)
    ctx_empty_dict = ToolContext(
        klink_call=lambda m, p=None, t=10.0: (
            {"has_view": True, "cell": "TOP", "dbu": 0.001}
            if m == "layout.info"
            else {"ok": True, "rdb_summary": {}}
        ),
        active_cell="TOP",
    )
    r_empty = drc_tool.handler({"code": "input(1,0).space(2.um).output('S1')"}, ctx_empty_dict)
    assert r_empty.ok is False and r_empty.verify_status == "failed"

    # 2. Summary with only empty categories list and NO explicit total count MUST FAIL CLOSED!
    ctx_no_total = ToolContext(
        klink_call=lambda m, p=None, t=10.0: (
            {"has_view": True, "cell": "TOP", "dbu": 0.001}
            if m == "layout.info"
            else {"ok": True, "rdb_summary": {"categories": []}}
        ),
        active_cell="TOP",
    )
    r_nt = drc_tool.handler({"code": "input(1,0).space(2.um).output('S1')"}, ctx_no_total)
    assert r_nt.ok is False and r_nt.verify_status == "failed"

    # 3. Explicit `total_items: 0` passes cleanly!
    ctx_zero = ToolContext(
        klink_call=lambda m, p=None, t=10.0: (
            {"has_view": True, "cell": "TOP", "dbu": 0.001}
            if m == "layout.info"
            else {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
        ),
        active_cell="TOP",
    )
    r_ok = drc_tool.handler({"code": "input(1,0).space(2.um).output('S1')"}, ctx_zero)
    assert r_ok.ok is True and r_ok.verify_status == "passed"


def test_r2_same_turn_edit_invalidates_drc_cache_and_refreshes_repair_plan(tmp_path):
    gds = tmp_path / "same_turn_drc.gds"
    gds.write_bytes(b"")
    state = {"filled": False, "drc_calls": 0}
    rdb_viol = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M1.S.1</name><description>Min space 2.0 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>M1.S.1</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(1,0;1,10)</value></values></item>
  </items>
</report-database>"""

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["1/0"]}
        if method == "shape.insert_many":
            state["filled"] = True
            return {"ok": True}
        if method == "drc.run":
            state["drc_calls"] += 1
            if state["filled"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            out_p = Path(params.get("output_rdb") or (tmp_path / "v.lyrdb"))
            out_p.write_text(rdb_viol, encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "bbox_dbu": [0, 0, 1000, 10000]}], "truncated": False}
        return {"ok": True}

    updates: list[dict[str, Any]] = []
    # Single turn: drc_run(1 viol) -> draw_shapes(fills gap) -> drc_repair_plan (SAME TURN!)
    prov = _ScriptedProvider(
        [
            ProviderTurn(tool_calls=[_tc("d1", "drc_run", {"code": "input(1,0).space(2.um).output('M1.S.1')", "output_rdb": str(tmp_path / "s.lyrdb")})]),
            ProviderTurn(tool_calls=[_tc("w1", "draw_shapes", {"cell": "TOP", "layer": "1/0", "bbox_um": [0.0, 0.0, 1.0, 10.0]})]),
            ProviderTurn(tool_calls=[_tc("p1", "drc_repair_plan", {"cluster_id": "C01"})]),
            ProviderTurn(content="同轮已复查，无残余违例"),
        ]
    )
    h = AgentHarness(
        provider=prov,
        registry=build_default_registry(),
        store=SessionStore(str(gds), root=tmp_path / "mem"),
        klink_call=fake_klink,
        emit_update=lambda u: updates.append(u),
        request_permission=lambda _p: "allow-once",
    )
    h.run_turn("检查后填合断口再看修复计划", access_mode="local")
    # MUST have re-run DRC automatically on the new revision (2 DRC calls total!) and returned NO stale repair candidates!
    assert state["drc_calls"] == 2
    plan_updates = [u for u in updates if u.get("toolCallId") == "p1" and u.get("status") in ("completed", "failed")]
    assert plan_updates and "0 违例" in str(plan_updates[-1].get("summary") or "")


def test_r2_fanout_bundle_post_write_readback_distinguishes_verified_empty_and_unrelated_shapes():
    reg = build_default_registry()
    rt = reg.get("route_auto")
    assert rt is not None
    pairs = [
        {"net": "N1", "start_um": [0.0, 0.0], "end_um": [0.0, 100.0]},
        {"net": "N2", "start_um": [20.0, 0.0], "end_um": [20.0, 100.0]},
    ]
    base_args = {
        "strategy": "fanout_bundle",
        "cell": "TOP",
        "route_layer": "1/0",
        "width_um": 2.0,
        "spacing_um": 3.0,
        "pairs": pairs,
    }

    # Case A: Host echoes back the exact 2 paths -> verified=True, verify_status="passed"
    stored: list[dict[str, Any]] = []

    def klink_exact(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.insert_many":
            for it in params.get("items") or []:
                stored.append({"type": "path", "layer": "1/0", "points_um": it["points_um"], "width_um": it["width_um"]})
            return {"ok": True}
        if method == "shape.query":
            return {"shapes": list(stored), "truncated": False}
        return {"ok": True}

    r_ok = rt.handler(base_args, ToolContext(klink_call=klink_exact, active_cell="TOP", dbu=0.001))
    d_ok = json.loads(r_ok.model_text)
    assert r_ok.verify_status == "passed"
    assert d_ok["planning_verified"] is True
    assert d_ok["post_write_readback"]["verified"] is True and d_ok["post_write_readback"]["matched"] == 2

    # Case B: Host returns empty readback `shapes: []` -> planning_verified=True, verify_status="incomplete" (NEVER "passed"!)
    def klink_empty(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {"shapes": [], "truncated": False}
        return {"ok": True}

    r_emp = rt.handler(base_args, ToolContext(klink_call=klink_empty, active_cell="TOP", dbu=0.001))
    d_emp = json.loads(r_emp.model_text)
    assert r_emp.verify_status == "incomplete"
    assert d_emp["planning_verified"] is True
    assert d_emp["post_write_readback"]["status"] == "unverified"
    assert d_emp["post_write_readback"]["verified"] is False

    # Case C: Host returns 2 UNRELATED boxes at [500..510, 500..510] -> verified=False, verify_status="failed"!
    def klink_unrelated(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "layer": "1/0", "bbox_um": [500.0, 500.0, 510.0, 510.0]},
                    {"type": "box", "layer": "1/0", "bbox_um": [600.0, 600.0, 610.0, 610.0]},
                ],
                "truncated": False,
            }
        return {"ok": True}

    r_bad = rt.handler(base_args, ToolContext(klink_call=klink_unrelated, active_cell="TOP", dbu=0.001))
    d_bad = json.loads(r_bad.model_text)
    assert r_bad.verify_status == "failed"
    assert d_bad["ok"] is False
    assert d_bad["post_write_readback"]["status"] == "mismatch"
    assert d_bad["post_write_readback"]["verified"] is False
    assert d_bad["post_write_readback"]["matched"] == 0


def test_r2_dock_two_unsaved_views_isolated_even_with_identical_cell_names(tmp_path, monkeypatch):
    import ast

    dock_src = (PY_DIR / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    tree = ast.parse(dock_src)
    fn_srcs: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in ("_resolve_unsaved_doc_id", "_pya_canvas_state"):
            fn_srcs[node.name] = ast.get_source_segment(dock_src, node) or ""
    assert "_resolve_unsaved_doc_id" in fn_srcs and "_pya_canvas_state" in fn_srcs

    class _FakeCell:
        def __init__(self, name: str) -> None:
            self._name = name

        def name(self) -> str:
            return self._name

    class _FakeLayout:
        pass

    class _FakeCV:
        def __init__(self, layout: Any, cell_name: str, filename: str = "") -> None:
            self._layout = layout
            self._cell = _FakeCell(cell_name)
            self._filename = filename

        def is_valid(self) -> bool:
            return True

        def filename(self) -> str:
            return self._filename

        def cell(self) -> Any:
            return self._cell

        def layout(self) -> Any:
            return self._layout

    class _FakeView:
        def __init__(self, cv: _FakeCV) -> None:
            self._cv = cv

        def active_cellview(self) -> _FakeCV:
            return self._cv

    lay_1 = _FakeLayout()
    lay_2 = _FakeLayout()
    cv_1_top = _FakeCV(lay_1, "TOP")
    cv_1_sub = _FakeCV(lay_1, "SUB")
    cv_2_top = _FakeCV(lay_2, "TOP")  # Identical cell name "TOP" in a SECOND unsaved tab!

    view_1 = _FakeView(cv_1_top)
    view_2 = _FakeView(cv_2_top)
    cur_view = {"v": view_1}

    class _FakeMW:
        def views(self) -> int:
            return 2

        def current_view(self) -> Any:
            return cur_view["v"]

    class _FakeApp:
        def main_window(self) -> Any:
            return _FakeMW()

    class _FakePya:
        class Application:
            @staticmethod
            def instance():
                return _FakeApp()

    ns: dict[str, Any] = {
        "pya": _FakePya,
        "qt_get": lambda obj, name, default="": getattr(obj, name)() if callable(getattr(obj, name, None)) else default,
        "Any": Any,
    }
    exec(fn_srcs["_resolve_unsaved_doc_id"] + "\n" + fn_srcs["_pya_canvas_state"], ns)
    canvas_state = ns["_pya_canvas_state"]

    # 1. Unsaved Doc 1 [TOP]
    s1_top = canvas_state()
    assert s1_top["file"] == "" and s1_top["doc_id"]

    # 2. Switch cell within Unsaved Doc 1 [TOP -> SUB] -> MUST preserve exact same doc_id!
    view_1._cv = cv_1_sub
    s1_sub = canvas_state()
    assert s1_sub["doc_id"] == s1_top["doc_id"]

    # 3. Switch to Unsaved Doc 2 [TOP] (identical cell name "TOP"!) -> MUST get distinct doc_id!
    cur_view["v"] = view_2
    s2_top = canvas_state()
    assert s2_top["file"] == "" and s2_top["doc_id"]
    assert s2_top["doc_id"] != s1_top["doc_id"]

    # 4. Feed through real AcpAgentServer `_bind_layout` -> distinct project_ids & isolated records,
    #    while switching back to Doc 1 restores Doc 1's exact project_id!
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    srv = AcpAgentServer()
    srv._bind_layout({"layoutPath": s1_top["file"], "docId": s1_top["doc_id"]})
    pid_1_top = srv.store.project_id
    srv.store.append_record("user", "文档1的笔记")

    srv._bind_layout({"layoutPath": s1_sub["file"], "docId": s1_sub["doc_id"]})
    assert srv.store.project_id == pid_1_top  # Same unsaved doc, different cell -> keeps record!

    srv._bind_layout({"layoutPath": s2_top["file"], "docId": s2_top["doc_id"]})
    pid_2 = srv.store.project_id
    assert pid_2 != pid_1_top
    assert srv.store.load_records() == []  # Zero bleed from Doc 1!

    # Switch back to Doc 1 -> restores Doc 1's record!
    srv._bind_layout({"layoutPath": s1_top["file"], "docId": s1_top["doc_id"]})
    assert srv.store.project_id == pid_1_top
    assert len(srv.store.load_records()) == 1


# ---------------------------------------------------------------------------
# Round-3 Combinatorial Red-Team Remediation Regression Suite (v0.5.4)
# Covers all 3 edge cases from `docs/red-team-retest-v0.5.3.md`
# ---------------------------------------------------------------------------


def test_r3_unsaved_documents_isolate_drc_cache_bidirectionally(tmp_path):
    """Two unsaved docs A (1 viol) & B (0 viol), both cell TOP: DRC cache MUST NEVER bleed A<->B."""
    active_doc = {"id": "A"}
    drc_calls: list[str] = []
    rdb_viol = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(0.02,0;0.02,10)</value></values></item>
  </items>
</report-database>"""

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": "", "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "drc.run":
            drc_calls.append(active_doc["id"])
            if active_doc["id"] == "A":
                out_p = Path(params.get("output_rdb") or (tmp_path / "a.lyrdb"))
                out_p.write_text(rdb_viol, encoding="utf-8")
                return {"ok": True, "output_rdb": str(out_p)}
            return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
        if method == "shape.query":
            if active_doc["id"] == "A":
                return {
                    "shapes": [
                        {"type": "box", "bbox_dbu": [-1000, 0, 0, 10000]},
                        {"type": "box", "bbox_dbu": [20, 0, 1020, 10000]},
                    ],
                    "truncated": False,
                }
            return {"shapes": [{"type": "box", "bbox_dbu": [-1000, 0, 1020, 10000]}], "truncated": False}
        return {"ok": True}

    reg = build_default_registry()
    shared_state: dict[str, Any] = {}
    store_a = SessionStore("", root=tmp_path / "mem", doc_id="unsaved_ly_docA")
    store_b = SessionStore("", root=tmp_path / "mem", doc_id="unsaved_ly_docB")
    assert store_a.project_id != store_b.project_id

    # Step 1: Unsaved A runs DRC -> 1 violation cached strictly under A
    active_doc["id"] = "A"
    h1 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("a1", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "a1.lyrdb")})]),
                ProviderTurn(content="A 检出 1 处违规"),
            ]
        ),
        registry=reg,
        store=store_a,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h1.run_turn("检查 A", access_mode="local")
    assert drc_calls == ["A"]

    # Step 2: Switch to Unsaved B, request drc_repair_plan directly -> MUST NOT receive A's candidates!
    active_doc["id"] = "B"
    updates_b: list[dict[str, Any]] = []
    h2 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("b_plan", "drc_repair_plan", {"cluster_id": "C01"})]),
                ProviderTurn(content="B 尚未运行 DRC"),
            ]
        ),
        registry=reg,
        store=store_b,
        klink_call=fake_klink,
        emit_update=lambda u: updates_b.append(u),
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h2.run_turn("给 B 生成修复计划", access_mode="local")
    b_plan_ev = [u for u in updates_b if u.get("toolCallId") == "b_plan" and u.get("status") in ("completed", "failed")]
    assert b_plan_ev and b_plan_ev[-1]["status"] == "failed", f"Doc B leaked Doc A's DRC candidates: {b_plan_ev}"
    assert drc_calls == ["A"]  # Did not even run A's script on B

    # Step 3: Unsaved B runs DRC -> 0 violations (updates ONLY B's cache!)
    h3 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("b1", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})]),
                ProviderTurn(content="B 通过"),
            ]
        ),
        registry=reg,
        store=store_b,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h3.run_turn("检查 B", access_mode="local")
    assert drc_calls == ["A", "B"]

    # Step 4: Switch BACK to Unsaved A, request drc_repair_plan -> MUST restore A's candidates intact!
    active_doc["id"] = "A"
    updates_a2: list[dict[str, Any]] = []
    h4 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("a_plan", "drc_repair_plan", {"cluster_id": "C01"})]),
                ProviderTurn(content="A 恢复修复候选"),
            ]
        ),
        registry=reg,
        store=store_a,
        klink_call=fake_klink,
        emit_update=lambda u: updates_a2.append(u),
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    )
    h4.run_turn("切回 A 生成修复计划", access_mode="local")
    a_plan_ev = [u for u in updates_a2 if u.get("toolCallId") == "a_plan" and u.get("status") in ("completed", "failed")]
    assert a_plan_ev and a_plan_ev[-1]["status"] == "completed", f"Doc A lost its DRC cache after Doc B ran DRC: {a_plan_ev}"
    assert "C01" in json.dumps(a_plan_ev[-1], ensure_ascii=False)


def test_r3_forced_undo_without_label_keeps_turn_unreverted_and_keeps_earlier_turn_blocked(tmp_path, monkeypatch):
    gds = tmp_path / "ForceUnverified.gds"
    gds.write_bytes(b"")
    stack = ["TurnA", "TurnB", "ManualEdit"]

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001}
        if method == "edit.status":
            return {"has_undo": bool(stack), "has_redo": False}  # No undo_label
        if method == "edit.undo":
            before = {"has_undo": bool(stack), "has_redo": False}
            if stack:
                stack.pop()
            after = {"has_undo": bool(stack), "has_redo": True}
            return {"action": "undo", "before": before, "after": after}
        return {}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    monkeypatch.setattr(acp_mod, "call_klink", fake_klink)
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    srv._turn_undo_stack[srv.store.project_id] = [
        {"turn_id": "turn_A", "layout_path": str(gds), "undo_steps": 1, "undo_top_label": "", "reverted": False},
        {"turn_id": "turn_B", "layout_path": str(gds), "undo_steps": 1, "undo_top_label": "", "reverted": False},
    ]
    replies: list[dict[str, Any]] = []
    srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

    # User explicitly confirms force undo of Turn B -> pops ManualEdit (1 step),
    # MUST report forced_unverified, turnReverted=False, keep Turn B un-reverted, AND keep Turn A blocked!
    srv._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "force": True})
    r1 = replies[-1]
    assert r1["ok"] is True and r1["undone"] == 1
    assert r1["status"] == "forced_unverified"
    assert r1["stackVerified"] is False and r1["turnReverted"] is False
    assert srv._turn_undo_stack[srv.store.project_id][1]["reverted"] is False

    # Attempting to revert Turn A MUST STILL be blocked because Turn B was NOT verified reverted!
    srv._handle_revert_turn(2, {"turnId": "turn_A", "steps": 1, "layoutPath": str(gds)})
    r2 = replies[-1]
    assert r2["ok"] is False and r2["status"] == "blocked_not_latest"


def test_r3_malformed_drc_summaries_fractional_and_missing_category_count_fail_closed():
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    def _run_summary(summary: dict[str, Any]):
        ctx = ToolContext(
            klink_call=lambda m, p=None, t=10.0: (
                {"has_view": True, "cell": "TOP", "dbu": 0.001}
                if m == "layout.info"
                else {"ok": True, "rdb_summary": summary}
            ),
            active_cell="TOP",
        )
        return drc_tool.handler({"code": "input(1,0).space(2.um).output('Space')"}, ctx)

    # 1. Category dict missing `count` -> MUST FAIL CLOSED (NEVER 0 violations!)
    r_missing_cnt = _run_summary({"categories": [{"name": "Space"}]})
    assert r_missing_cnt.ok is False and r_missing_cnt.verify_status == "failed"

    # 2. Fractional total `0.5` -> MUST FAIL CLOSED (NEVER truncated to 0!)
    r_frac = _run_summary({"total_items": 0.5})
    assert r_frac.ok is False and r_frac.verify_status == "failed"

    # 3. Fractional string `"0.5"` & contradictory total=0 with missing-count category -> FAIL CLOSED!
    r_frac_str = _run_summary({"total_items": "0.5"})
    assert r_frac_str.ok is False and r_frac_str.verify_status == "failed"
    r_contra = _run_summary({"total_items": 0, "categories": [{"name": "Space"}]})
    assert r_contra.ok is False and r_contra.verify_status == "failed"

    # 4. Controls: explicit integer 0 passes; integer 1 reports DRC failed (1 violation)
    r_zero = _run_summary({"total_items": 0, "categories": []})
    assert r_zero.ok is True and r_zero.verify_status == "passed"
    r_one = _run_summary({"total_items": 1, "categories": [{"name": "Space", "count": 1}]})
    assert r_one.ok is True and r_one.verify_status == "failed"


# ---------------------------------------------------------------------------
# Round-4 Adversarial Red-Team Remediation Regression Suite (v0.5.5)
# Covers all 3 findings from `docs/red-team-retest-v0.5.4.md`
# ---------------------------------------------------------------------------


def test_r4_same_label_transactions_block_all_three_misundo_attacks_and_pass_controls(tmp_path, monkeypatch):
    """Identical KLink label `klink: insert 1 mixed shapes on TOP` for A, B, and external C."""
    gds = tmp_path / "same_label.gds"
    gds.write_bytes(b"")
    SAME_LBL = "klink: insert 1 mixed shapes on TOP"

    # Stateful simulated KLayout canvas + Manager stack
    state: dict[str, Any] = {
        "shapes": [],  # list of (tag, bbox_dbu)
        "undo": [],  # list of (label, snapshot_before)
        "redo": [],  # list of (label, snapshot_after)
        "omit_label": False,
    }

    def _commit_box(tag: str, x_um: float, label: str = SAME_LBL) -> None:
        state["undo"].append((label, list(state["shapes"])))
        state["redo"].clear()
        x = int(round(x_um * 1000))
        state["shapes"].append((tag, [x, 0, x + 5000, 5000]))

    def _native_undo() -> None:
        if state["undo"]:
            lbl, prev_shapes = state["undo"].pop()
            state["redo"].append((lbl, list(state["shapes"])))
            state["shapes"] = list(prev_shapes)

    def _native_redo() -> None:
        if state["redo"]:
            lbl, next_shapes = state["redo"].pop()
            state["undo"].append((lbl, list(state["shapes"])))
            state["shapes"] = list(next_shapes)

    def _status_dict() -> dict[str, Any]:
        out: dict[str, Any] = {
            "has_undo": bool(state["undo"]),
            "has_redo": bool(state["redo"]),
        }
        if not state["omit_label"]:
            out["undo_label"] = state["undo"][-1][0] if state["undo"] else ""
            out["redo_label"] = state["redo"][-1][0] if state["redo"] else ""
        return out

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            return {
                "shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": bb} for _t, bb in state["shapes"]],
                "truncated": False,
            }
        if method == "instance.query":
            return {"instances": [], "truncated": False}
        if method == "edit.status":
            return _status_dict()
        if method == "edit.undo":
            before = _status_dict()
            _native_undo()
            after = _status_dict()
            return {"action": "undo", "before": before, "after": after}
        return {"ok": True}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod
    from agent_core.tools.verify import capture_cell_geometry_fingerprint

    monkeypatch.setattr(acp_mod, "call_klink", fake_klink)

    def _setup_ab():
        state["shapes"].clear()
        state["undo"].clear()
        state["redo"].clear()
        state["omit_label"] = False
        srv = AcpAgentServer()
        srv.store = srv.store.rebind(str(gds))
        replies: list[dict[str, Any]] = []
        srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

        _commit_box("A", 0.0)
        fp_a = capture_cell_geometry_fingerprint(fake_klink, "TOP")
        _commit_box("B", 10.0)
        fp_b = capture_cell_geometry_fingerprint(fake_klink, "TOP")
        srv._turn_undo_stack[srv.store.project_id] = [
            {
                "turn_id": "turn_A",
                "layout_path": str(gds),
                "cell": "TOP",
                "undo_steps": 1,
                "undo_top_label": SAME_LBL,
                "expected_has_redo": False,
                "post_geom_hash": fp_a["hash"],
                "post_geom_complete": True,
                "force_attempted": False,
                "reverted": False,
            },
            {
                "turn_id": "turn_B",
                "layout_path": str(gds),
                "cell": "TOP",
                "undo_steps": 1,
                "undo_top_label": SAME_LBL,
                "expected_has_redo": False,
                "post_geom_hash": fp_b["hash"],
                "post_geom_complete": True,
                "force_attempted": False,
                "reverted": False,
            },
        ]
        return srv, replies

    # Attack 1: Native Ctrl+Z removes B (leaving A with identical label) -> click B MUST NOT remove A!
    srv1, rep1 = _setup_ab()
    _native_undo()
    assert [t for t, _ in state["shapes"]] == ["A"]
    srv1._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep1[-1]["ok"] is False and rep1[-1]["status"] == "blocked_canvas_changed"
    assert [t for t, _ in state["shapes"]] == ["A"]  # A preserved!

    # Control 2: Native Ctrl+Y Redo restores B -> click B succeeds cleanly!
    _native_redo()
    assert [t for t, _ in state["shapes"]] == ["A", "B"]
    srv1._handle_revert_turn(2, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep1[-1]["ok"] is True and rep1[-1]["stackVerified"] is True and rep1[-1]["turnReverted"] is True
    assert [t for t, _ in state["shapes"]] == ["A"]

    # Attack 2: External KLink writes same-label C at x=20 -> click B MUST NOT remove C!
    srv2, rep2 = _setup_ab()
    _commit_box("C", 20.0, label=SAME_LBL)
    assert [t for t, _ in state["shapes"]] == ["A", "B", "C"]
    srv2._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep2[-1]["ok"] is False and rep2[-1]["status"] == "blocked_canvas_changed"
    assert [t for t, _ in state["shapes"]] == ["A", "B", "C"]  # C preserved, B untouched!

    # Attack 3: Label omitted -> force-undo pops B (leaving A) -> label returns -> retry click B MUST NOT remove A!
    srv3, rep3 = _setup_ab()
    state["omit_label"] = True
    srv3._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "force": True})
    assert rep3[-1]["status"] == "forced_unverified" and rep3[-1]["turnReverted"] is False
    assert [t for t, _ in state["shapes"]] == ["A"]
    state["omit_label"] = False
    srv3._handle_revert_turn(2, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep3[-1]["ok"] is False and rep3[-1]["status"] in ("blocked_unverified_stack", "blocked_canvas_changed")
    assert [t for t, _ in state["shapes"]] == ["A"]  # A STILL PRESERVED!

    # Control 1: Normal sequential revert B then A (both with identical label!) succeeds cleanly!
    srv4, rep4 = _setup_ab()
    srv4._handle_revert_turn(1, {"turnId": "turn_B", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep4[-1]["ok"] is True and rep4[-1]["turnReverted"] is True
    assert [t for t, _ in state["shapes"]] == ["A"]
    srv4._handle_revert_turn(2, {"turnId": "turn_A", "steps": 1, "layoutPath": str(gds), "expectedUndoLabel": SAME_LBL})
    assert rep4[-1]["ok"] is True and rep4[-1]["turnReverted"] is True
    assert state["shapes"] == []


def test_r4_drc_cache_auto_refreshes_on_manual_edit_manual_undo_and_revert_turn(tmp_path, monkeypatch):
    """Covers all 4 rows of Round-4 DRC cache invalidation: manual fill, manual undo, and both revert_turn directions."""
    gds = tmp_path / "drc_live_geom.gds"
    gds.write_bytes(b"")
    rdb_viol = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(0.02,0;0.02,10)</value></values></item>
  </items>
</report-database>"""

    # Live canvas state: starts with 20nm gap -> 1 viol; filled -> 0 viol
    canvas: dict[str, Any] = {
        "has_gap": True,
        "shapes": [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]],
        "undo": [],
        "redo": [],
        "drc_calls": 0,
    }

    def _fill_gap(label: str) -> None:
        canvas["undo"].append((label, list(canvas["shapes"]), canvas["has_gap"]))
        canvas["redo"].clear()
        canvas["shapes"] = [[-1000, 0, 1020, 10000]]
        canvas["has_gap"] = False

    def _add_gap_box(label: str) -> None:
        canvas["undo"].append((label, list(canvas["shapes"]), canvas["has_gap"]))
        canvas["redo"].clear()
        canvas["shapes"] = [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]]
        canvas["has_gap"] = True

    def _pop_undo() -> None:
        if canvas["undo"]:
            lbl, prev_sh, prev_gap = canvas["undo"].pop()
            canvas["redo"].append((lbl, list(canvas["shapes"]), canvas["has_gap"]))
            canvas["shapes"] = list(prev_sh)
            canvas["has_gap"] = prev_gap

    def _st() -> dict[str, Any]:
        return {
            "has_undo": bool(canvas["undo"]),
            "has_redo": bool(canvas["redo"]),
            "undo_label": canvas["undo"][-1][0] if canvas["undo"] else "",
            "redo_label": canvas["redo"][-1][0] if canvas["redo"] else "",
        }

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": b} for b in canvas["shapes"]], "truncated": False}
        if method == "instance.query":
            return {"instances": [], "truncated": False}
        if method == "shape.insert_many":
            _fill_gap("agent_fill") if canvas["has_gap"] else _add_gap_box("agent_gap")
            return {"ok": True}
        if method == "edit.status":
            return _st()
        if method == "edit.undo":
            before = _st()
            _pop_undo()
            after = _st()
            return {"action": "undo", "before": before, "after": after}
        if method == "drc.run":
            canvas["drc_calls"] += 1
            if not canvas["has_gap"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            out_p = Path(params.get("output_rdb") or (tmp_path / "r4.lyrdb"))
            out_p.write_text(rdb_viol, encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        return {"ok": True}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    monkeypatch.setattr(acp_mod, "call_klink", fake_klink)

    reg = build_default_registry()
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    shared = srv._session_drc_cache

    def _run_tool(tc_id: str, name: str, args: dict[str, Any]):
        evs: list[dict[str, Any]] = []
        h = AgentHarness(
            provider=_ScriptedProvider([ProviderTurn(tool_calls=[_tc(tc_id, name, args)]), ProviderTurn(content="ok")]),
            registry=reg,
            store=srv.store,
            klink_call=fake_klink,
            emit_update=lambda u: evs.append(u),
            request_permission=lambda _p: "allow-once",
            session_state=shared,
        )
        out = h.run_turn(name, access_mode="local")
        done_ev = [u for u in evs if u.get("toolCallId") == tc_id and u.get("status") in ("completed", "failed")]
        return out, (done_ev[-1] if done_ev else {})

    # Row 1: DRC (1 viol) -> HOST manual fill (1 -> 0) -> drc_repair_plan MUST auto-refresh and return 0 candidates!
    _run_tool("d1", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "1.lyrdb")})
    assert canvas["drc_calls"] == 1
    _fill_gap("host_manual_fill")
    _, ev_p1 = _run_tool("p1", "drc_repair_plan", {"cluster_id": "C01"})
    assert canvas["drc_calls"] == 2  # Auto-refreshed!
    assert ev_p1["status"] == "failed" and "0 违例" in str(ev_p1.get("summary") or "")

    # Row 2: Now DRC=0 cached -> HOST manual undo re-opens gap (0 -> 1) -> drc_repair_plan MUST auto-refresh and restore C01!
    _pop_undo()
    assert canvas["has_gap"] is True
    _, ev_p2 = _run_tool("p2", "drc_repair_plan", {"cluster_id": "C01"})
    assert canvas["drc_calls"] == 3  # Auto-refreshed!
    assert ev_p2["status"] == "completed"

    # Row 3: Agent fills gap + DRC (0 viol) -> session/revert_turn undoes fill (0 -> 1) -> drc_repair_plan restores C01!
    out_w, _ = _run_tool("w1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 1, 10]})
    cp_w = out_w["checkpoint"]
    srv._turn_undo_stack[srv.store.project_id] = [
        {
            "turn_id": cp_w["turn_id"],
            "layout_path": str(gds),
            "cell": "TOP",
            "undo_steps": 1,
            "undo_top_label": cp_w["undo_top_label"],
            "post_geom_hash": cp_w["post_geom_hash"],
            "post_geom_complete": cp_w["post_geom_complete"],
            "force_attempted": False,
            "reverted": False,
        }
    ]
    _run_tool("d2", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})
    assert canvas["drc_calls"] == 4
    rev_res: list[dict[str, Any]] = []
    srv._send_result = lambda rid, res: rev_res.append(res)  # type: ignore[method-assign]
    srv._handle_revert_turn(1, {"turnId": cp_w["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rev_res[-1]["ok"] is True and canvas["has_gap"] is True
    _, ev_p3 = _run_tool("p3", "drc_repair_plan", {"cluster_id": "C01"})
    assert canvas["drc_calls"] == 5  # Auto-refreshed after revert_turn!
    assert ev_p3["status"] == "completed"

    # Row 4: Start clean (0 viol) -> Agent adds offending box + DRC (1 viol) -> session/revert_turn undoes box (1 -> 0) -> 0 stale candidates!
    _fill_gap("reset_clean")
    out_w2, _ = _run_tool("w2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 1, 10]})
    assert canvas["has_gap"] is True
    cp_w2 = out_w2["checkpoint"]
    srv._turn_undo_stack[srv.store.project_id] = [
        {
            "turn_id": cp_w2["turn_id"],
            "layout_path": str(gds),
            "cell": "TOP",
            "undo_steps": 1,
            "undo_top_label": cp_w2["undo_top_label"],
            "post_geom_hash": cp_w2["post_geom_hash"],
            "post_geom_complete": cp_w2["post_geom_complete"],
            "force_attempted": False,
            "reverted": False,
        }
    ]
    _run_tool("d3", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "3.lyrdb")})
    assert canvas["drc_calls"] == 6
    srv._handle_revert_turn(2, {"turnId": cp_w2["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rev_res[-1]["ok"] is True and canvas["has_gap"] is False
    _, ev_p4 = _run_tool("p4", "drc_repair_plan", {"cluster_id": "C01"})
    assert canvas["drc_calls"] == 7  # Auto-refreshed after revert_turn!
    assert ev_p4["status"] == "failed" and "0 违例" in str(ev_p4.get("summary") or "")


def test_r4_drc_summary_errors_and_klink_subcategory_ambiguity_fail_closed_while_lyrdb_counts_exact(tmp_path):
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    def _run_summary(summary: dict[str, Any]):
        ctx = ToolContext(
            klink_call=lambda m, p=None, t=10.0: (
                {"has_view": True, "cell": "TOP", "dbu": 0.001}
                if m == "layout.info"
                else {"ok": True, "rdb_summary": summary}
            ),
            active_cell="TOP",
        )
        return drc_tool.handler({"code": "input(1,0).space(2.um).output('Metal.Spacing')"}, ctx)

    # 1. Explicit error / items_error inside rdb_summary alongside total_items=0 -> MUST FAIL CLOSED!
    r_err = _run_summary({"error": "Cannot iterate categories: boom", "total_items": 0, "categories": []})
    assert r_err.ok is False and r_err.verify_status == "failed"
    r_ierr = _run_summary({"items_error": "iter failed", "total_items": 0, "categories": []})
    assert r_ierr.ok is False and r_ierr.verify_status == "failed"

    # 2. KLink 0.7.0 top-level-only summary with 0-count parent category `Metal` (NO .lyrdb, NO rdb_num_items proof):
    #    MUST NOT falsely pass as 0 violations (both empty-Metal and 1-subcat-item produce this identical JSON in KLink 0.7.0)!
    r_ambig = _run_summary({"total_items": 0, "categories": [{"name": "Metal", "description": "", "count": 0}]})
    assert r_ambig.ok is False and r_ambig.verify_status == "incomplete"
    d_ambig = json.loads(r_ambig.model_text)
    assert d_ambig["unverified_subcategories"] is True

    # 3. Recursive sub_categories in JSON summary ARE summed accurately -> 1 violation (failed)
    r_rec = _run_summary(
        {
            "total_items": 0,
            "categories": [{"name": "Metal", "count": 0, "sub_categories": [{"name": "Spacing", "count": 1}]}],
        }
    )
    assert r_rec.ok is True and r_rec.verify_status == "failed"
    assert json.loads(r_rec.model_text)["violations"] == 1

    # 4. Patched host explicitly returning `rdb_num_items: 0` with parent `Metal` -> passes cleanly!
    r_patched = _run_summary({"total_items": 0, "rdb_num_items": 0, "categories": [{"name": "Metal", "count": 0}]})
    assert r_patched.ok is True and r_patched.verify_status == "passed"

    # 5. Complete `.lyrdb` XML file paired test: empty Metal = 0 (passed), Metal.Spacing (1 item) = 1 (failed)!
    xml_empty = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>Metal</name><categories><category><name>Spacing</name></category></categories></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items/>
</report-database>"""
    xml_sub_one = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>Metal</name><categories><category><name>Spacing</name></category></categories></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>Metal.Spacing</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(1,0;1,10)</value></values></item>
  </items>
</report-database>"""

    for xml_body, expect_v, expect_st in ((xml_empty, 0, "passed"), (xml_sub_one, 1, "failed")):
        out_f = tmp_path / f"sub_{expect_v}.lyrdb"

        def _klink_xml(m, p=None, t=10.0, body=xml_body, fpath=out_f):
            if m == "layout.info":
                return {"has_view": True, "cell": "TOP", "dbu": 0.001}
            if m == "drc.run":
                target = Path((p or {}).get("output_rdb") or fpath)
                target.write_text(body, encoding="utf-8")
                return {"ok": True, "output_rdb": str(target), "rdb_summary": {"total_items": 0, "categories": [{"name": "Metal", "count": 0}]}}
            return {}

        r_xml = drc_tool.handler({"code": "input(1,0).space(2.um).output('Metal.Spacing')", "output_rdb": str(out_f)}, ToolContext(klink_call=_klink_xml, active_cell="TOP"))
        assert r_xml.ok is True and r_xml.verify_status == expect_st
        assert json.loads(r_xml.model_text)["violations"] == expect_v


# ---------------------------------------------------------------------------
# Round-5 Adversarial Red-Team Remediation Regression Suite (v0.5.6)
# Covers all 15 failing assertions across 3 groups in `docs/red-team-retest-v0.5.5.md`
# ---------------------------------------------------------------------------


def _make_stateful_klink_env(gds_path: Path, same_label: str = "klink: insert 1 mixed shapes on TOP"):
    """Stateful KLayout + pya.Manager simulator supporting multi-layer shapes, undo/redo, and failure injection."""
    state: dict[str, Any] = {
        "shapes": [],  # list of (tag, layer_str, bbox_dbu)
        "undo": [],  # list of (label, snapshot_before)
        "redo": [],  # list of (label, snapshot_after)
        "timeout_next_shape_query": False,
        "after_first_insert_hook": None,
        "insert_count": 0,
    }

    def commit_shapes(label: str, new_shapes: list[tuple[str, str, list[int]]]) -> None:
        state["undo"].append((label, list(state["shapes"])))
        state["redo"].clear()
        state["shapes"] = list(new_shapes)

    def add_box(tag: str, x_um: float, layer: str = "3/0", label: str = same_label) -> None:
        x = int(round(x_um * 1000))
        nxt = list(state["shapes"]) + [(tag, layer, [x, 0, x + 5000, 5000])]
        commit_shapes(label, nxt)

    def delete_tag(tag: str, label: str = "klink: delete 1 shapes") -> None:
        nxt = [item for item in state["shapes"] if item[0] != tag]
        commit_shapes(label, nxt)

    def native_undo() -> bool:
        if not state["undo"]:
            return False
        lbl, prev_shapes = state["undo"].pop()
        state["redo"].append((lbl, list(state["shapes"])))
        state["shapes"] = list(prev_shapes)
        return True

    def native_redo() -> bool:
        if not state["redo"]:
            return False
        lbl, next_shapes = state["redo"].pop()
        state["undo"].append((lbl, list(state["shapes"])))
        state["shapes"] = list(next_shapes)
        return True

    def status_dict() -> dict[str, Any]:
        return {
            "has_undo": bool(state["undo"]),
            "has_redo": bool(state["redo"]),
            "undo_label": state["undo"][-1][0] if state["undo"] else "",
            "redo_label": state["redo"][-1][0] if state["redo"] else "",
        }

    def fake_klink(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds_path), "cell": "TOP", "dbu": 0.001, "layers": ["1/0", "2/0", "3/0"]}
        if method == "shape.query":
            if state["timeout_next_shape_query"]:
                state["timeout_next_shape_query"] = False
                raise TimeoutError("simulated shape.query timeout")
            return {
                "shapes": [
                    {"type": "box", "layer": ly, "bbox_dbu": bb}
                    for _tag, ly, bb in state["shapes"]
                ],
                "truncated": False,
            }
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            return {"parent": params["parent"], "instances": [], "truncated": False}
        if method == "shape.insert_many":
            items = params.get("items") or []
            nxt = list(state["shapes"])
            for it in items:
                ly = f"{it.get('layer', 3)}/{it.get('datatype', 0)}"
                bb_um = it.get("bbox_um") or [0, 0, 5, 5]
                bb_dbu = [int(round(float(v) * 1000)) for v in bb_um]
                state["insert_count"] += 1
                nxt.append((f"S{state['insert_count']}", ly, bb_dbu))
            commit_shapes(same_label, nxt)
            hook = state.get("after_first_insert_hook")
            if callable(hook):
                state["after_first_insert_hook"] = None
                hook()
            return {"ok": True, "inserted": len(items)}
        if method == "edit.status":
            return status_dict()
        if method == "edit.undo":
            before = status_dict()
            native_undo()
            after = status_dict()
            return {"action": "undo", "before": before, "after": after}
        if method == "edit.redo":
            before = status_dict()
            native_redo()
            after = status_dict()
            return {"action": "redo", "before": before, "after": after}
        return {"ok": True}

    return state, fake_klink, add_box, delete_tag, native_undo, native_redo


def _push_checkpoint_to_server(srv: AcpAgentServer, cp: dict[str, Any], gds_path: Path) -> None:
    srv._turn_undo_stack.setdefault(srv.store.project_id, []).append(
        {
            "turn_id": str(cp.get("turn_id") or ""),
            "layout_path": str(cp.get("layout_path") or gds_path),
            "cell": str(cp.get("active_cell") or "TOP"),
            "undo_steps": int(cp.get("undo_steps") or 1),
            "undo_top_label": str(cp.get("undo_top_label") or ""),
            "expected_has_redo": cp.get("expected_has_redo"),
            "pre_geom_hash": str(cp.get("pre_geom_hash") or ""),
            "pre_geom_complete": bool(cp.get("pre_geom_complete", False)),
            "post_geom_hash": str(cp.get("post_geom_hash") or ""),
            "post_geom_complete": bool(cp.get("post_geom_complete", False)),
            "post_geom_incomplete": bool(cp.get("post_geom_incomplete", False)),
            "turn_contiguous": bool(cp.get("turn_contiguous", True)),
            "write_steps": [dict(ws) for ws in (cp.get("write_steps") or [])],
            "force_attempted": False,
            "reverted": False,
        }
    )


def test_r5_interleaved_manual_edit_and_midturn_undo_blocked_while_clean_multistep_passes(tmp_path, monkeypatch):
    """P0 Group 1A: A -> M -> B, A -> M -> B -> C, and pre-turn P + A -> undo A -> B must block with 0 steps popped."""
    gds = tmp_path / "r5_interleaved.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    reg = build_default_registry()

    def _run_case(
        tool_calls: list[dict[str, Any]],
        *,
        pre_box: Optional[tuple[str, float]] = None,
        mid_hook=None,
        race_hook=None,
    ):
        state, fake_klink, add_box, _del, native_undo, _redo = _make_stateful_klink_env(gds)
        if pre_box is not None:
            add_box(pre_box[0], pre_box[1], label="klink: pre-turn box")
        if race_hook is not None:
            state["after_first_insert_hook"] = lambda: race_hook(add_box, native_undo)
        monkeypatch.setattr(acp_mod, "call_klink", fake_klink)
        srv = AcpAgentServer()
        srv.store = srv.store.rebind(str(gds))
        neg_feedback_calls: list[str] = []
        monkeypatch.setattr(srv.memory, "mark_last_episode_undone", lambda pid, turn_id="": neg_feedback_calls.append(turn_id))
        replies: list[dict[str, Any]] = []
        srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

        turns = [ProviderTurn(tool_calls=[tc]) for tc in tool_calls] + [ProviderTurn(content="done")]

        class _HookedProvider(_ScriptedProvider):
            def __init__(self, t):
                super().__init__(t)
                self._round = 0

            def stream_turn(self, messages, **kwargs):
                self._round += 1
                if self._round == 2 and mid_hook is not None:
                    mid_hook(add_box, native_undo)
                return super().stream_turn(messages, **kwargs)

        h = AgentHarness(
            provider=_HookedProvider(turns),
            registry=reg,
            store=srv.store,
            klink_call=fake_klink,
            emit_update=lambda _u: None,
            request_permission=lambda _p: "allow-once",
            session_state=srv._session_drc_cache,
        )
        out = h.run_turn("draw batch", access_mode="local")
        cp = out["checkpoint"]
        _push_checkpoint_to_server(srv, cp, gds)
        return srv, state, cp, replies, neg_feedback_calls

    # 1A-1: Single turn A -> Manual M -> B (2 agent writes, M interleaved between A and B)
    srv1, st1, cp1, rep1, fb1 = _run_case(
        [
            _tc("a1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]}),
            _tc("b1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [20, 0, 25, 5]}),
        ],
        mid_hook=lambda add_box, _undo: add_box("MANUAL_M", 10.0, label="GUI manual box M"),
    )
    assert cp1["turn_contiguous"] is False
    assert [t for t, _, _ in st1["shapes"]] == ["S1", "MANUAL_M", "S2"]
    srv1._handle_revert_turn(1, {"turnId": cp1["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep1[-1]["ok"] is False and rep1[-1]["status"] == "blocked_interleaved_edit"
    assert rep1[-1]["undone"] == 0 and rep1[-1]["requiresConfirm"] is True
    assert rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert [t for t, _, _ in st1["shapes"]] == ["S1", "MANUAL_M", "S2"]  # M, A, B ALL preserved!
    assert fb1 == []

    # Even if user explicitly confirms force=True, it must NOT mark turn reverted or record negative feedback!
    srv1._handle_revert_turn(2, {"turnId": cp1["turn_id"], "steps": 2, "layoutPath": str(gds), "force": True})
    assert rep1[-1]["status"] == "forced_unverified" and rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert fb1 == []

    # 1A-2: Single turn A -> Manual M -> B -> C (3 agent writes)
    srv2, st2, cp2, rep2, fb2 = _run_case(
        [
            _tc("a2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]}),
            _tc("b2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [20, 0, 25, 5]}),
            _tc("c2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [30, 0, 35, 5]}),
        ],
        mid_hook=lambda add_box, _undo: add_box("MANUAL_M", 10.0, label="GUI manual box M"),
    )
    assert cp2["turn_contiguous"] is False
    srv2._handle_revert_turn(1, {"turnId": cp2["turn_id"], "steps": 3, "layoutPath": str(gds)})
    assert rep2[-1]["ok"] is False and rep2[-1]["status"] == "blocked_interleaved_edit" and rep2[-1]["undone"] == 0
    assert [t for t, _, _ in st2["shapes"]] == ["S1", "MANUAL_M", "S2", "S3"]
    assert fb2 == []

    # 1A-3: Pre-turn KLink graphic P -> turn writes A -> host externally undoes A -> turn writes B
    srv3, st3, cp3, rep3, fb3 = _run_case(
        [
            _tc("a3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]}),
            _tc("b3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [20, 0, 25, 5]}),
        ],
        pre_box=("PRE_P", 0.0),
        mid_hook=lambda _add, undo: undo(),
    )
    assert cp3["turn_contiguous"] is False
    assert [t for t, _, _ in st3["shapes"]] == ["PRE_P", "S2"]
    srv3._handle_revert_turn(1, {"turnId": cp3["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep3[-1]["ok"] is False and rep3[-1]["status"] == "blocked_interleaved_edit" and rep3[-1]["undone"] == 0
    assert [t for t, _, _ in st3["shapes"]] == ["PRE_P", "S2"]  # Pre-turn graphic P preserved!
    assert fb3 == []

    # 1A-4 (sub-millisecond race window): M injected immediately after shape.insert_many BEFORE post_step_fp runs!
    # Even then, step-by-step post-undo pre_geom_hash check catches `{A} != {}` and auto-redoes BOTH B and M!
    srv_r, st_r, cp_r, rep_r, fb_r = _run_case(
        [
            _tc("ar", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]}),
            _tc("br", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [20, 0, 25, 5]}),
        ],
        race_hook=lambda add_box, _undo: add_box("RACE_M", 10.0, label="GUI manual race M"),
    )
    srv_r._handle_revert_turn(1, {"turnId": cp_r["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep_r[-1]["ok"] is False and rep_r[-1]["status"] == "blocked_transaction_mismatch"
    assert rep_r[-1]["undone"] == 0 and rep_r[-1]["restoredViaRedo"] is True
    assert [t for t, _, _ in st_r["shapes"]] == ["S1", "RACE_M", "S2"]  # ALL preserved!
    assert fb_r == []

    # Control: Uninterrupted 2-step turn A -> B reverts cleanly in 2 verified steps!
    srv4, st4, cp4, rep4, fb4 = _run_case(
        [
            _tc("a4", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]}),
            _tc("b4", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]}),
        ],
    )
    assert cp4["turn_contiguous"] is True and len(cp4["write_steps"]) == 2
    srv4._handle_revert_turn(1, {"turnId": cp4["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep4[-1]["ok"] is True and rep4[-1]["status"] == "completed" and rep4[-1]["undone"] == 2
    assert rep4[-1]["stackVerified"] is True and rep4[-1]["turnReverted"] is True
    assert st4["shapes"] == []
    assert fb4 == [cp4["turn_id"]]


def test_r5_same_canvas_reordered_transactions_and_readback_timeout_blocked_with_auto_redo(tmp_path, monkeypatch):
    """P0 Group 1B & 1C: Identical final canvas with reordered stack + shape.query timeout fail closed with 0 shapes lost."""
    gds = tmp_path / "r5_reorder.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    reg = build_default_registry()

    def _run_two_turns(layer_a: str, bbox_a: list[float], layer_b: str, bbox_b: list[float]):
        state, fake_klink, add_box, delete_tag, native_undo, native_redo = _make_stateful_klink_env(gds)
        monkeypatch.setattr(acp_mod, "call_klink", fake_klink)
        srv = AcpAgentServer()
        srv.store = srv.store.rebind(str(gds))
        fb_calls: list[str] = []
        monkeypatch.setattr(srv.memory, "mark_last_episode_undone", lambda pid, turn_id="": fb_calls.append(turn_id))
        replies: list[dict[str, Any]] = []
        srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

        def _one_turn(tc_id: str, layer: str, bbox: list[float]) -> dict[str, Any]:
            h = AgentHarness(
                provider=_ScriptedProvider(
                    [
                        ProviderTurn(tool_calls=[_tc(tc_id, "draw_shapes", {"cell": "TOP", "layer": layer, "bbox_um": bbox})]),
                        ProviderTurn(content="ok"),
                    ]
                ),
                registry=reg,
                store=srv.store,
                klink_call=fake_klink,
                emit_update=lambda _u: None,
                request_permission=lambda _p: "allow-once",
                session_state=srv._session_drc_cache,
            )
            out = h.run_turn("draw", access_mode="local")
            cp = out["checkpoint"]
            _push_checkpoint_to_server(srv, cp, gds)
            return cp

        cp_a = _one_turn("ta", layer_a, bbox_a)
        cp_b = _one_turn("tb", layer_b, bbox_b)
        return srv, state, cp_a, cp_b, replies, fb_calls, add_box, delete_tag, native_undo, native_redo

    # 1B-1: A, B written -> delete A -> redraw A at exact same coordinates -> click B!
    srv1, st1, cp_a1, cp_b1, rep1, fb1, add_box1, del1, _u1, _r1 = _run_two_turns("3/0", [0, 0, 5, 5], "3/0", [10, 0, 15, 5])
    del1("S1")
    add_box1("REDRAW_A", 0.0, layer="3/0")
    assert sorted([(ly, bb) for _, ly, bb in st1["shapes"]]) == [("3/0", [0, 0, 5000, 5000]), ("3/0", [10000, 0, 15000, 5000])]
    srv1._handle_revert_turn(1, {"turnId": cp_b1["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep1[-1]["ok"] is False and rep1[-1]["status"] == "blocked_transaction_mismatch"
    assert rep1[-1]["undone"] == 0 and rep1[-1]["restoredViaRedo"] is True
    assert rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert [t for t, _, _ in st1["shapes"]] == ["S2", "REDRAW_A"]  # BOTH B and redrawn A preserved!
    assert fb1 == []
    # Even explicit force=True afterwards must stay unverified (never falsely mark B reverted or trigger feedback)
    srv1._handle_revert_turn(2, {"turnId": cp_b1["turn_id"], "steps": 1, "layoutPath": str(gds), "force": True})
    assert rep1[-1]["status"] == "forced_unverified" and rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert fb1 == []

    # 1B-2: Cross-layer same position (A on 1/0, B on 2/0 at [0,0,5,5]) -> delete A -> redraw A -> click B!
    srv2, st2, _a2, cp_b2, rep2, fb2, add_box2, del2, _u2, _r2 = _run_two_turns("1/0", [0, 0, 5, 5], "2/0", [0, 0, 5, 5])
    del2("S1")
    add_box2("REDRAW_A1", 0.0, layer="1/0")
    srv2._handle_revert_turn(1, {"turnId": cp_b2["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep2[-1]["ok"] is False and rep2[-1]["status"] == "blocked_transaction_mismatch"
    assert rep2[-1]["undone"] == 0 and rep2[-1]["restoredViaRedo"] is True
    assert [t for t, _, _ in st2["shapes"]] == ["S2", "REDRAW_A1"]
    assert fb2 == []

    # 1B-3: Undo 2 steps -> redraw B then A (stack [B, A], identical final canvas {A, B}) -> click B!
    srv3, st3, _a3, cp_b3, rep3, fb3, add_box3, _d3, undo3, _r3 = _run_two_turns("3/0", [0, 0, 5, 5], "3/0", [10, 0, 15, 5])
    undo3()
    undo3()
    assert st3["shapes"] == []
    add_box3("RE_B", 10.0, layer="3/0")
    add_box3("RE_A", 0.0, layer="3/0")
    srv3._handle_revert_turn(1, {"turnId": cp_b3["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep3[-1]["ok"] is False and rep3[-1]["status"] == "blocked_transaction_mismatch"
    assert rep3[-1]["undone"] == 0 and rep3[-1]["restoredViaRedo"] is True
    assert [t for t, _, _ in st3["shapes"]] == ["RE_B", "RE_A"]  # Neither A nor B removed!
    assert fb3 == []

    # 1C: Native undo B (leaving A with identical label) + shape.query timeout right before revert -> MUST FAIL CLOSED!
    srv4, st4, _a4, cp_b4, rep4, fb4, _add4, _d4, undo4, _r4 = _run_two_turns("3/0", [0, 0, 5, 5], "3/0", [10, 0, 15, 5])
    undo4()
    assert [t for t, _, _ in st4["shapes"]] == ["S1"]
    st4["timeout_next_shape_query"] = True
    srv4._handle_revert_turn(1, {"turnId": cp_b4["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep4[-1]["ok"] is False and rep4[-1]["status"] == "blocked_unverified_stack"
    assert rep4[-1]["undone"] == 0 and rep4[-1]["requiresConfirm"] is True
    assert rep4[-1]["stackVerified"] is False and rep4[-1]["turnReverted"] is False
    assert [t for t, _, _ in st4["shapes"]] == ["S1"]  # A preserved!
    assert fb4 == []

    # Controls: Cross-layer same-position normal revert + native undo/redo B then click B both pass cleanly!
    srv5, st5, cp_a5, cp_b5, rep5, fb5, _add5, _d5, undo5, redo5 = _run_two_turns("1/0", [0, 0, 5, 5], "2/0", [0, 0, 5, 5])
    undo5()
    redo5()
    srv5._handle_revert_turn(1, {"turnId": cp_b5["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep5[-1]["ok"] is True and rep5[-1]["status"] == "completed" and rep5[-1]["turnReverted"] is True
    assert [ly for _, ly, _ in st5["shapes"]] == ["1/0"]
    srv5._handle_revert_turn(2, {"turnId": cp_a5["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep5[-1]["ok"] is True and rep5[-1]["status"] == "completed" and rep5[-1]["turnReverted"] is True
    assert st5["shapes"] == []
    assert fb5 == [cp_b5["turn_id"], cp_a5["turn_id"]]


def test_r5_hierarchical_layout_drc_cache_invalidation_and_instance_query_parent_guard(tmp_path, monkeypatch):
    """P1 Group 2: Recursive sub-cell fingerprint invalidates TOP DRC cache on SUB edit/undo/redo + KLink `parent` guard."""
    gds = tmp_path / "r5_hier.gds"
    gds.write_bytes(b"")
    rdb_viol = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(0.02,0;0.02,10)</value></values></item>
  </items>
</report-database>"""

    # TOP has 0 direct shapes and 1 instance of SUB whose outer bbox stays [-1000, 0, 1020, 10000] throughout!
    hier_state: dict[str, Any] = {
        "has_gap": True,
        "sub_shapes": [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]],
        "drc_calls": 0,
        "fail_instance_query": False,
        "instance_query_parents": [],
    }

    def fake_klink(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            cell = params.get("cell")
            if cell == "TOP":
                return {"shapes": [], "truncated": False}
            if cell == "SUB":
                return {
                    "shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": b} for b in hier_state["sub_shapes"]],
                    "truncated": False,
                }
            return {"shapes": [], "truncated": False}
        if method == "instance.query":
            # Enforce real KLink 0.7.0 `instance_m.py` contract: `parent` is REQUIRED!
            if "parent" not in params:
                raise KeyError("parent")
            if hier_state["fail_instance_query"]:
                raise RuntimeError("simulated instance.query failure")
            parent = params["parent"]
            hier_state["instance_query_parents"].append(parent)
            if parent == "TOP":
                return {
                    "parent": "TOP",
                    "instances": [
                        {
                            "child": "SUB",
                            "bbox_dbu": [-1000, 0, 1020, 10000],
                            "trans": {"disp_dbu": [0, 0], "rot": 0, "mirror": False, "mag": 1.0},
                        }
                    ],
                    "truncated": False,
                }
            return {"parent": parent, "instances": [], "truncated": False}
        if method == "edit.status":
            # Simulate constant edit.status (e.g. non-label-changing or cleared) so cache MUST rely on recursive geometry!
            return {"has_undo": True, "has_redo": False, "undo_label": "SUB edit", "redo_label": ""}
        if method == "drc.run":
            hier_state["drc_calls"] += 1
            if not hier_state["has_gap"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            out_p = Path(params.get("output_rdb") or (tmp_path / f"hier_{hier_state['drc_calls']}.lyrdb"))
            out_p.write_text(rdb_viol, encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        return {"ok": True}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    from agent_core.tools.verify import capture_cell_geometry_fingerprint

    # Fingerprint of TOP MUST traverse SUB and change when SUB's inner metal changes (even with identical outer bbox!)
    fp_gap = capture_cell_geometry_fingerprint(fake_klink, "TOP")
    assert fp_gap["available"] is True and fp_gap["complete"] is True and fp_gap["cells_visited"] == 2
    assert "TOP" in hier_state["instance_query_parents"] and "SUB" in hier_state["instance_query_parents"]

    reg = build_default_registry()
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    shared = srv._session_drc_cache

    def _run_tool(tc_id: str, name: str, args: dict[str, Any]):
        evs: list[dict[str, Any]] = []
        h = AgentHarness(
            provider=_ScriptedProvider([ProviderTurn(tool_calls=[_tc(tc_id, name, args)]), ProviderTurn(content="ok")]),
            registry=reg,
            store=srv.store,
            klink_call=fake_klink,
            emit_update=lambda u: evs.append(u),
            request_permission=lambda _p: "allow-once",
            session_state=shared,
        )
        h.run_turn(name, access_mode="local")
        done_ev = [u for u in evs if u.get("toolCallId") == tc_id and u.get("status") in ("completed", "failed")]
        return done_ev[-1] if done_ev else {}

    # Step 20: Initial DRC on TOP sees 1 violation inside SUB
    ev_d1 = _run_tool("d1", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "h1.lyrdb")})
    assert hier_state["drc_calls"] == 1 and ev_d1["status"] == "completed"

    # Step 21: drc_repair_plan on TOP MUST return 0 top-level candidates and tell designer to enter SUB!
    ev_p21 = _run_tool("p21", "drc_repair_plan", {"cluster_id": "C01"})
    assert ev_p21["status"] == "failed" and "SUB" in str(ev_p21.get("summary") or "")
    assert hier_state["drc_calls"] == 1  # Still valid cache before edit

    # Step 22: Fill SUB gap (keeping SUB outer bbox identical!) -> MUST invalidate TOP DRC cache & auto-refresh!
    hier_state["sub_shapes"] = [[-1000, 0, 1020, 10000]]
    hier_state["has_gap"] = False
    ev_p22 = _run_tool("p22", "drc_repair_plan", {"cluster_id": "C01"})
    assert hier_state["drc_calls"] == 2
    assert ev_p22["status"] == "failed" and "0 违例" in str(ev_p22.get("summary") or "")

    # Step 33: Undo in SUB (re-opens gap) -> MUST invalidate TOP DRC cache & auto-refresh (still blocks TOP patching -> SUB)!
    hier_state["sub_shapes"] = [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]]
    hier_state["has_gap"] = True
    ev_p33 = _run_tool("p33", "drc_repair_plan", {"cluster_id": "C01"})
    assert hier_state["drc_calls"] == 3
    assert ev_p33["status"] == "failed" and "SUB" in str(ev_p33.get("summary") or "")

    # Step 36: Redo in SUB (gap disappears again) -> MUST invalidate TOP DRC cache & auto-refresh to 0 violations!
    hier_state["sub_shapes"] = [[-1000, 0, 1020, 10000]]
    hier_state["has_gap"] = False
    ev_p36 = _run_tool("p36", "drc_repair_plan", {"cluster_id": "C01"})
    assert hier_state["drc_calls"] == 4
    assert ev_p36["status"] == "failed" and "0 违例" in str(ev_p36.get("summary") or "")

    # Honesty check: when instance.query fails, fingerprint MUST be `complete=False` and drc_repair_plan MUST fail closed!
    hier_state["fail_instance_query"] = True
    fp_fail = capture_cell_geometry_fingerprint(fake_klink, "TOP")
    assert fp_fail["available"] is True and fp_fail["complete"] is False and fp_fail["instance_query_failed"] is True
    hier_state["has_gap"] = True
    ev_d_fail = _run_tool("d_fail", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "h_fail.lyrdb")})
    assert ev_d_fail["status"] == "completed"
    # Even without editing, incomplete fingerprint forces re-check AND instance.query failure refuses blind top-level patches!
    ev_p_fail = _run_tool("p_fail", "drc_repair_plan", {"cluster_id": "C01"})
    assert ev_p_fail["status"] == "failed" and "instance.query" in str(ev_p_fail.get("summary") or "")


def test_r5_drc_summary_parent_child_lower_bound_per_branch_coverage_strict_bool_and_rdb_num_items(tmp_path):
    """P1 Group 3: All 5 Round-5 DRC summary counting edge cases."""
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    def _run_summary(summary: dict[str, Any]):
        ctx = ToolContext(
            klink_call=lambda m, p=None, t=10.0: (
                {"has_view": True, "cell": "TOP", "dbu": 0.001}
                if m == "layout.info"
                else {"ok": True, "rdb_summary": summary}
            ),
            active_cell="TOP",
        )
        return drc_tool.handler({"code": "input(1,0).space(2.um).output('Metal')"}, ctx)

    # 1 & 2. Parent(1) + Child(1): KLink JSON-only summary & full paths produce total_items=1, categories=[{Metal, 1}].
    #        Must report verify_status="failed", violations=1, AND explicitly flag lower-bound / unverified subcategories!
    for payload in (
        {"total_items": 1, "categories": [{"name": "Metal", "count": 1}]},
        {
            "total_items": 1,
            "categories": [{"name": "Metal", "count": 1}],
            "items": [{"category": "Metal", "cell": "TOP", "text": "edge-pair: (0,0;0,5)/(1,0;1,5)"}],
        },
    ):
        r_lb = _run_summary(payload)
        assert r_lb.ok is True and r_lb.verify_status == "failed"
        d_lb = json.loads(r_lb.model_text)
        assert d_lb["violations"] == 1
        assert d_lb["count_complete"] is False
        assert d_lb["count_is_lower_bound"] is True
        assert d_lb["unverified_subcategories"] is True
        assert "至少 1 项" in r_lb.ui_summary and "总数待核实" in r_lb.ui_summary

    # Complete .lyrdb XML with BOTH parent Metal (1 item) and child Metal.Spacing (1 item) reads exact 2 (count_complete=True)!
    xml_both = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>Metal</name><categories><category><name>Spacing</name></category></categories></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>Metal</category><cell>TOP</cell><values><value>box: (0,0;1,1)</value></values></item>
    <item><category>Metal.Spacing</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,5)/(1,0;1,5)</value></values></item>
  </items>
</report-database>"""
    out_xml = tmp_path / "parent_and_child.lyrdb"

    def _klink_both(m, p=None, t=10.0):
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if m == "drc.run":
            target = Path((p or {}).get("output_rdb") or out_xml)
            target.write_text(xml_both, encoding="utf-8")
            return {"ok": True, "output_rdb": str(target), "rdb_summary": {"total_items": 1, "categories": [{"name": "Metal", "count": 1}]}}
        return {}

    r_xml = drc_tool.handler({"code": "input(1,0).space(2.um).output('Metal.Spacing')", "output_rdb": str(out_xml)}, ToolContext(klink_call=_klink_both, active_cell="TOP"))
    assert r_xml.ok is True and r_xml.verify_status == "failed"
    d_xml = json.loads(r_xml.model_text)
    assert d_xml["violations"] == 2 and d_xml["count_complete"] is True and d_xml["count_is_lower_bound"] is False

    # 3. Two zero-count categories where ONLY ONE declares `children: []` and the other has unknown branch -> FAIL CLOSED!
    r_partial_branch = _run_summary(
        {"total_items": 0, "categories": [{"name": "A", "count": 0, "children": []}, {"name": "B", "count": 0}]}
    )
    assert r_partial_branch.ok is False and r_partial_branch.verify_status == "incomplete"
    assert json.loads(r_partial_branch.model_text)["unverified_subcategories"] is True

    # Control: Both branches explicitly declare `children: []` -> passes cleanly as 0 violations!
    r_all_branches = _run_summary(
        {"total_items": 0, "categories": [{"name": "A", "count": 0, "children": []}, {"name": "B", "count": 0, "children": []}]}
    )
    assert r_all_branches.ok is True and r_all_branches.verify_status == "passed"

    # Deep unchecked grandchild (`A` has `children: [A1]`, `A1` lacks `children`) -> FAIL CLOSED!
    r_deep_unchecked = _run_summary(
        {"total_items": 0, "categories": [{"name": "A", "count": 0, "children": [{"name": "A1", "count": 0}]}]}
    )
    assert r_deep_unchecked.ok is False and r_deep_unchecked.verify_status == "incomplete"

    # 4. `subcategories_checked: "false"` (non-boolean string!) -> MUST FAIL CLOSED!
    r_str_false = _run_summary(
        {"total_items": 0, "subcategories_checked": "false", "categories": [{"name": "Metal", "count": 0}]}
    )
    assert r_str_false.ok is False and r_str_false.verify_status == "incomplete"
    assert json.loads(r_str_false.model_text)["unverified_subcategories"] is True

    # Control: strict boolean True passes
    r_bool_true = _run_summary(
        {"total_items": 0, "subcategories_checked": True, "categories": [{"name": "Metal", "count": 0}]}
    )
    assert r_bool_true.ok is True and r_bool_true.verify_status == "passed"

    # 5. `rdb_num_items=2` with `categories=[{"name": "Metal", "count": 1}]` and NO `total_items` -> MUST report 2!
    r_num_items = _run_summary({"rdb_num_items": 2, "categories": [{"name": "Metal", "count": 1}]})
    assert r_num_items.ok is True and r_num_items.verify_status == "failed"
    d_ni = json.loads(r_num_items.model_text)
    assert d_ni["violations"] == 2 and d_ni["count_complete"] is True and d_ni["count_is_lower_bound"] is False


# ---------------------------------------------------------------------------
# Round-6 Adversarial Red-Team Remediation Regression Suite (v0.5.7)
# Covers all 12 failing checks + Qt cluster card check in `docs/red-team-retest-v0.5.6.md`
# ---------------------------------------------------------------------------


def test_r6_prewrite_timeout_blocks_delete_redraw_misundo_and_manual_then_undo_passes(tmp_path, monkeypatch):
    """P0: Pre-write shape.query timeout before B + delete/redraw A must fail closed; manual_then_undo stays clean."""
    gds = tmp_path / "r6_prewrite_timeout.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    reg = build_default_registry()

    # 1. P0 attack: Turn A clean, Turn B pre-write shape.query times out (post-write succeeds),
    #    then delete A + redraw A at exact original coordinates with SAME_LBL -> click B MUST NOT delete A!
    st1, fk1, add1, del1, _u1, _r1 = _make_stateful_klink_env(gds)
    monkeypatch.setattr(acp_mod, "call_klink", fk1)
    srv1 = AcpAgentServer()
    srv1.store = srv1.store.rebind(str(gds))
    fb1: list[str] = []
    monkeypatch.setattr(srv1.memory, "mark_last_episode_undone", lambda pid, turn_id="": fb1.append(turn_id))
    rep1: list[dict[str, Any]] = []
    srv1._send_result = lambda rid, res: rep1.append(res)  # type: ignore[method-assign]

    def _run_draw(srv, fk, tc_id: str, bbox: list[float]) -> dict[str, Any]:
        h = AgentHarness(
            provider=_ScriptedProvider(
                [
                    ProviderTurn(tool_calls=[_tc(tc_id, "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": bbox})]),
                    ProviderTurn(content="ok"),
                ]
            ),
            registry=reg,
            store=srv.store,
            klink_call=fk,
            emit_update=lambda _u: None,
            request_permission=lambda _p: "allow-once",
            session_state=srv._session_drc_cache,
        )
        cp = h.run_turn("draw", access_mode="local")["checkpoint"]
        _push_checkpoint_to_server(srv, cp, gds)
        return cp

    _run_draw(srv1, fk1, "a1", [0, 0, 5, 5])
    # Inject timeout RIGHT BEFORE writing B!
    st1["timeout_next_shape_query"] = True
    cp_b = _run_draw(srv1, fk1, "b1", [10, 0, 15, 5])
    assert cp_b["pre_geom_complete"] is False and cp_b["post_geom_complete"] is True
    assert cp_b["write_steps"][0]["pre_geom_error"] is True

    # Delete A, then redraw A at [0,0,5,5] with SAME_LBL
    del1("S1")
    add1("REDRAW_A", 0.0, layer="3/0")
    assert [t for t, _, _ in st1["shapes"]] == ["S2", "REDRAW_A"]

    srv1._handle_revert_turn(1, {"turnId": cp_b["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep1[-1]["ok"] is False and rep1[-1]["status"] == "blocked_unverified_stack"
    assert rep1[-1]["undone"] == 0 and rep1[-1]["requiresConfirm"] is True
    assert rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert [t for t, _, _ in st1["shapes"]] == ["S2", "REDRAW_A"]  # Neither A nor B deleted!
    assert fb1 == []

    # Even if user clicks Yes (`force=True`), MUST stay forced_unverified with 0 negative feedback!
    srv1._handle_revert_turn(2, {"turnId": cp_b["turn_id"], "steps": 1, "layoutPath": str(gds), "force": True})
    assert rep1[-1]["status"] == "forced_unverified" and rep1[-1]["stackVerified"] is False and rep1[-1]["turnReverted"] is False
    assert fb1 == []

    # 2. Control (`manual_then_undo`): A -> Manual M -> immediate Undo M -> B in one turn -> stack is cleanly [A, B]!
    st2, fk2, add2, _d2, undo2, _r2 = _make_stateful_klink_env(gds)
    monkeypatch.setattr(acp_mod, "call_klink", fk2)
    srv2 = AcpAgentServer()
    srv2.store = srv2.store.rebind(str(gds))
    rep2: list[dict[str, Any]] = []
    srv2._send_result = lambda rid, res: rep2.append(res)  # type: ignore[method-assign]

    class _ManualThenUndoProvider(_ScriptedProvider):
        def __init__(self, turns):
            super().__init__(turns)
            self._r = 0

        def stream_turn(self, messages, **kwargs):
            self._r += 1
            if self._r == 2:
                add2("SLIP_M", 30.0, label="Manual slip M")
                undo2()
            return super().stream_turn(messages, **kwargs)

    out_m = AgentHarness(
        provider=_ManualThenUndoProvider(
            [
                ProviderTurn(tool_calls=[_tc("ma", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})]),
                ProviderTurn(tool_calls=[_tc("mb", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})]),
                ProviderTurn(content="done"),
            ]
        ),
        registry=reg,
        store=srv2.store,
        klink_call=fk2,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=srv2._session_drc_cache,
    ).run_turn("draw two", access_mode="local")
    cp_m = out_m["checkpoint"]
    assert cp_m["turn_contiguous"] is True
    _push_checkpoint_to_server(srv2, cp_m, gds)
    srv2._handle_revert_turn(1, {"turnId": cp_m["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep2[-1]["ok"] is True and rep2[-1]["status"] == "completed" and rep2[-1]["undone"] == 2
    assert st2["shapes"] == []


def test_r6_partial_undo_timeout_and_auto_redo_failure_messages_match_actual_canvas(tmp_path, monkeypatch):
    """P1: (A) 2nd edit.undo timeout must report cumulative 1/2 progress; (B) edit.redo timeout must never claim restored."""
    gds = tmp_path / "r6_timeout_msgs.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    reg = build_default_registry()

    # Case A: 2-step turn -> 2nd edit.undo raises TimeoutError after 1st already popped B!
    st_a, base_fk_a, _add_a, _del_a, _u_a, _r_a = _make_stateful_klink_env(gds)
    undo_calls = [0]

    def fk_a(method: str, params=None, timeout: float = 10.0):
        if method == "edit.undo":
            undo_calls[0] += 1
            if undo_calls[0] == 2:
                raise TimeoutError("simulated 2nd edit.undo timeout")
        return base_fk_a(method, params, timeout)

    monkeypatch.setattr(acp_mod, "call_klink", fk_a)
    srv_a = AcpAgentServer()
    srv_a.store = srv_a.store.rebind(str(gds))
    rep_a: list[dict[str, Any]] = []
    srv_a._send_result = lambda rid, res: rep_a.append(res)  # type: ignore[method-assign]

    cp_2 = AgentHarness(
        provider=_ScriptedProvider(
            [
                ProviderTurn(tool_calls=[_tc("u1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})]),
                ProviderTurn(tool_calls=[_tc("u2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})]),
                ProviderTurn(content="done"),
            ]
        ),
        registry=reg,
        store=srv_a.store,
        klink_call=fk_a,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=srv_a._session_drc_cache,
    ).run_turn("two steps", access_mode="local")["checkpoint"]
    _push_checkpoint_to_server(srv_a, cp_2, gds)

    srv_a._handle_revert_turn(1, {"turnId": cp_2["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep_a[-1]["ok"] is False and rep_a[-1]["status"] == "timeout"
    assert rep_a[-1]["undone"] == 1 and rep_a[-1]["requested"] == 2
    assert "1/2" in str(rep_a[-1].get("error") or "")
    assert "超时" in str(rep_a[-1].get("error") or "")
    assert len(st_a["shapes"]) == 1  # B removed, A remains

    # Case B: Mismatch detected -> edit.redo raises TimeoutError -> error MUST NOT contradictorily claim restored/0 undone!
    st_b, base_fk_b, add_b, del_b, _u_b, _r_b = _make_stateful_klink_env(gds)
    fail_redo = [False]

    def fk_b(method: str, params=None, timeout: float = 10.0):
        if method == "edit.redo" and fail_redo[0]:
            raise TimeoutError("simulated edit.redo timeout")
        return base_fk_b(method, params, timeout)

    monkeypatch.setattr(acp_mod, "call_klink", fk_b)
    srv_b = AcpAgentServer()
    srv_b.store = srv_b.store.rebind(str(gds))
    rep_b: list[dict[str, Any]] = []
    srv_b._send_result = lambda rid, res: rep_b.append(res)  # type: ignore[method-assign]

    for tid, bb in (("rb1", [0, 0, 5, 5]), ("rb2", [10, 0, 15, 5])):
        cp_x = AgentHarness(
            provider=_ScriptedProvider(
                [
                    ProviderTurn(tool_calls=[_tc(tid, "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": bb})]),
                    ProviderTurn(content="ok"),
                ]
            ),
            registry=reg,
            store=srv_b.store,
            klink_call=fk_b,
            emit_update=lambda _u: None,
            request_permission=lambda _p: "allow-once",
            session_state=srv_b._session_drc_cache,
        ).run_turn("draw", access_mode="local")["checkpoint"]
        _push_checkpoint_to_server(srv_b, cp_x, gds)
        cp_last = cp_x

    del_b("S1")
    add_b("REDRAW_A", 0.0, layer="3/0")
    fail_redo[0] = True
    srv_b._handle_revert_turn(1, {"turnId": cp_last["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep_b[-1]["ok"] is False and rep_b[-1]["status"] == "recovery_failed"
    assert rep_b[-1]["restoredViaRedo"] is False and rep_b[-1]["undone"] == 1
    err_b = str(rep_b[-1].get("error") or "")
    assert "恢复原状" not in err_b and "净撤回 0 步" not in err_b
    assert "自动重做恢复失败" in err_b and "净撤回 1 步" in err_b
    assert len(st_b["shapes"]) == 1  # Honest match with actual canvas (1 shape missing)


def test_r6_same_turn_manual_edit_after_drc_refreshes_immediately_and_does_not_poison_next_turn(tmp_path, monkeypatch):
    """P1: Manual fill (1->0) or manual undo (0->1) BETWEEN drc_run and drc_repair_plan in the SAME turn must auto-refresh."""
    gds = tmp_path / "r6_same_turn_drc.gds"
    gds.write_bytes(b"")
    rdb_viol = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>
  <cells><cell><name>TOP</name></cell></cells>
  <items>
    <item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)/(0.02,0;0.02,10)</value></values></item>
  </items>
</report-database>"""

    canvas: dict[str, Any] = {
        "has_gap": True,
        "shapes": [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]],
        "drc_calls": 0,
        "edit_seq": 0,
    }

    def _set_gap(has_gap: bool) -> None:
        canvas["has_gap"] = has_gap
        canvas["edit_seq"] += 1
        canvas["shapes"] = (
            [[-1000, 0, 0, 10000], [20, 0, 1020, 10000]] if has_gap else [[-1000, 0, 1020, 10000]]
        )

    def fk(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": b} for b in canvas["shapes"]], "truncated": False}
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            return {"parent": params["parent"], "instances": [], "truncated": False}
        if method == "edit.status":
            return {"has_undo": canvas["edit_seq"] > 0, "has_redo": False, "undo_label": f"seq_{canvas['edit_seq']}", "redo_label": ""}
        if method == "drc.run":
            canvas["drc_calls"] += 1
            if not canvas["has_gap"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            out_p = Path(params.get("output_rdb") or (tmp_path / f"st_{canvas['drc_calls']}.lyrdb"))
            out_p.write_text(rdb_viol, encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        return {"ok": True}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    reg = build_default_registry()
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    shared = srv._session_drc_cache

    def _run_seq(tool_list: list[dict[str, Any]], *, hook_before_round2=None):
        evs: list[dict[str, Any]] = []

        class _HProv(_ScriptedProvider):
            def __init__(self, turns):
                super().__init__(turns)
                self._r = 0

            def stream_turn(self, messages, **kwargs):
                self._r += 1
                if self._r == 2 and hook_before_round2 is not None:
                    hook_before_round2()
                return super().stream_turn(messages, **kwargs)

        AgentHarness(
            provider=_HProv([ProviderTurn(tool_calls=[t]) for t in tool_list] + [ProviderTurn(content="ok")]),
            registry=reg,
            store=srv.store,
            klink_call=fk,
            emit_update=lambda u: evs.append(u),
            request_permission=lambda _p: "allow-once",
            session_state=shared,
        ).run_turn("seq", access_mode="local")
        return evs

    # Direction 1 (1 -> 0): Same-turn drc_run(1 viol) -> host manual fill -> SAME-TURN drc_repair_plan!
    evs1 = _run_seq(
        [
            _tc("d1", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "d1.lyrdb")}),
            _tc("p1", "drc_repair_plan", {"cluster_id": "C01"}),
        ],
        hook_before_round2=lambda: _set_gap(False),
    )
    p1_done = [u for u in evs1 if u.get("toolCallId") == "p1" and u.get("status") in ("completed", "failed")][-1]
    assert canvas["drc_calls"] == 2  # Auto-refreshed INSIDE the same turn!
    assert p1_done["status"] == "failed" and "0 违例" in str(p1_done.get("summary") or "")

    # Next turn drc_repair_plan MUST NOT see stale 1-viol candidates either!
    evs1_next = _run_seq([_tc("p1_next", "drc_repair_plan", {"cluster_id": "C01"})])
    p1_next_done = [u for u in evs1_next if u.get("toolCallId") == "p1_next" and u.get("status") in ("completed", "failed")][-1]
    assert p1_next_done["status"] == "failed"

    # Direction 2 (0 -> 1): Same-turn drc_run(0 viol) -> host manual undo (re-opens gap) -> SAME-TURN drc_repair_plan!
    evs2 = _run_seq(
        [
            _tc("d2", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"}),
            _tc("p2", "drc_repair_plan", {"cluster_id": "C01"}),
        ],
        hook_before_round2=lambda: _set_gap(True),
    )
    p2_done = [u for u in evs2 if u.get("toolCallId") == "p2" and u.get("status") in ("completed", "failed")][-1]
    assert canvas["drc_calls"] == 4  # Auto-refreshed INSIDE the same turn!
    assert p2_done["status"] == "completed"

    # Next turn drc_repair_plan reuses the fresh 1-viol report cleanly!
    evs2_next = _run_seq([_tc("p2_next", "drc_repair_plan", {"cluster_id": "C01"})])
    p2_next_done = [u for u in evs2_next if u.get("toolCallId") == "p2_next" and u.get("status") in ("completed", "failed")][-1]
    assert p2_next_done["status"] == "completed"


def test_r6_hierarchical_unrelated_same_layer_shape_and_101_instances_block_top_level_candidates():
    """P1: (A) Unrelated flat box in ±8µm window on same layer; (B) 101 instances (target #101); (C) truncated instances."""
    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    assert plan_tool is not None

    cluster_sub = {
        "cluster_id": "C01",
        "cell": "TOP",
        "primary_kind": "min_space",
        "layers": ["3/0"],
        "categories": ["M3.S"],
        "bbox_um": [1.00, 0.0, 1.02, 10.0],
        "context_window_um": [-7.0, -8.0, 9.02, 18.0],
        "worst_actual_um": 0.02,
        "required_um": 0.03,
        "count": 1,
    }

    # Case A: TOP has an UNRELATED 3/0 rectangle at x=4..5 µm (inside ±8 µm window) while violation is at x=1.00..1.02 µm in SUB!
    def fk_unrelated(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "layer.list":
            return {"layers": [{"layer_index": 0, "layer": 3, "datatype": 0}]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": [4000, 0, 5000, 10000]}], "truncated": False}
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            return {"parent": "TOP", "instances": [{"child": "SUB", "bbox_dbu": [0, 0, 2020, 10000]}], "truncated": False}
        return {"ok": True}

    ctx_a = ToolContext(klink_call=fk_unrelated, active_cell="TOP", dbu=0.001)
    ctx_a.last_drc_report = {"total_violations": 1, "clusters": [cluster_sub], "categories": []}
    res_a = plan_tool.handler({"cluster_id": "C01"}, ctx_a)
    assert res_a.ok is False and "SUB" in res_a.ui_summary

    # Case B: 101 direct instances in TOP where target SUB is #101 (filtered by bbox_um & limit >= 1000!)
    all_101 = [{"child": f"DUMMY_{i}", "bbox_dbu": [100000 + i * 5000, 0, 102000 + i * 5000, 5000]} for i in range(100)]
    all_101.append({"child": "SUB_101", "bbox_dbu": [0, 0, 2020, 10000]})
    seen_iq_params: list[dict[str, Any]] = []

    def fk_101(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            return {"shapes": [], "truncated": False}
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            seen_iq_params.append(dict(params))
            limit = int(params.get("limit") or 100)
            qbb = params.get("bbox_um")
            matched = []
            for ins in all_101:
                ibb = [v * 0.001 for v in ins["bbox_dbu"]]
                if qbb is not None and not (ibb[0] <= qbb[2] and qbb[0] <= ibb[2] and ibb[1] <= qbb[3] and qbb[1] <= ibb[3]):
                    continue
                matched.append(ins)
            return {"parent": "TOP", "instances": matched[:limit], "truncated": len(matched) > limit}
        return {"ok": True}

    ctx_b = ToolContext(klink_call=fk_101, active_cell="TOP", dbu=0.001)
    ctx_b.last_drc_report = {"total_violations": 1, "clusters": [cluster_sub], "categories": []}
    res_b = plan_tool.handler({"cluster_id": "C01"}, ctx_b)
    assert res_b.ok is False and "SUB_101" in res_b.ui_summary
    assert seen_iq_params and seen_iq_params[-1].get("bbox_um") is not None and int(seen_iq_params[-1].get("limit", 0)) >= 1000

    # Case C: instance.query returns `truncated=True` without finding matching child -> MUST FAIL CLOSED!
    def fk_trunc(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {"shapes": [], "truncated": False}
        if method == "instance.query":
            return {"parent": "TOP", "instances": [], "truncated": True}
        return {"ok": True}

    ctx_c = ToolContext(klink_call=fk_trunc, active_cell="TOP", dbu=0.001)
    ctx_c.last_drc_report = {"total_violations": 1, "clusters": [cluster_sub], "categories": []}
    res_c = plan_tool.handler({"cluster_id": "C01"}, ctx_c)
    assert res_c.ok is False and "截断" in res_c.ui_summary


def test_r6_drc_summary_node_errors_missing_node_count_and_drc_cluster_event_lower_bound_and_counts():
    """P2: Missing node count with children:[], node-level error/items_error, and drc_clusters event lower-bound & totalClusters."""
    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    def _run_summary(summary: dict[str, Any]):
        emitted: list[dict[str, Any]] = []
        ctx = ToolContext(
            klink_call=lambda m, p=None, t=10.0: (
                {"has_view": True, "cell": "TOP", "dbu": 0.001}
                if m == "layout.info"
                else {"ok": True, "rdb_summary": summary}
            ),
            active_cell="TOP",
            emit_update=lambda u: emitted.append(u),
        )
        return drc_tool.handler({"code": "input(1,0).space(2.um).output('Metal')"}, ctx), emitted

    # 1 & 2. Missing node count even when declaring empty `children: []` (top-level & nested child) -> MUST FAIL CLOSED!
    r_miss_top, _ = _run_summary({"total_items": 0, "categories": [{"name": "Metal", "children": []}]})
    assert r_miss_top.ok is False and r_miss_top.verify_status in ("failed", "incomplete")
    r_miss_child, _ = _run_summary(
        {"total_items": 0, "categories": [{"name": "Metal", "count": 0, "children": [{"name": "Spacing", "children": []}]}]}
    )
    assert r_miss_child.ok is False and r_miss_child.verify_status in ("failed", "incomplete")

    # 3 & 4. Category or child node carrying `error` or `items_error` -> MUST FAIL CLOSED!
    r_node_err, _ = _run_summary(
        {"total_items": 0, "categories": [{"name": "Metal", "count": 0, "children": [], "error": "category read failed"}]}
    )
    assert r_node_err.ok is False and r_node_err.verify_status == "failed"
    r_child_ierr, _ = _run_summary(
        {
            "total_items": 0,
            "categories": [
                {"name": "Metal", "count": 0, "children": [{"name": "Spacing", "count": 0, "children": [], "items_error": "iter err"}]}
            ],
        }
    )
    assert r_child_ierr.ok is False and r_child_ierr.verify_status == "failed"

    # 5. Lower-bound summary WITH located item -> emitted `drc_clusters` event MUST carry `countIsLowerBound=True`!
    r_lb, ev_lb = _run_summary(
        {
            "total_items": 1,
            "categories": [{"name": "Metal", "count": 1}],
            "items": [{"category": "Metal", "cell": "TOP", "text": "edge-pair: (0,0;0,5)/(1,0;1,5)"}],
        }
    )
    assert r_lb.ok is True and r_lb.verify_status == "failed"
    drc_cards_lb = [e for e in ev_lb if e.get("sessionUpdate") == "drc_clusters"]
    assert drc_cards_lb and drc_cards_lb[-1]["countIsLowerBound"] is True and drc_cards_lb[-1]["unverifiedSubcategories"] is True
    assert drc_cards_lb[-1]["totalViolations"] == 1 and drc_cards_lb[-1]["totalClusters"] == 1

    # 6. 12 separated clusters -> emitted `drc_clusters` event reports totalClusters=12, shownClusters=8!
    twelve_items = [
        {"category": "Metal", "cell": "TOP", "text": f"edge-pair: ({i * 30},0;{i * 30},5)/({i * 30 + 1},0;{i * 30 + 1},5)"}
        for i in range(12)
    ]
    r_12, ev_12 = _run_summary(
        {"total_items": 12, "rdb_num_items": 12, "categories": [{"name": "Metal", "count": 12, "children": []}], "items": twelve_items}
    )
    assert r_12.ok is True and r_12.verify_status == "failed"
    drc_cards_12 = [e for e in ev_12 if e.get("sessionUpdate") == "drc_clusters"]
    assert drc_cards_12 and drc_cards_12[-1]["totalViolations"] == 12
    assert drc_cards_12[-1]["totalClusters"] == 12 and drc_cards_12[-1]["shownClusters"] == 8
    assert len(drc_cards_12[-1]["clusters"]) == 8 and drc_cards_12[-1]["countIsLowerBound"] is False


# ---------------------------------------------------------------------------
# Round-7 Invariant-Complete Hardening Regression Suite (v0.5.8)
# Covers all 4 subsystem invariant classes from Round-7 audit
# ---------------------------------------------------------------------------


def test_r7_clipped_drc_after_manual_edit_never_restamps_stale_full_report_and_refreshes_coords(tmp_path, monkeypatch):
    """P1 Group 1: Manual edit + clipped/failed DRC must NEVER re-stamp old full-chip DRC coordinates."""
    gds = tmp_path / "r7_clipped_drc.gds"
    gds.write_bytes(b"")

    def _rdb_at_x(x_um: float) -> str:
        return (
            '<?xml version="1.0" encoding="utf-8"?><report-database>'
            '<categories><category><name>M3.S</name><description>Min space 0.03 um on 3/0</description></category></categories>'
            '<cells><cell><name>TOP</name></cell></cells>'
            f'<items><item><category>M3.S</category><cell>TOP</cell>'
            f'<values><value>edge-pair: ({x_um},0;{x_um},10)/({x_um + 0.02},0;{x_um + 0.02},10)</value></values>'
            '</item></items></report-database>'
        )

    state: dict[str, Any] = {
        "gap_x": 0.0,  # moves from 0.0 -> 50.0 on manual edit!
        "has_gap": True,
        "edit_seq": 0,
        "full_drc_calls": 0,
        "clip_drc_calls": 0,
        "fail_next_drc": False,
    }

    def _shapes_for_gap() -> list[list[int]]:
        if not state["has_gap"]:
            return [[-1000, 0, 1020, 10000]]
        gx = int(round(state["gap_x"] * 1000))
        return [[gx - 1000, 0, gx, 10000], [gx + 20, 0, gx + 1020, 10000]]

    def fk(method: str, params=None, timeout: float = 20.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": b} for b in _shapes_for_gap()], "truncated": False}
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            return {"parent": params["parent"], "instances": [], "truncated": False}
        if method == "edit.status":
            return {"has_undo": state["edit_seq"] > 0, "has_redo": False, "undo_label": f"ed_{state['edit_seq']}", "redo_label": ""}
        if method == "drc.run":
            code = str(params.get("code") or "")
            is_clip = "clip(" in code
            if state["fail_next_drc"]:
                state["fail_next_drc"] = False
                return {"ok": False, "error": "simulated drc failure"}
            if is_clip:
                state["clip_drc_calls"] += 1
                # Local clip around x=0..10 sees 0 viol once gap moved to x=50!
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            state["full_drc_calls"] += 1
            if not state["has_gap"]:
                return {"ok": True, "rdb_summary": {"total_items": 0, "categories": []}}
            out_p = Path(params.get("output_rdb") or (tmp_path / f"r7_{state['full_drc_calls']}.lyrdb"))
            out_p.write_text(_rdb_at_x(state["gap_x"]), encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p)}
        return {"ok": True}

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    reg = build_default_registry()
    srv = AcpAgentServer()
    srv.store = srv.store.rebind(str(gds))
    shared = srv._session_drc_cache

    def _run_seq(tool_list: list[dict[str, Any]], *, hook_round2=None):
        evs: list[dict[str, Any]] = []

        class _HP(_ScriptedProvider):
            def __init__(self, t):
                super().__init__(t)
                self._r = 0

            def stream_turn(self, messages, **kwargs):
                self._r += 1
                if self._r == 2 and hook_round2 is not None:
                    hook_round2()
                return super().stream_turn(messages, **kwargs)

        h = AgentHarness(
            provider=_HP([ProviderTurn(tool_calls=[t]) for t in tool_list] + [ProviderTurn(content="ok")]),
            registry=reg,
            store=srv.store,
            klink_call=fk,
            emit_update=lambda u: evs.append(u),
            request_permission=lambda _p: "allow-once",
            session_state=shared,
        )
        out = h.run_turn("seq", access_mode="local")
        return evs, out

    # 1. Full DRC at x=0 -> manual edit shifts gap to x=50 -> clipped local DRC at [0,0,10,10] -> SAME-TURN drc_repair_plan!
    def _move_gap_to_50():
        state["gap_x"] = 50.0
        state["edit_seq"] += 1

    _run_seq(
        [
            _tc("d_full", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(tmp_path / "f1.lyrdb")}),
            _tc("d_clip", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')", "clip_bbox_um": [0.0, 0.0, 10.0, 10.0]}),
            _tc("p_same", "drc_repair_plan", {"cluster_id": "C01"}),
        ],
        hook_round2=_move_gap_to_50,
    )
    assert state["clip_drc_calls"] == 1
    assert state["full_drc_calls"] == 2  # Auto-refreshed full DRC instead of serving stale x=0 coords!
    cached_rep = shared["drc_cache"][srv.store.project_id]["report"]
    assert cached_rep is not None and abs(float(cached_rep["clusters"][0]["bbox_um"][0]) - 50.0) < 0.05

    # 2. Next turn: manual edit shifts gap to x=80 -> explicit Ruby `clip(...)` in code -> next-turn drc_repair_plan MUST refresh to x=80!
    state["gap_x"] = 80.0
    state["edit_seq"] += 1
    _run_seq([_tc("d_ruby_clip", "drc_run", {"code": "clip(0.um, 0.um, 10.um, 10.um)\ninput(3,0).space(0.03.um).output('M3.S')"})])
    assert state["clip_drc_calls"] == 2
    _run_seq([_tc("p_next", "drc_repair_plan", {"cluster_id": "C01"})])
    assert state["full_drc_calls"] == 3
    cached_rep2 = shared["drc_cache"][srv.store.project_id]["report"]
    assert cached_rep2 is not None and abs(float(cached_rep2["clusters"][0]["bbox_um"][0]) - 80.0) < 0.05

    # 3. Manual edit shifts gap to x=120 -> failed drc_run -> drc_repair_plan MUST NOT trust old x=80 report!
    state["gap_x"] = 120.0
    state["edit_seq"] += 1
    state["fail_next_drc"] = True
    _run_seq([_tc("d_fail", "drc_run", {"code": "input(3,0).space(0.03.um).output('M3.S')"})])
    _run_seq([_tc("p_after_fail", "drc_repair_plan", {"cluster_id": "C01"})])
    assert state["full_drc_calls"] == 4
    cached_rep3 = shared["drc_cache"][srv.store.project_id]["report"]
    assert cached_rep3 is not None and abs(float(cached_rep3["clusters"][0]["bbox_um"][0]) - 120.0) < 0.05


def test_r7_exact_polygon_hole_path_and_tight_tolerance_hierarchy_ownership_guard():
    """P1 Group 2: L-shape polygon, donut hole, bent path, 30nm bystander, corner-kiss, and cross-layer flat shapes must NOT mask SUB."""
    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    assert plan_tool is not None

    cluster_sub = {
        "cluster_id": "C01",
        "cell": "TOP",
        "primary_kind": "min_space",
        "layers": ["3/0"],
        "categories": ["M3.S"],
        "bbox_um": [4.00, 4.0, 4.02, 8.0],
        "context_window_um": [-4.0, -4.0, 12.02, 16.0],
        "worst_actual_um": 0.02,
        "required_um": 0.03,
        "count": 1,
        "sample_items": [
            {
                "geometry": {
                    "kind": "edge_pair",
                    "edges": [[4.00, 4.0, 4.00, 8.0], [4.02, 4.0, 4.02, 8.0]],
                }
            }
        ],
    }

    def _run_plan_with_top_shapes(top_shapes: list[dict[str, Any]], *, cluster: dict[str, Any] = cluster_sub, drc_code: str = ""):
        def fk(method: str, params=None, timeout: float = 10.0):
            params = params or {}
            if method == "layout.info":
                return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["1/0", "3/0"]}
            if method == "shape.query":
                return {"shapes": top_shapes, "truncated": False}
            if method == "instance.query":
                if "parent" not in params:
                    raise KeyError("parent")
                return {"parent": "TOP", "instances": [{"child": "SUB_CELL", "bbox_dbu": [3000, 3000, 5020, 9000]}], "truncated": False}
            return {"ok": True}

        ctx = ToolContext(klink_call=fk, active_cell="TOP", dbu=0.001)
        ctx.last_drc_code = drc_code
        ctx.last_drc_report = {"total_violations": 1, "clusters": [cluster], "categories": []}
        return plan_tool.handler({"cluster_id": "C01"}, ctx)

    # 1. Concave L-shape polygon on 3/0 whose AABB [0,0,10,10] encloses SUB's violation [4..4.02, 4..8]!
    l_poly = {
        "type": "polygon",
        "layer": "3/0",
        "bbox_dbu": [0, 0, 10000, 10000],
        "points_dbu": [[0, 0], [10000, 0], [10000, 2000], [2000, 2000], [2000, 10000], [0, 10000]],
    }
    r_l = _run_plan_with_top_shapes([l_poly])
    assert r_l.ok is False and "SUB_CELL" in r_l.ui_summary

    # 2. Donut polygon with hole on 3/0 where SUB's violation sits inside the empty hole [2..9, 2..9]!
    donut_poly = {
        "type": "polygon",
        "layer": "3/0",
        "bbox_dbu": [0, 0, 11000, 11000],
        "points_dbu": [[0, 0], [11000, 0], [11000, 11000], [0, 11000]],
        "holes_dbu": [[[2000, 2000], [9000, 2000], [9000, 9000], [2000, 9000]]],
    }
    r_donut = _run_plan_with_top_shapes([donut_poly])
    assert r_donut.ok is False and "SUB_CELL" in r_donut.ui_summary

    # 3. Bent L-shaped path on 3/0 whose AABB covers [4..4.02, 4..8] while path runs along x=0 and y=10!
    bent_path = {
        "type": "path",
        "layer": "3/0",
        "bbox_dbu": [-500, 0, 10000, 10500],
        "points_dbu": [[0, 0], [0, 10000], [10000, 10000]],
        "width_dbu": 1000,
    }
    r_path = _run_plan_with_top_shapes([bent_path])
    assert r_path.ok is False and "SUB_CELL" in r_path.ui_summary

    # 4. Unrelated same-layer flat box only 30 nm away (x=4.05..5.05 vs violation x=4.00..4.02) — inside old 50 nm pad!
    near_box = {"type": "box", "layer": "3/0", "bbox_dbu": [4050, 4000, 5050, 8000]}
    r_near = _run_plan_with_top_shapes([near_box])
    assert r_near.ok is False and "SUB_CELL" in r_near.ui_summary

    # 5. Corner-kissing unrelated flat box touching ONLY (4.00, 8.0) top endpoint, NOT running along edge y=4..8!
    corner_box = {"type": "box", "layer": "3/0", "bbox_dbu": [4000, 8000, 5000, 10000]}
    r_corner = _run_plan_with_top_shapes([corner_box])
    assert r_corner.ok is False and "SUB_CELL" in r_corner.ui_summary

    # 6. Cross-layer 1/0 box right over violation when cluster["layers"]=[] and DRC code only checks input(3,0)!
    cluster_no_ly = {**cluster_sub, "layers": []}
    cross_box = {"type": "box", "layer": "1/0", "bbox_dbu": [3000, 3000, 6000, 9000]}
    r_cross = _run_plan_with_top_shapes([cross_box], cluster=cluster_no_ly, drc_code="input(3,0).space(0.03.um).output('M3.S')")
    assert r_cross.ok is False and "SUB_CELL" in r_cross.ui_summary

    # 7. Control: Real flat 3/0 metal box genuinely forming the violation edge x=4.00, y=4..8 -> generates TOP plan!
    real_flat = {"type": "box", "layer": "3/0", "bbox_dbu": [3000, 4000, 4000, 8000]}
    r_ctrl = _run_plan_with_top_shapes([real_flat])
    assert r_ctrl.ok is True and len(json.loads(r_ctrl.model_text)["candidates"]) >= 2


def test_r7_lost_receipt_undo_and_redo_reconcile_truthfully_with_live_canvas(tmp_path, monkeypatch):
    """P1 Group 3: Lost-receipt edit.redo & edit.undo timeouts must reconcile against live canvas instead of misreporting steps."""
    gds = tmp_path / "r7_lost_receipt.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    reg = build_default_registry()

    def _setup_ab_server(fault_ctl: dict[str, Any]):
        st, base_fk, add_box, del_tag, native_undo, native_redo = _make_stateful_klink_env(gds)

        def fk(method: str, params=None, timeout: float = 10.0):
            if method == "edit.redo" and fault_ctl.get("redo_lost_receipt"):
                fault_ctl["redo_lost_receipt"] = False
                # KLayout ACTUALLY executes redo, then TCP response drops/times out!
                native_redo()
                raise TimeoutError("lost TCP receipt after redo succeeded")
            if method == "edit.redo" and fault_ctl.get("redo_fail_before"):
                fault_ctl["redo_fail_before"] = False
                raise TimeoutError("timeout before redo executed")
            if method == "edit.undo" and fault_ctl.get("undo_lost_receipt_on_call"):
                fault_ctl["undo_call_n"] = fault_ctl.get("undo_call_n", 0) + 1
                if fault_ctl["undo_call_n"] == fault_ctl["undo_lost_receipt_on_call"]:
                    # KLayout ACTUALLY executes undo, then TCP response drops/times out!
                    native_undo()
                    raise TimeoutError("lost TCP receipt after undo succeeded")
            if method == "shape.query" and fault_ctl.get("fail_shape_query_now"):
                raise TimeoutError("shape.query also timed out")
            return base_fk(method, params, timeout)

        monkeypatch.setattr(acp_mod, "call_klink", fk)
        srv = AcpAgentServer()
        srv.store = srv.store.rebind(str(gds))
        replies: list[dict[str, Any]] = []
        srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]
        return srv, st, fk, add_box, del_tag, replies

    def _run_turn(srv, fk, tool_calls: list[dict[str, Any]]) -> dict[str, Any]:
        cp = AgentHarness(
            provider=_ScriptedProvider([ProviderTurn(tool_calls=[tc]) for tc in tool_calls] + [ProviderTurn(content="ok")]),
            registry=reg,
            store=srv.store,
            klink_call=fk,
            emit_update=lambda _u: None,
            request_permission=lambda _p: "allow-once",
            session_state=srv._session_drc_cache,
        ).run_turn("draw", access_mode="local")["checkpoint"]
        _push_checkpoint_to_server(srv, cp, gds)
        return cp

    # 3A: Mismatch detected -> edit.redo SUCCEEDS on KLayout, then TCP receipt drops!
    #     Live readback MUST reconcile to restoredViaRedo=True, undone=0, blocked_transaction_mismatch!
    ctl_a: dict[str, Any] = {}
    srv_a, st_a, fk_a, add_a, del_a, rep_a = _setup_ab_server(ctl_a)
    _run_turn(srv_a, fk_a, [_tc("a1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})])
    cp_b_a = _run_turn(srv_a, fk_a, [_tc("b1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})])
    del_a("S1")
    add_a("REDRAW_A", 0.0, layer="3/0")
    ctl_a["redo_lost_receipt"] = True
    srv_a._handle_revert_turn(1, {"turnId": cp_b_a["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep_a[-1]["ok"] is False and rep_a[-1]["status"] == "blocked_transaction_mismatch"
    assert rep_a[-1]["undone"] == 0 and rep_a[-1]["restoredViaRedo"] is True and rep_a[-1]["receiptLostReconciled"] is True
    assert [t for t, _, _ in st_a["shapes"]] == ["S2", "REDRAW_A"]

    # 3B: Redo times out BEFORE executing on KLayout -> proven 0 effect (`undone=1, undoneConfirmed=True`)
    ctl_b: dict[str, Any] = {}
    srv_b, st_b, fk_b, add_b, del_b, rep_b = _setup_ab_server(ctl_b)
    _run_turn(srv_b, fk_b, [_tc("a2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})])
    cp_b_b = _run_turn(srv_b, fk_b, [_tc("b2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})])
    del_b("S1")
    add_b("REDRAW_A", 0.0, layer="3/0")
    ctl_b["redo_fail_before"] = True
    srv_b._handle_revert_turn(1, {"turnId": cp_b_b["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep_b[-1]["status"] == "recovery_failed" and rep_b[-1]["undone"] == 1 and rep_b[-1]["undoneConfirmed"] is True
    assert "恢复原状" not in str(rep_b[-1].get("error") or "")

    # 3C: Redo times out AND subsequent shape.query ALSO times out -> canvasState="unknown", undoneConfirmed=False!
    ctl_c: dict[str, Any] = {}
    srv_c, st_c, fk_c, add_c, del_c, rep_c = _setup_ab_server(ctl_c)
    _run_turn(srv_c, fk_c, [_tc("a3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})])
    cp_b_c = _run_turn(srv_c, fk_c, [_tc("b3", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})])
    del_c("S1")
    add_c("REDRAW_A", 0.0, layer="3/0")

    def _fk_c_double_to(method: str, params=None, timeout: float = 10.0):
        if method == "edit.redo":
            ctl_c["fail_shape_query_now"] = True
            raise TimeoutError("redo timeout + readback timeout")
        return fk_c(method, params, timeout)

    monkeypatch.setattr(acp_mod, "call_klink", _fk_c_double_to)
    srv_c._handle_revert_turn(1, {"turnId": cp_b_c["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep_c[-1]["status"] == "recovery_failed" and rep_c[-1]["undoneConfirmed"] is False and rep_c[-1]["canvasState"] == "unknown"
    assert "步数未知" in str(rep_c[-1].get("error") or "")

    # 3D: 2-step turn -> 2nd edit.undo SUCCEEDS on KLayout (canvas={}), then TCP receipt drops!
    #     Live readback MUST reconcile undone == 2 (matching actual canvas!) instead of claiming 1/2!
    ctl_d: dict[str, Any] = {"undo_lost_receipt_on_call": 2}
    srv_d, st_d, fk_d, _add_d, _del_d, rep_d = _setup_ab_server(ctl_d)
    cp_2d = _run_turn(
        srv_d,
        fk_d,
        [
            _tc("d1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]}),
            _tc("d2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]}),
        ],
    )
    srv_d._handle_revert_turn(1, {"turnId": cp_2d["turn_id"], "steps": 2, "layoutPath": str(gds)})
    assert rep_d[-1]["ok"] is False and rep_d[-1]["status"] == "timeout"
    assert rep_d[-1]["undone"] == 2 and rep_d[-1]["requested"] == 2 and rep_d[-1]["receiptLostReconciled"] is True
    assert "2/2" in str(rep_d[-1].get("error") or "") and st_d["shapes"] == []

    # 3E: Lost-receipt edit.undo pops WRONG transaction (`redraw A`) on reordered stack -> auto-redo STILL recovers!
    ctl_e: dict[str, Any] = {"undo_lost_receipt_on_call": 1}
    srv_e, st_e, fk_e, add_e, del_e, rep_e = _setup_ab_server(ctl_e)
    _run_turn(srv_e, fk_e, [_tc("e1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})])
    cp_b_e = _run_turn(srv_e, fk_e, [_tc("e2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})])
    del_e("S1")
    add_e("REDRAW_A", 0.0, layer="3/0")
    srv_e._handle_revert_turn(1, {"turnId": cp_b_e["turn_id"], "steps": 1, "layoutPath": str(gds)})
    assert rep_e[-1]["status"] == "blocked_transaction_mismatch" and rep_e[-1]["undone"] == 0 and rep_e[-1]["restoredViaRedo"] is True
    assert [t for t, _, _ in st_e["shapes"]] == ["S2", "REDRAW_A"]


def test_r7_over_24_clusters_true_total_and_exhaustive_rdb_summary_anomaly_guards(tmp_path):
    """P2 Group 4: >24 separated clusters preserve exact total (30, not 24!) + strict synthetic anomaly guards."""
    from agent_core.tools.rdb_parser import parse_klink_rdb_summary, parse_lyrdb_xml

    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    # 1. 30 separated clusters (each >25 um apart) in BOTH .lyrdb XML and KLink JSON summary!
    xml_items = "\n".join(
        f'<item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: ({i * 30},0;{i * 30},5)/({i * 30 + 0.02},0;{i * 30 + 0.02},5)</value></values></item>'
        for i in range(30)
    )
    xml_30 = (
        '<?xml version="1.0" encoding="utf-8"?><report-database>'
        '<categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>'
        '<cells><cell><name>TOP</name></cell></cells>'
        f'<items>{xml_items}</items></report-database>'
    )
    p_xml = parse_lyrdb_xml(xml_30)
    assert p_xml["ok"] is True and p_xml["total_violations"] == 30
    assert p_xml["total_clusters"] == 30 and p_xml["clusters_truncated"] is True and len(p_xml["clusters"]) == 24

    emitted_30: list[dict[str, Any]] = []
    out_30 = tmp_path / "thirty.lyrdb"

    def _fk_30(m, p=None, t=10.0):
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if m == "drc.run":
            target = Path((p or {}).get("output_rdb") or out_30)
            target.write_text(xml_30, encoding="utf-8")
            return {"ok": True, "output_rdb": str(target)}
        return {"ok": True}

    r_30 = drc_tool.handler(
        {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(out_30)},
        ToolContext(klink_call=_fk_30, active_cell="TOP", emit_update=lambda u: emitted_30.append(u)),
    )
    assert r_30.ok is True and r_30.verify_status == "failed"
    d_30 = json.loads(r_30.model_text)
    assert d_30["violations"] == 30 and d_30["cluster_count"] == 30 and d_30["total_clusters"] == 30
    assert d_30["clusters_truncated"] is True and "共 30 个违例簇" in r_30.ui_summary
    card_30 = [e for e in emitted_30 if e.get("sessionUpdate") == "drc_clusters"][-1]
    assert card_30["totalViolations"] == 30 and card_30["totalClusters"] == 30 and card_30["shownClusters"] == 8

    # 2. Non-report-database XML root MUST fail closed (never pass as 0 violations!)
    assert parse_lyrdb_xml("<html><body>502 Bad Gateway</body></html>")["ok"] is False

    # 3. Exhaustive synthetic JSON summary anomaly guards!
    # 3a. Non-list categories / items / children
    assert parse_klink_rdb_summary({"total_items": 0, "categories": {"name": "Metal", "count": 1}})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": "Metal"})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "items": "corrupt"})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [{"name": "Metal", "count": 0, "children": {"name": "S", "count": 1}}]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": ["bad_entry"]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "items": ["bad_item"]})["ok"] is False

    # 3b. Conflicting multiple total fields (never break on first 0!)
    p_conflict = parse_klink_rdb_summary({"total_items": 0, "total_violations": 2, "categories": []})
    assert p_conflict["ok"] is True and p_conflict["total_violations"] == 2

    # 3c. Explicit failure flags (`ok=False`, `status="error"`, `exception`)
    assert parse_klink_rdb_summary({"ok": False, "total_items": 0, "categories": []})["ok"] is False
    assert parse_klink_rdb_summary({"status": "error", "total_items": 0, "categories": []})["ok"] is False
    assert parse_klink_rdb_summary({"exception": "boom", "total_items": 0, "categories": []})["ok"] is False

    # 3d. Truncation flags with total == 0 MUST fail closed (`incomplete`)
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "truncated": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "items_truncated": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "categories_truncated": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [{"name": "M", "count": 0, "children": [], "subcategories_truncated": True}]})["ok"] is False

    # 3e. Explicit `subcategories_checked: False` overrides `children: []` and refuses 0-pass!
    p_exp_false = parse_klink_rdb_summary({"total_items": 0, "subcategories_checked": False, "categories": [{"name": "M", "count": 0, "children": []}]})
    assert p_exp_false["ok"] is False and p_exp_false.get("incomplete") is True


# ---------------------------------------------------------------------------
# Round-8 Adversarial Red-Team Remediation Regression Suite (v0.5.9)
# Covers all 4 Round-8 groups:
#   P1-1: Cross-cell TOP <-> ALT DRC cache/report isolation (mid-turn + multi-turn)
#   P1-2: Exact KLayout Path butt-caps, bbox-inferred end extensions, round caps & multi-instance disambiguation
#   P1-3: Exhaustive redo receipt anomaly reconciliation (ConnectionError, malformed {}, noop, readback timeout, partial chain)
#   P2-4: Cluster lower-bound on unlocated items, Markdown export accuracy, & extra RDB summary/XML anomalies
# ---------------------------------------------------------------------------


def test_r8_cross_cell_drc_cache_isolation_top_alt_midturn_and_two_turns(tmp_path, monkeypatch):
    """P1-1: Switching TOP <-> ALT must NEVER serve ALT's 12 um offset violation coordinates to TOP across turns or mid-turn."""
    gds = tmp_path / "r8_cross_cell.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)

    state: dict[str, Any] = {
        "active_cell": "TOP",
        "drc_calls": [],
        "standalone_override_cell": "",
        "shapes": {
            "TOP": [
                {"type": "box", "layer": "3/0", "bbox_dbu": [-1000, 0, 0, 4000]},
                {"type": "box", "layer": "3/0", "bbox_dbu": [20, 0, 1020, 4000]},
            ],
            "ALT": [
                {"type": "box", "layer": "3/0", "bbox_dbu": [11000, 0, 12000, 4000]},
                {"type": "box", "layer": "3/0", "bbox_dbu": [12020, 0, 13020, 4000]},
            ],
        },
    }

    def _xml_for_cell(cname: str) -> str:
        x0 = 0.0 if cname == "TOP" else 12.0
        return (
            '<?xml version="1.0" encoding="utf-8"?><report-database>'
            f'<top-cell>{cname}</top-cell>'
            '<categories><category><name>M3.S</name><description>Min space 0.03 um on 3/0</description></category></categories>'
            f'<cells><cell><name>{cname}</name></cell></cells>'
            '<items><item><category>M3.S</category>'
            f'<cell>{cname}</cell>'
            f'<values><value>edge-pair: ({x0:.2f},0;{x0:.2f},4)/({x0 + 0.02:.2f},0;{x0 + 0.02:.2f},4)</value></values>'
            '</item></items></report-database>'
        )

    def fk(method: str, params=None, timeout: float = 10.0):
        params = params or {}
        if method == "layout.info":
            return {
                "has_view": True,
                "file": str(gds),
                "cell": state["active_cell"],
                "top_cells": ["TOP", "ALT"],
                "dbu": 0.001,
                "layers": ["3/0"],
            }
        if method == "edit.status":
            return {"has_undo": False, "has_redo": False, "undo_label": "", "redo_label": ""}
        if method == "shape.query":
            c = str(params.get("cell") or state["active_cell"])
            return {"shapes": list(state["shapes"].get(c, [])), "truncated": False}
        if method == "instance.query":
            if "parent" not in params:
                raise KeyError("parent")
            return {"parent": params["parent"], "instances": [], "truncated": False}
        if method == "view.show_cell":
            state["active_cell"] = str(params.get("cell") or "TOP")
            return {"ok": True, "cell": state["active_cell"]}
        if method == "drc.run":
            target_cell = state["standalone_override_cell"] or state["active_cell"]
            state["drc_calls"].append(target_cell)
            out_p = Path(params.get("output_rdb") or (tmp_path / f"{target_cell}.lyrdb"))
            out_p.write_text(_xml_for_cell(target_cell), encoding="utf-8")
            return {"ok": True, "output_rdb": str(out_p), "audited_cell": target_cell}
        return {"ok": True}

    reg = build_default_registry()
    shared_state: dict[str, Any] = {}
    store = SessionStore(str(gds), root=tmp_path / "mem")
    drc_code = 'input(3,0).space(0.03.um).output("M3.S", "Min space 0.03 um on 3/0")'

    # Turn 1: Starts on TOP, switches mid-turn to ALT, runs drc_run on ALT (gap at x=12.0)!
    def _run_turn(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        updates: list[dict[str, Any]] = []
        AgentHarness(
            provider=_ScriptedProvider([ProviderTurn(tool_calls=calls), ProviderTurn(content="ok")]),
            registry=reg,
            store=store,
            klink_call=fk,
            emit_update=lambda u: updates.append(u),
            request_permission=lambda _p: "allow-once",
            session_state=shared_state,
        ).run_turn("drc", access_mode="local")
        return updates

    # Switch mid-turn via view.show_cell (through klink_raw or host callback) before drc_run
    state["active_cell"] = "TOP"
    orig_fk = fk

    def _fk_switch_before_drc(method: str, params=None, timeout: float = 10.0):
        if method == "drc.run" and len(state["drc_calls"]) == 0:
            state["active_cell"] = "ALT"
        return orig_fk(method, params, timeout)

    # First run Turn 1 where active cell starts as TOP and switches to ALT right as DRC runs
    AgentHarness(
        provider=_ScriptedProvider([ProviderTurn(tool_calls=[_tc("c1", "drc_run", {"code": drc_code})]), ProviderTurn(content="ok")]),
        registry=reg,
        store=store,
        klink_call=_fk_switch_before_drc,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared_state,
    ).run_turn("drc on ALT", access_mode="local")
    assert state["drc_calls"] == ["ALT"]

    # Now switch KLayout back to TOP!
    state["active_cell"] = "TOP"

    # Turn 2 AND Turn 3: Two consecutive drc_repair_plan calls on TOP MUST return TOP's x=0.00..0.02 (ZERO 12 um offset!)
    for turn_no in (2, 3):
        seen_plans: list[dict[str, Any]] = []
        orig_plan_h = reg.get("drc_repair_plan").handler

        def _capture_plan(a, c, _h=orig_plan_h, _out=seen_plans):
            r = _h(a, c)
            _out.append(json.loads(r.model_text))
            return r

        reg.get("drc_repair_plan").handler = _capture_plan
        try:
            _run_turn([_tc(f"p{turn_no}", "drc_repair_plan", {"cluster_id": "C01"})])
        finally:
            reg.get("drc_repair_plan").handler = orig_plan_h
        assert len(seen_plans) == 1
        assert seen_plans[0]["cell"] == "TOP"
        assert abs(seen_plans[0]["bbox_um"][0] - 0.0) < 1e-3, f"Turn {turn_no} leaked ALT coords: {seen_plans[0]}"
        assert abs(seen_plans[0]["bbox_um"][2] - 0.02) < 1e-3

    # Turn 2 refreshed TOP once; Turn 3 reused TOP's own per-cell cache cleanly!
    assert state["drc_calls"] == ["ALT", "TOP"]

    # Turn 4: Switch back to ALT -> reuses ALT's own cached x=12.00..12.02 report without mixing TOP!
    state["active_cell"] = "ALT"
    alt_plans: list[dict[str, Any]] = []
    orig_plan_h = reg.get("drc_repair_plan").handler
    reg.get("drc_repair_plan").handler = lambda a, c: (alt_plans.append(json.loads((r := orig_plan_h(a, c)).model_text)) or r)
    try:
        _run_turn([_tc("p4", "drc_repair_plan", {"cluster_id": "C01"})])
    finally:
        reg.get("drc_repair_plan").handler = orig_plan_h
    assert alt_plans[-1]["cell"] == "ALT" and abs(alt_plans[-1]["bbox_um"][0] - 12.0) < 1e-3

    # Direct tool-level cross-cell guard: drc_apply_fix after switching ALT -> TOP refuses stale ALT report!
    ctx_direct = ToolContext(klink_call=fk, active_cell="ALT", dbu=0.001)
    ctx_direct.last_drc_code = drc_code
    ctx_direct.last_drc_report = {
        "cell": "ALT",
        "top_cell": "ALT",
        "total_violations": 1,
        "clusters": [{"cluster_id": "C01", "cell": "ALT", "bbox_um": [12.0, 0.0, 12.02, 4.0], "layers": ["3/0"]}],
    }
    state["active_cell"] = "TOP"
    r_fix = reg.get("drc_apply_fix").handler({"cluster_id": "C01"}, ctx_direct)
    assert r_fix.ok is False and "ALT" in r_fix.ui_summary and "TOP" in r_fix.ui_summary

    # Standalone script auditing ALT while live cell is TOP -> drc_repair_plan MUST refuse instead of leaking ALT coords!
    state["active_cell"] = "TOP"
    state["standalone_override_cell"] = "ALT"
    ctx_sa = ToolContext(klink_call=fk, active_cell="TOP", dbu=0.001)
    ctx_sa.last_drc_code = 'source("x.gds", "ALT")\n' + drc_code
    ctx_sa.last_drc_report = None
    r_sa = reg.get("drc_repair_plan").handler({"cluster_id": "C01"}, ctx_sa)
    assert r_sa.ok is False and "ALT" in r_sa.ui_summary and "TOP" in r_sa.ui_summary


def test_r8_path_end_extension_butt_cap_and_multi_instance_ownership_disambiguation():
    """P1-2: Flush butt-cap paths, bbox-inferred end extensions, round caps, and multi-instance disambiguation."""
    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    assert plan_tool is not None

    cluster_v = {
        "cluster_id": "C01",
        "cell": "TOP",
        "primary_kind": "min_space",
        "layers": ["3/0"],
        "categories": ["M3.S"],
        "bbox_um": [4.00, 4.0, 4.02, 8.0],
        "context_window_um": [-4.0, -4.0, 12.02, 16.0],
        "worst_actual_um": 0.02,
        "required_um": 0.03,
        "count": 1,
        "sample_items": [
            {"geometry": {"kind": "edge_pair", "edges": [[4.00, 4.0, 4.00, 8.0], [4.02, 4.0, 4.02, 8.0]]}}
        ],
    }

    # 1. Flush butt-cap horizontal L-path stopping 100 nm left of violation (x=3.90, w=2.0 -> old capsule bulged to x=4.90!)
    #    Real KLink 0.7.0 schema: NO bgn_ext_dbu/end_ext_dbu, ONLY points_dbu + width_dbu + bbox_dbu!
    flush_l_path = {
        "type": "path",
        "layer": "3/0",
        "points_dbu": [[0, 1000], [0, 6000], [3900, 6000]],
        "width_dbu": 2000,
        "bbox_dbu": [-1000, 1000, 3900, 7000],
    }
    # 2. Extended-end path whose spine stops at x=2.00, width=2.0, end_ext=2.00 -> metal reaches x=4.00 (inferred from bbox_dbu!)
    ext_path = {
        "type": "path",
        "layer": "3/0",
        "points_dbu": [[0, 6000], [2000, 6000]],
        "width_dbu": 2000,
        "bbox_dbu": [0, 5000, 4000, 7000],
    }
    # 3. Round-ended path (`round=True, end_ext=1.0, w=2.0`): spine ends at x=3.1, y=7.1 -> corner (4.0, 8.0) is outside r=1 circle!
    #    At (4.0, 6.0): dist to (3.1, 7.1) = hypot(0.9, -1.1) = 1.42 > 1.0!
    round_path_miss = {
        "type": "path",
        "layer": "3/0",
        "points_dbu": [[0, 7100], [3100, 7100]],
        "width_dbu": 2000,
        "bgn_ext_dbu": 1000,
        "end_ext_dbu": 1000,
        "round": True,
        "bbox_dbu": [-1000, 6100, 4100, 8100],
    }

    def _run_path_case(top_shapes: list[dict[str, Any]]):
        def fk(m, p=None, t=10.0):
            p = p or {}
            if m == "layout.info":
                return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
            if m == "shape.query":
                return {"shapes": top_shapes if p.get("cell") == "TOP" else [], "truncated": False}
            if m == "instance.query":
                if "parent" not in p:
                    raise KeyError("parent")
                return {"parent": p["parent"], "instances": [{"child": "SUB_REAL", "bbox_dbu": [3000, 3000, 5020, 9000]}] if p["parent"] == "TOP" else [], "truncated": False}
            return {"ok": True}

        ctx = ToolContext(klink_call=fk, active_cell="TOP", dbu=0.001)
        ctx.last_drc_report = {"cell": "TOP", "total_violations": 1, "clusters": [cluster_v], "categories": []}
        return plan_tool.handler({"cluster_id": "C01"}, ctx)

    r_flush = _run_path_case([flush_l_path])
    assert r_flush.ok is False and "SUB_REAL" in r_flush.ui_summary, "Flush butt-cap path must NOT bulge past end point!"

    r_ext = _run_path_case([ext_path])
    assert r_ext.ok is True and len(json.loads(r_ext.model_text)["candidates"]) >= 2, "Extended-end path MUST be recognized via bbox inference!"

    # Test round-ended path against a small cluster right in the square-vs-circle corner zone [3.95, 7.95, 4.05, 8.05]
    # Center (3.1, 7.1), radius 1.0 -> dist to (3.95, 7.95) = hypot(0.85, 0.85) = 1.202 > 1.0 (outside circle, inside square AABB!)
    cluster_corner = {
        **cluster_v,
        "bbox_um": [3.95, 7.95, 4.05, 8.05],
        "sample_items": [{"geometry": {"kind": "edge_pair", "edges": [[3.95, 7.95, 3.95, 8.05], [4.05, 7.95, 4.05, 8.05]]}}],
    }

    def _fk_round(m, p=None, t=10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if m == "shape.query":
            return {"shapes": [round_path_miss], "truncated": False}
        if m == "instance.query":
            return {"parent": p["parent"], "instances": [{"child": "SUB_REAL", "bbox_dbu": [3900, 7900, 4100, 8100]}], "truncated": False}
        return {"ok": True}

    ctx_r = ToolContext(klink_call=_fk_round, active_cell="TOP", dbu=0.001)
    ctx_r.last_drc_report = {"cell": "TOP", "total_violations": 1, "clusters": [cluster_corner], "categories": []}
    r_round = plan_tool.handler({"cluster_id": "C01"}, ctx_r)
    assert r_round.ok is False and "SUB_REAL" in r_round.ui_summary

    # 4. Multi-instance disambiguation: 3 decoys (300nm nearby, hollow L-wrapper, wrong-layer 1/0) + 1 real mirrored/translated SUB_REAL!
    #    SUB_REAL placed at dx=10, dy=0, mirror=True, rot=0 -> parent (4.00, 4.0..8.0) maps to local (-6.00, -8.0..-4.0)!
    def _fk_multi(m, p=None, t=10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["1/0", "3/0"]}
        if m == "instance.query":
            if "parent" not in p:
                raise KeyError("parent")
            if p["parent"] == "TOP":
                return {
                    "parent": "TOP",
                    "truncated": False,
                    "instances": [
                        {
                            "child": "DECOY_NEARBY",
                            "bbox_dbu": [4320, 4000, 6000, 8000],  # 300 nm away from x=4.02!
                            "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 1, "non_text": 1}},
                        },
                        {
                            "child": "DECOY_HOLLOW_WRAP",
                            "bbox_dbu": [0, 0, 10000, 10000],  # Encloses vbb, but L-shape metal is away from [4..4.02, 4..8]!
                            "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 1, "non_text": 1}},
                        },
                        {
                            "child": "DECOY_WRONG_LAYER",
                            "bbox_dbu": [3000, 3000, 6000, 9000],
                            "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"1/0": {"count": 2, "non_text": 2}},  # Only 1/0, NO 3/0!
                        },
                        {
                            "child": "SUB_REAL",
                            "bbox_dbu": [3000, 4000, 5020, 8000],
                            "trans": {"dx_dbu": 10000, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": True, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 2, "non_text": 2}},
                        },
                    ],
                }
            return {"parent": p["parent"], "instances": [], "truncated": False}
        if m == "shape.query":
            c = str(p.get("cell") or "")
            if c == "TOP":
                return {"shapes": [], "truncated": False}
            if c == "DECOY_HOLLOW_WRAP":
                return {
                    "shapes": [
                        {
                            "type": "polygon",
                            "layer": "3/0",
                            "bbox_dbu": [0, 0, 10000, 10000],
                            "points_dbu": [[0, 0], [10000, 0], [10000, 1500], [1500, 1500], [1500, 10000], [0, 10000]],
                        }
                    ],
                    "truncated": False,
                }
            if c == "SUB_REAL":
                # Local coords under inv(dx=10, mirror=True): x_local = x - 10 = -6.00/-5.98, y_local = -y = -8..-4
                return {
                    "shapes": [
                        {"type": "box", "layer": "3/0", "bbox_dbu": [-7000, -8000, -6000, -4000]},
                        {"type": "box", "layer": "3/0", "bbox_dbu": [-5980, -8000, -4980, -4000]},
                    ],
                    "truncated": False,
                }
            return {"shapes": [], "truncated": False}
        return {"ok": True}

    ctx_m = ToolContext(klink_call=_fk_multi, active_cell="TOP", dbu=0.001)
    ctx_m.last_drc_report = {"cell": "TOP", "total_violations": 1, "clusters": [cluster_v], "categories": []}
    r_m = plan_tool.handler({"cluster_id": "C01"}, ctx_m)
    assert r_m.ok is False
    assert "SUB_REAL" in r_m.ui_summary
    assert "DECOY_NEARBY" not in r_m.ui_summary
    assert "DECOY_HOLLOW_WRAP" not in r_m.ui_summary
    assert "DECOY_WRONG_LAYER" not in r_m.ui_summary

    # 5. Nested wrapper TOP -> MID_WRAP -> LEAF_BAD + hollow DECOY -> pinpoints LEAF_BAD only!
    def _fk_nested(m, p=None, t=10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if m == "instance.query":
            if p.get("parent") == "TOP":
                return {
                    "parent": "TOP",
                    "truncated": False,
                    "instances": [
                        {
                            "child": "MID_WRAP",
                            "bbox_dbu": [3000, 4000, 5020, 8000],
                            "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {},
                        }
                    ],
                }
            if p.get("parent") == "MID_WRAP":
                return {
                    "parent": "MID_WRAP",
                    "truncated": False,
                    "instances": [
                        {
                            "child": "LEAF_BAD",
                            "bbox_dbu": [3000, 4000, 5020, 8000],
                            "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 2, "non_text": 2}},
                        }
                    ],
                }
            return {"parent": p.get("parent"), "instances": [], "truncated": False}
        if m == "shape.query":
            if p.get("cell") == "LEAF_BAD":
                return {
                    "shapes": [
                        {"type": "box", "layer": "3/0", "bbox_dbu": [3000, 4000, 4000, 8000]},
                        {"type": "box", "layer": "3/0", "bbox_dbu": [4020, 4000, 5020, 8000]},
                    ],
                    "truncated": False,
                }
            return {"shapes": [], "truncated": False}
        return {"ok": True}

    ctx_n = ToolContext(klink_call=_fk_nested, active_cell="TOP", dbu=0.001)
    ctx_n.last_drc_report = {"cell": "TOP", "total_violations": 1, "clusters": [cluster_v], "categories": []}
    r_n = plan_tool.handler({"cluster_id": "C01"}, ctx_n)
    assert r_n.ok is False and "LEAF_BAD" in r_n.ui_summary

    # 6. Inter-instance spacing violation between two individually clean cells PAD_L and PAD_R placed too close in TOP!
    def _fk_inter(m, p=None, t=10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["3/0"]}
        if m == "instance.query":
            if p.get("parent") == "TOP":
                return {
                    "parent": "TOP",
                    "truncated": False,
                    "instances": [
                        {
                            "child": "PAD_L",
                            "bbox_dbu": [3000, 4000, 4000, 8000],
                            "trans": {"dx_dbu": 3000, "dy_dbu": 4000, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 1, "non_text": 1}},
                        },
                        {
                            "child": "PAD_R",
                            "bbox_dbu": [4020, 4000, 5020, 8000],
                            "trans": {"dx_dbu": 4020, "dy_dbu": 4000, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
                            "child_shapes_by_layer": {"3/0": {"count": 1, "non_text": 1}},
                        },
                    ],
                }
            return {"parent": p.get("parent"), "instances": [], "truncated": False}
        if m == "shape.query":
            if p.get("cell") in ("PAD_L", "PAD_R"):
                return {"shapes": [{"type": "box", "layer": "3/0", "bbox_dbu": [0, 0, 1000, 4000]}], "truncated": False}
            return {"shapes": [], "truncated": False}
        return {"ok": True}

    ctx_i = ToolContext(klink_call=_fk_inter, active_cell="TOP", dbu=0.001)
    ctx_i.last_drc_report = {"cell": "TOP", "total_violations": 1, "clusters": [cluster_v], "categories": []}
    r_i = plan_tool.handler({"cluster_id": "C01"}, ctx_i)
    assert r_i.ok is False and "多个子实例之间" in r_i.ui_summary
    assert "PAD_L" in r_i.ui_summary and "PAD_R" in r_i.ui_summary

    # 7. Large 100x100 array instance with shifted local origin [100, 0, 102, 2] -> O(1) lookup hits exact element!
    from agent_core.tools.drc_repair import _candidate_array_offsets_um

    arr_inst = {
        "child": "ARR_PAD",
        "bbox_dbu": [100000, 0, 597000, 497000],  # B0=[100,0,102,2], na=100, nb=100, pitch=(5,5)
        "trans": {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0},
        "array": {"na": 100, "nb": 100, "a_dbu": [5000, 0], "b_dbu": [0, 5000]},
    }
    offs = _candidate_array_offsets_um(arr_inst, [111.0, 10.5, 111.2, 11.5], 0.001)
    assert (10.0, 10.0) in offs and len(offs) <= 25


def test_r8_redo_receipt_anomalies_error_malformed_noop_readback_timeout_and_partial_chain(tmp_path, monkeypatch):
    """P1-3: Exhaustive redo receipt anomaly reconciliation (ConnectionError, {}, noop, readback timeout, stack mismatch, partial 1/2)."""
    gds = tmp_path / "r8_redo_anomalies.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    import agent_core.acp_server as acp_mod

    # 0. execute_verified_edit_steps MUST reject empty {}, None, and {ok: False} as anomalous error (NEVER done=1!)
    for bad_r in ({}, None, {"ok": False}, {"garbage": 123}):
        ev = execute_verified_edit_steps(lambda _m, _p=None, _t=10.0, _br=bad_r: _br, "redo", 1)
        assert ev["ok"] is False and ev["status"] == "error" and ev.get("receipt_anomalous") is True and ev["done"] == 0

    reg = build_default_registry()

    def _run_scenario(mode: str, *, two_step: bool = False):
        st, base_fk, add_box, del_tag, native_undo, native_redo = _make_stateful_klink_env(gds)
        ctl: dict[str, Any] = {"redo_calls": 0, "fail_sq_after_redo": False, "corrupt_esig_after_redo": False}

        def fk(method: str, params=None, timeout: float = 10.0):
            if method == "shape.query" and ctl["fail_sq_after_redo"]:
                raise TimeoutError("post-redo shape.query timeout")
            if method == "edit.status" and ctl["corrupt_esig_after_redo"]:
                return {"has_undo": True, "has_redo": True, "undo_label": "WRONG_TOP", "redo_label": "EXTRA"}
            if method == "edit.redo":
                ctl["redo_calls"] += 1
                if mode == "error_after_exec":
                    native_redo()
                    raise ConnectionError("socket reset after redo succeeded")
                if mode == "malformed_after_exec":
                    native_redo()
                    return {}
                if mode == "noop_after_exec":
                    native_redo()
                    return {"before": {"has_redo": False}, "after": {"has_redo": False}}
                if mode == "ok_but_readback_timeout":
                    r = base_fk(method, params, timeout)
                    ctl["fail_sq_after_redo"] = True
                    return r
                if mode == "ok_but_stack_mismatch":
                    r = base_fk(method, params, timeout)
                    ctl["corrupt_esig_after_redo"] = True
                    return r
                if mode == "error_and_readback_timeout":
                    ctl["fail_sq_after_redo"] = True
                    raise ConnectionError("socket reset before redo + readback dead")
                if mode == "partial_1_of_2_then_error":
                    if ctl["redo_calls"] == 1:
                        return base_fk(method, params, timeout)
                    raise ConnectionError("2nd redo dropped")
            return base_fk(method, params, timeout)

        monkeypatch.setattr(acp_mod, "call_klink", fk)
        srv = AcpAgentServer()
        srv.store = srv.store.rebind(str(gds))
        replies: list[dict[str, Any]] = []
        srv._send_result = lambda rid, res: replies.append(res)  # type: ignore[method-assign]

        def _turn(tcs):
            cp = AgentHarness(
                provider=_ScriptedProvider([ProviderTurn(tool_calls=[tc]) for tc in tcs] + [ProviderTurn(content="ok")]),
                registry=reg,
                store=srv.store,
                klink_call=fk,
                emit_update=lambda _u: None,
                request_permission=lambda _p: "allow-once",
                session_state=srv._session_drc_cache,
            ).run_turn("draw", access_mode="local")["checkpoint"]
            _push_checkpoint_to_server(srv, cp, gds)
            return cp

        if not two_step:
            _turn([_tc("a1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 5, 5]})])
            cp_b = _turn([_tc("b1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 15, 5]})])
            del_tag("S1")
            add_box("REDRAW_A", 0.0, layer="3/0")
            srv._handle_revert_turn(1, {"turnId": cp_b["turn_id"], "steps": 1, "layoutPath": str(gds)})
        else:
            # 2-step turn where 1st step (S2) was swapped with Z0 behind S3:
            # Step 1 undo pops S3 cleanly -> matches ws2 pre_geom_hash (`chain_hashes[1]`).
            # Step 2 undo pops Z0 instead of S2 -> mismatches ws1 pre_geom_hash after popped_total == 2 -> triggers redo(2)!
            _turn([_tc("z0", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [0, 0, 2, 2]})])
            cp_2 = _turn(
                [
                    _tc("s1", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [10, 0, 12, 2]}),
                    _tc("s2", "draw_shapes", {"cell": "TOP", "layer": "3/0", "bbox_um": [20, 0, 22, 2]}),
                ]
            )
            lbl_same = st["undo"][-1][0]
            s_z0, s_1, s_2 = st["shapes"][0], st["shapes"][1], st["shapes"][2]
            st["redo"] = []
            # Topmost undo restores [s_z0, s_1] (valid chain_hashes[1]!), 2nd undo restores [s_1] (WRONG — popped Z0 instead of S2!)
            st["undo"] = [
                (lbl_same, [s_1]),
                (lbl_same, [s_z0, s_1]),
            ]
            srv._handle_revert_turn(1, {"turnId": cp_2["turn_id"], "steps": 2, "layoutPath": str(gds)})
        return replies[-1], st

    # A/B/C: Redo succeeded on host, then ConnectionError / malformed {} / noop -> ALL reconcile to restoredViaRedo=True, undone=0!
    for ok_mode in ("error_after_exec", "malformed_after_exec", "noop_after_exec"):
        rep, st = _run_scenario(ok_mode)
        assert rep["status"] == "blocked_transaction_mismatch", f"{ok_mode}: {rep}"
        assert rep["undone"] == 0 and rep["restoredViaRedo"] is True and rep["receiptLostReconciled"] is True
        assert rep["undoneConfirmed"] is True and [t for t, _, _ in st["shapes"]] == ["S2", "REDRAW_A"]

    # D/E/F: Redo ok + readback timeout, redo ok + stack mismatch, error + readback timeout -> NEVER claim confirmed/contradictory!
    for unk_mode in ("ok_but_readback_timeout", "ok_but_stack_mismatch", "error_and_readback_timeout"):
        rep, _ = _run_scenario(unk_mode)
        assert rep["status"] == "recovery_failed", f"{unk_mode}: {rep}"
        assert rep["undoneConfirmed"] is False and rep["canvasState"] == "unknown"
        assert "步数未知" in str(rep.get("error") or "")
        assert "净撤回 0 步" not in str(rep.get("error") or "")

    # G: 2-step popped_total=2 -> redo recovers ONLY 1 of 2 then errors -> live readback matches chain_hashes[1] -> EXACT undone=1!
    rep_g, _ = _run_scenario("partial_1_of_2_then_error", two_step=True)
    assert rep_g["status"] == "recovery_failed" and rep_g["undone"] == 1 and rep_g["undoneConfirmed"] is True
    assert rep_g["canvasState"] == "changed" and "净撤回 1 步" in str(rep_g.get("error") or "")


def test_r8_cluster_lower_bound_markdown_export_and_extra_rdb_anomalies(tmp_path):
    """P2-4: Unlocated items lower-bound clusters, truthful Markdown export, & extra RDB XML/JSON anomaly guards."""
    from agent_core.session_store import render_transcript_markdown
    from agent_core.tools.rdb_parser import parse_klink_rdb_summary, parse_lyrdb_xml

    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    # 1. 5 violations where only 2 carry geometry -> clusters_is_lower_bound MUST be True!
    xml_unlocated = (
        '<?xml version="1.0" encoding="utf-8"?><report-database>'
        '<top-cell>TOP</top-cell>'
        '<categories><category><name>M3.S</name><description>Min space 0.03 um</description></category></categories>'
        '<cells><cell><name>TOP</name></cell></cells>'
        '<items>'
        '<item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,4)/(0.02,0;0.02,4)</value></values></item>'
        '<item><category>M3.S</category><cell>TOP</cell><values><value>edge-pair: (30,0;30,4)/(30.02,0;30.02,4)</value></values></item>'
        '<item><category>M3.S</category><cell>TOP</cell><values><value>unlocated marker A</value></values></item>'
        '<item><category>M3.S</category><cell>TOP</cell><values><value>unlocated marker B</value></values></item>'
        '<item><category>M3.S</category><cell>TOP</cell><values/></item>'
        '</items></report-database>'
    )
    px = parse_lyrdb_xml(xml_unlocated)
    assert px["ok"] is True and px["total_violations"] == 5 and px["located_items"] == 2 and px["total_clusters"] == 2

    out_u = tmp_path / "unlocated.lyrdb"

    def _fk_u(m, p=None, t=10.0):
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if m == "drc.run":
            target = Path((p or {}).get("output_rdb") or out_u)
            target.write_text(xml_unlocated, encoding="utf-8")
            return {"ok": True, "output_rdb": str(target), "audited_cell": "TOP"}
        return {"ok": True}

    emitted_u: list[dict[str, Any]] = []
    r_u = drc_tool.handler(
        {"code": "input(3,0).space(0.03.um).output('M3.S')", "output_rdb": str(out_u)},
        ToolContext(klink_call=_fk_u, active_cell="TOP", emit_update=lambda u: emitted_u.append(u)),
    )
    assert r_u.ok is True
    du = json.loads(r_u.model_text)
    assert du["violations"] == 5 and du["clusters_is_lower_bound"] is True
    assert "至少 2 个违例簇" in r_u.ui_summary
    card_u = [e for e in emitted_u if e.get("sessionUpdate") == "drc_clusters"][-1]
    assert card_u["clustersIsLowerBound"] is True

    # 2. Markdown export for drc_clusters: lower-bound, >8 truncated, and non-empty rule label from categories/primary_kind!
    md_30 = render_transcript_markdown(
        [
            {
                "kind": "drc_clusters",
                "totalViolations": 30,
                "totalClusters": 30,
                "countIsLowerBound": False,
                "clustersIsLowerBound": False,
                "clusters": [
                    {"cluster_id": f"C{i+1:02d}", "categories": ["M3.S"], "primary_kind": "min_space", "layers": ["3/0"], "count": 1}
                    for i in range(8)
                ],
            }
        ]
    )
    assert "共 30 处，共 30 个违例簇，当前列出前 8 个" in md_30
    assert "规则 `M3.S`" in md_30 and "规则 ``" not in md_30

    md_lb = render_transcript_markdown(
        [
            {
                "kind": "drc_clusters",
                "totalViolations": 5,
                "totalClusters": 2,
                "countIsLowerBound": False,
                "clustersIsLowerBound": True,
                "clusters": [
                    {"cluster_id": "C01", "primary_kind": "min_space", "layers": ["3/0"], "count": 1},
                    {"cluster_id": "C02", "categories": ["M3.S"], "layers": ["3/0"], "count": 1},
                ],
            }
        ]
    )
    assert "共 5 处，至少 2 个违例簇" in md_lb
    assert "规则 `min_space`" in md_lb and "规则 `M3.S`" in md_lb

    # 3. Structural empty <report-database/> XML MUST fail closed!
    assert parse_lyrdb_xml('<?xml version="1.0"?><report-database/>')["ok"] is False

    # 4. Multi-key node (`sub_categories: []` + `children: [{count: 1}]`) MUST NOT break early!
    p_multi = parse_klink_rdb_summary(
        {
            "total_items": 0,
            "categories": [
                {"name": "M", "count": 0, "sub_categories": [], "children": [{"name": "S", "count": 1, "children": []}]}
            ],
        }
    )
    assert p_multi["ok"] is True and p_multi["total_violations"] == 1

    # 5. Extra summary anomaly guards: errors (plural), incomplete/partial/timed_out, non-bool flags, bad multiplicity, explicit False + rdb_num_items=0!
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "errors": ["boom"]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "incomplete": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "partial": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "timed_out": True})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "truncated": "yes"})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [], "subcategories_checked": "false"})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "rdb_num_items": 0, "subcategories_checked": False, "categories": []})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 1, "categories": [{"name": "M", "count": 1, "children": []}], "items": [{"category": "M", "multiplicity": "bad"}]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 1, "categories": [{"name": "M", "count": 1, "children": []}], "items": [{"category": "M", "multiplicity": 0}]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 1, "categories": [{"name": "M", "count": 1, "children": []}], "items": [{"category": "M", "errors": ["e"]}]})["ok"] is False


# ---------------------------------------------------------------------------
# Round-9 Independent Opus Red-Team Remediation Regression Suite (v0.5.10)
# Covers all 5 Opus audit findings:
#   P1-1: Fail-closed hierarchy guard on child RPC timeout, deep (>4 & >12) hierarchies, and unverifiable overlapping instances
#   P2-2: Explicit child sub-cell `cell="SUB"` target preserves `TOP` report (in plan, harness, and batch) while rejecting sibling top cell `ALT`
#   P2-3 & P3-4: Exact KLayout acute-hairpin bevel polygon & circumscribed semi-ellipse round caps (`bgn_ext != hw`)
#   P3-5: Child-node non-boolean truncation/status flags & zero-cluster lower-bound Markdown phrasing
# ---------------------------------------------------------------------------


def test_r9_hierarchy_fail_closed_on_child_timeout_deep_levels_and_unverifiable_instance():
    """P1-1: Never fall open to blind TOP patching when child instance.query fails, hierarchy is deep, or child geometry is unverifiable."""
    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    fix_tool = reg.get("drc_apply_fix")
    assert plan_tool is not None and fix_tool is not None

    idt = {"dx_dbu": 0, "dy_dbu": 0, "rotation_deg": 0.0, "mirror": False, "magnification": 1.0}
    cluster = {
        "cluster_id": "C01",
        "cell": "TOP",
        "primary_kind": "min_space",
        "layers": ["3/0"],
        "categories": ["M3.S"],
        "bbox_um": [4.00, 4.0, 4.02, 8.0],
        "context_window_um": [-4.0, -4.0, 12.02, 16.0],
        "worst_actual_um": 0.02,
        "required_um": 0.03,
        "count": 1,
        "sample_items": [{"geometry": {"kind": "edge_pair", "edges": [[4.00, 4.0, 4.00, 8.0], [4.02, 4.0, 4.02, 8.0]]}}],
    }
    leaf_shapes = [
        {"type": "box", "layer": "3/0", "bbox_dbu": [3000, 4000, 4000, 8000]},
        {"type": "box", "layer": "3/0", "bbox_dbu": [4020, 4000, 5020, 8000]},
    ]

    def _inst(child: str, csl: dict[str, Any]) -> dict[str, Any]:
        return {"child": child, "bbox_dbu": [3000, 4000, 5020, 8000], "trans": dict(idt), "child_shapes_by_layer": csl}

    # A. Child instance.query(MID) raises TimeoutError inside full-trans branch -> MUST fail closed (both plan & batch)!
    writes_a: list[str] = []

    def fk_a(m: str, p=None, t: float = 10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "top_cells": ["TOP"]}
        if m == "shape.query":
            return {"shapes": [], "truncated": False}
        if m == "instance.query":
            if p["parent"] == "TOP":
                return {"parent": "TOP", "instances": [_inst("MID", {})], "truncated": False}
            raise TimeoutError("instance.query(MID) timed out")
        if m in ("shape.insert_many", "shape.transform", "shape.delete"):
            writes_a.append(m)
        return {"ok": True}

    ctx_a = ToolContext(klink_call=fk_a, active_cell="TOP", dbu=0.001)
    ctx_a.last_drc_code = 'input(3,0).space(0.03.um).output("M3.S")'
    ctx_a.last_drc_report = {"cell": "TOP", "total_violations": 1, "categories": [], "clusters": [cluster]}
    ra = plan_tool.handler({"cluster_id": "C01"}, ctx_a)
    assert ra.ok is False and "MID" in ra.ui_summary
    ba = fix_tool.handler({"cluster_id": "ALL"}, ctx_a)
    assert ba.ok is True and json.loads(ba.model_text)["fixed_count"] == 0 and writes_a == []

    # B1. 6-level realistic hierarchy TOP->L1->L2->L3->L4->L5->LEAF -> traverses to LEAF and fails closed naming LEAF!
    chain_6 = {"TOP": "L1", "L1": "L2", "L2": "L3", "L3": "L4", "L4": "L5", "L5": "LEAF"}

    def fk_b6(m: str, p=None, t: float = 10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "top_cells": ["TOP"]}
        if m == "shape.query":
            return {"shapes": leaf_shapes if p.get("cell") == "LEAF" else [], "truncated": False}
        if m == "instance.query":
            ch = chain_6.get(p["parent"])
            if not ch:
                return {"parent": p["parent"], "instances": [], "truncated": False}
            csl = {"3/0": {"count": 2, "non_text": 2}} if ch == "LEAF" else {}
            return {"parent": p["parent"], "instances": [_inst(ch, csl)], "truncated": False}
        return {"ok": True}

    ctx_b6 = ToolContext(klink_call=fk_b6, active_cell="TOP", dbu=0.001)
    ctx_b6.last_drc_report = {"cell": "TOP", "total_violations": 1, "categories": [], "clusters": [cluster]}
    rb6 = plan_tool.handler({"cluster_id": "C01"}, ctx_b6)
    assert rb6.ok is False and "LEAF" in rb6.ui_summary

    # B2. 15-level hierarchy exceeding max_depth=12 -> hits depth cap and STILL fails closed (0 top candidates)!
    chain_15 = {("TOP" if i == 0 else f"D{i}"): (f"D{i+1}" if i < 14 else "DEEP_LEAF") for i in range(15)}

    def fk_b15(m: str, p=None, t: float = 10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "top_cells": ["TOP"]}
        if m == "shape.query":
            return {"shapes": leaf_shapes if p.get("cell") == "DEEP_LEAF" else [], "truncated": False}
        if m == "instance.query":
            ch = chain_15.get(p["parent"])
            if not ch:
                return {"parent": p["parent"], "instances": [], "truncated": False}
            csl = {"3/0": {"count": 2, "non_text": 2}} if ch == "DEEP_LEAF" else {}
            return {"parent": p["parent"], "instances": [_inst(ch, csl)], "truncated": False}
        return {"ok": True}

    ctx_b15 = ToolContext(klink_call=fk_b15, active_cell="TOP", dbu=0.001)
    ctx_b15.last_drc_report = {"cell": "TOP", "total_violations": 1, "categories": [], "clusters": [cluster]}
    rb15 = plan_tool.handler({"cluster_id": "C01"}, ctx_b15)
    assert rb15.ok is False

    # C. Overlapping instance SUB whose shapes carry an unresolvable layer alias ("CUSTOM_M3") alongside wrong-layer decoy ->
    #    fails closed naming SUB while STILL excluding DECOY_M1!
    def fk_c(m: str, p=None, t: float = 10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "top_cells": ["TOP"]}
        if m == "shape.query":
            if p.get("cell") == "SUB":
                return {"shapes": [dict(s, layer="CUSTOM_M3") for s in leaf_shapes], "truncated": False}
            return {"shapes": [], "truncated": False}
        if m == "instance.query":
            if p["parent"] == "TOP":
                return {
                    "parent": "TOP",
                    "instances": [
                        _inst("DECOY_M1", {"1/0": {"count": 1, "non_text": 1}}),
                        _inst("SUB", {"3/0": {"count": 2, "non_text": 2}}),
                    ],
                    "truncated": False,
                }
            return {"parent": p["parent"], "instances": [], "truncated": False}
        return {"ok": True}

    ctx_c = ToolContext(klink_call=fk_c, active_cell="TOP", dbu=0.001)
    ctx_c.last_drc_report = {"cell": "TOP", "total_violations": 1, "categories": [], "clusters": [cluster]}
    rc = plan_tool.handler({"cluster_id": "C01"}, ctx_c)
    assert rc.ok is False and "SUB" in rc.ui_summary and "DECOY_M1" not in rc.ui_summary


def test_r9_explicit_subcell_target_preserves_top_drc_report_while_foreign_top_cell_rejected(tmp_path, monkeypatch):
    """P2-2: Passing cell='SUB' (a child cell under active view TOP) must preserve TOP's DRC report in plan, harness, and batch fix."""
    gds = tmp_path / "r9_subcell.gds"
    gds.write_bytes(b"")
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)

    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    fix_tool = reg.get("drc_apply_fix")

    sub_shapes = [
        {"type": "box", "layer": "3/0", "bbox_dbu": [3000, 4000, 4000, 8000]},
        {"type": "box", "layer": "3/0", "bbox_dbu": [4020, 4000, 5020, 8000]},
    ]
    fixed_flag = [False]

    def fk(m: str, p=None, t: float = 10.0):
        p = p or {}
        if m == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "top_cells": ["TOP", "ALT"], "dbu": 0.001, "layers": ["3/0"]}
        if m == "edit.status":
            return {"has_undo": False, "has_redo": False, "undo_label": "", "redo_label": ""}
        if m == "shape.query":
            return {"shapes": list(sub_shapes) if p.get("cell") == "SUB" else [], "truncated": False}
        if m == "instance.query":
            if p.get("parent") == "TOP":
                return {"parent": "TOP", "instances": [{"child": "SUB", "bbox_dbu": [3000, 4000, 5020, 8000]}], "truncated": False}
            return {"parent": p.get("parent"), "instances": [], "truncated": False}
        if m == "shape.transform":
            if p.get("cell") == "SUB":
                fixed_flag[0] = True
            return {"ok": True, "transformed": 1}
        if m == "drc.run":
            n_v = 0 if fixed_flag[0] else 1
            items = (
                [{"category": "M3.S", "cell": "SUB", "text": "edge-pair: (4.00,4.0;4.00,8.0)/(4.02,4.0;4.02,8.0)"}]
                if n_v
                else []
            )
            return {
                "ok": True,
                "audited_cell": "TOP",
                "rdb_summary": {
                    "total_items": n_v,
                    "subcategories_checked": True,
                    "categories": [{"name": "M3.S", "description": "Min space 0.03 um on 3/0", "count": n_v, "children": []}],
                    "items": items,
                },
            }
        return {"ok": True}

    # 1. Through full AgentHarness: Turn 1 runs DRC on TOP (cluster cell='SUB') -> Turn 2 passes explicit cell='SUB' to drc_repair_plan!
    shared: dict[str, Any] = {}
    store = SessionStore(str(gds), root=tmp_path / "mem")
    code = 'input(3,0).space(0.03.um).output("M3.S", "Min space 0.03 um on 3/0")'
    AgentHarness(
        provider=_ScriptedProvider([ProviderTurn(tool_calls=[_tc("d1", "drc_run", {"code": code})]), ProviderTurn(content="ok")]),
        registry=reg,
        store=store,
        klink_call=fk,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
        session_state=shared,
    ).run_turn("drc", access_mode="local")

    captured_plan: list[ToolResult] = []
    orig_ph = plan_tool.handler
    plan_tool.handler = lambda a, c: (captured_plan.append((r := orig_ph(a, c))) or r)
    try:
        AgentHarness(
            provider=_ScriptedProvider([ProviderTurn(tool_calls=[_tc("p1", "drc_repair_plan", {"cluster_id": "C01", "cell": "SUB"})]), ProviderTurn(content="ok")]),
            registry=reg,
            store=store,
            klink_call=fk,
            emit_update=lambda _u: None,
            request_permission=lambda _p: "allow-once",
            session_state=shared,
        ).run_turn("plan sub", access_mode="local")
    finally:
        plan_tool.handler = orig_ph
    assert captured_plan[-1].ok is True
    pd = json.loads(captured_plan[-1].model_text)
    assert pd["cell"] == "SUB" and len(pd["candidates"]) >= 2

    # 2. Batch auto-fix (`cluster_id='ALL'`) on TOP report containing a SUB cluster repairs SUB cleanly without dropping TOP's report!
    ctx_b = ToolContext(klink_call=fk, active_cell="TOP", dbu=0.001)
    ctx_b.last_drc_code = code
    reg.get("drc_run").handler({"code": code}, ctx_b)
    rb = fix_tool.handler({"cluster_id": "ALL"}, ctx_b)
    assert rb.ok is True and json.loads(rb.model_text)["fixed_count"] == 1 and fixed_flag[0] is True

    # 3. Control: Explicitly requesting sibling top-level cell `ALT` while active view is `TOP` MUST be rejected!
    ctx_alt = ToolContext(klink_call=fk, active_cell="TOP", dbu=0.001)
    ctx_alt.last_drc_report = {"cell": "TOP", "total_violations": 1, "categories": [], "clusters": [pd]}
    r_alt = plan_tool.handler({"cluster_id": "C01", "cell": "ALT"}, ctx_alt)
    assert r_alt.ok is False and "ALT" in r_alt.ui_summary and "TOP" in r_alt.ui_summary


def test_r9_acute_hairpin_bevel_semi_ellipse_round_caps_child_rdb_flags_and_zero_cluster_md():
    """P2-3, P3-4, P3-5: Exact acute-hairpin bevel, semi-ellipse round cap, child non-bool flags, and zero-cluster MD."""
    from agent_core.session_store import render_transcript_markdown
    from agent_core.tools.drc_repair import _shape_dist_to_point
    from agent_core.tools.rdb_parser import parse_klink_rdb_summary

    # 1. Acute hairpin path [(0,0), (6000,0), (1000,3000)], w=2000, bgn_ext=0, end_ext=0 (exact KLayout bbox [0,-1000,7372,3857])
    hairpin = {
        "type": "path",
        "points_dbu": [[0, 0], [6000, 0], [1000, 3000]],
        "width_dbu": 2000,
        "bbox_dbu": [0, -1000, 7372, 3857],
    }
    # Both interior wedge points must be inside solid metal (dist == 0), while clipped outer miter corner (7.133, -0.948) is outside!
    assert _shape_dist_to_point(hairpin, 6.163, -0.075, 0.001, 0.0) <= 1e-9
    assert _shape_dist_to_point(hairpin, 2.671, 0.895, 0.001, 0.0) <= 1e-9
    assert _shape_dist_to_point(hairpin, 7.133, -0.948, 0.001, 0.0) > 0.05

    # 2. Semi-ellipse round cap (`bgn_ext=2000 != hw=1000, round=True`): (-1.657, 0.701) lies outside semi-ellipse, (-1.90, 0.0) inside!
    round_ell = {
        "type": "path",
        "points_dbu": [[0, 0], [4000, 0]],
        "width_dbu": 2000,
        "bgn_ext_dbu": 2000,
        "end_ext_dbu": 2000,
        "round": True,
        "bbox_dbu": [-2000, -1000, 6000, 1000],
    }
    assert _shape_dist_to_point(round_ell, -1.90, 0.0, 0.001, 0.0) <= 1e-9
    assert _shape_dist_to_point(round_ell, -1.657, 0.701, 0.001, 0.0) > 0.02

    # 3. Child category node non-boolean truncation flags & abnormal status MUST fail closed!
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [{"name": "M", "count": 0, "children": [], "truncated": "yes"}]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [{"name": "M", "count": 0, "children": [], "incomplete": 1}]})["ok"] is False
    assert parse_klink_rdb_summary({"total_items": 0, "categories": [{"name": "M", "count": 0, "children": [], "status": "error"}]})["ok"] is False

    # 4. Zero-cluster lower-bound Markdown export uses natural phrasing ("违例簇数待定位") instead of "至少 0 个违例簇"
    md = render_transcript_markdown(
        [{"kind": "drc_clusters", "totalViolations": 5, "totalClusters": 0, "clustersIsLowerBound": True, "clusters": []}]
    )
    assert "共 5 处，违例簇数待定位" in md and "至少 0 个" not in md








