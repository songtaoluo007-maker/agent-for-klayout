"""Intent-driven obstacle-aware / multilayer / length-matched routing orchestration.

Zero wheel-reinvention architecture:
- Delegates geometric & multilayer routing directly to installed `klink.routing` backends
  (`tapered_hybrid`, `damped`, `steiner`, `global_channel`, `multilayer_escape`, and optional
  `gdsfactory` bundle / length-matching) via an RPC client shim over `ctx.call_klink`.
- Provides deterministic pure-Python length-matched serpentine fanout fallback when
  `gdsfactory` is absent on external users' machines.
- Enforces strict PDK-honesty (never uses hardcoded fallback layers for multilayer vias)
  and post-route collision/overlap verification.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from ..events import RISK_MUTATE, RISK_READ, RISK_VIEW
from .registry import (
    ToolContext,
    ToolDef,
    ToolRegistry,
    ToolResult,
    resolve_layer_spec,
    snap_um,
    union_bboxes,
)


try:
    from klink.client import KLinkClient as _KLinkBase
except Exception:
    _KLinkBase = object  # type: ignore[misc,assignment]


class _KlinkClientShim(_KLinkBase):  # type: ignore[valid-type,misc]
    """Full KLinkClient-compatible adapter over ToolContext.call_klink (no extra socket)."""

    def __init__(self, ctx: ToolContext) -> None:
        self._ctx = ctx
        self.default_call_timeout = 30.0
        self._running = True

    def call(self, method: str, params: Optional[dict[str, Any]] = None, timeout: Optional[float] = None) -> Any:
        return self._ctx.call_klink(method, params or {}, float(timeout or self.default_call_timeout))


def _format_ld(raw: Any, ctx: ToolContext) -> str:
    if raw is None or str(raw).strip() == "":
        return ""
    l_num, d_num = resolve_layer_spec(raw, ctx=ctx, default=(-1, -1))
    if l_num < 0:
        return ""
    return "%d/%d" % (l_num, d_num)


def _resolve_layer_list(raw_list: Any, ctx: ToolContext) -> list[str]:
    out: list[str] = []
    if not isinstance(raw_list, list):
        return out
    for item in raw_list:
        ld = _format_ld(item, ctx)
        if ld and ld not in out:
            out.append(ld)
    return out


def _gdsfactory_available() -> bool:
    try:
        import gdsfactory  # noqa: F401

        return True
    except Exception:
        return False


def _polyline_length(pts: list[list[float]]) -> float:
    total = 0.0
    for i in range(len(pts) - 1):
        total += math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
    return round(total, 4)


def _path_metal_boxes(pts: list[list[float]], width_um: float) -> list[list[float]]:
    """Decompose a Manhattan polyline (zero end-extension) into exact width-expanded metal rectangles + bend corners."""
    hw = float(width_um) * 0.5
    boxes: list[list[float]] = []
    n = len(pts)
    for i in range(n - 1):
        x0, y0 = float(pts[i][0]), float(pts[i][1])
        x1, y1 = float(pts[i + 1][0]), float(pts[i + 1][1])
        if abs(x1 - x0) <= 1e-9 and abs(y1 - y0) <= 1e-9:
            continue
        if abs(y1 - y0) <= 1e-9:
            boxes.append([min(x0, x1), y0 - hw, max(x0, x1), y0 + hw])
        elif abs(x1 - x0) <= 1e-9:
            boxes.append([x0 - hw, min(y0, y1), x0 + hw, max(y0, y1)])
        else:
            # Conservative bbox fallback for any non-Manhattan segment
            boxes.append([min(x0, x1) - hw, min(y0, y1) - hw, max(x0, x1) + hw, max(y0, y1) + hw])
        # Interior bend square fills the miter corner identically to KLayout Path(pts, w, 0, 0)
        if 0 < i < n - 1:
            boxes.append([x0 - hw, y0 - hw, x0 + hw, y0 + hw])
    return boxes


def _rect_gap_um(a: list[float], b: list[float]) -> float:
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx < 0.0 and dy < 0.0:
        return min(dx, dy)
    return math.hypot(max(0.0, dx), max(0.0, dy))


def _dedup_pts(pts: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for pt in pts:
        if not out or abs(out[-1][0] - pt[0]) > 1e-6 or abs(out[-1][1] - pt[1]) > 1e-6:
            out.append([float(pt[0]), float(pt[1])])
    # Collapse collinear intermediate vertices
    if len(out) < 3:
        return out
    clean = [out[0]]
    for i in range(1, len(out) - 1):
        a, b, c = clean[-1], out[i], out[i + 1]
        same_x = abs(a[0] - b[0]) <= 1e-6 and abs(b[0] - c[0]) <= 1e-6
        same_y = abs(a[1] - b[1]) <= 1e-6 and abs(b[1] - c[1]) <= 1e-6
        if not (same_x or same_y):
            clean.append(b)
    clean.append(out[-1])
    return clean


def _detour_route_around_obstacles(
    pts: list[list[float]],
    obstacles_um: list[list[float]],
    *,
    width_um: float,
    clearance_um: float,
    dbu: float,
) -> list[list[float]]:
    """Actively detour axis-aligned segments around blocking keepout rectangles with width/2 + clearance margin."""
    if not obstacles_um or len(pts) < 2:
        return pts
    hw = float(width_um) * 0.5
    pad = hw + float(clearance_um)
    cur = list(pts)
    for _pass in range(3):
        changed = False
        new_pts: list[list[float]] = [cur[0]]
        for i in range(len(cur) - 1):
            p0, p1 = cur[i], cur[i + 1]
            x0, y0 = float(p0[0]), float(p0[1])
            x1, y1 = float(p1[0]), float(p1[1])
            detoured = False
            if abs(x1 - x0) <= 1e-6 and abs(y1 - y0) > 1e-6:
                # Vertical segment at x = x0 from y0 -> y1
                ylo, yhi = min(y0, y1), max(y0, y1)
                dir_y = 1.0 if y1 >= y0 else -1.0
                blocking = [
                    ob
                    for ob in obstacles_um
                    if (ob[0] - pad + 1e-6) < x0 < (ob[2] + pad - 1e-6)
                    and ylo < (ob[3] + pad - 1e-6)
                    and yhi > (ob[1] - pad + 1e-6)
                ]
                if blocking:
                    # Union of blocking obstacles on this segment
                    bl = min(ob[0] for ob in blocking)
                    bb = min(ob[1] for ob in blocking)
                    br = max(ob[2] for ob in blocking)
                    bt = max(ob[3] for ob in blocking)
                    # Choose closer side (left or right) to clear obstacle + clearance + width/2
                    left_x = snap_um(bl - pad, dbu)
                    right_x = snap_um(br + pad, dbu)
                    detour_x = left_x if abs(x0 - left_x) <= abs(right_x - x0) else right_x
                    y_enter = snap_um((bb - pad) if dir_y > 0 else (bt + pad), dbu)
                    y_exit = snap_um((bt + pad) if dir_y > 0 else (bb - pad), dbu)
                    # Keep detour strictly inside segment endpoints so endpoints themselves stay untouched
                    if (dir_y > 0 and y0 < y_enter and y_exit < y1) or (dir_y < 0 and y0 > y_enter and y_exit > y1):
                        new_pts.extend([[x0, y_enter], [detour_x, y_enter], [detour_x, y_exit], [x0, y_exit], [x1, y1]])
                        detoured = True
                        changed = True
            elif abs(y1 - y0) <= 1e-6 and abs(x1 - x0) > 1e-6:
                # Horizontal segment at y = y0 from x0 -> x1
                xlo, xhi = min(x0, x1), max(x0, x1)
                dir_x = 1.0 if x1 >= x0 else -1.0
                blocking = [
                    ob
                    for ob in obstacles_um
                    if (ob[1] - pad + 1e-6) < y0 < (ob[3] + pad - 1e-6)
                    and xlo < (ob[2] + pad - 1e-6)
                    and xhi > (ob[0] - pad + 1e-6)
                ]
                if blocking:
                    bl = min(ob[0] for ob in blocking)
                    bb = min(ob[1] for ob in blocking)
                    br = max(ob[2] for ob in blocking)
                    bt = max(ob[3] for ob in blocking)
                    bot_y = snap_um(bb - pad, dbu)
                    top_y = snap_um(bt + pad, dbu)
                    detour_y = bot_y if abs(y0 - bot_y) <= abs(top_y - y0) else top_y
                    x_enter = snap_um((bl - pad) if dir_x > 0 else (br + pad), dbu)
                    x_exit = snap_um((br + pad) if dir_x > 0 else (bl - pad), dbu)
                    if (dir_x > 0 and x0 < x_enter and x_exit < x1) or (dir_x < 0 and x0 > x_enter and x_exit > x1):
                        new_pts.extend([[x_enter, y0], [x_enter, detour_y], [x_exit, detour_y], [x_exit, y0], [x1, y1]])
                        detoured = True
                        changed = True
            if not detoured:
                new_pts.append([x1, y1])
        cur = _dedup_pts(new_pts)
        if not changed:
            break
    return cur


def verify_bundle_geometry(
    routes: list[dict[str, Any]],
    *,
    width_um: float,
    separation_um: float,
    obstacles_um: Optional[list[list[float]]] = None,
    length_match: bool = False,
    target_length_um: Optional[float] = None,
    length_tol_um: float = 0.5,
) -> dict[str, Any]:
    """Verify exact width-expanded metal geometry for inter-net overlaps, spacing, keepouts & length targets."""
    obs = [b for b in (obstacles_um or []) if isinstance(b, (list, tuple)) and len(b) == 4]
    metal_by_route = [_path_metal_boxes(r["points_um"], width_um) for r in routes]

    sibling_overlaps: list[dict[str, Any]] = []
    spacing_violations: list[dict[str, Any]] = []
    obstacle_hits: list[dict[str, Any]] = []
    length_violations: list[dict[str, Any]] = []
    eps = 1e-4

    # 1. Pairwise distinct-net overlap & spacing check
    for i in range(len(routes)):
        for j in range(i + 1, len(routes)):
            worst_gap = float("inf")
            for ba in metal_by_route[i]:
                for bb in metal_by_route[j]:
                    g = _rect_gap_um(ba, bb)
                    if g < worst_gap:
                        worst_gap = g
            if worst_gap < -eps:
                sibling_overlaps.append(
                    {
                        "net_a": routes[i]["net"],
                        "net_b": routes[j]["net"],
                        "penetration_um": round(-worst_gap, 4),
                    }
                )
            elif worst_gap < float(separation_um) - eps:
                spacing_violations.append(
                    {
                        "net_a": routes[i]["net"],
                        "net_b": routes[j]["net"],
                        "actual_gap_um": round(max(0.0, worst_gap), 4),
                        "required_um": float(separation_um),
                    }
                )

    # 2. Keepout / obstacle collision & clearance check
    for i, mboxes in enumerate(metal_by_route):
        for oi, ob in enumerate(obs):
            worst_gap = float("inf")
            for mb in mboxes:
                g = _rect_gap_um(mb, ob)
                if g < worst_gap:
                    worst_gap = g
            if worst_gap < float(separation_um) - eps:
                obstacle_hits.append(
                    {
                        "net": routes[i]["net"],
                        "obstacle_index": oi,
                        "obstacle_bbox_um": [round(float(v), 4) for v in ob],
                        "gap_um": round(worst_gap, 4),
                        "collision": worst_gap < -eps,
                    }
                )

    # 3. Length-match / target-length tolerance check
    if length_match and routes:
        lengths = [float(r["length_um"]) for r in routes]
        goal = float(target_length_um) if target_length_um is not None else max(lengths)
        for r in routes:
            err = abs(float(r["length_um"]) - goal)
            if err > float(length_tol_um) + 1e-6:
                length_violations.append(
                    {
                        "net": r["net"],
                        "actual_length_um": round(float(r["length_um"]), 4),
                        "target_length_um": round(goal, 4),
                        "deficit_um": round(goal - float(r["length_um"]), 4),
                    }
                )

    clean = not (sibling_overlaps or spacing_violations or obstacle_hits or length_violations)
    return {
        "clean": clean,
        "sibling_overlaps": sibling_overlaps,
        "spacing_violations": spacing_violations,
        "obstacle_hits": obstacle_hits,
        "length_violations": length_violations,
    }


def _verify_post_write_routes(
    planned_routes: list[dict[str, Any]],
    *,
    width_um: float,
    route_layer_ld: tuple[int, int],
    readback_shapes: Optional[list[dict[str, Any]]],
    dbu: float,
) -> dict[str, Any]:
    """Independently verify committed route shapes 1-to-1 against planned layer, path vertices, width & bbox."""
    expected = len(planned_routes)
    if readback_shapes is None or len(readback_shapes) == 0:
        return {
            "status": "unverified",
            "checked": False,
            "verified": False,
            "matched": 0,
            "expected": expected,
            "returned_shapes": 0,
            "reason": "写后回读未返回目标层图形，写入结果尚未核实",
        }

    tol = max(0.05, 4.0 * float(dbu or 0.001))
    l_exp, d_exp = route_layer_ld
    used_indices: set[int] = set()
    matched = 0
    unmatched_nets: list[str] = []

    def _pts_match(a: list[list[float]], b: list[list[float]]) -> bool:
        if len(a) != len(b):
            return False
        fwd = all(abs(a[k][0] - b[k][0]) <= tol and abs(a[k][1] - b[k][1]) <= tol for k in range(len(a)))
        if fwd:
            return True
        rev = all(
            abs(a[k][0] - b[len(b) - 1 - k][0]) <= tol and abs(a[k][1] - b[len(b) - 1 - k][1]) <= tol
            for k in range(len(a))
        )
        return rev

    for r in planned_routes:
        plan_pts = _dedup_pts([[float(p[0]), float(p[1])] for p in (r.get("points_um") or [])])
        mboxes = _path_metal_boxes(plan_pts, width_um)
        exp_bb = [
            min(b[0] for b in mboxes),
            min(b[1] for b in mboxes),
            max(b[2] for b in mboxes),
            max(b[3] for b in mboxes),
        ] if mboxes else None

        found_idx = -1
        for idx, sh in enumerate(readback_shapes):
            if idx in used_indices or not isinstance(sh, dict):
                continue
            # Check layer/datatype if returned explicitly on the shape dict
            sh_ly = sh.get("layer")
            if isinstance(sh_ly, str) and "/" in sh_ly:
                if sh_ly.strip() != "%d/%d" % (l_exp, d_exp):
                    continue
            elif isinstance(sh_ly, int):
                sh_dt = int(sh.get("datatype", 0))
                if sh_ly != l_exp or sh_dt != d_exp:
                    continue

            stype = str(sh.get("type") or sh.get("kind") or "").strip().lower()
            sh_pts_raw = sh.get("points_um")
            if not isinstance(sh_pts_raw, list) and isinstance(sh.get("points_dbu"), list):
                sh_pts_raw = [[float(p[0]) * dbu, float(p[1]) * dbu] for p in sh["points_dbu"] if isinstance(p, (list, tuple)) and len(p) >= 2]
            sh_w = sh.get("width_um")
            if sh_w is None and sh.get("width_dbu") is not None:
                sh_w = float(sh["width_dbu"]) * dbu

            if isinstance(sh_pts_raw, list) and len(sh_pts_raw) >= 2:
                sh_pts = _dedup_pts([[float(p[0]), float(p[1])] for p in sh_pts_raw if isinstance(p, (list, tuple)) and len(p) >= 2])
                if sh_w is not None and abs(float(sh_w) - float(width_um)) > tol:
                    continue
                if _pts_match(plan_pts, sh_pts):
                    found_idx = idx
                    break
                continue

            # Shapes without vertex list (e.g. bbox-only mock or straight box):
            # A multi-bend path CANNOT be matched by a plain box, and bbox MUST match all 4 edges!
            if stype == "box" and len(plan_pts) > 2:
                continue
            sh_bb = sh.get("bbox_um")
            if not (isinstance(sh_bb, (list, tuple)) and len(sh_bb) == 4):
                sh_bd = sh.get("bbox_dbu")
                if isinstance(sh_bd, (list, tuple)) and len(sh_bd) == 4:
                    sh_bb = [float(v) * dbu for v in sh_bd]
            if exp_bb is not None and isinstance(sh_bb, (list, tuple)) and len(sh_bb) == 4:
                if all(abs(float(sh_bb[k]) - exp_bb[k]) <= tol for k in range(4)):
                    found_idx = idx
                    break

        if found_idx != -1:
            used_indices.add(found_idx)
            matched += 1
        else:
            unmatched_nets.append(str(r.get("net") or "?"))

    if matched == expected:
        return {
            "status": "verified",
            "checked": True,
            "verified": True,
            "matched": matched,
            "expected": expected,
            "returned_shapes": len(readback_shapes),
        }
    return {
        "status": "mismatch",
        "checked": True,
        "verified": False,
        "matched": matched,
        "expected": expected,
        "returned_shapes": len(readback_shapes),
        "unmatched_nets": unmatched_nets,
        "reason": "写后回读仅核实 %d/%d 条目标走线（位置、轮廓或线宽不符：%s）"
        % (matched, expected, ", ".join(unmatched_nets[:5])),
    }


def compute_length_matched_manhattan_bundle(
    pairs: list[dict[str, Any]],
    *,
    width_um: float,
    separation_um: float,
    dbu: float = 0.001,
    length_match: bool = False,
    target_length_um: Optional[float] = None,
    obstacles_um: Optional[list[list[float]]] = None,
    allow_crossing: bool = False,
) -> dict[str, Any]:
    """Deterministic Manhattan fanout bundle with active obstacle detour, crossing guard & exact metal verification.

    Used cleanly when `gdsfactory` is not installed and explicit point pairs are supplied.
    Each pair: {"net": str, "start_um": [x, y], "end_um": [x, y]}.
    """
    if not pairs:
        raise ValueError("pairs 不能为空")
    pitch = max(float(width_um) + float(separation_um), float(dbu))
    n = len(pairs)

    # Sort monotonically by start X (or Y if vertically arrayed) to detect crossing & establish river-routing order
    xs_span = max(float(p["start_um"][0]) for p in pairs) - min(float(p["start_um"][0]) for p in pairs)
    ys_span = max(float(p["start_um"][1]) for p in pairs) - min(float(p["start_um"][1]) for p in pairs)
    horizontal_array = xs_span >= ys_span
    axis_idx = 0 if horizontal_array else 1

    indexed = list(enumerate(pairs))
    indexed.sort(key=lambda iv: float(iv[1]["start_um"][axis_idx]))

    # Detect planar pin-order inversions (single-layer crossing!) before routing
    crossing_pairs: list[tuple[str, str]] = []
    if not allow_crossing and n >= 2:
        for i in range(n):
            si = float(indexed[i][1]["start_um"][axis_idx])
            ei = float(indexed[i][1]["end_um"][axis_idx])
            ni = str(indexed[i][1].get("net") or ("N%d" % (i + 1)))
            for j in range(i + 1, n):
                sj = float(indexed[j][1]["start_um"][axis_idx])
                ej = float(indexed[j][1]["end_um"][axis_idx])
                nj = str(indexed[j][1].get("net") or ("N%d" % (j + 1)))
                if sj > si + 1e-6 and ej < ei - 1e-6:
                    crossing_pairs.append((ni, nj))

    routes: list[dict[str, Any]] = []
    neg_ranks: list[int] = []
    pos_ranks: list[int] = []
    for rank, (_orig_idx, p) in enumerate(indexed):
        s_axis = float(p["start_um"][axis_idx])
        e_axis = float(p["end_um"][axis_idx])
        if e_axis < s_axis:
            neg_ranks.append(rank)
        else:
            pos_ranks.append(rank)

    turn_level: dict[int, int] = {}
    for lvl, rk in enumerate(neg_ranks):
        turn_level[rk] = lvl
    for lvl, rk in enumerate(reversed(pos_ranks)):
        turn_level[rk] = lvl
    max_lvl = max(turn_level.values()) if turn_level else 0

    obs_list = [list(b) for b in (obstacles_um or []) if isinstance(b, (list, tuple)) and len(b) == 4]

    for rank, (_orig_idx, p) in enumerate(indexed):
        sx, sy = snap_um(float(p["start_um"][0]), dbu), snap_um(float(p["start_um"][1]), dbu)
        ex, ey = snap_um(float(p["end_um"][0]), dbu), snap_um(float(p["end_um"][1]), dbu)
        lvl = turn_level.get(rank, 0)
        offset = (lvl - max_lvl * 0.5) * pitch
        if horizontal_array:
            mid_y_base = (sy + ey) * 0.5
            ym = snap_um(mid_y_base + (offset if ey >= sy else -offset), dbu)
            pts = [[sx, sy], [sx, ym], [ex, ym], [ex, ey]]
        else:
            mid_x_base = (sx + ex) * 0.5
            xm = snap_um(mid_x_base + (offset if ex >= sx else -offset), dbu)
            pts = [[sx, sy], [xm, sy], [xm, ey], [ex, ey]]
        dedup = _dedup_pts(pts)
        if obs_list:
            dedup = _detour_route_around_obstacles(
                dedup,
                obs_list,
                width_um=width_um,
                clearance_um=separation_um,
                dbu=dbu,
            )
        routes.append({"net": str(p.get("net") or ("N%d" % (rank + 1))), "points_um": dedup, "length_um": _polyline_length(dedup)})

    if length_match and len(routes) >= 1:
        max_len = max(r["length_um"] for r in routes)
        goal = max(max_len, float(target_length_um)) if target_length_um is not None else max_len
        # Compute per-trace lateral clearance on the final leg so trombones NEVER cross neighbors!
        end_coords = [float(r["points_um"][-1][0 if horizontal_array else 1]) for r in routes]
        for rank, r in enumerate(routes):
            extra = goal - r["length_um"]
            if extra <= dbu * 2:
                continue
            pts = r["points_um"]
            # Use the final straight leg (last segment) where fanout spacing is widest
            seg_idx = len(pts) - 2
            p0, p1 = pts[seg_idx], pts[seg_idx + 1]
            seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            if seg_len < pitch * 2.5:
                # Fallback to longest straight segment
                seg_idx = max(
                    range(len(pts) - 1),
                    key=lambda i: math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]),
                )
                p0, p1 = pts[seg_idx], pts[seg_idx + 1]
                seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])

            # Determine collision-free side & max lateral depth on this leg:
            # Always keep at least `pitch` clearance from adjacent trace centerlines (half-gap per trace).
            gap_neg = (end_coords[rank] - end_coords[rank - 1]) if rank > 0 else float("inf")
            gap_pos = (end_coords[rank + 1] - end_coords[rank]) if rank + 1 < n else float("inf")
            # Interior gaps are split strictly (< 0.45 * gap - pitch/2) so adjacent traces never meet!
            avail_neg = (gap_neg * 0.45 - pitch) if math.isfinite(gap_neg) else max(extra * 0.5, pitch * 6.0)
            avail_pos = (gap_pos * 0.45 - pitch) if math.isfinite(gap_pos) else max(extra * 0.5, pitch * 6.0)

            if rank == 0:
                sign, max_depth = -1.0, max(0.0, avail_neg)
            elif rank == n - 1:
                sign, max_depth = 1.0, max(0.0, avail_pos)
            elif avail_pos >= avail_neg:
                sign, max_depth = 1.0, max(0.0, avail_pos)
            else:
                sign, max_depth = -1.0, max(0.0, avail_neg)

            if max_depth <= dbu or seg_len < pitch * 2.0:
                continue

            # Fold into multi-pleat accordion loops if single-loop depth exceeds max_depth
            req_total_depth = extra * 0.5
            max_loops = max(1, int((seg_len * 0.72) // (pitch * 2.0)))
            num_loops = min(max_loops, max(1, int(math.ceil(req_total_depth / max_depth))))
            depth = snap_um(min(max_depth, req_total_depth / num_loops), dbu)
            pleat_w = snap_um(min(pitch, (seg_len * 0.72) / (num_loops * 2.0)), dbu)
            if depth <= dbu or pleat_w < float(width_um):
                continue

            is_horiz = abs(p1[1] - p0[1]) <= 1e-6
            total_span = (num_loops * 2 - 1) * pleat_w
            start_offset = (seg_len - total_span) * 0.5
            detour_pts: list[list[float]] = []
            if is_horiz:
                dir_s = 1.0 if p1[0] >= p0[0] else -1.0
                y0 = p0[1]
                y1 = snap_um(y0 + sign * depth, dbu)
                for k in range(num_loops):
                    xa = snap_um(p0[0] + dir_s * (start_offset + (k * 2) * pleat_w), dbu)
                    xb = snap_um(p0[0] + dir_s * (start_offset + (k * 2 + 1) * pleat_w), dbu)
                    detour_pts.extend([[xa, y0], [xa, y1], [xb, y1], [xb, y0]])
            else:
                dir_s = 1.0 if p1[1] >= p0[1] else -1.0
                x0 = p0[0]
                x1 = snap_um(x0 + sign * depth, dbu)
                for k in range(num_loops):
                    ya = snap_um(p0[1] + dir_s * (start_offset + (k * 2) * pleat_w), dbu)
                    yb = snap_um(p0[1] + dir_s * (start_offset + (k * 2 + 1) * pleat_w), dbu)
                    detour_pts.extend([[x0, ya], [x1, ya], [x1, yb], [x0, yb]])

            new_pts = pts[: seg_idx + 1] + detour_pts + pts[seg_idx + 1 :]
            r["points_um"] = new_pts
            r["length_um"] = _polyline_length(new_pts)

    lengths = [r["length_um"] for r in routes]
    skew = round(max(lengths) - min(lengths), 4) if len(lengths) >= 2 else 0.0
    geom_check = verify_bundle_geometry(
        routes,
        width_um=width_um,
        separation_um=separation_um,
        obstacles_um=obs_list,
        length_match=length_match,
        target_length_um=target_length_um,
    )
    ok_bundle = bool(geom_check["clean"]) and not crossing_pairs
    return {
        "ok": ok_bundle,
        "routes": routes,
        "count": len(routes),
        "min_length_um": min(lengths),
        "max_length_um": max(lengths),
        "max_skew_um": skew,
        "crossing_pairs": crossing_pairs,
        "sibling_overlaps": geom_check["sibling_overlaps"],
        "spacing_violations": geom_check["spacing_violations"],
        "obstacle_hits": geom_check["obstacle_hits"],
        "length_violations": geom_check["length_violations"],
    }


def audit_routing_result(result: Any) -> dict[str, Any]:
    """Inspect structured klink router output (including nested `groups`) for collisions or overlaps."""
    if not isinstance(result, dict):
        return {"clean": False, "warnings": ["路由器未返回结构化字典结果"], "obstacle_hits": 0, "overlaps": 0, "failed_count": 0}
    ok_flag = result.get("ok")
    obstacle_hits = int(
        result.get("obstacle_hit_count")
        or (len(result.get("obstacle_hits") or []) if isinstance(result.get("obstacle_hits"), list) else int(result.get("obstacle_hits") or 0))
        or (len(result.get("obstacle_collisions") or []) if isinstance(result.get("obstacle_collisions"), list) else 0)
    )
    overlaps = int(
        result.get("overlap_count")
        or (len(result.get("sibling_overlaps") or []) if isinstance(result.get("sibling_overlaps"), list) else int(result.get("sibling_overlaps") or 0))
        or (len(result.get("overlaps") or []) if isinstance(result.get("overlaps"), list) else 0)
    )
    group_errors: list[str] = []
    for grp in (result.get("groups") or []):
        if not isinstance(grp, dict):
            continue
        if isinstance(grp.get("obstacle_hits"), list):
            obstacle_hits += len(grp["obstacle_hits"])
        if isinstance(grp.get("sibling_overlaps"), list):
            overlaps += len(grp["sibling_overlaps"])
        for ge in (grp.get("errors") or []):
            if ge and str(ge) not in group_errors:
                group_errors.append(str(ge))
        if grp.get("ok") is False and ok_flag is not False:
            ok_flag = False

    failed_nets = result.get("failed_nets") or result.get("unrouted_nets") or []
    failed_count = len(failed_nets) if isinstance(failed_nets, list) else int(failed_nets or 0)
    crossings = result.get("crossing_pairs") or []
    spacing_v = result.get("spacing_violations") or []
    length_v = result.get("length_violations") or []
    warnings: list[str] = []
    if crossings:
        warnings.append("检测到 %d 对异网单层交叉（%s），请改用 multilayer_via 跨层绕障或调整引脚顺序" % (len(crossings), ", ".join("%s×%s" % (a, b) for a, b in crossings[:3])))
    if obstacle_hits > 0:
        warnings.append("检测到 %d 处障碍碰撞（含禁布区侵入或间距不足）" % obstacle_hits)
    if overlaps > 0:
        warnings.append("检测到 %d 处同层走线重叠" % overlaps)
    if spacing_v:
        warnings.append("检测到 %d 处异网线间距小于目标值" % len(spacing_v))
    if length_v:
        lv0 = length_v[0]
        warnings.append(
            "有 %d 条走线未满足等长目标（如 %s 实测 %.2f µm vs 目标 %.2f µm，缺 %.2f µm）"
            % (len(length_v), lv0.get("net"), float(lv0.get("actual_length_um") or 0), float(lv0.get("target_length_um") or 0), float(lv0.get("deficit_um") or 0))
        )
    if failed_count > 0:
        warnings.append("仍有 %d 条网络未连通" % failed_count)
    if ok_flag is False and not warnings:
        warnings.append("; ".join(group_errors) if group_errors else str(result.get("error") or result.get("message") or "路由器返回 ok=false"))
    return {
        "clean": (ok_flag is not False) and obstacle_hits == 0 and overlaps == 0 and failed_count == 0 and not crossings and not spacing_v and not length_v,
        "warnings": warnings,
        "obstacle_hits": obstacle_hits,
        "overlaps": overlaps,
        "failed_count": failed_count,
        "crossing_count": len(crossings),
        "spacing_violation_count": len(spacing_v),
        "length_violation_count": len(length_v),
    }


def _port_anchor_risk(args: dict[str, Any]) -> str:
    act = str(args.get("action") or "list_ports").strip().lower()
    if act in ("list_ports", "list_anchors", "list_rulers"):
        return RISK_READ
    if act in ("measure_gap", "add_ruler", "clear_rulers"):
        return RISK_VIEW
    return RISK_MUTATE


def _handle_port_anchor_manage(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    action = str(args.get("action") or "list_ports").strip().lower()
    cell = ctx.resolve_cell(args.get("cell"))

    if action == "list_ports":
        if not cell:
            return ToolResult.failure("无法确定目标单元，请先打开版图或指定 cell。")
        params: dict[str, Any] = {"cell": cell}
        if args.get("port_layer"):
            params["layer"] = _format_ld(args["port_layer"], ctx) or str(args["port_layer"])
        res = ctx.call_klink("port.list", params) or {}
        ports = res.get("ports") if isinstance(res, dict) else []
        return ToolResult.success(res, "查到 %d 个端口标记" % (len(ports) if isinstance(ports, list) else 0))

    if action == "list_anchors":
        if not cell:
            return ToolResult.failure("无法确定目标单元，请先打开版图或指定 cell。")
        params = {"cell": cell}
        if args.get("anchor_layer"):
            params["layer"] = _format_ld(args["anchor_layer"], ctx) or str(args["anchor_layer"])
        res = ctx.call_klink("anchor.list", params) or {}
        anchors = res.get("anchors") if isinstance(res, dict) else []
        return ToolResult.success(res, "查到 %d 个路由锚点/走廊约束" % (len(anchors) if isinstance(anchors, list) else 0))

    if action == "measure_gap":
        pt = args.get("seed_point_um") or args.get("point_um")
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return ToolResult.failure("measure_gap 需要 seed_point_um=[x, y]（微米）")
        m_params: dict[str, Any] = {
            "point_um": [float(pt[0]), float(pt[1])],
            "angle_constraint": str(args.get("angle_constraint") or "any"),
        }
        res = ctx.call_klink("annotation.measure", m_params) or {}
        if isinstance(res, dict) and res.get("measured") is False:
            return ToolResult.success(res, "该种子点附近无可自动测量的可见层边缘")
        dist: Optional[float] = None
        if isinstance(res, dict):
            if res.get("distance_um") is not None:
                dist = float(res["distance_um"])
            else:
                ruler = res.get("ruler") if isinstance(res.get("ruler"), dict) else {}
                pts = ruler.get("points_um") if isinstance(ruler.get("points_um"), list) else []
                if len(pts) >= 2:
                    dist = _polyline_length([[float(p[0]), float(p[1])] for p in pts])
                    res = dict(res)
                    res["distance_um"] = dist
                    res["dx_um"] = round(abs(float(pts[-1][0]) - float(pts[0][0])), 6)
                    res["dy_um"] = round(abs(float(pts[-1][1]) - float(pts[0][1])), 6)
        msg = "自动量取最近边间隙：%.4f µm" % dist if dist is not None else "已完成自动边间距测量"
        return ToolResult.success(res, msg)

    if action == "mark_ports":
        raw_ports = args.get("ports")
        if not isinstance(raw_ports, list) or not raw_ports:
            return ToolResult.failure("mark_ports 需要非空的 ports 列表")
        if not cell:
            return ToolResult.failure("无法确定目标单元，请提供 cell。")
        port_layer = _format_ld(args.get("port_layer") or "999/99", ctx) or "999/99"
        default_target = _format_ld(args.get("target_layer") or args.get("route_layer"), ctx) or ""
        normalized = []
        for idx, p in enumerate(raw_ports):
            if not isinstance(p, dict):
                return ToolResult.failure("ports[%d] 必须是对象" % idx)
            pos = p.get("center_um") or p.get("position_um") or p.get("point_um")
            if not isinstance(pos, (list, tuple)) or len(pos) < 2:
                return ToolResult.failure("ports[%d] 缺少 center_um=[x, y]" % idx)
            item: dict[str, Any] = {
                "name": str(p.get("name") or ("P%d" % (idx + 1))),
                "net": str(p.get("net") or p.get("name") or ("NET%d" % (idx + 1))),
                "center_um": [snap_um(float(pos[0]), ctx.dbu), snap_um(float(pos[1]), ctx.dbu)],
                "width_um": snap_um(float(p.get("width_um") or 2.0), ctx.dbu),
                "orientation": float(p.get("orientation", p.get("orientation_deg", 0.0))),
            }
            raw_tgt = p.get("target_layer") or p.get("route_layer") or p.get("layer") or default_target
            if raw_tgt:
                rl = _format_ld(raw_tgt, ctx)
                if rl:
                    item["target_layer"] = rl
            if p.get("port_type"):
                item["port_type"] = str(p["port_type"])
            if p.get("label"):
                item["label"] = str(p["label"])
            normalized.append(item)
        res = ctx.call_klink("port.mark_many", {"cell": cell, "layer": port_layer, "items": normalized}) or {}
        return ToolResult.success(
            res,
            "已在 %s 原子标注 %d 个端口（标记层 %s）" % (cell, len(normalized), port_layer),
            writes=len(normalized),
            undo_steps=1,
            touched_layers=[port_layer],
        )

    if action == "mark_anchor":
        if not cell:
            return ToolResult.failure("无法确定目标单元，请提供 cell。")
        kind = str(args.get("kind") or "waypoint_region").strip()
        if kind not in ("waypoint_region", "bend_region", "corridor"):
            return ToolResult.failure("kind 必须是 waypoint_region / bend_region / corridor")
        bb = args.get("bbox_um")
        center = args.get("center_um")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            l, b, r, t = [snap_um(float(v), ctx.dbu) for v in bb]
            cx, cy = snap_um((l + r) * 0.5, ctx.dbu), snap_um((b + t) * 0.5, ctx.dbu)
            w_um, h_um = max(ctx.dbu * 2, round(abs(r - l), 6)), max(ctx.dbu * 2, round(abs(t - b), 6))
            bbox_out = [min(l, r), min(b, t), max(l, r), max(b, t)]
        elif isinstance(center, (list, tuple)) and len(center) >= 2:
            cx, cy = snap_um(float(center[0]), ctx.dbu), snap_um(float(center[1]), ctx.dbu)
            w_um = float(args.get("width_um") or 10.0)
            h_um = float(args.get("height_um") or w_um)
            bbox_out = [cx - w_um * 0.5, cy - h_um * 0.5, cx + w_um * 0.5, cy + h_um * 0.5]
        else:
            return ToolResult.failure("mark_anchor 需要 bbox_um=[l, b, r, t] 或 center_um=[x, y]")
        anchor_layer = _format_ld(args.get("anchor_layer") or "999/1", ctx) or "999/1"
        params = {
            "cell": cell,
            "layer": anchor_layer,
            "kind": kind,
            "center_um": [cx, cy],
        }
        if kind == "waypoint_region":
            params["width_um"] = w_um
            params["height_um"] = h_um
        elif kind == "bend_region":
            params["radius_um"] = float(args.get("radius_um") or (min(w_um, h_um) * 0.5))
            if args.get("orientation") is not None:
                params["orientation"] = float(args["orientation"])
        elif kind == "corridor":
            params["width_um"] = float(args.get("width_um") or min(w_um, h_um))
            if args.get("path_points"):
                params["path_points"] = str(args["path_points"])
            else:
                # Derive centerline along the longer axis of bbox_um (relative to center_um)
                if w_um >= h_um:
                    params["path_points"] = "%.4f,0;%.4f,0" % (-w_um * 0.5, w_um * 0.5)
                else:
                    params["path_points"] = "0,%.4f;0,%.4f" % (-h_um * 0.5, h_um * 0.5)
        if args.get("net"):
            params["net"] = str(args["net"])
        if args.get("label"):
            params["label"] = str(args["label"])
        res = ctx.call_klink("anchor.mark", params) or {}
        return ToolResult.success(
            res,
            "已在 %s 添加 %s 路由约束" % (cell, kind),
            writes=1,
            undo_steps=1,
            touched_layers=[anchor_layer],
            written_bboxes=[bbox_out],
        )

    if action == "mark_ports_from_selection":
        if not cell:
            return ToolResult.failure("无法确定目标单元，请提供 cell。")
        sel = ctx.call_klink("selection.get", {"limit": 60}) or {}
        objs = sel.get("objects") if isinstance(sel, dict) else []
        dbu = ctx.dbu or 0.001
        boxes: list[tuple[list[float], str]] = []
        for obj in objs or []:
            if not isinstance(obj, dict):
                continue
            sh = obj.get("shape") if isinstance(obj.get("shape"), dict) else {}
            bb = obj.get("bbox_um") or sh.get("bbox_um")
            if not (isinstance(bb, (list, tuple)) and len(bb) == 4):
                bbd = obj.get("bbox_dbu") or sh.get("bbox_dbu")
                if isinstance(bbd, (list, tuple)) and len(bbd) == 4:
                    bb = [round(float(v) * dbu, 6) for v in bbd]
            if not (isinstance(bb, (list, tuple)) and len(bb) == 4):
                continue
            raw_ly = obj.get("layer") or sh.get("layer") or ""
            if isinstance(raw_ly, int):
                raw_ly = "%d/%d" % (raw_ly, int(obj.get("datatype", sh.get("datatype", 0))))
            boxes.append(([float(v) for v in bb], str(raw_ly or "")))
        if not boxes:
            return ToolResult.failure("当前画布没有选中的图形/焊盘，请先在 KLayout 中选中目标焊盘再提取端口。")

        edge_pref = str(args.get("edge") or "auto").strip().lower()
        port_layer = _format_ld(args.get("port_layer") or "999/99", ctx) or "999/99"
        default_target = _format_ld(args.get("target_layer") or args.get("route_layer"), ctx) or ""
        net_base = str(args.get("net") or "NET1")
        prefix = str(args.get("name_prefix") or "P")
        explicit_w = float(args["width_um"]) if args.get("width_um") else None

        # Compute centroid of all selected pads to pick inward-facing edges automatically in `auto` mode
        all_cx = sum((b[0] + b[2]) * 0.5 for b, _ in boxes) / len(boxes)
        all_cy = sum((b[1] + b[3]) * 0.5 for b, _ in boxes) / len(boxes)

        items: list[dict[str, Any]] = []
        for idx, (bb, ly_hint) in enumerate(boxes):
            l, b, r, t = bb
            cx, cy = (l + r) * 0.5, (b + t) * 0.5
            w_pad, h_pad = max(dbu, r - l), max(dbu, t - b)
            edge = edge_pref
            if edge == "auto":
                dx, dy = all_cx - cx, all_cy - cy
                if len(boxes) == 1 or (abs(dx) < 1e-6 and abs(dy) < 1e-6):
                    edge = "center"
                elif abs(dx) >= abs(dy):
                    edge = "east" if dx > 0 else "west"
                else:
                    edge = "north" if dy > 0 else "south"
            if edge == "east":
                px, py, ori, auto_w = r, cy, 0.0, min(h_pad * 0.5, max(1.0, h_pad * 0.3))
            elif edge == "west":
                px, py, ori, auto_w = l, cy, 180.0, min(h_pad * 0.5, max(1.0, h_pad * 0.3))
            elif edge == "north":
                px, py, ori, auto_w = cx, t, 90.0, min(w_pad * 0.5, max(1.0, w_pad * 0.3))
            elif edge == "south":
                px, py, ori, auto_w = cx, b, 270.0, min(w_pad * 0.5, max(1.0, w_pad * 0.3))
            else:
                px, py, ori, auto_w = cx, cy, 0.0, min(w_pad, h_pad) * 0.4
            w_use = snap_um(explicit_w if explicit_w is not None else max(dbu * 2, auto_w), dbu)
            it: dict[str, Any] = {
                "name": "%s%d" % (prefix, idx + 1),
                "net": net_base if len(boxes) <= 2 else ("%s_%d" % (net_base, (idx // 2) + 1)),
                "center_um": [snap_um(px, dbu), snap_um(py, dbu)],
                "width_um": w_use,
                "orientation": ori,
            }
            tgt = default_target or _format_ld(ly_hint, ctx)
            if tgt:
                it["target_layer"] = tgt
            items.append(it)

        res = ctx.call_klink("port.mark_many", {"cell": cell, "layer": port_layer, "items": items}) or {}
        return ToolResult.success(
            {"ok": True, "extracted_count": len(items), "ports": items, "result": res},
            "已从画布选区自动提取并标注 %d 个端口（%s，层 %s）" % (len(items), edge_pref, port_layer),
            writes=len(items),
            undo_steps=1,
            touched_layers=[port_layer],
        )

    if action == "add_ruler":
        pts = args.get("points_um")
        if not isinstance(pts, list) or len(pts) < 2:
            return ToolResult.failure("add_ruler 需要至少 2 个点的 points_um=[[x1,y1],[x2,y2]]")
        p_in: dict[str, Any] = {"points_um": [[float(p[0]), float(p[1])] for p in pts]}
        if args.get("text"):
            p_in["fmt"] = str(args["text"])
        if args.get("style"):
            p_in["style"] = str(args["style"])
        res = ctx.call_klink("annotation.insert", p_in) or {}
        return ToolResult.success(res, "已在画布添加测量标尺")

    if action == "list_rulers":
        res = ctx.call_klink("annotation.list", {}) or {}
        cnt = len(res.get("rulers") or []) if isinstance(res, dict) else 0
        return ToolResult.success(res, "当前视图共有 %d 条标尺" % cnt)

    if action == "clear_rulers":
        res = ctx.call_klink("annotation.clear", {"confirm": True}) or {}
        return ToolResult.success(res, "已清除视图标尺")

    if action == "unmark_ports":
        if not cell:
            return ToolResult.failure("无法确定目标单元，请提供 cell。")
        names = args.get("names")
        if isinstance(names, list) and names:
            results = []
            deleted = 0
            for n in names:
                r = ctx.call_klink("port.unmark", {"cell": cell, "name": str(n)}) or {}
                results.append(r)
                if isinstance(r, dict) and r.get("deleted"):
                    deleted += 1
            return ToolResult.success(
                {"cell": cell, "deleted": deleted, "results": results},
                "已移除 %d 个指定端口标记" % deleted,
                undo_steps=deleted,
            )
        res = ctx.call_klink("port.delete_all", {"cell": cell}) or {}
        cnt = int(res.get("deleted_instances") or 0) if isinstance(res, dict) else 0
        return ToolResult.success(res, "已清空 %s 全部 %d 个端口标记" % (cell, cnt), undo_steps=1 if cnt > 0 else 0)

    return ToolResult.failure("不支持的 action: %s" % action)


def _preview_route_auto(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    strategy = str(args.get("strategy") or "obstacle_avoid")
    try:
        rl = _format_ld(args.get("route_layer"), ctx) if args.get("route_layer") else "按端口层"
        obs = _resolve_layer_list(args.get("obstacle_layers"), ctx)
    except ValueError as exc:
        return {"summary": "布线图层参数有误：%s" % exc, "affected_cell": cell}
    return {
        "summary": "在 %s 运行 %s 自动布线（目标层：%s，避障层：%s）"
        % (cell, strategy, rl, ", ".join(obs) if obs else "自动推导"),
        "affected_cell": cell,
    }


def _handle_route_auto(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Unified intent-driven router dispatching to battle-tested klink.routing backends."""
    ctx.refresh_layout_meta()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元，请先打开版图或指定 cell。")

    strategy = str(args.get("strategy") or "obstacle_avoid").strip().lower()
    angle_mode = str(args.get("angle_mode") or "manhattan").strip().lower()
    if angle_mode not in ("manhattan", "fortyfive", "any"):
        angle_mode = "manhattan"
    try:
        port_layer = _format_ld(args.get("port_layer") or "999/99", ctx) or "999/99"
        anchor_layer = _format_ld(args.get("anchor_layer") or "999/1", ctx) or "999/1"
        route_layer = _format_ld(args.get("route_layer"), ctx) if args.get("route_layer") else ""
        spacing_um = float(args.get("spacing_um") or args.get("separation_um") or 5.0)
        clear_existing = bool(args.get("clear", False))
        obstacle_layers = _resolve_layer_list(args.get("obstacle_layers"), ctx)
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    if not obstacle_layers and route_layer and not bool(args.get("allow_no_obstacles", False)):
        obstacle_layers = [route_layer]

    client = _KlinkClientShim(ctx)
    backend_used = ""
    raw_result: Any = None
    extra_meta: dict[str, Any] = {}

    try:
        if strategy == "obstacle_avoid":
            extra_clear = float(args.get("extra_clearance_um") or 0.0)
            if extra_clear > 0:
                from klink.routing.backends.geometric.damped import route_damped_segment_cell

                backend_used = "klink.routing.damped_segment"
                raw_result = route_damped_segment_cell(
                    client,
                    cell,
                    port_layer=port_layer,
                    anchor_layer=anchor_layer,
                    spacing_um=spacing_um,
                    angle_mode=angle_mode,
                    damping_distance_um=extra_clear,
                    clear=clear_existing,
                    obstacle_layers=obstacle_layers,
                )
            elif bool(args.get("continuous_taper", False)):
                from klink.routing.backends.geometric.tapered import route_tapered_polygon_cell

                backend_used = "klink.routing.tapered_polygon"
                raw_result = route_tapered_polygon_cell(
                    client,
                    cell,
                    port_layer=port_layer,
                    anchor_layer=anchor_layer,
                    route_layer=route_layer or None,
                    spacing_um=spacing_um,
                    angle_mode=angle_mode,
                    clear=clear_existing,
                    obstacle_layers=obstacle_layers,
                )
            else:
                from klink.routing.backends.geometric.tapered_segments import route_tapered_hybrid_cell

                backend_used = "klink.routing.tapered_hybrid"
                raw_result = route_tapered_hybrid_cell(
                    client,
                    cell,
                    port_layer=port_layer,
                    anchor_layer=anchor_layer,
                    spacing_um=spacing_um,
                    angle_mode=angle_mode,
                    clear=clear_existing,
                    obstacle_layers=obstacle_layers,
                )

        elif strategy == "global_channel":
            from klink.routing.backends.geometric.global_channel import route_global_channel_cell

            backend_used = "klink.routing.global_channel"
            raw_result = route_global_channel_cell(
                client,
                cell,
                port_layer=port_layer,
                anchor_layer=anchor_layer,
                spacing_um=spacing_um,
                angle_mode=angle_mode,
                safe_distance_um=float(args.get("extra_clearance_um") or 0.0),
                clear=clear_existing,
                obstacle_layers=obstacle_layers,
            )

        elif strategy == "steiner":
            from klink.routing.backends.geometric.steiner import route_steiner_cell

            backend_used = "klink.routing.steiner"
            raw_result = route_steiner_cell(
                client,
                cell,
                port_layer=port_layer,
                anchor_layer=anchor_layer,
                route_layer=route_layer or None,
                root_ports=args.get("root_ports") if isinstance(args.get("root_ports"), dict) else None,
                clear=clear_existing,
                obstacle_layers=obstacle_layers,
            )

        elif strategy == "multilayer_via":
            # Strictly require explicit or tech-profile-declared layers — NEVER silently use dummy defaults!
            bridge_layer = _format_ld(args.get("bridge_layer"), ctx) if args.get("bridge_layer") else ""
            via_layer = _format_ld(args.get("via_layer"), ctx) if args.get("via_layer") else ""
            if not (route_layer and bridge_layer and via_layer):
                stack = (ctx.tech_profile or {}).get("stack") if isinstance(ctx.tech_profile, dict) else {}
                vias = stack.get("vias") if isinstance(stack, dict) else []
                if isinstance(vias, list) and vias and isinstance(vias[0], dict):
                    route_layer = route_layer or str(vias[0].get("from") or "")
                    bridge_layer = bridge_layer or str(vias[0].get("to") or "")
                    via_layer = via_layer or str(vias[0].get("via_layer") or "")
            if not (route_layer and bridge_layer and via_layer):
                return ToolResult.failure(
                    "multilayer_via 跨层绕障必须明确提供 route_layer、bridge_layer 和 via_layer（或先通过 tech_inspect 加载工艺栈），严禁猜测过孔层。"
                )
            from klink.routing.backends.geometric.multilayer import route_multilayer_escape_cell

            backend_used = "klink.routing.multilayer_escape"
            raw_result = route_multilayer_escape_cell(
                client,
                cell,
                port_layer=port_layer,
                route_layer=route_layer,
                bridge_layer=bridge_layer,
                via_layer=via_layer,
                spacing_um=spacing_um,
                clear=clear_existing,
                obstacle_layers=obstacle_layers,
            )
            extra_meta["layers"] = [route_layer, bridge_layer, via_layer]

        elif strategy == "fanout_bundle":
            if not route_layer:
                return ToolResult.failure("fanout_bundle 必须指定目标布线层 route_layer（如 '11/0' 或物理层名 'M1'）。")
            pairs = args.get("pairs")
            length_match = bool(args.get("length_match", False))
            if isinstance(pairs, list) and pairs:
                # Direct coordinate-pair deterministic bundle: ALWAYS read obstacle_layers and verify width-expanded metal!
                width_um = float(args.get("width_um") or args.get("route_width_um") or 2.0)
                obs_bboxes: list[list[float]] = []
                for obs_ld in obstacle_layers:
                    try:
                        sq = ctx.call_klink("shape.query", {"cell": cell, "layers": [obs_ld], "limit": 500}, 6.0) or {}
                    except Exception:
                        return ToolResult.failure("无法查询障碍层 %s，拒绝盲目布线。" % obs_ld)
                    for sh in sq.get("shapes") or []:
                        if not isinstance(sh, dict):
                            continue
                        bb = sh.get("bbox_um")
                        if not (isinstance(bb, (list, tuple)) and len(bb) == 4):
                            bd = sh.get("bbox_dbu")
                            if isinstance(bd, (list, tuple)) and len(bd) == 4:
                                bb = [float(v) * float(ctx.dbu or 0.001) for v in bd]
                        if isinstance(bb, (list, tuple)) and len(bb) == 4:
                            obs_bboxes.append([float(v) for v in bb])

                plan = compute_length_matched_manhattan_bundle(
                    pairs,
                    width_um=width_um,
                    separation_um=spacing_um,
                    dbu=ctx.dbu,
                    length_match=length_match,
                    target_length_um=float(args["target_length_um"]) if args.get("target_length_um") else None,
                    obstacles_um=obs_bboxes,
                    allow_crossing=bool(args.get("allow_crossing", False)),
                )
                l_num, d_num = resolve_layer_spec(route_layer, ctx=ctx)
                backend_used = "deterministic_manhattan_bundle"
                if not plan.get("ok"):
                    # Fail-closed BEFORE mutating KLayout: never commit shorted, colliding, or unmet-length metal!
                    pre_audit = audit_routing_result(plan)
                    reason = "；".join(pre_audit["warnings"]) or "布线几何约束未满足"
                    return ToolResult(
                        ok=False,
                        model_text=__import__("json").dumps(
                            {
                                "ok": False,
                                "cell": cell,
                                "strategy": strategy,
                                "backend": backend_used,
                                "committed": False,
                                "audit": pre_audit,
                                "plan": plan,
                            },
                            ensure_ascii=False,
                        ),
                        ui_summary="直接坐标扇出布线未通过几何核验（未写入版图）：%s" % reason,
                        verify_status="failed",
                        verify_summary=reason,
                    )

                items = [
                    {
                        "kind": "path",
                        "layer": l_num,
                        "datatype": d_num,
                        "points_um": r["points_um"],
                        "width_um": snap_um(width_um, ctx.dbu),
                        "round_ends": False,
                    }
                    for r in plan["routes"]
                ]
                ctx.call_klink("layer.ensure", {"layer": l_num, "datatype": d_num})
                ctx.call_klink("shape.insert_many", {"cell": cell, "items": items})
                # Independent post-write 1-to-1 geometric readback verification on `route_layer`
                post_shapes: Optional[list[dict[str, Any]]] = None
                try:
                    sq_post = ctx.call_klink("shape.query", {"cell": cell, "layers": [route_layer], "limit": 500}, 6.0) or {}
                    if isinstance(sq_post, dict) and isinstance(sq_post.get("shapes"), list):
                        post_shapes = sq_post["shapes"]
                except Exception:
                    post_shapes = None
                post_readback = _verify_post_write_routes(
                    plan["routes"],
                    width_um=snap_um(width_um, ctx.dbu),
                    route_layer_ld=(l_num, d_num),
                    readback_shapes=post_shapes,
                    dbu=float(ctx.dbu or 0.001),
                )
                extra_meta["planning_verified"] = True
                extra_meta["post_write_readback"] = post_readback
                if post_readback["status"] == "mismatch":
                    plan = dict(plan)
                    plan["ok"] = False
                    plan["error"] = post_readback["reason"]
                raw_result = {
                    "ok": bool(plan.get("ok", True)),
                    "route_count": len(items),
                    "planning_verified": True,
                    "post_write_readback": post_readback,
                    **plan,
                }
            elif _gdsfactory_available():
                from klink.routing.backends.gdsfactory.gdsfactory_ports import route_gdsfactory_ports

                gf_router = str(args.get("gf_router") or "electrical").strip().lower()
                if gf_router not in ("bundle", "electrical", "sbend", "all_angle", "single", "dubins"):
                    gf_router = "bundle"
                gf_kwargs: dict[str, Any] = {
                    "separation_um": spacing_um,
                    "collision_check_layers": obstacle_layers or None,
                }
                if args.get("width_um") or args.get("route_width_um"):
                    gf_kwargs["route_width_um"] = float(args.get("width_um") or args.get("route_width_um"))
                if args.get("radius_um") is not None:
                    gf_kwargs["radius_um"] = float(args["radius_um"])
                if length_match:
                    gf_router = "bundle"
                    plm = args.get("path_length_match")
                    gf_kwargs["path_length_match"] = plm if isinstance(plm, dict) else {"extra_length": 0.0, "nb_loops": 1}
                gf_kwargs = {k: v for k, v in gf_kwargs.items() if v is not None}
                backend_used = "klink.routing.gdsfactory(%s)" % gf_router
                raw_result = route_gdsfactory_ports(
                    client,
                    cell,
                    port_layer=port_layer,
                    route_layer=route_layer,
                    router=gf_router,
                    clear=clear_existing,
                    allow_crossing=bool(args.get("allow_crossing", False)),
                    **gf_kwargs,
                )
            else:
                # Graceful fallback when gdsfactory is not installed on external user's machine
                from klink.routing.backends.geometric.global_channel import route_global_channel_cell

                backend_used = "klink.routing.global_channel(fallback_no_gdsfactory)"
                raw_result = route_global_channel_cell(
                    client,
                    cell,
                    port_layer=port_layer,
                    anchor_layer=anchor_layer,
                    spacing_um=spacing_um,
                    angle_mode=angle_mode,
                    clear=clear_existing,
                    obstacle_layers=obstacle_layers,
                )
                extra_meta["fallback_note"] = "当前环境未安装 gdsfactory，已自动降级为 klink 原生 global_channel 避障布线。"
        else:
            return ToolResult.failure("不支持的布线策略 '%s'，可选：obstacle_avoid / fanout_bundle / steiner / global_channel / multilayer_via" % strategy)
    except Exception as exc:
        return ToolResult.failure("自动布线失败（%s）：%s" % (backend_used or strategy, exc))

    audit = audit_routing_result(raw_result)
    touched = extra_meta.get("layers") or ([route_layer] if route_layer else [])
    route_count = 0
    if isinstance(raw_result, dict):
        route_count = int(raw_result.get("route_count") or raw_result.get("routed_count") or raw_result.get("count") or 0)
        if route_count == 0 and isinstance(raw_result.get("groups"), list):
            route_count = sum(int(g.get("route_count") or 0) for g in raw_result["groups"] if isinstance(g, dict))

    payload = {
        "ok": audit["clean"],
        "cell": cell,
        "strategy": strategy,
        "backend": backend_used,
        "route_count": route_count,
        "obstacle_layers": obstacle_layers,
        "audit": audit,
        "result": raw_result,
        **({k: v for k, v in extra_meta.items() if k != "layers"}),
    }
    if not audit["clean"]:
        rb = extra_meta.get("post_write_readback") if isinstance(extra_meta.get("post_write_readback"), dict) else None
        is_rb_mismatch = bool(rb and rb.get("status") == "mismatch")
        summary = "布线存在告警（%s）：%s" % (backend_used, "；".join(audit["warnings"]))
        return ToolResult.success(
            payload,
            summary,
            writes=max(0, route_count),
            undo_steps=1 if route_count > 0 else 0,
            touched_layers=touched,
            verify_status="failed" if is_rb_mismatch else "warning",
            verify_summary=summary,
        )

    rb = extra_meta.get("post_write_readback") if isinstance(extra_meta.get("post_write_readback"), dict) else None
    if rb and rb.get("status") == "unverified":
        summary = "布线规划已通过并提交（%s，%d 条路径），但写后回读未核实" % (backend_used, route_count)
        return ToolResult.success(
            payload,
            summary,
            writes=max(1, route_count),
            undo_steps=1,
            touched_layers=touched,
            verify_status="incomplete",
            verify_summary=summary,
        )

    summary = "自动布线完成（%s，%d 条路径，0 障碍碰撞）" % (backend_used, route_count)
    return ToolResult.success(
        payload,
        summary,
        writes=max(1, route_count),
        undo_steps=1,
        touched_layers=touched,
        verify_status="passed",
        verify_summary=summary,
    )


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="port_anchor_manage",
            title="统一管理路由端口、选区提端口、走廊与标尺量距",
            description=(
                "一站式路由前期与量测工具：批量原子标注端口（mark_ports）、从画布当前选中的焊盘/图形一键提取面向端口（mark_ports_from_selection）、"
                "添加必经走廊/转向区约束（mark_anchor）、查询或移除端口/锚点（list_ports / unmark_ports / list_anchors）、"
                "从种子点自动量取可见层最近边间隙（measure_gap），以及添加/查看/清除视图标尺（add_ruler / list_rulers / clear_rulers）。"
            ),
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "mark_ports",
                            "mark_ports_from_selection",
                            "list_ports",
                            "unmark_ports",
                            "mark_anchor",
                            "list_anchors",
                            "measure_gap",
                            "add_ruler",
                            "list_rulers",
                            "clear_rulers",
                        ],
                    },
                    "cell": {"type": "string"},
                    "port_layer": {"type": "string", "default": "999/99"},
                    "anchor_layer": {"type": "string", "default": "999/1"},
                    "target_layer": {"type": "string", "description": "布线金属层 'L/D' 或物理层名（如 'M1'）"},
                    "edge": {"type": "string", "enum": ["auto", "east", "west", "north", "south", "center"], "default": "auto"},
                    "name_prefix": {"type": "string", "default": "P"},
                    "width_um": {"type": "number"},
                    "ports": {
                        "type": "array",
                        "description": "mark_ports 列表：[{name, net, center_um:[x,y], width_um, orientation, target_layer}]",
                        "items": {"type": "object"},
                    },
                    "kind": {"type": "string", "enum": ["waypoint_region", "bend_region", "corridor"]},
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "net": {"type": "string"},
                    "label": {"type": "string"},
                    "names": {"type": "array", "items": {"type": "string"}},
                    "seed_point_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "angle_constraint": {"type": "string", "enum": ["any", "horizontal", "vertical", "ortho", "diagonal"], "default": "any"},
                    "points_um": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "text": {"type": "string"},
                    "style": {"type": "string"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=_port_anchor_risk,
            handler=_handle_port_anchor_manage,
        )
    )
    registry.register(
        ToolDef(
            name="route_auto",
            title="智能避障 / 多层 / 等长自动布线",
            description=(
                "调用 klink 成熟多策略路由引擎进行避障自动布线，支持：obstacle_avoid（单层曼哈顿/45°避障，支持 extra_clearance_um 软避让）、"
                "fanout_bundle（并行河道扇出 + 可选 length_match 等长绕线，支持端口模式或直接传 pairs 坐标对）、"
                "steiner（>2 端口多端互联）、global_channel（多走廊容量均衡）、multilayer_via（需明确 route/bridge/via 三层）。"
                "自动执行障碍碰撞与同层重叠后验审计，绝不静默输出穿墙线。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "strategy": {
                        "type": "string",
                        "enum": ["obstacle_avoid", "fanout_bundle", "steiner", "global_channel", "multilayer_via"],
                        "default": "obstacle_avoid",
                    },
                    "angle_mode": {"type": "string", "enum": ["manhattan", "fortyfive", "any"], "default": "manhattan"},
                    "route_layer": {"type": "string", "description": "布线层 'L/D' 或物理层名（如 'M1'）"},
                    "bridge_layer": {"type": "string", "description": "multilayer_via 专用：跨层桥接层"},
                    "via_layer": {"type": "string", "description": "multilayer_via 专用：过孔层"},
                    "obstacle_layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "必须避让的障碍/Keepout 图层列表（支持物理层名）",
                    },
                    "spacing_um": {"type": "number", "default": 5.0},
                    "width_um": {"type": "number", "description": "线宽 µm（fanout_bundle 常用）"},
                    "extra_clearance_um": {"type": "number", "description": "obstacle_avoid 额外防贴边缓冲距离 µm"},
                    "length_match": {"type": "boolean", "default": False, "description": "fanout_bundle 开启等长绕线"},
                    "target_length_um": {"type": "number"},
                    "pairs": {
                        "type": "array",
                        "description": "可选：fanout_bundle 直接按起终点坐标对布线 [{net, start_um:[x,y], end_um:[x,y]}]",
                        "items": {"type": "object"},
                    },
                    "port_layer": {"type": "string", "default": "999/99"},
                    "anchor_layer": {"type": "string", "default": "999/1"},
                    "clear": {"type": "boolean", "default": False},
                    "allow_no_obstacles": {"type": "boolean", "default": False},
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_route_auto,
            preview=_preview_route_auto,
        )
    )
