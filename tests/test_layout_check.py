"""layout_check.evaluate truth table against the TEG snap fixture."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from job_card import (  # noqa: E402
    DEFAULT_CHECKS,
    DRAW_CHECKS,
    JobCard,
    expand_aux_geom,
)
from layout_check import (  # noqa: E402
    CheckReport,
    LayoutSnapshot,
    evaluate,
    format_report,
    report_from_last_check,
)
from memory_store import MemoryStore  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "teg_esd_ct_pitch_snap.json"
CHILD = "ESD_CT_Pad_33"
LOCAL = [-3.65, 20.55, 197.35, 388.95]
ORIGIN = [-4500.0, -693.88]
PITCH = [190.0, 0.0]


def _load_snap():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _card(**kwargs):
    data = {
        "id": "t-teg",
        "intent": "place",
        "purpose": "按现有阵列再放一排",
        "parent": "00_new",
        "child": CHILD,
        "origin_um": list(ORIGIN),
        "origin_policy": "west_gap",
        "pitch_um": list(PITCH),
        "pitch_source": "instance_query",
        "array": {"na": 1, "nb": 4, "b_um": list(PITCH), "a_um": [0.0, 0.0]},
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
    card = JobCard.from_dict(data)
    if card.aux_geom is not None and card.origin_um is not None:
        card.aux_geom.boxes_um = expand_aux_geom(
            card.aux_geom, LOCAL, card.origin_um, card.array
        )
    return card


def _by_id(report: CheckReport) -> dict:
    return {item["id"]: item for item in report.checks}


def test_happy_path_fixture_passes_default_checks():
    snap = _load_snap()
    card = _card()
    expected = expand_aux_geom(card.aux_geom, LOCAL, card.origin_um, card.array)
    written = snap["this_turn_writes"][1]["boxes_um"]
    assert len(written) == len(expected) == 8
    for got, want in zip(written, expected):
        assert all(abs(float(got[i]) - float(want[i])) <= 0.02 for i in range(4))

    report = evaluate(card, snap)
    assert report.ok is True
    assert report.undo_recommended is False
    assert report.undo_txn_count == snap["undo_txn_count"] == 2
    assert [item["id"] for item in report.checks] == list(DEFAULT_CHECKS)
    by_id = _by_id(report)
    for cid in DEFAULT_CHECKS:
        assert cid in by_id
        assert by_id[cid]["skipped"] is False
        assert by_id[cid]["ok"] is True
    assert by_id["no_save"]["ok"] is True
    assert by_id["cell_count"]["ok"] is True


def test_origin_off_by_0_03_um_fails_and_recommends_undo():
    snap = _load_snap()
    snap["this_turn_writes"][0]["origin_um"][0] += 0.03
    report = evaluate(_card(), snap)
    item = _by_id(report)["origin_matches"]
    assert item["skipped"] is False
    assert item["ok"] is False
    assert report.ok is False
    assert report.undo_recommended is True
    assert report.undo_txn_count == 2


def test_missing_origin_um_skips_origin_matches():
    snap = _load_snap()
    card = _card(origin_um=None)
    report = evaluate(card, snap)
    item = _by_id(report)["origin_matches"]
    assert item["skipped"] is True
    assert item["ok"] is True
    assert report.ok is True


def test_saved_true_fails_no_save():
    snap = _load_snap()
    snap["saved"] = True
    report = evaluate(_card(), snap)
    item = _by_id(report)["no_save"]
    assert item["skipped"] is False
    assert item["ok"] is False
    assert report.ok is False
    assert report.undo_recommended is True


def test_n_cells_increase_fails_cell_count():
    snap = _load_snap()
    snap["n_cells"] = snap["n_cells_before"] + 1
    report = evaluate(_card(), snap)
    item = _by_id(report)["cell_count"]
    assert item["skipped"] is False
    assert item["ok"] is False
    assert report.ok is False
    assert report.undo_recommended is True


def test_identity_trans_skips_when_trans_missing():
    snap = _load_snap()
    snap["this_turn_writes"][0].pop("trans", None)
    report = evaluate(_card(), snap)
    item = _by_id(report)["identity_trans"]
    assert item["skipped"] is True
    assert item["ok"] is True
    assert report.ok is True


def test_aux_checks_skip_without_aux_geom():
    snap = _load_snap()
    snap["this_turn_writes"] = [snap["this_turn_writes"][0]]
    card = _card(aux_geom=None)
    report = evaluate(card, snap)
    by_id = _by_id(report)
    for cid in ("aux_box_count", "aux_layer", "aux_boxes_match"):
        assert by_id[cid]["skipped"] is True
        assert by_id[cid]["ok"] is True
    assert report.ok is True


def test_empty_writes_do_not_fail_expanded_aux():
    card = _card()
    assert card.aux_geom is not None
    assert card.aux_geom.boxes_um
    report = evaluate(card, LayoutSnapshot())
    by_id = _by_id(report)
    for cid in ("aux_box_count", "aux_layer", "aux_boxes_match"):
        assert by_id[cid]["skipped"] is True
        assert by_id[cid]["ok"] is True
    assert report.ok is True
    blob = format_report(report)
    assert blob.startswith("自检通过")
    assert "跳过" not in blob


def test_evaluate_runs_only_listed_checks():
    snap = _load_snap()
    card = _card()
    card.checks = ["no_save", "cell_count"]
    report = evaluate(card, snap)
    assert [item["id"] for item in report.checks] == ["no_save", "cell_count"]
    assert report.ok is True


def test_draw_light_checks_omit_origin_pitch_aux():
    card = JobCard.from_dict({"intent": "draw", "purpose": "画个方块", "aux_geom": None})
    assert card.checks == list(DRAW_CHECKS)
    snap = LayoutSnapshot.from_dict(
        {
            "this_turn_writes": [
                {"kind": "draw_box", "bbox_um": [45.0, 15.0, 55.0, 25.0], "layer": [2, 0]}
            ],
            "n_cells": 1,
            "n_cells_before": 1,
            "layers": ["2/0"],
            "layers_before": ["2/0"],
            "saved": False,
            "undo_txn_count": 1,
        }
    )
    report = evaluate(card, snap)
    assert report.ok is True
    ids = [item["id"] for item in report.checks]
    assert ids == list(DRAW_CHECKS)
    assert "origin_matches" not in ids
    assert "pitch_matches" not in ids
    assert "aux_box_count" not in ids
    blob = format_report(report)
    assert blob.startswith("自检通过")
    assert "origin_matches" not in blob
    assert "pitch_matches" not in blob
    assert "跳过" not in blob
    assert "box_written 通过" in blob


def test_format_report_omits_skipped_lines():
    snap = _load_snap()
    card = _card(origin_um=None)
    report = evaluate(card, snap)
    assert _by_id(report)["origin_matches"]["skipped"] is True
    blob = format_report(report)
    assert "origin_matches" not in blob
    assert "跳过" not in blob
    assert blob.startswith("自检通过")


def test_report_from_last_check_replays_snap_not_empty(tmp_path):
    store = MemoryStore(str(tmp_path / "x.gds"), root=tmp_path)
    assert report_from_last_check(store) == "没有上一张作业卡可验收"
    card = JobCard.from_dict({"intent": "draw", "purpose": "画个方块", "aux_geom": None})
    empty = report_from_last_check(type("S", (), {"load_last_check": lambda self: {"card": card.to_dict(), "snap": {}}})())
    assert "自检未通过" in empty
    assert "box_written" in empty
    snap = {
        "this_turn_writes": [
            {"kind": "draw_box", "bbox_um": [45.0, 15.0, 55.0, 25.0], "layer": [2, 0]}
        ],
        "n_cells": 1,
        "n_cells_before": 1,
        "layers": ["2/0"],
        "layers_before": ["2/0"],
        "saved": False,
        "undo_txn_count": 1,
    }
    store.save_last_check(card.to_dict(), snap)
    blob = report_from_last_check(store)
    assert blob.startswith("自检通过")
    assert "box_written 通过" in blob
    assert "跳过" not in blob


def test_box_written_fails_without_box():
    card = JobCard.from_dict({"intent": "draw", "purpose": "画个方块", "aux_geom": None})
    report = evaluate(card, LayoutSnapshot())
    item = _by_id(report)["box_written"]
    assert item["skipped"] is False
    assert item["ok"] is False
    assert report.ok is False
    assert report.undo_recommended is True


def test_layout_check_modules_do_not_import_pya():
    text = (ROOT / "plugin" / "python" / "layout_check.py").read_text(encoding="utf-8")
    assert "pya" not in text
    fixture = FIXTURE.read_text(encoding="utf-8")
    assert "points" not in fixture
    assert "data_url" not in fixture
    assert "n_cells_before" in fixture
    assert "layers_before" in fixture
    assert "undo_txn_count" in fixture
    assert "report.json" not in fixture
