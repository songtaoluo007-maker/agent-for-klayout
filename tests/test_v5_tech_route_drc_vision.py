"""Comprehensive v5.0 test suite: .lyrdb parser, .lyp/.lyt/.drc tech ingest,
intent-driven routing, bounded DRC auto-repair with backtracking, and Vision Critic.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_PY = ROOT / "plugin" / "python"
if str(PLUGIN_PY) not in sys.path:
    sys.path.insert(0, str(PLUGIN_PY))

from agent_core.acp_server import AcpAgentServer
from agent_core.knowledge.skills import list_available_skills, load_skill
from agent_core.knowledge.tech_ingest import (
    discover_and_ingest_tech,
    format_tech_summary_for_context,
    parse_drc_rules_conservative,
    parse_lyp_xml,
    parse_lyt_file,
    resolve_layer_name,
)
from agent_core.memory.store import MemoryStore
from agent_core.providers.base import ProviderTurn
from agent_core.tools.drc_repair import generate_bounded_repair_menu
from agent_core.tools.rdb_parser import (
    cluster_violations,
    infer_rule_semantics,
    parse_klink_rdb_summary,
    parse_lyrdb_xml,
    parse_rdb_value,
)
from agent_core.tools.registry import ToolContext, build_default_registry
from agent_core.tools.route import audit_routing_result, compute_length_matched_manhattan_bundle
from agent_core.tools.verify import _build_quick_drc_code, _ensure_report_output_rdb
from agent_core.tools.vision_critic import annotate_layout_image_for_vlm, parse_critic_json


SAMPLE_LYRDB_XML = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <description>Demo DRC Run</description>
  <top-cell>TOP</top-cell>
  <categories>
    <category>
      <name>M1</name>
      <description>Metal1 Rules</description>
      <categories>
        <category>
          <name>S_11_0</name>
          <description>Space &lt; 2.0 um on 11/0</description>
        </category>
        <category>
          <name>W_11_0</name>
          <description>Width &lt; 1.5 um on 11/0</description>
        </category>
      </categories>
    </category>
    <category>
      <name>AREA_11_0</name>
      <description>Area &lt; 4.0 um2 on 11/0</description>
    </category>
  </categories>
  <items>
    <item>
      <category>'M1.S_11_0'</category>
      <cell>'TOP'</cell>
      <multiplicity>1</multiplicity>
      <values>
        <value>edge-pair: (10.0, 0.0; 10.0, 20.0) | (11.2, 0.0; 11.2, 20.0)</value>
      </values>
    </item>
    <item>
      <category>'M1.S_11_0'</category>
      <cell>'TOP'</cell>
      <multiplicity>1</multiplicity>
      <values>
        <value>edge-pair: (10.0, 21.0; 10.0, 25.0) | (11.4, 21.0; 11.4, 25.0)</value>
      </values>
    </item>
    <item>
      <category>'M1.W_11_0'</category>
      <cell>'TOP'</cell>
      <multiplicity>1</multiplicity>
      <values>
        <value>edge-pair: (200.0, 200.0; 200.0, 210.0) | (201.0, 200.0; 201.0, 210.0)</value>
      </values>
    </item>
    <item>
      <category>'AREA_11_0'</category>
      <cell>'TOP'</cell>
      <multiplicity>1</multiplicity>
      <values>
        <value>polygon: (500,500; 501,500; 501,501; 500,501)</value>
      </values>
    </item>
  </items>
</report-database>
"""

SAMPLE_LYP_XML = """<?xml version="1.0" encoding="utf-8"?>
<layer-properties>
  <properties>
    <name>Metals</name>
    <source>*/*@*</source>
    <group-members>
      <properties>
        <name>M1 - Gate Metal</name>
        <source>11/0@1</source>
        <frame-color>#2563EB</frame-color>
        <fill-color>#93C5FD</fill-color>
        <visible>true</visible>
      </properties>
      <properties>
        <name>M2</name>
        <source>13/0@1</source>
        <frame-color>#DC2626</frame-color>
        <fill-color>#FCA5A5</fill-color>
        <visible>true</visible>
      </properties>
    </group-members>
  </properties>
  <properties>
    <name>VIA1</name>
    <source>12/0@1</source>
    <frame-color>#16A34A</frame-color>
    <visible>true</visible>
  </properties>
</layer-properties>
"""

SAMPLE_DRC_TEXT = """# Sample Foundry DRC Deck
report("Demo Deck")
m1 = input(11, 0)
v1 = input(12, 0)
m2 = input(13, 0)
m1.width(2.0.um).output("M1_W", "M1 min width 2.0 um")
m1.space(3.0.um).output("M1_S", "M1 min space 3.0 um")
m1.enclosing(v1, 1.2.um).output("V1_ENC", "M1 enclosure of V1")
m1.with_area(nil, 6.0.um2).output("M1_A", "M1 min area")
[m1, m2].each do |ly|
  ly.space(1.0.um).output("DYN")
end
"""


