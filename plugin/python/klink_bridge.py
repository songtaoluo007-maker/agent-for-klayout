"""Tiny klink TCP helper for Agent-side processes (stub ACP / MCP).

Runs in system Python, never inside klayout_app.exe. Layout coordinates
are not expanded here: callers must pass only the RPC they already showed
the designer.
"""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, Optional

# First KLayout listens on 8765. Another window takes the next free port
# through 8799. Cache only a registry match so a later file in the same
# window does not retarget the port, and a miss can still resolve next call.
_RESOLVED_PORT = 0
_EXPLICIT_PORT = 0


def reset_klink_port_cache() -> None:
    global _RESOLVED_PORT, _EXPLICIT_PORT
    _RESOLVED_PORT = 0
    _EXPLICIT_PORT = 0


def set_klink_port(port: Any) -> int:
    """Dynamically bind this agent process to its owning KLayout window's klink port."""
    global _EXPLICIT_PORT
    parsed = _parse_port(port)
    if parsed:
        _EXPLICIT_PORT = parsed
    return _EXPLICIT_PORT


def _parse_port(raw: Any) -> int:
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        return 0
    if 1 <= port <= 65535:
        return port
    return 0


def _norm_path(path: str) -> str:
    raw = (path or "").strip()
    if not raw:
        return ""
    try:
        return os.path.normcase(os.path.abspath(raw))
    except Exception:
        return os.path.normcase(raw)


def _port_for_layout(layout: str) -> int:
    try:
        from klink.mcp.session_registry import SessionRegistry
    except Exception:
        return 0
    try:
        sessions = SessionRegistry().list_sessions(include_stale=False)
    except Exception:
        return 0
    wanted = _norm_path(layout)
    ranked = []
    for rec in sessions:
        if not isinstance(rec, dict):
            continue
        port = _parse_port(rec.get("rpc_port") or rec.get("port") or "")
        if not port:
            continue
        path = _norm_path(str(rec.get("layout_path") or ""))
        try:
            seen = float(rec.get("last_seen") or 0)
        except (TypeError, ValueError):
            seen = 0.0
        ranked.append((port, path, seen))
    if wanted:
        hits = [item for item in ranked if item[1] == wanted]
        if not hits:
            return 0
        hits.sort(key=lambda item: item[2], reverse=True)
        return hits[0][0]
    if len(ranked) == 1:
        return ranked[0][0]
    return 0


def klink_port() -> int:
    """TCP port of the KLayout that owns this sidebar, not always 8765."""
    global _RESOLVED_PORT
    if _EXPLICIT_PORT:
        return _EXPLICIT_PORT
    explicit = _parse_port(os.environ.get("AGENT_CHANNEL_KLINK_PORT") or "")
    if explicit:
        return explicit
    if _RESOLVED_PORT:
        return _RESOLVED_PORT
    found = _port_for_layout(os.environ.get("AGENT_CHANNEL_LAYOUT") or "")
    if found:
        _RESOLVED_PORT = found
        return found
    return 8765


def call_klink(method: str, params: Optional[dict] = None, timeout: float = 20.0) -> Any:
    from klink import KLinkClient

    with KLinkClient(port=klink_port()) as client:
        return client.call(method, params or {}, timeout=timeout)


def screenshot_params(viewport: Optional[dict] = None, max_side: int = 960) -> dict:
    w = int((viewport or {}).get("width_px") or 960)
    h = int((viewport or {}).get("height_px") or 720)
    w = max(16, w)
    h = max(16, h)
    longest = max(w, h)
    if longest > max_side:
        scale = float(max_side) / float(longest)
        w = max(16, int(w * scale))
        h = max(16, int(h * scale))
    return {"mode": "base64", "width_px": w, "height_px": h}


def summarize_screenshot(shot: Optional[dict]) -> str:
    if not shot:
        return "没有截到当前视口。"
    return (
        "已截当前视口 {w}×{h} 像素（{n} 字节）。这是像素图，没有多边形坐标。"
    ).format(
        w=(shot or {}).get("width_px") or "?",
        h=(shot or {}).get("height_px") or "?",
        n=(shot or {}).get("bytes") or 0,
    )


def public_tool_payload(result: Any) -> Any:
    """Drop screenshot bytes and polygon dumps before they reach the dock."""
    if not isinstance(result, dict):
        return result
    out = {}
    for key, value in result.items():
        if key in ("data_url", "points_dbu", "points_um", "pointlist", "polygon_points"):
            continue
        if isinstance(value, str) and (value.startswith("data:image") or "base64," in value[:80]):
            continue
        out[key] = value
    return out


def file_to_data_url(path: str, limit: int = 1_500_000) -> str:
    raw_path = (path or "").strip()
    if not raw_path:
        return ""
    target = Path(raw_path)
    if not target.is_file():
        return ""
    data = target.read_bytes()
    if not data or len(data) > limit:
        return ""
    ext = target.suffix.lower().lstrip(".") or "png"
    mime = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "gif": "image/gif",
        "webp": "image/webp",
        "bmp": "image/bmp",
    }.get(ext, "image/png")
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def with_deepseek_image(messages: list, data_url: str) -> list:
    if not data_url:
        return messages
    out = list(messages)
    last = dict(out[-1])
    text = last.get("content") or ""
    if isinstance(text, list):
        content = list(text)
    else:
        content = [{"type": "text", "text": str(text)}]
    content.append({"type": "image_url", "image_url": {"url": data_url}})
    last["content"] = content
    out[-1] = last
    return out


def with_ollama_image(messages: list, data_url: str) -> list:
    if not data_url:
        return messages
    raw = data_url.split(",", 1)[-1] if "," in data_url else data_url
    out = list(messages)
    last = dict(out[-1])
    last["images"] = [raw]
    out[-1] = last
    return out


