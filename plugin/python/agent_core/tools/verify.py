"""Closed-loop verification, DRC, highlight, undo/redo, and explicit save tools."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Optional

from ..events import RISK_MUTATE, RISK_PERSIST, RISK_READ, RISK_VIEW
from .rdb_parser import parse_klink_rdb_summary, parse_lyrdb_file
from .registry import ToolContext, ToolDef, ToolRegistry, ToolResult, parse_layer_spec, resolve_layer_spec, union_bboxes


def _resolve_ld_str(raw: Any, ctx: Optional[ToolContext], *, default: tuple[int, int] = (1, 0)) -> str:
    l_num, d_num = resolve_layer_spec(raw, ctx=ctx, default=default)
    return "%d/%d" % (l_num, d_num)


def _bboxes_intersect(a: list[float], b: list[float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _aabb_gap(a: list[float], b: list[float]) -> float:
    """Exact Euclidean edge-to-edge separation between two axis-aligned boxes (negative if overlapping)."""
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx < 0 and dy < 0:
        return min(dx, dy)
    return math.hypot(max(0.0, dx), max(0.0, dy))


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
    density_layer_raw = str(args.get("density_layer") or "").strip()
    if density_layer_raw:
        try:
            density_layer = _resolve_ld_str(density_layer_raw, ctx)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        cell = ctx.resolve_cell(args.get("cell"))
        try:
            d_params: dict[str, Any] = {"cell": cell, "layer": density_layer}
            if isinstance(target_bb, list) and len(target_bb) == 4:
                d_params["window_um"] = [float(v) for v in target_bb]
            dens = ctx.call_klink("geometry.density", d_params) or {}
            checks.append({"id": "density", "status": "passed", "layer": density_layer, "result": dens})
        except Exception as exc:
            warnings.append("密度计算失败：%s" % exc)

    # 4. Optional cell XOR check (aligned with KLink geometry.cell_xor `equal` / `diff` / `layers_differing` schema)
    xor_a = str(args.get("xor_cell_a") or "").strip()
    xor_b = str(args.get("xor_cell_b") or args.get("other_cell") or "").strip()
    if xor_b and not xor_a:
        xor_a = ctx.resolve_cell(args.get("cell"))
    if xor_a and xor_b:
        try:
            xor_res = ctx.call_klink("geometry.cell_xor", {"cell_a": xor_a, "cell_b": xor_b, "only_differing": True}) or {}
            diffs = xor_res.get("diff") or xor_res.get("differences") or xor_res.get("layers") or []
            raw_ld = xor_res.get("layers_differing")
            if isinstance(raw_ld, list):
                n_diff = len(raw_ld)
            elif raw_ld is not None:
                n_diff = int(raw_ld)
            else:
                n_diff = len(diffs) if isinstance(diffs, list) else 0
            is_equal = xor_res.get("equal")
            if is_equal is False or n_diff > 0:
                failures.append("cell_xor 检出 %d 个差异图层（%s vs %s）" % (max(1, n_diff), xor_a, xor_b))
                st = "failed"
            else:
                st = "passed"
            checks.append({"id": "cell_xor", "status": st, "equal": st == "passed", "layers_differing": n_diff, "result": xor_res})
        except Exception as exc:
            failures.append("cell_xor 失败：%s" % exc)
            checks.append({"id": "cell_xor", "status": "failed", "equal": False, "error": str(exc)})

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
    # Always sync live active cell/dbu BEFORE running DRC so mid-turn cell switches (TOP <-> ALT)
    # never attribute one cell's DRC report to another cell!
    try:
        ctx.refresh_layout_meta()
    except Exception:
        pass
    code = str(args.get("code") or "").strip()
    drc_file = str(args.get("project_drc_file") or "").strip()
    rules = args.get("quick_rules")

    # Auto-pick the single project-local .drc file if caller omitted explicit code/rules/file (never fabricate rules!)
    if not code and not drc_file and not (isinstance(rules, list) and rules):
        tp = ctx.tech_profile if isinstance(ctx.tech_profile, dict) else {}
        proj_drcs = [str(p).strip() for p in (tp.get("project_drc_files") or []) if str(p).strip()]
        if len(proj_drcs) == 1:
            drc_file = proj_drcs[0]
        elif len(proj_drcs) > 1:
            return ToolResult.failure(
                "当前工程发现多个 .drc 文件：%s。请明确指定 project_drc_file（或先询问设计师选择哪份规则集）。"
                % ", ".join(proj_drcs[:6])
            )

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
        try:
            code = _build_quick_drc_code(rules, ctx=ctx)
        except ValueError as exc:
            return ToolResult.failure(str(exc))

    if not code:
        return ToolResult.failure("请提供 project_drc_file、quick_rules（基于用户明确规则）或 KLayout DRC DSL code。")

    patched_code = _ensure_report_output_rdb(code)
    clip_bb = args.get("clip_bbox_um")
    has_clip_arg = isinstance(clip_bb, (list, tuple)) and len(clip_bb) == 4
    code_has_clip = bool(__import__("re").search(r"\bclip\s*\(", code))
    is_clipped = bool(has_clip_arg or code_has_clip)
    exec_code = (
        _inject_local_clip(patched_code, [float(v) for v in clip_bb], pad_um=float(args.get("clip_pad_um", 20.0)))
        if has_clip_arg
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
        res = ctx.call_klink("drc.run", rpc_params, timeout=60.0)
        if not isinstance(res, dict):
            return ToolResult(
                ok=False,
                model_text='{"ok": false, "error": "drc.run 返回为空或格式异常，拒绝判为 0 违例"}',
                ui_summary="DRC 执行失败：未收到有效响应（绝不静默报 0 违例）",
                verify_status="failed",
                verify_summary="DRC 未收到有效结果",
            )
        if res.get("exception"):
            exc_msg = str(res.get("exception") or "")[:400]
            return ToolResult(
                ok=False,
                model_text='{"ok": false, "error": %s}' % (__import__("json").dumps("DRC 脚本执行异常：" + exc_msg, ensure_ascii=False)),
                ui_summary="DRC 脚本执行异常（非 0 违例通过）：%s" % exc_msg,
                verify_status="failed",
                verify_summary="DRC 脚本执行异常",
            )
        if res.get("ok") is False:
            err_msg = str(res.get("error") or res.get("message") or "drc.run 返回 ok=false")[:400]
            return ToolResult(
                ok=False,
                model_text='{"ok": false, "error": %s}' % (__import__("json").dumps(err_msg, ensure_ascii=False)),
                ui_summary="DRC 执行失败：%s" % err_msg,
                verify_status="failed",
                verify_summary="DRC 执行失败",
            )

        parsed: Optional[dict[str, Any]] = None
        if Path(rdb_path).is_file() and Path(rdb_path).stat().st_size > 0:
            parsed = parse_lyrdb_file(rdb_path)
            if not parsed.get("ok"):
                err_msg = str(parsed.get("error") or "RDB XML 损坏或截断")
                return ToolResult(
                    ok=False,
                    model_text='{"ok": false, "error": %s}' % (__import__("json").dumps("DRC 报告解析失败：" + err_msg, ensure_ascii=False)),
                    ui_summary="DRC 报告不完整或 XML 损坏（绝不静默报 0 违例）：%s" % err_msg,
                    verify_status="failed",
                    verify_summary="DRC 报告损坏或截断",
                )
        elif isinstance(res.get("rdb_summary"), dict):
            parsed = parse_klink_rdb_summary(res.get("rdb_summary"))
            if not parsed.get("ok"):
                err_msg = str(parsed.get("error") or "rdb_summary 解析失败")
                v_st = "incomplete" if parsed.get("incomplete") else "failed"
                return ToolResult(
                    ok=False,
                    model_text=json.dumps(
                        {
                            "ok": False,
                            "error": err_msg,
                            "incomplete": bool(parsed.get("incomplete")),
                            "unverified_subcategories": bool(parsed.get("unverified_subcategories")),
                        },
                        ensure_ascii=False,
                    ),
                    ui_summary="DRC 摘要未通过核验（绝不静默报 0 违例）：%s" % err_msg,
                    verify_status=v_st,
                    verify_summary="DRC 摘要缺少完整证据" if v_st == "incomplete" else "DRC 摘要解析失败",
                )
        else:
            # Fail-closed: neither a non-empty .lyrdb file nor an rdb_summary was produced!
            return ToolResult(
                ok=False,
                model_text='{"ok": false, "error": "DRC 运行未产出 .lyrdb 报告文件或 rdb_summary，缺少通过证据，拒绝报 0 违例"}',
                ui_summary="DRC 缺少有效报告证据（未生成 .lyrdb 或 rdb_summary），拒绝判为 0 违例",
                verify_status="failed",
                verify_summary="DRC 缺少报告证据（未完成）",
            )
    finally:
        if cleanup_tmp:
            try:
                Path(rdb_path).unlink(missing_ok=True)
            except OSError:
                pass

    total_v = int(parsed.get("total_violations") or 0)
    clusters = parsed.get("clusters") or []
    total_clusters = int(parsed.get("total_clusters") if parsed.get("total_clusters") is not None else len(clusters))
    if total_clusters < len(clusters):
        total_clusters = len(clusters)
    located_items = int(
        parsed.get("located_items")
        if parsed.get("located_items") is not None
        else sum(int(c.get("count") or 0) for c in clusters)
    )
    categories = parsed.get("categories") or []
    count_complete = parsed.get("count_complete", True) is not False
    count_is_lower_bound = bool(parsed.get("count_is_lower_bound", False))
    unverified_subcategories = bool(parsed.get("unverified_subcategories", not count_complete))
    items_truncated = bool(parsed.get("truncated"))
    # If total_v > 0 and fewer items were geometrically located than total violations (e.g. unlocated items or
    # truncated item list), `total_clusters` is strictly a lower bound!
    unlocated_missing = bool(total_v > 0 and located_items < total_v)
    clusters_is_lower_bound = bool(items_truncated or count_is_lower_bound or unlocated_missing)

    # Determine the exact cell this DRC report belongs to (preventing cross-cell TOP <-> ALT leakage!)
    top_cell_from_rdb = str(parsed.get("top_cell") or "").strip()
    audited_cell_from_rpc = str(res.get("audited_cell") or "").strip() if isinstance(res, dict) else ""
    cluster_cells = list(dict.fromkeys(str(c.get("cell") or "").strip() for c in clusters if isinstance(c, dict) and str(c.get("cell") or "").strip()))
    report_cell = (
        top_cell_from_rdb
        or audited_cell_from_rpc
        or str(ctx.active_cell or "").strip()
        or (cluster_cells[0] if len(cluster_cells) == 1 else "")
    )

    # Cache latest structured DRC report & full unclipped code in ToolContext for closed-loop DRC repair
    if not is_clipped:
        ctx.last_drc_code = patched_code
        ctx.last_drc_report = {
            "cell": report_cell,
            "active_cell": str(ctx.active_cell or "").strip(),
            "top_cell": top_cell_from_rdb or audited_cell_from_rpc,
            "audited_cell": report_cell,
            "total_violations": total_v,
            "categories": categories,
            "clusters": clusters,
            "total_clusters": total_clusters,
            "located_items": located_items,
            "items": parsed.get("items") or [],
            "count_complete": count_complete,
            "count_is_lower_bound": count_is_lower_bound,
            "unverified_subcategories": unverified_subcategories,
            "clusters_is_lower_bound": clusters_is_lower_bound,
        }
    elif not ctx.last_drc_code and not code_has_clip:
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

            ctx.emit_update(
                make_drc_clusters(
                    total_v,
                    clusters[:8],
                    total_clusters=total_clusters,
                    count_is_lower_bound=count_is_lower_bound,
                    unverified_subcategories=unverified_subcategories,
                    clusters_is_lower_bound=clusters_is_lower_bound,
                )
            )
        except Exception:
            pass

    status = "passed" if total_v == 0 else "failed"
    scope_tag = "（局部窗口）" if is_clipped else ""
    shown_in_payload = clusters[:16]
    cluster_desc = (
        ("至少 %d 个违例簇" % total_clusters)
        if clusters_is_lower_bound
        else ("共 %d 个违例簇" % total_clusters)
    )
    if total_clusters > len(shown_in_payload) and shown_in_payload:
        cluster_desc = "%s（当前返回前 %d 个）" % (cluster_desc, len(shown_in_payload))
    if total_v == 0:
        summary = "DRC%s 检查通过（0 违例）" % scope_tag
    elif count_is_lower_bound:
        if total_clusters > 0:
            summary = "DRC%s 检出至少 %d 项违例（仅收到 KLink 顶层摘要，子分类未核实，总数待核实，%s；请查看完整 .lyrdb）" % (
                scope_tag,
                total_v,
                cluster_desc,
            )
        else:
            summary = "DRC%s 检出至少 %d 项违例（仅收到 KLink 顶层摘要，子分类未核实，总数待核实，请查看完整 .lyrdb）" % (
                scope_tag,
                total_v,
            )
    else:
        summary = "DRC%s 检出 %d 项违例（%s）" % (scope_tag, total_v, cluster_desc)
    payload = {
        "ok": total_v == 0,
        "clipped": is_clipped,
        "audited_cell": report_cell,
        "violations": total_v,
        "count_complete": count_complete,
        "count_is_lower_bound": count_is_lower_bound,
        "unverified_subcategories": unverified_subcategories,
        "categories": categories[:20],
        "cluster_count": total_clusters,
        "total_clusters": total_clusters,
        "returned_clusters": len(shown_in_payload),
        "clusters_truncated": bool(total_clusters > len(shown_in_payload) or parsed.get("clusters_truncated")),
        "clusters_is_lower_bound": clusters_is_lower_bound,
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
            for c in shown_in_payload
        ],
        "truncated": items_truncated,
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


def read_edit_status_sig(klink_call: Any, *, timeout: float = 2.0) -> Optional[tuple[bool, bool, str, str]]:
    """Read a lightweight tuple representing KLayout's current undo/redo stack boundary."""
    try:
        st = klink_call("edit.status", {}, timeout)
    except Exception:
        return None
    if not isinstance(st, dict) or not any(k in st for k in ("has_undo", "has_redo", "undo_label", "redo_label")):
        return None
    return (
        bool(st.get("has_undo", False)),
        bool(st.get("has_redo", False)),
        str(st.get("undo_label") or "").strip(),
        str(st.get("redo_label") or "").strip(),
    )


