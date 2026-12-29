"""Pre-tapeout engineering health scorecard (`tapeout_audit`) and ECO diff (`layout_diff`).

100% read-only against layout geometry (optional non-mutating view highlights only).
Never fabricates foundry/PDK limits: reports exact factual metrics unless the designer
explicitly passes target bounds (e.g. `mfg_grid_um`, `density_bounds`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ..events import RISK_READ
from .registry import ToolContext, ToolDef, ToolRegistry, ToolResult, resolve_layer_spec

RESERVED_KLINK_LAYERS = {
    "999/99": "klink port marker",
    "999/1": "klink anchor marker",
    "999/2": "klink region marker",
    "900/0": "klink keepout marker",
}


def _resolve_ld_str(raw: Any, ctx: Optional[ToolContext], *, default: tuple[int, int] = (1, 0)) -> str:
    l_num, d_num = resolve_layer_spec(raw, ctx=ctx, default=default)
    return "%d/%d" % (l_num, d_num)


def _ld_label(ld: str, ctx: Optional[ToolContext]) -> str:
    tp = ctx.tech_profile if (ctx is not None and isinstance(ctx.tech_profile, dict)) else {}
    info = (tp.get("layers") or {}).get(ld)
    if isinstance(info, dict) and info.get("name") and str(info["name"]) != ld:
        return "%s(%s)" % (info["name"], ld)
    return ld


def _extract_layout_lds(info: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for ly in info.get("layers") or []:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            l_num = int(ly["layer"])
            d_num = int(ly.get("datatype", 0))
            if l_num >= 0 and d_num >= 0:
                ld = "%d/%d" % (l_num, d_num)
                if ld not in out:
                    out.append(ld)
        elif isinstance(ly, str) and "/" in ly and ly not in out:
            out.append(ly.strip())
    return out


def _shape_off_grid(shape: dict[str, Any], grid_dbu: int) -> bool:
    if grid_dbu <= 1:
        return False
    bb = shape.get("bbox_dbu")
    if isinstance(bb, (list, tuple)) and len(bb) == 4:
        for v in bb:
            try:
                if int(v) % grid_dbu != 0:
                    return True
            except (TypeError, ValueError):
                pass
    pts = shape.get("points_dbu")
    if isinstance(pts, list):
        for p in pts[:200]:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    if int(p[0]) % grid_dbu != 0 or int(p[1]) % grid_dbu != 0:
                        return True
                except (TypeError, ValueError):
                    pass
    return False


def _handle_tapeout_audit(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Run a 6-point read-only pre-tapeout engineering health scorecard on the active layout."""
    info = ctx.refresh_layout_meta() or {}
    if not info.get("has_view"):
        return ToolResult.failure("当前 KLayout 没有打开的版图视图，无法执行流片前体检。")
    cell = ctx.resolve_cell(args.get("cell"))
    if not cell:
        return ToolResult.failure("无法确定待体检的顶层单元。")

    dbu = float(info.get("dbu") or ctx.dbu or 0.001)
    all_lds = _extract_layout_lds(info)
    layer_list_err = ""
    try:
        ll = ctx.call_klink("layer.list", {}, 3.0)
        if isinstance(ll, dict) and isinstance(ll.get("layers"), list):
            for ld in _extract_layout_lds(ll):
                if ld not in all_lds:
                    all_lds.append(ld)
        elif ll is None:
            layer_list_err = "layer.list 返回为空"
    except Exception as exc:
        layer_list_err = str(exc)

    raw_layers = args.get("layers")
    if isinstance(raw_layers, list) and raw_layers:
        try:
            target_lds = [_resolve_ld_str(x, ctx) for x in raw_layers]
        except ValueError as exc:
            return ToolResult.failure(str(exc))
    else:
        target_lds = [ld for ld in all_lds if ld not in RESERVED_KLINK_LAYERS][:12]

    checks: list[dict[str, Any]] = []
    highlight_boxes: list[list[float]] = []

    # 1. Reserved / klink scratch marker layer leak check
    leaked = [
        {"layer": ld, "role": RESERVED_KLINK_LAYERS[ld]}
        for ld in all_lds
        if ld in RESERVED_KLINK_LAYERS
    ]
    if layer_list_err and not leaked:
        checks.append(
            {
                "id": "reserved_leaks",
                "title": "保留/辅助标记层泄露检查",
                "status": "incomplete",
                "coverage": "incomplete",
                "error": layer_list_err,
                "count": 0,
                "leaks": [],
                "detail": "layer.list 查询失败（%s），无法确认不存在 999/x 或 900/0 保留标记层残留。" % layer_list_err,
            }
        )
    elif leaked:
        checks.append(
            {
                "id": "reserved_leaks",
                "title": "保留/辅助标记层泄露检查",
                "status": "warning",
                "coverage": "full" if not layer_list_err else "partial",
                "count": len(leaked),
                "leaks": leaked,
                "detail": "检测到 %d 个 klink 辅助标记层（%s），交付前务必使用 save_layout(allowlist_layers=...) 洁净导出。"
                % (len(leaked), ", ".join(x["layer"] for x in leaked)),
            }
        )
    else:
        checks.append(
            {
                "id": "reserved_leaks",
                "title": "保留/辅助标记层泄露检查",
                "status": "passed",
                "coverage": "full",
                "count": 0,
                "leaks": [],
                "detail": "未发现 999/x 或 900/0 辅助标记层残留。",
            }
        )

    # 2 & 3. Dynamic PCell proxy audit & cell hierarchy hygiene
    pcell_proxies: list[str] = []
    empty_cells: list[str] = []
    top_cells: list[str] = list(info.get("top_cells") or [])
    total_cells = 0
    scanned_cells = 0
    cell_list_err = ""
    cell_list_truncated = False
    try:
        cl = ctx.call_klink("cell.list", {"with_bbox": True, "limit": 2000}, 5.0)
        if not isinstance(cl, dict) or not isinstance(cl.get("cells"), list):
            cell_list_err = "cell.list 未返回有效单元列表"
        else:
            cells_list = cl.get("cells") or []
            scanned_cells = len(cells_list)
            total_cells = int(cl.get("total") or scanned_cells)
            if total_cells > scanned_cells or bool(cl.get("truncated")):
                cell_list_truncated = True
            top_from_list: list[str] = []
            for c in cells_list:
                if not isinstance(c, dict):
                    continue
                cname = str(c.get("name") or "")
                if c.get("is_top") and cname:
                    top_from_list.append(cname)
                if c.get("is_proxy") and cname:
                    pcell_proxies.append(cname)
                if c.get("bbox_dbu") is None and cname and not c.get("is_proxy"):
                    empty_cells.append(cname)
            if top_from_list:
                top_cells = top_from_list
    except Exception as exc:
        cell_list_err = str(exc)

    if cell_list_err:
        checks.append(
            {
                "id": "unflattened_pcells",
                "title": "动态 PCell 静态固化检查",
                "status": "incomplete",
                "coverage": "incomplete",
                "error": cell_list_err,
                "count": 0,
                "proxy_cells": [],
                "detail": "cell.list 查询失败（%s），无法确认是否存在未固化 PCell 代理。" % cell_list_err,
            }
        )
    elif pcell_proxies:
        checks.append(
            {
                "id": "unflattened_pcells",
                "title": "动态 PCell 静态固化检查",
                "status": "warning",
                "coverage": "partial" if cell_list_truncated else "full",
                "count": len(pcell_proxies),
                "proxy_cells": pcell_proxies[:20],
                "detail": "发现 %d 个未固化的动态 PCell 代理单元（%s）%s，流片前建议固化为静态多边形。"
                % (len(pcell_proxies), ", ".join(pcell_proxies[:5]), ("（仅扫描 %d/%d 单元）" % (scanned_cells, total_cells)) if cell_list_truncated else ""),
            }
        )
    elif cell_list_truncated:
        checks.append(
            {
                "id": "unflattened_pcells",
                "title": "动态 PCell 静态固化检查",
                "status": "incomplete",
                "coverage": "sampled",
                "scanned_cells": scanned_cells,
                "total_cells": total_cells,
                "count": 0,
                "proxy_cells": [],
                "detail": "单元总数 %d 超出单次扫描上限 %d（抽检未见代理单元，但不能判为全片通过）。" % (total_cells, scanned_cells),
            }
        )
    else:
        checks.append(
            {
                "id": "unflattened_pcells",
                "title": "动态 PCell 静态固化检查",
                "status": "passed",
                "coverage": "full",
                "count": 0,
                "proxy_cells": [],
                "detail": "已全量扫描 %d 个单元，未发现未固化的动态 PCell 代理单元。" % scanned_cells,
            }
        )

    hygiene_warns: list[str] = []
    if len(top_cells) > 1:
        hygiene_warns.append("存在 %d 个顶层单元（%s），洁净导出时建议显式指定 cells=['%s']" % (len(top_cells), ", ".join(top_cells[:5]), cell))
    if empty_cells:
        hygiene_warns.append("发现 %d 个空单元（%s）" % (len(empty_cells), ", ".join(empty_cells[:5])))
    if cell_list_err:
        checks.append(
            {
                "id": "cell_hygiene",
                "title": "单元层次与空单元检查",
                "status": "incomplete",
                "coverage": "incomplete",
                "error": cell_list_err,
                "cells_total": total_cells,
                "top_cells": top_cells[:20],
                "empty_cells": [],
                "detail": "cell.list 查询失败（%s），无法核验空单元与完整层次。" % cell_list_err,
            }
        )
    elif hygiene_warns:
        checks.append(
            {
                "id": "cell_hygiene",
                "title": "单元层次与空单元检查",
                "status": "warning",
                "coverage": "partial" if cell_list_truncated else "full",
                "cells_total": total_cells,
                "scanned_cells": scanned_cells,
                "top_cells": top_cells[:20],
                "empty_cells": empty_cells[:20],
                "detail": "；".join(hygiene_warns),
            }
        )
    elif cell_list_truncated:
        checks.append(
            {
                "id": "cell_hygiene",
                "title": "单元层次与空单元检查",
                "status": "incomplete",
                "coverage": "sampled",
                "cells_total": total_cells,
                "scanned_cells": scanned_cells,
                "top_cells": top_cells[:20],
                "empty_cells": [],
                "detail": "单元总数 %d 超过单次扫描上限 %d，空单元与顶层卫生仅完成抽检，未全片覆盖。" % (total_cells, scanned_cells),
            }
        )
    else:
        checks.append(
            {
                "id": "cell_hygiene",
                "title": "单元层次与空单元检查",
                "status": "passed",
                "coverage": "full",
                "cells_total": total_cells,
                "scanned_cells": scanned_cells,
                "top_cells": top_cells[:20],
                "empty_cells": [],
                "detail": "单顶层单元结构清晰（全量扫描 %d 个单元，无空单元）。" % total_cells,
            }
        )

    # 4. Manufacturing grid alignment check (actual shape bbox_dbu & points_dbu)
    mfg_grid_um = float(args.get("mfg_grid_um") or dbu)
    if mfg_grid_um <= 0:
        mfg_grid_um = dbu
    grid_dbu = max(1, int(round(mfg_grid_um / dbu))) if dbu > 0 else 1
    limit_per_layer = max(20, min(1000, int(args.get("shape_limit_per_layer") or 300)))
    off_grid_hits: list[dict[str, Any]] = []
    off_grid_sampled_layers: list[str] = []
    off_grid_errors: list[str] = []
    checked_shapes = 0
    if grid_dbu > 1 and target_lds:
        for ld in target_lds:
            try:
                sq = ctx.call_klink("shape.query", {"cell": cell, "layers": [ld], "limit": limit_per_layer}, 5.0)
                if not isinstance(sq, dict):
                    off_grid_errors.append("%s: shape.query 返回为空" % ld)
                    continue
            except Exception as exc:
                off_grid_errors.append("%s: %s" % (ld, exc))
                continue
            shapes = sq.get("shapes") or []
            checked_shapes += len(shapes)
            total_in_layer = int(sq.get("total") or len(shapes))
            if bool(sq.get("truncated")) or total_in_layer > len(shapes):
                off_grid_sampled_layers.append("%s(%d/%d)" % (_ld_label(ld, ctx), len(shapes), total_in_layer))
            bad_bbs: list[list[float]] = []
            for sh in shapes:
                if isinstance(sh, dict) and _shape_off_grid(sh, grid_dbu):
                    bb = sh.get("bbox_dbu")
                    if isinstance(bb, (list, tuple)) and len(bb) == 4:
                        bb_um = [round(float(v) * dbu, 4) for v in bb]
                        bad_bbs.append(bb_um)
                        if len(highlight_boxes) < 20:
                            highlight_boxes.append(bb_um)
            if bad_bbs:
                off_grid_hits.append({"layer": _ld_label(ld, ctx), "count": len(bad_bbs), "sample_bboxes_um": bad_bbs[:5]})
        if off_grid_hits:
            og_status = "failed"
            og_cov = "partial" if (off_grid_sampled_layers or off_grid_errors) else "full"
            og_detail = "检出 %d 个图层存在偏离 %.4f µm 制造网格的图形。" % (len(off_grid_hits), mfg_grid_um)
        elif off_grid_errors:
            og_status = "incomplete"
            og_cov = "incomplete"
            og_detail = "部分图层网格查询失败（%s），无法确认全片无离网图形。" % "；".join(off_grid_errors[:4])
        elif off_grid_sampled_layers:
            og_status = "incomplete"
            og_cov = "sampled"
            og_detail = "抽检 %d 个图形未见离网，但以下图层超出抽样上限未全量覆盖：%s（不能判为全片通过）。" % (
                checked_shapes,
                ", ".join(off_grid_sampled_layers[:6]),
            )
        else:
            og_status = "passed"
            og_cov = "full"
            og_detail = "全量检查 %d 个图形全部严格落在 %.4f µm 制造网格上。" % (checked_shapes, mfg_grid_um)
        checks.append(
            {
                "id": "off_grid",
                "title": "制造网格对齐检查",
                "status": og_status,
                "coverage": og_cov,
                "mfg_grid_um": mfg_grid_um,
                "grid_dbu": grid_dbu,
                "checked_shapes": checked_shapes,
                "off_grid_layers": off_grid_hits,
                "sampled_layers": off_grid_sampled_layers,
                "errors": off_grid_errors,
                "detail": og_detail,
            }
        )
    else:
        checks.append(
            {
                "id": "off_grid",
                "title": "制造网格对齐检查",
                "status": "passed",
                "coverage": "full",
                "mfg_grid_um": mfg_grid_um,
                "grid_dbu": 1,
                "checked_shapes": 0,
                "off_grid_layers": [],
                "detail": "制造网格等于数据库精度 dbu=%.4f µm（KLayout 整数 DBU 天然对齐；若晶圆厂要求更粗网格如 0.005 µm 请传入 mfg_grid_um）。"
                % dbu,
            }
        )

    # 5. Per-layer metal density scorecard (strictly factual; bounds checked ONLY if explicitly provided)
    raw_bounds = args.get("density_bounds") if isinstance(args.get("density_bounds"), dict) else {}
    norm_bounds: dict[str, tuple[float, float]] = {}
    for k, v in raw_bounds.items():
        if isinstance(v, (list, tuple)) and len(v) == 2:
            lo, hi = float(v[0]), float(v[1])
            if hi > 1.0:
                lo, hi = lo / 100.0, hi / 100.0
            try:
                norm_bounds[_resolve_ld_str(k, ctx)] = (lo, hi)
            except ValueError as exc:
                return ToolResult.failure(str(exc))

    window_um = args.get("window_um")
    density_rows: list[dict[str, Any]] = []
    density_failures: list[str] = []
    density_errors: list[str] = []
    if bool(args.get("check_density", True)) and target_lds:
        for ld in target_lds:
            dp: dict[str, Any] = {"cell": cell, "layer": ld}
            if isinstance(window_um, (list, tuple)) and len(window_um) == 4:
                dp["window_um"] = [float(v) for v in window_um]
            try:
                dres = ctx.call_klink("geometry.density", dp, 8.0)
                if not isinstance(dres, dict) or dres.get("density") is None:
                    density_errors.append("%s: 未返回有效密度值" % _ld_label(ld, ctx))
                    continue
            except Exception as exc:
                density_errors.append("%s: %s" % (_ld_label(ld, ctx), exc))
                continue
            dens = float(dres.get("density") or 0.0)
            row: dict[str, Any] = {
                "layer": _ld_label(ld, ctx),
                "ld": ld,
                "density": round(dens, 4),
                "density_pct": round(dens * 100.0, 2),
                "area_um2": round(float(dres.get("area_um2") or 0.0), 3),
                "window_area_um2": round(float(dres.get("window_area_um2") or 0.0), 3),
            }
            if ld in norm_bounds:
                lo, hi = norm_bounds[ld]
                row["target_range_pct"] = [round(lo * 100.0, 2), round(hi * 100.0, 2)]
                ok_d = (lo - 1e-9) <= dens <= (hi + 1e-9)
                row["status"] = "passed" if ok_d else "failed"
                if not ok_d:
                    density_failures.append("%s=%.1f%%（要求 %.1f%%~%.1f%%）" % (row["layer"], row["density_pct"], lo * 100.0, hi * 100.0))
            else:
                row["status"] = "info"
            density_rows.append(row)
        if density_failures:
            d_status = "failed"
            d_detail = "密度越界：%s" % "；".join(density_failures)
        elif density_errors:
            d_status = "incomplete"
            d_detail = "部分图层密度计算失败（%s），未完成全部统计。" % "；".join(density_errors[:4])
        else:
            d_status = "passed"
            d_detail = "已统计 %d 个图层的真实覆盖密度（未提供 density_bounds 时仅如实汇报，不编造代工厂上下限）。" % len(density_rows)
        checks.append(
            {
                "id": "layer_density",
                "title": "逐层金属/图形密度报告",
                "status": d_status,
                "coverage": "incomplete" if density_errors else "full",
                "layers": density_rows,
                "errors": density_errors,
                "detail": d_detail,
            }
        )

    # 6. Optional golden cell XOR regression check
    golden_cell = str(args.get("golden_cell") or "").strip()
    if golden_cell:
        try:
            xp: dict[str, Any] = {"cell_a": cell, "cell_b": golden_cell, "only_differing": True}
            if isinstance(raw_layers, list) and raw_layers:
                xp["layers"] = target_lds
            xres = ctx.call_klink("geometry.cell_xor", xp, 15.0) or {}
            eq = bool(xres.get("equal"))
            diffs = xres.get("diff") or []
            for d_ent in diffs[:10]:
                if isinstance(d_ent, dict) and isinstance(d_ent.get("bbox_um"), list) and len(d_ent["bbox_um"]) == 4:
                    if len(highlight_boxes) < 20:
                        highlight_boxes.append(d_ent["bbox_um"])
            checks.append(
                {
                    "id": "golden_xor",
                    "title": "Golden 单元 XOR 回归对比",
                    "status": "passed" if eq else "warning",
                    "coverage": "full",
                    "golden_cell": golden_cell,
                    "equal": eq,
                    "layers_differing": int(xres.get("layers_differing") or 0),
                    "diff": diffs[:12],
                    "detail": (
                        "与参考单元 `%s` 几何完全一致（0 差异）。" % golden_cell
                        if eq
                        else "与参考单元 `%s` 在 %d 个图层存在几何差异。" % (golden_cell, int(xres.get("layers_differing") or len(diffs)))
                    ),
                }
            )
        except Exception as exc:
            checks.append(
                {
                    "id": "golden_xor",
                    "title": "Golden 单元 XOR 回归对比",
                    "status": "incomplete",
                    "coverage": "incomplete",
                    "detail": "XOR 对比失败（未完成）：%s" % exc,
                }
            )

    if highlight_boxes and bool(args.get("highlight", True)):
        try:
            ctx.call_klink(
                "view.highlight",
                {"boxes_um": highlight_boxes[:20], "color": "#EA580C", "line_width": 3, "halo": True, "expire_s": 18},
            )
        except Exception:
            pass

    statuses = [c["status"] for c in checks]
    if "failed" in statuses:
        overall = "failed"
    elif "incomplete" in statuses:
        overall = "incomplete"
    elif "warning" in statuses:
        overall = "warning"
    else:
        overall = "passed"

    n_fail = statuses.count("failed")
    n_inc = statuses.count("incomplete")
    n_warn = statuses.count("warning")
    n_pass = statuses.count("passed")
    cov_values = [str(c.get("coverage") or "full") for c in checks]
    if "incomplete" in cov_values:
        overall_coverage = "incomplete"
    elif "sampled" in cov_values:
        overall_coverage = "sampled"
    else:
        overall_coverage = "full"

    summary = "流片前体检完成（单元 %s）：%d 通过 / %d 警告 / %d 未完成(抽检) / %d 失败" % (cell, n_pass, n_warn, n_inc, n_fail)
    return ToolResult.success(
        {
            "ok": overall in ("passed", "warning"),
            "complete": n_inc == 0,
            "coverage": overall_coverage,
            "status": overall,
            "cell": cell,
            "dbu": dbu,
            "summary_counts": {"passed": n_pass, "warning": n_warn, "incomplete": n_inc, "failed": n_fail},
            "checks": checks,
        },
        summary,
        verify_status=overall,
        verify_summary=summary,
    )


