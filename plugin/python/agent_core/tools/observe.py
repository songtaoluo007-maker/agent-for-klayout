"""Read-only observation, spatial occupancy, viewport navigation, and project tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ..events import RISK_EXTERNAL, RISK_READ, RISK_VIEW
from .registry import ToolContext, ToolDef, ToolRegistry, ToolResult, parse_layer_spec, union_bboxes


def _as_bbox_um(obj: Any, dbu: float = 0.001) -> Optional[list[float]]:
    if not isinstance(obj, dict):
        return None
    box = obj.get("bbox_um")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            return [round(float(v), 4) for v in box]
        except (TypeError, ValueError):
            return None
    box = obj.get("bbox_dbu")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            s = float(dbu or 0.001)
            return [round(float(v) * s, 4) for v in box]
        except (TypeError, ValueError):
            return None
    return None


def _handle_layout_inspect(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    info = ctx.refresh_layout_meta()
    if not info or not info.get("has_view"):
        return ToolResult.success(
            {"has_view": False},
            "当前 KLayout 中没有打开的版图视图。",
        )
    vp = {}
    try:
        vp = ctx.call_klink("view.viewport", {}) or {}
    except Exception:
        vp = {}
    layer_list = []
    try:
        res_l = ctx.call_klink("layer.list", {}) or {}
        if isinstance(res_l, dict) and isinstance(res_l.get("layers"), list):
            layer_list = res_l["layers"]
    except Exception:
        layer_list = info.get("layers") or []

    layers_out = []
    for ly in layer_list[:64]:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            layers_out.append(
                {
                    "ld": "%s/%s" % (ly.get("layer"), ly.get("datatype", 0)),
                    "name": str(ly.get("name") or ""),
                }
            )
        elif ly is not None:
            layers_out.append({"ld": str(ly), "name": ""})

    raw_file = str(info.get("file") or "")
    fname = Path(raw_file).name if raw_file else "(未保存)"
    data = {
        "has_view": True,
        "file": raw_file or "(未保存)",
        "file_name": fname,
        "active_cell": info.get("cell") or "",
        "dbu_um": ctx.dbu,
        "top_cells": info.get("top_cells") or [],
        "layer_count": len(layer_list),
        "layers": layers_out,
        "viewport_bbox_um": vp.get("bbox_um"),
        "viewport_px": [vp.get("width_px"), vp.get("height_px")] if vp else None,
    }
    summary = "已检查版图 %s（活动单元 %s，dbu=%s µm，%d 个图层）" % (
        fname,
        data["active_cell"] or "—",
        ctx.dbu,
        len(layer_list),
    )
    return ToolResult.success(data, summary)


def _handle_cell_tree(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    ctx.refresh_layout_meta()
    prefix = str(args.get("name_prefix") or "").strip()
    top_only = bool(args.get("top_only", False))
    max_depth = int(args.get("max_depth") or 6)
    list_params: dict[str, Any] = {"with_bbox": True, "limit": 200}
    if prefix:
        list_params["name_prefix"] = prefix
    if top_only:
        list_params["top_only"] = True
    cells_raw = ctx.call_klink("cell.list", list_params) or {}
    rows = []
    bboxes = []
    for item in (cells_raw.get("cells") or [])[:100]:
        if not isinstance(item, dict):
            continue
        bb = _as_bbox_um(item, ctx.dbu)
        if bb:
            bboxes.append(bb)
        rows.append(
            {
                "name": str(item.get("name") or item.get("cell") or ""),
                "bbox_um": bb,
                "is_top": bool(item.get("is_top", False)),
                "instances": item.get("instances"),
            }
        )
    tree = None
    if not prefix:
        try:
            tree_params: dict[str, Any] = {"max_depth": max_depth, "max_nodes": 200}
            if args.get("root"):
                tree_params["root"] = str(args["root"])
            tree = ctx.call_klink("cell.tree", tree_params)
        except Exception:
            tree = None
    if bboxes and not ctx.existing_bboxes:
        ctx.existing_bboxes = list(bboxes[:50])
    data = {
        "total": cells_raw.get("total", len(rows)),
        "cells": rows,
        "tree": tree,
    }
    return ToolResult.success(data, "查到 %d 个单元（%s）" % (data["total"], prefix or "全部"))


def _handle_instance_query(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    parent = ctx.resolve_cell(args.get("parent"))
    if not parent:
        return ToolResult.failure("无法确定父单元，请指定 parent 或先打开版图。")
    params: dict[str, Any] = {"parent": parent, "limit": int(args.get("limit") or 120)}
    if args.get("child"):
        params["child"] = str(args["child"]).strip()
    if isinstance(args.get("bbox_um"), list) and len(args["bbox_um"]) == 4:
        params["bbox_um"] = [float(v) for v in args["bbox_um"]]
    raw = ctx.call_klink("instance.query", params) or {}
    items_out = []
    for inst in (raw.get("instances") or [])[:80]:
        if not isinstance(inst, dict):
            continue
        rec: dict[str, Any] = {
            "child": str(inst.get("child") or inst.get("cell") or ""),
            "origin_um": inst.get("origin_um") or inst.get("position_um"),
            "bbox_um": _as_bbox_um(inst, ctx.dbu),
        }
        if inst.get("array"):
            rec["array"] = inst["array"]
        if inst.get("rotation"):
            rec["rotation"] = inst["rotation"]
        if inst.get("mirror"):
            rec["mirror"] = True
        if inst.get("klink_id"):
            rec["klink_id"] = inst["klink_id"]
        items_out.append(rec)
    data = {"parent": parent, "count": len(items_out), "instances": items_out}
    return ToolResult.success(data, "在 %s 中查到 %d 个子实例" % (parent, len(items_out)))


def _handle_shape_summary(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定目标单元。")
    params: dict[str, Any] = {"cell": cell, "limit": int(args.get("limit") or 200)}
    if isinstance(args.get("bbox_um"), list) and len(args["bbox_um"]) == 4:
        dbu = ctx.dbu or 0.001
        params["bbox_dbu"] = [int(round(float(v) / dbu)) for v in args["bbox_um"]]
    if isinstance(args.get("layers"), list) and args["layers"]:
        params["layers"] = [str(x) for x in args["layers"]]
    raw = ctx.call_klink("shape.query", params) or {}
    shapes = raw.get("shapes") or []
    by_layer: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    bboxes: list[list[float]] = []
    for sh in shapes:
        if not isinstance(sh, dict):
            continue
        k = str(sh.get("kind") or sh.get("type") or "shape")
        by_kind[k] = by_kind.get(k, 0) + 1
        ly = sh.get("layer")
        if ly is not None:
            ld = "%s/%s" % (ly, sh.get("datatype", 0)) if not isinstance(ly, str) else ly
            by_layer[ld] = by_layer.get(ld, 0) + 1
        bb = _as_bbox_um(sh, ctx.dbu)
        if bb:
            bboxes.append(bb)
    union = union_bboxes(bboxes)
    data = {
        "cell": cell,
        "total": raw.get("total", len(shapes)),
        "sampled": len(shapes),
        "by_kind": by_kind,
        "by_layer": by_layer,
        "union_bbox_um": union,
    }
    return ToolResult.success(data, "汇总 %s 图形：%d 个（不含原始顶点）" % (cell, data["total"]))


def _handle_selection_get(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = ctx.call_klink("selection.get", {"limit": int(args.get("limit") or 80)}) or {}
    objects = raw.get("objects") or []
    summary_items = []
    bboxes = []
    for obj in objects[:40]:
        if not isinstance(obj, dict):
            continue
        shape = obj.get("shape") if isinstance(obj.get("shape"), dict) else {}
        bb = _as_bbox_um(obj, ctx.dbu) or _as_bbox_um(shape, ctx.dbu)
        if bb:
            bboxes.append(bb)
        summary_items.append(
            {
                "kind": obj.get("kind") or shape.get("type") or "object",
                "cell": obj.get("target_cell") or obj.get("cell") or "",
                "layer": obj.get("layer") or shape.get("layer"),
                "bbox_um": bb,
            }
        )
    data = {
        "count": int(raw.get("count") or len(objects)),
        "union_bbox_um": union_bboxes(bboxes),
        "items": summary_items,
    }
    if data["count"] == 0:
        return ToolResult.success(data, "当前画布没有选中对象")
    return ToolResult.success(data, "当前选中 %d 个对象" % data["count"])


def _handle_region_occupancy(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Inspect occupied footprint in parent cell and suggest collision-free N/S/E/W slots."""
    ctx.refresh_layout_meta()
    region_name = str(args.get("region_name") or "").strip()
    if region_name:
        try:
            occ = ctx.call_klink(
                "region.occupancy",
                {
                    "name": region_name,
                    **({"layers": args["layers"]} if args.get("layers") else {}),
                },
            )
            return ToolResult.success(occ, "已检查命名区域 %s 的占用情况" % region_name)
        except Exception as exc:
            return ToolResult.failure("查询区域 %s 失败：%s" % (region_name, exc))

    parent = ctx.resolve_cell(args.get("cell"))
    if not parent:
        return ToolResult.failure("无法确定活动单元。")
    req_w = float(args.get("needed_width_um") or 200.0)
    req_h = float(args.get("needed_height_um") or 200.0)
    margin = float(args.get("margin_um") or 50.0)

    obstacles: list[list[float]] = []
    try:
        cells = ctx.call_klink("cell.list", {"with_bbox": True, "limit": 200}) or {}
        for item in cells.get("cells") or []:
            if isinstance(item, dict) and str(item.get("name") or "") == parent:
                bb = _as_bbox_um(item, ctx.dbu)
                if bb:
                    obstacles.append(bb)
                break
    except Exception:
        pass
    try:
        insts = ctx.call_klink("instance.query", {"parent": parent, "limit": 200}) or {}
        for inst in insts.get("instances") or []:
            bb = _as_bbox_um(inst, ctx.dbu)
            if bb:
                obstacles.append(bb)
    except Exception:
        pass

    ctx.existing_bboxes = list(obstacles[:60])
    overall = union_bboxes(obstacles)
    if overall is None:
        # Empty layout: origin is wide open!
        slot = [round(-req_w / 2.0, 3), round(-req_h / 2.0, 3), round(req_w / 2.0, 3), round(req_h / 2.0, 3)]
        data = {
            "cell": parent,
            "is_empty": True,
            "occupied_bbox_um": None,
            "recommended_slots": {"center": slot},
        }
        return ToolResult.success(data, "当前单元 %s 为空，原点周边均可自由布局" % parent)

    ol, ob, or_, ot = overall
    cx = round((ol + or_) / 2.0, 3)
    cy = round((ob + ot) / 2.0, 3)
    slots = {
        "west": [round(ol - margin - req_w, 3), round(cy - req_h / 2.0, 3), round(ol - margin, 3), round(cy + req_h / 2.0, 3)],
        "east": [round(or_ + margin, 3), round(cy - req_h / 2.0, 3), round(or_ + margin + req_w, 3), round(cy + req_h / 2.0, 3)],
        "north": [round(cx - req_w / 2.0, 3), round(ot + margin, 3), round(cx + req_w / 2.0, 3), round(ot + margin + req_h, 3)],
        "south": [round(cx - req_w / 2.0, 3), round(ob - margin - req_h, 3), round(cx + req_w / 2.0, 3), round(ob - margin, 3)],
    }
    data = {
        "cell": parent,
        "is_empty": False,
        "occupied_bbox_um": overall,
        "occupied_size_um": [round(or_ - ol, 3), round(ot - ob, 3)],
        "margin_um": margin,
        "recommended_slots": slots,
    }
    return ToolResult.success(
        data,
        "已分析 %s 占用范围 [%.1f, %.1f, %.1f, %.1f] µm，生成四向避让候选空地"
        % (parent, ol, ob, or_, ot),
    )