def capture_cell_geometry_fingerprint(
    klink_call: Any,
    cell: str,
    *,
    extra_cells: Optional[list[str]] = None,
    limit: int = 2000,
    max_cells: int = 64,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """Capture a deterministic recursive SHA-256 geometry fingerprint of `cell` and all reachable child cells.

    Used to:
    1) Verify exact pre/post geometry before and after `session/revert_turn` (catching same-label and reordered stacks)
    2) Detect out-of-band manual edits / native undo / redo in BOTH flat cells and hierarchical sub-cells (`TOP -> SUB`)
    """
    from collections import deque

    cell_name = str(cell or "").strip()
    if not cell_name:
        try:
            li = klink_call("layout.info", {"verbosity": "summary"}, min(timeout, 2.0)) or {}
            if isinstance(li, dict) and li.get("cell"):
                cell_name = str(li["cell"]).strip()
        except Exception:
            cell_name = ""
    if not cell_name:
        return {"available": False, "complete": False, "cell": "", "hash": ""}

    seed_cells = [cell_name]
    for ec in extra_cells or []:
        ec_s = str(ec or "").strip()
        if ec_s and ec_s not in seed_cells:
            seed_cells.append(ec_s)
    queue: deque[str] = deque(seed_cells)
    visited: set[str] = set()
    cell_records: list[dict[str, Any]] = []
    complete = True
    inst_query_failed = False
    total_shapes = 0
    total_insts = 0

    while queue:
        cur_cell = queue.popleft()
        if cur_cell in visited:
            continue
        if len(visited) >= max(1, int(max_cells)):
            complete = False
            break
        visited.add(cur_cell)

        # 1. Direct shapes in `cur_cell`
        try:
            sq = klink_call("shape.query", {"cell": cur_cell, "limit": int(limit)}, timeout)
        except Exception:
            if cur_cell == cell_name:
                return {"available": False, "complete": False, "error": True, "cell": cell_name, "hash": ""}
            complete = False
            cell_records.append({"cell": cur_cell, "shape_error": True, "shapes": [], "instances": []})
            continue

        if not isinstance(sq, dict) or not isinstance(sq.get("shapes"), list):
            if cur_cell == cell_name:
                return {"available": False, "complete": False, "cell": cell_name, "hash": ""}
            complete = False
            cell_records.append({"cell": cur_cell, "shape_error": True, "shapes": [], "instances": []})
            continue

        if bool(sq.get("truncated")):
            complete = False
        shape_tokens: list[str] = []
        for sh in sq["shapes"]:
            if not isinstance(sh, dict):
                continue
            ly_key = sh.get("layer") if sh.get("layer") is not None else sh.get("layer_index")
            dt_key = sh.get("datatype", "")
            st = str(sh.get("type") or sh.get("kind") or "")
            bb = sh.get("bbox_dbu") or sh.get("bbox_um") or []
            pts = sh.get("points_dbu") or sh.get("points_um") or []
            w = sh.get("width_dbu") if sh.get("width_dbu") is not None else sh.get("width_um", "")
            txt = sh.get("text", "")
            tok = json.dumps([ly_key, dt_key, st, bb, pts, w, txt], separators=(",", ":"), ensure_ascii=False)
            shape_tokens.append(tok)
        shape_tokens.sort()
        total_shapes += len(shape_tokens)

        # 2. Direct child instances of `cur_cell` using KLink 0.7.0's required `parent` parameter.
        #    NEVER swallow instance.query failures as `complete=True`!
        inst_tokens: list[str] = []
        try:
            iq = klink_call("instance.query", {"parent": cur_cell, "limit": 2000}, min(timeout, 2.0))
        except Exception:
            iq = None
            complete = False
            inst_query_failed = True

        if iq is not None:
            if isinstance(iq, dict) and isinstance(iq.get("instances"), list):
                if bool(iq.get("truncated")):
                    complete = False
                for inst in iq["instances"]:
                    if not isinstance(inst, dict):
                        continue
                    child_name = str(inst.get("child") or inst.get("cell") or "").strip()
                    tok = json.dumps(
                        [
                            child_name,
                            inst.get("bbox_dbu") or inst.get("bbox_um") or [],
                            inst.get("trans") or inst.get("origin_dbu") or inst.get("origin_um") or [],
                            inst.get("array"),
                            inst.get("pcell"),
                        ],
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                    inst_tokens.append(tok)
                    if child_name and child_name not in visited:
                        queue.append(child_name)
                inst_tokens.sort()
                total_insts += len(inst_tokens)
            else:
                complete = False
                inst_query_failed = True

        cell_records.append(
            {
                "cell": cur_cell,
                "shapes": shape_tokens,
                "instances": inst_tokens,
            }
        )

    cell_records.sort(key=lambda r: str(r.get("cell") or ""))
    payload = json.dumps(
        {
            "cell": cell_name,
            "complete": complete,
            "cells": cell_records,
        },
        separators=(",", ":"),
        ensure_ascii=False,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return {
        "available": True,
        "complete": complete,
        "cell": cell_name,
        "hash": digest,
        "shape_count": total_shapes,
        "inst_count": total_insts,
        "cells_visited": len(visited),
        "instance_query_failed": inst_query_failed,
    }


def _classify_edit_step_receipt(action: str, resp: Any) -> str:
    """Classify a single KLink `edit.undo`/`edit.redo` receipt as 'changed', 'noop', or 'malformed'.

    Never treats empty `{}` / non-dict / `ok: false` / schema-less dicts as successful execution!
    """
    if not isinstance(resp, dict) or not resp:
        return "malformed"
    if resp.get("ok") is False or resp.get("error") or resp.get("exception"):
        return "malformed"
    has_key = "has_undo" if action == "undo" else "has_redo"
    done_flag = "undone" if action == "undo" else "redone"
    before = resp.get("before")
    after = resp.get("after")
    if isinstance(before, dict):
        if before.get(has_key) is False:
            return "noop"
        if before.get(has_key) is True:
            return "changed"
        if isinstance(after, dict) and after != before:
            return "changed"
        return "malformed"
    if "before" in resp and before is not None and not isinstance(before, dict):
        return "malformed"
    if resp.get(done_flag) is False:
        return "noop"
    if resp.get(has_key) is False and resp.get(done_flag) is not True:
        return "noop"
    if resp.get(done_flag) is True or resp.get("ok") is True or resp.get(has_key) is True:
        return "changed"
    return "malformed"


def _single_edit_step_changed(action: str, resp: Any) -> bool:
    """Inspect a real KLink 0.7.0 `edit.undo`/`edit.redo` response (`before`/`after`) or mock response."""
    return _classify_edit_step_receipt(action, resp) == "changed"


def execute_verified_edit_steps(
    klink_call: Any,
    action: str,
    steps: int,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Execute `edit.undo` / `edit.redo` N times while verifying each step against KLink before/after state.

    Never fabricates success on 0-step no-op, malformed receipts, partial depletion, or timeout/RPC errors.
    """
    act = "redo" if str(action).strip().lower() == "redo" else "undo"
    rpc = "edit.redo" if act == "redo" else "edit.undo"
    req = max(1, min(30, int(steps or 1)))
    done = 0
    last_resp: Optional[dict[str, Any]] = None

    for _ in range(req):
        try:
            r = klink_call(rpc, {}, timeout)
        except TimeoutError as exc:
            return {
                "ok": False,
                "status": "timeout",
                "action": act,
                "requested": req,
                "done": done,
                "error": "执行 %s 超时（已确认 %d/%d 步，画布状态未知，请核实后继续）：%s" % (rpc, done, req, exc),
            }
        except Exception as exc:
            msg = str(exc)
            is_to = "timeout" in msg.lower() or "timed out" in msg.lower()
            return {
                "ok": False,
                "status": "timeout" if is_to else "error",
                "action": act,
                "requested": req,
                "done": done,
                "error": "执行 %s %s（已确认 %d/%d 步）：%s" % (rpc, "超时" if is_to else "失败", done, req, msg),
            }
        last_resp = r if isinstance(r, dict) else {}
        verdict = _classify_edit_step_receipt(act, r)
        if verdict == "malformed":
            return {
                "ok": False,
                "status": "error",
                "receipt_anomalous": True,
                "action": act,
                "requested": req,
                "done": done,
                "last": last_resp,
                "error": "收到异常或格式不完整的 %s 回执（已确认 %d/%d 步，画布状态待核实）" % (rpc, done, req),
            }
        if verdict != "changed":
            break
        done += 1

    if done == req:
        status = "completed"
    elif done > 0:
        status = "partial"
    else:
        status = "noop"
    return {
        "ok": done == req,
        "status": status,
        "action": act,
        "requested": req,
        "done": done,
        "last": last_resp or {},
    }


def _handle_history_undo_redo(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "undo").strip().lower()
    times = max(1, min(30, int(args.get("times") or args.get("steps") or 1)))
    if action == "status":
        res = ctx.call_klink("edit.status", {}) or {}
        return ToolResult.success(res, "已查询撤销栈状态")
    if action not in ("undo", "redo"):
        return ToolResult.failure("未知的 history_undo_redo action：%s" % action)

    out = execute_verified_edit_steps(ctx.call_klink, action, times)
    done = int(out["done"])
    status = str(out["status"])
    verb = "重做" if action == "redo" else "撤销"
    key = "redone" if action == "redo" else "undone"
    payload = {
        "ok": bool(out["ok"]),
        "done": done,
        "status": status,
        key: done,
        "requested": times,
        **({"error": out["error"]} if out.get("error") else {}),
    }
    if status == "completed":
        return ToolResult.success(payload, "已%s %d 步事务" % (verb, done))
    if status == "partial":
        return ToolResult.success(
            payload,
            "仅实际%s %d/%d 步（栈中已无更多可%s记录）" % (verb, done, times, verb),
            verify_status="warning",
            verify_summary="部分%s（%d/%d）" % (verb, done, times),
        )
    if status == "noop":
        msg = "未能%s任何操作（请求 %d 步，实际 0 步：当前栈为空）" % (verb, times)
        payload["error"] = msg
        return ToolResult(ok=False, model_text=json.dumps(payload, ensure_ascii=False), ui_summary=msg)
    msg = str(out.get("error") or ("%s失败（%d/%d 步）" % (verb, done, times)))
    payload["error"] = msg
    return ToolResult(ok=False, model_text=json.dumps(payload, ensure_ascii=False), ui_summary=msg)


def _backup_existing_layout(target_path: Path) -> tuple[str, str]:
    """Create a timestamped safety backup before overwriting an existing GDS/OAS file.

    Returns (backup_path, error_message). Never silently swallows failures!
    """
    if not target_path.is_file():
        return "", ""
    try:
        from datetime import datetime
        import shutil

        bdir = target_path.parent / ".klayout_agent_backups"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bname = "%s.bak_%s%s" % (target_path.stem, stamp, target_path.suffix)
        bpath = bdir / bname
        idx = 1
        while bpath.exists():
            bpath = bdir / ("%s.bak_%s_%d%s" % (target_path.stem, stamp, idx, target_path.suffix))
            idx += 1
        shutil.copy2(str(target_path), str(bpath))
        if not bpath.is_file():
            return "", "备份文件写入后未确认落盘"
        return str(bpath), ""
    except Exception as exc:
        return "", str(exc)


def _preview_save(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    live_file = ""
    try:
        info = ctx.call_klink("layout.info", {"verbosity": "summary"}, 2.5) or {}
        if isinstance(info, dict):
            live_file = str(info.get("file") or "").strip()
    except Exception:
        live_file = ""
    active_file = live_file or (ctx.layout_path if ctx.layout_path and ctx.layout_path != "unsaved" else "")
    explicit_path = str(args.get("path") or "").strip()
    resolved_path = explicit_path or active_file
    will_backup = bool(args.get("backup_existing", True)) and bool(resolved_path) and Path(resolved_path).is_file()
    note = "（覆盖前将自动备份原文件至 .klayout_agent_backups/）" if will_backup else ""
    return {
        "summary": "将当前版图写入磁盘：%s%s" % (resolved_path or "当前打开文件", note),
        "affected_cell": ctx.active_cell or "顶层",
        "resolved_path": resolved_path,
        "expected_active_file": active_file,
    }


def _handle_save_layout(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    from ..session_store import normalize_layout_path

    info = ctx.refresh_layout_meta() or {}
    live_file = str(info.get("file") or "").strip()

    # Guard against active tab/document switch between preview approval and execution!
    exp_active = str(args.get("_approved_active_file") or "").strip()
    if exp_active:
        norm_exp = normalize_layout_path(exp_active)
        norm_live = normalize_layout_path(live_file or ctx.layout_path)
        if norm_exp and norm_live and norm_exp.lower() != norm_live.lower():
            return ToolResult.failure(
                "等待保存确认期间活动版图已切换（确认时：%s，当前：%s），已中止写入以防误覆写其他文件。"
                % (Path(norm_exp).name, Path(norm_live).name)
            )
    exp_target = str(args.get("_approved_target_path") or "").strip()
    path = str(args.get("path") or exp_target or live_file or "").strip()
    if exp_target and path:
        if normalize_layout_path(path).lower() != normalize_layout_path(exp_target).lower():
            return ToolResult.failure(
                "保存目标路径与审批确认时不一致（确认：%s，当前：%s），已中止写入。" % (exp_target, path)
            )
    if not path:
        return ToolResult.failure("当前版图尚未命名，请指定保存路径 path（如 D:/work/out.gds）。")
    target = Path(path)
    backup_path = ""
    if bool(args.get("backup_existing", True)) and target.is_file():
        backup_path, backup_err = _backup_existing_layout(target)
        if backup_err or not backup_path:
            return ToolResult.failure(
                "覆盖原文件前的安全备份失败（%s），已中止写入以保护原版图；请检查目录权限/磁盘空间，或显式另存为新路径。"
                % (backup_err or "未知错误")
            )

    allowlist = args.get("allowlist_layers")
    if isinstance(allowlist, list) and allowlist:
        try:
            resolved_allow = [_resolve_ld_str(x, ctx) for x in allowlist]
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        params: dict[str, Any] = {"path": path, "allowlist_layers": resolved_allow}
        if args.get("cells"):
            params["cells"] = [str(c) for c in args["cells"]]
        res = ctx.call_klink("layout.export_clean", params) or {}
        if backup_path and isinstance(res, dict):
            res = dict(res, backup_path=backup_path)
        bak_note = ("（已自动备份原文件至 %s）" % Path(backup_path).name) if backup_path else ""
        return ToolResult.success(res, "已按指定工艺层导出洁净版图至 %s%s" % (path, bak_note), saved=True)
    res = ctx.call_klink("layout.save_file", {"path": path}) or {}
    if backup_path and isinstance(res, dict):
        res = dict(res, backup_path=backup_path)
    bak_note = ("（已自动备份原文件至 %s）" % Path(backup_path).name) if backup_path else ""
    return ToolResult.success(res, "已保存当前版图至 %s%s" % (path, bak_note), saved=True)


def _handle_lvs_run(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Wrap KLayout's native `lvs.run` (device netlist extraction & reference comparison + LVS browser)."""
    ctx.refresh_layout_meta()
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定待对比的目标单元 cell。")

    tp = ctx.tech_profile if isinstance(ctx.tech_profile, dict) else {}
    ss = tp.get("stack") if isinstance(tp.get("stack"), dict) else (tp.get("stack_spec") if isinstance(tp.get("stack_spec"), dict) else {})

    raw_conds = args.get("conductors")
    conductors: list[str] = []
    if isinstance(raw_conds, list) and raw_conds:
        conductors = [_resolve_ld_str(c, ctx) for c in raw_conds]
    else:
        for c in tp.get("conductors") or ss.get("conductors") or []:
            ld = str(c.get("layer") if isinstance(c, dict) else c).strip()
            if ld:
                rld = _resolve_ld_str(ld, ctx)
                if rld not in conductors:
                    conductors.append(rld)
    if not conductors:
        return ToolResult.failure("lvs_run 需要指定 conductors 导体层列表（如 ['M1','M2'] 或 ['11/0','13/0']）。")

    raw_vias = args.get("vias")
    vias: list[list[str]] = []
    cond_set = set(conductors)
    if isinstance(raw_vias, list) and raw_vias:
        for v in raw_vias:
            if isinstance(v, (list, tuple)) and len(v) == 3:
                vias.append([_resolve_ld_str(v[0], ctx), _resolve_ld_str(v[1], ctx), _resolve_ld_str(v[2], ctx)])
            elif isinstance(v, dict):
                b = v.get("bottom") or v.get("from")
                vl = v.get("layer") or v.get("via_layer")
                t = v.get("top") or v.get("to")
                if b and vl and t:
                    vias.append([_resolve_ld_str(b, ctx), _resolve_ld_str(vl, ctx), _resolve_ld_str(t, ctx)])
    else:
        for v in tp.get("vias") or ss.get("vias") or []:
            if isinstance(v, dict):
                b = v.get("bottom") or v.get("from")
                vl = v.get("layer") or v.get("via_layer")
                t = v.get("top") or v.get("to")
                if b and vl and t:
                    rb, rv, rt = _resolve_ld_str(b, ctx), _resolve_ld_str(vl, ctx), _resolve_ld_str(t, ctx)
                    if rb in cond_set and rt in cond_set:
                        vias.append([rb, rv, rt])

    raw_devices = args.get("devices")
    if not isinstance(raw_devices, dict) or not raw_devices:
        return ToolResult.failure(
            "lvs_run 需要 devices 映射（如 {'RES_CELL': {'terminals': ['A', 'B'], 'terminal_layer': {'A': 'M1', 'B': 'M1'}}}）。"
        )
    norm_devices: dict[str, Any] = {}
    for dcell, cfg in raw_devices.items():
        if not isinstance(cfg, dict):
            return ToolResult.failure("devices[%r] 必须是包含 terminals 的对象。" % dcell)
        nc = dict(cfg)
        if isinstance(cfg.get("terminal_layer"), dict):
            nc["terminal_layer"] = {str(tk): _resolve_ld_str(tv, ctx) for tk, tv in cfg["terminal_layer"].items()}
        norm_devices[str(dcell)] = nc

    spice_path = str(args.get("reference_spice_path") or "").strip()
    ref_netlist = args.get("reference_netlist")
    if spice_path and ref_netlist:
        return ToolResult.failure("reference_spice_path 与 reference_netlist 只能二选一。")
    if not spice_path and not isinstance(ref_netlist, dict):
        return ToolResult.failure("请提供参考网表：reference_spice_path（外部 SPICE 文件路径）或 reference_netlist（{instances, nets}）。")
    reference: dict[str, Any] = {"spice": spice_path} if spice_path else {"netlist": ref_netlist}

    rpc_params: dict[str, Any] = {
        "cell": cell,
        "conductors": conductors,
        "vias": vias,
        "devices": norm_devices,
        "reference": reference,
        "show": bool(args.get("show", True)),
    }
    if str(args.get("out_lvsdb") or "").strip():
        rpc_params["out_lvsdb"] = str(args["out_lvsdb"]).strip()

    res = ctx.call_klink("lvs.run", rpc_params, timeout=60.0) or {}
    match = bool(res.get("match"))
    ndev = int(res.get("device_count") or 0)
    shown = bool(res.get("shown"))
    status = "passed" if match else "failed"
    summary = (
        "LVS 网表对比通过（单元 %s，提取 %d 颗器件%s）"
        % (cell, ndev, "，已打开 KLayout LVS 交叉探针" if shown else "")
        if match
        else "LVS 网表对比不匹配（单元 %s，提取 %d 颗器件%s）"
        % (cell, ndev, "，已在 KLayout LVS 浏览器标出差异" if shown else "")
    )
    return ToolResult.success(
        {"ok": match, "cell": cell, "conductors": conductors, "vias": vias, **res},
        summary,
        verify_status=status,
        verify_summary=summary,
    )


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
            name="lvs_run",
            title="运行 KLayout LVS 网表对比",
            description=(
                "调用 KLayout 原生 LVS 引擎 (`lvs.run`)，按用户给定的器件单元端点定义与导体/过孔层栈从当前版图提取网表，"
                "并与外部 SPICE 文件（reference_spice_path）或结构化参考网表（reference_netlist）进行严格拓扑对比，"
                "默认在 KLayout Netlist/LVS 浏览器中打开 `.lvsdb` 支持版图↔网表交叉探针（只读不改版图）。支持工艺物理层名（如 'M1'）。"
            ),
            parameters={
                "type": "object",
                "required": ["devices"],
                "properties": {
                    "cell": {"type": "string", "description": "待检查顶层单元名（默认当前活动单元）"},
                    "conductors": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "导体层列表（支持物理层名如 ['M1','M2']；省略时尝试从工艺栈读取）",
                    },
                    "vias": {
                        "type": "array",
                        "description": "过孔跨层列表：[[底导体, 过孔层, 顶导体], ...]（省略时尝试从工艺栈读取）",
                        "items": {"type": "array", "items": {"type": "string"}},
                    },
                    "devices": {
                        "type": "object",
                        "description": "器件单元定义：{cell_name: {terminals: ['A','B'], terminal_layer?: {'A':'M1'}, terminal_points_um?: {'A':[[x,y]]}}}",
                    },
                    "reference_spice_path": {"type": "string", "description": "参考 SPICE 网表文件绝对路径（与 reference_netlist 二选一）"},
                    "reference_netlist": {
                        "type": "object",
                        "description": "内联结构化参考网表：{instances:[{instance_id, device_cell}], nets:[{net_id, terminals:['X1.A','X2.B']}]}",
                    },
                    "out_lvsdb": {"type": "string", "description": "可选：保存 .lvsdb 报告路径"},
                    "show": {"type": "boolean", "default": True, "description": "是否在 KLayout 内打开 LVS 交叉探针窗口"},
                },
            },
            risk=RISK_READ,
            handler=_handle_lvs_run,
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
