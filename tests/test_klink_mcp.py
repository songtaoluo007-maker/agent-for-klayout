"""Tests for unified klink_mcp dynamically exported from agent_core ToolRegistry."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

import klink_mcp


def test_mcp_exports_vertical_klayout_tools():
    names = [t["name"] for t in klink_mcp.TOOLS]
    for expected in (
        "klayout_layout_inspect",
        "klayout_cell_tree",
        "klayout_region_occupancy",
        "klayout_draw_shapes",
        "klayout_draw_parametric",
        "klayout_place_instance",
        "klayout_place_pcell",
        "klayout_geometry_boolean",
        "klayout_layout_verify",
        "klayout_drc_run",
        "klayout_history_undo_redo",
        "klayout_save_layout",
    ):
        assert expected in names
    # Meta UI-only tools and exec.python must NOT be exposed over MCP
    assert "klayout_ask_user" not in names
    assert "klayout_update_plan" not in names
    assert not any("exec" in n for n in names)


def test_mcp_call_tool_dispatches_to_registry():
    with mock.patch.object(
        klink_mcp,
        "call_klink",
        side_effect=lambda m, p=None, t=20: {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": []}
        if m == "layout.info"
        else {},
    ):
        res = klink_mcp._call_tool("klayout_layout_inspect", {})
    assert res["isError"] is False
    assert "TOP" in res["content"][0]["text"]