def _handle_view_navigate(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "zoom_fit").strip().lower()
    if action == "zoom_fit":
        ctx.call_klink("view.zoom_fit", {})
        return ToolResult.success({"ok": True, "action": "zoom_fit"}, "已缩放适应全图")
    if action == "zoom_box":
        box = args.get("bbox_um")
        if not isinstance(box, list) or len(box) != 4:
            return ToolResult.failure("zoom_box 需要 bbox_um=[left,bottom,right,top]")
        b = [float(v) for v in box]
        pad = float(args.get("pad_ratio") or 0.15)
        if pad > 0:
            w, h = max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1])
            b = [b[0] - w * pad, b[1] - h * pad, b[2] + w * pad, b[3] + h * pad]
        ctx.call_klink("view.zoom_box", {"bbox_um": b})
        return ToolResult.success({"ok": True, "bbox_um": b}, "已缩放到区域 [%.1f, %.1f, %.1f, %.1f] µm" % tuple(b))
    if action == "zoom_selection":
        from klink_bridge import selection_union_bbox_dbu

        sel = ctx.call_klink("selection.get", {"limit": 80}) or {}
        bbox_dbu = selection_union_bbox_dbu(sel)
        if not bbox_dbu:
            return ToolResult.success({"ok": False, "reason": "no_selection"}, "当前没有选中对象，视口未变化")
        ctx.call_klink("view.zoom_box", {"bbox_dbu": bbox_dbu})
        return ToolResult.success({"ok": True, "bbox_dbu": bbox_dbu}, "已缩放到当前选中对象")
    if action == "show_cell":
        cell = str(args.get("cell") or "").strip()
        if not cell:
            return ToolResult.failure("show_cell 需要指定 cell 单元名")
        ctx.call_klink("view.show_cell", {"cell": cell, "zoom_fit": bool(args.get("zoom_fit", True))})
        ctx.active_cell = cell
        return ToolResult.success({"ok": True, "cell": cell}, "已将视图切换到单元 %s" % cell)
    if action == "hier_levels":
        params: dict[str, Any] = {}
        if args.get("min_level") is not None:
            params["min"] = int(args["min_level"])
        if args.get("max_level") is not None:
            params["max"] = int(args["max_level"])
        res = ctx.call_klink("view.hier_levels", params) or {}
        return ToolResult.success(res, "已调整层次显示深度 %s" % params)
    if action == "show_25d":
        displays = args.get("displays")
        if not isinstance(displays, list) or not displays:
            return ToolResult.failure("show_25d 需要 displays=[{layer, zstart_um, zstop_um}, ...]")
        res = ctx.call_klink("view.show_25d", {"displays": displays, **({"cell": args["cell"]} if args.get("cell") else {})})
        return ToolResult.success(res or {"ok": True}, "已打开 2.5D 立体视图")
    return ToolResult.failure("未知的导航 action：%s" % action)


