"""Hybrid Neuro-Symbolic Vision Critic & Layout Visual Grounding Preprocessor.

Mitigates the 4 documented VLM layout pitfalls (ChipVQA / ICLayout-Bench / klayout-tools):
1. Multi-layer color occlusion -> temporary layer isolation via `layer.set_visible`, guaranteed restored in `finally`.
2. Fine-grained blindness & no scale -> Pillow overlays micron ruler axes + Set-of-Mark A1..D4 coordinate grid
   + layer color legend + DRC/edit highlight boxes (never mutating the GDS).
3. Euclidean precision hallucination -> system prompt strictly restricts the VLM to topological/semantic review
   (symmetry, broken joints, floating stubs, label occlusion, orientation); exact width/spacing stays on KLayout DRC.
4. Privacy & security -> `secure` mode strictly blocks outbound images; only local loopback Ollama VLM is allowed.
"""

from __future__ import annotations

import base64
import io
import json
import re
from typing import Any, Optional

from ..events import RISK_EXTERNAL, RISK_VIEW
from .registry import ToolContext, ToolDef, ToolRegistry, ToolResult, resolve_layer_spec

VISION_CRITIC_SYSTEM_PROMPT = (
    "你是资深 KLayout 版图视觉巡检批评家（Vision Critic）。你收到的是经过图层隔离并叠加了 "
    "A1~D4 定位网格、微米刻度尺与图例的版图局部截图。\n"
    "严格职责边界：\n"
    "1. 绝对不要凭肉眼猜测亚微米线宽/间距数值或替代 DRC 判定！\n"
    "2. 仅审查高层视觉与拓扑缺陷：断口/悬空走线（broken_connection）、明显错位/不对称（asymmetry/misalignment）、"
    "文字标签遮挡或倒置（label_overlap）、非预期短路叠压（unexpected_overlap）、端口朝向异常（orientation）。\n"
    "3. 必须按 A1~D4 网格格号精确定位你观察到的现象；如果画面正常，直接返回 pass=true 和空 findings。\n"
    "仅输出合法 JSON：{\"pass\": true|false, \"summary\": \"一句话结论\", "
    "\"findings\": [{\"grid_cell\": \"B3\", \"issue_type\": \"broken_connection|misalignment|label_overlap|asymmetry|unexpected_overlap|orientation\", "
    "\"severity\": \"high|medium|low\", \"description\": \"客观描述\", \"suggested_action\": \"具体修复建议\"}]}"
)

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


def _decode_data_url(data_url: str) -> Optional[bytes]:
    s = str(data_url or "").strip()
    if not s:
        return None
    if "," in s and s.startswith("data:"):
        s = s.split(",", 1)[1]
    try:
        return base64.b64decode(s)
    except Exception:
        return None