def summarize_layout_info(info: dict) -> str:
    """Human summary without polygon coordinates."""
    if not info or not info.get("has_view"):
        return "KLayout 里当前没有打开的版图视图。"
    layers = info.get("layers") or []
    tops = info.get("top_cells") or []
    raw_file = info.get("file") or "(未保存)"
    file_name = raw_file
    if raw_file and raw_file != "(未保存)":
        try:
            from pathlib import Path

            file_name = Path(raw_file).name or raw_file
        except Exception:
            file_name = raw_file
    layer_bits = []
    for ly in layers:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            layer_bits.append("%s/%s" % (ly.get("layer"), ly.get("datatype", 0)))
        elif ly is not None:
            layer_bits.append(str(ly))
    layer_s = "、".join(layer_bits[:16]) if layer_bits else "无"
    if len(layer_bits) > 16:
        layer_s += " 等"
    return (
        "**当前打开**\n"
        "- 单元：{cell}\n"
        "- 文件：{file}\n"
        "- 顶层单元：{n_top} 个\n"
        "- 图层 {n_layers} 个：{layers}\n"
        "\n"
        "没有读取多边形坐标。"
    ).format(
        cell=info.get("cell") or "(无)",
        file=file_name,
        n_top=len(tops),
        n_layers=len(layers),
        layers=layer_s,
    )


def _as_bbox_um(obj: dict, dbu: float = 0.001) -> Optional[list]:
    if not isinstance(obj, dict):
        return None
    box = obj.get("bbox_um")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            return [float(v) for v in box]
        except (TypeError, ValueError):
            return None
    box = obj.get("bbox_dbu")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            scale = float(dbu or 0.001)
            return [float(v) * scale for v in box]
        except (TypeError, ValueError):
            return None
    return None


def _union_bbox_um(boxes: list) -> Optional[list]:
    valid = [b for b in boxes if isinstance(b, (list, tuple)) and len(b) == 4]
    if not valid:
        return None
    return [
        min(b[0] for b in valid),
        min(b[1] for b in valid),
        max(b[2] for b in valid),
        max(b[3] for b in valid),
    ]


def bbox_um_to_dbu(box, dbu: float = 0.001) -> list:
    """Convert [left,bottom,right,top] µm to integer dbu for shape.query."""
    scale = float(dbu or 0.001)
    if scale <= 0:
        scale = 0.001
    return [int(round(float(v) / scale)) for v in box]


def summarize_selection(sel: dict, dbu: float = 0.001) -> str:
    """Count/kind/cell/bbox summary. Drops polygon points."""
    objects = (sel or {}).get("objects") or []
    count = int((sel or {}).get("count") or len(objects))
    if count <= 0:
        return "当前没有选中任何对象。"
    kinds: dict = {}
    cells = []
    layer_idx = []
    boxes = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        shape = obj.get("shape") if isinstance(obj.get("shape"), dict) else {}
        kind = obj.get("kind") or shape.get("type") or "object"
        kinds[kind] = kinds.get(kind, 0) + 1
        cell = obj.get("target_cell") or obj.get("cell")
        if cell:
            cells.append(str(cell))
        li = obj.get("layer_index")
        if li is None:
            li = shape.get("layer_index")
        if li is not None:
            layer_idx.append(str(li))
        box = _as_bbox_um(obj, dbu) or _as_bbox_um(shape, dbu)
        if box:
            boxes.append(box)
    kind_s = "、".join("%s %s" % (n, k) for k, n in list(kinds.items())[:8]) or "对象"
    cell_s = "、".join(list(dict.fromkeys(cells))[:8]) or "—"
    layer_s = "、".join(list(dict.fromkeys(layer_idx))[:12]) or "—"
    extra = "（已截断）" if (sel or {}).get("truncated") else ""
    union = _union_bbox_um(boxes)
    union_s = str(union) if union else "—"
    samples = "；".join(str(b) for b in boxes[:6])
    return (
        "**当前选中**{extra}\n"
        "- 数量：{count}\n"
        "- 类型：{kinds}\n"
        "- 单元：{cells}\n"
        "- 图层索引：{layers}\n"
        "- 并集 bbox_um：{union}\n"
        "- 样例 bbox_um：{samples}\n"
        "\n"
        "没有读取多边形点列。"
    ).format(
        extra=extra,
        count=count,
        kinds=kind_s,
        cells=cell_s,
        layers=layer_s,
        union=union_s,
        samples=samples or "—",
    )


def summarize_cells(raw: dict, dbu: float = 0.001) -> str:
    cells = (raw or {}).get("cells") or []
    total = int((raw or {}).get("total") or len(cells))
    if total <= 0:
        return "当前版图没有单元。"
    lines = ["单元 %s 个（本页 %s）：" % (total, len(cells))]
    for item in cells[:40]:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("cell") or "?"
        box = _as_bbox_um(item, dbu)
        extra = " bbox_um=%s" % box if box else ""
        lines.append("- %s%s" % (name, extra))
    if total > 40:
        lines.append("…其余已省略，可用 name_prefix 再查。")
    return "\n".join(lines)


def _as_vec_um(obj: dict, um_key: str, dbu_key: str, dbu: float) -> Optional[list]:
    if not isinstance(obj, dict):
        return None
    um = obj.get(um_key)
    if isinstance(um, (list, tuple)) and len(um) >= 2:
        try:
            return [float(um[0]), float(um[1])]
        except (TypeError, ValueError):
            pass
    raw = obj.get(dbu_key)
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            scale = float(dbu or 0.001)
            return [float(raw[0]) * scale, float(raw[1]) * scale]
        except (TypeError, ValueError):
            return None
    return None


