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
TOL_UM = 0.02


def _tool_call(name, args, ident="c1"):
    return {
        "id": ident,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def _xy_close(a, b):
    return abs(float(a[0]) - float(b[0])) <= TOL_UM and abs(float(a[1]) - float(b[1])) <= TOL_UM


def _bbox_close(a, b):
    return all(abs(float(a[i]) - float(b[i])) <= TOL_UM for i in range(4))


def test_v2_hotpath_place_aux_rounds_screenshot_undo(monkeypatch, tmp_path):
    sys.path.insert(0, str(PY_DIR))
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    from job_card import COUPON_AUX_DEFAULT
    import deepseek_acp as ds

    snap = json.loads(FIXTURE.read_text(encoding="utf-8"))
    live = snap["instances"][0]
    local = [
        live["bbox_um"][0] - live["origin_um"][0],
        live["bbox_um"][1] - live["origin_um"][1],
        live["bbox_um"][2] - live["origin_um"][0] - (live["array"]["nb"] - 1) * live["array"]["b_um"][0],
        live["bbox_um"][3] - live["origin_um"][1],
    ]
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
        if "insert_box" in names:
            remain = 8
            card = getattr(agent, "_job_card", None)
            boxes = getattr(getattr(card, "aux_geom", None), "boxes_um", None) if card is not None else None
            idx = int(getattr(agent, "_aux_box_index", 0) or 0)
            if isinstance(boxes, list) and boxes:
                remain = max(1, len(boxes) - idx)
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [
                    _tool_call(
                        "insert_box",
                        {"bbox_um": list(WRONG_BOX), "boxes_um": [list(WRONG_BOX)]},
                        ident="box%d" % i,
                    )
                    for i in range(remain)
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

    assert agent._tool_rounds == len(completes)
    assert agent._tool_rounds <= 8
    assert completes[0] == ["submit_job_card"]
    assert "check" not in complete_stages
    for names in completes:
        assert "check" not in names
    assert agent._screenshots <= 1

    methods = [m for m, _p in klink_calls]
    prefetch = []
    for method, _payload in klink_calls:
        if method in ("instance.insert", "shape.insert_box"):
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
    assert _xy_close(inserts[0]["position_um"], card.origin_um)
    assert inserts[0]["array"]["na"] == 1
    assert inserts[0]["array"]["nb"] == 4
    assert inserts[0]["array"]["nb"] != 9

    want_boxes = list(card.aux_geom.boxes_um or [])
    written_boxes = [p["bbox_um"] for m, p in klink_calls if m == "shape.insert_box"]
    assert written_boxes
    assert len(written_boxes) == len(want_boxes)
    for got, want in zip(written_boxes, want_boxes):
        assert got != WRONG_BOX
        assert _bbox_close(got, want)

    writes = list(getattr(agent, "_this_turn_writes", None) or [])
    n_box_txns = sum(1 for w in writes if str(w.get("kind") or "") in ("draw_box", "box"))
    n_inst_txns = sum(1 for w in writes if str(w.get("kind") or "") in ("instance_write", "instance"))
    assert n_inst_txns == 1
    assert n_box_txns == len(want_boxes)
    undo_txn = n_inst_txns + n_box_txns
    assert undo_txn == 1 + len(want_boxes)
    blob = "\n".join(spoken)
    assert "undo_txn_count=%s" % undo_txn in blob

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
