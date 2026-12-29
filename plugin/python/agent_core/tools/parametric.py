"""Deterministic parametric layout primitives engine (grid-snapped, atomic batching).

Instead of relying on LLM mental arithmetic for complex multi-shape coordinates,
the LLM supplies high-level engineering parameters and this module generates
exact, manufacturing-grid-aligned KLayout shape items ready for `shape.insert_many`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Optional

from ..events import RISK_MUTATE
from .registry import (
    ToolContext,
    ToolDef,
    ToolRegistry,
    ToolResult,
    parse_layer_spec,
    resolve_layer_spec,
    snap_bbox,
    snap_um,
    union_bboxes,
)


@dataclass
class ParametricOutput:
    items: list[dict[str, Any]]
    bbox_um: list[float]
    layers: list[str]
    summary: str
    meta: dict[str, Any] = field(default_factory=dict)


def _box_item(layer: int, datatype: int, bbox: list[float], dbu: float) -> dict[str, Any]:
    return {
        "kind": "box",
        "layer": int(layer),
        "datatype": int(datatype),
        "bbox_um": snap_bbox(bbox, dbu),
    }


def _poly_item(layer: int, datatype: int, points: list[list[float]], dbu: float) -> dict[str, Any]:
    return {
        "kind": "polygon",
        "layer": int(layer),
        "datatype": int(datatype),
        "points_um": [[snap_um(p[0], dbu), snap_um(p[1], dbu)] for p in points],
    }


def _path_item(
    layer: int,
    datatype: int,
    points: list[list[float]],
    width_um: float,
    dbu: float,
    round_ends: bool = False,
) -> dict[str, Any]:
    return {
        "kind": "path",
        "layer": int(layer),
        "datatype": int(datatype),
        "points_um": [[snap_um(p[0], dbu), snap_um(p[1], dbu)] for p in points],
        "width_um": snap_um(width_um, dbu),
        "round_ends": bool(round_ends),
    }


def _bbox_of_points(pts: list[list[float]]) -> list[float]:
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def gen_pad_array(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    rows = max(1, int(params.get("rows", 1)))
    cols = max(1, int(params.get("cols", 4)))
    pad_w = float(params.get("pad_w_um", params.get("pad_size_um", 80.0)))
    pad_h = float(params.get("pad_h_um", pad_w))
    pitch_x = float(params.get("pitch_x_um", params.get("pitch_um", pad_w + 40.0)))
    pitch_y = float(params.get("pitch_y_um", pad_h + 40.0))
    if pad_w <= 0 or pad_h <= 0:
        raise ValueError("pad_w_um / pad_h_um 必须大于 0")
    if cols > 1 and abs(pitch_x) < pad_w:
        raise ValueError("pitch_x_um (%.3f) 小于 pad_w_um (%.3f)，焊盘会重叠" % (pitch_x, pad_w))
    if rows > 1 and abs(pitch_y) < pad_h:
        raise ValueError("pitch_y_um (%.3f) 小于 pad_h_um (%.3f)，焊盘会重叠" % (pitch_y, pad_h))

    origin = params.get("origin_um") or [0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    centered = bool(params.get("centered", False))
    if centered:
        ox -= ((cols - 1) * pitch_x) / 2.0
        oy -= ((rows - 1) * pitch_y) / 2.0

    m_l, m_d = resolve_layer_spec(params.get("layer", params.get("metal_layer", "1/0")), ctx=ctx, default=(1, 0))
    opening_raw = params.get("opening_layer")
    opening_inset = float(params.get("opening_inset_um", 5.0))
    has_opening = opening_raw is not None and str(opening_raw).strip() != ""
    if has_opening:
        o_l, o_d = resolve_layer_spec(opening_raw, ctx=ctx, default=(2, 0))
        if pad_w - 2 * opening_inset <= 0 or pad_h - 2 * opening_inset <= 0:
            raise ValueError("opening_inset_um 过大，开窗尺寸 <= 0")

    items: list[dict[str, Any]] = []
    bboxes: list[list[float]] = []
    centers: list[list[float]] = []
    layers = {"%d/%d" % (m_l, m_d)}
    if has_opening:
        layers.add("%d/%d" % (o_l, o_d))

    for r in range(rows):
        for c in range(cols):
            cx = snap_um(ox + c * pitch_x, dbu)
            cy = snap_um(oy + r * pitch_y, dbu)
            centers.append([cx, cy])
            mb = snap_bbox([cx - pad_w / 2.0, cy - pad_h / 2.0, cx + pad_w / 2.0, cy + pad_h / 2.0], dbu)
            items.append(_box_item(m_l, m_d, mb, dbu))
            bboxes.append(mb)
            if has_opening:
                ob = snap_bbox(
                    [
                        mb[0] + opening_inset,
                        mb[1] + opening_inset,
                        mb[2] - opening_inset,
                        mb[3] - opening_inset,
                    ],
                    dbu,
                )
                items.append(_box_item(o_l, o_d, ob, dbu))

    bb = union_bboxes(bboxes) or [ox, oy, ox, oy]
    return ParametricOutput(
        items=items,
        bbox_um=bb,
        layers=sorted(layers),
        summary="生成 %dx%d 焊盘阵列（%.2f×%.2f µm，pitch %.2f/%.2f µm，共 %d 图形）"
        % (rows, cols, pad_w, pad_h, pitch_x, pitch_y, len(items)),
        meta={"pad_centers_um": centers, "rows": rows, "cols": cols},
    )


def gen_guard_ring(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    target = params.get("target_bbox_um")
    if not isinstance(target, (list, tuple)) or len(target) != 4:
        raise ValueError("guard_ring 需要 target_bbox_um=[left,bottom,right,top]")
    tl, tb, tr, tt = snap_bbox([float(v) for v in target], dbu)
    clearance = float(params.get("clearance_um", params.get("margin_um", 10.0)))
    width = float(params.get("ring_width_um", params.get("width_um", 5.0)))
    if clearance < 0 or width <= 0:
        raise ValueError("clearance_um >= 0 且 ring_width_um > 0")

    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    il = snap_um(tl - clearance, dbu)
    ib = snap_um(tb - clearance, dbu)
    ir = snap_um(tr + clearance, dbu)
    it = snap_um(tt + clearance, dbu)
    ol = snap_um(il - width, dbu)
    ob = snap_um(ib - width, dbu)
    or_ = snap_um(ir + width, dbu)
    ot = snap_um(it + width, dbu)

    opening_side = str(params.get("opening_side") or "").strip().lower()
    opening_w = float(params.get("opening_width_um") or 0.0)

    # 4 non-overlapping strips: South & North full width, West & East between inner B and T
    strips: list[list[float]] = []
    # South strip
    if opening_side == "south" and opening_w > 0:
        mid = (ol + or_) / 2.0
        if mid - opening_w / 2.0 > ol:
            strips.append([ol, ob, mid - opening_w / 2.0, ib])
        if mid + opening_w / 2.0 < or_:
            strips.append([mid + opening_w / 2.0, ob, or_, ib])
    else:
        strips.append([ol, ob, or_, ib])
    # North strip
    if opening_side == "north" and opening_w > 0:
        mid = (ol + or_) / 2.0
        if mid - opening_w / 2.0 > ol:
            strips.append([ol, it, mid - opening_w / 2.0, ot])
        if mid + opening_w / 2.0 < or_:
            strips.append([mid + opening_w / 2.0, it, or_, ot])
    else:
        strips.append([ol, it, or_, ot])
    # West strip
    if opening_side == "west" and opening_w > 0:
        mid = (ib + it) / 2.0
        if mid - opening_w / 2.0 > ib:
            strips.append([ol, ib, il, mid - opening_w / 2.0])
        if mid + opening_w / 2.0 < it:
            strips.append([ol, mid + opening_w / 2.0, il, it])
    else:
        strips.append([ol, ib, il, it])
    # East strip
    if opening_side == "east" and opening_w > 0:
        mid = (ib + it) / 2.0
        if mid - opening_w / 2.0 > ib:
            strips.append([ir, ib, or_, mid - opening_w / 2.0])
        if mid + opening_w / 2.0 < it:
            strips.append([ir, mid + opening_w / 2.0, or_, it])
    else:
        strips.append([ir, ib, or_, it])

    items: list[dict[str, Any]] = []
    layers = {"%d/%d" % (l_num, d_num)}
    for sb in strips:
        if sb[2] > sb[0] and sb[3] > sb[1]:
            items.append(_box_item(l_num, d_num, sb, dbu))

    # Optional extra stacked layers (e.g. Metal1 + Metal2 + Diffusion)
    for extra_ly in params.get("extra_layers") or []:
        el, ed = resolve_layer_spec(extra_ly, ctx=ctx, default=(l_num, d_num))
        layers.add("%d/%d" % (el, ed))
        for sb in strips:
            if sb[2] > sb[0] and sb[3] > sb[1]:
                items.append(_box_item(el, ed, sb, dbu))

    # Optional via array stitched along the guard ring
    via_layer_raw = params.get("via_layer")
    if via_layer_raw is not None and str(via_layer_raw).strip() != "":
        vl, vd = resolve_layer_spec(via_layer_raw, ctx=ctx, default=(3, 0))
        via_size = float(params.get("via_size_um", max(0.5, min(width * 0.4, 2.0))))
        via_pitch = float(params.get("via_pitch_um", via_size * 2.0))
        via_enc = float(params.get("via_enclosure_um", max(0.0, (width - via_size) / 2.0)))
        layers.add("%d/%d" % (vl, vd))
        total_vias = 0
        for sb in strips:
            sub = _fill_vias_in_box(sb, via_size, via_pitch, via_enc, vl, vd, dbu)
            total_vias += len(sub)
            items.extend(sub)
        if total_vias == 0:
            raise ValueError(
                "护环宽度 %.3f µm 无法容纳所要求的过孔（via_size=%.3f µm，via_enclosure=%.3f µm，实际可放 0 颗）；"
                "请增大 ring_width_um 或缩小 via_size_um / via_enclosure_um。"
                % (width, via_size, via_enc)
            )

    return ParametricOutput(
        items=items,
        bbox_um=[ol, ob, or_, ot],
        layers=sorted(layers),
        summary="生成护环（间隙 %.2f µm，环宽 %.2f µm，外框 [%.2f, %.2f, %.2f, %.2f]，共 %d 图形）"
        % (clearance, width, ol, ob, or_, ot, len(items)),
        meta={"inner_bbox_um": [il, ib, ir, it], "outer_bbox_um": [ol, ob, or_, ot]},
    )


def _fill_vias_in_box(
    bbox: list[float],
    via_size: float,
    via_pitch: float,
    enclosure: float,
    vl: int,
    vd: int,
    dbu: float,
) -> list[dict[str, Any]]:
    l, b, r, t = bbox
    avail_w = (r - l) - 2.0 * enclosure
    avail_h = (t - b) - 2.0 * enclosure
    if avail_w < via_size - 1e-9 or avail_h < via_size - 1e-9 or via_pitch <= 0:
        return []
    nx = max(1, int(math.floor((avail_w - via_size) / via_pitch)) + 1)
    ny = max(1, int(math.floor((avail_h - via_size) / via_pitch)) + 1)
    # Cap per strip to keep payloads bounded
    if nx * ny > 1000:
        raise ValueError("单区域过孔数 (%d) 超过 1000 上限，请调大 via_pitch_um 或拆分区间" % (nx * ny))
    span_x = (nx - 1) * via_pitch + via_size
    span_y = (ny - 1) * via_pitch + via_size
    start_x = (l + r - span_x) / 2.0
    start_y = (b + t - span_y) / 2.0
    out: list[dict[str, Any]] = []
    for ix in range(nx):
        for iy in range(ny):
            vx1 = start_x + ix * via_pitch
            vy1 = start_y + iy * via_pitch
            out.append(_box_item(vl, vd, [vx1, vy1, vx1 + via_size, vy1 + via_size], dbu))
    return out


def gen_via_array(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    bbox = params.get("bbox_um")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("via_array 需要 bbox_um=[left,bottom,right,top]")
    bb = snap_bbox([float(v) for v in bbox], dbu)
    via_size = float(params.get("via_size_um", 1.0))
    via_space = params.get("via_space_um")
    via_pitch = float(
        params.get("via_pitch_um")
        if params.get("via_pitch_um") is not None
        else (via_size + float(via_space) if via_space is not None else via_size * 2.0)
    )
    enc = float(params.get("enclosure_um", via_size * 0.5))
    if via_size <= 0 or via_pitch < via_size:
        raise ValueError("via_size_um > 0 且 via_pitch_um >= via_size_um")

    vl, vd = resolve_layer_spec(params.get("via_layer", params.get("layer", "2/0")), ctx=ctx, default=(2, 0))
    items: list[dict[str, Any]] = []
    layers = {"%d/%d" % (vl, vd)}

    for key in ("bottom_layer", "top_layer"):
        raw = params.get(key)
        if raw is not None and str(raw).strip() != "":
            ml, md = resolve_layer_spec(raw, ctx=ctx, default=(1, 0))
            layers.add("%d/%d" % (ml, md))
            items.append(_box_item(ml, md, bb, dbu))

    vias = _fill_vias_in_box(bb, via_size, via_pitch, enc, vl, vd, dbu)
    if not vias:
        raise ValueError("bbox_um 扣除 enclosure_um 后放不下任何过孔，请增大区域或减小 enclosure/via_size")
    items.extend(vias)
    return ParametricOutput(
        items=items,
        bbox_um=bb,
        layers=sorted(layers),
        summary="生成居中过孔阵列（%d 颗过孔，尺寸 %.2f µm，pitch %.2f µm，包边 %.2f µm）"
        % (len(vias), via_size, via_pitch, enc),
        meta={"via_count": len(vias)},
    )


def gen_alignment_mark(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    style = str(params.get("style") or "cross").strip().lower()
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    size = float(params.get("size_um", 40.0))
    arm_w = float(params.get("arm_width_um", max(1.0, size * 0.15)))
    if size <= 0 or arm_w <= 0:
        raise ValueError("size_um 与 arm_width_um 必须大于 0")
    items: list[dict[str, Any]] = []
    bboxes: list[list[float]] = []

    if style == "corner_fids":
        target = params.get("target_bbox_um")
        if not isinstance(target, (list, tuple)) or len(target) != 4:
            raise ValueError("corner_fids 需要 target_bbox_um=[left,bottom,right,top]")
        tl, tb, tr, tt = snap_bbox([float(v) for v in target], dbu)
        gap = float(params.get("gap_um", 10.0))
        omit = {str(x).upper() for x in (params.get("omit_corners") or [])}
        corners = {
            "SW": [tl - gap - size, tb - gap - size, tl - gap, tb - gap],
            "SE": [tr + gap, tb - gap - size, tr + gap + size, tb - gap],
            "NW": [tl - gap - size, tt + gap, tl - gap, tt + gap + size],
            "NE": [tr + gap, tt + gap, tr + gap + size, tt + gap + size],
        }
        for cname, cb in corners.items():
            if cname in omit:
                continue
            sb = snap_bbox(cb, dbu)
            items.append(_box_item(l_num, d_num, sb, dbu))
            bboxes.append(sb)
    else:
        center = params.get("center_um") or params.get("origin_um") or [0.0, 0.0]
        cx, cy = float(center[0]), float(center[1])
        half = size / 2.0
        hw = arm_w / 2.0
        if style == "l_corner":
            b1 = snap_bbox([cx, cy, cx + size, cy + arm_w], dbu)
            b2 = snap_bbox([cx, cy + arm_w, cx + arm_w, cy + size], dbu)
            items.extend([_box_item(l_num, d_num, b1, dbu), _box_item(l_num, d_num, b2, dbu)])
            bboxes.extend([b1, b2])
        else:
            # Non-overlapping cross: horizontal bar + two vertical wings
            h_bar = snap_bbox([cx - half, cy - hw, cx + half, cy + hw], dbu)
            v_top = snap_bbox([cx - hw, cy + hw, cx + hw, cy + half], dbu)
            v_bot = snap_bbox([cx - hw, cy - half, cx + hw, cy - hw], dbu)
            for b in (h_bar, v_top, v_bot):
                items.append(_box_item(l_num, d_num, b, dbu))
                bboxes.append(b)

    bb = union_bboxes(bboxes) or [0.0, 0.0, 0.0, 0.0]
    return ParametricOutput(
        items=items,
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成对准标（类型=%s，尺寸 %.2f µm，图层 %d/%d，共 %d 图形）"
        % (style, size, l_num, d_num, len(items)),
    )


def gen_meander(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    origin = params.get("origin_um") or [0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    width = float(params.get("width_um", 2.0))
    pitch = float(params.get("pitch_um", width * 3.0))
    span = float(params.get("span_um", 50.0))
    turns = max(1, int(params.get("turns", 5)))
    orientation = str(params.get("orientation") or "horizontal").strip().lower()
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    if width <= 0 or pitch <= width or span <= 0:
        raise ValueError("要求 width_um > 0, pitch_um > width_um, span_um > 0")

    pts: list[list[float]] = []
    if orientation == "vertical":
        for i in range(turns):
            x = ox + i * pitch
            if i % 2 == 0:
                pts.append([x, oy])
                pts.append([x, oy + span])
            else:
                pts.append([x, oy + span])
                pts.append([x, oy])
    else:
        for i in range(turns):
            y = oy + i * pitch
            if i % 2 == 0:
                pts.append([ox, y])
                pts.append([ox + span, y])
            else:
                pts.append([ox + span, y])
                pts.append([ox, y])

    item = _path_item(l_num, d_num, pts, width, dbu, round_ends=bool(params.get("round_ends", False)))
    raw_bb = _bbox_of_points(pts)
    bb = snap_bbox([raw_bb[0] - width / 2, raw_bb[1] - width / 2, raw_bb[2] + width / 2, raw_bb[3] + width / 2], dbu)
    total_len = turns * span + max(0, turns - 1) * pitch
    return ParametricOutput(
        items=[item],
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成 %d 折蛇形走线（线宽 %.2f µm，间距周期 %.2f µm，总长约 %.1f µm）"
        % (turns, width, pitch, total_len),
        meta={"total_length_um": round(total_len, 3), "turns": turns},
    )


def gen_taper(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    start = params.get("start_um") or [0.0, 0.0]
    end = params.get("end_um") or [50.0, 0.0]
    x1, y1 = float(start[0]), float(start[1])
    x2, y2 = float(end[0]), float(end[1])
    w1 = float(params.get("start_width_um", 10.0))
    w2 = float(params.get("end_width_um", 2.0))
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length <= 1e-9 or w1 <= 0 or w2 <= 0:
        raise ValueError("taper 起止点不能重合，且 start_width_um / end_width_um > 0")
    nx, ny = -dy / length, dx / length
    pts = [
        [x1 + nx * w1 / 2.0, y1 + ny * w1 / 2.0],
        [x2 + nx * w2 / 2.0, y2 + ny * w2 / 2.0],
        [x2 - nx * w2 / 2.0, y2 - ny * w2 / 2.0],
        [x1 - nx * w1 / 2.0, y1 - ny * w1 / 2.0],
    ]
    item = _poly_item(l_num, d_num, pts, dbu)
    bb = snap_bbox(_bbox_of_points(pts), dbu)
    return ParametricOutput(
        items=[item],
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成锥形过渡 Taper（长度 %.2f µm，宽 %.2f → %.2f µm，图层 %d/%d）"
        % (length, w1, w2, l_num, d_num),
        meta={"length_um": round(length, 4)},
    )


def gen_interdigitated(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    origin = params.get("origin_um") or [0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    f_len = float(params.get("finger_length_um", 40.0))
    f_w = float(params.get("finger_width_um", 2.0))
    f_gap = float(params.get("finger_gap_um", 2.0))
    end_gap = float(params.get("end_gap_um", f_gap))
    n_fingers = max(2, int(params.get("num_fingers", 10)))
    bus_w = float(params.get("bus_width_um", max(4.0, f_w * 2.0)))
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    if f_len <= 0 or f_w <= 0 or f_gap <= 0 or bus_w <= 0:
        raise ValueError("叉指尺寸参数必须大于 0")

    pitch = f_w + f_gap
    total_h = n_fingers * f_w + (n_fingers - 1) * f_gap
    left_bus = snap_bbox([ox, oy, ox + bus_w, oy + total_h], dbu)
    right_bus_x = ox + bus_w + f_len + end_gap
    right_bus = snap_bbox([right_bus_x, oy, right_bus_x + bus_w, oy + total_h], dbu)
    items = [_box_item(l_num, d_num, left_bus, dbu), _box_item(l_num, d_num, right_bus, dbu)]
    bboxes = [left_bus, right_bus]

    for i in range(n_fingers):
        y0 = oy + i * pitch
        if i % 2 == 0:
            fb = snap_bbox([ox + bus_w, y0, ox + bus_w + f_len, y0 + f_w], dbu)
        else:
            fb = snap_bbox([right_bus_x - f_len, y0, right_bus_x, y0 + f_w], dbu)
        items.append(_box_item(l_num, d_num, fb, dbu))
        bboxes.append(fb)

    bb = union_bboxes(bboxes) or left_bus
    return ParametricOutput(
        items=items,
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成 %d 根叉指结构（指长 %.2f µm，指宽 %.2f µm，指距 %.2f µm，图层 %d/%d）"
        % (n_fingers, f_len, f_w, f_gap, l_num, d_num),
    )


def gen_bus_route(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    waypoints = params.get("waypoints_um")
    if not isinstance(waypoints, list) or len(waypoints) < 2:
        raise ValueError("bus_route 需要至少 2 个 waypoints_um=[[x,y], ...]")
    n_traces = max(1, int(params.get("num_traces", 4)))
    w = float(params.get("trace_width_um", 2.0))
    space = float(params.get("trace_space_um", 2.0))
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    if w <= 0 or space <= 0:
        raise ValueError("trace_width_um 与 trace_space_um 必须大于 0")
    pitch = w + space
    pts = [[float(p[0]), float(p[1])] for p in waypoints]

    # Offset polyline using bisector normals at interior corners
    def _seg_normal(p0: list[float], p1: list[float]) -> tuple[float, float]:
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        ln = math.hypot(dx, dy)
        if ln <= 1e-9:
            return (0.0, 1.0)
        return (-dy / ln, dx / ln)

    items: list[dict[str, Any]] = []
    bboxes: list[list[float]] = []
    half_span = (n_traces - 1) * pitch / 2.0
    for k in range(n_traces):
        offset = -half_span + k * pitch
        trace_pts: list[list[float]] = []
        for idx in range(len(pts)):
            if idx == 0:
                nx, ny = _seg_normal(pts[0], pts[1])
                trace_pts.append([pts[0][0] + nx * offset, pts[0][1] + ny * offset])
            elif idx == len(pts) - 1:
                nx, ny = _seg_normal(pts[-2], pts[-1])
                trace_pts.append([pts[-1][0] + nx * offset, pts[-1][1] + ny * offset])
            else:
                n1x, n1y = _seg_normal(pts[idx - 1], pts[idx])
                n2x, n2y = _seg_normal(pts[idx], pts[idx + 1])
                bx, by = n1x + n2x, n1y + n2y
                denom = bx * n1x + by * n1y
                if abs(denom) < 1e-6:
                    mx, my = n1x, n1y
                else:
                    mx, my = bx / denom, by / denom
                trace_pts.append([pts[idx][0] + mx * offset, pts[idx][1] + my * offset])
        items.append(
            _path_item(l_num, d_num, trace_pts, w, dbu, round_ends=bool(params.get("round_ends", False)))
        )
        tbb = _bbox_of_points(trace_pts)
        bboxes.append([tbb[0] - w / 2, tbb[1] - w / 2, tbb[2] + w / 2, tbb[3] + w / 2])

    bb = snap_bbox(union_bboxes(bboxes) or [0, 0, 0, 0], dbu)
    return ParametricOutput(
        items=items,
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成 %d 线并行总线（线宽 %.2f µm，线距 %.2f µm，图层 %d/%d）"
        % (n_traces, w, space, l_num, d_num),
    )


def gen_regular_polygon(params: dict[str, Any], dbu: float = 0.001, ctx: Optional[ToolContext] = None) -> ParametricOutput:
    center = params.get("center_um") or params.get("origin_um") or [0.0, 0.0]
    cx, cy = float(center[0]), float(center[1])
    radius = float(params.get("radius_um", 20.0))
    sides = max(3, min(128, int(params.get("sides", 32))))
    rot_deg = float(params.get("rotation_deg", 0.0))
    l_num, d_num = resolve_layer_spec(params.get("layer", "1/0"), ctx=ctx, default=(1, 0))
    if radius <= 0:
        raise ValueError("radius_um 必须大于 0")
    rot_rad = math.radians(rot_deg)
    pts = [
        [
            cx + radius * math.cos(rot_rad + 2.0 * math.pi * i / sides),
            cy + radius * math.sin(rot_rad + 2.0 * math.pi * i / sides),
        ]
        for i in range(sides)
    ]
    item = _poly_item(l_num, d_num, pts, dbu)
    bb = snap_bbox(_bbox_of_points(pts), dbu)
    return ParametricOutput(
        items=[item],
        bbox_um=bb,
        layers=["%d/%d" % (l_num, d_num)],
        summary="生成正 %d 边形/圆近似（中心 [%.2f, %.2f]，半径 %.2f µm，图层 %d/%d）"
        % (sides, cx, cy, radius, l_num, d_num),
    )


GENERATORS = {
    "pad_array": gen_pad_array,
    "guard_ring": gen_guard_ring,
    "via_array": gen_via_array,
    "alignment_mark": gen_alignment_mark,
    "meander": gen_meander,
    "taper": gen_taper,
    "interdigitated": gen_interdigitated,
    "bus_route": gen_bus_route,
    "regular_polygon": gen_regular_polygon,
}


def _expand_placed_bbox(
    base_bbox: list[float],
    place_at_um: Optional[Any],
    array_spec: Optional[Any],
    dbu: float,
) -> list[float]:
    """Compute exact parent-space bounding box accounting for `place_at_um` translation and `array` expansion."""
    px = float(place_at_um[0]) if isinstance(place_at_um, (list, tuple)) and len(place_at_um) >= 2 else 0.0
    py = float(place_at_um[1]) if isinstance(place_at_um, (list, tuple)) and len(place_at_um) >= 2 else 0.0
    l0 = float(base_bbox[0]) + px
    b0 = float(base_bbox[1]) + py
    r0 = float(base_bbox[2]) + px
    t0 = float(base_bbox[3]) + py

    if not isinstance(array_spec, dict) or not array_spec:
        return [snap_um(l0, dbu), snap_um(b0, dbu), snap_um(r0, dbu), snap_um(t0, dbu)]

    # Support both {na, nb, a_um, b_um} and {rows, cols, pitch_x_um, pitch_y_um}
    if "na" in array_spec or "nb" in array_spec:
        na = max(1, int(array_spec.get("na") or 1))
        nb = max(1, int(array_spec.get("nb") or 1))
        a = array_spec.get("a_um") or [0.0, 0.0]
        b = array_spec.get("b_um") or [0.0, 0.0]
        ax, ay = float(a[0]), float(a[1])
        bx, by = float(b[0]), float(b[1])
    else:
        cols = max(1, int(array_spec.get("cols") or 1))
        rows = max(1, int(array_spec.get("rows") or 1))
        pitch_x = float(array_spec.get("pitch_x_um") if array_spec.get("pitch_x_um") is not None else array_spec.get("pitch_um") or 0.0)
        pitch_y = float(array_spec.get("pitch_y_um") if array_spec.get("pitch_y_um") is not None else array_spec.get("pitch_um") or 0.0)
        na, nb = cols, rows
        ax, ay = pitch_x, 0.0
        bx, by = 0.0, pitch_y

    corners_x: list[float] = []
    corners_y: list[float] = []
    for ia in (0, na - 1):
        for ib in (0, nb - 1):
            dx = ia * ax + ib * bx
            dy = ia * ay + ib * by
            corners_x.extend([l0 + dx, r0 + dx])
            corners_y.extend([b0 + dy, t0 + dy])
    return [
        snap_um(min(corners_x), dbu),
        snap_um(min(corners_y), dbu),
        snap_um(max(corners_x), dbu),
        snap_um(max(corners_y), dbu),
    ]


def _preview_parametric(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    kind = str(args.get("primitive") or "").strip().lower()
    gen = GENERATORS.get(kind)
    if gen is None:
        return {"summary": "参数化绘制（未知原语 %s）" % kind}
    try:
        out = gen(args.get("params") or {}, ctx.dbu, ctx=ctx)
    except Exception as exc:
        return {"summary": "参数化原语 %s 参数预检失败：%s" % (kind, exc)}
    target_cell = str(args.get("cell_name") or args.get("cell") or ctx.active_cell or "当前单元")
    preview_bb = (
        _expand_placed_bbox(out.bbox_um, args.get("place_at_um"), args.get("array"), ctx.dbu)
        if str(args.get("cell_name") or "").strip()
        else out.bbox_um
    )
    return {
        "summary": "%s → 单元 %s（图层 %s）" % (out.summary, target_cell, ", ".join(out.layers)),
        "affected_cell": target_cell,
        "affected_layers": out.layers,
        "shape_count": len(out.items),
        "preview_bbox_um": preview_bb,
    }


def _handle_draw_parametric(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    kind = str(args.get("primitive") or "").strip().lower()
    gen = GENERATORS.get(kind)
    if gen is None:
        return ToolResult.failure(
            "不支持的参数化原语 '%s'。可选：%s" % (kind, ", ".join(sorted(GENERATORS)))
        )

    info = ctx.refresh_layout_meta()
    dbu = ctx.dbu
    params = dict(args.get("params") or {})
    try:
        out = gen(params, dbu, ctx=ctx)
    except Exception as exc:
        return ToolResult.failure("参数化原语 %s 生成失败：%s" % (kind, exc))

    if ctx.checkpoint.writes_count + len(out.items) > ctx.max_writes:
        return ToolResult.failure(
            "本轮写入图形数将超过上限（%d），请缩小参数或分批绘制。" % ctx.max_writes
        )

    parent_cell = ctx.resolve_cell(args.get("cell"))
    new_cell_name = str(args.get("cell_name") or "").strip()
    created_cells: list[str] = []
    undo_steps = 0

    if new_cell_name:
        # Cell-First workflow: create child cell, populate it, then instantiate into parent_cell!
        place_pos = args.get("place_at_um")
        if place_pos is None:
            place_pos = [0.0, 0.0]
        res_cell = ctx.call_klink("cell.create", {"name": new_cell_name}) or {}
        actual_name = str(res_cell.get("name") or new_cell_name)
        created_cells.append(actual_name)
        undo_steps += 1
        ctx.call_klink("shape.insert_many", {"cell": actual_name, "items": out.items})
        undo_steps += 1
        if parent_cell and parent_cell != actual_name:
            inst_params: dict[str, Any] = {
                "parent": parent_cell,
                "child": actual_name,
                "position_um": [snap_um(place_pos[0], dbu), snap_um(place_pos[1], dbu)],
            }
            if isinstance(args.get("array"), dict):
                inst_params["array"] = args["array"]
            ctx.call_klink("instance.insert", inst_params)
            undo_steps += 1
        target_written_cell = actual_name
        final_bbox = _expand_placed_bbox(out.bbox_um, place_pos, args.get("array"), dbu)
    else:
        if not parent_cell:
            return ToolResult.failure("当前没有活动的顶层单元，无法写入。请先打开或新建版图。")
        ctx.call_klink("shape.insert_many", {"cell": parent_cell, "items": out.items})
        undo_steps += 1
        target_written_cell = parent_cell
        final_bbox = out.bbox_um

    try:
        ctx.call_klink(
            "view.highlight",
            {"boxes_um": [final_bbox], "color": "#2563EB", "line_width": 2, "halo": True, "expire_s": 10},
        )
    except Exception:
        pass

    payload = {
        "ok": True,
        "primitive": kind,
        "cell": target_written_cell,
        "parent": parent_cell,
        "created_cells": created_cells,
        "shape_count": len(out.items),
        "layers": out.layers,
        "bbox_um": final_bbox,
        "undo_steps": undo_steps,
        "meta": out.meta,
        "saved": False,
    }
    return ToolResult.success(
        payload,
        out.summary + ("（已封装为子单元 %s）" % created_cells[0] if created_cells else ""),
        writes=len(out.items),
        undo_steps=undo_steps,
        created_cells=created_cells,
        touched_layers=out.layers,
        written_bboxes=[final_bbox],
    )


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="draw_parametric",
            title="参数化绘制版图原语",
            description=(
                "使用确定性网格对齐引擎，一次原子事务生成常见版图结构。"
                "支持的 primitive："
                "pad_array(rows,cols,pad_w_um,pad_h_um,pitch_x_um,pitch_y_um,origin_um,centered,layer,opening_layer,opening_inset_um)、"
                "guard_ring(target_bbox_um,clearance_um,ring_width_um,layer,extra_layers,via_layer,via_size_um,via_pitch_um,opening_side,opening_width_um)、"
                "via_array(bbox_um,via_size_um,via_pitch_um,via_space_um,enclosure_um,via_layer,bottom_layer,top_layer)、"
                "alignment_mark(style=cross|l_corner|corner_fids,center_um,target_bbox_um,size_um,arm_width_um,gap_um,omit_corners,layer)、"
                "meander(origin_um,width_um,pitch_um,span_um,turns,orientation=horizontal|vertical,layer)、"
                "taper(start_um,end_um,start_width_um,end_width_um,layer)、"
                "interdigitated(origin_um,finger_length_um,finger_width_um,finger_gap_um,num_fingers,bus_width_um,layer)、"
                "bus_route(waypoints_um,num_traces,trace_width_um,trace_space_um,layer,round_ends)、"
                "regular_polygon(center_um,radius_um,sides,rotation_deg,layer)。"
                "可选传 cell_name 自动封装为独立子单元并实例化到父单元（遵循 Cell-First）。"
            ),
            parameters={
                "type": "object",
                "required": ["primitive", "params"],
                "properties": {
                    "primitive": {
                        "type": "string",
                        "enum": sorted(GENERATORS.keys()),
                    },
                    "params": {"type": "object", "description": "对应原语的参数字典，所有尺寸单位为 µm"},
                    "cell": {"type": "string", "description": "目标父单元名（省略则用当前活动单元）"},
                    "cell_name": {
                        "type": "string",
                        "description": "可选：自动新建该名字的子单元存放图形，并实例化到 cell 中",
                    },
                    "place_at_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "仅配合 cell_name 使用：子单元在父单元中的放置坐标 [x, y] µm",
                    },
                    "array": {
                        "type": "object",
                        "description": "仅配合 cell_name 使用：可选实例化阵列参数 {rows,cols,pitch_x_um,pitch_y_um}",
                    },
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_draw_parametric,
            preview=_preview_parametric,
        )
    )
