"""Evaluate JobCard checks against a layout snapshot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from job_card import DEFAULT_CHECKS, GAP_POLICIES, JobCard

TOL_UM = 0.02

_INSTANCE_KINDS = ("instance", "instance_write")
_BOX_KINDS = ("box", "draw_box")


@dataclass
class LayoutSnapshot:
    this_turn_writes: list = field(default_factory=list)
    n_cells: Optional[int] = None
    n_cells_before: Optional[int] = None
    layers: Optional[list] = None
    layers_before: Optional[list] = None
    saved: bool = False
    undo_txn_count: int = 0
    existing_bbox_um: Optional[list] = None
    dut_bbox_um: Optional[list] = None

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "LayoutSnapshot":
        raw = dict(data or {})
        layers = raw.get("layers")
        layers_before = raw.get("layers_before")
        n_cells = raw.get("n_cells")
        n_cells_before = raw.get("n_cells_before")
        undo = raw.get("undo_txn_count")
        return cls(
            this_turn_writes=list(raw.get("this_turn_writes") or []),
            n_cells=None if n_cells is None else int(n_cells),
            n_cells_before=None if n_cells_before is None else int(n_cells_before),
            layers=None if layers is None else [str(x) for x in layers],
            layers_before=None if layers_before is None else [str(x) for x in layers_before],
            saved=bool(raw.get("saved") or False),
            undo_txn_count=0 if undo is None else int(undo),
            existing_bbox_um=_as_bbox(raw.get("existing_bbox_um")),
            dut_bbox_um=_as_bbox(raw.get("dut_bbox_um")),
        )


@dataclass
class CheckReport:
    ok: bool
    checks: list
    undo_recommended: bool
    undo_txn_count: int


def format_report(report: CheckReport) -> str:
    lines = ["自检通过。" if report.ok else "自检未通过。"]
    for item in report.checks:
        if item.get("skipped"):
            continue
        cid = str(item.get("id") or "")
        status = "通过" if item.get("ok") else "未通过"
        detail = str(item.get("detail") or "").strip()
        lines.append("%s %s%s" % (cid, status, (" " + detail) if detail else ""))
    lines.append("undo_txn_count=%s" % int(report.undo_txn_count or 0))
    return "\n".join(lines)


def report_from_last_check(store: Any) -> str:
    """Replay the last write-turn snapshot. Empty snap is not a pass."""
    data = None
    if store is not None and hasattr(store, "load_last_check"):
        try:
            data = store.load_last_check()
        except Exception:
            data = None
    if not isinstance(data, dict) or not data.get("card"):
        return "没有上一张作业卡可验收"
    card = data.get("card")
    snap = data.get("snap") if isinstance(data.get("snap"), dict) else {}
    return format_report(evaluate(card, snap))


def evaluate(card: JobCard, snap: LayoutSnapshot) -> CheckReport:
    if isinstance(card, dict):
        card = JobCard.from_dict(card)
    if isinstance(snap, dict):
        snap = LayoutSnapshot.from_dict(snap)
    wanted = [str(x) for x in (getattr(card, "checks", None) or []) if str(x).strip()]
    if not wanted:
        wanted = list(DEFAULT_CHECKS)
    checks = []
    for cid in wanted:
        fn = CHECK_FNS.get(cid)
        if fn is None:
            checks.append(_item(cid, True, True, "unknown check"))
            continue
        checks.append(_item(cid, *fn(card, snap)))
    ok = all(item["ok"] or item["skipped"] for item in checks)
    return CheckReport(
        ok=ok,
        checks=checks,
        undo_recommended=not ok,
        undo_txn_count=int(getattr(snap, "undo_txn_count", 0) or 0),
    )


def _item(cid: str, ok: bool, skipped: bool, detail: str = "") -> dict:
    if skipped:
        return {"id": cid, "ok": True, "detail": detail, "skipped": True}
    return {"id": cid, "ok": bool(ok), "detail": detail, "skipped": False}


def _as_xy(value: Any) -> Optional[list]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    try:
        return [float(value[0]), float(value[1])]
    except (TypeError, ValueError):
        return None


def _as_bbox(value: Any) -> Optional[list]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        return None
    try:
        return [float(value[0]), float(value[1]), float(value[2]), float(value[3])]
    except (TypeError, ValueError):
        return None


def _xy_close(a: list, b: list) -> bool:
    return abs(a[0] - b[0]) <= TOL_UM and abs(a[1] - b[1]) <= TOL_UM


def _bbox_close(a: list, b: list) -> bool:
    return all(abs(a[i] - b[i]) <= TOL_UM for i in range(4))


def _writes(snap: LayoutSnapshot) -> list:
    items = snap.this_turn_writes if isinstance(snap.this_turn_writes, list) else []
    return [w for w in items if isinstance(w, dict)]


def _kind(write: dict) -> str:
    return str(write.get("kind") or "")


def _instances(snap: LayoutSnapshot) -> list:
    return [w for w in _writes(snap) if _kind(w) in _INSTANCE_KINDS]


def _box_writes(snap: LayoutSnapshot) -> list:
    return [w for w in _writes(snap) if _kind(w) in _BOX_KINDS]


def _written_boxes(snap: LayoutSnapshot) -> list:
    out = []
    for write in _box_writes(snap):
        boxes = write.get("boxes_um")
        if isinstance(boxes, list) and boxes:
            out.extend(b for b in (_as_bbox(item) for item in boxes) if b is not None)
            continue
        bbox = _as_bbox(write.get("bbox_um"))
        if bbox is not None:
            out.append(bbox)
    return out


def _layer_key(layer: Any) -> Optional[str]:
    if layer is None:
        return None
    if isinstance(layer, (list, tuple)) and len(layer) >= 2:
        try:
            return "%s/%s" % (int(layer[0]), int(layer[1]))
        except (TypeError, ValueError):
            return None
    text = str(layer).strip().replace(",", "/").replace(" ", "")
    return text or None


def _write_array(inst: dict) -> Optional[dict]:
    arr = inst.get("array")
    return arr if isinstance(arr, dict) else None


def _dut_bbox(snap: LayoutSnapshot) -> Optional[list]:
    box = _as_bbox(snap.dut_bbox_um)
    if box is not None:
        return box
    for inst in _instances(snap):
        box = _as_bbox(inst.get("bbox_um"))
        if box is not None:
            return box
    return None


def _bboxes_intersect(a: list, b: list) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _aabb_gap(a: list, b: list) -> float:
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx < 0 and dy < 0:
        return min(dx, dy)
    if dx < 0:
        return dy
    if dy < 0:
        return dx
    return min(dx, dy)


def _aux_boxes(card: JobCard) -> Optional[list]:
    aux = card.aux_geom
    if aux is None:
        return None
    boxes = getattr(aux, "boxes_um", None)
    if not isinstance(boxes, list):
        return None
    parsed = [b for b in (_as_bbox(item) for item in boxes) if b is not None]
    return parsed


def _check_origin_matches(card: JobCard, snap: LayoutSnapshot) -> tuple:
    origin = _as_xy(card.origin_um)
    insts = _instances(snap)
    if origin is None or not insts:
        return True, True, "missing origin or no instance"
    written = None
    for inst in insts:
        written = _as_xy(inst.get("origin_um"))
        if written is not None:
            break
    if written is None:
        return True, True, "missing origin or no instance"
    if _xy_close(origin, written):
        return True, False, ""
    return False, False, "origin differs > %.2f um" % TOL_UM


def _check_pitch_matches(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if str(card.pitch_source or "") == "unknown":
        return True, True, "pitch_source=unknown"
    pitch = _as_xy(card.pitch_um)
    insts = [i for i in _instances(snap) if _write_array(i) is not None]
    if pitch is None or not insts:
        return True, True, "missing pitch or no array"
    arr = _write_array(insts[0])
    b_um = _as_xy(arr.get("b_um"))
    a_um = _as_xy(arr.get("a_um"))
    if b_um is None:
        return True, True, "missing pitch or no array"
    if not _xy_close(pitch, b_um):
        return False, False, "b_um differs > %.2f um" % TOL_UM
    card_arr = card.array
    card_a = _as_xy(getattr(card_arr, "a_um", None) if card_arr is not None else None)
    if card_a is not None and a_um is not None and not _xy_close(card_a, a_um):
        return False, False, "a_um differs > %.2f um" % TOL_UM
    return True, False, ""


def _check_bbox_in_slot(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if card.min_gap_um is None:
        return True, True, "no min_gap"
    dut = _dut_bbox(snap)
    existing = _as_bbox(snap.existing_bbox_um)
    if dut is None:
        return True, True, "no DUT bbox"
    if existing is None:
        return True, True, "no existing bbox"
    gap = _aabb_gap(dut, existing)
    if _bboxes_intersect(dut, existing) or gap < float(card.min_gap_um):
        return False, False, "gap < min_gap or intersects existing"
    return True, False, ""


def _check_no_save(card: JobCard, snap: LayoutSnapshot) -> tuple:
    allowed = "save_gds" not in list(card.forbidden or [])
    if snap.saved and not allowed:
        return False, False, "saved without allow"
    return True, False, ""


def _check_cell_count(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if snap.n_cells is None or snap.n_cells_before is None:
        return True, True, "missing before"
    if snap.n_cells > snap.n_cells_before:
        return False, False, "n_cells > n_cells_before"
    return True, False, ""


def _check_layer_count(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if snap.layers is None or snap.layers_before is None:
        return True, True, "missing before"
    extra = set(str(x) for x in snap.layers) - set(str(x) for x in snap.layers_before)
    if extra:
        return False, False, "new layers"
    return True, False, ""


def _check_child_name(card: JobCard, snap: LayoutSnapshot) -> tuple:
    insts = _instances(snap)
    if card.child is None or not insts:
        return True, True, "no instance write"
    written = insts[0].get("child")
    if written is None:
        return True, True, "no instance write"
    if str(written) != str(card.child):
        return False, False, "child != card.child"
    return True, False, ""


def _check_not_west_south_collision(card: JobCard, snap: LayoutSnapshot) -> tuple:
    policy = str(card.origin_policy or "")
    need_gap = policy in GAP_POLICIES or card.min_gap_um is not None
    if not need_gap:
        return True, True, "no gap required"
    dut = _dut_bbox(snap)
    existing = _as_bbox(snap.existing_bbox_um)
    if dut is None or existing is None:
        return True, True, "no gap required"
    if _bboxes_intersect(dut, existing):
        return False, False, "intersects existing bbox"
    return True, False, ""


def _check_aux_box_count(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if card.aux_geom is None:
        return True, True, "no aux"
    expected = _aux_boxes(card)
    if expected is None:
        return True, True, "no aux"
    written = _written_boxes(snap)
    if not written:
        return True, True, "no box write"
    if len(written) != len(expected):
        return False, False, "this-turn box count != len(boxes_um)"
    return True, False, ""


def _check_aux_layer(card: JobCard, snap: LayoutSnapshot) -> tuple:
    if card.aux_geom is None:
        return True, True, "no aux"
    want = _layer_key(getattr(card.aux_geom, "layer", None))
    layers = [_layer_key(w.get("layer")) for w in _box_writes(snap)]
    layers = [x for x in layers if x is not None]
    if want is None or not layers:
        return True, True, "no aux"
    if any(item != want for item in layers):
        return False, False, "layer != aux_geom.layer"
    return True, False, ""


def _check_aux_boxes_match(card: JobCard, snap: LayoutSnapshot) -> tuple:
    expected = _aux_boxes(card)
    if card.aux_geom is None or expected is None:
        return True, True, "not yet expanded"
    written = _written_boxes(snap)
    if not written:
        return True, True, "no box write"
    if len(written) != len(expected):
        return False, False, "written boxes differ > %.2f um" % TOL_UM
    exp = sorted(expected)
    got = sorted(written)
    for a, b in zip(exp, got):
        if not _bbox_close(a, b):
            return False, False, "written boxes differ > %.2f um" % TOL_UM
    return True, False, ""


def _check_identity_trans(card: JobCard, snap: LayoutSnapshot) -> tuple:
    insts = _instances(snap)
    if not insts:
        return True, True, "no instance"
    parsed = [inst.get("trans") for inst in insts if isinstance(inst.get("trans"), dict)]
    if not parsed:
        return True, True, "no trans"
    for trans in parsed:
        rot = trans.get("rotation_deg", trans.get("rot", 0)) or 0
        mag = trans.get("magnification", trans.get("mag", 1))
        if mag is None:
            mag = 1
        mirror = bool(trans.get("mirror") or False)
        try:
            rot_f = float(rot)
            mag_f = float(mag)
        except (TypeError, ValueError):
            return False, False, "rot!=0 or mirror or mag!=1"
        if abs(rot_f) > 0 or mirror or abs(mag_f - 1.0) > 0:
            return False, False, "rot!=0 or mirror or mag!=1"
    return True, False, ""


def _check_box_written(card: JobCard, snap: LayoutSnapshot) -> tuple:
    written = _written_boxes(snap)
    if not written:
        return False, False, "no box write"
    return True, False, ""


CHECK_FNS = {
    "origin_matches": _check_origin_matches,
    "pitch_matches": _check_pitch_matches,
    "bbox_in_slot": _check_bbox_in_slot,
    "no_save": _check_no_save,
    "cell_count": _check_cell_count,
    "layer_count": _check_layer_count,
    "child_name": _check_child_name,
    "not_west_south_collision": _check_not_west_south_collision,
    "aux_box_count": _check_aux_box_count,
    "aux_layer": _check_aux_layer,
    "aux_boxes_match": _check_aux_boxes_match,
    "identity_trans": _check_identity_trans,
    "box_written": _check_box_written,
}