def _handle_layout_diff(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """ECO diff: exact per-layer `cell_xor` (cell_a vs cell_b) OR zero-scar structural diff vs external GDS."""
    ctx.refresh_layout_meta()
    ref_gds = str(args.get("reference_gds_path") or "").strip().strip('"')
    cell_a = str(args.get("cell_a") or "").strip()
    cell_b = str(args.get("cell_b") or "").strip()

    # Mode A: Exact hierarchical per-layer XOR between two cells in active layout
    if cell_a and cell_b:
        rpc: dict[str, Any] = {
            "cell_a": cell_a,
            "cell_b": cell_b,
            "only_differing": bool(args.get("only_differing", True)),
        }
        raw_layers = args.get("layers")
        if isinstance(raw_layers, list) and raw_layers:
            rpc["layers"] = [_resolve_ld_str(x, ctx) for x in raw_layers]
        res = ctx.call_klink("geometry.cell_xor", rpc, timeout=30.0) or {}
        equal = bool(res.get("equal"))
        raw_diffs = res.get("diff") or []
        diffs_out: list[dict[str, Any]] = []
        hl_boxes: list[list[float]] = []
        for ent in raw_diffs:
            if not isinstance(ent, dict):
                continue
            ld = str(ent.get("layer") or "")
            item = dict(ent, layer_label=_ld_label(ld, ctx))
            diffs_out.append(item)
            if int(ent.get("polygon_count") or 0) > 0 and isinstance(ent.get("bbox_um"), list) and len(ent["bbox_um"]) == 4:
                hl_boxes.append(ent["bbox_um"])

        if hl_boxes and bool(args.get("highlight", True)):
            try:
                ctx.call_klink(
                    "view.highlight",
                    {"boxes_um": hl_boxes[:20], "color": "#D946EF", "line_width": 3, "halo": True, "expire_s": 20},
                )
            except Exception:
                pass

        summary = (
            "ECO 几何 XOR 对比完成：`%s` 与 `%s` 在 %d 个图层上完全一致（0 差异）"
            % (cell_a, cell_b, int(res.get("layers_compared") or 0))
            if equal
            else "ECO 几何 XOR 检出差异：`%s` vs `%s` 在 %d/%d 个图层有变动（已洋红高亮差异区）"
            % (cell_a, cell_b, int(res.get("layers_differing") or len(diffs_out)), int(res.get("layers_compared") or 0))
        )
        return ToolResult.success(
            {
                "ok": True,
                "mode": "cell_xor",
                "cell_a": cell_a,
                "cell_b": cell_b,
                "equal": equal,
                "layers_compared": int(res.get("layers_compared") or 0),
                "layers_differing": int(res.get("layers_differing") or 0),
                "diff": diffs_out,
            },
            summary,
            verify_status="passed" if equal else "warning",
            verify_summary=summary,
        )

    # Mode B: Non-destructive structural & per-layer count/bbox diff against external reference GDS/OAS
    if ref_gds:
        p = Path(ref_gds).expanduser()
        if not p.is_absolute() and ctx.layout_path:
            cand = Path(ctx.layout_path).parent / p
            if cand.is_file():
                p = cand
        abs_ref = str(p.resolve()) if p.exists() else str(p)
        ref_info = ctx.call_klink("layout.file_info", {"path": abs_ref, "detail": "counts"}, timeout=30.0) or {}
        live_info = ctx.call_klink("layout.info", {"verbosity": "full"}, timeout=10.0) or {}

        ref_lds = sorted(_extract_layout_lds(ref_info))
        live_lds = sorted(_extract_layout_lds(live_info))
        added_layers = [ld for ld in live_lds if ld not in ref_lds]
        removed_layers = [ld for ld in ref_lds if ld not in live_lds]

        ref_tops = sorted(str(c) for c in (ref_info.get("top_cells") or []))
        live_tops = sorted(str(c) for c in (live_info.get("top_cells") or []))
        dbu_same = abs(float(ref_info.get("dbu") or 0.0) - float(live_info.get("dbu") or 0.0)) < 1e-9

        structural_equal = (
            dbu_same
            and not added_layers
            and not removed_layers
            and ref_tops == live_tops
            and int(ref_info.get("cells_total") or 0) == int(live_info.get("cells_total") or 0)
        )
        summary = (
            "外部参考版图 `%s` 结构基线一致（同 DBU / 同顶层 / 同图层数；如需逐多边形精确 XOR 请先 layout_import 为独立单元再按 cell_a/cell_b 对比）"
            % Path(abs_ref).name
            if structural_equal
            else "与外部参考 `%s` 存在结构差异：新增图层 %d、缺失图层 %d，单元数 %s → %s"
            % (Path(abs_ref).name, len(added_layers), len(removed_layers), ref_info.get("cells_total"), live_info.get("cells_total"))
        )
        return ToolResult.success(
            {
                "ok": True,
                "mode": "external_structural_diff",
                "reference_path": abs_ref,
                "dbu_match": dbu_same,
                "reference_dbu": ref_info.get("dbu"),
                "live_dbu": live_info.get("dbu"),
                "reference_top_cells": ref_tops,
                "live_top_cells": live_tops,
                "reference_cells_total": ref_info.get("cells_total"),
                "live_cells_total": live_info.get("cells_total"),
                "added_layers": [_ld_label(ld, ctx) for ld in added_layers],
                "removed_layers": [_ld_label(ld, ctx) for ld in removed_layers],
                "reference_layer_shape_counts": ref_info.get("layer_shape_counts") or {},
                "reference_bbox_dbu_of": ref_info.get("bbox_dbu_of") or {},
                "hint": "如需逐多边形精确 XOR，可将参考文件用 layout_import(action='merge', on_conflict='rename') 导入后调用 layout_diff(cell_a=..., cell_b=...)。",
            },
            summary,
            verify_status="passed" if structural_equal else "warning",
            verify_summary=summary,
        )

    return ToolResult.failure("layout_diff 需要提供 (cell_a + cell_b) 做精确逐层 XOR，或提供 reference_gds_path 做外部参考版图无污染对比。")


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="tapeout_audit",
            title="流片/交付前全面体检",
            description=(
                "对当前版图执行只读 6 项流片前工程体检并输出结构化计分板："
                "1) klink 保留标记层泄露扫描；2) 未固化动态 PCell 代理检测；3) 空单元与多顶层单元卫生检查；"
                "4) 真实图形制造网格对齐校验（支持显式 mfg_grid_um）；5) 逐层真实金属/图形密度统计（支持用户显式 density_bounds，绝不编造 PDK 上下限）；"
                "6) 可选与 golden_cell 的几何 XOR 回归检查。自动高亮问题区域，不改动版图。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cell": {"type": "string", "description": "待体检顶层单元名（默认当前活动单元）"},
                    "layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：重点体检的图层列表（支持物理层名如 ['M1','VIA1','M2']）",
                    },
                    "mfg_grid_um": {
                        "type": "number",
                        "description": "可选：制造网格步长 µm（如 0.005；省略则使用版图自身 dbu）",
                    },
                    "check_density": {"type": "boolean", "default": True},
                    "window_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "可选：密度统计窗口 [l,b,r,t] µm",
                    },
                    "density_bounds": {
                        "type": "object",
                        "description": "可选：用户明确给出的目标密度区间（如 {'M1': [0.2, 0.7]} 或百分比 [20, 70]）",
                    },
                    "golden_cell": {"type": "string", "description": "可选：同步对比的参考单元名"},
                    "shape_limit_per_layer": {"type": "integer", "default": 300},
                    "highlight": {"type": "boolean", "default": True},
                },
            },
            risk=RISK_READ,
            handler=_handle_tapeout_audit,
        )
    )
    registry.register(
        ToolDef(
            name="layout_diff",
            title="ECO 版图几何与结构差异对比",
            description=(
                "只读对比两版版图差异：传入 cell_a + cell_b 时调用 `geometry.cell_xor` 逐层精确计算层次化多边形 XOR 差异并洋红高亮差异区；"
                "传入 reference_gds_path 时在不污染当前画布的前提下比对 DBU、顶层单元、增删图层与参考文件各层图形统计。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cell_a": {"type": "string", "description": "同版图精确 XOR 单元 A（如当前修改版）"},
                    "cell_b": {"type": "string", "description": "同版图精确 XOR 单元 B（如备份/原版）"},
                    "layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：仅对比指定图层（支持物理层名）",
                    },
                    "only_differing": {"type": "boolean", "default": True},
                    "reference_gds_path": {
                        "type": "string",
                        "description": "外部参考 .gds/.oas 文件路径（只读无污染结构比对）",
                    },
                    "highlight": {"type": "boolean", "default": True},
                },
            },
            risk=RISK_READ,
            handler=_handle_layout_diff,
        )
    )
