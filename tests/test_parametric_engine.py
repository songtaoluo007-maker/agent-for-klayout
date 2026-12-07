"""Tests for deterministic grid-snapped parametric layout primitives engine."""

from __future__ import annotations

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.tools.parametric import (
    GENERATORS,
    gen_alignment_mark,
    gen_bus_route,
    gen_guard_ring,
    gen_interdigitated,
    gen_meander,
    gen_pad_array,
    gen_regular_polygon,
    gen_taper,
    gen_via_array,
)
from agent_core.tools.registry import ToolContext, build_default_registry


def test_pad_array_with_passivation_opening_and_overlap_guard():
    out = gen_pad_array(
        {
            "rows": 1,
            "cols": 4,
            "pad_w_um": 80,
            "pad_h_um": 80,
            "pitch_x_um": 120,
            "origin_um": [0, 0],
            "layer": "10/0",
            "opening_layer": "11/0",
            "opening_inset_um": 5,
        },
        dbu=0.001,
    )
    assert len(out.items) == 8  # 4 metal + 4 openings
    assert out.layers == ["10/0", "11/0"]
    assert out.bbox_um == [-40.0, -40.0, 400.0, 40.0]

    with pytest.raises(ValueError, match="重叠"):
        gen_pad_array({"cols": 4, "pad_w_um": 80, "pitch_x_um": 60})


def test_guard_ring_with_opening_extra_layer_and_vias():
    out = gen_guard_ring(
        {
            "target_bbox_um": [0, 0, 100, 100],
            "clearance_um": 10,
            "ring_width_um": 8,
            "layer": "1/0",
            "extra_layers": ["2/0"],
            "via_layer": "3/0",
            "via_size_um": 2,
            "via_pitch_um": 6,
            "opening_side": "south",
            "opening_width_um": 20,
        },
        dbu=0.001,
    )
    assert out.bbox_um == [-18.0, -18.0, 118.0, 118.0]
    assert out.layers == ["1/0", "2/0", "3/0"]
    # South split into 2 strips + N + W + E = 5 strips * 2 metal layers = 10 metal boxes + stitched vias
    metal1 = [it for it in out.items if it["layer"] == 1]
    vias = [it for it in out.items if it["layer"] == 3]
    assert len(metal1) == 5
    assert len(vias) > 10


def test_via_array_centered_and_bounded():
    out = gen_via_array(
        {
            "bbox_um": [0, 0, 20, 20],
            "via_size_um": 2,
            "via_pitch_um": 4,
            "enclosure_um": 2,
            "via_layer": "5/0",
            "bottom_layer": "4/0",
            "top_layer": "6/0",
        }
    )
    vias = [it for it in out.items if it["layer"] == 5]
    # avail = 16 -> floor((16-2)/4)+1 = 4 -> 4x4 = 16 vias
    assert len(vias) == 16
    assert out.layers == ["4/0", "5/0", "6/0"]


def test_all_remaining_primitives_generate_valid_geometry():
    cross = gen_alignment_mark({"style": "cross", "center_um": [10, 20], "size_um": 40, "arm_width_um": 6, "layer": "2/0"})
    assert len(cross.items) == 3

    fids = gen_alignment_mark({"style": "corner_fids", "target_bbox_um": [0, 0, 100, 100], "size_um": 15, "gap_um": 5, "omit_corners": ["NE"], "layer": "2/0"})
    assert len(fids.items) == 3

    meander = gen_meander({"origin_um": [0, 0], "width_um": 2, "pitch_um": 6, "span_um": 50, "turns": 5, "layer": "1/0"})
    assert meander.items[0]["kind"] == "path"
    assert len(meander.items[0]["points_um"]) == 10

    taper = gen_taper({"start_um": [0, 0], "end_um": [40, 0], "start_width_um": 10, "end_width_um": 2, "layer": "1/0"})
    assert taper.items[0]["kind"] == "polygon"
    assert len(taper.items[0]["points_um"]) == 4

    idt = gen_interdigitated({"origin_um": [0, 0], "finger_length_um": 30, "finger_width_um": 2, "finger_gap_um": 2, "num_fingers": 6, "layer": "1/0"})
    assert len(idt.items) == 8  # 2 buses + 6 fingers

    bus = gen_bus_route({"waypoints_um": [[0, 0], [50, 0], [50, 50]], "num_traces": 4, "trace_width_um": 2, "trace_space_um": 2, "layer": "1/0"})
    assert len(bus.items) == 4
    assert all(it["kind"] == "path" for it in bus.items)

    octa = gen_regular_polygon({"center_um": [0, 0], "radius_um": 10, "sides": 8, "layer": "1/0"})
    assert len(octa.items[0]["points_um"]) == 8
    assert len(GENERATORS) == 9


def test_draw_parametric_tool_cell_first_workflow():
    calls = []

    def fake_klink(method, params, timeout=20.0):
        calls.append((method, params))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "cell.create":
            return {"name": params["name"], "cell_index": 7}
        return {"ok": True}

    reg = build_default_registry()
    tool = reg.get("draw_parametric")
    ctx = ToolContext(klink_call=fake_klink)
    res = tool.handler(
        {
            "primitive": "pad_array",
            "cell_name": "GSG_PADS_4",
            "place_at_um": [100, 200],
            "params": {"cols": 4, "pad_w_um": 60, "pitch_x_um": 100, "layer": "2/0"},
        },
        ctx,
    )
    assert res.ok is True
    assert res.created_cells == ["GSG_PADS_4"]
    assert res.undo_steps == 3  # cell.create + shape.insert_many + instance.insert
    methods = [m for m, _p in calls]
    assert "cell.create" in methods
    assert "shape.insert_many" in methods
    assert "instance.insert" in methods
