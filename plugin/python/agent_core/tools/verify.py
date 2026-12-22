"""Closed-loop verification, DRC, highlight, undo/redo, and explicit save tools."""

from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
from typing import Any, Optional

from ..events import RISK_MUTATE, RISK_PERSIST, RISK_READ, RISK_VIEW
from .rdb_parser import parse_klink_rdb_summary, parse_lyrdb_file
from .registry import ToolContext, ToolDef, ToolRegistry, ToolResult, parse_layer_spec, resolve_layer_spec, union_bboxes


def _bboxes_intersect(a: list[float], b: list[float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _aabb_gap(a: list[float], b: list[float]) -> float:
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx < 0 and dy < 0:
        return min(dx, dy)
    if dx < 0:
        return dy
    if dy < 0:
        return dx
    return min(dx, dy)


def _is_on_grid(val: float, dbu: float) -> bool:
    step = float(dbu or 0.001)
    if step <= 0:
        return True
    nearest = round(val / step) * step
    return abs(val - nearest) <= step * 0.05


def _handle_layout_verify(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Generic geometric, collision, on-grid, density, and optional cell-XOR verification."""
    ctx.refresh_layout_meta()
    target_bb = args.get("target_bbox_um") or ctx.checkpoint.target_bbox_um
    min_gap_um = args.get("min_gap_um")
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    failures: list[str] = []

    # 1. On-grid verification
    if isinstance(target_bb, list) and len(target_bb) == 4:
        off = [v for v in target_bb if not _is_on_grid(float(v), ctx.dbu)]
        if off:
            warnings.append("部分边界坐标未严格落在 dbu=%.4f µm 网格上" % ctx.dbu)
            checks.append({"id": "on_grid", "status": "warning", "detail": str(off)})
        else:
            checks.append({"id": "on_grid", "status": "passed", "detail": "dbu=%s µm 网格对齐" % ctx.dbu})

    # 2. Collision & clearance check against pre-existing layout obstacles
    if isinstance(target_bb, list) and len(target_bb) == 4 and ctx.existing_bboxes:
        worst_gap: Optional[float] = None
        collided = False
        for obs in ctx.existing_bboxes:
            if not isinstance(obs, list) or len(obs) != 4:
                continue
            if _bboxes_intersect(target_bb, obs):
                collided = True
                worst_gap = min(worst_gap, _aabb_gap(target_bb, obs)) if worst_gap is not None else _aabb_gap(target_bb, obs)
            else:
                g = _aabb_gap(target_bb, obs)
                worst_gap = g if worst_gap is None else min(worst_gap, g)
        if collided:
            warnings.append("新绘区域与原有版图边界存在重叠（如属于原地修改/叠加可忽略）")
            checks.append({"id": "collision", "status": "warning", "min_gap_um": round(worst_gap or 0.0, 3)})
        elif min_gap_um is not None and worst_gap is not None and worst_gap < float(min_gap_um):
            failures.append("与已有版图最小间隙 %.2f µm 小于要求 %.2f µm" % (worst_gap, float(min_gap_um)))
            checks.append({"id": "clearance", "status": "failed", "min_gap_um": round(worst_gap, 3)})
        else:
            checks.append(
                {
                    "id": "clearance",
                    "status": "passed",
                    "min_gap_um": round(worst_gap, 3) if worst_gap is not None else None,
                }
            )

    # 3. Optional density check
    density_layer = str(args.get("density_layer") or "").strip()
    if density_layer:
        cell = ctx.resolve_cell(args.get("cell"))
        try:
            d_params: dict[str, Any] = {"cell": cell, "layer": density_layer}
            if isinstance(target_bb, list) and len(target_bb) == 4:
                d_params["window_um"] = [float(v) for v in target_bb]
            dens = ctx.call_klink("geometry.density", d_params) or {}
            checks.append({"id": "density", "status": "passed", "layer": density_layer, "result": dens})
        except Exception as exc:
            warnings.append("密度计算失败：%s" % exc)

    # 4. Optional cell XOR check
    xor_a = str(args.get("xor_cell_a") or "").strip()
    xor_b = str(args.get("xor_cell_b") or "").strip()
    if xor_a and xor_b:
        try:
            xor_res = ctx.call_klink("geometry.cell_xor", {"cell_a": xor_a, "cell_b": xor_b, "only_differing": True}) or {}
            diffs = xor_res.get("differences") or xor_res.get("layers") or []
            st = "passed" if not diffs else "warning"
            checks.append({"id": "cell_xor", "status": st, "result": xor_res})
        except Exception as exc:
            warnings.append("cell_xor 失败：%s" % exc)

    # 5. Unsaved safety check
    checks.append({"id": "no_unrequested_save", "status": "passed" if not ctx.checkpoint.saved else "warning"})

    if failures:
        overall = "failed"
        summary = "自检未通过：" + "；".join(failures)
    elif warnings:
        overall = "warning"
        summary = "自检通过（含提示：" + "；".join(warnings) + "）"
    else:
        overall = "passed"
        summary = "几何与安全自检全部通过（%d 项）" % len(checks)

    data = {
        "ok": overall != "failed",
        "status": overall,
        "target_bbox_um": target_bb,
        "writes_count": ctx.checkpoint.writes_count,
        "undo_steps": ctx.checkpoint.undo_steps,
        "checks": checks,
    }
    return ToolResult.success(
        data,
        summary,
        verify_status=overall,
        verify_summary=summary,
    )


_REPORT_ONE_ARG_RE = re.compile(r'report\s*\(\s*(["\'][^"\']*["\'])\s*\)')
_REPORT_ANY_RE = re.compile(r"\breport\s*\(")
_CLIP_ANY_RE = re.compile(r"\bclip\s*\(")


def _ensure_report_output_rdb(code: str) -> str:
    """Guarantee KLayout DRC scripts write to `$output_rdb` so `drc.run` never silently returns 0."""
    text = (code or "").strip()
    if not text:
        return ""
    if "$output_rdb" in text:
        return text
    if _REPORT_ONE_ARG_RE.search(text):
        return _REPORT_ONE_ARG_RE.sub(r"report(\1, $output_rdb)", text, count=1)
    if _REPORT_ANY_RE.search(text):
        return text
    return 'report("Agent DRC", $output_rdb)\n' + text


def _inject_local_clip(code: str, bbox_um: list[float], pad_um: float = 20.0) -> str:
    """Inject KLayout DRC `clip(l.um, b.um, r.um, t.um)` for millisecond regional verification on large layouts."""
    text = (code or "").strip()
    if not text or "source(" in text or _CLIP_ANY_RE.search(text):
        return text
    l, b, r, t = [float(v) for v in bbox_um]
    clip_line = "clip(%.4f.um, %.4f.um, %.4f.um, %.4f.um)" % (l - pad_um, b - pad_um, r + pad_um, t + pad_um)
    lines = text.splitlines()
    for idx, ln in enumerate(lines):
        if _REPORT_ANY_RE.search(ln):
            return "\n".join(lines[: idx + 1] + [clip_line] + lines[idx + 1 :]) + "\n"
    return clip_line + "\n" + text + "\n"


def _build_quick_drc_code(rules: list[dict[str, Any]], ctx: Optional[ToolContext] = None) -> str:
    lines = ['report("Agent Quick DRC", $output_rdb)']
    for idx, rule in enumerate(rules):
        kind = str(rule.get("kind") or "").strip().lower()
        l_num, d_num = resolve_layer_spec(rule.get("layer", "1/0"), ctx=ctx, default=(1, 0))
        var = "ly_%d" % idx
        lines.append("%s = input(%d, %d)" % (var, l_num, d_num))
        if kind == "min_width":
            val = float(rule.get("value_um") or 0)
            if val > 0:
                lines.append('%s.width(%.4f.um).output("W_%d_%d", "Width < %.4f um on %d/%d")' % (var, val, l_num, d_num, val, l_num, d_num))
        elif kind == "min_space":
            val = float(rule.get("value_um") or 0)
            if val > 0:
                lines.append('%s.space(%.4f.um).output("S_%d_%d", "Space < %.4f um on %d/%d")' % (var, val, l_num, d_num, val, l_num, d_num))
        elif kind == "separation":
            other_l, other_d = resolve_layer_spec(rule.get("other_layer", rule.get("inner_layer", "2/0")), ctx=ctx, default=(2, 0))
            val = float(rule.get("value_um") or 0)
            ovar = "oth_%d" % idx
            lines.append("%s = input(%d, %d)" % (ovar, other_l, other_d))
            if val > 0:
                lines.append(
                    '%s.separation(%s, %.4f.um).output("SEP_%d_%d_%d_%d", "Separation < %.4f um between %d/%d and %d/%d")'
                    % (var, ovar, val, l_num, d_num, other_l, other_d, val, l_num, d_num, other_l, other_d)
                )
        elif kind == "enclosure":
            inner_l, inner_d = resolve_layer_spec(rule.get("inner_layer", "2/0"), ctx=ctx, default=(2, 0))
            val = float(rule.get("value_um") or 0)
            ivar = "in_%d" % idx
            lines.append("%s = input(%d, %d)" % (ivar, inner_l, inner_d))
            if val > 0:
                lines.append(
                    '%s.enclosing(%s, %.4f.um).output("ENC_%d_%d_%d_%d", "Enclosure < %.4f um on %d/%d over %d/%d")'
                    % (var, ivar, val, l_num, d_num, inner_l, inner_d, val, l_num, d_num, inner_l, inner_d)
                )
        elif kind == "min_area":
            val = float(rule.get("value_um2") or rule.get("value_um") or 0)
            if val > 0:
                lines.append('%s.with_area(nil, %.4f.um2).output("AREA_%d_%d", "Area < %.4f um2 on %d/%d")' % (var, val, l_num, d_num, val, l_num, d_num))
    return "\n".join(lines) + "\n"


def _handle_drc_run(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    code = str(args.get("code") or "").strip()
    drc_file = str(args.get("project_drc_file") or "").strip()
    rules = args.get("quick_rules")

    if not code and drc_file:
        from project_files import find_project_root, read_project_file

        root = find_project_root(ctx.layout_path)
        if root is None:
            return ToolResult.failure("找不到当前工程目录，无法读取 %s" % drc_file)
        _name, text = read_project_file(root, drc_file)
        if text.startswith("["):
            return ToolResult.failure("无法读取 DRC 文件 %s：%s" % (drc_file, text))
        code = text
    elif not code and isinstance(rules, list) and rules:
        code = _build_quick_drc_code(rules, ctx=ctx)

    if not code:
        return ToolResult.failure("请提供 project_drc_file、quick_rules（基于用户明确规则）或 KLayout DRC DSL code。")

    patched_code = _ensure_report_output_rdb(code)
    clip_bb = args.get("clip_bbox_um")
    is_clipped = isinstance(clip_bb, (list, tuple)) and len(clip_bb) == 4
    exec_code = (
        _inject_local_clip(patched_code, [float(v) for v in clip_bb], pad_um=float(args.get("clip_pad_um", 20.0)))
        if is_clipped
        else patched_code
    )
    explicit_rdb = str(args.get("save_rdb_path") or "").strip()
    cleanup_tmp = False
    if explicit_rdb:
        rdb_path = explicit_rdb
    else:
        fd, rdb_path = tempfile.mkstemp(prefix="klayout_agent_drc_", suffix=".lyrdb")
        os.close(fd)
        try:
            os.unlink(rdb_path)
        except OSError:
            pass
        cleanup_tmp = True

    rpc_params: dict[str, Any] = {
        "code": exec_code,
        "output_rdb": rdb_path.replace("\\", "/"),
        "result_mode": str(args.get("result_mode") or "full"),
    }
    try:
        res = ctx.call_klink("drc.run", rpc_params, timeout=60.0) or {}
        if isinstance(res, dict) and res.get("exception"):
            exc_msg = str(res.get("exception") or "")[:400]
            return ToolResult.failure("DRC 脚本执行异常（非 0 违例通过）：%s" % exc_msg)

        parsed: dict[str, Any] = {}
        if Path(rdb_path).is_file() and Path(rdb_path).stat().st_size > 0:
            parsed = parse_lyrdb_file(rdb_path)
        elif isinstance(res, dict) and isinstance(res.get("rdb_summary"), dict):
            parsed = parse_klink_rdb_summary(res.get("rdb_summary"))
        else:
            parsed = {"ok": True, "total_violations": 0, "categories": [], "items": [], "clusters": []}
    finally:
        if cleanup_tmp:
            try:
                Path(rdb_path).unlink(missing_ok=True)
            except OSError:
                pass

    total_v = int(parsed.get("total_violations") or 0)
    clusters = parsed.get("clusters") or []
    categories = parsed.get("categories") or []

    # Cache latest structured DRC report & full unclipped code in ToolContext for closed-loop DRC repair
    if not is_clipped:
        ctx.last_drc_code = patched_code
        ctx.last_drc_report = {
            "total_violations": total_v,
            "categories": categories,
            "clusters": clusters,
            "items": parsed.get("items") or [],
        }
    elif not ctx.last_drc_code:
        ctx.last_drc_code = patched_code

    # Highlight violation cluster bboxes on canvas (non-mutating view overlay)
    if total_v > 0 and clusters and args.get("highlight_violations", True):
        hl_boxes = [c["bbox_um"] for c in clusters[:20] if isinstance(c.get("bbox_um"), list) and len(c["bbox_um"]) == 4]
        if hl_boxes:
            try:
                ctx.call_klink(
                    "view.highlight",
                    {"boxes_um": hl_boxes, "color": "#DC2626", "line_width": 3, "halo": True, "expire_s": 18},
                )
            except Exception:
                pass

    # Emit interactive DRC cluster card to KLayout Dock timeline when user-visible DRC finds violations
    if total_v > 0 and clusters and args.get("emit_ui_card", True) and not is_clipped and ctx.emit_update is not None:
        try:
            from ..events import make_drc_clusters

            ctx.emit_update(make_drc_clusters(total_v, clusters[:8]))
        except Exception:
            pass

    status = "passed" if total_v == 0 else "failed"
    scope_tag = "（局部窗口）" if is_clipped else ""
    if total_v == 0:
        summary = "DRC%s 检查通过（0 违例）" % scope_tag
    else:
        summary = "DRC%s 检出 %d 项违例（聚为 %d 个违例簇）" % (scope_tag, total_v, len(clusters))
    payload = {
        "ok": total_v == 0,
        "clipped": is_clipped,
        "violations": total_v,
        "categories": categories[:20],
        "cluster_count": len(clusters),
        "clusters": [
            {
                "cluster_id": c["cluster_id"],
                "cell": c["cell"],
                "count": c["count"],
                "primary_kind": c["primary_kind"],
                "categories": c["categories"],
                "layers": c["layers"],
                "bbox_um": c["bbox_um"],
                "context_window_um": c["context_window_um"],
                "worst_actual_um": c["worst_actual_um"],
                "required_um": c["required_um"],
                "max_deficit_um": c["max_deficit_um"],
                "normal_vec": c["normal_vec"],
            }
            for c in clusters[:16]
        ],
        "truncated": bool(parsed.get("truncated")),
        "stdout": str(res.get("stdout") or "")[:600] if isinstance(res, dict) else "",
    }
    return ToolResult.success(
        payload,
        summary,
        verify_status=status,
        verify_summary=summary,
    )


def _handle_view_highlight(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    if args.get("clear"):
        ctx.call_klink("view.highlight_clear", {})
        return ToolResult.success({"ok": True, "cleared": True}, "已清除临时高亮覆盖层")
    boxes = args.get("boxes_um")
    if not boxes and isinstance(args.get("bbox_um"), list) and len(args["bbox_um"]) == 4:
        boxes = [args["bbox_um"]]
    if not boxes:
        vp = ctx.call_klink("view.viewport", {}) or {}
        if vp.get("bbox_um"):
            boxes = [vp["bbox_um"]]
    if not boxes:
        return ToolResult.failure("没有可高亮的范围")
    params = {
        "boxes_um": boxes,
        "color": str(args.get("color") or "#2563EB"),
        "line_width": int(args.get("line_width") or 3),
        "halo": True,
        "expire_s": int(args.get("expire_s") or 12),
    }
    ctx.call_klink("view.highlight", params)
    return ToolResult.success({"ok": True, "count": len(boxes)}, "已在画布高亮 %d 个区域（不写 GDS）" % len(boxes))


def _handle_history_undo_redo(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "undo").strip().lower()
    times = max(1, min(30, int(args.get("times") or 1)))
    if action == "status":
        res = ctx.call_klink("edit.status", {}) or {}
        return ToolResult.success(res, "已查询撤销栈状态")
    if action == "redo":
        done = 0
        for _ in range(times):
            r = ctx.call_klink("edit.redo", {}) or {}
            if r.get("redone") or r.get("ok") is not False:
                done += 1
        return ToolResult.success({"ok": True, "redone": done}, "已重做 %d 步操作" % done)
    # undo
    done = 0
    for _ in range(times):
        r = ctx.call_klink("edit.undo", {}) or {}
        if r.get("undone") is False and not r.get("has_undo"):
            break
        done += 1
    return ToolResult.success({"ok": True, "undone": done, "requested": times}, "已撤销 %d 步事务" % done)


def _preview_save(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = str(args.get("path") or ctx.layout_path or "当前打开文件")
    return {"summary": "将当前版图写入磁盘：%s" % path, "affected_cell": ctx.active_cell or "顶层"}


def _handle_save_layout(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    info = ctx.refresh_layout_meta()
    path = str(args.get("path") or info.get("file") or "").strip()
    if not path:
        return ToolResult.failure("当前版图尚未命名，请指定保存路径 path（如 D:/work/out.gds）。")
    allowlist = args.get("allowlist_layers")
    if isinstance(allowlist, list) and allowlist:
        params: dict[str, Any] = {"path": path, "allowlist_layers": [str(x) for x in allowlist]}
        if args.get("cells"):
            params["cells"] = [str(c) for c in args["cells"]]
        res = ctx.call_klink("layout.export_clean", params) or {}
        return ToolResult.success(res, "已按指定工艺层导出洁净版图至 %s" % path, saved=True)
    res = ctx.call_klink("layout.save_file", {"path": path}) or {}
    return ToolResult.success(res, "已保存当前版图至 %s" % path, saved=True)


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="layout_verify",
            title="几何与防撞自检",
            description="检验本轮绘制或指定区域是否严格落在制造网格上、是否与已有版图碰撞/满足最小间隙，可选计算层密度或 cell_xor 差异。",
            parameters={
                "type": "object",
                "properties": {
                    "target_bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "min_gap_um": {"type": "number", "description": "可选：要求与已有结构的最小安全间隙 µm"},
                    "density_layer": {"type": "string", "description": "可选：计算局部图形密度的图层 'L/D'"},
                    "cell": {"type": "string"},
                    "xor_cell_a": {"type": "string"},
                    "xor_cell_b": {"type": "string"},
                },
            },
            risk=RISK_READ,
            handler=_handle_layout_verify,
        )
    )
    registry.register(
        ToolDef(
            name="drc_run",
            title="运行 KLayout DRC 检查",
            description=(
                "调用 KLayout 原生 DRC 引擎校验当前版图。可读取工程内已有 `.drc` 文件（project_drc_file），"
                "或根据用户明确给出的线宽/间距/包边约束传入 quick_rules，或直接传 KLayout DRC DSL code。"
                "严禁自行编造客户 PDK 数值。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_drc_file": {"type": "string", "description": "工程目录内的相对 .drc 文件路径"},
                    "quick_rules": {
                        "type": "array",
                        "description": "结构化规则列表：[{kind:'min_width'|'min_space'|'enclosure'|'min_area', layer:'1/0', value_um:2.0, inner_layer:'2/0'}]",
                        "items": {"type": "object"},
                    },
                    "code": {"type": "string", "description": "原始 KLayout Ruby DRC 脚本"},
                    "result_mode": {"type": "string", "enum": ["summary", "full"], "default": "full"},
                    "clip_bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "可选：仅在局部矩形窗口 [l,b,r,t]（微米）内执行极速 clip DRC 检查，大版图强烈推荐",
                    },
                    "clip_pad_um": {"type": "number", "default": 20.0},
                },
            },
            risk=RISK_READ,
            handler=_handle_drc_run,
        )
    )
    registry.register(
        ToolDef(
            name="view_highlight",
            title="画布临时高亮标注",
            description="在 KLayout 画布绘制临时高亮框（不写 GDS，约 12 秒自动消失），用于标出目标区域、Floorplan 预览或问题位置。",
            parameters={
                "type": "object",
                "properties": {
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    "boxes_um": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    },
                    "color": {"type": "string"},
                    "expire_s": {"type": "integer"},
                    "clear": {"type": "boolean"},
                },
            },
            risk=RISK_VIEW,
            handler=_handle_view_highlight,
        )
    )
    registry.register(
        ToolDef(
            name="history_undo_redo",
            title="撤销 / 重做操作",
            description="撤销（undo）或重做（redo）指定事务步数，或查询撤销栈状态（status）。",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["undo", "redo", "status"], "default": "undo"},
                    "times": {"type": "integer", "minimum": 1, "maximum": 30, "default": 1},
                },
            },
            risk=RISK_MUTATE,
            handler=_handle_history_undo_redo,
        )
    )
    registry.register(
        ToolDef(
            name="save_layout",
            title="保存 / 导出 GDS 版图",
            description="把当前版图写回磁盘或按指定层导出洁净 GDS/OASIS。仅当用户明确提出保存或导出时才可调用！",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "保存目标路径（省略则覆盖当前打开文件）"},
                    "allowlist_layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：洁净导出时仅保留这些物理层 'L/D'",
                    },
                    "cells": {"type": "array", "items": {"type": "string"}},
                },
            },
            risk=RISK_PERSIST,
            handler=_handle_save_layout,
            preview=_preview_save,
        )
    )
