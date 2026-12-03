"""ACI stage crop of the v1 21-tool list (no klink, no agent loop)."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from aci import (  # noqa: E402
    BANNED_TOOLS,
    DEFER_TOOLS,
    DELETE_TOOLS,
    KEEP_TOOLS,
    classify,
    is_banned,
    tools_for,
)
from deepseek_acp import KLAYOUT_TOOLS  # noqa: E402
from job_card import JobCard, card_from_capsule  # noqa: E402

COORD_KEYS = {
    "position_um",
    "origin_um",
    "array",
    "a_um",
    "b_um",
    "na",
    "nb",
    "box_um",
    "boxes_um",
    "bbox_um",
    "x",
    "y",
    "points",
    "points_um",
    "move_um",
}


def _names(tools):
    return [t["function"]["name"] for t in tools]


def _schema_keys(tool):
    params = (tool.get("function") or {}).get("parameters") or {}
    keys = set((params.get("properties") or {}))
    keys.update(params.get("required") or [])
    return keys


def test_partition_all_21_klayout_tools():
    names = _names(KLAYOUT_TOOLS)
    assert len(names) == 21
    assert len(set(names)) == 21
    buckets = {"keep": set(), "defer": set(), "delete": set()}
    for name in names:
        buckets[classify(name)].add(name)
    assert buckets["keep"] == set(KEEP_TOOLS)
    assert buckets["defer"] == set(DEFER_TOOLS)
    assert buckets["delete"] == set(DELETE_TOOLS)
    assert buckets["keep"] | buckets["defer"] | buckets["delete"] == set(names)
    assert not (buckets["keep"] & buckets["defer"])
    assert not (buckets["keep"] & buckets["delete"])
    assert not (buckets["defer"] & buckets["delete"])
    leftover = set(names) - KEEP_TOOLS - DEFER_TOOLS - DELETE_TOOLS
    extra = (KEEP_TOOLS | DEFER_TOOLS | DELETE_TOOLS) - set(names)
    assert leftover == set()
    assert extra == set()


def test_tools_for_inspect_is_the_six():
    names = _names(tools_for("inspect"))
    assert names == [
        "layout_info",
        "cell_list",
        "instance_query",
        "shape_summary",
        "selection_get",
        "viewport",
    ]
    banned = {"insert_instance", "insert_box", "web_search", "transform_shapes"}
    assert banned.isdisjoint(names)
    assert "zoom_fit" not in names
    assert "screenshot" not in names
    assert "save_gds" not in names
    assert "read_project" not in names


def test_tools_for_place_strips_coordinate_keys():
    original = copy.deepcopy(KLAYOUT_TOOLS)
    tools = tools_for("place")
    assert _names(tools) == ["insert_instance", "transform_instances", "undo"]
    assert "insert_box" not in _names(tools)
    assert "layout_info" not in _names(tools)
    for tool in tools:
        assert _schema_keys(tool).isdisjoint(COORD_KEYS)
        desc = (tool.get("function") or {}).get("description") or ""
        if tool["function"]["name"] != "undo":
            assert "作业卡" in desc or "wrapper" in desc
    assert KLAYOUT_TOOLS == original
    inst = next(t for t in KLAYOUT_TOOLS if t["function"]["name"] == "insert_instance")
    assert "position_um" in inst["function"]["parameters"]["properties"]


def test_tools_for_draw_strips_coordinate_keys_no_insert_boxes():
    tools = tools_for("draw")
    names = _names(tools)
    assert names == ["insert_box", "insert_polygon", "undo"]
    assert "insert_boxes" not in names
    assert "insert_instance" not in names
    for tool in tools:
        assert _schema_keys(tool).isdisjoint(COORD_KEYS)


def test_tools_for_chat_empty_or_layout_info_only():
    names = _names(tools_for("chat"))
    assert names in ([], ["layout_info"])


def test_tools_for_terminal_and_unknown_are_empty():
    for stage in ("check", "done", "aborted", "unknown", "", None):
        assert tools_for(stage) == []


def test_is_banned_klink_write_and_exec():
    assert is_banned("insert_many")
    assert is_banned("cell.create")
    assert is_banned("exec.python")
    assert is_banned("shape.insert_text")
    assert is_banned("insert_text")
    assert is_banned("insert_pcell")
    assert is_banned("shape.insert_many")
    assert is_banned("instance.insert_pcell")
    assert not is_banned("insert_box")
    assert not is_banned("insert_instance")
    assert not is_banned("")
    for name in BANNED_TOOLS:
        assert is_banned(name)


def test_inspect_zoom_fit_and_screenshot_follow_card():
    inspect_card = JobCard.from_dict({"intent": "inspect", "purpose": "查询当前版图"})
    names = _names(tools_for("inspect", card=inspect_card))
    assert "zoom_fit" in names
    assert "screenshot" not in names
    assert "select_box" not in names
    assert "zoom_box" not in names
    assert "web_search" not in names

    capsule = card_from_capsule("看全图")
    assert "zoom_fit" in _names(tools_for("inspect", card=capsule))

    vision = JobCard.from_dict(
        {"intent": "inspect", "purpose": "查询当前版图", "need_vision": True}
    )
    vision_names = _names(tools_for("inspect", card=vision))
    assert "screenshot" in vision_names
    assert "zoom_fit" in vision_names

    replicate = card_from_capsule("复刻选中")
    rep_names = _names(tools_for("inspect", card=replicate))
    assert "selection_get" in rep_names
    assert "zoom_fit" not in rep_names
    assert "select_box" not in rep_names
    assert "screenshot" not in rep_names
