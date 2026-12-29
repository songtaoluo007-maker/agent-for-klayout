"""Hierarchical cell management, batch drawing, PCells, boolean ops, and editing tools."""

from __future__ import annotations

from typing import Any, Optional

from ..events import RISK_DESTRUCTIVE, RISK_MUTATE, RISK_READ, RISK_VIEW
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

SAFE_BASIC_PCELLS = frozenset({"CIRCLE", "DONUT", "ARC", "PIE", "TEXT", "ROUND_PATH", "STROKED_BOX", "STROKED_POLYGON"})


def _resolve_ld_str(raw: Any, ctx: Optional[ToolContext], *, datatype: Any = None, default: tuple[int, int] = (1, 0)) -> str:
    """Resolve either numeric 'L/D' or physical tech layer name ('M1', 'VIA1') into 'L/D'."""
    l_num, d_num = resolve_layer_spec(raw, datatype, ctx=ctx, default=default)
    return "%d/%d" % (l_num, d_num)


def _resolve_selection_bounds(ctx: ToolContext) -> tuple[Optional[list[float]], list[str]]:
    """Query current KLayout canvas selection and return (union_bbox_um, resolved_layers_ld)."""
    from .observe import summarize_selection

    info = ctx.refresh_layout_meta() or {}
    try:
        ll = ctx.call_klink("layer.list", {}, 2.0) or {}
        if isinstance(ll, dict) and isinstance(ll.get("layers"), list):
            info = dict(info, layers=ll["layers"])
    except Exception:
        pass
    sel = ctx.call_klink("selection.get", {"limit": 120}, 3.0) or {}
    summ = summarize_selection(sel, dbu=ctx.dbu, live_info=info, tech_profile=ctx.tech_profile, max_items=120)
    bb = summ.get("union_bbox_um")
    lds: list[str] = []
    for it in summ.get("items") or []:
        ly = str(it.get("layer") or "").strip()
        if ly and "/" in ly and ly not in lds:
            lds.append(ly)
    return bb, lds


def _normalize_shape_items(
    args: dict[str, Any], dbu: float, ctx: Optional[ToolContext] = None
) -> tuple[list[dict[str, Any]], list[str], Optional[list[float]]]:
    items_out: list[dict[str, Any]] = []
    layers: set[str] = set()
    bboxes: list[list[float]] = []

    default_l, default_d = resolve_layer_spec(args.get("layer"), args.get("datatype"), ctx=ctx, default=(1, 0))
    raw_items = args.get("items")

    # Shorthand support: boxes_um or points_um directly on top-level args
    if not raw_items:
        if isinstance(args.get("boxes_um"), list):
            raw_items = [{"kind": "box", "bbox_um": b} for b in args["boxes_um"]]
        elif isinstance(args.get("bbox_um"), list):
            raw_items = [{"kind": "box", "bbox_um": args["bbox_um"]}]
        elif isinstance(args.get("points_um"), list):
            if args.get("width_um") is not None:
                raw_items = [
                    {
                        "kind": "path",
                        "points_um": args["points_um"],
                        "width_um": args["width_um"],
                        "round_ends": bool(args.get("round_ends", False)),
                    }
                ]
            else:
                raw_items = [{"kind": "polygon", "points_um": args["points_um"]}]

    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("需要提供非空的 items 列表（或 boxes_um / bbox_um / points_um）")

    for idx, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise ValueError("items[%d] 必须是对象" % idx)
        kind = str(raw.get("kind") or raw.get("type") or "box").strip().lower()
        if kind in ("rect", "rectangle"):
            kind = "box"
        elif kind == "poly":
            kind = "polygon"
        l_num, d_num = resolve_layer_spec(
            raw.get("layer", args.get("layer")),
            raw.get("datatype", args.get("datatype")),
            ctx=ctx,
            default=(default_l, default_d),
        )
        layers.add("%d/%d" % (l_num, d_num))

        if kind == "box":
            bb_raw = raw.get("bbox_um") or raw.get("box_um")
            if not isinstance(bb_raw, (list, tuple)) or len(bb_raw) != 4:
                raise ValueError("items[%d] box 需要 bbox_um=[l,b,r,t]" % idx)
            bb = snap_bbox([float(v) for v in bb_raw], dbu)
            if bb[2] <= bb[0] or bb[3] <= bb[1]:
                raise ValueError("items[%d] box 宽或高为 0" % idx)
            items_out.append({"kind": "box", "layer": l_num, "datatype": d_num, "bbox_um": bb})
            bboxes.append(bb)
        elif kind == "polygon":
            pts_raw = raw.get("points_um")
            if not isinstance(pts_raw, list) or len(pts_raw) < 3:
                raise ValueError("items[%d] polygon 需要至少 3 个 points_um" % idx)
            pts = [[snap_um(float(p[0]), dbu), snap_um(float(p[1]), dbu)] for p in pts_raw]
            items_out.append({"kind": "polygon", "layer": l_num, "datatype": d_num, "points_um": pts})
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            bboxes.append([min(xs), min(ys), max(xs), max(ys)])
        elif kind == "path":
            pts_raw = raw.get("points_um")
            if not isinstance(pts_raw, list) or len(pts_raw) < 2:
                raise ValueError("items[%d] path 需要至少 2 个 points_um" % idx)
            width = float(raw.get("width_um") or 0)
            if width <= 0:
                raise ValueError("items[%d] path 需要 width_um > 0" % idx)
            pts = [[snap_um(float(p[0]), dbu), snap_um(float(p[1]), dbu)] for p in pts_raw]
            item_p: dict[str, Any] = {
                "kind": "path",
                "layer": l_num,
                "datatype": d_num,
                "points_um": pts,
                "width_um": snap_um(width, dbu),
                "round_ends": bool(raw.get("round_ends", False)),
            }
            if raw.get("begin_ext_um") is not None:
                item_p["begin_ext_um"] = snap_um(float(raw["begin_ext_um"]), dbu)
            if raw.get("end_ext_um") is not None:
                item_p["end_ext_um"] = snap_um(float(raw["end_ext_um"]), dbu)
            items_out.append(item_p)
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            hw = width / 2.0
            bboxes.append([min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw])
        elif kind == "text":
            text_s = str(raw.get("string") or raw.get("text") or "")
            pos = raw.get("position_um") or raw.get("origin_um") or raw.get("point_um")
            if not text_s or not isinstance(pos, (list, tuple)) or len(pos) < 2:
                raise ValueError("items[%d] text 需要 string 和 position_um=[x,y]" % idx)
            px, py = snap_um(float(pos[0]), dbu), snap_um(float(pos[1]), dbu)
            item_t: dict[str, Any] = {
                "kind": "text",
                "layer": l_num,
                "datatype": d_num,
                "string": text_s,
                "x_um": px,
                "y_um": py,
            }
            if raw.get("size_um") is not None:
                item_t["size_um"] = snap_um(float(raw["size_um"]), dbu)
            items_out.append(item_t)
            bboxes.append([px, py, px, py])
        else:
            raise ValueError("items[%d] 不支持的图形类型 '%s'" % (idx, kind))

    return items_out, sorted(layers), union_bboxes(bboxes)