def _handle_view_screenshot(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    from klink_bridge import screenshot_params

    vp = {}
    try:
        vp = ctx.call_klink("view.viewport", {}) or {}
    except Exception:
        vp = {}
    max_side = int(args.get("max_side") or 1024)
    shot = ctx.call_klink("view.screenshot", screenshot_params(vp, max_side=max_side), timeout=40.0) or {}
    data_url = str(shot.get("data_url") or "")
    if not data_url:
        return ToolResult.failure("未能获取到当前视口截图。")
    w = shot.get("width_px") or "?"
    h = shot.get("height_px") or "?"
    return ToolResult.success(
        {"ok": True, "width_px": w, "height_px": h, "viewport_bbox_um": vp.get("bbox_um")},
        "已截取当前视口（%s×%s px）供视觉巡检" % (w, h),
        image_data_url=data_url,
    )


def _handle_layer_display(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "list").strip().lower()
    if action == "list":
        res = ctx.call_klink("layer.display_list", {}) or {}
        return ToolResult.success(res, "已读取图层显示列表")
    if action == "set_visible":
        layers = args.get("layers")
        if not isinstance(layers, list) or not layers:
            return ToolResult.failure("set_visible 需要 layers=['L/D', ...]")
        params = {
            "layers": [str(x) for x in layers],
            "visible": bool(args.get("visible", True)),
            "exclusive": bool(args.get("exclusive", False)),
        }
        res = ctx.call_klink("layer.set_visible", params) or {}
        return ToolResult.success(res, "已更新图层可见性（%s）" % ", ".join(params["layers"][:6]))
    if action == "ensure":
        l, d = parse_layer_spec(args.get("layer"), args.get("datatype"), default=(1, 0))
        params = {"layer": l, "datatype": d}
        if args.get("name"):
            params["name"] = str(args["name"])
        res = ctx.call_klink("layer.ensure", params) or {}
        return ToolResult.success(res, "已确保图层 %d/%d 存在" % (l, d))
    return ToolResult.failure("未知的 layer_display action：%s" % action)


def _handle_project_read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    from project_files import find_project_root, inspect_project, list_project_files, read_project_file

    rel = str(args.get("path") or "").strip()
    if rel:
        root = find_project_root(ctx.layout_path)
        if root is None:
            return ToolResult.failure("未找到当前版图对应的工程根目录。")
        name, body = read_project_file(root, rel)
        return ToolResult.success({"root": root.name, "path": name, "content": body}, "已读取工程文件 `%s`" % name)
    if args.get("list_only"):
        root = find_project_root(ctx.layout_path)
        if root is None:
            return ToolResult.failure("未找到当前版图对应的工程根目录。")
        gds_stem = Path(ctx.layout_path).stem if ctx.layout_path else ""
        files = list_project_files(root, gds_stem=gds_stem)
        return ToolResult.success({"root": root.name, "files": files}, "工程 `%s` 共列出 %d 项文本文件" % (root.name, len(files)))
    payload, spoken = inspect_project(ctx.layout_path, str(args.get("focus") or ""))
    if not payload.get("ok"):
        return ToolResult.failure(spoken)
    return ToolResult.success(spoken, "已读取工程 `%s`（%d 份关键文本）" % (payload.get("root") or "", len(payload.get("read") or [])))


def _handle_web_search(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    from web_lookup import format_hits, search_web

    q = str(args.get("query") or "").strip()[:100]
    if not q:
        return ToolResult.failure("query 不能为空")
    hits = search_web(q)
    return ToolResult.success(format_hits(q, hits), "已完成联网搜索「%s」（%d 条结果）" % (q, len(hits)))


def _handle_tech_inspect(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Inspect live KLayout layer styles + project .lyt/.lyp/.drc files into a unified TechStackProfile."""
    from ..knowledge.tech_ingest import discover_and_ingest_tech, resolve_layer_name

    ctx.refresh_layout_meta()
    live_dl = None
    try:
        dl = ctx.call_klink("layer.display_list", {}) or {}
        if isinstance(dl, dict) and isinstance(dl.get("layers"), list):
            live_dl = dl["layers"]
        elif isinstance(dl, list):
            live_dl = dl
    except Exception:
        live_dl = None

    profile = discover_and_ingest_tech(
        layout_path=ctx.layout_path,
        live_display_list=live_dl,
        explicit_lyp=str(args.get("lyp_file") or ""),
        explicit_drc=str(args.get("drc_file") or ""),
        explicit_lyt=str(args.get("lyt_file") or ""),
    )
    ctx.tech_profile = profile

    # Optional: load explicit .lyp into active KLayout view when explicitly requested
    load_lyp_path = str(args.get("load_into_view_lyp") or "").strip()
    if load_lyp_path:
        try:
            ctx.call_klink("layer.load_lyp", {"path": load_lyp_path})
        except Exception:
            pass

    lookup = str(args.get("lookup_name") or "").strip()
    resolved_ld = resolve_layer_name(lookup, profile) if lookup else ""

    data = {
        "tech_id": ctx.tech_id,
        "sources": profile.get("sources") or [],
        "layer_count": profile.get("layer_count", 0),
        "layers": list((profile.get("layers") or {}).values())[:64],
        "rule_count": profile.get("rule_count", 0),
        "rules": (profile.get("rules") or [])[:40],
        "dynamic_unparsed_count": profile.get("dynamic_unparsed_count", 0),
        "project_drc_files": profile.get("project_drc_files") or [],
        "stack": profile.get("stack") or {},
    }
    if lookup:
        data["lookup"] = {"query": lookup, "resolved_ld": resolved_ld}

    summary = "已解析工艺配置：%d 个命名层、%d 条显式 DRC 规则" % (data["layer_count"], data["rule_count"])
    if lookup:
        summary += "（%s → %s）" % (lookup, resolved_ld or "未找到")
    return ToolResult.success(data, summary)


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="layout_inspect",
            title="检查版图上下文",
            description="一次获取当前版图文件名、活动单元、dbu(µm)、顶层单元、全部图层及当前视口 bbox_um。动笔前必先调用。",
            parameters={"type": "object", "properties": {}},
            risk=RISK_READ,
            handler=_handle_layout_inspect,
        )
    )
    registry.register(
        ToolDef(
            name="cell_tree",
            title="查看单元层次树",
            description="列出当前版图所有单元（含局部 bbox_um）以及层次嵌套树。复用已有单元或建子单元前先查。",
            parameters={
                "type": "object",
                "properties": {
                    "name_prefix": {"type": "string", "description": "可选：按前缀过滤单元名"},
                    "top_only": {"type": "boolean", "description": "可选：仅列顶层单元"},
                    "root": {"type": "string", "description": "可选：指定层次树根单元"},
                    "max_depth": {"type": "integer", "description": "层次树最大深度，默认 6"},
                },
            },
            risk=RISK_READ,
            handler=_handle_cell_tree,
        )
    )
    registry.register(
        ToolDef(
            name="instance_query",
            title="查询子实例与阵列",
            description="查询指定父单元中已放置的子实例位置、旋转、镜像、阵列周期（a_um/b_um/na/nb）与 bbox_um。",
            parameters={
                "type": "object",
                "properties": {
                    "parent": {"type": "string", "description": "父单元名（省略则用当前活动单元）"},
                    "child": {"type": "string", "description": "可选：按子单元名过滤"},
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "limit": {"type": "integer"},
                },
            },
            risk=RISK_READ,
            handler=_handle_instance_query,
        )
    )
    registry.register(
        ToolDef(
            name="shape_summary",
            title="汇总图形统计",
            description="按单元、图层或范围汇总图形数量、类型分布与外接框 bbox_um（不倾倒原始顶点）。",
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "layers": {"type": "array", "items": {"type": "string"}, "description": "如 ['1/0','2/0']"},
                    "limit": {"type": "integer"},
                },
            },
            risk=RISK_READ,
            handler=_handle_shape_summary,
        )
    )
    registry.register(
        ToolDef(
            name="selection_get",
            title="读取当前画布选中",
            description="获取设计师在 KLayout 画布上当前手动选中的图形/实例列表与联合 bbox_um。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer"}}},
            risk=RISK_READ,
            handler=_handle_selection_get,
        )
    )
    registry.register(
        ToolDef(
            name="region_occupancy",
            title="分析空闲区与防撞位",
            description="扫描当前版图已占用范围，并返回东西南北四个方向留足安全间距（margin_um）的碰撞安全候选落位 bbox_um。",
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "needed_width_um": {"type": "number", "description": "待放置结构预计宽度 µm"},
                    "needed_height_um": {"type": "number", "description": "待放置结构预计高度 µm"},
                    "margin_um": {"type": "number", "description": "与已有版图的最小安全间距 µm，默认 50"},
                    "region_name": {"type": "string", "description": "可选：查询 klink 已声明命名区域的占用情况"},
                    "layers": {"type": "array", "items": {"type": "string"}},
                },
            },
            risk=RISK_READ,
            handler=_handle_region_occupancy,
        )
    )
    registry.register(
        ToolDef(
            name="view_navigate",
            title="控制视图导航",
            description="控制 KLayout 视口：zoom_fit（全图）、zoom_box（聚焦区域）、zoom_selection（聚焦选中）、show_cell（切换显示单元）、hier_levels（调整层次深度）、show_25d（2.5D 立体查看）。",
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["zoom_fit", "zoom_box", "zoom_selection", "show_cell", "hier_levels", "show_25d"],
                    },
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "pad_ratio": {"type": "number", "description": "zoom_box 四周留白比例，默认 0.15"},
                    "cell": {"type": "string"},
                    "zoom_fit": {"type": "boolean"},
                    "min_level": {"type": "integer"},
                    "max_level": {"type": "integer"},
                    "displays": {"type": "array", "items": {"type": "object"}},
                },
            },
            risk=RISK_VIEW,
            handler=_handle_view_navigate,
        )
    )
    registry.register(
        ToolDef(
            name="view_screenshot",
            title="截取 KLayout 原始视口图",
            description=(
                "快速截取当前 KLayout 原始全层视口图（无图层隔离与网格标注）。"
                "若需版图巡检、避免多层遮挡或调用 Vision Critic，请优先使用 visual_inspect。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "max_side": {"type": "integer", "description": "最大边像素，默认 1024"},
                },
            },
            risk=RISK_EXTERNAL,
            handler=_handle_view_screenshot,
        )
    )
    registry.register(
        ToolDef(
            name="layer_display",
            title="管理图层显示",
            description="查询图层显示列表（list）、开关/独显指定图层（set_visible），或确保某层存在于版图中（ensure）。",
            parameters={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {"type": "string", "enum": ["list", "set_visible", "ensure"]},
                    "layers": {"type": "array", "items": {"type": "string"}},
                    "visible": {"type": "boolean"},
                    "exclusive": {"type": "boolean"},
                    "layer": {"description": "用于 ensure，如 '2/0' 或整数"},
                    "datatype": {"type": "integer"},
                    "name": {"type": "string"},
                },
            },
            risk=RISK_VIEW,
            handler=_handle_layer_display,
        )
    )
    registry.register(
        ToolDef(
            name="project_read",
            title="读取工程文档与脚本",
            description="只读查看当前 GDS 工程目录中的说明、README、.drc 规则或脚本（不读 GDS 二进制）。可指定相对路径 path 精确读取单文件。",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "可选：工程内相对文件路径"},
                    "list_only": {"type": "boolean", "description": "可选：仅列出文件列表"},
                    "focus": {"type": "string", "description": "可选：关注关键词"},
                },
            },
            risk=RISK_READ,
            handler=_handle_project_read,
        )
    )
    registry.register(
        ToolDef(
            name="tech_inspect",
            title="自动解析工艺层表与 DRC 规则",
            description=(
                "自动读取 KLayout 当前显示层样式以及工程目录内的 .lyt / .lyp / .drc / klayout_tech.json，"
                "建立「层号 ↔ 物理层名/颜色」词典、保守抽取显式 DRC 线宽/间距/包边规则与 StackSpec 工艺栈。"
                "支持按物理层名（lookup_name，如 'M1'）反查层号。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "lookup_name": {"type": "string", "description": "可选：按物理层名反查 'L/D'，如 'M1'、'VIA1'"},
                    "lyp_file": {"type": "string", "description": "可选：显式指定 .lyp 路径"},
                    "drc_file": {"type": "string", "description": "可选：显式指定 .drc/.lydrc 路径"},
                    "lyt_file": {"type": "string", "description": "可选：显式指定 .lyt 路径"},
                },
            },
            risk=RISK_READ,
            handler=_handle_tech_inspect,
        )
    )
    registry.register(
        ToolDef(
            name="web_search",
            title="联网资料搜索",
            description="搜索公开技术文档/资料，仅返回标题与链接。",
            parameters={
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string"}},
            },
            risk=RISK_EXTERNAL,
            handler=_handle_web_search,
            mcp_exposed=False,
        )
    )
