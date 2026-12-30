"""Bounded-Menu Closed-Loop DRC Violation Repair Engine (DRC-Aid + EvoDRC architecture).

Core principles:
1. Never let the LLM invent arbitrary coordinates to patch DRC violations.
2. `drc_repair_plan` deterministically maps a parsed `.lyrdb` violation cluster (edge-pair
   normal vector + deficit + local shape context) into a bounded menu of 2-4 physically valid
   grid-snapped geometric edits while respecting frozen cells/layers.
3. `drc_apply_fix` executes the chosen edit (single or batch-approved), immediately re-runs
   DRC verification, and automatically calls `edit.undo` + blacklists the branch in
   `ctx.drc_repair_history` if violations do not strictly decrease (zero regression).
"""

from __future__ import annotations

import copy
import math
from typing import Any, Optional

from ..events import RISK_MUTATE, RISK_READ
from .registry import (
    ToolContext,
    ToolDef,
    ToolRegistry,
    ToolResult,
    parse_layer_spec,
    resolve_layer_spec,
    snap_bbox,
    snap_um,
)


def _ceil_grid(val: float, dbu: float) -> float:
    """Snap strictly UP to manufacturing grid (+1 dbu safety margin) so rounding never leaves a violation."""
    step = float(dbu) if dbu and float(dbu) > 0 else 0.001
    steps = math.ceil((float(val) / step) - 1e-9)
    return round(max(1, steps + 1) * step, 6)


def _dominant_axis(normal: Optional[list[float]]) -> tuple[float, float]:
    """Snap near-orthogonal normal vector cleanly to Manhattan axis when appropriate."""
    if not isinstance(normal, (list, tuple)) or len(normal) < 2:
        return (1.0, 0.0)
    nx, ny = float(normal[0]), float(normal[1])
    if abs(nx) >= abs(ny):
        return (1.0 if nx >= 0 else -1.0, 0.0)
    return (0.0, 1.0 if ny >= 0 else -1.0)


def _shape_bbox_um(sh: dict[str, Any], dbu: float) -> Optional[list[float]]:
    bb = sh.get("bbox_um")
    if isinstance(bb, (list, tuple)) and len(bb) == 4:
        return [float(v) for v in bb]
    bb_d = sh.get("bbox_dbu")
    if isinstance(bb_d, (list, tuple)) and len(bb_d) == 4:
        return [round(float(v) * float(dbu or 0.001), 6) for v in bb_d]
    return None


def _boxes_overlap(a: list[float], b: list[float], pad: float = 0.0) -> bool:
    return (
        a[0] - pad < b[2]
        and b[0] - pad < a[2]
        and a[1] - pad < b[3]
        and b[1] - pad < a[3]
    )


def _bbox_distance(a: list[float], b: list[float]) -> float:
    """Exact minimum Euclidean distance between two axis-aligned boxes (0.0 if touching/overlapping)."""
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    return math.hypot(dx, dy)


def _bbox_overlap_area(a: list[float], b: list[float]) -> float:
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def _bbox_area(b: list[float]) -> float:
    return max(0.0, (b[2] - b[0]) * (b[3] - b[1]))


def _bbox_contains(outer: list[float], inner: list[float], tol: float = 1e-6) -> bool:
    return (
        outer[0] <= inner[0] + tol
        and outer[1] <= inner[1] + tol
        and outer[2] >= inner[2] - tol
        and outer[3] >= inner[3] - tol
    )


def _point_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _segments_intersect(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> bool:
    def _orient(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def _on_seg(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
        return (
            min(p[0], r[0]) - 1e-9 <= q[0] <= max(p[0], r[0]) + 1e-9
            and min(p[1], r[1]) - 1e-9 <= q[1] <= max(p[1], r[1]) + 1e-9
        )

    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if (o1 > 1e-12 and o2 < -1e-12 or o1 < -1e-12 and o2 > 1e-12) and (
        o3 > 1e-12 and o4 < -1e-12 or o3 < -1e-12 and o4 > 1e-12
    ):
        return True
    if abs(o1) <= 1e-12 and _on_seg(a1, b1, a2):
        return True
    if abs(o2) <= 1e-12 and _on_seg(a1, b2, a2):
        return True
    if abs(o3) <= 1e-12 and _on_seg(b1, a1, b2):
        return True
    if abs(o4) <= 1e-12 and _on_seg(b1, a2, b2):
        return True
    return False


def _seg_to_seg_dist(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> float:
    if _segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        _point_to_seg_dist(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1]),
        _point_to_seg_dist(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1]),
        _point_to_seg_dist(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1]),
        _point_to_seg_dist(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1]),
    )


def _point_in_ring(px: float, py: float, ring: list[tuple[float, float]], *, tol: float = 1e-9) -> bool:
    """Ray-casting point-in-polygon (True if inside or within `tol` of boundary)."""
    n = len(ring)
    if n < 3:
        return False
    inside = False
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if _point_to_seg_dist(px, py, x1, y1, x2, y2) <= tol:
            return True
        if (y1 > py) != (y2 > py):
            x_int = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_int:
                inside = not inside
    return inside


def _point_in_polygon_with_holes(
    px: float,
    py: float,
    hull: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]],
    *,
    tol: float = 1e-9,
) -> bool:
    if not _point_in_ring(px, py, hull, tol=tol):
        return False
    for h in holes:
        if len(h) >= 3 and _point_in_ring(px, py, h, tol=-1e-9):
            # Strictly inside hole (more than `tol` away from hole boundary) -> NOT in solid metal!
            min_h = min(
                _point_to_seg_dist(px, py, h[i][0], h[i][1], h[(i + 1) % len(h)][0], h[(i + 1) % len(h)][1])
                for i in range(len(h))
            )
            if min_h > tol:
                return False
    return True


