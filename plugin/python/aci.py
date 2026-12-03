"""Stage ACI: crop the v1 21-tool list. Place/Draw schemas omit coordinates."""

from __future__ import annotations

import copy
from typing import Any, Optional

# Wrapper injects card geometry; model-side schemas must not list these keys.
_COORD_KEYS = frozenset(
    {
        "position_um",
        "origin_um",
        "array",
        "a_um",
        "b_um",
        "na",
        "nb",
        "box_um",
        "boxes_um",
        "bbox_um",
        "x",
        "y",
        "points",
        "points_um",
        "move_um",
    }
)

INSPECT_KEEP = (
    "layout_info",
    "cell_list",
    "instance_query",
    "shape_summary",
    "selection_get",
    "viewport",
)
PLACE_KEEP = ("insert_instance", "transform_instances", "undo")
DRAW_KEEP = ("insert_boxes", "insert_box", "insert_polygon", "undo")

KEEP_TOOLS = frozenset(INSPECT_KEEP + PLACE_KEEP + DRAW_KEEP)
DEFER_TOOLS = frozenset(
    {
        "zoom_fit",
        "zoom_box",
        "zoom_selection",
        "highlight_box",
        "select_box",
        "screenshot",
        "save_gds",
        "read_project",
    }
)
DELETE_TOOLS = frozenset({"web_search", "transform_shapes"})

BANNED_TOOLS = frozenset(
    {
        "cell.create",
        "insert_text",
        "insert_many",
        "exec.python",
        "insert_pcell",
    }
)
_BANNED_PREFIXES = ("shape.", "cell.", "instance.", "exec.")

_FAKE_PAD_LO = 0.5
_FAKE_PAD_HI = 2.0
_DEFAULT_MARGIN_UM = 50.0

_STRIP_DESC = {
    "insert_instance": "放置已有 child 单元。坐标由作业卡/wrapper 注入，不要传 position_um/array。",
    "transform_instances": "平移/旋转已放置的子实例。位移由作业卡/wrapper 注入，不要传 move_um。",
    "insert_boxes": "批量写入矩形。坐标由作业卡/wrapper 注入，不要传 boxes_um。",
    "insert_box": "写入矩形。坐标由作业卡/wrapper 注入，不要传 bbox_um。",
    "insert_polygon": "写入多边形。顶点由作业卡/wrapper 注入，不要传 points_um。",
}


def classify(name: str) -> str:
    raw = str(name or "").strip()
    if raw in KEEP_TOOLS:
        return "keep"
    if raw in DEFER_TOOLS:
        return "defer"
    return "delete"


def is_banned(name: str) -> bool:
    raw = str(name or "").strip()
    if not raw:
        return False
    if raw in BANNED_TOOLS:
        return True
    for prefix in _BANNED_PREFIXES:
        if raw.startswith(prefix) and raw[len(prefix) :] in BANNED_TOOLS:
            return True
    return False


def _box4(raw: Any):
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        return [float(v) for v in raw]
    except (TypeError, ValueError):
        return None