def _preview_draw_shapes(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    try:
        items, layers, bb = _normalize_shape_items(args, ctx.dbu, ctx=ctx)
    except Exception as exc:
        return {"summary": "绘制图形预检失败：%s" % exc, "affected_cell": cell}
    return {
        "summary": "将在 %s 的图层 %s 写入 %d 个图形（一次事务可撤销）" % (cell, ", ".join(layers), len(items)),
        "affected_cell": cell,
        "affected_layers": layers,
        "shape_count": len(items),
        "preview_bbox_um": bb,
    }


def _handle_draw_shapes(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元，请先打开版图或通过 cell_manage 创建单元。")
    try:
        items, layers, bb = _normalize_shape_items(args, ctx.dbu, ctx=ctx)
    except Exception as exc:
        return ToolResult.failure("图形参数无效：%s" % exc)
    if ctx.checkpoint.writes_count + len(items) > ctx.max_writes:
        return ToolResult.failure("本轮写入图形数超过安全上限（%d）。" % ctx.max_writes)

    res = ctx.call_klink("shape.insert_many", {"cell": cell, "items": items}) or {}
    if bb:
        try:
            ctx.call_klink(
                "view.highlight",
                {"boxes_um": [bb], "color": "#2563EB", "line_width": 2, "halo": True, "expire_s": 10},
            )
        except Exception:
            pass
    data = {
        "ok": True,
        "cell": cell,
        "inserted": len(items),
        "layers": layers,
        "bbox_um": bb,
        "klink_result": res,
        "saved": False,
    }
    return ToolResult.success(
        data,
        "已在 %s 的 %s 写入 %d 个图形（1 步可撤）" % (cell, ", ".join(layers), len(items)),
        writes=len(items),
        undo_steps=1,
        touched_layers=layers,
        written_bboxes=[bb] if bb else [],
    )


def _preview_cell_manage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action") or "create").lower()
    name = str(args.get("name") or args.get("cell") or "")
    return {"summary": "单元操作：%s '%s'" % (action, name), "affected_cell": name}


def _handle_cell_manage(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "create").strip().lower()
    if action == "create":
        name = str(args.get("name") or "").strip()
        if not name:
            return ToolResult.failure("create 需要非空单元名 name")
        res = ctx.call_klink("cell.create", {"name": name}) or {}
        actual = str(res.get("name") or name)
        return ToolResult.success(
            {"ok": True, "action": "create", "name": actual, "cell_index": res.get("cell_index")},
            "已新建子单元 `%s`" % actual,
            writes=1,
            undo_steps=1,
            created_cells=[actual],
        )
    if action == "rename":
        cell = str(args.get("cell") or args.get("name") or "").strip()
        new_name = str(args.get("new_name") or "").strip()
        if not cell or not new_name:
            return ToolResult.failure("rename 需要 cell 与 new_name")
        res = ctx.call_klink("cell.rename", {"cell": cell, "new_name": new_name}) or {}
        return ToolResult.success(
            {"ok": True, "action": "rename", "old": cell, "new": new_name, "result": res},
            "已将单元 `%s` 重命名为 `%s`" % (cell, new_name),
            writes=1,
            undo_steps=1,
        )
    if action == "delete":
        cell = str(args.get("cell") or args.get("name") or "").strip()
        if not cell:
            return ToolResult.failure("delete 需要指定 cell 单元名")
        res = ctx.call_klink(
            "cell.delete",
            {"cell": cell, "recursive": bool(args.get("recursive", False))},
        ) or {}
        return ToolResult.success(
            {"ok": True, "action": "delete", "cell": cell, "result": res},
            "已删除单元 `%s`" % cell,
            writes=1,
            undo_steps=1,
        )
    return ToolResult.failure("未知的 cell_manage action：%s" % action)


def _preview_place_instance(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    parent = str(args.get("parent") or ctx.active_cell or "当前单元")
    child = str(args.get("child") or "?")
    pos = args.get("position_um") or [0, 0]
    arr = args.get("array")
    arr_s = ""
    if isinstance(arr, dict):
        r = arr.get("rows") or arr.get("na") or 1
        c = arr.get("cols") or arr.get("nb") or 1
        arr_s = "（阵列 %sx%s）" % (r, c)
    return {
        "summary": "在 %s 中放置子单元 `%s` 于 %s%s" % (parent, child, pos, arr_s),
        "affected_cell": parent,
        "shape_count": 1,
    }


def _handle_place_instance(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    parent = ctx.resolve_cell(args.get("parent"))
    if not parent:
        return ToolResult.failure("无法确定父单元 parent")

    # Batch mode via items
    if isinstance(args.get("items"), list) and args["items"]:
        batch_items = []
        for item in args["items"]:
            if not isinstance(item, dict) or not item.get("child"):
                continue
            entry: dict[str, Any] = {"child": str(item["child"]).strip()}
            if isinstance(item.get("position_um"), (list, tuple)) and len(item["position_um"]) >= 2:
                entry["position_um"] = [
                    snap_um(float(item["position_um"][0]), ctx.dbu),
                    snap_um(float(item["position_um"][1]), ctx.dbu),
                ]
            if item.get("rotation") is not None:
                entry["rotation"] = float(item["rotation"])
            if item.get("mirror"):
                entry["mirror"] = True
            if isinstance(item.get("array"), dict):
                entry["array"] = item["array"]
            if item.get("library"):
                entry["library"] = str(item["library"])
            batch_items.append(entry)
        res = ctx.call_klink("instance.insert_many", {"parent": parent, "items": batch_items}) or {}
        bb = res.get("bbox_um")
        return ToolResult.success(
            {"ok": True, "parent": parent, "count": len(batch_items), "result": res, "saved": False},
            "已在 %s 批量放置 %d 个单元实例" % (parent, len(batch_items)),
            writes=len(batch_items),
            undo_steps=1,
            written_bboxes=[bb] if isinstance(bb, list) and len(bb) == 4 else [],
        )

    child = str(args.get("child") or "").strip()
    if not child:
        return ToolResult.failure("place_instance 需要指定已有子单元名 child")
    pos = args.get("position_um") or [0.0, 0.0]
    params: dict[str, Any] = {
        "parent": parent,
        "child": child,
        "position_um": [snap_um(float(pos[0]), ctx.dbu), snap_um(float(pos[1]), ctx.dbu)],
    }
    if args.get("rotation") is not None:
        params["rotation"] = float(args["rotation"])
    if args.get("mirror"):
        params["mirror"] = True
    if args.get("magnification") is not None:
        params["magnification"] = float(args["magnification"])
    if args.get("library"):
        params["library"] = str(args["library"])
    if isinstance(args.get("array"), dict):
        params["array"] = args["array"]
    if args.get("klink_id"):
        params["klink_id"] = str(args["klink_id"])

    res = ctx.call_klink("instance.insert", params) or {}
    bb = res.get("bbox_um")
    if isinstance(bb, list) and len(bb) == 4:
        try:
            ctx.call_klink(
                "view.highlight",
                {"boxes_um": [bb], "color": "#2563EB", "line_width": 2, "halo": True, "expire_s": 10},
            )
        except Exception:
            pass
    return ToolResult.success(
        {"ok": True, "parent": parent, "child": child, "position_um": params["position_um"], "bbox_um": bb, "result": res},
        "已在 %s 放置单元 `%s`（原点 %s）" % (parent, child, params["position_um"]),
        writes=1,
        undo_steps=1,
        written_bboxes=[bb] if isinstance(bb, list) and len(bb) == 4 else [],
    )


def _preview_place_pcell(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action") or "insert").lower()
    if action in ("list", "info"):
        return {"summary": "查询可用 PCell 列表与参数定义"}
    parent = str(args.get("parent") or ctx.active_cell or "当前单元")
    pcell = str(args.get("pcell") or "CIRCLE")
    lib = str(args.get("library") or "Basic")
    return {
        "summary": "在 %s 放置参数单元 %s.%s（位置 %s）" % (parent, lib, pcell, args.get("position_um") or [0, 0]),
        "affected_cell": parent,
        "shape_count": 1,
    }


def _handle_place_pcell(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "insert").strip().lower()
    library = str(args.get("library") or "Basic").strip()
    if action == "list":
        res = ctx.call_klink("pcell.list", {"library": library}) or {}
        return ToolResult.success(res, "已列出库 %s 的可用 PCell" % library)
    if action == "info":
        pcell = str(args.get("pcell") or "").strip()
        if not pcell:
            return ToolResult.failure("info 需要指定 pcell 名称（如 CIRCLE / TEXT / ARC / ROUND_PATH）")
        res = ctx.call_klink("pcell.info", {"library": library, "pcell": pcell}) or {}
        return ToolResult.success(res, "已查询 %s.%s 参数定义" % (library, pcell))

    ctx.refresh_layout_meta()
    parent = ctx.resolve_cell(args.get("parent"))
    if not parent:
        return ToolResult.failure("无法确定父单元 parent")
    pcell = str(args.get("pcell") or "").strip()
    if not pcell:
        return ToolResult.failure("place_pcell 需要指定 pcell（如 CIRCLE, DONUT, ARC, TEXT, ROUND_PATH）")

    pc_params = dict(args.get("params") or {})
    # Normalize layer parameter if provided as 'L/D' string, physical layer name ('M1'), or top-level layer
    if "layer" not in pc_params and args.get("layer") is not None:
        pc_params["layer"] = _resolve_ld_str(args.get("layer"), ctx, datatype=args.get("datatype"), default=(1, 0))
    elif isinstance(pc_params.get("layer"), str) and "/" not in pc_params["layer"]:
        pc_params["layer"] = _resolve_ld_str(pc_params["layer"], ctx, default=(1, 0))

    pos = args.get("position_um") or [0.0, 0.0]
    rpc_params: dict[str, Any] = {
        "parent": parent,
        "library": library,
        "pcell": pcell,
        "params": pc_params,
        "position_um": [snap_um(float(pos[0]), ctx.dbu), snap_um(float(pos[1]), ctx.dbu)],
    }
    if args.get("rotation") is not None:
        rpc_params["rotation"] = float(args["rotation"])
    if args.get("mirror"):
        rpc_params["mirror"] = True
    if isinstance(args.get("array"), dict):
        rpc_params["array"] = args["array"]

    res = ctx.call_klink("instance.insert_pcell", rpc_params) or {}
    undo_steps = 1
    converted = False
    if args.get("convert_to_static"):
        variant_cell = res.get("variant_cell") or res.get("child") or res.get("cell_index")
        if variant_cell is not None:
            try:
                ctx.call_klink("pcell.convert_to_static", {"cell": variant_cell, "prune_variant": True})
                undo_steps += 1
                converted = True
            except Exception:
                pass
    bb = res.get("bbox_um")
    if isinstance(bb, list) and len(bb) == 4:
        try:
            ctx.call_klink(
                "view.highlight",
                {"boxes_um": [bb], "color": "#2563EB", "line_width": 2, "halo": True, "expire_s": 10},
            )
        except Exception:
            pass
    return ToolResult.success(
        {"ok": True, "library": library, "pcell": pcell, "converted_static": converted, "result": res},
        "已放置 %s.%s%s" % (library, pcell, "（已固化为静态掩模多边形）" if converted else ""),
        writes=1,
        undo_steps=undo_steps,
        written_bboxes=[bb] if isinstance(bb, list) and len(bb) == 4 else [],
    )


def _preview_boolean(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    return {
        "summary": "在 %s 执行布尔运算：%s %s %s → %s"
        % (cell, args.get("layer_a"), str(args.get("op") or "").upper(), args.get("layer_b"), args.get("out_layer")),
        "affected_cell": cell,
        "affected_layers": [str(args.get("out_layer") or "")],
    }


def _handle_geometry_boolean(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元 cell")
    op = str(args.get("op") or "").strip().lower()
    if op not in ("and", "or", "xor", "not"):
        return ToolResult.failure("op 必须是 and / or / xor / not")
    raw_la = str(args.get("layer_a") or "").strip()
    raw_lb = str(args.get("layer_b") or "").strip()
    raw_out = str(args.get("out_layer") or "").strip()
    if not raw_la or not raw_lb:
        return ToolResult.failure("geometry_boolean 需要 layer_a 和 layer_b（支持 'L/D' 或工艺物理层名如 'M1'）")
    try:
        la = _resolve_ld_str(raw_la, ctx)
        lb = _resolve_ld_str(raw_lb, ctx)
        out_l = _resolve_ld_str(raw_out, ctx) if raw_out else ""
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    rpc_params: dict[str, Any] = {
        "a": {"cell": cell, "layer": la},
        "b": {"cell": str(args.get("cell_b") or cell), "layer": lb},
        "op": op,
    }
    if out_l:
        rpc_params["write_to"] = {"cell": str(args.get("out_cell") or cell), "layer": out_l}
    res = ctx.call_klink("geometry.boolean", rpc_params) or {}
    return ToolResult.success(
        {"ok": True, "op": op, "result": res},
        "已完成布尔运算 %s %s %s%s" % (la, op.upper(), lb, (" → " + out_l) if out_l else "（只读预览）"),
        writes=1 if out_l else 0,
        undo_steps=1 if out_l else 0,
        touched_layers=[out_l] if out_l else [],
    )


def _preview_edit_modify(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action") or "")
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    bb = args.get("bbox_um")
    sel_note = "（作用于当前画布选区）" if args.get("use_selection") else ""
    return {
        "summary": "版图修改：%s%s（单元 %s）" % (action, sel_note, cell),
        "affected_cell": cell,
        "preview_bbox_um": bb if isinstance(bb, list) and len(bb) == 4 else None,
    }


def _handle_edit_modify(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    action = str(args.get("action") or "").strip().lower()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元 cell")

    # Optional `use_selection=True`: auto-populate bbox_um (and layers when omitted) from KLayout canvas selection!
    sel_bbox: Optional[list[float]] = None
    sel_layers: list[str] = []
    if args.get("use_selection"):
        sel_bbox, sel_layers = _resolve_selection_bounds(ctx)
        if sel_bbox is None:
            return ToolResult.failure("当前 KLayout 画布没有选中对象，请先框选目标图形/实例或显式传入 bbox_um。")

    eff_bbox = [float(v) for v in args["bbox_um"]] if isinstance(args.get("bbox_um"), (list, tuple)) and len(args["bbox_um"]) == 4 else sel_bbox
    eff_layers: Optional[list[str]] = None
    try:
        if isinstance(args.get("layers"), list) and args["layers"]:
            eff_layers = [_resolve_ld_str(x, ctx) for x in args["layers"]]
        elif args.get("layer") is not None:
            eff_layers = [_resolve_ld_str(args.get("layer"), ctx, datatype=args.get("datatype"))]
        elif sel_layers and action in ("transform_shapes", "delete_shapes"):
            eff_layers = list(sel_layers)
    except ValueError as exc:
        return ToolResult.failure(str(exc))

    if action == "transform_shapes":
        params: dict[str, Any] = {"cell": cell}
        if args.get("move_um"):
            params["move_um"] = [snap_um(float(args["move_um"][0]), ctx.dbu), snap_um(float(args["move_um"][1]), ctx.dbu)]
        if args.get("rotation") is not None:
            params["rotation"] = float(args["rotation"])
        if args.get("mirror"):
            params["mirror"] = True
        if eff_layers:
            params["layers"] = eff_layers
        if eff_bbox:
            params["bbox_um"] = eff_bbox
        if "layers" not in params and "bbox_um" not in params:
            return ToolResult.failure("transform_shapes 必须指定 layers、bbox_um 或 use_selection=true 以防误动整张单元。")
        res = ctx.call_klink("shape.transform", params) or {}
        return ToolResult.success(
            res,
            "已变换 %s 中的图形%s" % (cell, "（当前选区）" if args.get("use_selection") else ""),
            writes=1,
            undo_steps=1,
            written_bboxes=[eff_bbox] if eff_bbox else [],
        )

    if action == "transform_instances":
        params = {"parent": cell}
        if args.get("move_um"):
            params["move_um"] = [snap_um(float(args["move_um"][0]), ctx.dbu), snap_um(float(args["move_um"][1]), ctx.dbu)]
        if args.get("rotation") is not None:
            params["rotation"] = float(args["rotation"])
        if args.get("mirror"):
            params["mirror"] = True
        if args.get("child"):
            params["child"] = str(args["child"])
        if eff_bbox:
            params["bbox_um"] = eff_bbox
        if "child" not in params and "bbox_um" not in params:
            return ToolResult.failure("transform_instances 必须指定 child、bbox_um 或 use_selection=true。")
        res = ctx.call_klink("instance.transform", params) or {}
        return ToolResult.success(
            res,
            "已变换 %s 中的子实例%s" % (cell, "（当前选区）" if args.get("use_selection") else ""),
            writes=1,
            undo_steps=1,
            written_bboxes=[eff_bbox] if eff_bbox else [],
        )

    if action == "change_layer":
        raw_fl = str(args.get("from_layer") or "").strip()
        if not raw_fl and len(sel_layers) == 1:
            raw_fl = sel_layers[0]
        raw_tl = str(args.get("to_layer") or "").strip()
        if not raw_fl or not raw_tl:
            return ToolResult.failure("change_layer 需要 from_layer（或单层选区）与 to_layer（支持 'L/D' 或物理层名如 'M2'）")
        try:
            fl = _resolve_ld_str(raw_fl, ctx)
            tl = _resolve_ld_str(raw_tl, ctx)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        params = {"cell": cell, "from_layer": fl, "to_layer": tl}
        if eff_bbox:
            params["bbox_um"] = eff_bbox
        res = ctx.call_klink("shape.change_layer", params) or {}
        return ToolResult.success(
            res,
            "已将 %s 从 %s 换层至 %s%s" % (cell, fl, tl, "（当前选区）" if args.get("use_selection") else ""),
            writes=1,
            undo_steps=1,
            touched_layers=[tl],
            written_bboxes=[eff_bbox] if eff_bbox else [],
        )

    if action == "delete_shapes":
        params = {"cell": cell, "dry_run": bool(args.get("dry_run", False))}
        if eff_layers:
            params["layers"] = eff_layers
        elif args.get("all_layers"):
            params["all_layers"] = True
        else:
            return ToolResult.failure("delete_shapes 需指定 layer/layers、use_selection=true（或显式 all_layers=true）以防误删")
        if eff_bbox:
            params["bbox_um"] = eff_bbox
        res = ctx.call_klink("shape.delete", params) or {}
        return ToolResult.success(
            res,
            "已删除 %s 中匹配的图形（可撤销）" % cell,
            writes=0 if params["dry_run"] else 1,
            undo_steps=0 if params["dry_run"] else 1,
        )

    if action == "delete_instances":
        params = {"parent": cell, "dry_run": bool(args.get("dry_run", False))}
        if args.get("child"):
            params["child"] = str(args["child"])
        if eff_bbox:
            params["bbox_um"] = eff_bbox
        if "child" not in params and "bbox_um" not in params:
            if not args.get("all"):
                return ToolResult.failure("delete_instances 需指定 child、bbox_um、use_selection=true（或显式 all=true）")
            params["all"] = True
        res = ctx.call_klink("instance.delete", params) or {}
        return ToolResult.success(
            res,
            "已删除 %s 中匹配的子实例（可撤销）" % cell,
            writes=0 if params["dry_run"] else 1,
            undo_steps=0 if params["dry_run"] else 1,
        )

    if action == "cell_flatten":
        params = {
            "cell": cell,
            "levels": int(args.get("levels") if args.get("levels") is not None else -1),
            "prune": bool(args.get("prune", False)),
            "dry_run": bool(args.get("dry_run", False)),
        }
        res = ctx.call_klink("cell.flatten", params) or {}
        return ToolResult.success(
            res,
            "已%s打平单元 %s（levels=%s）" % ("预检" if params["dry_run"] else "", cell, params["levels"]),
            writes=0 if params["dry_run"] else 1,
            undo_steps=0 if params["dry_run"] else 1,
        )

    return ToolResult.failure("未知的 edit_modify action：%s" % action)


def _preview_fill_region(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cell = str(args.get("cell") or ctx.active_cell or "当前单元")
    fc = str(args.get("fill_cell") or (args.get("auto_tile") or {}).get("cell_name") or "自动虚拟金属块")
    bb = None
    if isinstance(args.get("boxes_um"), list) and args["boxes_um"]:
        bb = union_bboxes([list(b) for b in args["boxes_um"] if isinstance(b, (list, tuple)) and len(b) == 4])
    return {
        "summary": "在 %s 使用填充单元 `%s` 执行 KLayout 原生区域平铺/Dummy Fill（1 步可撤销）" % (cell, fc),
        "affected_cell": cell,
        "preview_bbox_um": bb,
    }


def _handle_fill_region(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Wrap KLayout's native `pya.Cell#fill_region` (via `klink` `cell.fill_region`) for dummy fill & tiling."""
    ctx.refresh_layout_meta()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元 cell。")

    fill_cell = str(args.get("fill_cell") or "").strip()
    auto_tile = args.get("auto_tile") if isinstance(args.get("auto_tile"), dict) else None
    created_cells: list[str] = []
    touched_layers: list[str] = []
    undo_steps = 0

    if not fill_cell and auto_tile is not None:
        w = snap_um(float(auto_tile.get("width_um") or 2.0), ctx.dbu)
        h = snap_um(float(auto_tile.get("height_um") or w), ctx.dbu)
        if w <= 0 or h <= 0:
            return ToolResult.failure("auto_tile 的 width_um / height_um 必须大于 0。")
        try:
            tile_ld = _resolve_ld_str(auto_tile.get("layer") or "1/0", ctx, datatype=auto_tile.get("datatype"))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        l_num, d_num = parse_layer_spec(tile_ld)
        cname = str(auto_tile.get("cell_name") or ("DUMMY_%d_%d_%.2gx%.2g" % (l_num, d_num, w, h))).strip()
        cname = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in cname)
        existing_cells: set[str] = set()
        try:
            cl = ctx.call_klink("cell.list", {"limit": 500}, 2.0) or {}
            for c_item in cl.get("cells") or []:
                if isinstance(c_item, dict) and c_item.get("name"):
                    existing_cells.add(str(c_item["name"]))
                elif isinstance(c_item, str):
                    existing_cells.add(c_item)
        except Exception:
            pass
        if cname in existing_cells and not auto_tile.get("cell_name"):
            base_c = cname
            n = 2
            while ("%s_%d" % (base_c, n)) in existing_cells:
                n += 1
            cname = "%s_%d" % (base_c, n)
        if cname not in existing_cells:
            ctx.call_klink("cell.create", {"name": cname})
            ctx.call_klink("layer.ensure", {"layer": l_num, "datatype": d_num})
            ctx.call_klink(
                "shape.insert_many",
                {"cell": cname, "items": [{"kind": "box", "layer": l_num, "datatype": d_num, "bbox_um": [0.0, 0.0, w, h]}]},
            )
            created_cells.append(cname)
            touched_layers.append(tile_ld)
            undo_steps += 2
        fill_cell = cname

    if not fill_cell:
        return ToolResult.failure("fill_region 需要指定已有 fill_cell，或提供 auto_tile={layer, width_um, height_um} 自动生成虚拟填充子单元。")

    rpc_params: dict[str, Any] = {"cell": cell, "fill_cell": fill_cell}
    boxes = list(args.get("boxes_um") or [])
    if args.get("use_selection") and not boxes:
        sel_bb, _ = _resolve_selection_bounds(ctx)
        if sel_bb:
            boxes.append(sel_bb)
    if boxes:
        rpc_params["boxes_um"] = [snap_bbox([float(v) for v in b], ctx.dbu) for b in boxes if isinstance(b, (list, tuple)) and len(b) == 4]
    if isinstance(args.get("polygons_um"), list) and args["polygons_um"]:
        rpc_params["polygons_um"] = args["polygons_um"]
    if isinstance(args.get("circles_um"), list) and args["circles_um"]:
        rpc_params["circles_um"] = args["circles_um"]
    try:
        if isinstance(args.get("region_layers"), list) and args["region_layers"]:
            rpc_params["region_layers"] = [_resolve_ld_str(x, ctx) for x in args["region_layers"]]
        if not any(k in rpc_params for k in ("boxes_um", "polygons_um", "circles_um", "region_layers")):
            return ToolResult.failure("fill_region 需要提供填充区域：boxes_um / polygons_um / circles_um / region_layers 或 use_selection=true。")

        if isinstance(args.get("exclude_layers"), list) and args["exclude_layers"]:
            rpc_params["exclude_layers"] = [_resolve_ld_str(x, ctx) for x in args["exclude_layers"]]
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    if args.get("exclude_margin_um") is not None:
        rpc_params["exclude_margin_um"] = max(0.0, float(args["exclude_margin_um"]))
    if isinstance(args.get("fc_bbox_um"), (list, tuple)) and len(args["fc_bbox_um"]) == 4:
        rpc_params["fc_bbox_um"] = snap_bbox([float(v) for v in args["fc_bbox_um"]], ctx.dbu)
    row_step: Optional[list[float]] = None
    col_step: Optional[list[float]] = None
    if isinstance(args.get("row_step_um"), (list, tuple)) and len(args["row_step_um"]) == 2:
        row_step = [snap_um(float(args["row_step_um"][0]), ctx.dbu), snap_um(float(args["row_step_um"][1]), ctx.dbu)]
    if isinstance(args.get("column_step_um"), (list, tuple)) and len(args["column_step_um"]) == 2:
        col_step = [snap_um(float(args["column_step_um"][0]), ctx.dbu), snap_um(float(args["column_step_um"][1]), ctx.dbu)]
    # Friendly shorthand: pitch_x_um / pitch_y_um -> KLayout row_step (+X) & column_step (+Y)
    if row_step is None and args.get("pitch_x_um") is not None:
        px = snap_um(float(args["pitch_x_um"]), ctx.dbu)
        if px > 0:
            row_step = [px, 0.0]
    if col_step is None and args.get("pitch_y_um") is not None:
        py = snap_um(float(args["pitch_y_um"]), ctx.dbu)
        if py > 0:
            col_step = [0.0, py]
    # KLayout Cell.fill_region requires row_step.x > 0 and column_step.y > 0; auto-swap if caller inverted row/col axes
    if row_step is not None and col_step is not None:
        if row_step[0] <= 0 and row_step[1] > 0 and col_step[0] > 0 and col_step[1] <= 0:
            row_step, col_step = col_step, row_step
    if row_step is not None:
        rpc_params["row_step_um"] = row_step
    if col_step is not None:
        rpc_params["column_step_um"] = col_step
    if isinstance(args.get("origin_um"), (list, tuple)) and len(args["origin_um"]) == 2:
        rpc_params["origin_um"] = [snap_um(float(args["origin_um"][0]), ctx.dbu), snap_um(float(args["origin_um"][1]), ctx.dbu)]

    res = ctx.call_klink("cell.fill_region", rpc_params, timeout=45.0) or {}
    undo_steps += 1
    placed = int(res.get("placed") or 0)
    rem_area = float(res.get("remaining_area_um2") or 0.0)
    written_bbs = list(rpc_params.get("boxes_um") or [])
    summary = "已在 %s 使用 `%s` 铺设 %d 颗填充单元（剩余未覆盖面积 %.1f µm²）" % (cell, fill_cell, placed, rem_area)
    return ToolResult.success(
        {"ok": True, "fill_cell": fill_cell, **res},
        summary,
        writes=max(1, placed),
        undo_steps=undo_steps,
        created_cells=created_cells,
        touched_layers=touched_layers,
        written_bboxes=written_bbs,
    )


def _preview_layout_import(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = str(args.get("path") or "").strip()
    action = str(args.get("action") or "inspect").strip().lower()
    conflict = str(args.get("on_conflict") or "rename").strip().lower()
    from pathlib import Path

    fname = Path(path).name if path else "目标文件"
    if action == "inspect":
        return {"summary": "只读检视外部版图文件 `%s`（不修改当前画布）" % fname}
    return {
        "summary": "将外部版图 `%s` 合并导入当前活动版图（冲突策略：%s，1 步可撤）" % (fname, conflict),
        "affected_cell": ctx.active_cell or "当前版图",
    }


def _handle_layout_import(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Inspect (`layout.file_info`) or merge (`layout.import_file`) an external GDS/OASIS file."""
    from pathlib import Path

    action = str(args.get("action") or "inspect").strip().lower()
    raw_path = str(args.get("path") or "").strip().strip('"')
    if not raw_path:
        return ToolResult.failure("layout_import 需要提供外部版图文件路径 path。")

    p = Path(raw_path).expanduser()
    if not p.is_absolute() and ctx.layout_path:
        cand = Path(ctx.layout_path).parent / p
        if cand.is_file():
            p = cand
    abs_path = str(p.resolve()) if p.exists() else str(p)

    if action == "inspect":
        detail = str(args.get("detail") or "summary").strip().lower()
        if detail not in ("summary", "counts"):
            detail = "summary"
        res = ctx.call_klink("layout.file_info", {"path": abs_path, "detail": detail}, timeout=30.0) or {}
        tops = res.get("top_cells") or []
        layers = res.get("layers") or []
        return ToolResult.success(
            res,
            "已无污染检视 `%s`（dbu=%s，%d 单元，%d 图层，顶层：%s）"
            % (Path(abs_path).name, res.get("dbu"), int(res.get("cells_total") or 0), len(layers), ", ".join(tops[:4]) or "-"),
        )

    if action == "merge":
        conflict = str(args.get("on_conflict") or "rename").strip().lower()
        if conflict not in ("rename", "add", "overwrite", "skip"):
            return ToolResult.failure("on_conflict 必须是 rename / add / overwrite / skip")
        rpc_params: dict[str, Any] = {
            "path": abs_path,
            "on_conflict": conflict,
            "create_other_layers": bool(args.get("create_other_layers", True)),
        }
        raw_map = args.get("layer_map")
        if isinstance(raw_map, list) and raw_map:
            norm_map = []
            for idx, ent in enumerate(raw_map):
                if not isinstance(ent, dict) or not ent.get("from") or not ent.get("to"):
                    return ToolResult.failure("layer_map[%d] 需要 {from, to}" % idx)
                norm_map.append(
                    {
                        "from": _resolve_ld_str(ent["from"], ctx),
                        "to": _resolve_ld_str(ent["to"], ctx),
                    }
                )
            rpc_params["layer_map"] = norm_map

        res = ctx.call_klink("layout.import_file", rpc_params, timeout=45.0) or {}
        added = int(res.get("cells_added") or 0)
        new_cells = [str(c) for c in (res.get("new_cells") or [])]
        new_layers = [str(ly) for ly in (res.get("layers_added") or [])]
        return ToolResult.success(
            {"ok": True, **res},
            "已合并导入 `%s`：新增 %d 单元（%s），冲突策略=%s（1 步可撤）"
            % (Path(abs_path).name, added, ", ".join(new_cells[:5]) or "无新增", conflict),
            writes=max(1, added),
            undo_steps=1,
            created_cells=new_cells[:20],
            touched_layers=new_layers,
        )

    return ToolResult.failure("未知的 layout_import action：%s（支持 inspect / merge）" % action)


def _handle_port_anchor_mark(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "add_ruler").strip().lower()
    if action == "add_ruler":
        pts = args.get("points_um")
        if not isinstance(pts, list) or len(pts) < 2:
            return ToolResult.failure("add_ruler 需要至少 2 个 points_um=[[x1,y1],[x2,y2]]")
        params: dict[str, Any] = {"points_um": [[float(p[0]), float(p[1])] for p in pts]}
        if args.get("text"):
            params["text"] = str(args["text"])
        if args.get("style"):
            params["style"] = str(args["style"])
        res = ctx.call_klink("annotation.insert", params) or {}
        return ToolResult.success(res, "已添加测量标尺（不写入 GDS）")
    if action == "list_rulers":
        res = ctx.call_klink("annotation.list", {}) or {}
        return ToolResult.success(res, "已读取画布标尺列表")
    if action == "clear_rulers":
        res = ctx.call_klink("annotation.clear", {"confirm": True}) or {}
        return ToolResult.success(res, "已清除画布标尺")
    if action == "mark_port":
        cell = ctx.resolve_cell(args.get("cell"))
        center = args.get("center_um")
        if not cell or not isinstance(center, list) or len(center) != 2:
            return ToolResult.failure("mark_port 需要 cell 与 center_um=[x,y]")
        params = {
            "cell": cell,
            "center_um": [snap_um(float(center[0]), ctx.dbu), snap_um(float(center[1]), ctx.dbu)],
            "name": str(args.get("name") or "P1"),
            "orientation": float(args.get("orientation") or 0),
            "width_um": float(args.get("width_um") or 5.0),
            "port_type": str(args.get("port_type") or "electrical"),
        }
        if args.get("target_layer"):
            params["target_layer"] = _resolve_ld_str(args["target_layer"], ctx)
        res = ctx.call_klink("port.mark", params) or {}
        return ToolResult.success(res, "已在 %s 标记端口 `%s`" % (cell, params["name"]), writes=1, undo_steps=1)
    if action == "list_ports":
        res = ctx.call_klink("port.list", {}) or {}
        return ToolResult.success(res, "已列出端口标记")
    return ToolResult.failure("未知的 port_anchor_mark action：%s" % action)


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="cell_manage",
            title="管理单元层次",
            description="创建新子单元（create）、重命名（rename）或删除单元（delete）。重复结构优先建独立子单元再实例化。",
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {"type": "string", "enum": ["create", "rename", "delete"]},
                    "name": {"type": "string", "description": "新单元名（create）"},
                    "cell": {"type": "string", "description": "目标单元名（rename/delete）"},
                    "new_name": {"type": "string", "description": "新名称（rename）"},
                    "recursive": {"type": "boolean", "description": "delete 时是否递归删除"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=lambda a: RISK_DESTRUCTIVE if str(a.get("action") or "").lower() == "delete" else RISK_MUTATE,
            handler=_handle_cell_manage,
            preview=_preview_cell_manage,
        )
    )
    registry.register(
        ToolDef(
            name="draw_shapes",
            title="批量绘制几何图形",
            description=(
                "在指定单元中以单次原子事务批量写入矩形（box）、多边形（polygon）、走线路径（path）或注释文字（text），"
                "所有坐标 µm 自动吸附制造网格。可用 items 数组混合多图层多类型，或直接传 boxes_um/bbox_um/points_um + layer。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string", "description": "目标单元名（省略则用当前活动单元）"},
                    "layer": {"description": "默认图层，如 '2/0' 或整数"},
                    "datatype": {"type": "integer"},
                    "boxes_um": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    },
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "points_um": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "width_um": {"type": "number", "description": "配合 points_um 画 path 时的线宽 µm"},
                    "round_ends": {"type": "boolean"},
                    "items": {
                        "type": "array",
                        "description": "批量图形列表：每项含 kind(box|polygon|path|text), layer('L/D'), 及 bbox_um/points_um/width_um/string",
                        "items": {"type": "object"},
                    },
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_draw_shapes,
            preview=_preview_draw_shapes,
        )
    )
    registry.register(
        ToolDef(
            name="place_instance",
            title="放置单元实例或阵列",
            description=(
                "在 parent 单元中实例化已有 child 单元（单颗或阵列，支持旋转/镜像）。"
                "复刻已有焊盘/器件必须用本工具，严禁用大矩形冒充。"
                "array 支持 {rows,cols,pitch_x_um,pitch_y_um} 或 {na,nb,a_um,b_um}。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "parent": {"type": "string"},
                    "child": {"type": "string"},
                    "position_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                    "magnification": {"type": "number"},
                    "library": {"type": "string"},
                    "array": {"type": "object"},
                    "klink_id": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "object"}, "description": "批量放置多个实例"},
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_place_instance,
            preview=_preview_place_instance,
        )
    )
    registry.register(
        ToolDef(
            name="place_pcell",
            title="放置参数单元（圆/弧/掩模文字）",
            description=(
                "放置 KLayout 标准参数单元（默认 Basic 库：CIRCLE、DONUT、ARC、PIE、TEXT、ROUND_PATH 等），"
                "支持 convert_to_static=true 一键固化为静态掩模多边形。"
                "也支持 action='list' 或 action='info' 查询可用 PCell 与精确参数名。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["insert", "list", "info"], "default": "insert"},
                    "parent": {"type": "string"},
                    "library": {"type": "string", "default": "Basic"},
                    "pcell": {"type": "string", "description": "如 CIRCLE, DONUT, ARC, TEXT, ROUND_PATH"},
                    "layer": {"description": "快捷图层 'L/D'（会自动写入 params.layer）"},
                    "params": {"type": "object", "description": "PCell 参数字典（可先用 action='info' 查参数名）"},
                    "position_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                    "array": {"type": "object"},
                    "convert_to_static": {"type": "boolean", "description": "放完后是否固化为静态多边形（掩模推荐）"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=lambda a: RISK_READ if str(a.get("action") or "insert").lower() in ("list", "info") else RISK_MUTATE,
            handler=_handle_place_pcell,
            preview=_preview_place_pcell,
        )
    )
    registry.register(
        ToolDef(
            name="geometry_boolean",
            title="执行图层布尔运算",
            description="在指定单元中对两个图层执行布尔运算（and/or/xor/not），并将结果写入 out_layer（不传 out_layer 时仅预览统计）。",
            parameters={
                "type": "object",
                "required": ["layer_a", "layer_b", "op"],
                "properties": {
                    "cell": {"type": "string"},
                    "layer_a": {"type": "string", "description": "如 '1/0'"},
                    "layer_b": {"type": "string", "description": "如 '2/0'"},
                    "op": {"type": "string", "enum": ["and", "or", "xor", "not"]},
                    "out_layer": {"type": "string", "description": "输出图层 'L/D'"},
                    "cell_b": {"type": "string"},
                    "out_cell": {"type": "string"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=lambda a: RISK_MUTATE if str(a.get("out_layer") or "").strip() else RISK_READ,
            handler=_handle_geometry_boolean,
            preview=_preview_boolean,
        )
    )
    registry.register(
        ToolDef(
            name="edit_modify",
            title="平移/换层/删除/打平图形或实例",
            description=(
                "修改已有版图对象：transform_shapes、transform_instances、change_layer、delete_shapes、"
                "delete_instances、cell_flatten。支持工艺物理层名（如 'M1'）与 use_selection=true 直接就地修改画布当前选中对象，所有操作可撤销。"
            ),
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "transform_shapes",
                            "transform_instances",
                            "change_layer",
                            "delete_shapes",
                            "delete_instances",
                            "cell_flatten",
                        ],
                    },
                    "use_selection": {"type": "boolean", "description": "设为 true 直接作用于 KLayout 画布当前框选对象"},
                    "cell": {"type": "string"},
                    "child": {"type": "string"},
                    "layers": {"type": "array", "items": {"type": "string"}},
                    "layer": {"description": "单层 'L/D' 或物理层名"},
                    "datatype": {"type": "integer"},
                    "all_layers": {"type": "boolean"},
                    "all": {"type": "boolean"},
                    "from_layer": {"type": "string"},
                    "to_layer": {"type": "string"},
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "move_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                    "levels": {"type": "integer", "description": "cell_flatten 展开层级（-1 表示全部展开）"},
                    "prune": {"type": "boolean", "description": "cell_flatten 后是否清理未引用子单元"},
                    "dry_run": {"type": "boolean"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=lambda a: RISK_DESTRUCTIVE
            if str(a.get("action") or "").lower() in ("delete_shapes", "delete_instances") and not a.get("dry_run")
            else RISK_MUTATE,
            handler=_handle_edit_modify,
            preview=_preview_edit_modify,
        )
    )
    registry.register(
        ToolDef(
            name="fill_region",
            title="区域平铺与虚拟金属填充 (Dummy Fill)",
            description=(
                "调用 KLayout 原生 Fill Utility (`cell.fill_region`) 在指定区域（boxes_um/polygons_um/circles_um/region_layers 或当前选区）"
                "按阵列铺设填充单元（支持 exclude_layers 与 exclude_margin_um 自动避让已有电路，支持 auto_tile 自动建虚拟金属子单元，单步可撤销）。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string", "description": "目标父单元名（默认当前活动单元）"},
                    "fill_cell": {"type": "string", "description": "已有填充子单元名"},
                    "auto_tile": {
                        "type": "object",
                        "description": "若尚未建填充子单元，可传 {layer:'M1', width_um:2.0, height_um:2.0, cell_name:'DUMMY_M1'} 自动生成",
                        "properties": {
                            "layer": {"type": "string"},
                            "width_um": {"type": "number"},
                            "height_um": {"type": "number"},
                            "cell_name": {"type": "string"},
                        },
                    },
                    "use_selection": {"type": "boolean", "description": "设为 true 使用当前画布选区外框作为填充区域"},
                    "boxes_um": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "polygons_um": {"type": "array"},
                    "circles_um": {"type": "array"},
                    "region_layers": {"type": "array", "items": {"type": "string"}},
                    "exclude_layers": {"type": "array", "items": {"type": "string"}, "description": "自动避让的已有电路图层（支持物理层名）"},
                    "exclude_margin_um": {"type": "number", "description": "相对避让层的安全隔离间隙 µm"},
                    "pitch_x_um": {"type": "number", "description": "快捷水平步距 µm（自动映射为 row_step_um=[pitch_x, 0]）"},
                    "pitch_y_um": {"type": "number", "description": "快捷垂直步距 µm（自动映射为 column_step_um=[0, pitch_y]）"},
                    "row_step_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "同行水平步进向量 [dx, dy]（KLayout 要求 dx > 0，如 [4, 0]）"},
                    "column_step_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "同列垂直步进向量 [dx, dy]（KLayout 要求 dy > 0，如 [0, 4]）"},
                    "fc_bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "origin_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_fill_region,
            preview=_preview_fill_region,
        )
    )
    registry.register(
        ToolDef(
            name="layout_import",
            title="检视或合并外部 IP/库版图 (GDS/OAS)",
            description=(
                "外部 GDS/OASIS 库文件导入工作流："
                "action='inspect' 调用 `layout.file_info` 在不污染当前画布的前提下检视外部文件的单元列表、图层、DBU 与外框；"
                "action='merge' 调用 `layout.import_file` 将外部 IP/焊盘库合并到当前活动版图（支持 on_conflict=rename|skip|overwrite|add、"
                "layer_map 读入重映射及物理层名如 'M1'，1 步可撤销）。"
            ),
            parameters={
                "type": "object",
                "required": ["path"],
                "properties": {
                    "action": {"type": "string", "enum": ["inspect", "merge"], "default": "inspect"},
                    "path": {"type": "string", "description": "外部 .gds / .oas 文件路径（支持绝对路径或相对当前版图目录的路径）"},
                    "detail": {"type": "string", "enum": ["summary", "counts"], "default": "summary", "description": "仅 inspect：是否按层统计图形类型数量"},
                    "on_conflict": {
                        "type": "string",
                        "enum": ["rename", "skip", "overwrite", "add"],
                        "default": "rename",
                        "description": "仅 merge：同名单元冲突策略（默认 rename 防覆盖）",
                    },
                    "layer_map": {
                        "type": "array",
                        "description": "仅 merge：读入图层映射 [{from: '1/0', to: 'M1'}, ...]",
                        "items": {
                            "type": "object",
                            "required": ["from", "to"],
                            "properties": {
                                "from": {"type": "string"},
                                "to": {"type": "string"},
                            },
                        },
                    },
                    "create_other_layers": {"type": "boolean", "default": True, "description": "仅 merge：是否保留未在 layer_map 中列出的其余图层"},
                },
            },
            risk=RISK_MUTATE,
            risk_resolver=lambda a: RISK_READ if str(a.get("action") or "inspect").strip().lower() == "inspect" else RISK_MUTATE,
            handler=_handle_layout_import,
            preview=_preview_layout_import,
        )
    )
    registry.register(
        ToolDef(
            name="port_anchor_mark",
            title="端口与标尺标注",
            description="添加/查看/清除测量标尺（add_ruler/list_rulers/clear_rulers，不写 GDS），或标记/列出电学/光学端口（mark_port/list_ports）。",
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {"type": "string", "enum": ["add_ruler", "list_rulers", "clear_rulers", "mark_port", "list_ports"]},
                    "points_um": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "text": {"type": "string"},
                    "style": {"type": "string"},
                    "cell": {"type": "string"},
                    "center_um": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "name": {"type": "string"},
                    "orientation": {"type": "number"},
                    "width_um": {"type": "number"},
                    "port_type": {"type": "string"},
                    "target_layer": {"type": "string"},
                },
            },
            risk=RISK_VIEW,
            risk_resolver=lambda a: RISK_READ
            if str(a.get("action") or "").lower() in ("list_rulers", "list_ports")
            else (RISK_MUTATE if str(a.get("action") or "").lower() == "mark_port" else RISK_VIEW),
            handler=_handle_port_anchor_mark,
            llm_exposed=False,  # Superseded by unified `port_anchor_manage` for LLM; kept for MCP/legacy compat
        )
    )