def summarize_instances(raw: dict, dbu: float = 0.001) -> str:
    insts = (raw or {}).get("instances") or []
    parent = (raw or {}).get("parent") or "—"
    n = int((raw or {}).get("returned") or len(insts))
    if n <= 0:
        return "单元 %s 里没有子实例。" % parent
    lines = ["%s 的子实例 %s 个：" % (parent, n)]
    for item in insts[:40]:
        if not isinstance(item, dict):
            continue
        child = item.get("child") or item.get("cell") or item.get("name") or "?"
        box = _as_bbox_um(item, dbu)
        pos = item.get("position_um")
        if not pos and isinstance(item.get("trans"), dict):
            pos = item.get("trans", {}).get("disp_um")
        bit = "- %s" % child
        if pos:
            bit += " pos_um=%s" % pos
        if box:
            bit += " bbox_um=%s" % box
        arr = item.get("array") if isinstance(item.get("array"), dict) else None
        if arr:
            parts = []
            if arr.get("na") is not None:
                parts.append("na=%s" % arr.get("na"))
            if arr.get("nb") is not None:
                parts.append("nb=%s" % arr.get("nb"))
            a_um = _as_vec_um(arr, "a_um", "a_dbu", dbu)
            b_um = _as_vec_um(arr, "b_um", "b_dbu", dbu)
            if a_um is not None:
                parts.append("a_um=%s" % a_um)
            if b_um is not None:
                parts.append("b_um=%s" % b_um)
            if parts:
                bit += " array " + " ".join(parts)
        lines.append(bit)
    extra = "（已截断）" if (raw or {}).get("truncated") or n > 40 else ""
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def summarize_shape_query(raw: dict, dbu: float = 0.001) -> str:
    shapes = (raw or {}).get("shapes") or (raw or {}).get("items") or []
    if not isinstance(shapes, list):
        shapes = []
    by_layer: dict = {}
    boxes = []
    for item in shapes:
        if not isinstance(item, dict):
            continue
        ld = item.get("layer")
        if ld is None and item.get("layer_index") is not None:
            ld = item.get("layer_index")
        if isinstance(item.get("datatype"), int) and isinstance(item.get("layer"), int):
            ld = "%s/%s" % (item.get("layer"), item.get("datatype"))
        key = str(ld or "?")
        rec = by_layer.setdefault(key, {"n": 0, "boxes": []})
        rec["n"] += 1
        box = _as_bbox_um(item, dbu)
        if box:
            rec["boxes"].append(box)
            boxes.append(box)
    if not by_layer:
        return "这个范围内没有图形（未读点列）。"
    lines = ["图形摘要（只含数量和 bbox，无点列）："]
    for key, rec in list(by_layer.items())[:16]:
        union = _union_bbox_um(rec["boxes"])
        lines.append("- 层 %s：%s 个，bbox_um=%s" % (key, rec["n"], union or "—"))
    union = _union_bbox_um(boxes)
    if union:
        lines.append("并集 bbox_um=%s" % union)
    if (raw or {}).get("truncated"):
        lines.append("已截断，请缩小 bbox 再查。")
    return "\n".join(lines)


def selection_union_bbox_dbu(sel: dict):
    """Union of selected bboxes in dbu. Ignores polygon point lists."""
    boxes = []
    for obj in (sel or {}).get("objects") or []:
        if not isinstance(obj, dict):
            continue
        bb = obj.get("bbox_dbu")
        shape = obj.get("shape") if isinstance(obj.get("shape"), dict) else {}
        if not bb:
            bb = shape.get("bbox_dbu")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            try:
                boxes.append([float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])])
            except (TypeError, ValueError):
                continue
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


UNDO_ALL = 20

_CN_UNDO = (("两", 2), ("俩", 2), ("二", 2), ("三", 3), ("四", 4), ("五", 5))
_UNDO_ALL_WORDS = (
    "都撤销",
    "全部撤销",
    "全撤",
    "都撤",
    "撤销所有",
    "全部都撤",
    "所有",
    "全部",
    "这次",
    "这一轮",
    "刚才",
    "刚画",
    "这批",
    "继续撤",
)


def undo_happened(result: dict) -> bool:
    """True if edit.undo actually had something to reverse.

    Consecutive insert_box share the same undo_label, so before==after is
    not a no-op: has_redo flipping is the only field that changes on the
    first undo, and later undos look identical.
    """
    if not isinstance(result, dict) or not result:
        return False
    before = result.get("before") or {}
    if isinstance(before, dict) and "has_undo" in before:
        return bool(before.get("has_undo"))
    after = result.get("after") or {}
    return before != after


def summarize_undo(result: dict) -> str:
    if not result:
        return "撤销已调用，但没有返回状态。"
    before = result.get("before") or {}
    if isinstance(before, dict) and before.get("has_undo") is False:
        return "没有可撤销的步骤。"
    if not undo_happened(result):
        return "没有可撤销的步骤。"
    label = ""
    if isinstance(before, dict):
        label = str(
            before.get("undo_label")
            or before.get("transaction_for_undo")
            or before.get("label")
            or ""
        )
    if label:
        return "已撤销：%s。" % label
    return "已撤销最近一步（与 Edit > Undo 相同）。"


def parse_undo_count(text: str) -> int:
    """How many Ctrl+Z this sentence asked for. Default 1. All/this-turn → UNDO_ALL."""
    blob = text or ""
    match = re.search(r"(\d+)\s*(?:个|次|步|下)", blob)
    if match:
        try:
            return max(1, min(int(match.group(1)), UNDO_ALL))
        except (TypeError, ValueError):
            pass
    if any(k in blob for k in ("撤销", "undo", "悔一步", "都撤", "全撤", "往回撤")):
        for word, num in _CN_UNDO:
            if word in blob:
                return num
        # 「上一次」含「这次」，但不能当成全部撤销。
        if "上一步" in blob or "上一次" in blob:
            return 1
        if any(k in blob for k in _UNDO_ALL_WORDS):
            return UNDO_ALL
    return 1