def fake_pad_reason(
    boxes: Any,
    child_local_bbox: Any = None,
    origin_um: Any = None,
    array: Any = None,
    margin_um: Any = None,
) -> str:
    """Unknown child bbox is not treated as a fake pad."""
    child = _box4(child_local_bbox)
    if child is None:
        return ""
    cl, cb, cr, ct = child
    child_area = max(0.0, cr - cl) * max(0.0, ct - cb)
    if child_area <= 0:
        return ""
    if not isinstance(origin_um, (list, tuple)) or len(origin_um) < 2:
        return ""
    try:
        ox, oy = float(origin_um[0]), float(origin_um[1])
    except (TypeError, ValueError):
        return ""
    na = nb = 1
    ax = ay = bx = by = 0.0
    if isinstance(array, dict):
        try:
            na = max(1, int(array.get("na") or 1))
            nb = max(1, int(array.get("nb") or 1))
        except (TypeError, ValueError):
            na, nb = 1, 1
        a_um = array.get("a_um") or [0, 0]
        b_um = array.get("b_um") or [0, 0]
        try:
            ax, ay = float(a_um[0]), float(a_um[1])
            bx, by = float(b_um[0]), float(b_um[1])
        except (TypeError, ValueError, IndexError):
            ax = ay = bx = by = 0.0
    xs = []
    ys = []
    for j in range(na):
        for i in range(nb):
            dx = j * ax + i * bx
            dy = j * ay + i * by
            xs.extend([ox + dx + cl, ox + dx + cr])
            ys.extend([oy + dy + cb, oy + dy + ct])
    try:
        margin = _DEFAULT_MARGIN_UM if margin_um is None else float(margin_um)
    except (TypeError, ValueError):
        margin = _DEFAULT_MARGIN_UM
    rl, rb, rr, rt = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    for box in boxes or []:
        target = _box4(box)
        if target is None:
            continue
        left, bottom, right, top = target
        ratio = (max(0.0, right - left) * max(0.0, top - bottom)) / child_area
        if ratio < _FAKE_PAD_LO or ratio > _FAKE_PAD_HI:
            continue
        cx, cy = (left + right) / 2.0, (bottom + top) / 2.0
        if rl <= cx <= rr and rb <= cy <= rt:
            return (
                "拒绝手画已有单元：该矩形面积接近 child 局部 bbox，且中心落在预计放置区。"
                "请用 insert_instance 放置已有单元，不要用 insert_box/insert_boxes 冒充焊盘。"
            )
    return ""


def _attr(card: Any, key: str, default: Any = None) -> Any:
    if card is None:
        return default
    if isinstance(card, dict):
        return card.get(key, default)
    return getattr(card, key, default)


def _inspect_names(card: Any) -> tuple:
    names = list(INSPECT_KEEP)
    intent = str(_attr(card, "intent") or "").strip()
    purpose = str(_attr(card, "purpose") or "").strip()
    if intent == "inspect" or purpose == "看全图":
        names.append("zoom_fit")
    if bool(_attr(card, "need_vision", False)):
        names.append("screenshot")
    return tuple(names)


def _tool_name(tool: Any) -> str:
    if isinstance(tool, dict):
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else {}
        return str(fn.get("name") or tool.get("name") or "")
    return str(tool or "")


def _catalog(catalog: Any) -> list:
    if catalog is not None:
        return list(catalog)
    from deepseek_acp import KLAYOUT_TOOLS

    return list(KLAYOUT_TOOLS)


def _index(catalog: Any) -> dict:
    out = {}
    for tool in _catalog(catalog):
        name = _tool_name(tool)
        if name and name not in out:
            out[name] = tool
    return out


def _strip_coords(tool: dict) -> dict:
    fn = tool.get("function")
    if not isinstance(fn, dict):
        return tool
    name = str(fn.get("name") or "")
    params = fn.get("parameters")
    if isinstance(params, dict):
        props = params.get("properties")
        if isinstance(props, dict):
            for key in list(props):
                if key in _COORD_KEYS:
                    props.pop(key, None)
        required = params.get("required")
        if isinstance(required, list):
            kept = [k for k in required if k not in _COORD_KEYS]
            if kept:
                params["required"] = kept
            else:
                params.pop("required", None)
    desc = _STRIP_DESC.get(name)
    if desc:
        fn["description"] = desc
    return tool


def _materialize(names: tuple, catalog: Any, strip_coords: bool) -> list:
    index = _index(catalog)
    tools = []
    for name in names:
        src = index.get(name)
        if src is None:
            continue
        item = copy.deepcopy(src)
        if strip_coords:
            item = _strip_coords(item)
        tools.append(item)
    return tools


def tools_for(stage: str, card: Any = None, catalog: Optional[list] = None) -> list:
    key = str(stage or "").strip().lower()
    if key == "inspect":
        return _materialize(_inspect_names(card), catalog, strip_coords=False)
    if key == "place":
        return _materialize(PLACE_KEEP, catalog, strip_coords=True)
    if key == "draw":
        return _materialize(DRAW_KEEP, catalog, strip_coords=True)
    if key == "chat":
        return _materialize(("layout_info",), catalog, strip_coords=False)
    return []
