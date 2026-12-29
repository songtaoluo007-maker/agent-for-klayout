"""Lightweight physical connectivity & open/short tracer (`net_trace`, v5.1).

Performs exact 2D geometric contact BFS across single-layer or multi-layer
conductor + via stacks queried from KLayout via `shape.query`:
- Resolves boxes, polygons, and segmented paths (eliminating L-bend bbox false shorts)
- Supports start-to-end connectivity check (`connected: True/False`), forbidden-net
  short detection (`short_detected: True/False`), exact open-break gap localization,
  and non-destructive canvas highlighting of the traced conductive network.
"""

from __future__ import annotations

from collections import deque
import math
from typing import Any, Optional

from ..events import RISK_READ
from .registry import (
    ToolContext,
    ToolDef,
    ToolRegistry,
    ToolResult,
    resolve_layer_spec,
    union_bboxes,
)

Point = tuple[float, float]
Poly = list[Point]


# --- Exact 2D Geometry Helpers ---


def _bbox_overlap(a: list[float], b: list[float], tol: float = 1e-4) -> bool:
    return not (
        a[2] + tol < b[0]
        or b[2] + tol < a[0]
        or a[3] + tol < b[1]
        or b[3] + tol < a[1]
    )


def _point_in_bbox(pt: Point, bb: list[float], tol: float = 1e-4) -> bool:
    return (bb[0] - tol <= pt[0] <= bb[2] + tol) and (bb[1] - tol <= pt[1] <= bb[3] + tol)


def _dist_point_to_segment(pt: Point, a: Point, b: Point) -> float:
    px, py = pt
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_touch(a1: Point, a2: Point, b1: Point, b2: Point, tol: float = 1e-4) -> bool:
    # Fast segment AABB reject
    if (
        max(a1[0], a2[0]) + tol < min(b1[0], b2[0])
        or max(b1[0], b2[0]) + tol < min(a1[0], a2[0])
        or max(a1[1], a2[1]) + tol < min(b1[1], b2[1])
        or max(b1[1], b2[1]) + tol < min(a1[1], a2[1])
    ):
        return False
    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if (o1 * o2 < 0.0) and (o3 * o4 < 0.0):
        return True
    # Endpoint-to-segment distance covers collinear, T-junction, and near-tolerance touching
    return (
        _dist_point_to_segment(a1, b1, b2) <= tol
        or _dist_point_to_segment(a2, b1, b2) <= tol
        or _dist_point_to_segment(b1, a1, a2) <= tol
        or _dist_point_to_segment(b2, a1, a2) <= tol
    )


def _point_in_poly(pt: Point, poly: Poly, tol: float = 1e-4) -> bool:
    n = len(poly)
    if n < 3:
        return False
    px, py = pt
    inside = False
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        if _dist_point_to_segment(pt, a, b) <= tol:
            return True
        if (a[1] > py) != (b[1] > py):
            x_int = a[0] + (py - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if px < x_int:
                inside = not inside
    return inside


def _polys_touch(p1: Poly, p2: Poly, tol: float = 1e-4) -> bool:
    n1, n2 = len(p1), len(p2)
    if n1 < 3 or n2 < 3:
        return False
    for v in p1:
        if _point_in_poly(v, p2, tol):
            return True
    for v in p2:
        if _point_in_poly(v, p1, tol):
            return True
    for i in range(n1):
        a1, a2 = p1[i], p1[(i + 1) % n1]
        for j in range(n2):
            b1, b2 = p2[j], p2[(j + 1) % n2]
            if _segments_touch(a1, a2, b1, b2, tol):
                return True
    return False


def _box_poly(bb: list[float]) -> Poly:
    l, b, r, t = float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])
    return [(l, b), (r, b), (r, t), (l, t)]


def _path_to_polys(pts: list[Point], width: float) -> list[Poly]:
    hw = max(1e-4, float(width) / 2.0)
    polys: list[Poly] = []
    if len(pts) == 1:
        x, y = pts[0]
        return [_box_poly([x - hw, y - hw, x + hw, y + hw])]
    for i in range(len(pts) - 1):
        (x1, y1), (x2, y2) = pts[i], pts[i + 1]
        dx, dy = x2 - x1, y2 - y1
        seg_len = math.hypot(dx, dy)
        if seg_len <= 1e-9:
            polys.append(_box_poly([x1 - hw, y1 - hw, x1 + hw, y1 + hw]))
            continue
        nx, ny = -dy / seg_len * hw, dx / seg_len * hw
        # Flush endpoints on outer ends; interior joints are bridged cleanly by joint squares below
        polys.append(
            [
                (x1 + nx, y1 + ny),
                (x2 + nx, y2 + ny),
                (x2 - nx, y2 - ny),
                (x1 - nx, y1 - ny),
            ]
        )
        if 0 < i < len(pts) - 1:
            polys.append(_box_poly([x1 - hw, y1 - hw, x1 + hw, y1 + hw]))
    return polys


