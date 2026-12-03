"""Parse draw intents without talking to KLayout."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from access_policy import DECISION_ASK, DECISION_AUTO, DECISION_DENY, decide  # noqa: E402
from klink_bridge import (  # noqa: E402
    bbox_um_to_dbu,
    parse_layer_ld,
    parse_replicate_shapes,
    parse_size_um,
    parse_undo_count,
    plan_draw,
    resolve_undo_times,
    summarize_cells,
    summarize_instances,
    summarize_shape_query,
    summarize_undo,
    undo_happened,
)
from stub_acp import StubAgent  # noqa: E402


def test_parse_layer_and_size():
    assert parse_layer_ld("画一个 10 微米方块到 2/0") == (2, 0)
    assert parse_layer_ld("图层 113") == (113, 0)
    assert parse_size_um("10 微米") == 10.0
    assert parse_size_um("2.5um") == 2.5


def test_plan_box_uses_viewport_center():
    plan = plan_draw(
        "draw_box",
        "在当前视口中心画一个 10 微米的方块到 2/0",
        viewport={"bbox_um": [0, 0, 100, 40]},
        cell="00_new",
    )
    assert plan["method"] == "shape.insert_box"
    bbox = plan["params"]["bbox_um"]
    assert bbox == [45.0, 15.0, 55.0, 25.0]
    assert plan["params"]["layer"] == 2
    assert plan["params"]["cell"] == "00_new"


def test_plan_polygon_from_points():
    plan = plan_draw(
        "draw_polygon",
        "画多边形 0,0 10,0 10,10 0,10 到 1/0",
        viewport={"bbox_um": [0, 0, 0, 0]},
        cell="TOP",
    )
    assert plan["method"] == "shape.insert_polygon"
    assert plan["params"]["points_um"] == [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]]
    assert plan["params"]["layer"] == 1


def test_draw_always_asks():
    assert decide("local", "draw_box") == DECISION_ASK
    assert decide("approve", "draw_polygon") == DECISION_ASK
    assert decide("local", "instance_write") == DECISION_ASK
    assert decide("local", "transform") == DECISION_ASK
    assert decide("local", "zoom") == DECISION_AUTO


def test_classify_draw_not_limit():
    agent = StubAgent()
    assert agent._classify("在当前视口中心画一个 10 微米的方块到 2/0") == "draw_box"
    assert agent._classify("画多边形 0,0 10,0 5,8") == "draw_polygon"
    assert agent._classify("那么开始改进吧") == "limit"
    assert agent._classify("把这两个都撤销") == "undo"
    assert agent._classify("撤销两个方块") == "undo"
    assert agent._classify("看到我的截图了吗？我要你在画布上复刻") == "replicate"
    assert agent._classify("按图复刻到当前版图") == "replicate"
    assert agent._classify("识别当前视口") == "see"
    stolen = (
        "复刻这个图层在它的右边\n\n"
        "[用户导入的附件，无多边形坐标、不是终端输出]\n\n"
        "### 图片 `paste.png`（本轮会作为图像发给模型）"
    )
    assert agent._classify(stolen) == "replicate"


def test_parse_replicate_shapes_um_and_px():
    blob = """
看见图了。
```json
{"summary":"简化复刻","shapes":[
  {"kind":"box","layer":2,"datatype":0,"bbox_um":[10,10,30,20]},
  {"kind":"polygon","layer":2,"datatype":0,"points_um":[[0,0],[8,0],[4,6]]},
  {"kind":"box","bbox_px":[0,0,50,25]}
]}
```
"""
    plans = parse_replicate_shapes(
        blob,
        viewport={"bbox_um": [0, 0, 100, 50], "width_px": 100, "height_px": 50},
        shot={"width_px": 100, "height_px": 50},
    )
    assert len(plans) == 3
    assert plans[0]["method"] == "shape.insert_box"
    assert plans[0]["params"]["bbox_um"] == [10.0, 10.0, 30.0, 20.0]
    assert plans[1]["method"] == "shape.insert_polygon"
    assert plans[1]["params"]["points_um"][2] == [4.0, 6.0]
    assert plans[2]["params"]["bbox_um"] == [0.0, 25.0, 50.0, 50.0]


def test_replicate_asks_and_secure_denies():
    assert decide("local", "replicate") == DECISION_ASK
    assert decide("approve", "replicate") == DECISION_ASK
    assert decide("secure", "replicate") == DECISION_DENY


def test_undo_count_from_chinese():
    assert parse_undo_count("撤销") == 1
    assert parse_undo_count("把这两个都撤销") == 2
    assert parse_undo_count("撤销 2 步") == 2
    assert parse_undo_count("全部撤销") == 20
    assert parse_undo_count("撤销所有") == 20
    assert parse_undo_count("撤销这次画图") == 20
    assert parse_undo_count("继续撤销") == 20
    assert parse_undo_count("我说的是撤销所有") == 20
    assert resolve_undo_times("撤销这次画图", last_draw=5) == 5
    assert resolve_undo_times("撤销所有", last_draw=5) == 20


def test_undo_same_label_is_still_a_step():
    same = {
        "before": {"has_undo": True, "has_redo": True, "undo_label": "klink: shape.insert_box"},
        "after": {"has_undo": True, "has_redo": True, "undo_label": "klink: shape.insert_box"},
    }
    assert undo_happened(same)
    assert "没有可撤销" not in summarize_undo(same)
    empty = {
        "before": {"has_undo": False, "has_redo": True},
        "after": {"has_undo": False, "has_redo": True},
    }
    assert not undo_happened(empty)
    assert "没有可撤销" in summarize_undo(empty)


def test_summarize_cells_and_instances():
    assert bbox_um_to_dbu([0, 0, 10, 20], 0.001) == [0, 0, 10000, 20000]
    cells = summarize_cells(
        {
            "total": 2,
            "cells": [
                {"name": "ESD_CT_Pad_33", "bbox_dbu": [0, 0, 10000, 8000]},
                {"name": "FPC1", "bbox_um": [100, 0, 140, 30]},
            ],
        },
        dbu=0.001,
    )
    assert "ESD_CT_Pad_33" in cells
    assert "bbox_um=" in cells
    assert "points_dbu" not in cells
    insts = summarize_instances(
        {
            "parent": "00_new",
            "returned": 1,
            "instances": [{"child": "FPC1", "position_um": [10, 20], "bbox_um": [10, 20, 50, 40]}],
        }
    )
    assert "FPC1" in insts and "pos_um=" in insts
    shapes = summarize_shape_query(
        {"shapes": [{"layer": 2, "datatype": 0, "bbox_dbu": [0, 0, 1000, 500]}]},
        dbu=0.001,
    )
    assert "2/0" in shapes
    assert "points_dbu" not in shapes