def _extract_polygon_rings_um(sh: dict[str, Any], dbu: float) -> tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]:
    scale = float(dbu or 0.001)
    pts_um = sh.get("points_um")
    pts_dbu = sh.get("points_dbu")
    hull: list[tuple[float, float]] = []
    if isinstance(pts_um, (list, tuple)) and len(pts_um) >= 3:
        hull = [(float(p[0]), float(p[1])) for p in pts_um if isinstance(p, (list, tuple)) and len(p) >= 2]
    elif isinstance(pts_dbu, (list, tuple)) and len(pts_dbu) >= 3:
        hull = [(float(p[0]) * scale, float(p[1]) * scale) for p in pts_dbu if isinstance(p, (list, tuple)) and len(p) >= 2]
    holes: list[list[tuple[float, float]]] = []
    raw_holes = sh.get("holes_um") if isinstance(sh.get("holes_um"), list) else sh.get("holes_dbu")
    h_scale = 1.0 if isinstance(sh.get("holes_um"), list) else scale
    if isinstance(raw_holes, list):
        for h in raw_holes:
            if isinstance(h, (list, tuple)) and len(h) >= 3:
                ring = [(float(p[0]) * h_scale, float(p[1]) * h_scale) for p in h if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(ring) >= 3:
                    holes.append(ring)
    return hull, holes


def _extract_path_um(sh: dict[str, Any], dbu: float) -> tuple[list[tuple[float, float]], float]:
    scale = float(dbu or 0.001)
    pts_um = sh.get("points_um")
    pts_dbu = sh.get("points_dbu")
    pts: list[tuple[float, float]] = []
    if isinstance(pts_um, (list, tuple)) and len(pts_um) >= 2:
        pts = [(float(p[0]), float(p[1])) for p in pts_um if isinstance(p, (list, tuple)) and len(p) >= 2]
    elif isinstance(pts_dbu, (list, tuple)) and len(pts_dbu) >= 2:
        pts = [(float(p[0]) * scale, float(p[1]) * scale) for p in pts_dbu if isinstance(p, (list, tuple)) and len(p) >= 2]
    if sh.get("width_um") is not None:
        w = float(sh["width_um"])
    elif sh.get("width_dbu") is not None:
        w = float(sh["width_dbu"]) * scale
    else:
        w = 0.0
    return pts, max(0.0, w)


def _shape_dist_to_point(sh: dict[str, Any], px: float, py: float, dbu: float, tol: float) -> float:
    """Exact minimum Euclidean distance from a KLink shape (`box`/`polygon`/`path`) to a point."""
    kind = str(sh.get("type") or sh.get("kind") or "box").strip().lower()
    if kind == "polygon":
        hull, holes = _extract_polygon_rings_um(sh, dbu)
        if len(hull) >= 3:
            if _point_in_polygon_with_holes(px, py, hull, holes, tol=tol):
                return 0.0
            best = min(
                _point_to_seg_dist(px, py, hull[i][0], hull[i][1], hull[(i + 1) % len(hull)][0], hull[(i + 1) % len(hull)][1])
                for i in range(len(hull))
            )
            for h in holes:
                best = min(
                    best,
                    min(
                        _point_to_seg_dist(px, py, h[i][0], h[i][1], h[(i + 1) % len(h)][0], h[(i + 1) % len(h)][1])
                        for i in range(len(h))
                    ),
                )
            return best
    elif kind == "path":
        pts, w = _extract_path_um(sh, dbu)
        if len(pts) >= 2:
            best = min(
                _point_to_seg_dist(px, py, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                for i in range(len(pts) - 1)
            )
            return max(0.0, best - w * 0.5)
    sbb = _shape_bbox_um(sh, dbu)
    if not sbb:
        return float("inf")
    return _bbox_distance(sbb, [px, py, px, py])


def _shape_touches_box_exact(sh: dict[str, Any], box: list[float], dbu: float, tol: float) -> bool:
    """Exact 2D test: does `sh` (`box`/`polygon` with holes/`path`) intersect or come within `tol` of `box`?

    Eliminates AABB false positives from concave L/U-shapes, polygon holes, and bent paths!
    """
    sbb = _shape_bbox_um(sh, dbu)
    if not sbb or _bbox_distance(sbb, box) > tol:
        return False
    kind = str(sh.get("type") or sh.get("kind") or "box").strip().lower()
    if kind == "polygon":
        hull, holes = _extract_polygon_rings_um(sh, dbu)
        if len(hull) >= 3:
            bx1, by1, bx2, by2 = box
            # 1) Any box corner or center inside solid polygon (outside holes)?
            for tx, ty in (
                ((bx1 + bx2) * 0.5, (by1 + by2) * 0.5),
                (bx1, by1),
                (bx2, by1),
                (bx2, by2),
                (bx1, by2),
            ):
                if _point_in_polygon_with_holes(tx, ty, hull, holes, tol=tol):
                    return True
            # 2) Any polygon vertex inside `box` (expanded by `tol`)?
            for vx, vy in hull:
                if bx1 - tol <= vx <= bx2 + tol and by1 - tol <= vy <= by2 + tol:
                    return True
            # 3) Any polygon boundary edge (hull or hole) within `tol` of any box edge?
            box_edges = [
                ((bx1, by1), (bx2, by1)),
                ((bx2, by1), (bx2, by2)),
                ((bx2, by2), (bx1, by2)),
                ((bx1, by2), (bx1, by1)),
            ]
            all_rings = [hull] + holes
            for ring in all_rings:
                rn = len(ring)
                for i in range(rn):
                    e1, e2 = ring[i], ring[(i + 1) % rn]
                    for b1, b2 in box_edges:
                        if _seg_to_seg_dist(e1, e2, b1, b2) <= tol:
                            return True
            return False
    elif kind == "path":
        pts, w = _extract_path_um(sh, dbu)
        if len(pts) >= 2:
            half_w = w * 0.5 + tol
            bx1, by1, bx2, by2 = box
            box_edges = [
                ((bx1, by1), (bx2, by1)),
                ((bx2, by1), (bx2, by2)),
                ((bx2, by2), (bx1, by2)),
                ((bx1, by2), (bx1, by1)),
            ]
            for i in range(len(pts) - 1):
                p1, p2 = pts[i], pts[i + 1]
                if (
                    _bbox_distance([p1[0], p1[1], p1[0], p1[1]], box) <= half_w
                    or _bbox_distance([p2[0], p2[1], p2[0], p2[1]], box) <= half_w
                ):
                    return True
                for b1, b2 in box_edges:
                    if _seg_to_seg_dist(p1, p2, b1, b2) <= half_w:
                        return True
            return False
    # Plain box: already passed `_bbox_distance(sbb, box) <= tol`
    return True


def _extract_drc_code_layers(code: str) -> set[str]:
    """Extract explicit `input(L, D)` layer specs from DRC code when category/description omitted layer names."""
    import re

    out: set[str] = set()
    if not code:
        return out
    for m in re.finditer(r"\binput\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", str(code)):
        out.add("%d/%d" % (int(m.group(1)), int(m.group(2))))
    return out


def _cluster_violation_edges(cluster: dict[str, Any]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Collect exact edge-pair segments from `cluster['sample_items']` if available."""
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for it in cluster.get("sample_items") or []:
        if not isinstance(it, dict):
            continue
        geom = it.get("geometry")
        if not isinstance(geom, dict):
            continue
        if isinstance(geom.get("edges"), list):
            for e in geom["edges"]:
                if isinstance(e, (list, tuple)) and len(e) == 4:
                    edges.append(((float(e[0]), float(e[1])), (float(e[2]), float(e[3]))))
        else:
            for ekey in ("edge1_um", "edge2_um"):
                ep = geom.get(ekey)
                if isinstance(ep, (list, tuple)) and len(ep) == 2:
                    p1, p2 = ep[0], ep[1]
                    if isinstance(p1, (list, tuple)) and len(p1) >= 2 and isinstance(p2, (list, tuple)) and len(p2) >= 2:
                        edges.append(((float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))))
    return edges


def _shape_participates_in_violation(
    sh: dict[str, Any],
    cluster: dict[str, Any],
    vbb: list[float],
    dbu: float,
    *,
    allowed_layers: Optional[set[str]] = None,
) -> bool:
    """Strict 2D geometric test: does flat shape `sh` genuinely participate in `cluster`'s violation?

    - Rejects text labels and mismatched layers.
    - Uses tight manufacturing tolerance (`2 * dbu`, NOT 50 nm!) so nearby non-violating flat shapes don't match.
    - Uses exact polygon/hole/path geometry so concave L/U-shapes and bent paths never match empty pockets.
    - When exact `edge-pair` edges are present, requires touching the edge interior (not merely kissing a single corner!).
    """
    if not isinstance(sh, dict):
        return False
    kind_s = str(sh.get("type") or sh.get("kind") or "").strip().lower()
    if kind_s == "text":
        return False
    sh_ly = str(sh.get("layer") or "").strip()
    if allowed_layers and sh_ly and sh_ly not in allowed_layers:
        return False

    tol = max(float(dbu or 0.001) * 2.0, 1e-4)
    if not _shape_touches_box_exact(sh, vbb, dbu, tol):
        return False

    # If exact edge-pair segments exist (e.g. min_space / separation), verify the shape actually
    # touches the interior of at least one violation edge (rejecting corner-only kisses or parallel bystanders!).
    v_edges = _cluster_violation_edges(cluster)
    if v_edges:
        for (x1, y1), (x2, y2) in v_edges:
            seg_len = math.hypot(x2 - x1, y2 - y1)
            if seg_len <= tol * 2.0:
                if _shape_dist_to_point(sh, (x1 + x2) * 0.5, (y1 + y2) * 0.5, dbu, tol) <= tol:
                    return True
            else:
                # Sample interior points (25%, 50%, 75%) along the violation edge so corner-only kisses fail!
                for frac in (0.5, 0.25, 0.75):
                    mx = x1 + (x2 - x1) * frac
                    my = y1 + (y2 - y1) * frac
                    if _shape_dist_to_point(sh, mx, my, dbu, tol) <= tol:
                        return True
        return False

    return True


def _find_cluster(args: dict[str, Any], ctx: ToolContext) -> Optional[dict[str, Any]]:
    explicit = args.get("cluster")
    if isinstance(explicit, dict) and explicit.get("bbox_um"):
        return explicit
    report = ctx.last_drc_report
    if not isinstance(report, dict):
        return None
    clusters = report.get("clusters") or []
    if not clusters:
        return None
    cid = str(args.get("cluster_id") or "").strip()
    if cid:
        for c in clusters:
            if str(c.get("cluster_id") or "").upper() == cid.upper():
                return c
        return None
    return clusters[0]


def generate_bounded_repair_menu(
    cluster: dict[str, Any],
    *,
    local_shapes: list[dict[str, Any]],
    dbu: float = 0.001,
    required_um: Optional[float] = None,
    required_um2: Optional[float] = None,
    frozen_layers: Optional[list[str]] = None,
    tried_signatures: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Deterministic DRC-Aid rule engine: map a violation cluster into 2-4 bounded discrete actions."""
    frozen_set = set(str(x) for x in (frozen_layers or []))
    tried = set(tried_signatures or [])
    cid = str(cluster.get("cluster_id") or "C01")
    kind = str(cluster.get("primary_kind") or "unknown").lower()
    bb = [float(v) for v in (cluster.get("bbox_um") or [0.0, 0.0, 0.0, 0.0])]
    layers = [str(x) for x in (cluster.get("layers") or [])]
    primary_layer = layers[0] if layers else ""
    if not primary_layer and local_shapes:
        for sh in local_shapes:
            ly = sh.get("layer")
            if ly is not None:
                primary_layer = ("%s/%s" % (ly, sh.get("datatype", 0))) if not isinstance(ly, str) else ly
                break
    primary_layer = primary_layer or "1/0"

    req = required_um if required_um is not None else cluster.get("required_um")
    actual = cluster.get("worst_actual_um")
    raw_deficit = cluster.get("max_deficit_um")
    if raw_deficit is None and req is not None and actual is not None:
        raw_deficit = max(0.0, float(req) - float(actual))
    delta_um = _ceil_grid(float(raw_deficit if raw_deficit is not None and float(raw_deficit) > 0 else max(dbu * 5, 0.1)), dbu)
    ax, ay = _dominant_axis(cluster.get("normal_vec"))

    # Filter editable local shapes touching the violation bbox
    editable_shapes: list[dict[str, Any]] = []
    for sh in local_shapes:
        if not isinstance(sh, dict):
            continue
        ly = sh.get("layer")
        ld = ("%s/%s" % (ly, sh.get("datatype", 0))) if (ly is not None and not isinstance(ly, str)) else str(ly or "")
        if ld in frozen_set:
            continue
        sbb = _shape_bbox_um(sh, dbu)
        if sbb and _shape_touches_box_exact(sh, bb, dbu, max(delta_um, 0.5)):
            editable_shapes.append(
                {
                    "ld": ld or primary_layer,
                    "bbox_um": sbb,
                    "shape_type": str(sh.get("type") or sh.get("kind") or "box").lower(),
                    "id": sh.get("id") or sh.get("shape_id"),
                }
            )

    actions: list[dict[str, Any]] = []

    def _add_action(
        action_id: str,
        label: str,
        op_type: str,
        edit_spec: dict[str, Any],
        risk_level: str = "low",
        rationale: str = "",
    ) -> None:
        sig = "%s:%s:%s" % (cid, action_id, round(delta_um, 4))
        actions.append(
            {
                "action_id": action_id,
                "cluster_id": cid,
                "label": label,
                "op_type": op_type,
                "signature": sig,
                "already_tried": sig in tried,
                "delta_um": delta_um,
                "risk_level": risk_level,
                "rationale": rationale,
                "edit_spec": edit_spec,
            }
        )

    if kind in ("min_space", "separation"):
        # Partition local shapes into nearest neighbor on `+normal` side vs `-normal` side
        cx, cy = (bb[0] + bb[2]) * 0.5, (bb[1] + bb[3]) * 0.5
        pos_box = [bb[0], bb[1], bb[2] + max(delta_um * 3, 1.0) * max(0.0, ax), bb[3] + max(delta_um * 3, 1.0) * max(0.0, ay)]
        neg_box = [bb[0] + min(0.0, ax) * max(delta_um * 3, 1.0), bb[1] + min(0.0, ay) * max(delta_um * 3, 1.0), bb[2], bb[3]]
        pos_cands: list[tuple[float, float, list[float]]] = []
        neg_cands: list[tuple[float, float, list[float]]] = []
        for es in editable_shapes:
            sbb = es["bbox_um"]
            scx = (sbb[0] + sbb[2]) * 0.5
            scy = (sbb[1] + sbb[3]) * 0.5
            proj = (scx - cx) * ax + (scy - cy) * ay
            dist_to_v = _bbox_distance(sbb, bb)
            area_s = _bbox_area(sbb)
            if proj >= 0:
                pos_cands.append((dist_to_v, area_s, sbb))
            else:
                neg_cands.append((dist_to_v, area_s, sbb))
        if pos_cands:
            pos_cands.sort(key=lambda t: (round(t[0], 5), t[1]))
            pos_box = pos_cands[0][2]
        if neg_cands:
            neg_cands.sort(key=lambda t: (round(t[0], 5), t[1]))
            neg_box = neg_cands[0][2]

        if primary_layer not in frozen_set:
            _add_action(
                "SHIFT_POS",
                "沿正向 (%.0f, %.0f) 平移右侧/上方图形 +%.4f µm" % (ax, ay, delta_um),
                "transform_move",
                {
                    "layer": primary_layer,
                    "bbox_um": snap_bbox(pos_box, dbu),
                    "dx_um": snap_um(ax * delta_um, dbu),
                    "dy_um": snap_um(ay * delta_um, dbu),
                },
                risk_level="low",
                rationale="沿 edge-pair 法向最小扰动拉开间距至满足规则（含 +1 dbu 网格余量）",
            )
            _add_action(
                "SHIFT_NEG",
                "沿反向 (%.0f, %.0f) 平移左侧/下方图形 +%.4f µm" % (-ax, -ay, delta_um),
                "transform_move",
                {
                    "layer": primary_layer,
                    "bbox_um": snap_bbox(neg_box, dbu),
                    "dx_um": snap_um(-ax * delta_um, dbu),
                    "dy_um": snap_um(-ay * delta_um, dbu),
                },
                risk_level="low",
                rationale="当正向紧邻冻结结构时，改为反向拉开另一侧图形",
            )
            half = _ceil_grid(delta_um * 0.5, dbu)
            _add_action(
                "SHIFT_SPLIT",
                "双向对称各退 %.4f µm（总拉开 %.4f µm）" % (half, round(half * 2, 6)),
                "transform_move_pair",
                {
                    "layer": primary_layer,
                    "moves": [
                        {"bbox_um": snap_bbox(pos_box, dbu), "dx_um": snap_um(ax * half, dbu), "dy_um": snap_um(ay * half, dbu)},
                        {"bbox_um": snap_bbox(neg_box, dbu), "dx_um": snap_um(-ax * half, dbu), "dy_um": snap_um(-ay * half, dbu)},
                    ],
                },
                risk_level="medium",
                rationale="两侧空间均偏紧时对称分摊位移，保持整体中心对称",
            )

    elif kind == "min_width":
        half = _ceil_grid(delta_um * 0.5, dbu)
        if primary_layer not in frozen_set:
            # Find the closest single box on primary_layer matching the narrow segment for clean in-place replace
            narrow_boxes = [es for es in editable_shapes if es["ld"] == primary_layer and es["shape_type"] == "box"]
            orig_box: Optional[list[float]] = None
            if narrow_boxes:
                narrow_boxes.sort(key=lambda es: (-_bbox_overlap_area(es["bbox_um"], bb), _bbox_distance(es["bbox_um"], bb)))
                cand_bb = narrow_boxes[0]["bbox_um"]
                if _bbox_overlap_area(cand_bb, bb) > 0:
                    orig_box = cand_bb

            sym_bb = snap_bbox(
                [bb[0] - abs(ax) * half, bb[1] - abs(ay) * half, bb[2] + abs(ax) * half, bb[3] + abs(ay) * half],
                dbu,
            )
            pos_bb = snap_bbox(
                [bb[0], bb[1], bb[2] + abs(ax) * delta_um, bb[3] + abs(ay) * delta_um],
                dbu,
            )
            neg_bb = snap_bbox(
                [bb[0] - abs(ax) * delta_um, bb[1] - abs(ay) * delta_um, bb[2], bb[3]],
                dbu,
            )

            def _widen_spec(pbb: list[float]) -> dict[str, Any]:
                sp: dict[str, Any] = {"layer": primary_layer, "bbox_um": pbb, "merge": True}
                if orig_box is not None and _bbox_contains(pbb, orig_box):
                    sp["replace_orig_bbox_um"] = snap_bbox(orig_box, dbu)
                return sp

            _add_action(
                "WIDEN_SYM",
                "在层 %s 双向对称加宽局部窄段（单边 +%.4f µm）" % (primary_layer, half),
                "patch_box",
                _widen_spec(sym_bb),
                risk_level="low",
                rationale="不改变导线中心线，对称补齐线宽至最小规则以上（原矩形原地干净替换）",
            )
            _add_action(
                "WIDEN_POS",
                "在层 %s 仅向正向单边加宽 +%.4f µm" % (primary_layer, delta_um),
                "patch_box",
                _widen_spec(pos_bb),
                risk_level="low",
                rationale="当负侧紧贴相邻线网时仅向正向扩宽",
            )
            _add_action(
                "WIDEN_NEG",
                "在层 %s 仅向负向单边加宽 +%.4f µm" % (primary_layer, delta_um),
                "patch_box",
                _widen_spec(neg_bb),
                risk_level="low",
                rationale="当正侧紧贴相邻线网时仅向负向扩宽",
            )

    elif kind == "enclosure":
        outer_layer = layers[0] if layers else primary_layer
        margin = _ceil_grid(float(req) if req else delta_um, dbu)
        if outer_layer not in frozen_set:
            # Find the actual enclosing outer metal shape overlapping the violation most closely
            outer_cands = [es for es in editable_shapes if es["ld"] == outer_layer]
            base_bb = list(bb)
            orig_outer_box: Optional[list[float]] = None
            if outer_cands:
                outer_cands.sort(key=lambda es: (-_bbox_overlap_area(es["bbox_um"], bb), _bbox_distance(es["bbox_um"], bb)))
                base_bb = list(outer_cands[0]["bbox_um"])
                if outer_cands[0]["shape_type"] == "box":
                    orig_outer_box = list(base_bb)
            ext_all = snap_bbox([base_bb[0] - margin, base_bb[1] - margin, base_bb[2] + margin, base_bb[3] + margin], dbu)
            ext_dir = snap_bbox(
                [
                    min(base_bb[0], bb[0]) - (delta_um if ax > 0 else 0.0),
                    min(base_bb[1], bb[1]) - (delta_um if ay > 0 else 0.0),
                    max(base_bb[2], bb[2]) + (delta_um if ax < 0 else 0.0),
                    max(base_bb[3], bb[3]) + (delta_um if ay < 0 else 0.0),
                ],
                dbu,
            )

            def _enc_spec(pbb: list[float]) -> dict[str, Any]:
                sp: dict[str, Any] = {"layer": outer_layer, "bbox_um": pbb, "merge": True}
                if orig_outer_box is not None and _bbox_contains(pbb, orig_outer_box):
                    sp["replace_orig_bbox_um"] = snap_bbox(orig_outer_box, dbu)
                return sp

            _add_action(
                "EXTEND_ENC_DIR",
                "仅沿欠包边外侧在层 %s 齐平外扩金属包边 +%.4f µm" % (outer_layer, delta_um),
                "patch_box",
                _enc_spec(ext_dir),
                risk_level="low",
                rationale="沿 outer→inner 反方向与原金属焊盘齐平外扩补齐包边（原矩形原地干净替换，零散碎叠框）",
            )
            _add_action(
                "EXTEND_ENC_ALL",
                "在层 %s 围绕过孔/开窗四向补齐完整包边（裕量 %.4f µm）" % (outer_layer, margin),
                "patch_box",
                _enc_spec(ext_all),
                risk_level="medium",
                rationale="若四边均存在欠包风险，一次性补齐对称方形焊盘包边",
            )

    elif kind == "min_area":
        req_a = float(required_um2 or cluster.get("required_um2") or 0.0)
        cur_w = max(dbu, bb[2] - bb[0])
        cur_h = max(dbu, bb[3] - bb[1])
        cur_a = cur_w * cur_h
        if primary_layer not in frozen_set:
            if req_a > cur_a > 0:
                scale = math.sqrt(req_a / cur_a)
                pad_x = _ceil_grid(max(dbu, (cur_w * (scale - 1.0)) * 0.5), dbu)
                pad_y = _ceil_grid(max(dbu, (cur_h * (scale - 1.0)) * 0.5), dbu)
            else:
                pad_x = pad_y = _ceil_grid(0.2, dbu)
            exp_bb = snap_bbox([bb[0] - pad_x, bb[1] - pad_y, bb[2] + pad_x, bb[3] + pad_y], dbu)
            _add_action(
                "EXPAND_MIN_AREA",
                "在层 %s 等比微扩该图形至满足最小面积要求" % primary_layer,
                "patch_box",
                {"layer": primary_layer, "bbox_um": exp_bb, "merge": True},
                risk_level="low",
                rationale="保留有效图形并补齐最小制造面积",
            )
            _add_action(
                "REMOVE_SLIVER",
                "删除层 %s 该处极小孤立碎屑图形（谨慎）" % primary_layer,
                "delete_box",
                {"layer": primary_layer, "bbox_um": snap_bbox(bb, dbu)},
                risk_level="high",
                rationale="仅当确认该极小图形属于布尔运算残留碎屑、非功能电路时使用",
            )

    else:
        # Generic safe diagnostic action when rule kind is custom/complex
        if primary_layer not in frozen_set:
            _add_action(
                "SHIFT_POS",
                "沿法向 (%.0f, %.0f) 微调目标图形 +%.4f µm" % (ax, ay, delta_um),
                "transform_move",
                {
                    "layer": primary_layer,
                    "bbox_um": snap_bbox(bb, dbu),
                    "dx_um": snap_um(ax * delta_um, dbu),
                    "dy_um": snap_um(ay * delta_um, dbu),
                },
                risk_level="medium",
                rationale="通用法向微调候选；建议结合局部截图确认设计意图后执行",
            )

    # Sort untried low-risk actions first
    risk_order = {"low": 0, "medium": 1, "high": 2}
    actions.sort(key=lambda a: (1 if a["already_tried"] else 0, risk_order.get(a["risk_level"], 1)))
    return actions


def _query_local_shapes(cluster: dict[str, Any], cell: str, ctx: ToolContext) -> list[dict[str, Any]]:
    win = cluster.get("context_window_um") or cluster.get("bbox_um")
    if not cell or not isinstance(win, list) or len(win) != 4:
        return []
    out: list[dict[str, Any]] = []
    try:
        dbu = ctx.dbu or 0.001
        idx_to_ld: dict[int, str] = {}
        try:
            ll = ctx.call_klink("layer.list", {}) or {}
            for it in (ll.get("layers") if isinstance(ll, dict) else []) or []:
                if isinstance(it, dict) and it.get("layer_index") is not None and it.get("layer") is not None:
                    idx_to_ld[int(it["layer_index"])] = "%d/%d" % (int(it["layer"]), int(it.get("datatype", 0)))
        except Exception:
            idx_to_ld = {}
        q_params: dict[str, Any] = {
            "cell": cell,
            "bbox_dbu": [int(round(float(v) / dbu)) for v in win],
            "limit": 250,
        }
        q_layers = list(cluster.get("layers") or [])
        if not q_layers and ctx.last_drc_code:
            q_layers = sorted(_extract_drc_code_layers(ctx.last_drc_code))
        if q_layers:
            q_params["layers"] = q_layers
        raw_q = ctx.call_klink("shape.query", q_params) or {}
        if isinstance(raw_q, dict) and isinstance(raw_q.get("shapes"), list):
            for sh in raw_q["shapes"]:
                if not isinstance(sh, dict):
                    continue
                sh_copy = dict(sh)
                if "layer" not in sh_copy and sh_copy.get("layer_index") is not None:
                    mapped = idx_to_ld.get(int(sh_copy["layer_index"]))
                    if mapped:
                        sh_copy["layer"] = mapped
                out.append(sh_copy)
    except Exception:
        return []
    return out


def _handle_drc_repair_plan(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    from .verify import _handle_drc_run

    ctx.refresh_layout_meta()
    cluster = _find_cluster(args, ctx)
    auto_refreshed = False
    if cluster is None and ctx.last_drc_report is None and ctx.last_drc_code:
        # Cross-turn or same-turn post-edit cache was invalidated; auto-refresh DRC with last known script!
        ref_res = _handle_drc_run({"code": ctx.last_drc_code, "highlight_violations": False, "emit_ui_card": False}, ctx)
        auto_refreshed = True
        if ref_res.ok:
            cluster = _find_cluster(args, ctx)
    if cluster is None:
        if auto_refreshed and isinstance(ctx.last_drc_report, dict) and int(ctx.last_drc_report.get("total_violations") or 0) == 0:
            return ToolResult.failure("最新 DRC 复查结果为 0 违例，当前已无待修复的违例簇。")
        return ToolResult.failure("当前会话没有缓存的 DRC 违例簇，请先运行 drc_run 或显式传入 cluster。")

    cell = str(cluster.get("cell") or ctx.resolve_cell(args.get("cell")) or "")
    frozen_cells = [str(c) for c in (args.get("frozen_cells") or [])]
    if cell and cell in frozen_cells:
        return ToolResult.failure("违例所在单元 %s 已被标记为冻结上下文（frozen_cells），禁止自动修改。" % cell)

    local_shapes = _query_local_shapes(cluster, cell, ctx)

    # Cell-First hierarchy guard:
    # Check whether ANY direct flat shape in `cell` ACTUALLY participates in the violation geometry
    # using exact 2D polygon/hole/path/edge-pair tests (NOT loose AABB or ±8 µm context window!).
    # Also use KLink 0.7.0's spatial `bbox_um` filter + high `limit` on `instance.query`, and
    # fail closed if instance enumeration is truncated (`truncated=true`)!
    if cell and isinstance(cluster.get("bbox_um"), list) and len(cluster["bbox_um"]) == 4:
        vbb = [float(v) for v in cluster["bbox_um"]]
        allowed_layers = {str(x).strip() for x in (cluster.get("layers") or []) if str(x).strip()}
        if not allowed_layers and ctx.last_drc_code:
            allowed_layers = _extract_drc_code_layers(ctx.last_drc_code)
        direct_hit_shapes = [
            sh
            for sh in local_shapes
            if _shape_participates_in_violation(sh, cluster, vbb, ctx.dbu, allowed_layers=allowed_layers or None)
        ]

        if not direct_hit_shapes:
            q_vbb = [vbb[0] - 0.5, vbb[1] - 0.5, vbb[2] + 0.5, vbb[3] + 0.5]
            try:
                iq = ctx.call_klink("instance.query", {"parent": cell, "bbox_um": q_vbb, "limit": 5000})
            except Exception as exc:
                return ToolResult.failure(
                    "在顶层单元 %s 违例几何处未查到直接参与违例的扁平图形，且子实例查询（instance.query）失败（%s），无法确认违例归属；为防在错误单元层糊补丁，已拒绝生成顶层修复候选。"
                    % (cell, exc)
                )
            insts = iq.get("instances") if isinstance(iq, dict) and isinstance(iq.get("instances"), list) else []
            inst_truncated = bool(isinstance(iq, dict) and iq.get("truncated"))
            hit_children: list[str] = []
            for inst in insts:
                if not isinstance(inst, dict):
                    continue
                ibb = _shape_bbox_um(inst, ctx.dbu)
                child_name = str(inst.get("child") or inst.get("cell") or "")
                if ibb and child_name and _boxes_overlap(ibb, vbb, pad=0.5) and child_name not in hit_children:
                    hit_children.append(child_name)
            if hit_children:
                return ToolResult.failure(
                    "违例簇 %s 位于子单元实例 %s 内部（顶层 %s 在违例几何处无直接参与的扁平图形）；为守住 Cell-First 层次化原则，禁止在顶层糊补丁，请先切入对应子单元再执行修复。"
                    % (cluster.get("cluster_id") or "C01", ", ".join(hit_children[:4]), cell)
                )
            if inst_truncated:
                return ToolResult.failure(
                    "在顶层单元 %s 违例几何处未查到直接参与违例的扁平图形，且子实例查询结果被截断（truncated=true），无法排除违例源自未返回的子单元实例；已暂停生成顶层修复候选，请先在完整报告中确认违例归属单元。"
                    % cell
                )

    frozen_layers = []
    for fl in args.get("frozen_layers") or []:
        l_n, d_n = resolve_layer_spec(fl, ctx=ctx, default=(-1, -1))
        if l_n >= 0:
            frozen_layers.append("%d/%d" % (l_n, d_n))

    menu = generate_bounded_repair_menu(
        cluster,
        local_shapes=local_shapes,
        dbu=ctx.dbu,
        required_um=float(args["required_um"]) if args.get("required_um") is not None else None,
        required_um2=float(args["required_um2"]) if args.get("required_um2") is not None else None,
        frozen_layers=frozen_layers,
        tried_signatures=ctx.drc_repair_history,
    )
    if not menu:
        return ToolResult.failure("该违例簇所在图层已冻结或无法生成安全候选修复动作。")

    # Highlight cluster context on canvas in amber for clear designer inspection
    try:
        ctx.call_klink(
            "view.highlight",
            {"boxes_um": [cluster["bbox_um"]], "color": "#D97706", "line_width": 3, "halo": True, "expire_s": 15},
        )
    except Exception:
        pass

    data = {
        "cluster_id": cluster.get("cluster_id"),
        "cell": cell,
        "primary_kind": cluster.get("primary_kind"),
        "layers": cluster.get("layers"),
        "bbox_um": cluster.get("bbox_um"),
        "worst_actual_um": cluster.get("worst_actual_um"),
        "required_um": args.get("required_um") or cluster.get("required_um"),
        "local_shape_count": len(local_shapes),
        "candidates": menu,
    }
    summary = "为违例簇 %s（%s）生成 %d 个有界合法修复候选" % (
        cluster.get("cluster_id") or "C01",
        cluster.get("primary_kind") or "DRC",
        len(menu),
    )
    return ToolResult.success(data, summary)


def _execute_single_edit(cell: str, op_type: str, spec: dict[str, Any], ctx: ToolContext) -> tuple[int, list[str], list[list[float]]]:
    """Execute one deterministic bounded edit on KLayout and return (undo_steps, layers, bboxes)."""
    layer_str = str(spec.get("layer") or "1/0")
    l_num, d_num = resolve_layer_spec(layer_str, ctx=ctx, default=(1, 0))
    ld = "%d/%d" % (l_num, d_num)
    dbu = ctx.dbu or 0.001

    if op_type == "transform_move":
        bb = snap_bbox([float(v) for v in (spec.get("bbox_um") or [0, 0, 0, 0])], dbu)
        params = {
            "cell": cell,
            "layers": [ld],
            "bbox_um": bb,
            "move_um": [snap_um(float(spec.get("dx_um") or 0.0), dbu), snap_um(float(spec.get("dy_um") or 0.0), dbu)],
        }
        ctx.call_klink("shape.transform", params)
        return 1, [ld], [bb]

    if op_type == "transform_move_pair":
        moves = spec.get("moves") or []
        steps = 0
        bbs: list[list[float]] = []
        for mv in moves:
            bb = snap_bbox([float(v) for v in (mv.get("bbox_um") or [0, 0, 0, 0])], dbu)
            ctx.call_klink(
                "shape.transform",
                {
                    "cell": cell,
                    "layers": [ld],
                    "bbox_um": bb,
                    "move_um": [snap_um(float(mv.get("dx_um") or 0.0), dbu), snap_um(float(mv.get("dy_um") or 0.0), dbu)],
                },
            )
            steps += 1
            bbs.append(bb)
        return steps, [ld], bbs

    if op_type == "patch_box":
        bb = snap_bbox([float(v) for v in (spec.get("bbox_um") or [0, 0, 0, 0])], dbu)
        ctx.call_klink("layer.ensure", {"layer": l_num, "datatype": d_num})
        undo_steps = 0
        # Clean in-place replacement when an isolated rectangular box is strictly contained in `bb`
        # (prevents stacked duplicate overlapping boxes on the designer's canvas!)
        orig_bb = spec.get("replace_orig_bbox_um")
        if isinstance(orig_bb, (list, tuple)) and len(orig_bb) == 4 and _bbox_contains(bb, [float(v) for v in orig_bb]):
            ol, ob, or_, ot = [float(v) for v in orig_bb]
            eps = min(dbu * 2.0, max(dbu, (or_ - ol) * 0.1), max(dbu, (ot - ob) * 0.1))
            if (or_ - ol) > eps * 2 and (ot - ob) > eps * 2:
                inset = snap_bbox([ol + eps, ob + eps, or_ - eps, ot - eps], dbu)
                try:
                    probe = ctx.call_klink(
                        "shape.delete",
                        {"cell": cell, "layers": [ld], "bbox_um": inset, "kinds": ["boxes"], "dry_run": True},
                    ) or {}
                    if isinstance(probe, dict) and int(probe.get("matched") or 0) == 1:
                        ctx.call_klink(
                            "shape.delete",
                            {"cell": cell, "layers": [ld], "bbox_um": inset, "kinds": ["boxes"]},
                        )
                        undo_steps += 1
                except Exception:
                    pass
        ctx.call_klink(
            "shape.insert_many",
            {"cell": cell, "items": [{"kind": "box", "layer": l_num, "datatype": d_num, "bbox_um": bb}]},
        )
        undo_steps += 1
        return undo_steps, [ld], [bb]

    if op_type == "delete_box":
        bb = snap_bbox([float(v) for v in (spec.get("bbox_um") or [0, 0, 0, 0])], dbu)
        ctx.call_klink(
            "shape.delete",
            {"cell": cell, "layers": [ld], "bbox_um": bb},
        )
        return 1, [ld], [bb]

    raise ValueError("不支持的修复算子类型: %s" % op_type)


def _preview_drc_apply_fix(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    cid = str(args.get("cluster_id") or "C01").strip()
    if cid.upper() == "ALL":
        max_c = max(1, min(10, int(args.get("max_clusters") or 5)))
        return {
            "summary": "在 %s 对最多 %d 个安全可修的 DRC 违例簇执行一键批量闭环修复（逐簇验证、回归自动回滚、末尾全片终检，整批可一键撤回）"
            % (cell, max_c),
            "affected_cell": cell,
        }
    aid = str(args.get("action_id") or "自动最优候选")
    return {
        "summary": "对违例簇 %s 在 %s 执行有界修复 [%s] 并立即复跑 DRC 验证（回归自动撤回）" % (cid, cell, aid),
        "affected_cell": cell,
    }


def _handle_drc_batch_auto_fix(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Deterministic multi-cluster safe auto-fix loop (`cluster_id='ALL'`).

    Repairs up to `max_clusters` low/medium-risk flat clusters in a single tool call
    with per-cluster verification, automatic `edit.undo` backtracking, sub-cell &
    frozen-context protection, and one final full-layout DRC confirmation.
    """
    import json
    from .verify import _handle_drc_run

    rep = ctx.last_drc_report
    recheck_code = str(args.get("drc_code") or ctx.last_drc_code or "").strip()
    if (not isinstance(rep, dict) or not (rep.get("clusters") or [])) and recheck_code:
        ref_res = _handle_drc_run({"code": recheck_code, "highlight_violations": False, "emit_ui_card": False}, ctx)
        if ref_res.ok:
            rep = ctx.last_drc_report
    if not isinstance(rep, dict) or not (rep.get("clusters") or []):
        return ToolResult.failure("当前没有待修复的 DRC 违例簇，请先运行 drc_run。")

    if not recheck_code:
        return ToolResult.failure("缺少可复跑验证的 DRC 脚本（ctx.last_drc_code），为防误修拒绝批量自动修复。")

    max_clusters = max(1, min(10, int(args.get("max_clusters") or 5)))
    frozen_cells = [str(x) for x in (args.get("frozen_cells") or [])]
    frozen_layers = [str(x) for x in (args.get("frozen_layers") or [])]
    req_um = float(args["required_um"]) if args.get("required_um") is not None else None
    local_clip_opt = args.get("local_clip", "auto")

    initial_total = int(rep.get("total_violations") or 0)
    total_undo = 0
    total_writes = 0
    all_touched: list[str] = []
    all_bboxes: list[list[float]] = []
    fixed_log: list[dict[str, Any]] = []
    skipped_log: list[dict[str, Any]] = []
    skipped_keys: set[str] = set()

    for _step in range(max_clusters):
        cur_rep = ctx.last_drc_report if isinstance(ctx.last_drc_report, dict) else {}
        clusters = list(cur_rep.get("clusters") or [])
        if not clusters:
            break

        # Pick first cluster not already skipped in this batch
        target_cluster = None
        target_key = ""
        for c in clusters:
            ck = "%s|%s|%s" % (
                str(c.get("rule_id") or ""),
                str(c.get("layer") or ""),
                ",".join("%.2f" % float(v) for v in (c.get("bbox_um") or [0, 0, 0, 0])[:4]),
            )
            if ck not in skipped_keys:
                target_cluster = c
                target_key = ck
                break
        if target_cluster is None:
            break

        cid = str(target_cluster.get("cluster_id") or "C01")
        cell = str(target_cluster.get("cell") or ctx.resolve_cell(args.get("cell")) or "")
        cluster_layers = [str(x) for x in (target_cluster.get("layers") or []) if x]
        if target_cluster.get("layer"):
            cluster_layers.append(str(target_cluster["layer"]))

        if cell in frozen_cells or (cluster_layers and any(ly in frozen_layers for ly in cluster_layers)):
            skipped_keys.add(target_key)
            skipped_log.append({"cluster_id": cid, "rule_id": target_cluster.get("rule_id"), "reason": "位于冻结单元或冻结图层"})
            continue

        local_shapes = _query_local_shapes(target_cluster, cell, ctx)
        # Cell-First sub-cell hierarchy protection using exact 2D polygon/hole/path/edge-pair participation!
        t_vbb = target_cluster.get("bbox_um")
        if cell and isinstance(t_vbb, list) and len(t_vbb) == 4:
            tvbb_f = [float(v) for v in t_vbb]
            t_allowed_layers = {str(x).strip() for x in (target_cluster.get("layers") or []) if str(x).strip()}
            if not t_allowed_layers and ctx.last_drc_code:
                t_allowed_layers = _extract_drc_code_layers(ctx.last_drc_code)
            direct_hits = [
                sh
                for sh in local_shapes
                if _shape_participates_in_violation(sh, target_cluster, tvbb_f, ctx.dbu, allowed_layers=t_allowed_layers or None)
            ]
            if not direct_hits:
                q_tbb = [tvbb_f[0] - 0.5, tvbb_f[1] - 0.5, tvbb_f[2] + 0.5, tvbb_f[3] + 0.5]
                try:
                    inst_res = ctx.call_klink(
                        "instance.query",
                        {"parent": cell, "bbox_um": q_tbb, "limit": 5000},
                    ) or {}
                    inst_list = inst_res.get("instances") if isinstance(inst_res, dict) and isinstance(inst_res.get("instances"), list) else []
                    has_hit_child = any(
                        isinstance(ins, dict)
                        and _shape_bbox_um(ins, ctx.dbu)
                        and _boxes_overlap(_shape_bbox_um(ins, ctx.dbu), tvbb_f, pad=0.5)
                        for ins in inst_list
                    )
                    if has_hit_child or bool(isinstance(inst_res, dict) and inst_res.get("truncated")):
                        skipped_keys.add(target_key)
                        skipped_log.append(
                            {
                                "cluster_id": cid,
                                "rule_id": target_cluster.get("rule_id"),
                                "reason": "违例源自子单元实例内部或实例查询截断（已按 Cell-First 原则跳过顶层硬补）",
                            }
                        )
                        continue
                except Exception:
                    skipped_keys.add(target_key)
                    skipped_log.append(
                        {"cluster_id": cid, "rule_id": target_cluster.get("rule_id"), "reason": "子实例归属查询失败，已按 Cell-First 原则跳过顶层硬补"}
                    )
                    continue

        menu = generate_bounded_repair_menu(
            target_cluster,
            local_shapes=local_shapes,
            dbu=ctx.dbu,
            required_um=req_um,
            frozen_layers=frozen_layers,
            tried_signatures=ctx.drc_repair_history,
        )
        # Only auto-execute deterministic non-destructive candidates (skip delete_box / manual)
        safe_cands = [
            m
            for m in menu
            if not m.get("already_tried")
            and m.get("op_type") in ("transform_move", "transform_move_pair", "patch_box")
            and str(m.get("risk_level") or m.get("risk") or "low").lower() != "high"
        ]
        if not safe_cands:
            skipped_keys.add(target_key)
            skipped_log.append({"cluster_id": cid, "rule_id": target_cluster.get("rule_id"), "reason": "无低风险自动修复候选（需人工确认）"})
            continue

        cluster_fixed = False
        for cand in safe_cands[:2]:
            single_res = _handle_drc_apply_fix(
                {
                    "cluster_id": cid,
                    "cell": cell,
                    "action_id": cand["action_id"],
                    "op_type": cand["op_type"],
                    "edit_spec": cand["edit_spec"],
                    "signature": cand["signature"],
                    "label": cand["label"],
                    "auto_verify": True,
                    "drc_code": recheck_code,
                    "local_clip": local_clip_opt,
                },
                ctx,
            )
            if single_res.ok:
                try:
                    sd = json.loads(single_res.model_text)
                except Exception:
                    sd = {}
                if sd.get("canvas_state") == "unknown":
                    return ToolResult(
                        ok=False,
                        model_text=single_res.model_text,
                        ui_summary="批量 DRC 修复因回滚超时/异常中止（画布状态未知，请核实几何后再继续）",
                        writes=total_writes,
                        undo_steps=total_undo,
                        touched_layers=all_touched,
                        written_bboxes=all_bboxes,
                        verify_status="failed",
                        verify_summary="回滚状态未知，批量修复已中止",
                    )
                if sd.get("ok") and not sd.get("rolled_back"):
                    total_undo += int(single_res.undo_steps or 0)
                    total_writes += int(single_res.writes or 0)
                    for ly in single_res.touched_layers:
                        if ly not in all_touched:
                            all_touched.append(ly)
                    all_bboxes.extend(single_res.written_bboxes)
                    fixed_log.append(
                        {
                            "cluster_id": cid,
                            "rule_id": target_cluster.get("rule_id"),
                            "action_id": cand["action_id"],
                            "label": cand["label"],
                            "before": sd.get("before_violations"),
                            "after": sd.get("after_violations"),
                        }
                    )
                    cluster_fixed = True
                    break

            else:
                try:
                    sd_err = json.loads(single_res.model_text)
                except Exception:
                    sd_err = {}
                if sd_err.get("canvas_state") == "unknown":
                    return ToolResult(
                        ok=False,
                        model_text=single_res.model_text,
                        ui_summary="批量 DRC 修复因回滚超时/异常中止（画布状态未知，请核实几何后再继续）",
                        writes=total_writes,
                        undo_steps=total_undo,
                        touched_layers=all_touched,
                        written_bboxes=all_bboxes,
                        verify_status="failed",
                        verify_summary="回滚状态未知，批量修复已中止",
                    )
        if not cluster_fixed:
            skipped_keys.add(target_key)
            skipped_log.append({"cluster_id": cid, "rule_id": target_cluster.get("rule_id"), "reason": "候选方案均未净减少违例（已自动回滚）"})
        elif local_clip_opt is True or (str(local_clip_opt).lower() == "auto" and initial_total > 8):
            # When individual steps used local clip, refresh full clusters once so next iteration targets live state
            _handle_drc_run({"code": recheck_code, "highlight_violations": False, "emit_ui_card": False}, ctx)

    # Final unclipped full-layout DRC confirmation
    final_total = initial_total
    final_clusters = 0
    if total_writes > 0:
        fin = _handle_drc_run({"code": recheck_code, "highlight_violations": True, "emit_ui_card": True}, ctx)
        if fin.ok:
            try:
                fd = json.loads(fin.model_text)
                final_total = int(fd.get("violations") or 0)
                final_clusters = len((ctx.last_drc_report or {}).get("clusters") or [])
            except Exception:
                pass
        if final_total == 0:
            try:
                ctx.call_klink("view.highlight_clear", {})
            except Exception:
                pass

    resolved_zero = final_total == 0
    payload = {
        "ok": True,
        "batch": True,
        "before_violations": initial_total,
        "after_violations": final_total,
        "resolved_to_zero": resolved_zero,
        "fixed_count": len(fixed_log),
        "skipped_count": len(skipped_log),
        "remaining_clusters": final_clusters,
        "undo_steps": total_undo,
        "fixed": fixed_log,
        "skipped": skipped_log,
    }
    summary = "批量 DRC 自动修复完成：违例 %d → %d（成功修复 %d 簇%s）" % (
        initial_total,
        final_total,
        len(fixed_log),
        ("，跳过 %d 簇" % len(skipped_log)) if skipped_log else "",
    )
    return ToolResult.success(
        payload,
        summary,
        writes=total_writes,
        undo_steps=total_undo,
        touched_layers=all_touched,
        written_bboxes=all_bboxes,
        verify_status="passed" if resolved_zero else ("warning" if final_total < initial_total else "failed"),
        verify_summary=summary,
    )


def _handle_drc_apply_fix(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Apply a bounded candidate repair action (or batch `cluster_id='ALL'`) with DRC verification & backtracking."""
    from .verify import _handle_drc_run

    ctx.refresh_layout_meta()
    if str(args.get("cluster_id") or "").strip().upper() == "ALL":
        return _handle_drc_batch_auto_fix(args, ctx)
    cluster = _find_cluster(args, ctx)
    if cluster is None and not isinstance(args.get("edit_spec"), dict):
        return ToolResult.failure("缺少可修复的 DRC 违例簇，请先调用 drc_run + drc_repair_plan。")

    cell = str((cluster or {}).get("cell") or ctx.resolve_cell(args.get("cell")) or "")
    if not cell:
        return ToolResult.failure("无法确定修复目标单元。")

    before_total = int((ctx.last_drc_report or {}).get("total_violations") or (cluster or {}).get("count") or 0)

    # Resolve candidate action either from explicit edit_spec or by generating menu and selecting action_id
    op_type = str(args.get("op_type") or "").strip()
    edit_spec = args.get("edit_spec") if isinstance(args.get("edit_spec"), dict) else None
    action_id = str(args.get("action_id") or "").strip()
    signature = str(args.get("signature") or "").strip()
    label = str(args.get("label") or action_id or "DRC 有界修复")

    if not edit_spec or not op_type:
        local_shapes = _query_local_shapes(cluster or {}, cell, ctx) if cluster else []
        menu = generate_bounded_repair_menu(
            cluster or {},
            local_shapes=local_shapes,
            dbu=ctx.dbu,
            required_um=float(args["required_um"]) if args.get("required_um") is not None else None,
            tried_signatures=ctx.drc_repair_history,
        )
        chosen = None
        if action_id:
            chosen = next((m for m in menu if m["action_id"].upper() == action_id.upper()), None)
        if chosen is None:
            chosen = next((m for m in menu if not m["already_tried"]), menu[0] if menu else None)
        if chosen is None:
            return ToolResult.failure("未找到匹配的候选修复动作。")
        op_type = str(chosen["op_type"])
        edit_spec = dict(chosen["edit_spec"])
        action_id = str(chosen["action_id"])
        signature = str(chosen["signature"])
        label = str(chosen["label"])

    auto_verify = bool(args.get("auto_verify", True))
    recheck_code = str(args.get("drc_code") or ctx.last_drc_code or "").strip()
    local_clip_opt = args.get("local_clip", "auto")
    cluster_win = (cluster or {}).get("context_window_um") or (cluster or {}).get("bbox_um")
    use_local_clip = (
        auto_verify
        and bool(recheck_code)
        and isinstance(cluster_win, list)
        and len(cluster_win) == 4
        and "source(" not in recheck_code
        and (local_clip_opt is True or (str(local_clip_opt).lower() == "auto" and before_total > 8))
    )

    # For large layouts (local_clip), take an exact apples-to-apples pre-edit local baseline first
    baseline_compare = before_total
    if use_local_clip:
        pre_res = _handle_drc_run(
            {"code": recheck_code, "clip_bbox_um": cluster_win, "highlight_violations": False, "emit_ui_card": False},
            ctx,
        )
        if pre_res.ok:
            try:
                import json

                baseline_compare = int(json.loads(pre_res.model_text).get("violations") or 0)
            except Exception:
                baseline_compare = int((cluster or {}).get("count") or before_total)

    try:
        undo_steps, touched_layers, written_bboxes = _execute_single_edit(cell, op_type, edit_spec, ctx)
    except Exception as exc:
        return ToolResult.failure("执行 DRC 修复动作失败：%s" % exc)

    rolled_back = False
    after_total: Optional[int] = None

    if auto_verify and recheck_code:
        from .verify import execute_verified_edit_steps

        prev_report_snapshot = copy.deepcopy(ctx.last_drc_report)
        recheck_args: dict[str, Any] = {
            "code": recheck_code,
            "highlight_violations": False,
            "emit_ui_card": False,
        }
        if use_local_clip:
            recheck_args["clip_bbox_um"] = cluster_win
        re_res = _handle_drc_run(recheck_args, ctx)
        recheck_failed = not re_res.ok
        if re_res.ok:
            try:
                import json

                re_data = json.loads(re_res.model_text)
                after_total = int(re_data.get("violations") or 0)
            except Exception:
                after_total = None
                recheck_failed = True

        # Zero-regression backtracking guard (DRC-Aid): rollback if recheck failed OR violations did NOT strictly drop
        need_rollback = recheck_failed or (after_total is not None and baseline_compare > 0 and after_total >= baseline_compare)
        if need_rollback:
            rb = execute_verified_edit_steps(ctx.call_klink, "undo", undo_steps, timeout=10.0)
            rb_ok = bool(rb.get("ok")) and int(rb.get("done") or 0) == undo_steps
            if signature and signature not in ctx.drc_repair_history:
                ctx.drc_repair_history.append(signature)

            if not rb_ok:
                # Rollback timed out / failed / partial -> NEVER claim rolled back! Mark canvas state unknown.
                ctx.last_drc_report = None
                payload = {
                    "ok": False,
                    "rolled_back": False,
                    "rollback_status": str(rb.get("status") or "error"),
                    "canvas_state": "unknown",
                    "undo_requested": undo_steps,
                    "undo_confirmed": int(rb.get("done") or 0),
                    "rollback_error": str(rb.get("error") or "撤回未确认完成"),
                    "local_clip": use_local_clip,
                    "action_id": action_id,
                    "signature": signature,
                    "before_violations": baseline_compare,
                    "after_violations": after_total,
                    "recheck_failed": recheck_failed,
                    "hint": "修复复查未通过且自动撤回未确认完成（%s，确认 %d/%d 步），当前画布状态未知，请人工核实几何并重跑 DRC 后再继续。"
                    % (rb.get("status"), int(rb.get("done") or 0), undo_steps),
                }
                return ToolResult(
                    ok=False,
                    model_text=__import__("json").dumps(payload, ensure_ascii=False),
                    ui_summary="自动回滚未完成（%s，%d/%d 步），画布状态未知，请核实几何" % (rb.get("status"), int(rb.get("done") or 0), undo_steps),
                    verify_status="failed",
                    verify_summary="自动回滚未完成，画布状态未知",
                )

            rolled_back = True
            # Restore the EXACT pre-edit DRC report & clusters only after verified rollback!
            ctx.last_drc_report = prev_report_snapshot
            reason_txt = (
                "修复后复跑 DRC 失败（缺少有效报告证据），已核实回滚 %d 步" % undo_steps
                if recheck_failed
                else "该候选方案未能净减少违例（%d → %d），已自动回滚并加入防重试记录，请尝试菜单中的下一个候选动作。"
                % (baseline_compare, after_total)
            )
            payload = {
                "ok": False,
                "rolled_back": True,
                "rollback_status": "completed",
                "canvas_state": "restored",
                "undo_confirmed": int(rb.get("done") or 0),
                "local_clip": use_local_clip,
                "action_id": action_id,
                "signature": signature,
                "before_violations": baseline_compare,
                "after_violations": after_total,
                "recheck_failed": recheck_failed,
                "hint": reason_txt,
            }
            return ToolResult.success(
                payload,
                "修复尝试未收敛（%s），已核实撤回" % ("复查异常" if recheck_failed else ("%d → %d" % (baseline_compare, after_total))),
                verify_status="failed",
                verify_summary="已回滚未收敛的修复尝试",
            )

    if signature and signature not in ctx.drc_repair_history:
        ctx.drc_repair_history.append(signature)

    # If the layout was modified WITHOUT running an unclipped full-chip DRC recheck,
    # invalidate cached full-chip `last_drc_report` so subsequent planning refreshes live coordinates!
    if (not rolled_back) and (use_local_clip or not auto_verify or not recheck_code):
        ctx.last_drc_report = None

    # Clear stale amber planning highlights once a repair converges cleanly
    try:
        ctx.call_klink("view.highlight_clear", {})
    except Exception:
        pass

    clean_zero = after_total == 0
    payload = {
        "ok": True,
        "rolled_back": rolled_back,
        "local_clip": use_local_clip,
        "cell": cell,
        "cluster_id": (cluster or {}).get("cluster_id"),
        "action_id": action_id,
        "label": label,
        "op_type": op_type,
        "before_violations": baseline_compare,
        "after_violations": after_total,
        "resolved_to_zero": clean_zero and not use_local_clip,
        "local_resolved_to_zero": clean_zero if use_local_clip else None,
        "remaining_clusters": len((ctx.last_drc_report or {}).get("clusters") or []),
    }
    if use_local_clip and clean_zero:
        payload["next_step_hint"] = "该违例簇局部窗口已清零；修完其余簇后请运行一次全片 drc_run 做最终回归。"
    if after_total is not None:
        scope_s = "（局部极速复核）" if use_local_clip else ""
        summary = "DRC 修复生效%s [%s]：违例 %d → %d" % (scope_s, action_id, baseline_compare, after_total)
    else:
        summary = "已执行 DRC 修复 [%s]（待复跑 DRC 复核）" % action_id
    return ToolResult.success(
        payload,
        summary,
        writes=1,
        undo_steps=undo_steps,
        touched_layers=touched_layers,
        written_bboxes=written_bboxes,
        verify_status="passed" if clean_zero else ("warning" if after_total is not None else ""),
        verify_summary=summary,
    )


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="drc_repair_plan",
            title="生成 DRC 有界修复候选菜单",
            description=(
                "基于最近一次 drc_run 解析出的 .lyrdb 违例簇（edge-pair 法向量、缺失余量与周边图形），"
                "确定性生成 2~4 个物理合法且已吸附制造网格的离散修复候选（支持冻结无关单元/图层），"
                "避免直接盲猜坐标修错。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cluster_id": {"type": "string", "description": "违例簇 ID，如 'C01'（默认首个最大违例簇）"},
                    "required_um": {"type": "number", "description": "可选：若 DRC 报告未明示阈值，可传入明确规则值 µm"},
                    "required_um2": {"type": "number"},
                    "frozen_cells": {"type": "array", "items": {"type": "string"}, "description": "禁止改动的冻结单元列表"},
                    "frozen_layers": {"type": "array", "items": {"type": "string"}, "description": "禁止改动的冻结图层列表"},
                },
            },
            risk=RISK_READ,
            handler=_handle_drc_repair_plan,
        )
    )
    registry.register(
        ToolDef(
            name="drc_apply_fix",
            title="执行 DRC 修复并自动验证回溯",
            description=(
                "执行 drc_repair_plan 生成的有界修复动作，并默认立即复跑 DRC 检验："
                "若违例严格减少则保留并沉淀经验；若未改善或引发新违例则自动 edit.undo 回滚并记录失败分支防循环。"
                "传入 cluster_id='ALL' 可在单次调用内对最多 max_clusters 个低风险扁平违例簇执行确定性批量闭环修复并整批支持一键撤回。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cluster_id": {"type": "string", "description": "目标违例簇 ID（如 'C01'），或传 'ALL' 批量安全自动修复多簇"},
                    "max_clusters": {"type": "integer", "description": "批量模式 (cluster_id='ALL') 最多处理的违例簇数（默认 5，上限 10）"},
                    "action_id": {"type": "string", "description": "候选动作 ID，如 SHIFT_POS / WIDEN_SYM / EXTEND_ENC_DIR"},
                    "cell": {"type": "string"},
                    "op_type": {"type": "string"},
                    "edit_spec": {"type": "object"},
                    "required_um": {"type": "number"},
                    "frozen_cells": {"type": "array", "items": {"type": "string"}},
                    "frozen_layers": {"type": "array", "items": {"type": "string"}},
                    "auto_verify": {"type": "boolean", "default": True},
                    "local_clip": {
                        "description": "大版图局部 clip 极速复核策略：'auto'（违例 > 8 自动启用）| true | false",
                        "default": "auto",
                    },
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_drc_apply_fix,
            preview=_preview_drc_apply_fix,
        )
    )
