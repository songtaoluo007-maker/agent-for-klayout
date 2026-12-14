"""Lightweight post-turn KLayout canvas manual-edit diff observer (metadata-only, zero vertices).

Captures a tiny summary of a newly written region right after an agent turn, then compares it
before the next user turn to detect implicit human designer refinements (layer swaps, shifts,
extra vias/openings, or size tweaks) — enabling PRELUDE-style preference learning.
"""

from __future__ import annotations

from typing import Any, Callable, Optional


def _round_list(vals: Any, digits: int = 3) -> Optional[list[float]]:
    if not isinstance(vals, (list, tuple)) or len(vals) < 2:
        return None
    try:
        return [round(float(v), digits) for v in vals]
    except (TypeError, ValueError):
        return None


def capture_region_snapshot(
    klink_call: Callable[[str, Optional[dict], float], Any],
    *,
    cell: str,
    bbox_um: Optional[list[float]],
    dbu: float = 0.001,
) -> Optional[dict[str, Any]]:
    """Take a fast (<30ms), coordinate-dump-free summary snapshot of a local canvas region."""
    if not cell or not isinstance(bbox_um, list) or len(bbox_um) != 4:
        return None
    try:
        b = [float(v) for v in bbox_um]
    except (TypeError, ValueError):
        return None
    w, h = max(10.0, b[2] - b[0]), max(10.0, b[3] - b[1])
    pad_x, pad_y = max(30.0, w * 0.5), max(30.0, h * 0.5)
    search_um = [b[0] - pad_x, b[1] - pad_y, b[2] + pad_x, b[3] + pad_y]
    scale = float(dbu or 0.001)
    if scale <= 0:
        scale = 0.001
    search_dbu = [int(round(v / scale)) for v in search_um]

    by_layer: dict[str, int] = {}
    total_shapes = 0
    try:
        raw_s = klink_call("shape.query", {"cell": cell, "bbox_dbu": search_dbu, "limit": 240}, 3.0) or {}
        shapes = raw_s.get("shapes") or []
        total_shapes = int(raw_s.get("total") or len(shapes))
        for sh in shapes:
            if not isinstance(sh, dict):
                continue
            ly = sh.get("layer")
            if ly is not None:
                ld = ("%s/%s" % (ly, sh.get("datatype", 0))) if not isinstance(ly, str) else ly
                by_layer[ld] = by_layer.get(ld, 0) + 1
    except Exception:
        pass

    instances: dict[str, list[float]] = {}
    try:
        raw_i = klink_call("instance.query", {"parent": cell, "bbox_um": search_um, "limit": 80}, 3.0) or {}
        for inst in raw_i.get("instances") or []:
            if not isinstance(inst, dict):
                continue
            cname = str(inst.get("child") or inst.get("cell") or "").strip()
            pos = _round_list(inst.get("origin_um") or inst.get("position_um"))
            if cname and pos and len(pos) >= 2:
                instances[cname] = pos[:2]
    except Exception:
        pass

    return {
        "cell": cell,
        "bbox_um": [round(v, 3) for v in b],
        "search_um": [round(v, 3) for v in search_um],
        "dbu": scale,
        "total_shapes": total_shapes,
        "by_layer": by_layer,
        "instances": instances,
    }


def compute_canvas_delta(
    before: Optional[dict[str, Any]],
    after: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Compare two region snapshots and summarize human edits made between turns."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    if before.get("cell") != after.get("cell"):
        return None

    b_layers = before.get("by_layer") or {}
    a_layers = after.get("by_layer") or {}
    all_layers = sorted(set(b_layers.keys()) | set(a_layers.keys()))

    removed_layers: list[tuple[str, int]] = []
    added_layers: list[tuple[str, int]] = []
    for ly in all_layers:
        diff = int(a_layers.get(ly, 0)) - int(b_layers.get(ly, 0))
        if diff < 0:
            removed_layers.append((ly, -diff))
        elif diff > 0:
            added_layers.append((ly, diff))

    # Detect exact or near-exact layer swaps (e.g., designer moved 4 shapes from 74/0 -> 2/0)
    layer_swaps: list[dict[str, Any]] = []
    for r_ly, r_cnt in removed_layers:
        for a_ly, a_cnt in added_layers:
            if r_cnt == a_cnt and r_cnt > 0:
                layer_swaps.append({"from_layer": r_ly, "to_layer": a_ly, "count": r_cnt})

    # Detect manual instance displacements
    b_insts = before.get("instances") or {}
    a_insts = after.get("instances") or {}
    moved_instances: list[dict[str, Any]] = []
    for cname, b_pos in b_insts.items():
        if cname in a_insts and isinstance(b_pos, list) and isinstance(a_insts[cname], list):
            dx = round(float(a_insts[cname][0]) - float(b_pos[0]), 3)
            dy = round(float(a_insts[cname][1]) - float(b_pos[1]), 3)
            if abs(dx) >= 1.0 or abs(dy) >= 1.0:
                moved_instances.append({"cell": cname, "dx_um": dx, "dy_um": dy})

    deleted_instances = sorted(set(b_insts.keys()) - set(a_insts.keys()))
    added_instances = sorted(set(a_insts.keys()) - set(b_insts.keys()))

    if not (layer_swaps or removed_layers or added_layers or moved_instances or deleted_instances or added_instances):
        return None

    notes: list[str] = []
    for sw in layer_swaps[:4]:
        notes.append("手动将 %d 个图形从层 %s 改到了层 %s" % (sw["count"], sw["from_layer"], sw["to_layer"]))
    if not layer_swaps:
        for ly, cnt in added_layers[:3]:
            notes.append("在层 %s 手动补充了 %d 个图形" % (ly, cnt))
        for ly, cnt in removed_layers[:3]:
            notes.append("在层 %s 手动删除了 %d 个图形" % (ly, cnt))
    for mv in moved_instances[:3]:
        notes.append("手动平移子单元 %s (dx=%+.1f, dy=%+.1f µm)" % (mv["cell"], mv["dx_um"], mv["dy_um"]))
    if deleted_instances:
        notes.append("手动移除了子单元实例：%s" % ", ".join(deleted_instances[:3]))
    if added_instances:
        notes.append("手动新增了子单元实例：%s" % ", ".join(added_instances[:3]))

    return {
        "cell": str(before.get("cell") or ""),
        "layer_swaps": layer_swaps,
        "added_layers": [{"layer": ly, "count": cnt} for ly, cnt in added_layers],
        "removed_layers": [{"layer": ly, "count": cnt} for ly, cnt in removed_layers],
        "moved_instances": moved_instances,
        "deleted_instances": deleted_instances,
        "added_instances": added_instances,
        "summary": "；".join(notes),
    }