def _make_tiny_png_data_url(w: int = 320, h: int = 240, color: tuple[int, int, int] = (20, 24, 32)) -> str:
    from PIL import Image

    im = Image.new("RGB", (w, h), color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------------------
# Phase 1A: .lyrdb Parser & drc_run Bug Fix
# ---------------------------------------------------------------------------


def test_rdb_value_and_lyrdb_xml_clustering():
    ep = parse_rdb_value("edge-pair: (0, 0; 0, 10) | (1.25, 0; 1.25, 10)")
    assert ep is not None
    assert ep["kind"] == "edge_pair"
    assert ep["actual_dist_um"] == pytest.approx(1.25, abs=1e-5)
    assert ep["normal_vec"] == [1.0, 0.0]

    # KLayout uses `/` separator for asymmetric edge-pairs (`enclosing` / `separation` / `overlap`)!
    ep_asym = parse_rdb_value("edge-pair: (100,0.083;100,5.917)/(100.4,1;100.4,5)")
    assert ep_asym is not None
    assert ep_asym["kind"] == "edge_pair"
    assert ep_asym["actual_dist_um"] == pytest.approx(0.4, abs=1e-5)
    assert ep_asym["normal_vec"] == [1.0, 0.0]

    bx = parse_rdb_value("box: (10, 20; 14, 25)")
    assert bx is not None and bx["area_um2"] == pytest.approx(20.0)

    poly = parse_rdb_value("polygon: (0,0; 2,0; 2,3; 0,3 / 0.5,0.5; 1,0.5; 1,1; 0.5,1)")
    assert poly is not None and poly["area_um2"] == pytest.approx(6.0)

    parsed = parse_lyrdb_xml(SAMPLE_LYRDB_XML)
    assert parsed["ok"] is True
    assert parsed["total_violations"] == 4
    assert len(parsed["items"]) == 4
    # First two M1.S_11_0 violations are ~1um apart -> merged into 1 cluster;
    # W_11_0 at (200,200) and AREA_11_0 at (500,500) stay separate -> 3 clusters total
    clusters = parsed["clusters"]
    assert len(clusters) == 3
    space_cluster = next(c for c in clusters if c["primary_kind"] == "min_space")
    assert space_cluster["count"] == 2
    assert space_cluster["worst_actual_um"] == pytest.approx(1.2, abs=1e-4)
    assert space_cluster["required_um"] == pytest.approx(2.0, abs=1e-4)
    assert space_cluster["max_deficit_um"] == pytest.approx(0.8, abs=1e-4)
    assert "11/0" in space_cluster["layers"]

    # Fallback summary parser when .lyrdb file is missing
    fb = parse_klink_rdb_summary({"total_items": 3, "categories": [{"name": "M1_SPACE", "description": "Space < 2.0 um", "count": 3}]})
    assert fb["ok"] is True and fb["total_violations"] == 3


def test_drc_run_ensures_output_rdb_and_rejects_exceptions():
    # _ensure_report_output_rdb rewrites 1-arg report and prepends when missing
    c1 = _ensure_report_output_rdb('report("MyDeck")\ninput(1,0).width(2.um).output("W")')
    assert 'report("MyDeck", $output_rdb)' in c1
    c2 = _ensure_report_output_rdb('input(1,0).width(2.um).output("W")')
    assert c2.startswith('report("Agent DRC", $output_rdb)')
    assert _ensure_report_output_rdb('report("OK", $output_rdb)\ninput(1,0)') == 'report("OK", $output_rdb)\ninput(1,0)'

    reg = build_default_registry()
    drc_tool = reg.get("drc_run")
    assert drc_tool is not None

    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_klink_ok(method: str, params: dict[str, Any], timeout: float = 30.0):
        calls.append((method, dict(params)))
        if method == "drc.run":
            rdb_path = params.get("output_rdb")
            assert rdb_path, "drc_run must always supply output_rdb"
            assert "$output_rdb" in params["code"]
            Path(rdb_path).write_text(SAMPLE_LYRDB_XML, encoding="utf-8")
            return {"stdout": "done"}
        return {"ok": True}

    ctx = ToolContext(klink_call=fake_klink_ok, active_cell="TOP", dbu=0.001)
    ctx.tech_profile = {"name_to_ld": {"m1": "11/0", "v1": "12/0"}, "layers": {}}

    # Verify quick_rules resolves physical layer name 'M1' -> '11/0'
    qcode = _build_quick_drc_code(
        [
            {"kind": "min_space", "layer": "M1", "value_um": 2.0},
            {"kind": "separation", "layer": "M1", "other_layer": "V1", "value_um": 1.0},
        ],
        ctx=ctx,
    )
    assert "input(11, 0)" in qcode and "input(12, 0)" in qcode and ".separation(" in qcode

    res = drc_tool.handler({"quick_rules": [{"kind": "min_space", "layer": "M1", "value_um": 2.0}]}, ctx)
    assert res.ok is True
    assert res.verify_status == "failed"
    data = json.loads(res.model_text)
    assert data["violations"] == 4
    assert data["cluster_count"] == 3
    assert ctx.last_drc_report is not None and ctx.last_drc_report["total_violations"] == 4
    assert any(m == "view.highlight" and p.get("color") == "#DC2626" for m, p in calls)

    # Verify Ruby DRC exception is NEVER reported as 0-violation pass!
    def fake_klink_exc(method: str, params: dict[str, Any], timeout: float = 30.0):
        if method == "drc.run":
            return {"exception": "NameError: undefined local variable `m1`"}
        return {}

    ctx_exc = ToolContext(klink_call=fake_klink_exc, active_cell="TOP")
    res_exc = drc_tool.handler({"code": 'report("Bad")\nm1.width(1.um)'}, ctx_exc)
    assert res_exc.ok is False
    assert "异常" in res_exc.ui_summary


# ---------------------------------------------------------------------------
# Phase 1B: .lyp / .lyt / .drc Auto-Ingestion & tech_inspect
# ---------------------------------------------------------------------------


def test_tech_ingest_lyp_lyt_drc_and_memory_persistence(tmp_path: Path):
    lyp_p = tmp_path / "panel.lyp"
    lyp_p.write_text(SAMPLE_LYP_XML, encoding="utf-8")

    lyt_p = tmp_path / "panel.lyt"
    lyt_p.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<technology>
  <name>DemoPanel6G</name>
  <dbu>0.01</dbu>
  <layer-properties-file>panel.lyp</layer-properties-file>
</technology>
""",
        encoding="utf-8",
    )
    drc_p = tmp_path / "panel_rules.drc"
    drc_p.write_text(SAMPLE_DRC_TEXT, encoding="utf-8")
    gds_p = tmp_path / "chip.gds"
    gds_p.write_bytes(b"")

    lyp_parsed = parse_lyp_xml(SAMPLE_LYP_XML)
    assert lyp_parsed["ok"] is True
    assert "11/0" in lyp_parsed["layers"]
    assert lyp_parsed["layers"]["11/0"]["group"] == "Metals"
    assert lyp_parsed["name_to_ld"]["m1"] == "11/0"
    assert lyp_parsed["name_to_ld"]["via1"] == "12/0"

    lyt_parsed = parse_lyt_file(lyt_p)
    assert lyt_parsed["name"] == "DemoPanel6G"
    assert lyt_parsed["dbu"] == pytest.approx(0.01)

    drc_parsed = parse_drc_rules_conservative(SAMPLE_DRC_TEXT)
    assert drc_parsed["ok"] is True
    assert drc_parsed["dynamic_unparsed_count"] >= 1  # Honest dynamic-loop reporting
    kinds = {r["kind"] for r in drc_parsed["rules"]}
    assert {"min_width", "min_space", "enclosure", "min_area"}.issubset(kinds)

    profile = discover_and_ingest_tech(
        layout_path=str(gds_p),
        live_display_list=[
            {"layer": -1, "datatype": -1, "name": "Metals", "visible": True},  # Group header must be skipped!
            {"layer": 11, "datatype": 0, "name": "M1", "visible": True},
        ],
    )
    assert "-1/-1" not in profile["layers"]
    assert profile["tech_meta"]["name"] == "DemoPanel6G"
    assert profile["layer_count"] >= 3
    assert profile["rule_count"] >= 4
    assert resolve_layer_name("M1", profile) == "11/0"
    assert resolve_layer_name("VIA1", profile) == "12/0"
    assert "11/0=M1" in format_tech_summary_for_context(profile)

    # Persist into MemoryStore under tech domain
    mstore = MemoryStore(tmp_path / "agent_home")
    mstore.save_tech_ingest("tech_demo", profile)
    loaded = mstore.load_tech_ingest("tech_demo")
    assert loaded is not None and loaded["tech_meta"]["name"] == "DemoPanel6G"

    # tech_inspect tool works end-to-end
    reg = build_default_registry()
    ti_tool = reg.get("tech_inspect")
    assert ti_tool is not None
    ctx = ToolContext(klink_call=lambda m, p, t=10.0: {"layers": []}, layout_path=str(gds_p))
    res = ti_tool.handler({}, ctx)
    assert res.ok is True
    assert ctx.tech_profile is not None and ctx.tech_profile["layer_count"] >= 3


# ---------------------------------------------------------------------------
# Phase 2: Intent-Driven Routing & Port/Anchor Management
# ---------------------------------------------------------------------------


def test_port_anchor_manage_and_route_auto(monkeypatch: pytest.MonkeyPatch):
    reg = build_default_registry()
    pm_tool = reg.get("port_anchor_manage")
    rt_tool = reg.get("route_auto")
    assert pm_tool is not None and rt_tool is not None

    # Dynamic risk tiers
    assert pm_tool.effective_risk({"action": "list_ports"}) == "read"
    assert pm_tool.effective_risk({"action": "measure_gap"}) == "view"
    assert pm_tool.effective_risk({"action": "mark_ports"}) == "mutate"

    klink_calls: list[tuple[str, dict[str, Any]]] = []
    inserted_by_layer: dict[str, list[dict[str, Any]]] = {}

    def fake_klink(method: str, params: dict[str, Any], timeout: float = 30.0):
        klink_calls.append((method, dict(params)))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.insert_many":
            for it in params.get("items") or []:
                ld = "%d/%d" % (int(it.get("layer", 0)), int(it.get("datatype", 0)))
                inserted_by_layer.setdefault(ld, []).append(
                    {
                        "type": it.get("kind", "path"),
                        "layer": ld,
                        "points_um": it.get("points_um"),
                        "width_um": it.get("width_um"),
                    }
                )
            return {"ok": True}
        if method == "shape.query":
            ly = (params.get("layers") or [""])[0]
            return {"shapes": list(inserted_by_layer.get(ly, [])), "truncated": False}
        if method == "annotation.measure":
            return {
                "measured": True,
                "id": 0,
                "ruler": {"points_um": [[0.0, 0.0], [4.25, 0.0]], "texts": ["4.25"]},
            }
        return {"ok": True}

    ctx = ToolContext(klink_call=fake_klink, active_cell="TOP", dbu=0.001)
    ctx.tech_profile = {"name_to_ld": {"m1": "11/0", "m2": "13/0", "via1": "12/0"}, "layers": {}}

    # mark_ports sends exact klink `port.mark_many` schema (`layer` + `items` + `target_layer` + `orientation`)
    r_mp = pm_tool.handler(
        {
            "action": "mark_ports",
            "ports": [{"name": "P1", "net": "N1", "center_um": [10.0004, 20.0], "width_um": 2.0, "orientation_deg": 90.0, "layer": "M1"}],
        },
        ctx,
    )
    assert r_mp.ok is True
    assert any(
        m == "port.mark_many"
        and p.get("layer") == "999/99"
        and p["items"][0]["target_layer"] == "11/0"
        and p["items"][0]["orientation"] == 90.0
        for m, p in klink_calls
    )

    # measure_gap sends `point_um` and computes exact Euclidean distance from `ruler.points_um`
    r_mg = pm_tool.handler({"action": "measure_gap", "seed_point_um": [15.0, 20.0]}, ctx)
    assert r_mg.ok is True and "4.2500" in r_mg.ui_summary
    assert any(m == "annotation.measure" and p.get("point_um") == [15.0, 20.0] for m, p in klink_calls)

    # multilayer_via MUST reject if bridge_layer/via_layer are omitted (PDK honesty!)
    r_ml_fail = rt_tool.handler({"strategy": "multilayer_via", "route_layer": "M1"}, ctx)
    assert r_ml_fail.ok is False
    assert "bridge_layer" in r_ml_fail.ui_summary

    # fanout_bundle with direct pairs + deterministic length_match=True (both left & right fanning, ZERO crossings!)
    pairs = [
        {"net": "D0", "start_um": [0.0, 0.0], "end_um": [-30.0, 140.0]},
        {"net": "D1", "start_um": [8.0, 0.0], "end_um": [10.0, 140.0]},
        {"net": "D2", "start_um": [16.0, 0.0], "end_um": [50.0, 140.0]},
        {"net": "D3", "start_um": [24.0, 0.0], "end_um": [90.0, 140.0]},
    ]
    plan = compute_length_matched_manhattan_bundle(pairs, width_um=2.0, separation_um=3.0, dbu=0.001, length_match=True)
    assert plan["count"] == 4
    assert plan["max_skew_um"] <= 0.05  # Trombone length-matched tightly!
    # Verify mathematically that NO two traces cross each other!
    from agent_core.tools.rdb_parser import _segments_intersect

    for i in range(len(plan["routes"])):
        pts_i = plan["routes"][i]["points_um"]
        for j in range(i + 1, len(plan["routes"])):
            pts_j = plan["routes"][j]["points_um"]
            for a in range(len(pts_i) - 1):
                for b in range(len(pts_j) - 1):
                    assert not _segments_intersect(
                        (pts_i[a][0], pts_i[a][1]),
                        (pts_i[a + 1][0], pts_i[a + 1][1]),
                        (pts_j[b][0], pts_j[b][1]),
                        (pts_j[b + 1][0], pts_j[b + 1][1]),
                    ), f"Routes {i} and {j} crossed!"

    r_fb = rt_tool.handler(
        {"strategy": "fanout_bundle", "route_layer": "M1", "width_um": 2.0, "spacing_um": 3.0, "length_match": True, "pairs": pairs},
        ctx,
    )
    assert r_fb.ok is True
    assert r_fb.verify_status == "passed"
    assert any(m == "shape.insert_many" and len(p["items"]) == 4 for m, p in klink_calls)

    # Post-route audit catches BOTH top-level AND nested `groups[i]` obstacle collisions & overlaps!
    bad_audit = audit_routing_result({"ok": True, "obstacle_hit_count": 2, "overlap_count": 1, "failed_nets": ["N3"]})
    assert bad_audit["clean"] is False
    assert bad_audit["obstacle_hits"] == 2
    assert bad_audit["overlaps"] == 1
    assert bad_audit["failed_count"] == 1
    nested_audit = audit_routing_result({"ok": False, "groups": [{"ok": False, "obstacle_hits": [{"bbox_um": [0, 0, 1, 1]}], "sibling_overlaps": []}]})
    assert nested_audit["clean"] is False and nested_audit["obstacle_hits"] == 1

    # obstacle_avoid dispatches to klink.routing backend and surfaces warning on dirty audit
    import klink.routing.backends.geometric.tapered_segments as ts_mod

    monkeypatch.setattr(
        ts_mod,
        "route_tapered_hybrid_cell",
        lambda client, cell, **kw: {"ok": True, "route_count": 1, "obstacle_hit_count": 1},
    )
    r_oa = rt_tool.handler({"strategy": "obstacle_avoid", "route_layer": "M1"}, ctx)
    assert r_oa.ok is True
    assert r_oa.verify_status == "warning"
    assert "障碍碰撞" in r_oa.ui_summary


# ---------------------------------------------------------------------------
# Phase 3: Bounded-Menu DRC Auto-Repair + Automatic Backtracking
# ---------------------------------------------------------------------------


def test_drc_repair_menu_convergence_and_rollback():
    cluster_space = {
        "cluster_id": "C01",
        "cell": "TOP",
        "count": 2,
        "primary_kind": "min_space",
        "layers": ["11/0"],
        "bbox_um": [10.0, 0.0, 11.2, 20.0],
        "context_window_um": [0.0, -5.0, 21.2, 25.0],
        "worst_actual_um": 1.2,
        "required_um": 2.0,
        "max_deficit_um": 0.8,
        "normal_vec": [1.0, 0.0],
    }
    local_shapes = [
        {"layer": 11, "datatype": 0, "bbox_um": [5.0, 0.0, 10.0, 20.0]},
        {"layer": 11, "datatype": 0, "bbox_um": [11.2, 0.0, 16.2, 20.0]},
    ]
    menu = generate_bounded_repair_menu(cluster_space, local_shapes=local_shapes, dbu=0.001)
    assert [m["action_id"] for m in menu] == ["SHIFT_POS", "SHIFT_NEG", "SHIFT_SPLIT"]
    assert menu[0]["delta_um"] > 0.8  # Includes +1 dbu safety margin

    # Frozen layer returns empty menu
    assert generate_bounded_repair_menu(cluster_space, local_shapes=local_shapes, frozen_layers=["11/0"]) == []

    # Other rule types generate bounded menus too
    mw_menu = generate_bounded_repair_menu({**cluster_space, "primary_kind": "min_width"}, local_shapes=[], dbu=0.001)
    assert {m["action_id"] for m in mw_menu} == {"WIDEN_SYM", "WIDEN_POS", "WIDEN_NEG"}
    enc_menu = generate_bounded_repair_menu({**cluster_space, "primary_kind": "enclosure"}, local_shapes=[], dbu=0.001)
    assert {m["action_id"] for m in enc_menu} == {"EXTEND_ENC_DIR", "EXTEND_ENC_ALL"}
    area_menu = generate_bounded_repair_menu({**cluster_space, "primary_kind": "min_area", "required_um2": 100.0}, local_shapes=[], dbu=0.001)
    assert {m["action_id"] for m in area_menu} == {"EXPAND_MIN_AREA", "REMOVE_SLIVER"}

    reg = build_default_registry()
    plan_tool = reg.get("drc_repair_plan")
    fix_tool = reg.get("drc_apply_fix")
    assert plan_tool is not None and fix_tool is not None

    # 1. Regression path: edit causes violations 2 -> 3 => MUST auto-undo + blacklist!
    undo_calls = []

    def fake_klink_regress(method: str, params: dict[str, Any], timeout: float = 30.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {"shapes": local_shapes}
        if method == "edit.undo":
            undo_calls.append(True)
            return {"undone": True}
        if method == "drc.run":
            return {"rdb_summary": {"total_items": 3, "categories": [{"name": "S_11_0", "count": 3}]}}
        return {"ok": True}

    ctx_reg = ToolContext(klink_call=fake_klink_regress, active_cell="TOP", dbu=0.001)
    ctx_reg.last_drc_code = 'report("Test", $output_rdb)\ninput(11,0).space(2.um).output("S_11_0")'
    ctx_reg.last_drc_report = {"total_violations": 2, "clusters": [cluster_space], "categories": []}

    # Frozen cell check
    frz = plan_tool.handler({"cluster_id": "C01", "frozen_cells": ["TOP"]}, ctx_reg)
    assert frz.ok is False

    pl = plan_tool.handler({"cluster_id": "C01"}, ctx_reg)
    assert pl.ok is True

    res_backtrack = fix_tool.handler({"cluster_id": "C01", "action_id": "SHIFT_POS"}, ctx_reg)
    assert res_backtrack.ok is True
    bt_data = json.loads(res_backtrack.model_text)
    assert bt_data["rolled_back"] is True
    assert len(undo_calls) == 1
    assert len(ctx_reg.drc_repair_history) == 1
    assert ctx_reg.last_drc_report["total_violations"] == 2

    # 2. Convergence path: edit drops violations 2 -> 0 => kept without undo!
    undo_calls_ok = []

    def fake_klink_converge(method: str, params: dict[str, Any], timeout: float = 30.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "edit.undo":
            undo_calls_ok.append(True)
            return {"undone": True}
        if method == "drc.run":
            return {"rdb_summary": {"total_items": 0, "categories": []}}
        return {"ok": True}

    ctx_ok = ToolContext(klink_call=fake_klink_converge, active_cell="TOP", dbu=0.001)
    ctx_ok.last_drc_code = 'report("Test", $output_rdb)\ninput(11,0).space(2.um).output("S_11_0")'
    ctx_ok.last_drc_report = {"total_violations": 2, "clusters": [cluster_space], "categories": []}

    res_ok = fix_tool.handler({"cluster_id": "C01", "action_id": "SHIFT_POS"}, ctx_ok)
    assert res_ok.ok is True
    assert res_ok.verify_status == "passed"
    ok_data = json.loads(res_ok.model_text)
    assert ok_data["rolled_back"] is False
    assert ok_data["resolved_to_zero"] is True
    assert len(undo_calls_ok) == 0


# ---------------------------------------------------------------------------
# Phase 4: Hybrid Vision Critic, Layer Restore, Secure Mode & display_panel Skill
# ---------------------------------------------------------------------------


def test_vision_critic_annotation_layer_restore_and_secure_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    raw_url = _make_tiny_png_data_url()
    ann_url, meta = annotate_layout_image_for_vlm(
        raw_url,
        viewport_bbox_um=[0.0, 0.0, 100.0, 80.0],
        highlight_bboxes_um=[[20.0, 20.0, 40.0, 40.0]],
        layer_legend=[{"ld": "11/0", "name": "M1", "color": "#2563EB"}],
    )
    assert meta["annotated"] is True
    assert meta["grid"] == "4x4 (A1..D4)"
    assert ann_url != raw_url

    parsed_c = parse_critic_json('```json\n{"pass": false, "summary": "B2 发现断口", "findings": [{"grid_cell": "B2", "issue_type": "broken_connection"}]}\n```')
    assert parsed_c["pass"] is False and len(parsed_c["findings"]) == 1

    reg = build_default_registry()
    vi_tool = reg.get("visual_inspect")
    assert vi_tool is not None

    # 1. Layer visibility MUST preserve .lyp group headers (-1/-1) AND restore in `finally` even if screenshot raises!
    vis_calls: list[dict[str, Any]] = []

    def fake_klink_crash(method: str, params: dict[str, Any], timeout: float = 30.0):
        if method == "layer.display_list":
            return {
                "layers": [
                    {"layer": -1, "datatype": -1, "visible": True, "name": "Metals"},
                    {"layer": 11, "datatype": 0, "visible": True, "name": "M1"},
                    {"layer": 13, "datatype": 0, "visible": True, "name": "M2"},
                ]
            }
        if method == "layer.set_visible":
            vis_calls.append(dict(params))
            return {"ok": True}
        if method == "view.viewport":
            return {"bbox_um": [0, 0, 100, 100], "width_px": 320, "height_px": 240}
        if method == "view.screenshot":
            raise RuntimeError("simulated screenshot crash")
        return {"ok": True}

    ctx_crash = ToolContext(klink_call=fake_klink_crash, access_mode="local")
    with pytest.raises(RuntimeError, match="simulated screenshot crash"):
        vi_tool.handler({"isolate_layers": ["11/0"]}, ctx_crash)
    assert len(vis_calls) == 2
    assert vis_calls[0]["layers"] == ["11/0", "-1/-1"]  # Preserves .lyp group header!
    assert vis_calls[1]["layers"] == ["11/0", "13/0", "-1/-1"]  # Restored cleanly!

    # 2. Secure mode blocks non-local critic, allows local-only Ollama critic WITHOUT leaking image_data_url
    def fake_klink_ok(method: str, params: dict[str, Any], timeout: float = 30.0):
        if method == "layer.display_list":
            return {"layers": [{"source": "11/0@1", "visible": True, "name": "M1"}]}
        if method == "view.viewport":
            return {"bbox_um": [0, 0, 100, 100], "width_px": 320, "height_px": 240}
        if method == "view.screenshot":
            return {"data_url": raw_url}
        return {"ok": True}

    ctx_sec_denied = ToolContext(klink_call=fake_klink_ok, access_mode="secure", vision_critic_fn=None)
    r_denied = vi_tool.handler({"isolate_layers": ["11/0"]}, ctx_sec_denied)
    assert r_denied.ok is False and "安全模式" in r_denied.ui_summary

    def local_critic(img_url: str, q: str) -> dict[str, Any]:
        assert img_url.startswith("data:image/png;base64,")
        return {"ok": True, "pass": True, "summary": "离线本地视觉巡检通过", "findings": []}

    local_critic._local_only = True  # type: ignore[attr-defined]
    ctx_sec_local = ToolContext(klink_call=fake_klink_ok, access_mode="secure", vision_critic_fn=local_critic)
    r_local = vi_tool.handler({"isolate_layers": ["11/0"]}, ctx_sec_local)
    assert r_local.ok is True
    assert r_local.verify_status == "passed"
    assert r_local.image_data_url is None  # Strictly zero outbound image leak in secure mode!

    # 3. AcpAgentServer._build_vision_critic_fn gating & stream_turn wiring
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "acp_home"))
    srv = AcpAgentServer()
    srv.access_mode = "secure"
    srv.memory.save_settings({"vision_profile": "deepseek"})
    assert srv._build_vision_critic_fn() is None  # Cloud VLM blocked in secure mode

    srv.memory.save_settings({"vision_profile": "ollama"})
    fn = srv._build_vision_critic_fn()
    assert fn is not None and getattr(fn, "_local_only", False) is True

    import agent_core.acp_server as acp_mod

    class _DummyOllama:
        def stream_turn(self, messages, *, tools=None, effort="none", **_kw):
            return ProviderTurn(content='{"pass": true, "summary": "OK", "findings": []}')

    monkeypatch.setattr(acp_mod, "OllamaProvider", _DummyOllama)
    out = fn(raw_url, "check layout")
    assert out["ok"] is True and out["pass"] is True


def test_v5_registry_and_display_panel_skill():
    reg = build_default_registry()
    for name in ("tech_inspect", "port_anchor_manage", "route_auto", "drc_repair_plan", "drc_apply_fix", "visual_inspect"):
        assert reg.get(name) is not None, "missing v5 tool: %s" % name

    skills = list_available_skills()
    assert any(s["id"] == "display_panel" for s in skills)
    loaded = load_skill("display_panel")
    assert loaded is not None and "GOA" in loaded["content"] and "Fanout" in loaded["content"]


def test_markdown_inline_code_placeholders_never_corrupted_in_long_chinese_prose():
    from agent_channel.ui.markdown import render_inline_md

    line = "已核对当前版图，确认与你习惯相关的物理层均存在：`74/0 AL_PAD`、`73/0 PV_OPEN`、`12/0 M2`、`11/0 M1`，`dbu = 0.001 µm`，顶层 `TOP`。"
    html = render_inline_md(line)
    assert "CODE0" not in html and "CODE1" not in html and "CODE2" not in html and "CODE3" not in html
    assert "73/0 PV_OPEN" in html and "11/0 M1" in html and "74/0 AL_PAD" in html


def test_v5_polish_local_clip_nearest_neighbor_clean_replace_and_subcell_guard():
    from agent_core.tools.verify import _inject_local_clip

    clipped = _inject_local_clip('report("Demo", $output_rdb)\ninput(11,0).width(2.um).output("W")', [10.0, 20.0, 30.0, 40.0], pad_um=15.0)
    assert "clip(-5.0000.um, 5.0000.um, 45.0000.um, 55.0000.um)" in clipped
    # Never inject clip into standalone scripts with `source(...)`
    standalone = 'source($input_layout)\nreport("Demo", $output_rdb)\ninput(11,0)'
    assert _inject_local_clip(standalone, [0, 0, 10, 10]) == standalone

    # Nearest-neighbor selection picks closest boxes even when distant boxes come later in list!
    cluster_space = {
        "cluster_id": "C01",
        "cell": "TOP",
        "count": 1,
        "primary_kind": "min_space",
        "layers": ["11/0"],
        "bbox_um": [10.0, 0.0, 11.2, 20.0],
        "context_window_um": [0.0, -5.0, 30.0, 25.0],
        "worst_actual_um": 1.2,
        "required_um": 3.0,
        "max_deficit_um": 1.8,
        "normal_vec": [1.0, 0.0],
    }
    shapes = [
        {"layer": "11/0", "type": "box", "bbox_um": [5.0, 0.0, 10.0, 20.0]},    # exact left neighbor (dist 0)
        {"layer": "11/0", "type": "box", "bbox_um": [11.2, 0.0, 16.2, 20.0]},  # exact right neighbor (dist 0)
        {"layer": "11/0", "type": "box", "bbox_um": [12.5, 0.0, 25.0, 20.0]},  # farther right shape (dist 1.3)
        {"layer": "11/0", "type": "box", "bbox_um": [0.0, 0.0, 8.5, 20.0]},    # farther left shape (dist 1.5)
    ]
    menu = generate_bounded_repair_menu(cluster_space, local_shapes=shapes, dbu=0.001)
    assert menu[0]["edit_spec"]["bbox_um"] == [11.2, 0.0, 16.2, 20.0]
    assert menu[1]["edit_spec"]["bbox_um"] == [5.0, 0.0, 10.0, 20.0]

    # Clean in-place box replacement attaches `replace_orig_bbox_um` and executes dry_run -> delete -> insert (2 undo steps)
    cluster_w = {
        "cluster_id": "C02",
        "cell": "TOP",
        "count": 1,
        "primary_kind": "min_width",
        "layers": ["11/0"],
        "bbox_um": [60.0, 0.0, 61.2, 20.0],
        "context_window_um": [55.0, -5.0, 66.0, 25.0],
        "worst_actual_um": 1.2,
        "required_um": 2.0,
        "max_deficit_um": 0.8,
        "normal_vec": [1.0, 0.0],
    }
    w_menu = generate_bounded_repair_menu(
        cluster_w,
        local_shapes=[{"layer": "11/0", "type": "box", "bbox_um": [60.0, 0.0, 61.2, 20.0]}],
        dbu=0.001,
    )
    assert w_menu[0]["edit_spec"].get("replace_orig_bbox_um") == [60.0, 0.0, 61.2, 20.0]

    calls = []

    def fake_klink_clean(method, params, timeout=30.0):
        calls.append((method, dict(params)))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "layer.list":
            return {"layers": [{"layer_index": 0, "layer": 11, "datatype": 0}]}
        if method == "shape.query":
            return {"shapes": [{"type": "box", "layer_index": 0, "bbox_dbu": [60000, 0, 61200, 20000]}]}
        if method == "shape.delete":
            return {"matched": 1, "deleted": 0 if params.get("dry_run") else 1}
        if method == "drc.run":
            # Before-edit clip check -> 1 violation, after-edit clip check -> 0 violations
            ran_insert = any(m == "shape.insert_many" for m, _ in calls)
            return {"rdb_summary": {"total_items": 0 if ran_insert else 1, "categories": []}}
        return {"ok": True}

    reg = build_default_registry()
    ctx = ToolContext(klink_call=fake_klink_clean, active_cell="TOP", dbu=0.001)
    ctx.last_drc_code = 'report("Demo", $output_rdb)\ninput(11,0).width(2.um).output("W")'
    ctx.last_drc_report = {"total_violations": 1, "clusters": [cluster_w], "categories": []}
    res = reg.get("drc_apply_fix").handler({"cluster_id": "C02", "action_id": "WIDEN_SYM", "local_clip": True}, ctx)
    assert res.ok is True
    assert res.undo_steps == 2  # Clean erase + single expanded box insert!
    assert any(m == "drc.run" and "clip(" in p["code"] for m, p in calls)
    assert "clip(" not in ctx.last_drc_code  # Full unclipped code preserved!

    # Sub-cell hierarchy protection: refuse top-level patch if violation lives in child instance
    def fake_klink_subcell(method, params, timeout=30.0):
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "shape.query":
            return {"shapes": []}
        if method == "instance.query":
            return {"instances": [{"child": "SUB_PAD", "bbox_um": [58.0, -2.0, 64.0, 22.0]}]}
        return {"ok": True}

    ctx_sub = ToolContext(klink_call=fake_klink_subcell, active_cell="TOP", dbu=0.001)
    ctx_sub.last_drc_report = {"total_violations": 1, "clusters": [cluster_w], "categories": []}
    r_sub = reg.get("drc_repair_plan").handler({"cluster_id": "C02"}, ctx_sub)
    assert r_sub.ok is False and "SUB_PAD" in r_sub.ui_summary


def test_v5_polish_vision_profiles_tech_subdirs_and_selection_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # 1. Dynamic Vision Critic profiles filter out text-only deepseek-chat/reasoner and tag custom vision APIs
    from access_policy import save_custom_api
    from agent_channel.backends import list_vision_critic_profiles

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path / "home_vis"))
    save_custom_api({"short": "TextOnlyDS", "base_url": "https://api.deepseek.com", "model": "deepseek-reasoner", "api_key": "k1"})
    save_custom_api({"short": "CloudVL", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-vl-max", "api_key": "k2"})
    save_custom_api({"short": "LocalVLM", "base_url": "http://127.0.0.1:8000/v1", "model": "qwen2.5-vl-7b", "api_key": "k3"})
    vprofs = list_vision_critic_profiles()
    labels = [p["label"] for p in vprofs]
    assert not any("deepseek-reasoner" in lb for lb in labels)
    assert any("CloudVL" in lb and "需出网" in lb for lb in labels)
    assert any("LocalVLM" in lb and "本地离线" in lb for lb in labels)

    # 2. Tech discovery scans whitelisted `tech/` & `drc/` subdirs in real project, NOT in `Downloads/`
    proj = tmp_path / "my_panel_proj"
    (proj / "tech").mkdir(parents=True)
    (proj / "drc").mkdir(parents=True)
    (proj / "README.md").write_text("# Panel Project", encoding="utf-8")
    (proj / "tech" / "stack.lyp").write_text(SAMPLE_LYP_XML, encoding="utf-8")
    (proj / "drc" / "rules.drc").write_text(SAMPLE_DRC_TEXT, encoding="utf-8")
    (proj / "top.gds").write_bytes(b"")
    ing = discover_and_ingest_tech(layout_path=str(proj / "top.gds"))
    assert ing["layer_count"] >= 3 and ing["rule_count"] >= 4

    dl_dir = tmp_path / "Downloads"
    (dl_dir / "tech").mkdir(parents=True)
    (dl_dir / "tech" / "stray.lyp").write_text(SAMPLE_LYP_XML, encoding="utf-8")
    (dl_dir / "random.gds").write_bytes(b"")
    ing_dl = discover_and_ingest_tech(layout_path=str(dl_dir / "random.gds"))
    assert ing_dl["layer_count"] == 0  # Generic Downloads/ never recurses!

    # 3. Tool deduplication: `port_anchor_mark` hidden from LLM openai_tools, kept in registry & MCP
    reg = build_default_registry()
    llm_names = {t["function"]["name"] for t in reg.openai_tools(include_meta=True)}
    assert "port_anchor_manage" in llm_names
    assert "port_anchor_mark" not in llm_names
    assert reg.get("port_anchor_mark") is not None

    # 4. `mark_ports_from_selection` extracts facing edge ports automatically from 2 selected pads
    posted = []

    def fake_sel_klink(method, params, timeout=30.0):
        posted.append((method, dict(params)))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "selection.get":
            return {
                "count": 2,
                "objects": [
                    {"kind": "box", "layer": "11/0", "bbox_um": [-10.0, -5.0, 0.0, 5.0]},
                    {"kind": "box", "layer": "11/0", "bbox_um": [100.0, -5.0, 110.0, 5.0]},
                ],
            }
        return {"ok": True}

    ctx = ToolContext(klink_call=fake_sel_klink, active_cell="TOP", dbu=0.001)
    r_sel = reg.get("port_anchor_manage").handler({"action": "mark_ports_from_selection", "net": "SIG1", "width_um": 3.0}, ctx)
    assert r_sel.ok is True
    pm_call = next(p for m, p in posted if m == "port.mark_many")
    assert len(pm_call["items"]) == 2
    # Left pad faces EAST (0 deg) at x=0; Right pad faces WEST (180 deg) at x=100!
    assert pm_call["items"][0]["center_um"] == [0.0, 0.0] and pm_call["items"][0]["orientation"] == 0.0
    assert pm_call["items"][1]["center_um"] == [100.0, 0.0] and pm_call["items"][1]["orientation"] == 180.0
    assert pm_call["items"][0]["target_layer"] == "11/0"