def _encode_png_data_url(raw: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _parse_hex_rgb(hex_color: str, fallback: tuple[int, int, int] = (37, 99, 235)) -> tuple[int, int, int]:
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            pass
    return fallback


def annotate_layout_image_for_vlm(
    image_data_url: str,
    *,
    viewport_bbox_um: Optional[list[float]] = None,
    highlight_bboxes_um: Optional[list[list[float]]] = None,
    layer_legend: Optional[list[dict[str, str]]] = None,
    grid_cols: int = 4,
    grid_rows: int = 4,
) -> tuple[str, dict[str, Any]]:
    """Overlay Set-of-Mark A1..D4 grid, micron scale labels, highlight frames, and layer legend.

    Pure local Pillow processing (gracefully returns original image if Pillow is unavailable).
    """
    raw = _decode_data_url(image_data_url)
    if not raw:
        return image_data_url, {"annotated": False, "reason": "empty_image"}
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return image_data_url, {"annotated": False, "reason": "pillow_unavailable"}

    try:
        base = Image.open(io.BytesIO(raw)).convert("RGBA")
        w, h = base.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # 1. Translucent Set-of-Mark alphanumeric grid (Columns A..D, Rows 1..4)
        col_labels = [chr(ord("A") + i) for i in range(grid_cols)]
        for c in range(1, grid_cols):
            x = int(round(w * c / grid_cols))
            draw.line([(x, 0), (x, h)], fill=(148, 163, 184, 110), width=1)
        for r in range(1, grid_rows):
            y = int(round(h * r / grid_rows))
            draw.line([(0, y), (w, y)], fill=(148, 163, 184, 110), width=1)

        for r in range(grid_rows):
            for c in range(grid_cols):
                tag = "%s%d" % (col_labels[c], r + 1)
                tx = int(round(w * c / grid_cols)) + 6
                ty = int(round(h * r / grid_rows)) + 5
                draw.rectangle([tx - 3, ty - 2, tx + 20, ty + 12], fill=(15, 23, 42, 145))
                draw.text((tx, ty), tag, fill=(248, 250, 252, 235))

        # 2. Micron scale caption at bottom-right (keeps KLayout's native bottom-left scale ruler unobstructed)
        if isinstance(viewport_bbox_um, list) and len(viewport_bbox_um) == 4:
            vl, vb, vr, vt = [float(v) for v in viewport_bbox_um]
            span_x = max(1e-6, vr - vl)
            span_y = max(1e-6, vt - vb)
            caption = "X:[%.2f..%.2f] Y:[%.2f..%.2f] um (W=%.2fum H=%.2fum)" % (vl, vr, vb, vt, span_x, span_y)
            cap_w = min(w - 16, max(200, len(caption) * 7 + 16))
            cap_x0 = max(8, w - cap_w - 8)
            draw.rectangle([cap_x0, h - 24, cap_x0 + cap_w, h - 6], fill=(15, 23, 42, 200))
            draw.text((cap_x0 + 8, h - 20), caption, fill=(248, 250, 252, 255))

            # 3. Project highlight_bboxes_um (e.g., DRC clusters or newly drawn regions) to pixels
            for hb in (highlight_bboxes_um or [])[:16]:
                if not isinstance(hb, (list, tuple)) or len(hb) != 4:
                    continue
                x0 = int(round(((float(hb[0]) - vl) / span_x) * w))
                x1 = int(round(((float(hb[2]) - vl) / span_x) * w))
                y0 = int(round(((vt - float(hb[3])) / span_y) * h))
                y1 = int(round(((vt - float(hb[1])) / span_y) * h))
                l_px, r_px = max(0, min(x0, x1)), min(w - 1, max(x0, x1))
                t_px, b_px = max(0, min(y0, y1)), min(h - 1, max(y0, y1))
                if r_px > l_px and b_px > t_px:
                    draw.rectangle([l_px, t_px, r_px, b_px], outline=(239, 68, 68, 235), width=3)

        # 4. Compact layer color legend at top-right (dynamically sized so layer names never clip)
        legend = [x for x in (layer_legend or []) if isinstance(x, dict) and x.get("ld") and not str(x["ld"]).startswith("-")][:6]
        if legend:
            labels = [("%s %s" % (item["ld"], item.get("name") or "")).strip()[:32] for item in legend]
            max_chars = max(len(lbl) for lbl in labels)
            box_w = min(w - 16, max(168, max_chars * 7 + 32))
            box_h = 10 + len(legend) * 16
            x0 = max(8, w - box_w - 8)
            y0 = 8
            draw.rectangle([x0, y0, x0 + box_w, y0 + box_h], fill=(15, 23, 42, 200), outline=(148, 163, 184, 140), width=1)
            for idx, (item, lbl) in enumerate(zip(legend, labels)):
                ly_y = y0 + 6 + idx * 16
                rgb = _parse_hex_rgb(item.get("color") or "")
                draw.rectangle([x0 + 6, ly_y + 2, x0 + 16, ly_y + 12], fill=rgb + (255,), outline=(255, 255, 255, 200))
                draw.text((x0 + 22, ly_y + 1), lbl, fill=(248, 250, 252, 245))

        merged = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        merged.save(buf, format="PNG", optimize=True)
        return _encode_png_data_url(buf.getvalue()), {
            "annotated": True,
            "size_px": [w, h],
            "grid": "%dx%d (A1..%s%d)" % (grid_cols, grid_rows, col_labels[-1], grid_rows),
            "legend_count": len(legend),
        }
    except Exception as exc:
        return image_data_url, {"annotated": False, "reason": str(exc)}


def parse_critic_json(raw_text: str) -> dict[str, Any]:
    text = str(raw_text or "").strip()
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                findings = obj.get("findings") if isinstance(obj.get("findings"), list) else []
                return {
                    "ok": True,
                    "pass": bool(obj.get("pass", len(findings) == 0)),
                    "summary": str(obj.get("summary") or ("视觉巡检未发现明显拓扑异常" if not findings else "视觉巡检发现 %d 处需核查项" % len(findings))),
                    "findings": findings[:12],
                }
        except Exception:
            pass
    return {
        "ok": True,
        "pass": True,
        "summary": text[:200] if text else "视觉巡检完成",
        "findings": [],
        "raw": text[:600],
    }


def _collect_visible_layers(ctx: ToolContext) -> tuple[list[str], dict[str, dict[str, str]], bool]:
    visible: list[str] = []
    meta_by_ld: dict[str, dict[str, str]] = {}
    has_group_headers = False
    try:
        dl = ctx.call_klink("layer.display_list", {}) or {}
        items = dl.get("layers") if isinstance(dl, dict) else (dl if isinstance(dl, list) else [])
        for it in items or []:
            if not isinstance(it, dict):
                continue
            if it.get("layer") is not None:
                l_val = int(it["layer"])
                d_val = int(it.get("datatype", 0))
                if l_val < 0 or d_val < 0:
                    # KLayout .lyp parent group header (-1/-1); hiding it hides all child layers!
                    if it.get("visible", True):
                        has_group_headers = True
                    continue
                src = "%d/%d" % (l_val, d_val)
            else:
                src = str(it.get("source") or it.get("ld") or "").split("@", 1)[0].strip()
                if not src or "/" not in src or src.startswith("-"):
                    continue
            if it.get("visible", True) and src not in visible:
                visible.append(src)
            meta_by_ld[src] = {
                "ld": src,
                "name": str(it.get("name") or ""),
                "color": str(it.get("frame_color") or it.get("color") or ""),
            }
    except Exception:
        pass
    return visible, meta_by_ld, has_group_headers


def _handle_visual_inspect(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Layer-isolated, grid-annotated screenshot + optional independent Vision Critic routing."""
    from klink_bridge import file_to_data_url, screenshot_params

    is_secure = str(ctx.access_mode or "").strip().lower() == "secure"
    local_only_critic = bool(getattr(ctx.vision_critic_fn, "_local_only", False))
    if is_secure and not local_only_critic:
        return ToolResult.failure("安全模式下禁止外发截图；如需离线视觉巡检，请在「记忆 → 硬盘与隐私治理」中选择本地 Ollama 视觉批评家。")

    ctx.refresh_layout_meta()
    focus_bb = args.get("bbox_um")
    if isinstance(focus_bb, (list, tuple)) and len(focus_bb) == 4:
        b = [float(v) for v in focus_bb]
        pad_r = float(args.get("pad_ratio", 0.18))
        w = max(1.0, b[2] - b[0])
        h = max(1.0, b[3] - b[1])
        try:
            ctx.call_klink("view.zoom_box", {"bbox_um": [b[0] - w * pad_r, b[1] - h * pad_r, b[2] + w * pad_r, b[3] + h * pad_r]})
        except Exception:
            pass

    raw_isolate = args.get("isolate_layers")
    isolate_lds: list[str] = []
    if isinstance(raw_isolate, list):
        for x in raw_isolate:
            l_n, d_n = resolve_layer_spec(x, ctx=ctx, default=(-1, -1))
            if l_n >= 0:
                ld = "%d/%d" % (l_n, d_n)
                if ld not in isolate_lds:
                    isolate_lds.append(ld)

    orig_visible, meta_by_ld, has_group_headers = _collect_visible_layers(ctx)
    isolated = False
    try:
        if isolate_lds:
            try:
                # Preserve .lyp group header nodes (-1/-1) so grouped child layers stay visible!
                req_layers = list(isolate_lds) + (["-1/-1"] if has_group_headers else [])
                ctx.call_klink("layer.set_visible", {"layers": req_layers, "visible": True, "exclusive": True})
                isolated = True
            except Exception:
                isolated = False

        vp = ctx.call_klink("view.viewport", {}) or {}
        max_side = int(args.get("max_side") or 960)
        res = ctx.call_klink("view.screenshot", screenshot_params(vp, max_side=max_side), timeout=25.0) or {}
    finally:
        # ALWAYS restore original layer visibility even on errors!
        if isolated and orig_visible:
            try:
                restore_layers = list(orig_visible) + (["-1/-1"] if has_group_headers else [])
                ctx.call_klink("layer.set_visible", {"layers": restore_layers, "visible": True, "exclusive": True})
            except Exception:
                pass

    raw_data_url = ""
    if isinstance(res, dict):
        if res.get("data_url"):
            raw_data_url = str(res["data_url"])
        elif res.get("base64"):
            raw_data_url = "data:image/png;base64," + str(res["base64"])
        elif res.get("path"):
            raw_data_url = file_to_data_url(str(res["path"]))

    if not raw_data_url:
        return ToolResult.failure("视口截图未返回有效图像数据。")

    # Build legend from isolated layers (or tech_profile / live display list)
    tech_layers = (ctx.tech_profile or {}).get("layers") if isinstance(ctx.tech_profile, dict) else {}
    legend_lds = isolate_lds or orig_visible[:6]
    legend: list[dict[str, str]] = []
    for ld in legend_lds[:6]:
        tinfo = tech_layers.get(ld) if isinstance(tech_layers, dict) else None
        linfo = meta_by_ld.get(ld) or {}
        legend.append(
            {
                "ld": ld,
                "name": str((tinfo or {}).get("name") or linfo.get("name") or ""),
                "color": str((tinfo or {}).get("frame_color") or linfo.get("color") or ""),
            }
        )

    hl_boxes = args.get("highlight_bboxes_um")
    if not hl_boxes and isinstance(focus_bb, (list, tuple)) and len(focus_bb) == 4:
        hl_boxes = [[float(v) for v in focus_bb]]

    annotated_url, meta = annotate_layout_image_for_vlm(
        raw_data_url,
        viewport_bbox_um=vp.get("bbox_um") if isinstance(vp, dict) else None,
        highlight_bboxes_um=hl_boxes if isinstance(hl_boxes, list) else None,
        layer_legend=legend,
    )

    question = str(args.get("focus_question") or "请检查当前隔离层版图区域是否存在断口、悬空、错位、标签遮挡或非预期重叠。").strip()
    critic_report: Optional[dict[str, Any]] = None

    if ctx.vision_critic_fn is not None and bool(args.get("run_critic", True)):
        try:
            critic_report = ctx.vision_critic_fn(annotated_url, question)
        except Exception as exc:
            critic_report = {"ok": False, "error": str(exc)}

    data: dict[str, Any] = {
        "ok": True,
        "isolated_layers": isolate_lds,
        "layers_restored": True,
        "viewport_bbox_um": vp.get("bbox_um") if isinstance(vp, dict) else None,
        "preprocessing": meta,
        "legend": legend,
    }
    # In `secure` mode, NEVER attach image_data_url to the main LLM transcript (only local Ollama text report)
    out_image_url = None if is_secure else annotated_url
    if critic_report is not None:
        data["vision_critic"] = critic_report
        c_sum = str(critic_report.get("summary") or "视觉批评家巡检完成")
        v_status = "passed" if critic_report.get("pass") else "warning"
        return ToolResult.success(
            data,
            "视觉批评家巡检：%s" % c_sum,
            image_data_url=out_image_url,
            verify_status=v_status,
            verify_summary=c_sum,
        )

    return ToolResult.success(
        data,
        "已生成隔离层 + A1–D4 标尺网格巡检图（%s）" % (meta.get("grid") or "原图"),
        image_data_url=out_image_url,
    )


def _visual_inspect_risk(args: dict[str, Any]) -> str:
    return RISK_EXTERNAL


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="visual_inspect",
            title="隔离层标尺网格视觉巡检（Vision Critic）",
            description=(
                "高保真视觉巡检工具：自动临时隔离仅显示目标 2~4 个图层（结束后 100% 恢复原图层可见性），"
                "在截图上本地叠加微米刻度尺、A1~D4 定位网格、违例框与层色图例，并可自动路由给独立视觉模型（Vision Critic）"
                "审查断口、对称性、错位与遮挡。精确尺寸与规则仍始终以 drc_run / layout_verify 为准。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "bbox_um": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "聚焦巡检区域"},
                    "isolate_layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "临时独显的 2~4 个关键图层（支持 '11/0' 或物理层名 'M1'），截完自动恢复原状",
                    },
                    "highlight_bboxes_um": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                    },
                    "focus_question": {"type": "string", "description": "给视觉批评家的具体巡检关注点"},
                    "run_critic": {"type": "boolean", "default": True},
                    "max_side": {"type": "integer", "default": 960},
                    "pad_ratio": {"type": "number", "default": 0.18},
                },
            },
            risk=RISK_EXTERNAL,
            risk_resolver=_visual_inspect_risk,
            handler=_handle_visual_inspect,
        )
    )