def resolve_undo_times(text: str, last_draw: int = 0) -> int:
    n = parse_undo_count(text)
    blob = text or ""
    this_turn = any(k in blob for k in ("这次", "这一轮", "刚才", "刚画", "这批"))
    try:
        last_draw = int(last_draw or 0)
    except (TypeError, ValueError):
        last_draw = 0
    if this_turn and last_draw > 0:
        return max(1, min(last_draw, UNDO_ALL))
    return n


def run_undos(times: int) -> list:
    try:
        times = max(1, min(int(times or 1), UNDO_ALL))
    except (TypeError, ValueError):
        times = 1
    results = []
    for _ in range(times):
        status = {}
        try:
            status = call_klink("edit.status", {}) or {}
        except Exception:
            status = {}
        if isinstance(status, dict) and status.get("has_undo") is False:
            if not results:
                results.append({"before": status, "after": status})
            break
        item = call_klink("edit.undo", {})
        results.append(item if isinstance(item, dict) else {})
        if not undo_happened(results[-1]):
            break
    return results


def summarize_undos(results: list, requested: int) -> str:
    done = 0
    labels = []
    empty = False
    for item in results or []:
        line = summarize_undo(item if isinstance(item, dict) else {})
        if "没有可撤销" in line:
            empty = True
            break
        done += 1
        if line.startswith("已撤销："):
            labels.append(line.replace("已撤销：", "").rstrip("。"))
    if done <= 0:
        return "没有可撤销的步骤。"
    if done == 1 and requested <= 1:
        return summarize_undo(results[0] if results else {})
    extra = "（还想再撤，但已经没有更早的步骤）" if empty and done < requested else ""
    if labels:
        return "已连续撤销 %s 步：%s。%s" % (done, "；".join(labels[:8]), extra)
    return "已连续撤销 %s 步（与连按 Edit > Undo 相同）。%s" % (done, extra)


_LAYER_SLASH = re.compile(r"(\d+)\s*/\s*(\d+)")
_LAYER_WORD = re.compile(r"(?:图层|layer)\s*(\d+)(?:\s*/\s*(\d+))?", re.I)
_SIZE_UM = re.compile(r"(\d+(?:\.\d+)?)\s*(?:um|μm|µm|微米)", re.I)
_PAIR = re.compile(r"(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)")
_BBOX4 = re.compile(
    r"(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)"
)


def parse_layer_ld(text: str, default: tuple[int, int] = (2, 0)) -> tuple[int, int]:
    blob = text or ""
    match = _LAYER_SLASH.search(blob)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = _LAYER_WORD.search(blob)
    if match:
        return int(match.group(1)), int(match.group(2) or 0)
    return default


def _viewport_center(bbox_um) -> tuple[float, float]:
    if isinstance(bbox_um, (list, tuple)) and len(bbox_um) == 4:
        try:
            x1, y1, x2, y2 = [float(v) for v in bbox_um]
            return (x1 + x2) / 2.0, (y1 + y2) / 2.0
        except (TypeError, ValueError):
            pass
    return 0.0, 0.0


def parse_size_um(text: str, default: float = 10.0) -> float:
    match = _SIZE_UM.search(text or "")
    if not match:
        return default
    try:
        val = float(match.group(1))
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


def parse_points_um(text: str) -> list:
    pts = []
    for match in _PAIR.finditer(text or ""):
        try:
            pts.append([float(match.group(1)), float(match.group(2))])
        except (TypeError, ValueError):
            continue
    return pts


_TYPED_POLYGON = re.compile(r"^画(个|一个)?(多边形|三角形)")
_TYPED_POLYGON_HOWTO = re.compile(r"怎么|如何|为什么|为何|什么意思|\?")


def parse_typed_polygon(text: str) -> Optional[dict]:
    """Typed write: 画多边形 0,0 30,0 15,25 到 2/0.

    Needs the 画多边形/画三角形 prefix plus ≥3 explicit µm vertices.
    Bare 「画多边形」 is not a 0-round write: plan_draw would invent a
    viewport rectangle. How-to questions are not writes.
    """
    blob = " ".join((text or "").split())
    if not blob or not _TYPED_POLYGON.match(blob):
        return None
    if _TYPED_POLYGON_HOWTO.search(blob):
        return None
    pts = parse_points_um(blob)
    if len(pts) < 3:
        return None
    layer, datatype = parse_layer_ld(blob)
    return {"points_um": pts, "layer": layer, "datatype": datatype}


