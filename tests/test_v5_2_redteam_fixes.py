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



