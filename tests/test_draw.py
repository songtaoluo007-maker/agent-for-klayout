"""Parse draw intents without talking to KLayout."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from access_policy import DECISION_ASK, DECISION_AUTO, DECISION_DENY, decide  # noqa: E402
from klink_bridge import (  # noqa: E402
    bbox_um_to_dbu,
    parse_layer_ld,
    parse_replicate_shapes,
    parse_size_um,
    parse_industrial_brief,
    parse_typed_polygon,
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


def test_parse_typed_polygon_needs_prefix_and_three_points():
    doc = parse_typed_polygon("画多边形 0,0 30,0 15,25 到 2/0")
    assert doc is not None
    assert doc["points_um"] == [[0.0, 0.0], [30.0, 0.0], [15.0, 25.0]]
    assert doc["layer"] == 2
    assert doc["datatype"] == 0
    triangle = parse_typed_polygon("画个三角形 0,0 10,0 5,8")
    assert triangle is not None
    assert triangle["points_um"] == [[0.0, 0.0], [10.0, 0.0], [5.0, 8.0]]
    assert triangle["layer"] == 2
    assert parse_typed_polygon("画一个多边形 0，0 30，0 15，25")["layer"] == 2
    assert parse_typed_polygon("画多边形") is None
    assert parse_typed_polygon("画多边形 0,0 30,0") is None
    assert parse_typed_polygon("怎么画多边形 0,0 30,0 15,25") is None
    assert parse_typed_polygon("请画多边形 0,0 30,0 15,25 到 2/0") is None
    assert parse_typed_polygon("怎么画多边形") is None
    invented = plan_draw(
        "draw_polygon",
        "画多边形",
        viewport={"bbox_um": [0, 0, 100, 40]},
        cell="TOP",
    )
    assert len(invented["params"]["points_um"]) >= 3
    assert parse_typed_polygon("画多边形") is None


_SPEC = """按规格画
层 2/0 矩形 0,0,40,8
层 2/0 矩形 0,12,40,20
层 113/0 矩形 0,0,4,4
层 8/0 多边形 0,0 20,0 20,6 10,10
单元 ESD_CT_Pad_33 原点 100,200 阵列 4x1 间距 190,0,0,190
"""


def test_parse_industrial_brief_groups_layers_and_keeps_explicit_array():
    doc = parse_industrial_brief(_SPEC)
    assert doc["ok"] is True
    tools = [op["tool"] for op in doc["ops"]]
    assert tools == ["insert_instance", "insert_boxes", "insert_boxes", "insert_polygon"]
    inst = doc["ops"][0]
    assert inst["child"] == "ESD_CT_Pad_33"
    assert inst["position_um"] == [100.0, 200.0]
    assert inst["array"] == {"na": 4, "nb": 1, "a_um": [190.0, 0.0], "b_um": [0.0, 190.0]}
    assert doc["ops"][1]["layer"] == 2 and len(doc["ops"][1]["boxes_um"]) == 2
    assert doc["ops"][2]["layer"] == 113 and doc["ops"][2]["boxes_um"] == [[0.0, 0.0, 4.0, 4.0]]
    assert doc["ops"][3]["points_um"] == [[0.0, 0.0], [20.0, 0.0], [20.0, 6.0], [10.0, 10.0]]
    assert "不存盘" in doc["summary"]


def test_parse_industrial_brief_refuses_to_invent():
    missing_layer = parse_industrial_brief("按规格画\n矩形 0,0,10,20")
    assert missing_layer["ok"] is False and missing_layer["ops"] == []
    assert "没有写入" in missing_layer["spoken"]
    short_poly = parse_industrial_brief("按规格画\n层 2/0 多边形 0,0 10,0")
    assert short_poly["ok"] is False and "至少 3 个" in short_poly["spoken"]
    no_pitch = parse_industrial_brief("按规格画\n单元 ESD_CT_Pad_33 原点 0,0 阵列 4x1")
    assert no_pitch["ok"] is False and "190" in no_pitch["spoken"] and no_pitch["ops"] == []
    flat = parse_industrial_brief("按规格画\n层 2/0 矩形 10,0,10,5")
    assert flat["ok"] is False and "右边必须大于左边" in flat["spoken"]
    bare = parse_industrial_brief("按规格画")
    assert bare["ok"] is False and "逐行写全" in bare["spoken"]
    question = parse_industrial_brief("按规格画怎么写")
    assert question["ok"] is False and question["ops"] == []
    new_cell = parse_industrial_brief("按规格画\n新建一个单元 PAD 原点 0,0")
    assert new_cell["ok"] is False and "不能新建单元" in new_cell["spoken"]
    assert parse_industrial_brief("画多边形 0,0 30,0 15,25 到 2/0") is None
    assert parse_industrial_brief("怎么对齐") is None
    assert parse_industrial_brief("怎么放大") is None
    assert parse_industrial_brief("怎么平移") is None
    assert parse_industrial_brief("怎么镜像") is None
    assert parse_industrial_brief("水平翻转") is None
    assert parse_industrial_brief("保存版图") is None
    assert parse_industrial_brief("画个方块") is None
    assert parse_industrial_brief("无填充怎么看") is None
    too_many = "按规格画\n" + "\n".join("层 2/0 矩形 %s,0,%s,1" % (i, i + 1) for i in range(65))
    over = parse_industrial_brief(too_many)
    assert over["ok"] is False and "64" in over["spoken"] and over["ops"] == []


def test_draw_always_asks():
    assert decide("local", "draw_box") == DECISION_AUTO
    assert decide("local", "see") == DECISION_AUTO
    assert decide("local", "save_gds") == DECISION_AUTO
    assert decide("approve", "draw_polygon") == DECISION_ASK
    assert decide("approve", "see") == DECISION_ASK
    assert decide("local", "instance_write") == DECISION_AUTO
    assert decide("local", "transform") == DECISION_AUTO
    assert decide("approve", "transform") == DECISION_ASK
    assert decide("local", "zoom") == DECISION_AUTO


def test_classify_draw_not_limit():
    agent = StubAgent()
    assert agent._classify("在当前视口中心画一个 10 微米的方块到 2/0") == "draw_box"
    assert agent._classify("画多边形 0,0 10,0 5,8") == "draw_polygon"
    assert agent._craft_reply("画多边形 0,0 30,0 15,25 到 2/0") is None
    howto = agent._craft_reply("怎么画多边形")
    assert howto and "0,0 30,0 15,25" in howto
    assert agent._classify("画多边形 0,0 30,0 15,25 到 2/0") == "draw_polygon"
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
    assert decide("local", "replicate") == DECISION_AUTO
    assert decide("approve", "replicate") == DECISION_ASK
    assert decide("secure", "replicate") == DECISION_DENY


def test_undo_count_from_chinese():
    assert parse_undo_count("撤销") == 1
    assert parse_undo_count("撤销三个") == 3
    assert parse_undo_count("撤销三步") == 3
    assert parse_undo_count("撤销四步") == 4
    assert parse_undo_count("撤销五个") == 5
    assert parse_undo_count("都撤") == 20
    assert parse_undo_count("全撤") == 20
    assert parse_undo_count("撤销一下") == 1
    assert parse_undo_count("撤销一次") == 1
    assert parse_undo_count("撤一下") == 1
    assert parse_undo_count("悔一下") == 1
    assert parse_undo_count("把这两个都撤销") == 2
    assert parse_undo_count("撤销 2 步") == 2
    assert parse_undo_count("全部撤销") == 20
    assert parse_undo_count("撤销所有") == 20
    assert parse_undo_count("撤销这次画图") == 20
    assert parse_undo_count("撤销上一步") == 1
    assert parse_undo_count("撤销上一次") == 1
    assert parse_undo_count("往回撤一步") == 1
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


# TEG pad local bbox (width happens to be 201 µm). Heuristic must use area
# ratio vs this child, not a hardcoded 201.
_CHILD_LOCAL = [-3.65, 20.55, 197.35, 388.95]
_ORIGIN = [-4500.0, -693.88]
_ARRAY = {"na": 1, "nb": 4, "a_um": [0.0, 0.0], "b_um": [190.0, 0.0]}


def _agent_env(home: Path, layout: str, **extra):
    env = os.environ.copy()
    env.update(extra)
    env["PYTHONUNBUFFERED"] = "1"
    env["AGENT_CHANNEL_HOME"] = str(home)
    env["AGENT_CHANNEL_LAYOUT"] = layout
    env.setdefault("AGENT_CHANNEL_DEEPSEEK_FAKE", "这是 DeepSeek 测试回复。")
    return env


def test_insert_boxes_registered_insert_many_banned():
    from aci import DRAW_KEEP, is_banned, tools_for
    from deepseek_acp import KLAYOUT_TOOLS, TOOL_KIND

    names = [t["function"]["name"] for t in KLAYOUT_TOOLS]
    assert names.index("insert_boxes") < names.index("insert_box")
    assert "insert_many" not in names
    assert "insert_text" not in names
    assert "cell.create" not in names
    assert "exec.python" not in names
    assert "insert_many" not in TOOL_KIND
    assert TOOL_KIND["insert_boxes"] == "draw_box"
    assert is_banned("insert_many")
    assert is_banned("shape.insert_many")
    assert is_banned("cell.create")
    assert is_banned("exec.python")
    assert not is_banned("insert_boxes")
    draw = [t["function"]["name"] for t in tools_for("draw")]
    assert draw[0] == "insert_boxes"
    assert draw == list(DRAW_KEEP)
    assert "insert_many" not in draw


def test_fake_pad_heuristic_rejects_similar_area_in_slot():
    from aci import fake_pad_reason

    local = _CHILD_LOCAL
    box = [
        _ORIGIN[0] + local[0],
        _ORIGIN[1] + local[1],
        _ORIGIN[0] + local[2],
        _ORIGIN[1] + local[3],
    ]
    msg = fake_pad_reason(
        [box],
        child_local_bbox=local,
        origin_um=_ORIGIN,
        array=_ARRAY,
        margin_um=30,
    )
    assert msg
    assert "insert_instance" in msg


def test_fake_pad_skips_unknown_child_and_allows_frame():
    from aci import fake_pad_reason

    pad_like = [
        _ORIGIN[0] + _CHILD_LOCAL[0],
        _ORIGIN[1] + _CHILD_LOCAL[1],
        _ORIGIN[0] + _CHILD_LOCAL[2],
        _ORIGIN[1] + _CHILD_LOCAL[3],
    ]
    assert fake_pad_reason([pad_like], child_local_bbox=None, origin_um=_ORIGIN) == ""
    # DUT of 4×190 µm pitch + 8 µm south stroke: small area ratio, must pass.
    margin, stroke = 30.0, 8.0
    dut = [-4503.65, -673.33, -3732.65, -304.93]
    frame_bottom = [dut[0] - margin, dut[1] - margin, dut[2] + margin, dut[1] - margin + stroke]
    assert (
        fake_pad_reason(
            [frame_bottom],
            child_local_bbox=_CHILD_LOCAL,
            origin_um=_ORIGIN,
            array=_ARRAY,
            margin_um=margin,
        )
        == ""
    )
    far = [0.0, 0.0, _CHILD_LOCAL[2] - _CHILD_LOCAL[0], _CHILD_LOCAL[3] - _CHILD_LOCAL[1]]
    assert (
        fake_pad_reason(
            [far],
            child_local_bbox=_CHILD_LOCAL,
            origin_um=_ORIGIN,
            array=_ARRAY,
            margin_um=30,
        )
        == ""
    )


def test_fake_pad_does_not_hardcode_201():
    aci_src = (ROOT / "plugin" / "python" / "aci.py").read_text(encoding="utf-8")
    ds_src = (ROOT / "plugin" / "python" / "deepseek_acp.py").read_text(encoding="utf-8")
    assert "201" not in aci_src
    assert "201" not in ds_src.split("insert_boxes")[-1][:2000]


def _fake_klink_factory(calls):
    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        calls.append((method, payload))
        if method == "layout.info":
            return {"cell": "00_new", "dbu": 0.001, "has_view": True}
        if method == "shape.insert_boxes":
            boxes = payload.get("boxes_um") or []
            return {"cell": payload.get("cell") or "00_new", "inserted": len(boxes), "kind": "boxes"}
        if method == "shape.insert_box":
            return {"cell": payload.get("cell") or "00_new", "kind": "box"}
        if method == "view.highlight":
            return {}
        raise AssertionError("unexpected klink %s" % method)

    return fake_klink


def test_insert_boxes_fills_cell_counts_geometry_one_rpc(tmp_path, monkeypatch):
    from deepseek_acp import MAX_WRITES, DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    boxes = [[0.0, 0.0, 10.0, 8.0], [20.0, 0.0, 30.0, 8.0], [40.0, 0.0, 50.0, 8.0]]
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, shot = agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": boxes, "layer": 2, "datatype": 0},
            "draw_box",
        )
    assert shot == ""
    assert "3 个矩形" in spoken
    assert "一批一次事务" in spoken
    writes = [c for c in calls if c[0].startswith("shape.insert_")]
    assert len(writes) == 1
    method, params = writes[0]
    assert method == "shape.insert_boxes"
    assert params["cell"] == "00_new"
    assert params["boxes_um"] == boxes
    assert "items" not in params
    assert agent._write_count == 3
    assert agent._write_txn_count == 1
    assert agent._write_count <= MAX_WRITES
    agent._last_draw_writes = agent._write_txn_count
    assert resolve_undo_times("撤销这次画图", last_draw=agent._last_draw_writes) == 1


def test_insert_boxes_max_writes_counts_boxes_not_rpc(tmp_path, monkeypatch):
    from deepseek_acp import MAX_WRITES, DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    agent._write_count = MAX_WRITES - 1
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": [[0, 0, 1, 1], [2, 2, 3, 3]]},
            "draw_box",
        )
    assert "上限" in spoken
    assert agent._write_count == MAX_WRITES - 1
    assert not any(c[0] == "shape.insert_boxes" for c in calls)
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": [[0, 0, 1, 1]]},
            "draw_box",
        )
    assert "上限" not in spoken
    assert agent._write_count == MAX_WRITES
    assert sum(1 for c in calls if c[0] == "shape.insert_boxes") == 1


def test_insert_box_still_works_and_counts_one(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_box",
            {"bbox_um": [1, 2, 3, 4], "layer": 2},
            "draw_box",
        )
    assert "矩形" in spoken
    writes = [c for c in calls if c[0] == "shape.insert_box"]
    assert len(writes) == 1
    assert writes[0][1]["cell"] == "00_new"
    assert writes[0][1]["bbox_um"] == [1.0, 2.0, 3.0, 4.0]
    assert agent._write_count == 1
    assert agent._write_txn_count == 1


def test_apply_card_inject_keeps_freehand_bbox_without_aux_boxes(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent
    from job_card import JobCard

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    agent = DeepSeekAgent()
    agent._card_ready = True
    agent._job_card = JobCard.from_dict({"intent": "draw", "purpose": "画个方块", "aux_geom": None})
    out = agent._apply_card_inject("insert_box", {"bbox_um": [1, 2, 3, 4], "layer": 2})
    assert out["bbox_um"] == [1, 2, 3, 4]
    assert out["layer"] == 2


def test_apply_card_inject_overwrites_bbox_when_aux_boxes_exist(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent
    from job_card import AuxGeom, JobCard

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    agent = DeepSeekAgent()
    agent._card_ready = True
    agent._aux_box_index = 0
    agent._job_card = JobCard.from_dict({"intent": "draw", "purpose": "aux"})
    agent._job_card.aux_geom = AuxGeom(layer=[2, 0], boxes_um=[[10.0, 20.0, 30.0, 40.0]])
    out = agent._apply_card_inject("insert_box", {"bbox_um": [1, 2, 3, 4], "layer": 2})
    assert out["bbox_um"] == [10.0, 20.0, 30.0, 40.0]


def test_insert_box_jobcard_object_runs_fake_pad(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent
    from job_card import JobCard

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    agent._child_local_bbox = list(_CHILD_LOCAL)
    agent._job_card = JobCard.from_dict(
        {
            "intent": "place",
            "purpose": "pad",
            "origin_um": list(_ORIGIN),
            "array": dict(_ARRAY),
            "aux_geom": {"margin_um": 30.0},
        }
    )
    fake = [
        _ORIGIN[0] + _CHILD_LOCAL[0],
        _ORIGIN[1] + _CHILD_LOCAL[1],
        _ORIGIN[0] + _CHILD_LOCAL[2],
        _ORIGIN[1] + _CHILD_LOCAL[3],
    ]
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool("insert_box", {"bbox_um": fake, "layer": 2}, "draw_box")
    assert "insert_instance" in spoken
    assert agent._write_count == 0
    assert not any(c[0].startswith("shape.insert_") for c in calls)


def test_insert_boxes_injects_card_boxes_ignores_model(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    card_boxes = [[100.0, 0.0, 110.0, 8.0], [120.0, 0.0, 130.0, 8.0]]
    agent._job_card = {
        "aux_geom": {"layer": [2, 0], "boxes_um": card_boxes, "margin_um": 30},
        "origin_um": [0.0, 0.0],
    }
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": [[9, 9, 10, 10]], "layer": 99},
            "draw_box",
        )
    write = next(c for c in calls if c[0] == "shape.insert_boxes")
    assert write[1]["boxes_um"] == card_boxes
    assert write[1]["layer"] == 2
    assert write[1]["cell"] == "00_new"
    assert agent._write_count == 2
    assert agent._write_txn_count == 1


def test_insert_boxes_card_empty_boxes_does_not_use_model(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    agent._job_card = {"aux_geom": {"boxes_um": [], "layer": [2, 0]}}
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": [[0, 0, 1, 1]]},
            "draw_box",
        )
    assert "忽略模型坐标" in spoken
    assert agent._write_count == 0
    assert agent._write_txn_count == 0
    assert not any(c[0] == "shape.insert_boxes" for c in calls)


def test_insert_boxes_rejects_fake_pad_batch(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    agent._job_card = {
        "child_local_bbox_um": _CHILD_LOCAL,
        "origin_um": _ORIGIN,
        "array": _ARRAY,
        "aux_geom": {"margin_um": 30.0},
    }
    fake = [
        _ORIGIN[0] + _CHILD_LOCAL[0],
        _ORIGIN[1] + _CHILD_LOCAL[1],
        _ORIGIN[0] + _CHILD_LOCAL[2],
        _ORIGIN[1] + _CHILD_LOCAL[3],
    ]
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_boxes",
            {"boxes_um": [fake]},
            "draw_box",
        )
    assert "insert_instance" in spoken
    assert agent._write_count == 0
    assert agent._write_txn_count == 0
    assert not any(c[0].startswith("shape.insert_") for c in calls)


def test_exec_refuses_insert_many_without_klink(tmp_path, monkeypatch):
    from deepseek_acp import DeepSeekAgent

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "00_new.gds"))
    calls = []
    agent = DeepSeekAgent()
    with patch("deepseek_acp.call_klink", _fake_klink_factory(calls)):
        spoken, _ = agent._exec_model_tool(
            "insert_many",
            {"items": [{"kind": "text", "text": "hi", "position_um": [0, 0]}]},
            "draw_box",
        )
    assert "禁止" in spoken
    assert "insert_many" in spoken
    assert calls == []


def test_agent_cannot_call_insert_many_via_fake_tools(tmp_path):
    agent = ROOT / "plugin" / "python" / "deepseek_acp.py"
    py_dir = ROOT / "plugin" / "python"
    layout = str(tmp_path / "00_new.gds")
    env = _agent_env(
        tmp_path,
        layout,
        AGENT_CHANNEL_LOOP="v1",
        AGENT_CHANNEL_FAKE_TOOLS="insert_many",
        AGENT_CHANNEL_FAKE_TOOL_ARGS=json.dumps(
            {"items": [{"kind": "text", "string": "pad", "position_um": [0, 0]}]}
        ),
        AGENT_CHANNEL_DEEPSEEK_FAKE="最终答案。",
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", str(agent)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(py_dir),
        env=env,
    )
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "test"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/new",
            "params": {"cwd": ".", "mcpServers": [], "layoutPath": layout},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/prompt",
            "params": {
                "sessionId": "sess_ds_x",
                "prompt": [{"type": "text", "text": "插入文字"}],
            },
        },
    ]
    payload = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
    out, err = proc.communicate(payload, timeout=8)
    lines = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    dumped = json.dumps(lines, ensure_ascii=False) + (err or "")
    assert "insert_many" in dumped
    assert "禁止" in dumped
    assert "shape.insert_many" not in dumped
    assert not any(m.get("method") == "session/request_permission" for m in lines)
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)