# Same ceiling as deepseek_acp.MAX_WRITES. A brief over this is refused whole,
# so the batch never starts and then stops halfway.
INDUSTRIAL_MAX_GEOM = 64
_INDUSTRIAL_HEADER = re.compile(r"^(?:请)?(?:按规格画|画一套|工业画图)")
_INDUSTRIAL_QUESTION = re.compile(r"怎么|如何|为什么|为何|什么意思|是不是|会不会|吗\b|？|\?")
_INDUSTRIAL_CLOSED = (
    (re.compile(r"新建|cell\.create|做成(?:一个)?单元|创建单元", re.I), "不能新建单元。已有单元写成「单元 名字 原点 x,y」。"),
    (re.compile(r"insert_text|文字上掩模|写文字", re.I), "不能把文字写成掩模。"),
    (re.compile(r"flatten|打平", re.I), "不能打平。"),
    (re.compile(r"insert_pcell|画个?圆|画一个圆", re.I), "不能画圆，也不能插入参数单元。"),
    (re.compile(r"画路径|insert_path", re.I), "不能画路径。要多边形就写出至少 3 个顶点。"),
    (re.compile(r"exec\.python|跑宏|跑脚本", re.I), "不能跑宏。"),
)
_SHAPE_LINE = re.compile(r"^层\s*(\d+)\s*/\s*(\d+)\s*(矩形|方块|多边形|三角形)\s+(.+)$")
_INST_LINE = re.compile(
    r"^单元\s+(\S+)\s+原点\s*(-?\d+(?:\.\d+)?)[,，]\s*(-?\d+(?:\.\d+)?)(.*)$"
)
_ARRAY_SPEC = re.compile(
    r"阵列\s*(\d+)\s*[xX×]\s*(\d+)\s*间距\s*"
    r"(-?\d+(?:\.\d+)?)[,，]\s*(-?\d+(?:\.\d+)?)[,，]\s*"
    r"(-?\d+(?:\.\d+)?)[,，]\s*(-?\d+(?:\.\d+)?)"
)
_ROT_SPEC = re.compile(r"旋转\s*(-?\d+(?:\.\d+)?)")
_UNIT_WORD = re.compile(r"(?:µm|μm|um|微米)", re.I)
_BOX4_LINE = re.compile(
    r"^(-?\d+(?:\.\d+)?)[,，]\s*(-?\d+(?:\.\d+)?)[,，]\s*"
    r"(-?\d+(?:\.\d+)?)[,，]\s*(-?\d+(?:\.\d+)?)$"
)
_INDUSTRIAL_FORMAT = (
    "按规格画要逐行写全，单位是 µm，缺一行整套不画、不补顶点。"
    "层 2/0 矩形 0,0,40,8；层 8/0 多边形 0,0 20,0 10,6；"
    "单元 ESD_CT_Pad_33 原点 100,200 阵列 4x1 间距 190,0,0,190。"
    "阵列四段间距必须写出来，不会沿用现场 pitch。"
    "不能新建单元、画圆、写字、打平。允许后才落笔，不存盘。"
)


def _strip_unit_words(text: str) -> str:
    return _UNIT_WORD.sub("", text or "")


def _only_pairs(fragment: str) -> Optional[list]:
    pts = []
    pos = 0
    blob = fragment or ""
    for match in _PAIR.finditer(blob):
        if blob[pos:match.start()].strip():
            return None
        try:
            pts.append([float(match.group(1)), float(match.group(2))])
        except (TypeError, ValueError):
            return None
        pos = match.end()
    if blob[pos:].strip():
        return None
    return pts


def _box_from_fragment(fragment: str):
    blob = " ".join(_strip_unit_words(fragment).split())
    match = _BOX4_LINE.match(blob)
    if match:
        box = [float(match.group(i)) for i in range(1, 5)]
    else:
        pts = _only_pairs(blob)
        if not pts or len(pts) != 2:
            return None
        box = [pts[0][0], pts[0][1], pts[1][0], pts[1][1]]
    if box[2] <= box[0] or box[3] <= box[1]:
        return "bad"
    return box


def _instance_tail(tail: str):
    rest = " ".join((tail or "").split())
    spec = {}
    match = _ARRAY_SPEC.search(rest)
    if match:
        na = int(match.group(1))
        nb = int(match.group(2))
        if na < 1 or nb < 1:
            return None, "阵列的列数和行数都要 ≥ 1。"
        spec["array"] = {
            "na": na,
            "nb": nb,
            "a_um": [float(match.group(3)), float(match.group(4))],
            "b_um": [float(match.group(5)), float(match.group(6))],
        }
        rest = " ".join((rest[: match.start()] + rest[match.end() :]).split())
    elif "阵列" in rest:
        return None, "阵列要写成「阵列 4x1 间距 ax,ay,bx,by」。四段间距都要写明，不会沿用 190。"
    if "镜像" in rest:
        spec["mirror"] = True
        rest = " ".join(rest.replace("镜像", "", 1).split())
    rot = _ROT_SPEC.search(rest)
    if rot:
        spec["rotation"] = float(rot.group(1))
        rest = " ".join((rest[: rot.start()] + rest[rot.end() :]).split())
    elif "旋转" in rest:
        return None, "旋转要写角度，例如「旋转 90」。"
    if rest:
        return None, "这一行多出来的要求没有对应写法：「%s」。" % rest[:24]
    return spec, None


def _industrial_lines(text: str) -> list:
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = []
    for line in raw.split("\n"):
        for piece in re.split(r"[;；]", line):
            piece = " ".join(piece.split())
            if piece:
                lines.append(piece)
    return lines


