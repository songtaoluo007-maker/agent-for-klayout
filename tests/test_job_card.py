"""JobCard schema, validation, west_gap origin, and aux expand (no klink)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from job_card import (  # noqa: E402
    ACCEPT_LAST_CHIP,
    SAVE_CHIP,
    SEE_CHIP,
    CAPSULE_ALIASES,
    CAPSULE_MAP,
    CAPSULE_NEED_MODEL,
    CHIP_LABELS,
    DEFAULT_CHECKS,
    DRAW_CHECKS,
    GAP_POLICIES,
    INSPECT_CAPSULE_TOOLS,
    ORIGIN_POLICIES,
    SUGGESTIONS,
    live_pitch_matches,
    parse_typed_place,
    resolve_capsule,
    ArraySpec,
    JobCard,
    card_from_capsule,
    capsule_submit_payload,
    child_local_bbox_um,
    expand_aux_geom,
    fill_from_klink_raw,
    pick_child_instance,
    pick_pitch_instance,
    pick_selected_child,
    resolve_origin_east_gap,
    resolve_origin_north_gap,
    resolve_origin_south_gap,
    resolve_origin_west_gap,
    validate_ready,
    validate_submit,
)

CHILD = "ESD_CT_Pad_33"
LOCAL = [-3.65, 20.55, 197.35, 388.95]
LIVE_ORIGIN = [-3209.89, -693.88]
LIVE_NB = 8
PITCH_X = 190.0


def _live_bbox_um():
    ox, oy = LIVE_ORIGIN
    l, b, r, t = LOCAL
    return [
        ox + l,
        oy + b,
        ox + r + (LIVE_NB - 1) * PITCH_X,
        oy + t,
    ]


def _pitch_instance(na=1, nb=LIVE_NB):
    return {
        "child": CHILD,
        "origin_um": list(LIVE_ORIGIN),
        "bbox_um": _live_bbox_um(),
        "array": {
            "na": na,
            "nb": nb,
            "a_um": [0.0, 347.3],
            "b_um": [PITCH_X, 0.0],
        },
    }


def _west_card(**kwargs):
    data = {
        "id": "t-west",
        "intent": "place",
        "purpose": "按现有阵列再放一排",
        "child": CHILD,
        "origin_policy": "west_gap",
        "pitch_source": "instance_query",
        "pitch_um": [PITCH_X, 0.0],
        "array": {"na": 1, "nb": 4},
        "min_gap_um": 100,
        "aux_geom": {
            "layer": [2, 0],
            "margin_um": 30,
            "stroke_um": 8,
            "corner_policy": "no_overlap",
            "fids": {"size_um": 20, "gap_um": 8, "omit": ["NE"]},
            "ruler": {"height_um": 8, "pitches": 3, "side": "south"},
        },
    }
    data.update(kwargs)
    return JobCard.from_dict(data)


def test_validate_submit_only_intent_purpose():
    assert validate_submit({"intent": "place", "purpose": "再放一排"}) == []
    assert validate_submit({"intent": "draw", "purpose": "方块", "parent": None}) == []
    assert validate_submit({"intent": "place", "purpose": "x"}) == []
    assert validate_submit({"purpose": "缺 intent"}) != []
    assert validate_submit({"intent": "place"}) != []
    assert validate_submit("nope") != []
    assert validate_submit({"intent": "place", "purpose": "x", "origin_um": [0, 0]}) != []
    assert validate_submit({"intent": "place", "purpose": "x", "pitch_um": [190, 0]}) != []
    assert validate_submit({"intent": "place", "purpose": "x", "boxes_um": [[0, 0, 1, 1]]}) != []
    assert validate_submit({"intent": "place", "purpose": "x", "aux_geom": {"boxes_um": [[0, 0, 1, 1]]}}) != []


def test_validate_ready_requires_full_fields_and_west_gap_origin():
    incomplete = JobCard.from_dict(
        {"id": "j1", "intent": "place", "purpose": "再放一排", "origin_policy": "west_gap"}
    )
    errs = validate_ready(incomplete)
    assert any("parent" in e for e in errs)
    assert any("origin_um" in e for e in errs)
    spread = JobCard.from_dict(
        {
            "id": "j2",
            "intent": "place",
            "purpose": "再放一排",
            "parent": "00_new",
            "origin_policy": "west_gap",
            "origin_um": [0.0, 0.0],
            "array": {"na": 1, "nb": 4},
        }
    )
    assert any("pitch_um" in e for e in validate_ready(spread))
    single = JobCard.from_dict(
        {
            "id": "j3",
            "intent": "replicate",
            "purpose": "复刻选中",
            "parent": "00_new",
            "origin_policy": "west_gap",
            "origin_um": [-10.0, 0.0],
            "array": {"na": 1, "nb": 1},
        }
    )
    assert not any("pitch_um" in e for e in validate_ready(single))

    ready = _west_card(parent="00_new", origin_um=[-4416.24, -693.88])
    assert validate_ready(ready) == []


def test_capsule_omitted_checks_are_filled():
    card = card_from_capsule("按现有阵列再放一排")
    for item in DEFAULT_CHECKS:
        assert item in card.checks
    assert card.intent == "place"
    assert card.origin_policy == "west_gap"
    assert card.array.na == 1
    assert card.array.nb == 4
    assert card.min_gap_um == 100
    assert card.aux_geom.layer == [2, 0]
    assert card.aux_geom.margin_um == 30
    assert card.aux_geom.stroke_um == 8
    assert card.aux_geom.corner_policy == "no_overlap"
    assert card.aux_geom.fids.size_um == 20
    assert card.aux_geom.fids.gap_um == 8
    assert card.aux_geom.fids.omit == ["NE"]
    assert card.aux_geom.ruler.height_um == 8
    assert card.aux_geom.ruler.pitches == 3
    assert card.aux_geom.ruler.side == "south"
    json.dumps(card.to_dict())


def test_draw_capsule_uses_light_checks():
    card = card_from_capsule("画个方块")
    assert card.checks == list(DRAW_CHECKS)
    assert "origin_matches" not in card.checks
    assert "pitch_matches" not in card.checks
    assert "aux_box_count" not in card.checks
    assert "box_written" in card.checks


def test_resolve_origin_west_gap_uses_card_nb():
    snap = {
        "existing_left_um": -3518.89,
        "dbu": 0.001,
        "instances": [_pitch_instance(na=1, nb=LIVE_NB)],
    }
    card = _west_card()
    x, y = resolve_origin_west_gap(snap, card)
    assert y == -693.88
    assert abs(x - (-4416.24)) <= 0.02


def test_job_card_source_has_no_minus_4500_literal():
    text = (ROOT / "plugin" / "python" / "job_card.py").read_text(encoding="utf-8")
    assert "-4500" not in text


def test_capsule_map_keys_are_dock_suggestion_labels():
    labels = [label for label, prompt in SUGGESTIONS]
    prompts = [prompt for _label, prompt in SUGGESTIONS]
    assert len(labels) == len(set(labels))
    assert prompts == ["查询版图", "看全图", "读工程"]
    for prompt in prompts:
        assert prompt in CAPSULE_MAP
        assert CAPSULE_MAP[prompt]["intent"] == "inspect"
        assert (prompt, prompt) in SUGGESTIONS
    assert ACCEPT_LAST_CHIP not in labels
    assert ACCEPT_LAST_CHIP not in CAPSULE_MAP
    assert SAVE_CHIP not in labels
    assert SAVE_CHIP not in CAPSULE_MAP
    assert SEE_CHIP not in labels
    assert SEE_CHIP not in CAPSULE_MAP
    assert "画个方块" in CAPSULE_MAP
    assert "按现有阵列再往北放一排" in CAPSULE_MAP
    assert "按现有阵列再往南放一排" in CAPSULE_MAP
    assert "按现有阵列再往东放一排" in CAPSULE_MAP
    assert "画个方块" not in prompts
    assert CHIP_LABELS["按已有单元放置"] == "放置单元"
    assert CHIP_LABELS["按现有阵列再放一排"] == "西侧再放一排"
    assert CHIP_LABELS["按现有阵列再往北放一排"] == "北侧再放一排"
    assert CHIP_LABELS["按现有阵列再往南放一排"] == "南侧再放一排"
    assert CHIP_LABELS["按现有阵列再往东放一排"] == "东侧再放一排"
    for full, short in CHIP_LABELS.items():
        assert short != full
        assert short not in CAPSULE_MAP
        assert full in CAPSULE_MAP
        assert resolve_capsule(short) == full
    assert resolve_capsule("查询当前版图") == "查询版图"
    assert resolve_capsule("读一下当前工程源码") == "读工程"
    assert resolve_capsule("适应全图") == "看全图"
    assert resolve_capsule("画一个方块") == "画个方块"
    assert resolve_capsule("在当前视口中心画一个 10 微米的方块到 2/0") == "画个方块"
    assert resolve_capsule("画一个 10 微米方块到 2/0") == "画个方块"
    assert resolve_capsule("看选中") == "当前选中"
    assert resolve_capsule("放置单元") == "按已有单元放置"
    assert resolve_capsule("查询当前版图再改一下") is None
    for alias, key in CAPSULE_ALIASES.items():
        assert alias not in CAPSULE_MAP
        assert resolve_capsule(alias) == key
        assert key in CAPSULE_MAP
    assert resolve_capsule("验收刚才") is None
    assert resolve_capsule("保存版图") is None
    assert resolve_capsule("当前画布里是什么") is None
    assert resolve_capsule("画多边形 0,0 30,0 15,25 到 2/0") is None
    assert resolve_capsule("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地") is None
    assert "画多边形" not in CAPSULE_MAP
    assert ACCEPT_LAST_CHIP not in CAPSULE_ALIASES
    assert SAVE_CHIP not in CAPSULE_ALIASES
    assert SEE_CHIP not in CAPSULE_ALIASES


def test_parse_typed_place_pins_child_and_west_gap():
    doc = parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地")
    assert doc == {"child": "ESD_CT_Pad_33", "pitch_um": 190.0, "origin_policy": "west_gap"}
    assert parse_typed_place("把 FPC1 按现有 190微米 列距放到左侧空地")["child"] == "FPC1"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190um 列距放到左侧空地")["pitch_um"] == 190.0
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到西侧空地")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到北侧空地")["origin_policy"] == "north_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到南侧空地")["origin_policy"] == "south_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到东侧空地")["origin_policy"] == "east_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到右侧空地")["origin_policy"] == "east_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左边空地")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到西边空地")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到北边空地")["origin_policy"] == "north_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到南边空地")["origin_policy"] == "south_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到东边空地")["origin_policy"] == "east_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到右边空地")["origin_policy"] == "east_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左边的空地")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左边空白处")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到西边的空白处")["origin_policy"] == "west_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到北边的空地")["origin_policy"] == "north_gap"
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到上边空地") is None
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到上边的空白处") is None
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到下边空地") is None
    assert parse_typed_place("把这个放到左侧空地") is None
    assert parse_typed_place("把 ESD_CT_Pad_33 放到左侧空地") is None
    assert parse_typed_place("怎么把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地") is None
    assert parse_typed_place("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地，再画框") is None
    card = JobCard.from_dict({"intent": "place", "purpose": "x", "pitch_um": [190.0, 0.0]})
    assert live_pitch_matches(card, 190.0)
    assert not live_pitch_matches(card, 200.0)
    assert not live_pitch_matches(None, 190.0)


def test_accept_last_chip_is_non_model():
    src = (ROOT / "plugin" / "python" / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    check = (ROOT / "plugin" / "python" / "layout_check.py").read_text(encoding="utf-8")
    assert "ACCEPT_LAST_CHIP" in src
    assert "SAVE_CHIP" in (ROOT / "plugin" / "python" / "deepseek_acp.py").read_text(encoding="utf-8")
    assert "report_from_last_check" in src
    assert "没有上一张作业卡可验收" in check
    assert "streaming" in src
    assert "LayoutSnapshot()" not in src
    bind = src.split("def _bind_chip", 1)[1].split("def ", 1)[0]
    assert "setToolTip" in bind
    assert "prompt" in bind


def test_readme_lists_klayout_and_agent_architecture_links():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    notes = (ROOT / "docs" / "klayout-usage-notes.md").read_text(encoding="utf-8")
    assert "## 参考资料" in text
    assert "docs/klayout-usage-notes.md" in text
    assert "https://wiki.nanofab.ucsb.edu/wiki/KLayout_Design_Tips" in text
    assert "https://github.com/ericlebrasseur/klayout-tutorial" in text
    assert "https://zhuanlan.zhihu.com/p/29967206972" in text
    assert "https://www.klayout.de/forum/discussion/1501/fundamental-cell-instance-edit" in text
    assert "https://github.com/langchain-ai/langgraph" in text
    assert "https://github.com/SWE-agent/SWE-agent" in text
    assert "https://github.com/OpenHands/OpenHands" in text
    assert "https://github.com/anthropics/claude-agent-sdk-python" in text
    assert "https://github.com/openai/openai-agents-python" in text
    assert "https://www.klayout.de/doc.html" not in text
    assert "https://www.klayout.de/doc/manual/index.html" not in text
    assert "官方文档入口" not in text
    assert "公认最好" in text
    assert "传统人工心得" in text
    assert "https://wiki.nanofab.ucsb.edu/wiki/KLayout_Design_Tips" in notes
    assert "Edit in place" in notes
    assert "官方文档" not in notes


def test_fill_from_klink_raw_keeps_card_nb_and_reads_live_pitch():
    card = JobCard.from_dict(
        {
            "id": "t-fill",
            "intent": "place",
            "purpose": "再放一排",
            "child": CHILD,
            "origin_policy": "query_live",
            "pitch_source": "instance_query",
            "array": {"na": 1, "nb": 4},
        }
    )
    info = {"cell": "00_new", "dbu": 0.001}
    instances = [
        _pitch_instance(na=2, nb=LIVE_NB),
        {
            "child": "OTHER",
            "origin_um": [0.0, 0.0],
            "bbox_um": [0.0, 0.0, 10.0, 10.0],
            "array": {"na": 1, "nb": 4, "a_um": [0.0, 10.0], "b_um": [50.0, 0.0]},
        },
    ]
    fill_from_klink_raw(card, info, instances, {"cells": []})
    assert card.parent == "00_new"
    assert card.array.nb == 4
    assert card.array.na == 1
    assert card.pitch_um[0] == 190
    assert card.array.b_um[0] == 190
    assert card.array.a_um == [0.0, 347.3]


def test_expand_aux_geom_known_local_bbox_eight_boxes():
    origin = [0.0, 0.0]
    array = ArraySpec(na=1, nb=4, a_um=[0.0, 347.3], b_um=[PITCH_X, 0.0])
    aux = {
        "layer": [2, 0],
        "margin_um": 30,
        "stroke_um": 8,
        "corner_policy": "no_overlap",
        "fids": {"size_um": 20, "gap_um": 8, "omit": ["NE"]},
        "ruler": {"height_um": 8, "pitches": 3, "side": "south"},
    }
    boxes = expand_aux_geom(aux, LOCAL, origin, array)
    assert len(boxes) == 8
    for box in boxes:
        assert len(box) == 4
        assert box[0] < box[2]
        assert box[1] < box[3]

    ol, ob, oright, ot = -33.65, -9.45, 797.35, 418.95
    s = 8.0
    frame_bottom, frame_top, frame_left, frame_right = boxes[:4]
    assert frame_bottom == [ol, ob, oright, ob + s]
    assert frame_top == [ol, ot - s, oright, ot]
    assert frame_left == [ol, ob + s, ol + s, ot - s]
    assert frame_right == [oright - s, ob + s, oright, ot - s]
    # Shared edges only — no positive-area corner overlap.
    assert not (frame_left[1] < frame_bottom[3] and frame_bottom[1] < frame_left[1])
    assert not (frame_left[3] > frame_top[1] and frame_left[3] > frame_top[3])

    g, z = 8.0, 20.0
    fid_sw, fid_se, fid_nw = boxes[4:7]
    assert fid_sw == [ol - g - z, ob - g - z, ol - g, ob - g]
    assert fid_se == [oright + g, ob - g - z, oright + g + z, ob - g]
    assert fid_nw == [ol - g - z, ot + g, ol - g, ot + g + z]
    fid_ne = [oright + g, ot + g, oright + g + z, ot + g + z]
    assert fid_ne not in boxes

    ruler = boxes[7]
    assert ruler == [0.0, ob - 10.0 - 8.0, 3 * PITCH_X, ob - 10.0]


def test_west_gap_raises_without_existing_left_um():
    snap = {"dbu": 0.001, "instances": [_pitch_instance(na=1, nb=LIVE_NB)]}
    with pytest.raises(ValueError, match="existing_left_um"):
        resolve_origin_west_gap(snap, _west_card())


def test_fill_skips_aux_when_local_bbox_cannot_be_reversed():
    card = _west_card(origin_policy="user_given", origin_um=[0.0, 0.0])
    inst = {
        "child": CHILD,
        "bbox_um": [0.0, 0.0, 100.0, 100.0],
        "array": {"na": 1, "nb": LIVE_NB, "b_um": [PITCH_X, 0.0]},
    }
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [inst], None)
    assert card.aux_geom.boxes_um is None


def test_origin_policies_include_north_gap():
    assert "north_gap" in ORIGIN_POLICIES
    assert "west_gap" in ORIGIN_POLICIES
    assert "south_gap" in ORIGIN_POLICIES
    assert "east_gap" in ORIGIN_POLICIES
    assert GAP_POLICIES == frozenset(("west_gap", "north_gap", "south_gap", "east_gap"))


def test_child_local_bbox_orthogonal_row_matches_fixture():
    local = child_local_bbox_um(_pitch_instance(), 0.001)
    assert local is not None
    assert all(abs(local[i] - LOCAL[i]) <= 0.02 for i in range(4))


def test_child_local_bbox_uses_full_array_vectors():
    origin = [0.0, 0.0]
    inst = {
        "child": CHILD,
        "origin_um": origin,
        "bbox_um": [0.0, 0.0, 190.0 * 2 + 10.0, 40.0 + 5.0 + 10.0],
        "array": {
            "na": 2,
            "nb": 3,
            "a_um": [0.0, 40.0],
            "b_um": [190.0, 5.0],
        },
    }
    local = child_local_bbox_um(inst, 0.001)
    assert local is not None
    assert all(abs(local[i] - [0.0, 0.0, 10.0, 5.0][i]) <= 0.02 for i in range(4))


def test_fill_unswaps_na_nb_when_card_copies_live_count_onto_a():
    card = JobCard.from_dict(
        {
            "id": "t-swap",
            "intent": "place",
            "purpose": "再放一排",
            "child": CHILD,
            "origin_policy": "query_live",
            "pitch_source": "instance_query",
            "array": {"na": LIVE_NB, "nb": 1},
        }
    )
    fill_from_klink_raw(
        card,
        {"cell": "00_new", "dbu": 0.001},
        [_pitch_instance(na=1, nb=LIVE_NB)],
        None,
    )
    assert card.array.na == 1
    assert card.array.nb == LIVE_NB
    assert card.array.b_um[0] == PITCH_X
    assert card.array.a_um == [0.0, 347.3]


def test_fill_keeps_capsule_nb_when_not_an_axis_swap():
    card = JobCard.from_dict(
        {
            "id": "t-keep",
            "intent": "place",
            "purpose": "再放一排",
            "child": CHILD,
            "origin_policy": "query_live",
            "array": {"na": 1, "nb": 4},
        }
    )
    fill_from_klink_raw(
        card,
        {"cell": "00_new", "dbu": 0.001},
        [_pitch_instance(na=1, nb=LIVE_NB)],
        None,
    )
    assert card.array.na == 1
    assert card.array.nb == 4


def test_pick_pitch_instance_empty_child_takes_first_array():
    other = {
        "child": "OTHER",
        "origin_um": [0.0, 0.0],
        "bbox_um": [0.0, 0.0, 10.0, 10.0],
        "array": {"na": 1, "nb": 4, "b_um": [50.0, 0.0]},
    }
    live = _pitch_instance()
    assert pick_pitch_instance([other, live], None) is other
    assert pick_pitch_instance([other, live], "") is other
    assert pick_pitch_instance([other, live], CHILD) is live


def test_fill_copies_child_from_first_array_when_capsule_omits_it():
    card = JobCard.from_dict(dict(CAPSULE_MAP["按现有阵列再放一排"]))
    assert not card.child
    fill_from_klink_raw(
        card,
        {"cell": "00_new", "dbu": 0.001, "existing_left_um": -3518.89},
        [_pitch_instance()],
        None,
    )
    assert card.child == CHILD
    assert card.array.nb == 4
    assert card.array.b_um[0] == PITCH_X


def test_fill_draw_without_child_does_not_attach_live_array():
    card = card_from_capsule("画个方块")
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [_pitch_instance()], None)
    assert not card.child
    assert card.array is None
    assert card.parent == "00_new"


def test_capsule_submit_payload_is_json_safe_and_passes_validate():
    for name in CAPSULE_MAP:
        payload = capsule_submit_payload(name)
        json.dumps(payload)
        assert validate_submit(payload) == []
        assert "origin_um" not in payload
        assert "pitch_um" not in payload
        assert "boxes_um" not in payload
        aux = payload.get("aux_geom")
        if isinstance(aux, dict):
            assert "boxes_um" not in aux


def test_inspect_capsule_tools_and_need_model_are_named_capsules():
    for name, tool in INSPECT_CAPSULE_TOOLS.items():
        assert name in CAPSULE_MAP
        assert CAPSULE_MAP[name]["intent"] == "inspect"
        assert tool in (
            "layout_info",
            "zoom_fit",
            "read_project",
            "selection_get",
            "highlight_box",
            "zoom_selection",
        )
    for name in CAPSULE_NEED_MODEL:
        assert name in CAPSULE_MAP
    assert "按已有单元放置" not in CAPSULE_NEED_MODEL
    assert "复刻选中" not in CAPSULE_NEED_MODEL
    place = card_from_capsule("按已有单元放置")
    assert place.origin_policy == "west_gap"
    assert place.aux_geom is None
    assert place.array.nb == 4
    rep = card_from_capsule("复刻选中")
    assert rep.origin_policy == "west_gap"
    assert rep.intent == "replicate"
    north = card_from_capsule("按现有阵列再往北放一排")
    assert north.origin_policy == "north_gap"
    assert north.intent == "place"
    assert north.array.nb == 4
    assert north.aux_geom is not None
    south = card_from_capsule("按现有阵列再往南放一排")
    assert south.origin_policy == "south_gap"
    assert south.intent == "place"
    assert south.array.nb == 4
    assert south.aux_geom is not None
    east = card_from_capsule("按现有阵列再往东放一排")
    assert east.origin_policy == "east_gap"
    assert east.intent == "place"
    assert east.array.nb == 4
    assert east.aux_geom is not None
    assert "当前选中" in CAPSULE_MAP
    assert "高亮视口" in CAPSULE_MAP
    assert "缩放到选中" in CAPSULE_MAP
    assert "撤销" in CAPSULE_MAP
    assert CAPSULE_MAP["撤销"]["intent"] == "undo"
    assert resolve_capsule("高亮当前视口") == "高亮视口"
    assert resolve_capsule("当前选中了什么") == "当前选中"
    assert resolve_capsule("缩放到当前选中") == "缩放到选中"
    assert resolve_capsule("撤销两个") == "撤销"
    assert resolve_capsule("全部撤销") == "撤销"
    spoken = {
        "适应一下全图": "看全图",
        "读一下项目": "读工程",
        "高亮一下当前视口": "高亮视口",
        "标一下当前视口": "高亮视口",
        "看一下选中": "当前选中",
        "看一下当前选中": "当前选中",
        "选了什么": "当前选中",
        "放大一下选中": "缩放到选中",
        "放大到选中": "缩放到选中",
        "撤销一下": "撤销",
        "撤销一次": "撤销",
        "撤销上一步": "撤销",
        "撤销上一次": "撤销",
        "往回撤一步": "撤销",
        "撤一下": "撤销",
        "悔一下": "撤销",
        "查一下版图": "查询版图",
        "查一下当前版图": "查询版图",
        "有哪些层": "查询版图",
        "有什么层": "查询版图",
        "当前有哪些层": "查询版图",
        "图层有哪些": "查询版图",
        "有几层": "查询版图",
        "适应一下窗口": "看全图",
        "插入矩形": "画个方块",
        "读一下源码": "读工程",
        "缩放到全图": "看全图",
        "放大全图": "看全图",
        "画方块": "画个方块",
        "画矩形": "画个方块",
        "复刻一下选中": "复刻选中",
        "撤销三个": "撤销",
        "撤销三步": "撤销",
        "撤销四个": "撤销",
        "撤销四步": "撤销",
        "撤销五个": "撤销",
        "撤销五步": "撤销",
        "都撤": "撤销",
        "全撤": "撤销",
    }
    chip_labels = [label for label, _key in SUGGESTIONS]
    chip_keys = [key for _label, key in SUGGESTIONS]
    for alias, key in spoken.items():
        assert resolve_capsule(alias) == key
        assert alias not in chip_labels
        assert alias not in chip_keys
    assert resolve_capsule("撤销一下刚才画的") is None
    assert resolve_capsule("撤销上一步再看看") is None
    assert resolve_capsule("验收一下") is None
    assert resolve_capsule("看一下选中的焊盘") is None
    assert resolve_capsule("放大一下选中再放一排") is None
    assert resolve_capsule("画方块再大一点") is None
    assert resolve_capsule("撤销三步再看看") is None
    assert resolve_capsule("有哪些层可以改") is None
    assert resolve_capsule("有几层能画") is None
    assert resolve_capsule("插入矩形再大一点") is None
    assert resolve_capsule("都撤掉刚才的") is None
    assert resolve_capsule("南侧再放一排") == "按现有阵列再往南放一排"
    assert resolve_capsule("东侧再放一排") == "按现有阵列再往东放一排"
    assert resolve_capsule("按现有阵列再往西放一排") == "按现有阵列再放一排"
    assert resolve_capsule("按现有阵列再往左放一排") == "按现有阵列再放一排"
    assert resolve_capsule("按现有阵列再往右放一排") == "按现有阵列再往东放一排"
    assert resolve_capsule("左侧再放一排") == "按现有阵列再放一排"
    assert resolve_capsule("右侧再放一排") == "按现有阵列再往东放一排"
    row_shorts = {
        "再往西放一排": "按现有阵列再放一排",
        "往西放一排": "按现有阵列再放一排",
        "再往左放一排": "按现有阵列再放一排",
        "往左放一排": "按现有阵列再放一排",
        "再往东放一排": "按现有阵列再往东放一排",
        "往东放一排": "按现有阵列再往东放一排",
        "再往右放一排": "按现有阵列再往东放一排",
        "往右放一排": "按现有阵列再往东放一排",
        "再往北放一排": "按现有阵列再往北放一排",
        "往北放一排": "按现有阵列再往北放一排",
        "再往南放一排": "按现有阵列再往南放一排",
        "往南放一排": "按现有阵列再往南放一排",
    }
    chip_labels = [label for label, _key in SUGGESTIONS]
    chip_keys = [key for _label, key in SUGGESTIONS]
    for alias, key in row_shorts.items():
        assert resolve_capsule(alias) == key
        assert alias not in CAPSULE_MAP
        assert alias not in chip_labels
        assert alias not in chip_keys
    assert resolve_capsule("再往西放一排，再画框") is None
    assert resolve_capsule("往北放一排。") is None
    assert resolve_capsule("往上放一排") is None
    assert resolve_capsule("往下放一排") is None
    assert resolve_capsule("再往上放一排") is None
    assert resolve_capsule("上侧再放一排") is None
    assert resolve_capsule("下侧再放一排") is None
    assert resolve_capsule("复刻当前选中") == "复刻选中"
    assert resolve_capsule("看一下全图") == "看全图"
    assert resolve_capsule("高亮一下视口") == "高亮视口"
    assert resolve_capsule("查询一下当前版图") == "查询版图"
    assert resolve_capsule("读一下当前工程") == "读工程"
    assert resolve_capsule("按现有阵列再往西放一排，再画框") is None
    assert resolve_capsule("复刻当前选中后再画框") is None
    prompts = [p for _l, p in SUGGESTIONS]
    assert "当前选中" not in prompts
    assert "高亮视口" not in prompts
    assert "缩放到选中" not in prompts
    assert "撤销" not in prompts
    assert "按现有阵列再往南放一排" not in prompts
    assert "按现有阵列再往东放一排" not in prompts


def test_pick_selected_child_skips_shapes_and_uses_target_cell():
    sel = {
        "objects": [
            {"kind": "shape", "cell": "00_new", "target_cell": "NOPE"},
            {"kind": "instance", "cell": "00_new", "target_cell": "ESD_CT_Pad_33"},
        ]
    }
    assert pick_selected_child(sel) == "ESD_CT_Pad_33"
    assert pick_selected_child({"objects": []}) is None
    assert pick_selected_child(None) is None


def test_pick_child_instance_accepts_1x1():
    single = {
        "child": CHILD,
        "origin_um": [0.0, 0.0],
        "bbox_um": [0.0, 0.0, 10.0, 20.0],
    }
    assert pick_pitch_instance([single], CHILD) is None
    assert pick_child_instance([single], CHILD) is single
    assert pick_child_instance([single], "OTHER") is None


def test_west_gap_single_instance_without_array():
    inst = {
        "child": CHILD,
        "origin_um": [100.0, 50.0],
        "bbox_um": [100.0, 50.0, 110.0, 70.0],
    }
    card = JobCard.from_dict(
        {
            "intent": "replicate",
            "purpose": "复刻选中",
            "child": CHILD,
            "origin_policy": "west_gap",
            "min_gap_um": 100,
            "array": {"na": 1, "nb": 1},
        }
    )
    x, y = resolve_origin_west_gap(
        {"dbu": 0.001, "existing_left_um": 100.0, "instances": [inst]},
        card,
    )
    assert y == 50.0
    assert abs(x - (-10.0)) <= 0.02


def test_fill_replicate_1x1_keeps_na_nb_one():
    inst = {
        "child": CHILD,
        "origin_um": [0.0, 0.0],
        "bbox_um": [0.0, 0.0, 10.0, 20.0],
    }
    card = JobCard.from_dict(dict(CAPSULE_MAP["复刻选中"]))
    card.child = CHILD
    fill_from_klink_raw(
        card,
        {"cell": "00_new", "dbu": 0.001, "existing_left_um": 0.0},
        [inst],
        None,
    )
    assert card.array.na == 1
    assert card.array.nb == 1
    assert card.origin_um is not None
    assert card.origin_um[0] < 0


def test_fill_replicate_copies_live_na_nb_place_does_not():
    live = _pitch_instance(na=1, nb=LIVE_NB)
    info = {"cell": "00_new", "dbu": 0.001, "existing_left_um": -3518.89}
    place = JobCard.from_dict(dict(CAPSULE_MAP["按已有单元放置"]))
    fill_from_klink_raw(place, info, [live], None)
    assert place.array.nb == 4
    assert place.array.nb != LIVE_NB
    rep = JobCard.from_dict(dict(CAPSULE_MAP["复刻选中"]))
    rep.child = CHILD
    fill_from_klink_raw(rep, info, [live], None)
    assert rep.array.na == 1
    assert rep.array.nb == LIVE_NB


def test_pick_pitch_instance_accepts_na_gt_1():
    inst = {
        "child": CHILD,
        "origin_um": list(LIVE_ORIGIN),
        "bbox_um": [0.0, 0.0, 10.0, 10.0],
        "array": {"na": 8, "nb": 1, "a_um": [0.0, 2200.0], "b_um": [0.0, 0.0]},
    }
    assert pick_pitch_instance([inst], CHILD) is inst


def test_fill_west_gap_uses_instance_bbox_when_info_has_no_left():
    card = _west_card()
    inst = _pitch_instance()
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [inst], None)
    left = inst["bbox_um"][0]
    want_x = left - 100.0 - 30.0 - LOCAL[2] - 3 * PITCH_X
    assert abs(card.origin_um[0] - want_x) <= 0.02
    assert card.origin_um[1] == LIVE_ORIGIN[1]


def test_resolve_origin_north_gap_keeps_x_and_uses_card_nb():
    snap = {
        "existing_top_um": -304.93,
        "dbu": 0.001,
        "instances": [_pitch_instance(na=1, nb=LIVE_NB)],
    }
    card = _west_card(origin_policy="north_gap", pitch_um=[PITCH_X, 0.0])
    x, y = resolve_origin_north_gap(snap, card)
    assert abs(x - LIVE_ORIGIN[0]) <= 0.02
    want_y = -304.93 + 100.0 + 30.0 - LOCAL[1]
    assert abs(y - want_y) <= 0.02


def test_fill_north_gap_uses_instance_bbox_top_when_info_has_no_top():
    card = JobCard.from_dict(dict(CAPSULE_MAP["按现有阵列再往北放一排"]))
    inst = _pitch_instance()
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [inst], None)
    top = inst["bbox_um"][3]
    want_y = top + 100.0 + 30.0 - LOCAL[1]
    assert abs(card.origin_um[1] - want_y) <= 0.02
    assert abs(card.origin_um[0] - LIVE_ORIGIN[0]) <= 0.02
    assert card.origin_policy == "north_gap"
    assert card.child == CHILD
    assert card.array.nb == 4


def test_resolve_origin_south_gap_keeps_x_and_uses_card_nb():
    snap = {
        "existing_bottom_um": -673.33,
        "dbu": 0.001,
        "instances": [_pitch_instance(na=1, nb=LIVE_NB)],
    }
    card = _west_card(origin_policy="south_gap", pitch_um=[PITCH_X, 0.0])
    x, y = resolve_origin_south_gap(snap, card)
    assert abs(x - LIVE_ORIGIN[0]) <= 0.02
    want_y = -673.33 - 100.0 - 30.0 - LOCAL[3]
    assert abs(y - want_y) <= 0.02


def test_fill_south_gap_uses_instance_bbox_bottom_when_info_has_no_bottom():
    card = JobCard.from_dict(dict(CAPSULE_MAP["按现有阵列再往南放一排"]))
    inst = _pitch_instance()
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [inst], None)
    bottom = inst["bbox_um"][1]
    want_y = bottom - 100.0 - 30.0 - LOCAL[3]
    assert abs(card.origin_um[1] - want_y) <= 0.02
    assert abs(card.origin_um[0] - LIVE_ORIGIN[0]) <= 0.02
    assert card.origin_policy == "south_gap"
    assert card.child == CHILD
    assert card.array.nb == 4


def test_resolve_origin_east_gap_keeps_y_and_uses_card_nb():
    snap = {
        "existing_right_um": -1693.54,
        "dbu": 0.001,
        "instances": [_pitch_instance(na=1, nb=LIVE_NB)],
    }
    card = _west_card(origin_policy="east_gap", pitch_um=[PITCH_X, 0.0])
    x, y = resolve_origin_east_gap(snap, card)
    assert abs(y - LIVE_ORIGIN[1]) <= 0.02
    want_x = -1693.54 + 100.0 + 30.0 - LOCAL[0]
    assert abs(x - want_x) <= 0.02


def test_fill_east_gap_uses_instance_bbox_right_when_info_has_no_right():
    card = JobCard.from_dict(dict(CAPSULE_MAP["按现有阵列再往东放一排"]))
    inst = _pitch_instance()
    fill_from_klink_raw(card, {"cell": "00_new", "dbu": 0.001}, [inst], None)
    right = inst["bbox_um"][2]
    want_x = right + 100.0 + 30.0 - LOCAL[0]
    assert abs(card.origin_um[0] - want_x) <= 0.02
    assert abs(card.origin_um[1] - LIVE_ORIGIN[1]) <= 0.02
    assert card.origin_policy == "east_gap"
    assert card.child == CHILD
    assert card.array.nb == 4