def _extract_shape_geom(sh: dict[str, Any], layer_ld: str, dbu: float) -> Optional[dict[str, Any]]:
    """Normalize a klink `shape.query` dict into exact polygons + AABB in microns."""
    stype = str(sh.get("type") or sh.get("kind") or "box").lower()
    if stype == "text":
        return None
    bb_um: Optional[list[float]] = None
    if isinstance(sh.get("bbox_um"), (list, tuple)) and len(sh["bbox_um"]) == 4:
        bb_um = [float(v) for v in sh["bbox_um"]]
    elif isinstance(sh.get("bbox_dbu"), (list, tuple)) and len(sh["bbox_dbu"]) == 4:
        bb_um = [float(v) * dbu for v in sh["bbox_dbu"]]

    polys: list[Poly] = []
    is_box = False

    if stype == "box":
        if not bb_um:
            return None
        polys = [_box_poly(bb_um)]
        is_box = True
    elif stype == "path":
        raw_pts = sh.get("points_um")
        if isinstance(raw_pts, list) and raw_pts:
            pts = [(float(p[0]), float(p[1])) for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
        else:
            raw_dbu = sh.get("points_dbu") or []
            pts = [(float(p[0]) * dbu, float(p[1]) * dbu) for p in raw_dbu if isinstance(p, (list, tuple)) and len(p) >= 2]
        w_um = float(sh.get("width_um") or 0.0)
        if w_um <= 0.0 and sh.get("width_dbu") is not None:
            w_um = float(sh["width_dbu"]) * dbu
        if pts and w_um > 0.0:
            polys = _path_to_polys(pts, w_um)
            if not bb_um:
                xs = [v[0] for poly in polys for v in poly]
                ys = [v[1] for poly in polys for v in poly]
                bb_um = [min(xs), min(ys), max(xs), max(ys)]
        elif bb_um:
            polys = [_box_poly(bb_um)]
            is_box = True
    elif stype == "polygon":
        raw_pts = sh.get("points_um")
        if isinstance(raw_pts, list) and len(raw_pts) >= 3:
            pts = [(float(p[0]), float(p[1])) for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
        else:
            raw_dbu = sh.get("points_dbu") or []
            pts = [(float(p[0]) * dbu, float(p[1]) * dbu) for p in raw_dbu if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) >= 3:
            polys = [pts]
            if not bb_um:
                bb_um = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
        elif bb_um:
            polys = [_box_poly(bb_um)]
            is_box = True
    else:
        if not bb_um:
            return None
        polys = [_box_poly(bb_um)]
        is_box = True

    if not bb_um or not polys:
        return None
    return {
        "layer": layer_ld,
        "type": stype,
        "bbox_um": [round(v, 5) for v in bb_um],
        "polys": polys,
        "is_box": is_box,
    }


def _shapes_touch(a: dict[str, Any], b: dict[str, Any], tol: float = 1e-4) -> bool:
    if not _bbox_overlap(a["bbox_um"], b["bbox_um"], tol):
        return False
    if a["is_box"] and b["is_box"]:
        return True
    for pa in a["polys"]:
        for pb in b["polys"]:
            if _polys_touch(pa, pb, tol):
                return True
    return False


def _point_touches_shape(pt: Point, sh: dict[str, Any], tol: float = 1e-4) -> bool:
    if not _point_in_bbox(pt, sh["bbox_um"], tol):
        return False
    if sh["is_box"]:
        return True
    for poly in sh["polys"]:
        if _point_in_poly(pt, poly, tol):
            return True
    return False


def _bbox_gap_and_mid(a: list[float], b: list[float]) -> tuple[float, list[float]]:
    dx = max(0.0, b[0] - a[2], a[0] - b[2])
    dy = max(0.0, b[1] - a[3], a[1] - b[3])
    gap = math.hypot(dx, dy)
    # Closest box representing the gap region
    x_l = min(a[2], b[2]) if dx > 0 else max(a[0], b[0])
    x_r = max(a[0], b[0]) if dx > 0 else min(a[2], b[2])
    y_b = min(a[3], b[3]) if dy > 0 else max(a[1], b[1])
    y_t = max(a[1], b[1]) if dy > 0 else min(a[3], b[3])
    if x_r < x_l:
        x_l, x_r = x_r, x_l
    if y_t < y_b:
        y_b, y_t = y_t, y_b
    pad = max(0.5, gap * 0.25)
    return round(gap, 4), [round(x_l - pad, 4), round(y_b - pad, 4), round(x_r + pad, 4), round(y_t + pad, 4)]


# --- Core BFS Connectivity Engine ---


def trace_connectivity(
    nodes: list[dict[str, Any]],
    *,
    vias: list[dict[str, str]],
    start_indices: list[int],
    tol_um: float = 1e-4,
) -> dict[str, Any]:
    """Run exact multi-layer physical BFS across conductor shapes and via bridges."""
    # Map via_layer -> list of (bottom_ld, top_ld)
    via_links: dict[str, list[tuple[str, str]]] = {}
    via_layers: set[str] = set()
    for v in vias:
        vl = str(v.get("layer") or "").strip()
        bl = str(v.get("bottom") or "").strip()
        tl = str(v.get("top") or "").strip()
        if vl and bl and tl:
            via_layers.add(vl)
            via_links.setdefault(vl, []).append((bl, tl))

    by_layer: dict[str, list[int]] = {}
    for idx, nd in enumerate(nodes):
        by_layer.setdefault(nd["layer"], []).append(idx)

    # Pre-index which other layers each layer can connect to
    adj_layers: dict[str, set[str]] = {}
    for ly in by_layer:
        adj_layers.setdefault(ly, set()).add(ly)
    for vl, pairs in via_links.items():
        for bl, tl in pairs:
            adj_layers.setdefault(vl, set()).update((bl, tl))
            adj_layers.setdefault(bl, set()).add(vl)
            adj_layers.setdefault(tl, set()).add(vl)

    visited: set[int] = set(start_indices)
    parent: dict[int, Optional[int]] = {i: None for i in start_indices}
    q: deque[int] = deque(start_indices)
    via_transitions = 0

    while q:
        cur = q.popleft()
        cur_nd = nodes[cur]
        cur_ly = cur_nd["layer"]
        for cand_ly in adj_layers.get(cur_ly, ()):
            for nxt in by_layer.get(cand_ly, ()):
                if nxt in visited:
                    continue
                if _shapes_touch(cur_nd, nodes[nxt], tol=tol_um):
                    visited.add(nxt)
                    parent[nxt] = cur
                    if cur_ly != cand_ly and (cur_ly in via_layers or cand_ly in via_layers):
                        via_transitions += 1
                    q.append(nxt)

    layers_reached = sorted({nodes[i]["layer"] for i in visited})
    vias_reached = sum(1 for i in visited if nodes[i]["layer"] in via_layers)
    return {
        "visited_indices": sorted(visited),
        "layers_reached": layers_reached,
        "via_count": vias_reached,
        "via_transitions": via_transitions,
        "parent": parent,
    }


def _resolve_stack(args: dict[str, Any], ctx: ToolContext) -> tuple[list[str], list[dict[str, str]]]:
    conductors: list[str] = []
    vias: list[dict[str, str]] = []

    raw_conds = args.get("conductors")
    if isinstance(raw_conds, list) and raw_conds:
        for item in raw_conds:
            l, d = resolve_layer_spec(item, None, ctx=ctx)
            ld = "%d/%d" % (l, d)
            if ld not in conductors:
                conductors.append(ld)

    raw_vias = args.get("vias")
    if isinstance(raw_vias, list) and raw_vias:
        for v in raw_vias:
            if not isinstance(v, dict):
                continue
            vl, vd = resolve_layer_spec(v.get("layer"), None, ctx=ctx)
            bl, bd = resolve_layer_spec(v.get("bottom"), None, ctx=ctx)
            tl, td = resolve_layer_spec(v.get("top"), None, ctx=ctx)
            v_ld, b_ld, t_ld = "%d/%d" % (vl, vd), "%d/%d" % (bl, bd), "%d/%d" % (tl, td)
            vias.append({"layer": v_ld, "bottom": b_ld, "top": t_ld})
            for ld in (b_ld, t_ld):
                if ld not in conductors:
                    conductors.append(ld)

    # Pull from TechStackProfile if omitted
    tp = ctx.tech_profile if isinstance(ctx.tech_profile, dict) else {}
    ss = tp.get("stack_spec") if isinstance(tp.get("stack_spec"), dict) else {}
    if not conductors:
        for c in (tp.get("conductors") or ss.get("conductors") or []):
            ld_raw = c.get("layer") if isinstance(c, dict) else c
            if ld_raw:
                l, d = resolve_layer_spec(ld_raw, None, ctx=ctx)
                ld = "%d/%d" % (l, d)
                if ld not in conductors:
                    conductors.append(ld)
    if not vias:
        for v in (tp.get("vias") or ss.get("vias") or []):
            if isinstance(v, dict) and v.get("layer") and v.get("bottom") and v.get("top"):
                vl, vd = resolve_layer_spec(v["layer"], None, ctx=ctx)
                bl, bd = resolve_layer_spec(v["bottom"], None, ctx=ctx)
                tl, td = resolve_layer_spec(v["top"], None, ctx=ctx)
                v_ld, b_ld, t_ld = "%d/%d" % (vl, vd), "%d/%d" % (bl, bd), "%d/%d" % (tl, td)
                vias.append({"layer": v_ld, "bottom": b_ld, "top": t_ld})
                for ld in (b_ld, t_ld):
                    if ld not in conductors:
                        conductors.append(ld)

    # Fallback: all live layers in layout.info (excluding klink auxiliary 999/* layers)
    if not conductors:
        info = ctx.refresh_layout_meta() or {}
        for ly in info.get("layers") or []:
            if isinstance(ly, dict) and ly.get("layer") is not None:
                l_num = int(ly["layer"])
                d_num = int(ly.get("datatype", 0))
                if l_num >= 0 and l_num != 999:
                    ld = "%d/%d" % (l_num, d_num)
                    if ld not in conductors:
                        conductors.append(ld)
            elif isinstance(ly, str) and "/" in ly and not ly.startswith(("999/", "-1/")):
                if ly not in conductors:
                    conductors.append(ly)

    return conductors, vias


def _parse_point(val: Any) -> Optional[Point]:
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        try:
            return (float(val[0]), float(val[1]))
        except (TypeError, ValueError):
            return None
    return None


def _point_to_shape_dist(pt: Point, node: dict[str, Any]) -> float:
    """Exact Euclidean distance from point to shape metal (0.0 if inside or on boundary)."""
    if _point_touches_shape(pt, node, tol=1e-9):
        return 0.0
    if node.get("is_box"):
        bb = node["bbox_um"]
        dx = max(bb[0] - pt[0], 0.0, pt[0] - bb[2])
        dy = max(bb[1] - pt[1], 0.0, pt[1] - bb[3])
        return math.hypot(dx, dy)
    best = float("inf")
    for poly in node.get("polys") or []:
        n = len(poly)
        if n < 3:
            continue
        for i in range(n):
            d = _dist_point_to_segment(pt, poly[i], poly[(i + 1) % n])
            if d < best:
                best = d
    if math.isfinite(best):
        return best
    bb = node["bbox_um"]
    dx = max(bb[0] - pt[0], 0.0, pt[0] - bb[2])
    dy = max(bb[1] - pt[1], 0.0, pt[1] - bb[3])
    return math.hypot(dx, dy)


def _pick_seed_indices(
    pt: Point,
    nodes: list[dict[str, Any]],
    *,
    layer_filter: str = "",
    pick_tol_um: float = 0.05,
) -> list[int]:
    """Pick shape(s) at `pt` cleanly without bridging open gaps across pick tolerance.

    1) Exact hits (distance <= 1e-9) take strict priority — never pulls in a separated neighbor!
    2) Only if ZERO exact hits exist, allow snapping to the single nearest shape within `pick_tol_um`.
    """
    exact: list[int] = []
    near: list[tuple[float, int]] = []
    for i, nd in enumerate(nodes):
        if layer_filter and nd["layer"] != layer_filter:
            continue
        d = _point_to_shape_dist(pt, nd)
        if d <= 1e-9:
            exact.append(i)
        elif d <= pick_tol_um + 1e-9:
            near.append((d, i))
    if exact:
        return exact
    if not near:
        return []
    near.sort(key=lambda pair: pair[0])
    min_d = near[0][0]
    # Keep only ties at the exact same minimum distance (e.g. stacked layers at the exact same edge)
    return [idx for d, idx in near if abs(d - min_d) <= 1e-9]


def _handle_net_trace(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    info = ctx.refresh_layout_meta()
    if not info or not info.get("has_view"):
        return ToolResult.failure("当前 KLayout 没有打开的版图视图。")
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定待追踪的目标单元。")
    dbu = float(ctx.dbu or 0.001)
    # Strict separation: physical metal-to-metal contact tolerance defaults to 0.0 (exact contact/overlap),
    # NEVER bridging a 1 nm / 20 nm physical open break unless caller explicitly requests tolerance_um > 0!
    raw_tol = args.get("tolerance_um")
    contact_tol_um = max(0.0, float(raw_tol)) if raw_tol is not None else 0.0
    raw_pick = args.get("pick_tolerance_um")
    pick_tol_um = max(0.0, float(raw_pick)) if raw_pick is not None else 0.05

    start_pt = _parse_point(args.get("start_point_um"))
    end_pt = _parse_point(args.get("end_point_um"))
    forbid_pt = _parse_point(args.get("forbid_point_um"))

    # If start_point_um omitted, auto-use the center of currently selected object in KLayout!
    seed_source = "point"
    if start_pt is None:
        try:
            sel = ctx.call_klink("selection.get", {"limit": 10}, 2.5) or {}
            objs = sel.get("objects") or []
            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                sh = obj.get("shape") if isinstance(obj.get("shape"), dict) else {}
                bb = obj.get("bbox_um") or sh.get("bbox_um")
                if not bb:
                    bd = obj.get("bbox_dbu") or sh.get("bbox_dbu")
                    if isinstance(bd, (list, tuple)) and len(bd) == 4:
                        bb = [float(v) * dbu for v in bd]
                if isinstance(bb, (list, tuple)) and len(bb) == 4:
                    start_pt = ((float(bb[0]) + float(bb[2])) / 2.0, (float(bb[1]) + float(bb[3])) / 2.0)
                    seed_source = "selection"
                    break
        except Exception:
            pass
    if start_pt is None:
        return ToolResult.failure("请提供 start_point_um=[x, y]，或在 KLayout 画布中先选中一个起始图形。")

    try:
        conductors, vias = _resolve_stack(args, ctx)
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    if not conductors:
        return ToolResult.failure("未检测到任何可追踪的导体图层，请通过 conductors=['11/0', ...] 指定。")

    all_layers = list(conductors)
    for v in vias:
        if v["layer"] not in all_layers:
            all_layers.append(v["layer"])

    # Determine optional search window
    search_bbox = args.get("search_bbox_um")
    query_bbox_dbu: Optional[list[int]] = None
    if isinstance(search_bbox, (list, tuple)) and len(search_bbox) == 4:
        query_bbox_dbu = [int(round(float(v) / dbu)) for v in search_bbox]

    max_per_layer = max(100, min(3000, int(args.get("max_shapes_per_layer") or 1200)))
    nodes: list[dict[str, Any]] = []
    truncated_layers: list[str] = []

    for ld in all_layers:
        qparams: dict[str, Any] = {
            "cell": cell,
            "layers": [ld],
            "kinds": ["boxes", "paths", "polygons"],
            "limit": max_per_layer,
        }
        if query_bbox_dbu is not None:
            qparams["bbox_dbu"] = query_bbox_dbu
        try:
            raw = ctx.call_klink("shape.query", qparams, 10.0) or {}
        except Exception:
            continue
        if raw.get("truncated"):
            truncated_layers.append(ld)
        for sh in raw.get("shapes") or []:
            if not isinstance(sh, dict):
                continue
            geom = _extract_shape_geom(sh, ld, dbu)
            if geom is not None:
                nodes.append(geom)

    if not nodes:
        return ToolResult.success(
            {
                "ok": True,
                "cell": cell,
                "traced_shape_count": 0,
                "connected": False if end_pt is not None else None,
                "reason": "指定图层中未找到可追踪图形",
            },
            "单元 %s 的指定导体层（%s）中未查到图形" % (cell, ", ".join(all_layers[:6])),
        )

    # Locate seed shapes touching start_pt (optional start_layer filter)
    start_layer_filter = ""
    if args.get("start_layer"):
        try:
            sl, sd = resolve_layer_spec(args["start_layer"], None, ctx=ctx)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        start_layer_filter = "%d/%d" % (sl, sd)

    start_indices = _pick_seed_indices(
        start_pt,
        nodes,
        layer_filter=start_layer_filter,
        pick_tol_um=pick_tol_um,
    )
    if not start_indices:
        return ToolResult.success(
            {
                "ok": False,
                "cell": cell,
                "start_point_um": [round(start_pt[0], 4), round(start_pt[1], 4)],
                "traced_shape_count": 0,
                "connected": None if truncated_layers else (False if end_pt is not None else None),
                "inconclusive": bool(truncated_layers),
                "truncated_layers": truncated_layers,
                "reason": "起点坐标处未命中任何导体图形",
            },
            "起点 (%.3f, %.3f) µm 未命中任何导体图形%s"
            % (start_pt[0], start_pt[1], "（注意：部分图层查询被截断）" if truncated_layers else ""),
            verify_status="incomplete" if truncated_layers else None,
            verify_summary="起点未命中（且存在图层截断）" if truncated_layers else "",
        )

    tr = trace_connectivity(nodes, vias=vias, start_indices=start_indices, tol_um=contact_tol_um)
    visited = tr["visited_indices"]
    visited_set = set(visited)
    net_bboxes = [nodes[i]["bbox_um"] for i in visited]
    net_union = union_bboxes(net_bboxes)

    # Check end_point_um connectivity & exact open break gap if disconnected
    connected: Optional[bool] = None
    inconclusive = False
    min_gap_um: Optional[float] = None
    break_bbox_um: Optional[list[float]] = None
    if end_pt is not None:
        end_seeds = _pick_seed_indices(end_pt, nodes, pick_tol_um=pick_tol_um)
        end_hit_in_net = any(i in visited_set for i in end_seeds)
        if end_hit_in_net:
            connected = True
        elif truncated_layers:
            # Cannot prove open circuit when shapes were truncated during query!
            connected = None
            inconclusive = True
        else:
            connected = False
            if end_seeds:
                tr_end = trace_connectivity(nodes, vias=vias, start_indices=end_seeds, tol_um=contact_tol_um)
                end_boxes = [nodes[i]["bbox_um"] for i in tr_end["visited_indices"]]
            else:
                end_boxes = [[end_pt[0], end_pt[1], end_pt[0], end_pt[1]]]
            best_gap = 1e18
            best_bb: Optional[list[float]] = None
            for ab in net_bboxes:
                for eb in end_boxes:
                    g, gbb = _bbox_gap_and_mid(ab, eb)
                    if g < best_gap:
                        best_gap = g
                        best_bb = gbb
            if best_bb is not None:
                min_gap_um = round(best_gap, 6)
                break_bbox_um = best_bb

    # Check forbid_point_um short detection (same exact-first seed picker + truncation honesty)
    short_detected: Optional[bool] = None
    if forbid_pt is not None:
        forbid_seeds = _pick_seed_indices(forbid_pt, nodes, pick_tol_um=pick_tol_um)
        if any(i in visited_set for i in forbid_seeds):
            short_detected = True
        elif truncated_layers:
            short_detected = None
            inconclusive = True
        else:
            short_detected = False

    # Non-destructive canvas highlighting
    if bool(args.get("highlight", True)) and net_bboxes:
        try:
            hl_color = "#DC2626" if short_detected else ("#16A34A" if connected is True else "#0EA5E9")
            ctx.call_klink(
                "view.highlight",
                {"boxes_um": net_bboxes[:120], "color": hl_color, "line_width": 3, "halo": True, "expire_s": 15},
                3.0,
            )
            if break_bbox_um is not None:
                ctx.call_klink(
                    "view.highlight",
                    {"boxes_um": [break_bbox_um], "color": "#DC2626", "line_width": 4, "halo": True, "expire_s": 18},
                    3.0,
                )
        except Exception:
            pass

    by_layer_counts: dict[str, int] = {}
    for i in visited:
        ly = nodes[i]["layer"]
        by_layer_counts[ly] = by_layer_counts.get(ly, 0) + 1

    data: dict[str, Any] = {
        "ok": True,
        "cell": cell,
        "seed_source": seed_source,
        "start_point_um": [round(start_pt[0], 4), round(start_pt[1], 4)],
        "end_point_um": [round(end_pt[0], 4), round(end_pt[1], 4)] if end_pt else None,
        "forbid_point_um": [round(forbid_pt[0], 4), round(forbid_pt[1], 4)] if forbid_pt else None,
        "conductors_checked": conductors,
        "vias_checked": vias,
        "traced_shape_count": len(visited),
        "by_layer": by_layer_counts,
        "layers_reached": tr["layers_reached"],
        "via_count": tr["via_count"],
        "net_bbox_um": net_union,
        "connected": connected,
        "inconclusive": inconclusive,
        "contact_tolerance_um": contact_tol_um,
        "pick_tolerance_um": pick_tol_um,
        "min_gap_um": min_gap_um,
        "break_bbox_um": break_bbox_um,
        "short_detected": short_detected,
        "truncated_layers": truncated_layers,
    }

    parts = [
        "已沿 %s 追踪连通网络（%d 个图形，跨 %d 个过孔）"
        % (", ".join(tr["layers_reached"]), len(visited), tr["via_count"])
    ]
    if connected is True:
        parts.append("起止点导通 ✓")
    elif connected is False:
        parts.append(
            "起止点开路 ✕（最近断口间隙 %.4f µm）" % min_gap_um if min_gap_um is not None else "起止点开路 ✕"
        )
    elif inconclusive and end_pt is not None:
        parts.append("⚠ 图层查询被截断（%s），起止点导通结论未定（inconclusive）" % ", ".join(truncated_layers))
    if short_detected is True:
        parts.append("⚠ 检测到与禁用参考点短路！")
    elif short_detected is False:
        parts.append("与禁用参考点隔离 ✓")
    elif inconclusive and forbid_pt is not None:
        parts.append("⚠ 图层查询被截断，无法排除短路风险")

    v_status: Optional[str] = None
    if short_detected is True or connected is False:
        v_status = "failed"
    elif inconclusive:
        v_status = "incomplete"
    elif connected is True and short_detected is not True:
        v_status = "passed"
    summary_txt = "；".join(parts)
    return ToolResult.success(data, summary_txt, verify_status=v_status, verify_summary=summary_txt if v_status else "")


def register_tools(reg: ToolRegistry) -> None:
    reg.register(
        ToolDef(
            name="net_trace",
            title="跨层连通性与开短路追踪",
            description=(
                "轻量级跨层物理连通性与开短路追踪（只读、零修改 GDS）。从起点坐标（或当前画布选中图形）出发，"
                "沿导体层与过孔栈做精确 2D 几何连通 BFS（支持矩形/多边形/折线路径，避免 L 型折线误判短路），"
                "可验证起止两点是否导通（开路时自动定位最近断口坐标与间隙）、是否与相邻/禁用点意外短路，并在画布高亮整条网络。"
            ),
            risk=RISK_READ,
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string", "description": "目标单元名（默认当前活动单元）"},
                    "start_point_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "起点坐标 [x, y] (µm)；省略时自动取画布当前选中对象的中心点",
                    },
                    "start_layer": {"type": "string", "description": "可选：限定起点所属层（如 'M1' 或 '11/0'）"},
                    "end_point_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "可选：终点坐标 [x, y] (µm)，用于检测两点是否导通及定位断口间隙",
                    },
                    "forbid_point_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "可选：禁用参考点（如隔壁线或 GND 坐标），用于检测是否意外短路",
                    },
                    "conductors": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "导体层列表（如 ['M1', 'M2'] 或 ['11/0', '13/0']）；省略时自动读取工艺栈或版图图层",
                    },
                    "vias": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "layer": {"type": "string"},
                                "bottom": {"type": "string"},
                                "top": {"type": "string"},
                            },
                            "required": ["layer", "bottom", "top"],
                        },
                        "description": "过孔连接定义列表 [{layer, bottom, top}]；省略时自动从工艺栈读取",
                    },
                    "search_bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "可选：大版图下限定追踪区域 [l, b, r, t] (µm)",
                    },
                    "highlight": {"type": "boolean", "description": "是否在画布高亮追踪到的整条网络（默认 true）"},
                },
            },
            handler=_handle_net_trace,
        )
    )
