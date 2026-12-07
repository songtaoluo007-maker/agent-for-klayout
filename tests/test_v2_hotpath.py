"""Grain-gate: FAKE v2 hot-path place+aux (no GUI, no live API)."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"
FIXTURE = ROOT / "tests" / "fixtures" / "teg_esd_ct_pitch_snap.json"

WRONG_POS = [-999.0, -999.0]
WRONG_BOX = [0.0, 0.0, 1.0, 1.0]


def _tool_call(name, args, ident="c1"):
    return {
        "id": ident,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def test_v2_hotpath_place_aux_rounds_screenshot_undo(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import COUPON_AUX_DEFAULT, child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    aux_submit = asdict(COUPON_AUX_DEFAULT)
    aux_submit.pop("boxes_um", None)

    klink_calls = []
    completes = []
    complete_stages = []
    spoken = []
    undo_calls = []
    updates = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": snap["cell"],
                "file": str(tmp_path / "x.gds"),
                "dbu": snap["dbu"],
                "layers": list(snap["layers"]),
                "top_cells": [snap["cell"]],
                "existing_left_um": snap["existing_left_um"],
                "bbox_um": list(snap["existing_bbox_um"]),
            }
        if method == "cell.list":
            return {
                "total": snap["n_cells"],
                "cells": [{"name": snap["cell"]}, {"name": live["child"]}],
            }
        if method == "instance.query":
            return {
                "parent": snap["cell"],
                "returned": 1,
                "instances": [dict(live)],
            }
        if method == "instance.insert":
            pos = payload.get("position_um") or [0.0, 0.0]
            arr = payload.get("array") if isinstance(payload.get("array"), dict) else {}
            nb = int(arr.get("nb") or 1)
            b_um = arr.get("b_um") or [0.0, 0.0]
            bbox_um = [
                float(pos[0]) + local[0],
                float(pos[1]) + local[1],
                float(pos[0]) + local[2] + (nb - 1) * float(b_um[0]),
                float(pos[1]) + local[3],
            ]
            return {
                "child": live["child"],
                "parent": snap["cell"],
                "bbox_um": bbox_um,
                "bbox_dbu": [0, 0, 1, 1],
            }
        if method == "shape.insert_boxes":
            return {"ok": True, "inserted": len(payload.get("boxes_um") or [])}
        if method in ("shape.insert_box", "view.highlight"):
            return {"ok": True}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        complete_stages.append(getattr(agent, "_stage", ""))
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "submit_job_card",
                        {
                            "intent": "place",
                            "purpose": "按现有列距在西侧再放 4 列",
                            "child": live["child"],
                            "origin_policy": "west_gap",
                            "pitch_source": "instance_query",
                            "array": {"na": 1, "nb": 4},
                            "min_gap_um": 100,
                            "aux_geom": aux_submit,
                        },
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        if "insert_instance" in names:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "insert_instance",
                        {
                            "child": live["child"],
                            "position_um": list(WRONG_POS),
                            "array": {"na": 9, "nb": 9},
                        },
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    real_undos = ds.run_undos
    monkeypatch.setattr(ds, "run_undos", lambda times: undo_calls.append(times) or real_undos(times))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: updates.append(u)
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._write_ok = False
    agent._write_count = 0
    agent._tool_rounds = 0
    agent._screenshots = 0
    agent._job_card = None
    agent._card_ready = False
    agent._placed = False
    agent._aux_box_index = 0
    agent._agent_loop([{"role": "user", "content": "按现有列距在西侧再放 4 列"}])

    drawing = [names for names, stage in zip(completes, complete_stages) if stage not in ("done", "aborted")]
    assert agent._tool_rounds == len(drawing)
    assert agent._tool_rounds == 1
    assert completes[0] == ["submit_job_card"]
    assert complete_stages[0] == "card"
    assert "inspect" not in complete_stages
    assert "place" not in complete_stages
    assert "draw" not in complete_stages
    assert "check" not in complete_stages
    for names in completes:
        assert "insert_instance" not in names
        assert "insert_boxes" not in names
        assert "insert_box" not in names
        assert "check" not in names
    assert agent._screenshots <= 1

    methods = [m for m, _p in klink_calls]
    prefetch = []
    for method, _payload in klink_calls:
        if method in ("instance.insert", "shape.insert_box", "shape.insert_boxes"):
            break
        prefetch.append(method)
    assert "layout.info" in prefetch
    assert "cell.list" in prefetch
    assert "instance.query" in prefetch
    assert methods.index("instance.query") < methods.index("instance.insert")

    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    card = agent._job_card
    assert card is not None
    assert card.array.nb == 4
    assert card.array.nb != live["array"]["nb"]
    assert inserts[0]["position_um"] != WRONG_POS
    assert all(
        abs(float(inserts[0]["position_um"][i]) - float(card.origin_um[i])) <= 0.02 for i in range(2)
    )
    assert inserts[0]["array"]["na"] == 1
    assert inserts[0]["array"]["nb"] == 4
    assert inserts[0]["array"]["nb"] != 9

    want_boxes = list(card.aux_geom.boxes_um or [])
    assert not any(m == "shape.insert_box" for m, _p in klink_calls)
    batches = [p for m, p in klink_calls if m == "shape.insert_boxes"]
    assert len(batches) == 1
    written_boxes = list(batches[0].get("boxes_um") or [])
    assert written_boxes
    assert len(written_boxes) == len(want_boxes)
    for got, want in zip(written_boxes, want_boxes):
        assert got != WRONG_BOX
        assert all(abs(float(got[i]) - float(want[i])) <= 0.02 for i in range(4))

    writes = list(getattr(agent, "_this_turn_writes", None) or [])
    n_box_geom = sum(1 for w in writes if str(w.get("kind") or "") in ("draw_box", "box"))
    n_inst_txns = sum(1 for w in writes if str(w.get("kind") or "") in ("instance_write", "instance"))
    assert n_inst_txns == 1
    assert n_box_geom == len(want_boxes)
    assert agent._write_count == n_inst_txns + n_box_geom
    assert agent._write_txn_count == 2
    blob = "\n".join(spoken)
    assert "undo_txn_count=2" in blob

    assert "自检通过" in blob
    assert "待自检" not in blob
    assert agent._write_ok is True
    assert agent._stage == "done"
    assert undo_calls == []

    usages = [u for u in updates if isinstance(u, dict) and u.get("sessionUpdate") == "usage_update"]
    assert usages
    last = usages[-1]
    assert last.get("toolRounds") == agent._tool_rounds
    assert last.get("screenshots") == agent._screenshots
    total = int((getattr(agent, "_turn_usage", None) or {}).get("total_tokens") or 0)
    assert total <= 40000
    if "usedTokens" in last:
        assert int(last.get("usedTokens") or 0) <= 40000
        assert int(last.get("usedTokens") or 0) == total


def _hot_klink(snap, live, local, tmp_path, klink_calls, selection=None):
    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": snap["cell"],
                "file": str(tmp_path / "x.gds"),
                "dbu": snap["dbu"],
                "layers": list(snap["layers"]),
                "top_cells": [snap["cell"]],
                "existing_left_um": snap["existing_left_um"],
                "bbox_um": list(snap["existing_bbox_um"]),
            }
        if method == "cell.list":
            return {
                "total": snap["n_cells"],
                "cells": [{"name": snap["cell"]}, {"name": live["child"]}],
            }
        if method == "instance.query":
            return {
                "parent": snap["cell"],
                "returned": 1,
                "instances": [dict(live)],
            }
        if method == "instance.insert":
            pos = payload.get("position_um") or [0.0, 0.0]
            arr = payload.get("array") if isinstance(payload.get("array"), dict) else {}
            nb = int(arr.get("nb") or 1)
            b_um = arr.get("b_um") or [0.0, 0.0]
            bbox_um = [
                float(pos[0]) + local[0],
                float(pos[1]) + local[1],
                float(pos[0]) + local[2] + (nb - 1) * float(b_um[0]),
                float(pos[1]) + local[3],
            ]
            return {
                "child": live["child"],
                "parent": snap["cell"],
                "bbox_um": bbox_um,
                "bbox_dbu": [0, 0, 1, 1],
            }
        if method == "shape.insert_boxes":
            return {"ok": True, "inserted": len(payload.get("boxes_um") or [])}
        if method == "shape.insert_box":
            return {"ok": True, "cell": snap["cell"], "kind": "box"}
        if method in ("view.highlight", "view.zoom_fit"):
            return {"ok": True}
        if method == "view.viewport":
            return {"bbox_um": [0.0, 0.0, 100.0, 40.0], "width_px": 100, "height_px": 40}
        if method == "selection.get":
            if selection is None:
                return {"count": 0, "objects": []}
            return dict(selection)
        return {}

    return fake_klink


def test_v2_capsule_west_row_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        if names:
            raise AssertionError("exact west-row capsule must not complete tools %s" % names)
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "按现有阵列再放一排"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card is not None
    assert agent._job_card.child == live["child"]
    assert agent._job_card.array.nb == 4
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert inserts[0]["child"] == live["child"]
    assert inserts[0]["array"]["nb"] == 4
    batches = [p for m, p in klink_calls if m == "shape.insert_boxes"]
    assert len(batches) == 1
    assert not any(m == "shape.insert_box" for m, _p in klink_calls)
    assert agent._write_txn_count == 2
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert "undo_txn_count=2" in blob
    assert completes == []
    for names in completes:
        assert "submit_job_card" not in names
        assert "insert_instance" not in names


def test_v2_capsule_north_row_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        if names:
            raise AssertionError("exact north-row capsule must not complete tools %s" % names)
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "按现有阵列再往北放一排"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card is not None
    assert agent._job_card.origin_policy == "north_gap"
    assert agent._job_card.child == live["child"]
    assert agent._job_card.array.nb == 4
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert abs(float(inserts[0]["position_um"][0]) - float(live["origin_um"][0])) <= 0.02
    assert float(inserts[0]["position_um"][1]) > float(live["origin_um"][1])
    assert inserts[0]["array"]["nb"] == 4
    batches = [p for m, p in klink_calls if m == "shape.insert_boxes"]
    assert len(batches) == 1
    assert not any(m == "shape.insert_box" for m, _p in klink_calls)
    assert agent._write_txn_count == 2
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert "undo_txn_count=2" in blob
    assert completes == []


def test_v2_capsule_south_and_east_row_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    cases = (
        ("按现有阵列再往南放一排", "south_gap", "y-"),
        ("南侧再放一排", "south_gap", "y-"),
        ("再往南放一排", "south_gap", "y-"),
        ("往南放一排", "south_gap", "y-"),
        ("按现有阵列再往东放一排", "east_gap", "x+"),
        ("东侧再放一排", "east_gap", "x+"),
        ("再往东放一排", "east_gap", "x+"),
        ("往东放一排", "east_gap", "x+"),
        ("再往右放一排", "east_gap", "x+"),
        ("往右放一排", "east_gap", "x+"),
        ("按现有阵列再往西放一排", "west_gap", "x-"),
        ("按现有阵列再往左放一排", "west_gap", "x-"),
        ("左侧再放一排", "west_gap", "x-"),
        ("再往西放一排", "west_gap", "x-"),
        ("往西放一排", "west_gap", "x-"),
        ("再往左放一排", "west_gap", "x-"),
        ("往左放一排", "west_gap", "x-"),
        ("按现有阵列再往右放一排", "east_gap", "x+"),
        ("右侧再放一排", "east_gap", "x+"),
        ("再往北放一排", "north_gap", "y+"),
        ("往北放一排", "north_gap", "y+"),
    )
    for prompt, policy, axis in cases:
        klink_calls = []
        completes = []
        spoken = []

        def fake_complete(messages, effort="none", tools=None, tool_choice=None, _prompt=prompt):
            names = [t["function"]["name"] for t in (tools or [])]
            completes.append(list(names))
            if names:
                raise AssertionError("exact %s capsule must not complete tools %s" % (_prompt, names))
            return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

        monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
        monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
        agent = ds.DeepSeekAgent()
        agent._say = lambda t: spoken.append(t)
        agent._think = lambda t: None
        agent._update = lambda u: None
        agent._effort = "none"
        agent._gate = lambda call_id, spec, kind: "allow-once"
        agent._agent_loop([{"role": "user", "content": prompt}])

        assert agent._tool_rounds == 0
        assert agent._stage == "done"
        assert agent._job_card is not None
        assert agent._job_card.origin_policy == policy
        assert agent._job_card.child == live["child"]
        assert agent._job_card.array.nb == 4
        inserts = [p for m, p in klink_calls if m == "instance.insert"]
        assert len(inserts) == 1
        pos = inserts[0]["position_um"]
        if axis == "y-":
            assert abs(float(pos[0]) - float(live["origin_um"][0])) <= 0.02
            assert float(pos[1]) < float(live["origin_um"][1])
        elif axis == "y+":
            assert abs(float(pos[0]) - float(live["origin_um"][0])) <= 0.02
            assert float(pos[1]) > float(live["origin_um"][1])
        elif axis == "x-":
            assert abs(float(pos[1]) - float(live["origin_um"][1])) <= 0.02
            assert float(pos[0]) < float(live["origin_um"][0])
        else:
            assert abs(float(pos[1]) - float(live["origin_um"][1])) <= 0.02
            assert float(pos[0]) > float(live["origin_um"][0])
        assert inserts[0]["array"]["nb"] == 4
        batches = [p for m, p in klink_calls if m == "shape.insert_boxes"]
        assert len(batches) == 1
        assert not any(m == "shape.insert_box" for m, _p in klink_calls)
        assert agent._write_txn_count == 2
        blob = "\n".join(spoken)
        assert "自检通过" in blob
        assert "undo_txn_count=2" in blob
        assert completes == []


def test_v2_capsule_west_row_tail_still_asks_model(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import COUPON_AUX_DEFAULT, child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    aux_submit = asdict(COUPON_AUX_DEFAULT)
    aux_submit.pop("boxes_um", None)
    klink_calls = []
    completes = []
    complete_stages = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        complete_stages.append(getattr(agent, "_stage", ""))
        if names == ["submit_job_card"]:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "submit_job_card",
                        {
                            "intent": "place",
                            "purpose": "按现有阵列再放一排，nb=8",
                            "child": live["child"],
                            "origin_policy": "west_gap",
                            "pitch_source": "instance_query",
                            "array": {"na": 1, "nb": 8},
                            "min_gap_um": 100,
                            "aux_geom": aux_submit,
                        },
                    )
                ],
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "按现有阵列再放一排，nb=8"}])

    drawing = [names for names, stage in zip(completes, complete_stages) if stage not in ("done", "aborted")]
    assert agent._tool_rounds == len(drawing)
    assert agent._tool_rounds == 1
    assert completes[0] == ["submit_job_card"]
    assert agent._job_card.array.nb == 8
    assert any(m == "instance.insert" for m, _p in klink_calls)


def test_v2_inspect_capsule_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds
    from job_card import INSPECT_CAPSULE_TOOLS, resolve_capsule

    want_method = {
        "查询版图": "layout.info",
        "看全图": "view.zoom_fit",
        "读工程": None,
        "当前选中": "selection.get",
        "高亮视口": "view.highlight",
        "当前选中了什么": "selection.get",
        "选中了什么": "selection.get",
        "有没有选中": "selection.get",
        "看选中": "selection.get",
        "查询一下当前版图": "layout.info",
        "看一下全图": "view.zoom_fit",
        "高亮一下视口": "view.highlight",
        "高亮当前视口": "view.highlight",
        "标一下视口": "view.highlight",
        "缩放到选中": "selection.get",
        "缩放到当前选中": "selection.get",
        "放大选中": "selection.get",
    }
    for prompt, klink_method in want_method.items():
        name = resolve_capsule(prompt)
        assert name in INSPECT_CAPSULE_TOOLS
        klink_calls = []
        completes = []
        spoken = []

        def fake_klink(method, params=None, timeout=20.0, _calls=klink_calls):
            _calls.append((method, dict(params or {})))
            if method == "layout.info":
                return {
                    "has_view": True,
                    "cell": "00_new",
                    "file": str(tmp_path / "x.gds"),
                    "dbu": 0.001,
                    "layers": [{"layer": 2, "datatype": 0}],
                    "top_cells": ["00_new"],
                }
            if method == "view.zoom_fit":
                return {"ok": True}
            if method == "selection.get":
                return {"count": 0, "objects": []}
            if method == "view.viewport":
                return {"bbox_um": [0.0, 0.0, 10.0, 10.0], "width_px": 100, "height_px": 40}
            if method == "view.highlight":
                return {"ok": True}
            if method == "view.zoom_box":
                return {"ok": True}
            return {}

        def fake_complete(messages, effort="none", tools=None, tool_choice=None, _prompt=prompt):
            names = [t["function"]["name"] for t in (tools or [])]
            completes.append(list(names))
            raise AssertionError("inspect capsule must not call the model, got %s" % names)

        monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
        monkeypatch.setattr(ds, "call_klink", fake_klink)
        agent = ds.DeepSeekAgent()
        agent._say = lambda t: spoken.append(t)
        agent._think = lambda t: None
        agent._update = lambda u: None
        agent._effort = "none"
        agent._gate = lambda call_id, spec, kind: "allow-once"
        reply = agent._agent_loop([{"role": "user", "content": prompt}])

        assert agent._tool_rounds == 0
        assert agent._stage == "done"
        assert completes == []
        if klink_method:
            assert any(m == klink_method for m, _p in klink_calls)
            assert spoken, "inspect capsule must say the tool result to the dock"
        assert not any(m.startswith("instance.insert") or m.startswith("shape.insert") for m, _p in klink_calls)
        assert getattr(agent, "_job_card", None) is not None
        assert agent._job_card.intent == "inspect"
        blob = "\n".join(spoken) + "\n" + (reply or "")
        assert "已收下作业卡" not in blob
        if name == "当前选中":
            assert "当前没有选中任何对象" in "\n".join(spoken)
        if name == "高亮视口":
            assert "高亮" in "\n".join(spoken)
        if name == "缩放到选中":
            assert "没有选中" in "\n".join(spoken)
            assert not any(m == "view.zoom_box" for m, _p in klink_calls)
        stored = agent._store.load_cards()
        assert not any(str(c.get("intent") or "") in ("inspect", "chat") for c in stored)
        assert not agent._store.cards_path.exists()


def test_v2_undo_capsule_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    cases = (
        ("撤销", 1),
        ("撤销一步", 1),
        ("悔一步", 1),
        ("撤销一下", 1),
        ("撤销一次", 1),
        ("撤一下", 1),
        ("悔一下", 1),
        ("撤销两个", 2),
        ("撤销两步", 2),
        ("撤销三步", 3),
        ("撤销上一步", 1),
        ("撤销上一次", 1),
        ("往回撤一步", 1),
        ("都撤", 20),
    )
    for prompt, times in cases:
        klink_calls = []
        completes = []
        spoken = []

        def fake_klink(method, params=None, timeout=20.0, _calls=klink_calls):
            _calls.append((method, dict(params or {})))
            if method == "edit.status":
                return {"has_undo": True, "has_redo": False, "undo_label": "klink: instance.insert"}
            if method == "edit.undo":
                return {
                    "before": {
                        "has_undo": True,
                        "has_redo": False,
                        "undo_label": "klink: instance.insert",
                    },
                    "after": {
                        "has_undo": True,
                        "has_redo": True,
                        "undo_label": "klink: instance.insert",
                    },
                }
            return {}

        def fake_complete(messages, effort="none", tools=None, tool_choice=None, _prompt=prompt):
            names = [t["function"]["name"] for t in (tools or [])]
            completes.append(list(names))
            raise AssertionError("undo capsule must not call the model, got %s" % names)

        monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
        monkeypatch.setattr(ds, "call_klink", fake_klink)
        import klink_bridge

        monkeypatch.setattr(klink_bridge, "call_klink", fake_klink)
        agent = ds.DeepSeekAgent()
        agent._say = lambda t: spoken.append(t)
        agent._think = lambda t: None
        agent._update = lambda u: None
        agent._effort = "none"
        agent._gate = lambda call_id, spec, kind: "allow-once"
        reply = agent._agent_loop([{"role": "user", "content": prompt}])

        assert agent._tool_rounds == 0
        assert agent._stage == "done"
        assert completes == []
        undos = [m for m, _p in klink_calls if m == "edit.undo"]
        assert len(undos) == times
        blob = "\n".join(spoken) + "\n" + (reply or "")
        assert "已收下作业卡" not in blob
        said = "\n".join(spoken)
        assert "已撤销" in said or "已连续撤销" in said
        stored = agent._store.load_cards()
        assert not any(str(c.get("intent") or "") == "undo" for c in stored)


def test_v2_draw_capsule_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        if method == "cell.list":
            return {"total": 1, "cells": [{"name": "00_new"}]}
        if method == "instance.query":
            return {"parent": "00_new", "returned": 0, "instances": []}
        if method == "view.viewport":
            return {"bbox_um": [0.0, 0.0, 100.0, 40.0], "width_px": 100, "height_px": 40}
        if method == "shape.insert_box":
            return {"ok": True, "cell": "00_new", "kind": "box"}
        if method == "view.highlight":
            return {}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        if names:
            raise AssertionError("draw capsule must not complete tools %s" % names)
        return {"content": "看过摘要", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop(
        [{"role": "user", "content": "在当前视口中心画一个 10 微米的方块到 2/0"}]
    )

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    boxes = [p for m, p in klink_calls if m == "shape.insert_box"]
    assert len(boxes) == 1
    bbox = boxes[0]["bbox_um"]
    assert all(abs(float(bbox[i]) - [45.0, 15.0, 55.0, 25.0][i]) <= 0.02 for i in range(4))
    assert boxes[0]["layer"] == 2
    assert boxes[0]["datatype"] == 0
    assert not any(m == "shape.insert_boxes" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "自检通过" in blob
    assert "origin_matches" not in blob
    assert "pitch_matches" not in blob
    assert "aux_box_count" not in blob
    assert "aux_layer" not in blob
    assert "aux_boxes_match" not in blob
    assert "跳过" not in blob
    assert "box_written" in blob
    assert agent._write_ok is True
    assert completes == []
    assert not any(m == "instance.query" for m, _p in klink_calls)
    assert "已预读取现场。" in reply
    assert "parent=" in reply
    assert "单元 " not in reply.split("自检")[0]
    stored = agent._store.load_cards()
    assert any(str(c.get("intent") or "") == "draw" for c in stored)
    from layout_check import report_from_last_check

    replay = report_from_last_check(agent._store)
    assert "自检通过" in replay
    assert "box_written" in replay
    assert "跳过" not in replay
    for names in completes:
        assert "submit_job_card" not in names
        assert "insert_box" not in names


def test_v2_draw_short_capsule_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    for prompt in ("画个方块", "画一个 10 微米方块到 2/0"):
        klink_calls = []

        def fake_klink(method, params=None, timeout=20.0, _calls=klink_calls):
            _calls.append((method, dict(params or {})))
            if method == "layout.info":
                return {
                    "has_view": True,
                    "cell": "00_new",
                    "file": str(tmp_path / "x.gds"),
                    "dbu": 0.001,
                    "layers": [{"layer": 2, "datatype": 0}],
                    "top_cells": ["00_new"],
                }
            if method == "cell.list":
                return {"total": 1, "cells": [{"name": "00_new"}]}
            if method == "view.viewport":
                return {"bbox_um": [0.0, 0.0, 100.0, 40.0], "width_px": 100, "height_px": 40}
            if method == "shape.insert_box":
                return {"ok": True, "cell": "00_new", "kind": "box"}
            return {}

        def fake_complete(messages, effort="none", tools=None, tool_choice=None):
            names = [t["function"]["name"] for t in (tools or [])]
            if names:
                raise AssertionError("draw capsule must not complete tools %s" % names)
            return {"content": "", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "usage": {}}

        monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
        monkeypatch.setattr(ds, "call_klink", fake_klink)
        agent = ds.DeepSeekAgent()
        agent._say = lambda t: None
        agent._think = lambda t: None
        agent._update = lambda u: None
        agent._effort = "none"
        agent._gate = lambda call_id, spec, kind: "allow-once"
        agent._agent_loop([{"role": "user", "content": prompt}])
        assert agent._tool_rounds == 0
        assert agent._stage == "done"
        assert any(m == "shape.insert_box" for m, _p in klink_calls)


def test_v2_see_chip_screenshot_then_one_describe(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    gated = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        if method == "view.viewport":
            return {"bbox_um": [0.0, 0.0, 10.0, 10.0], "width_px": 100, "height_px": 40}
        if method == "view.screenshot":
            return {
                "mode": "base64",
                "width_px": 100,
                "height_px": 40,
                "bytes": 12,
                "data_url": "data:image/png;base64,QUJD",
            }
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        if names:
            raise AssertionError("see chip must not choose tools %s" % names)
        blob = json.dumps(messages, ensure_ascii=False)
        assert "image_url" in blob or "data:image" in blob
        return {
            "content": "看见一排焊盘。",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: gated.append(kind) or "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "当前画布里是什么"}])

    assert agent._stage == "done"
    assert agent._tool_rounds == 1
    assert completes == [[]]
    assert "see" in gated
    assert any(m == "view.screenshot" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "看见一排焊盘" in blob
    assert "已收下作业卡" not in blob
    assert agent._screenshots == 1
    stored = agent._store.load_cards()
    assert not any(str(c.get("intent") or "") == "inspect" for c in stored)


def test_v2_see_chip_denied_skips_model(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        if method == "view.screenshot":
            return {"data_url": "data:image/png;base64,QUJD"}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("denied see chip must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "denied"
    reply = agent._agent_loop([{"role": "user", "content": "当前画布里是什么"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "aborted"
    assert completes == []
    assert not any(m == "view.screenshot" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert blob.strip()
    assert "看见一排焊盘" not in blob


def test_v2_tailed_canvas_question_is_not_see_chip(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        return {
            "content": "请先查询版图。",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: None
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "你能告诉我当前画布里的是什么东西吗"}])

    assert completes
    assert not any(m == "view.screenshot" for m, _p in klink_calls)


def test_v2_save_chip_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    gds = tmp_path / "x.gds"
    gds.write_bytes(b"")
    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(gds),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
            }
        if method == "layout.save_file":
            return {"ok": True, "path": str(gds)}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("save chip must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "保存版图"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert completes == []
    saves = [p for m, p in klink_calls if m == "layout.save_file"]
    assert len(saves) == 1
    assert str(saves[0].get("path") or "") == str(gds)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "已保存" in blob
    assert "已收下作业卡" not in blob
    stored = agent._store.load_cards()
    assert not any(str(c.get("intent") or "") == "save" for c in stored)


def test_v2_typed_polygon_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    prompt = "画多边形 0,0 30,0 15,25 到 2/0"
    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
            }
        if method == "shape.insert_polygon":
            return {"ok": True, "cell": "00_new", "kind": "polygon"}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("typed polygon must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": prompt}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert completes == []
    inserts = [p for m, p in klink_calls if m == "shape.insert_polygon"]
    assert len(inserts) == 1
    assert inserts[0]["points_um"] == [[0.0, 0.0], [30.0, 0.0], [15.0, 25.0]]
    assert inserts[0]["layer"] == 2
    assert inserts[0]["datatype"] == 0
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "已在" in blob and "多边形" in blob
    assert "已收下作业卡" not in blob
    assert "box_written" not in blob
    stored = agent._store.load_cards()
    assert not any(str(c.get("intent") or "") == "draw" for c in stored)


def test_v2_industrial_brief_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    prompt = (
        "按规格画\n"
        "层 2/0 矩形 0,0,40,8\n"
        "层 2/0 矩形 0,12,40,20\n"
        "层 113/0 矩形 0,0,4,4\n"
        "层 8/0 多边形 0,0 20,0 20,6 10,10\n"
        "单元 ESD_CT_Pad_33 原点 100,200 阵列 4x1 间距 190,0,0,190\n"
    )
    klink_calls = []
    completes = []
    spoken = []
    gates = []

    def fake_klink(method, params=None, timeout=20.0):
        payload = dict(params or {})
        klink_calls.append((method, payload))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
            }
        if method == "instance.insert":
            return {"ok": True, "child": payload.get("child"), "parent": "00_new", "bbox_dbu": [0, 0, 1, 1]}
        if method in ("shape.insert_boxes", "shape.insert_polygon"):
            return {"ok": True, "cell": "00_new"}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("industrial brief must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: gates.append(kind) or "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": prompt}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert completes == []
    assert gates == ["instance_write"]
    assert not any(m == "view.viewport" for m, _p in klink_calls)
    instances = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(instances) == 1
    assert instances[0]["child"] == "ESD_CT_Pad_33"
    assert instances[0]["position_um"] == [100.0, 200.0]
    assert instances[0]["parent"] == "00_new"
    assert instances[0]["array"]["na"] == 4 and instances[0]["array"]["a_um"] == [190.0, 0.0]
    boxes = [p for m, p in klink_calls if m == "shape.insert_boxes"]
    assert [p["layer"] for p in boxes] == [2, 113]
    assert len(boxes[0]["boxes_um"]) == 2
    polys = [p for m, p in klink_calls if m == "shape.insert_polygon"]
    assert len(polys) == 1 and polys[0]["points_um"][0] == [0.0, 0.0]
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "按规格写入" in blob
    assert "已收下作业卡" not in blob
    stored = agent._store.load_cards()
    assert not any(str(c.get("intent") or "") == "draw" for c in stored)


def test_v2_industrial_brief_missing_writes_nothing(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("incomplete brief must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "按规格画\n层 2/0 多边形 0,0 10,0"}])

    assert agent._tool_rounds == 0
    assert completes == []
    assert klink_calls == []
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "没有写入" in blob and "至少 3 个" in blob


def test_v2_bare_polygon_does_not_invent_vertices(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
            }
        if method == "shape.insert_polygon":
            return {"ok": True, "cell": "00_new", "kind": "polygon"}
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        return {
            "content": "请给出至少 3 个顶点。",
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "画多边形"}])

    assert agent._tool_rounds >= 1
    assert completes
    assert not any(m == "shape.insert_polygon" for m, _p in klink_calls)


def test_v2_polygon_howto_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    klink_calls = []
    completes = []
    spoken = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append((method, dict(params or {})))
        return {}

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("polygon howto must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "怎么画多边形"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert completes == []
    assert not any(m == "shape.insert_polygon" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "0,0 30,0 15,25" in blob


def test_v2_capsule_place_existing_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("place-existing capsule must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "按已有单元放置"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card.child == live["child"]
    assert agent._job_card.array.nb == 4
    assert agent._job_card.array.nb != live["array"]["nb"]
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert inserts[0]["position_um"] != live["origin_um"]
    assert inserts[0]["array"]["nb"] == 4
    assert not any(m == "shape.insert_boxes" for m, _p in klink_calls)
    assert agent._write_txn_count == 1
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert completes == []
    stored = agent._store.load_cards()
    assert any(str(c.get("intent") or "") == "place" for c in stored)


def test_v2_typed_place_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    prompt = "把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地"
    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("typed place must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": prompt}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card.child == "ESD_CT_Pad_33"
    assert agent._job_card.origin_policy == "west_gap"
    assert agent._job_card.pitch_um[0] == 190.0
    assert agent._job_card.array.nb == 4
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert inserts[0]["child"] == "ESD_CT_Pad_33"
    assert inserts[0]["position_um"] != live["origin_um"]
    assert inserts[0]["array"]["nb"] == 4
    assert not any(m == "shape.insert_boxes" for m, _p in klink_calls)
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert completes == []
    queries = [p for m, p in klink_calls if m == "instance.query"]
    assert queries and queries[0].get("child") == "ESD_CT_Pad_33"


def test_v2_typed_place_north_and_east_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    cases = (
        ("把 ESD_CT_Pad_33 按现有 190 µm 列距放到北侧空地", "north_gap", "y+"),
        ("把 ESD_CT_Pad_33 按现有 190 µm 列距放到东侧空地", "east_gap", "x+"),
    )
    for prompt, policy, axis in cases:
        klink_calls = []
        completes = []
        spoken = []

        def fake_complete(messages, effort="none", tools=None, tool_choice=None, _prompt=prompt):
            names = [t["function"]["name"] for t in (tools or [])]
            completes.append(list(names))
            raise AssertionError("typed %s must not call the model, got %s" % (_prompt, names))

        monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
        monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
        agent = ds.DeepSeekAgent()
        agent._say = lambda t: spoken.append(t)
        agent._think = lambda t: None
        agent._update = lambda u: None
        agent._effort = "none"
        agent._gate = lambda call_id, spec, kind: "allow-once"
        agent._agent_loop([{"role": "user", "content": prompt}])

        assert agent._tool_rounds == 0
        assert agent._stage == "done"
        assert agent._job_card.origin_policy == policy
        assert agent._job_card.child == "ESD_CT_Pad_33"
        inserts = [p for m, p in klink_calls if m == "instance.insert"]
        assert len(inserts) == 1
        pos = inserts[0]["position_um"]
        if axis == "y+":
            assert abs(float(pos[0]) - float(live["origin_um"][0])) <= 0.02
            assert float(pos[1]) > float(live["origin_um"][1])
        else:
            assert abs(float(pos[1]) - float(live["origin_um"][1])) <= 0.02
            assert float(pos[0]) > float(live["origin_um"][0])
        assert not any(m == "shape.insert_boxes" for m, _p in klink_calls)
        assert completes == []


def test_v2_typed_place_pitch_mismatch_aborts(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = dict(snap["instances"][0])
    live["array"] = dict(live["array"])
    live["array"]["b_um"] = [200.0, 0.0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("pitch mismatch must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop(
        [{"role": "user", "content": "把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地"}]
    )

    assert agent._tool_rounds == 0
    assert agent._stage == "aborted"
    assert not any(m == "instance.insert" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "现场列距" in blob
    assert "200" in blob
    assert "190" in blob
    assert completes == []


def test_v2_typed_place_missing_child_aborts(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("missing child must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop(
        [{"role": "user", "content": "把 NO_SUCH_PAD 按现有 190 µm 列距放到左侧空地"}]
    )

    assert agent._tool_rounds == 0
    assert agent._stage == "aborted"
    assert not any(m == "instance.insert" for m, _p in klink_calls)
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "NO_SUCH_PAD" in blob
    assert "没有单元" in blob
    assert completes == []


def test_v2_capsule_replicate_from_selection_zero_model_rounds(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []
    selection = {
        "count": 1,
        "objects": [
            {
                "kind": "instance",
                "cell": snap["cell"],
                "target_cell": live["child"],
                "bbox_um": list(live["bbox_um"]),
            }
        ],
    }

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("replicate capsule must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(
        ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls, selection=selection)
    )
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "复刻选中"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card.child == live["child"]
    assert agent._job_card.array.nb == live["array"]["nb"]
    assert any(m == "selection.get" for m, _p in klink_calls)
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert inserts[0]["array"]["nb"] == live["array"]["nb"]
    assert inserts[0]["position_um"] != live["origin_um"]
    assert not any(m == "shape.insert_boxes" for m, _p in klink_calls)
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert completes == []


def test_v2_capsule_replicate_without_selection_aborts(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import child_local_bbox_um
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = child_local_bbox_um(live, snap["dbu"])
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("empty selection must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls))
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "复刻选中"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "aborted"
    assert not any(m == "instance.insert" for m, _p in klink_calls)
    blob = "\n".join(spoken)
    assert "选中" in blob
    assert completes == []


def test_v2_capsule_replicate_1x1_selection(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    live = {
        "child": "Pad_A",
        "origin_um": [100.0, 50.0],
        "position_um": [100.0, 50.0],
        "bbox_um": [100.0, 50.0, 110.0, 70.0],
    }
    local = [0.0, 0.0, 10.0, 20.0]
    snap = {
        "cell": "00_new",
        "dbu": 0.001,
        "n_cells": 2,
        "layers": [{"layer": 2, "datatype": 0}],
        "existing_left_um": 100.0,
        "existing_bbox_um": [100.0, 50.0, 110.0, 70.0],
        "instances": [live],
    }
    selection = {
        "count": 1,
        "objects": [
            {"kind": "instance", "cell": "00_new", "target_cell": "Pad_A", "bbox_um": list(live["bbox_um"])}
        ],
    }
    klink_calls = []
    completes = []
    spoken = []

    def fake_complete(messages, effort="none", tools=None, tool_choice=None):
        names = [t["function"]["name"] for t in (tools or [])]
        completes.append(list(names))
        raise AssertionError("1x1 replicate capsule must not call the model, got %s" % names)

    monkeypatch.setattr(ds, "complete_chat_deepseek", fake_complete)
    monkeypatch.setattr(
        ds, "call_klink", _hot_klink(snap, live, local, tmp_path, klink_calls, selection=selection)
    )
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    agent._agent_loop([{"role": "user", "content": "复刻选中"}])

    assert agent._tool_rounds == 0
    assert agent._stage == "done"
    assert agent._job_card.array.na == 1
    assert agent._job_card.array.nb == 1
    inserts = [p for m, p in klink_calls if m == "instance.insert"]
    assert len(inserts) == 1
    assert inserts[0]["array"]["na"] == 1
    assert inserts[0]["array"]["nb"] == 1
    assert inserts[0]["position_um"][0] < live["origin_um"][0]
    assert inserts[0]["position_um"][1] == live["origin_um"][1]
    blob = "\n".join(spoken)
    assert "自检通过" in blob
    assert completes == []