def parse_industrial_brief(text: str) -> Optional[dict]:
    """Explicit multi-shape spec. None if this is not that spec.

    A hit never invents a layer, a vertex, or a pitch. ok=False means say
    what is missing and write nothing. Questions and locked one-liners miss.
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw or not _INDUSTRIAL_HEADER.match(raw):
        return None
    if _INDUSTRIAL_QUESTION.search(raw):
        return {"ok": False, "ops": [], "summary": "", "spoken": "整套没有写入。" + _INDUSTRIAL_FORMAT}

    rest = _INDUSTRIAL_HEADER.sub("", raw, count=1).strip()
    for pattern, spoken in _INDUSTRIAL_CLOSED:
        if pattern.search(rest):
            return {"ok": False, "ops": [], "summary": "", "spoken": "整套没有写入。" + spoken}
    parts = _industrial_lines(rest)
    if not parts:
        return {"ok": False, "ops": [], "summary": "", "spoken": "整套没有写入。" + _INDUSTRIAL_FORMAT}

    boxes = []
    polygons = []
    instances = []
    for index, line in enumerate(parts, start=1):
        where = "第 %s 行" % index
        shape = _SHAPE_LINE.match(line)
        if shape:
            layer = int(shape.group(1))
            datatype = int(shape.group(2))
            kind = shape.group(3)
            body = shape.group(4).strip()
            if kind in ("矩形", "方块"):
                box = _box_from_fragment(body)
                if box == "bad":
                    return {
                        "ok": False,
                        "ops": [],
                        "summary": "",
                        "spoken": "整套没有写入。%s 的矩形右边必须大于左边、上边必须大于下边。" % where,
                    }
                if not isinstance(box, list):
                    return {
                        "ok": False,
                        "ops": [],
                        "summary": "",
                        "spoken": "整套没有写入。%s 的矩形要 4 个 µm 数 left,bottom,right,top。" % where,
                    }
                boxes.append((layer, datatype, box))
                continue
            pts = _only_pairs(_strip_unit_words(body))
            if not pts or len(pts) < 3:
                return {
                    "ok": False,
                    "ops": [],
                    "summary": "",
                    "spoken": "整套没有写入。%s 的多边形至少 3 个 µm 顶点，例如 0,0 30,0 15,25。" % where,
                }
            polygons.append(
                {
                    "tool": "insert_polygon",
                    "layer": layer,
                    "datatype": datatype,
                    "points_um": pts,
                }
            )
            continue
        inst = _INST_LINE.match(line)
        if inst:
            spec, err = _instance_tail(inst.group(4))
            if err:
                return {"ok": False, "ops": [], "summary": "", "spoken": "整套没有写入。%s：%s" % (where, err)}
            item = {
                "tool": "insert_instance",
                "child": inst.group(1),
                "position_um": [float(inst.group(2)), float(inst.group(3))],
            }
            item.update(spec or {})
            instances.append(item)
            continue
        if line.startswith("层") or line.startswith("单元"):
            reason = "%s 没写全。层要写成「层 2/0 矩形 0,0,40,8」，单元要写成「单元 名字 原点 x,y」。" % where
        else:
            reason = "%s 看不懂：「%s」。要「层 L/D …」或「单元 名字 原点 x,y」。" % (where, line[:40])
        return {"ok": False, "ops": [], "summary": "", "spoken": "整套没有写入。" + reason}

    count = len(boxes) + len(polygons) + len(instances)
    if count > INDUSTRIAL_MAX_GEOM:
        return {
            "ok": False,
            "ops": [],
            "summary": "",
            "spoken": (
                "整套没有写入。这一套有 %s 个图形，超过本轮 %s 个上限。"
                "重复结构请写成已有单元的阵列，不要拆成一堆矩形。"
                % (count, INDUSTRIAL_MAX_GEOM)
            ),
        }

    grouped = {}
    layer_order = []
    for layer, datatype, box in boxes:
        key = (layer, datatype)
        if key not in grouped:
            layer_order.append(key)
            grouped[key] = []
        grouped[key].append(box)
    ops = list(instances)
    for layer, datatype in layer_order:
        ops.append(
            {
                "tool": "insert_boxes",
                "layer": layer,
                "datatype": datatype,
                "boxes_um": grouped[(layer, datatype)],
            }
        )
    ops.extend(polygons)

    bits = []
    for item in instances:
        na = nb = None
        array = item.get("array")
        if isinstance(array, dict):
            na, nb = array.get("na"), array.get("nb")
        place = "单元 %s 原点 %s,%s" % (item["child"], item["position_um"][0], item["position_um"][1])
        if na and nb:
            place += " 阵列 %sx%s" % (na, nb)
        bits.append(place)
    for layer, datatype in layer_order:
        bits.append("%s/%s 矩形 %s 个" % (layer, datatype, len(grouped[(layer, datatype)])))
    for item in polygons:
        bits.append("%s/%s 多边形 %s 点" % (item["layer"], item["datatype"], len(item["points_um"])))
    summary = "按规格写入（允许后才落笔，不存盘）：" + "；".join(bits) + "。先放已有单元，再按层写矩形，再写多边形。"
    return {"ok": True, "ops": ops, "summary": summary, "spoken": summary}


def plan_draw(kind: str, text: str, viewport: Optional[dict] = None, cell: str = "") -> dict:
    """Build a klink write payload from Chinese. Defaults to a 10µm shape at viewport center."""
    layer, datatype = parse_layer_ld(text)
    size = parse_size_um(text)
    cx, cy = _viewport_center((viewport or {}).get("bbox_um"))
    half = size / 2.0
    target = str(cell or "").strip()
    if kind == "draw_polygon":
        pts = parse_points_um(text)
        if "三角" in (text or "") and len(pts) < 3:
            pts = [[cx, cy + half], [cx - half, cy - half], [cx + half, cy - half]]
        if len(pts) < 3:
            pts = [
                [cx - half, cy - half],
                [cx + half, cy - half],
                [cx + half, cy + half],
                [cx - half, cy + half],
            ]
        title = "写入版图 · 画多边形 %s/%s" % (layer, datatype)
        spoken = "将在当前单元画多边形到图层 %s/%s（%s 个点，µm）。允许后写入，可用撤销撤回。" % (
            layer,
            datatype,
            len(pts),
        )
        return {
            "title": title,
            "name": "klink.shape.insert_polygon",
            "kind": "edit",
            "method": "shape.insert_polygon",
            "params": {
                "cell": target,
                "layer": layer,
                "datatype": datatype,
                "points_um": pts,
            },
            "spoken": spoken,
            "layer": layer,
            "datatype": datatype,
        }
    bbox = None
    match = _BBOX4.search(text or "")
    if match and "点" not in (text or ""):
        try:
            bbox = [float(match.group(i)) for i in range(1, 5)]
        except (TypeError, ValueError):
            bbox = None
    if not bbox:
        bbox = [cx - half, cy - half, cx + half, cy + half]
    title = "写入版图 · 画矩形 %s/%s" % (layer, datatype)
    spoken = "将在当前单元画 %.4gµm 矩形到图层 %s/%s。允许后写入，可用撤销撤回。" % (
        size,
        layer,
        datatype,
    )
    return {
        "title": title,
        "name": "klink.shape.insert_box",
        "kind": "edit",
        "method": "shape.insert_box",
        "params": {
            "cell": target,
            "layer": layer,
            "datatype": datatype,
            "bbox_um": bbox,
        },
        "spoken": spoken,
        "layer": layer,
        "datatype": datatype,
        "bbox_um": bbox,
    }


def summarize_draw(kind: str, plan: dict, result: Any) -> str:
    layer = plan.get("layer")
    datatype = plan.get("datatype")
    cell = ((result or {}) if isinstance(result, dict) else {}).get("cell") or plan.get("params", {}).get("cell") or "当前单元"
    if kind == "draw_polygon":
        n = len((plan.get("params") or {}).get("points_um") or [])
        return "已在 %s 的 %s/%s 写入多边形（%s 个点）。可用撤销撤回。没有保存到磁盘。" % (
            cell,
            layer,
            datatype,
            n,
        )
    return "已在 %s 的 %s/%s 写入矩形。可用撤销撤回。没有保存到磁盘。" % (cell, layer, datatype)


MAX_REPLICATE_SHAPES = 24
MAX_REPLICATE_POINTS = 24
_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def first_attachment_image_url(params: Optional[dict]) -> str:
    for item in (params or {}).get("attachments") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("kind") or "") != "image":
            continue
        url = file_to_data_url(str(item.get("path") or ""))
        if url:
            return url
    return ""


def extract_json_object(text: str):
    blob = text or ""
    fence = _JSON_FENCE.search(blob)
    if fence:
        blob = fence.group(1)
    else:
        start = blob.find("{")
        end = blob.rfind("}")
        if start < 0 or end <= start:
            return None
        blob = blob[start : end + 1]
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _floats(seq, count=None):
    if not isinstance(seq, (list, tuple)):
        return None
    out = []
    for item in seq:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            return None
    if count is not None and len(out) != count:
        return None
    return out


def _viewport_box(viewport: Optional[dict]):
    bbox = (viewport or {}).get("bbox_um")
    nums = _floats(bbox, 4)
    if not nums:
        return None
    left, bottom, right, top = nums
    if right == left or top == bottom:
        return None
    return left, bottom, right, top


def _px_to_um(x: float, y: float, box, width_px: float, height_px: float):
    left, bottom, right, top = box
    w = width_px if width_px else 1.0
    h = height_px if height_px else 1.0
    return left + (x / w) * (right - left), top - (y / h) * (top - bottom)


def _rel_to_um(nx: float, ny: float, box):
    left, bottom, right, top = box
    return left + nx * (right - left), bottom + ny * (top - bottom)


def _norm_bbox(vals):
    if not vals or len(vals) != 4:
        return None
    x1, y1, x2, y2 = vals
    left, right = (x1, x2) if x1 <= x2 else (x2, x1)
    bottom, top = (y1, y2) if y1 <= y2 else (y2, y1)
    if right - left <= 1e-9 or top - bottom <= 1e-9:
        return None
    if max(abs(left), abs(bottom), abs(right), abs(top)) > 1e8:
        return None
    return [left, bottom, right, top]


def _norm_points(pts):
    if not pts or len(pts) < 3 or len(pts) > MAX_REPLICATE_POINTS:
        return None
    out = []
    for pair in pts:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            return None
        try:
            x, y = float(pair[0]), float(pair[1])
        except (TypeError, ValueError):
            return None
        if max(abs(x), abs(y)) > 1e8:
            return None
        out.append([x, y])
    return out


def _layer_pair(item, default_ld):
    layer, datatype = default_ld
    raw_layer = item.get("layer")
    raw_dt = item.get("datatype")
    if raw_layer is None and isinstance(item.get("ld"), str):
        layer, datatype = parse_layer_ld(str(item.get("ld")), default_ld)
        return layer, datatype
    try:
        if raw_layer is not None:
            layer = int(raw_layer)
        if raw_dt is not None:
            datatype = int(raw_dt)
    except (TypeError, ValueError):
        return default_ld
    if layer < 0 or layer > 10000 or datatype < 0 or datatype > 10000:
        return default_ld
    return layer, datatype


def _shot_size(shot: Optional[dict], viewport: Optional[dict]):
    width = 0.0
    height = 0.0
    for src in (shot, viewport):
        if not isinstance(src, dict):
            continue
        try:
            width = float(src.get("width_px") or width or 0)
            height = float(src.get("height_px") or height or 0)
        except (TypeError, ValueError):
            continue
    return width, height


def parse_replicate_shapes(
    text: str,
    viewport: Optional[dict] = None,
    shot: Optional[dict] = None,
    default_ld: tuple = (2, 0),
) -> list:
    """Turn a model JSON blob into insert_box / insert_polygon plans."""
    data = extract_json_object(text)
    if not data:
        return []
    raw = data.get("shapes")
    if not isinstance(raw, list):
        return []
    box = _viewport_box(viewport)
    width_px, height_px = _shot_size(shot, viewport)
    plans = []
    for item in raw:
        if not isinstance(item, dict) or len(plans) >= MAX_REPLICATE_SHAPES:
            continue
        kind = str(item.get("kind") or item.get("type") or "box").lower()
        if kind in ("rect", "rectangle", "box"):
            kind = "box"
        elif kind in ("poly", "polygon"):
            kind = "polygon"
        else:
            continue
        layer, datatype = _layer_pair(item, default_ld)
        if kind == "box":
            bbox = _floats(item.get("bbox_um"), 4)
            if not bbox and box is not None:
                px = _floats(item.get("bbox_px") or item.get("bbox_pixel"), 4)
                if px and width_px and height_px:
                    x1, y1 = _px_to_um(px[0], px[1], box, width_px, height_px)
                    x2, y2 = _px_to_um(px[2], px[3], box, width_px, height_px)
                    bbox = [x1, y1, x2, y2]
                else:
                    rel = _floats(item.get("bbox_rel") or item.get("bbox_norm"), 4)
                    if rel:
                        x1, y1 = _rel_to_um(rel[0], rel[1], box)
                        x2, y2 = _rel_to_um(rel[2], rel[3], box)
                        bbox = [x1, y1, x2, y2]
            bbox = _norm_bbox(bbox)
            if not bbox:
                continue
            plans.append(
                {
                    "kind": "draw_box",
                    "title": "写入版图 · 画矩形 %s/%s" % (layer, datatype),
                    "name": "klink.shape.insert_box",
                    "method": "shape.insert_box",
                    "params": {
                        "layer": layer,
                        "datatype": datatype,
                        "bbox_um": bbox,
                    },
                    "layer": layer,
                    "datatype": datatype,
                    "bbox_um": bbox,
                }
            )
            continue
        pts = item.get("points_um")
        if not isinstance(pts, list) and box is not None:
            raw_pts = item.get("points_px") or item.get("points_pixel")
            if isinstance(raw_pts, list) and width_px and height_px:
                pts = []
                for pair in raw_pts:
                    nums = _floats(pair, 2)
                    if not nums:
                        pts = None
                        break
                    pts.append(list(_px_to_um(nums[0], nums[1], box, width_px, height_px)))
            else:
                raw_pts = item.get("points_rel") or item.get("points_norm")
                if isinstance(raw_pts, list):
                    pts = []
                    for pair in raw_pts:
                        nums = _floats(pair, 2)
                        if not nums:
                            pts = None
                            break
                        pts.append(list(_rel_to_um(nums[0], nums[1], box)))
        pts = _norm_points(pts)
        if not pts:
            continue
        plans.append(
            {
                "kind": "draw_polygon",
                "title": "写入版图 · 画多边形 %s/%s" % (layer, datatype),
                "name": "klink.shape.insert_polygon",
                "method": "shape.insert_polygon",
                "params": {
                    "layer": layer,
                    "datatype": datatype,
                    "points_um": pts,
                },
                "layer": layer,
                "datatype": datatype,
            }
        )
    return plans


def build_replicate_prompt(
    user_text: str,
    viewport: Optional[dict] = None,
    info: Optional[dict] = None,
    source: str = "当前视口截图",
) -> str:
    box = _viewport_box(viewport) or (0.0, 0.0, 100.0, 100.0)
    width_px, height_px = _shot_size(None, viewport)
    layers = []
    for ly in (info or {}).get("layers") or []:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            layers.append("%s/%s" % (ly.get("layer"), ly.get("datatype", 0)))
        elif ly is not None:
            layers.append(str(ly))
    layer_s = "、".join(layers[:16]) if layers else "2/0"
    cell = str((info or {}).get("cell") or "当前单元")
    return (
        "用户要求按图在当前打开的版图上复刻可见图形（简化版即可，允许后写入，可撤销）。\n"
        "图的来源：{source}\n"
        "用户原话：{user}\n"
        "当前单元：{cell}\n"
        "当前视口 bbox_um=[left,bottom,right,top]={box}\n"
        "视口像素约 {w}×{h}。图上若有比例尺，按比例尺换成 µm；否则把图铺进当前视口。\n"
        "可用 layer/datatype：{layers}。默认 2/0。图上的 ESD_TR0、FR01 这类字是标注，不是图层号。\n"
        "0.4 mm = 400 µm。坐标必须是微米。\n"
        "只输出 JSON，前后最多一句中文。不要三选一，不要只描述，不要发明客户 PDK 或设计规则。\n"
        "这是按图像素估算，不是规格书。看不清的跳过。最多 {n} 个图形。"
        "走线用细长矩形近似，明显斜线/三角用 3–8 点多边形。\n"
        '{{"summary":"一句话中文","shapes":['
        '{{"kind":"box","layer":2,"datatype":0,"bbox_um":[l,b,r,t]}},'
        '{{"kind":"polygon","layer":2,"datatype":0,"points_um":[[x,y],[x,y],[x,y]]}}'
        "]}}\n"
    ).format(
        source=source,
        user=(user_text or "")[:400],
        cell=cell,
        box=[round(v, 4) for v in box],
        w=int(width_px or 0) or "?",
        h=int(height_px or 0) or "?",
        layers=layer_s,
        n=MAX_REPLICATE_SHAPES,
    )


def summarize_replicate(plans: list, cell: str = "", written: int = 0) -> str:
    n = written if written else len(plans or [])
    layers = []
    for plan in plans or []:
        key = "%s/%s" % (plan.get("layer"), plan.get("datatype"))
        if key not in layers:
            layers.append(key)
    layer_s = "、".join(layers[:8]) or "2/0"
    where = cell or "当前单元"
    return (
        "已按图估算在 %s 写入 %s 个图形（图层 %s）。"
        "这是按图像素估算，不是规格书，也不是客户 PDK。"
        "可用撤销撤回。没有保存到磁盘。"
    ) % (where, n, layer_s)
