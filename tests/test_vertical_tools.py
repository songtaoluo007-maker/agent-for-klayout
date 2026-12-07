"""Tests for KLayout vertical tools (observe, build, verify, DRC, meta)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.tools.registry import ToolContext, build_default_registry


def _make_fake_klink(log: list):
    def _call(method, params=None, timeout=20.0):
        log.append((method, dict(params or {})))
        if method == "layout.info":
            return {
                "has_view": True,
                "file": "D:/chip/demo.gds",
                "cell": "TOP",
                "dbu": 0.001,
                "top_cells": ["TOP"],
                "layers": [{"layer": 1, "datatype": 0, "name": "M1"}, {"layer": 2, "datatype": 0, "name": "M2"}],
            }
        if method == "view.viewport":
            return {"bbox_um": [-100, -100, 100, 100], "width_px": 800, "height_px": 600}
        if method == "layer.list":
            return {"layers": [{"layer": 1, "datatype": 0, "name": "M1"}, {"layer": 2, "datatype": 0, "name": "M2"}]}
        if method == "cell.list":
            return {"total": 2, "cells": [{"name": "TOP", "bbox_um": [0, 0, 200, 150], "is_top": True}]}
        if method == "cell.tree":
            return {"name": "TOP", "children": []}
        if method == "instance.query":
            return {"instances": [{"child": "PAD", "origin_um": [10, 10], "bbox_um": [0, 0, 200, 150]}]}
        if method == "instance.insert_pcell":
            return {"variant_cell": "Basic.CIRCLE$1", "bbox_um": [-10, -10, 10, 10]}
        if method == "drc.run":
            return {"rdb_summary": {"total_items": 0, "categories": []}}
        if method == "view.screenshot":
            return {"width_px": 800, "height_px": 600, "data_url": "data:image/png;base64,AAAA"}
        if method == "edit.undo":
            return {"undone": True, "has_undo": True}
        return {"ok": True}

    return _call


def test_region_occupancy_computes_four_collision_free_slots():
    log = []
    reg = build_default_registry()
    ctx = ToolContext(klink_call=_make_fake_klink(log))
    res = reg.get("region_occupancy").handler(
        {"needed_width_um": 100, "needed_height_um": 80, "margin_um": 50}, ctx
    )
    assert res.ok is True
    data = json.loads(res.model_text)
    assert data["occupied_bbox_um"] == [0.0, 0.0, 200.0, 150.0]
    assert data["recommended_slots"]["west"][2] == -50.0  # 0 - 50 margin
    assert data["recommended_slots"]["east"][0] == 250.0  # 200 + 50 margin
    assert data["recommended_slots"]["north"][1] == 200.0  # 150 + 50 margin
    assert data["recommended_slots"]["south"][3] == -50.0  # 0 - 50 margin


def test_place_pcell_with_static_conversion_and_boolean_and_drc():
    log = []
    reg = build_default_registry()
    ctx = ToolContext(klink_call=_make_fake_klink(log))

    r_pc = reg.get("place_pcell").handler(
        {
            "pcell": "CIRCLE",
            "layer": "2/0",
            "params": {"radius": 10.0, "npoints": 64},
            "position_um": [50.0, 50.0],
            "convert_to_static": True,
        },
        ctx,
    )
    assert r_pc.ok is True
    assert r_pc.undo_steps == 2
    assert any(m == "pcell.convert_to_static" for m, _ in log)

    r_bool = reg.get("geometry_boolean").handler(
        {"layer_a": "1/0", "layer_b": "2/0", "op": "not", "out_layer": "3/0"}, ctx
    )
    assert r_bool.ok is True
    assert any(m == "geometry.boolean" and p["op"] == "not" for m, p in log)

    r_drc = reg.get("drc_run").handler(
        {
            "quick_rules": [
                {"kind": "min_width", "layer": "1/0", "value_um": 2.0},
                {"kind": "min_space", "layer": "1/0", "value_um": 1.5},
            ]
        },
        ctx,
    )
    assert r_drc.ok is True
    assert r_drc.verify_status == "passed"
    drc_call = [p for m, p in log if m == "drc.run"][0]
    assert "width(2.0000.um)" in drc_call["code"]
    assert "space(1.5000.um)" in drc_call["code"]


def test_layout_verify_detects_clearance_failure_and_pass():
    log = []
    reg = build_default_registry()
    ctx = ToolContext(klink_call=_make_fake_klink(log))
    ctx.existing_bboxes = [[0.0, 0.0, 200.0, 150.0]]

    # Too close (gap = 20 < 50)
    r_fail = reg.get("layout_verify").handler(
        {"target_bbox_um": [-120.0, 0.0, -20.0, 100.0], "min_gap_um": 50.0}, ctx
    )
    assert r_fail.verify_status == "failed"

    # Safe gap (gap = 60 >= 50)
    r_pass = reg.get("layout_verify").handler(
        {"target_bbox_um": [-160.0, 0.0, -60.0, 100.0], "min_gap_um": 50.0}, ctx
    )
    assert r_pass.verify_status == "passed"


def test_lookup_klayout_tip_and_update_plan():
    events = []
    reg = build_default_registry()
    ctx = ToolContext(klink_call=lambda m, p=None, t=10: {}, emit_update=events.append)

    r_tip = reg.get("lookup_klayout_tip").handler({"query": "Edit in place 阵列 怎么单独改一颗"}, ctx)
    assert r_tip.ok is True
    assert "Resolve Arrays" in r_tip.model_text or "Edit in Place" in r_tip.model_text

    r_plan = reg.get("update_plan").handler(
        {
            "summary": "画 4 焊盘测试结构",
            "steps": [
                {"title": "检查图层与空地", "status": "done"},
                {"title": "生成焊盘与护环", "status": "in_progress"},
            ],
        },
        ctx,
    )
    assert r_plan.ok is True
    assert events[-1]["sessionUpdate"] == "plan_update"
    assert len(events[-1]["steps"]) == 2
