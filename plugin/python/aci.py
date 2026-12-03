"""Stage-scoped ACI tool lists.

Draw prefers insert_boxes (one klink txn for N boxes). insert_many is banned
because item kinds include text. Cell / boxes_um are filled by the wrapper.
"""

from __future__ import annotations

from typing import Any, Optional

BANNED_TOOLS = frozenset(
    {
        "insert_many",
        "shape.insert_many",
        "insert_text",
        "shape.insert_text",
        "cell.create",
        "exec.python",
        "exec_python",
        "instance.insert_pcell",
        "insert_pcell",
    }
)

FAKE_PAD_RATIO_LO = 0.5
FAKE_PAD_RATIO_HI = 2.0
DEFAULT_PLACE_MARGIN_UM = 50.0

_DRAW_NAMES = ("insert_boxes", "insert_box", "insert_polygon", "undo")

INSERT_BOXES_TOOL = {
    "type": "function",
    "function": {
        "name": "insert_boxes",
        "description": "按当前 JobCard 一次写入辅助框。cell 与 boxes_um 由包装注入，模型不要传坐标。",
        "parameters": {"type": "object", "properties": {}},
    },
}

_DRAW_FALLBACK = {
    "insert_box": {
        "type": "function",
        "function": {
            "name": "insert_box",
            "description": "写入单个矩形。批量辅助框请用 insert_boxes。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layer": {"type": "integer"},
                    "datatype": {"type": "integer"},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                },
                "required": ["bbox_um"],
            },
        },
    },
    "insert_polygon": {
        "type": "function",
        "function": {
            "name": "insert_polygon",
            "description": "写入多边形，points_um 为 µm 顶点，至少 3 个点。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layer": {"type": "integer"},
                    "datatype": {"type": "integer"},
                    "points_um": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}},
                    },
                },
                "required": ["points_um"],
            },
        },
    },
    "undo": {
        "type": "function",
        "function": {
            "name": "undo",
            "description": "撤销写入。insert_boxes 一批只占 1 次事务。",
            "parameters": {
                "type": "object",
                "properties": {"times": {"type": "integer"}},
            },
        },
    },
}


def is_banned(name: str) -> bool:
    raw = str(name or "").strip()
    if not raw:
        return False
    lowered = raw.lower().replace("-", "_")
    if raw in BANNED_TOOLS or lowered in BANNED_TOOLS:
        return True
    tail = lowered.rsplit(".", 1)[-1]
    if tail in BANNED_TOOLS:
        return True
    return "insert_many" in lowered


def tool_names_for(stage: str, card: Any = None) -> tuple:
    del card
    stage = str(stage or "").strip().lower()
    if stage == "draw":
        return _DRAW_NAMES
    return ()


def _tool_name(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    fn = item.get("function")
    if isinstance(fn, dict):
        return str(fn.get("name") or "")
    return str(item.get("name") or "")


def tools_for(stage: str, card: Any = None, catalog: Optional[list] = None) -> list:
    """Draw whitelist with insert_boxes first. Never includes insert_many."""
    names = tool_names_for(stage, card)
    by_name = {}
    for item in catalog or []:
        n = _tool_name(item)
        if n and not is_banned(n):
            by_name[n] = item
    out = []
    for n in names:
        if is_banned(n):
            continue
        if n == "insert_boxes":
            out.append(INSERT_BOXES_TOOL)
            continue
        item = by_name.get(n) or _DRAW_FALLBACK.get(n)
        if item is not None:
            out.append(item)
    return out


def _as_box4(raw: Any) -> Optional[list]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        return [float(v) for v in raw]
    except (TypeError, ValueError):
        return None


def box_area_um(box: Any) -> float:
    nums = _as_box4(box)
    if not nums:
        return 0.0
    left, bottom, right, top = nums
    return max(0.0, right - left) * max(0.0, top - bottom)


def box_center_um(box: Any) -> Optional[tuple]:
    nums = _as_box4(box)
    if not nums:
        return None
    left, bottom, right, top = nums
    return ((left + right) / 2.0, (bottom + top) / 2.0)


def point_in_box(pt: Any, box: Any) -> bool:
    if not isinstance(pt, (list, tuple)) or len(pt) < 2:
        return False
    nums = _as_box4(box)
    if not nums:
        return False
    try:
        x, y = float(pt[0]), float(pt[1])
    except (TypeError, ValueError):
        return False
    left, bottom, right, top = nums
    return left <= x <= right and bottom <= y <= top


def union_array_bbox_um(origin_um: Any, local_bbox: Any, array: Any = None) -> Optional[list]:
    local = _as_box4(local_bbox)
    if local is None or not isinstance(origin_um, (list, tuple)) or len(origin_um) < 2:
        return None
    try:
        ox, oy = float(origin_um[0]), float(origin_um[1])
    except (TypeError, ValueError):
        return None
    na, nb = 1, 1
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
    left, bottom, right, top = local
    xs = []
    ys = []
    for j in range(na):
        for i in range(nb):
            dx = j * ax + i * bx
            dy = j * ay + i * by
            xs.extend([ox + dx + left, ox + dx + right])
            ys.extend([oy + dy + bottom, oy + dy + top])
    return [min(xs), min(ys), max(xs), max(ys)]


def expand_box_um(box: Any, margin_um: Any) -> Optional[list]:
    nums = _as_box4(box)
    if not nums:
        return None
    try:
        margin = float(margin_um)
    except (TypeError, ValueError):
        margin = 0.0
    left, bottom, right, top = nums
    return [left - margin, bottom - margin, right + margin, top + margin]


def placement_region_um(
    origin_um: Any,
    child_local_bbox: Any,
    array: Any = None,
    margin_um: Any = None,
) -> Optional[list]:
    dut = union_array_bbox_um(origin_um, child_local_bbox, array)
    if dut is None:
        return None
    margin = DEFAULT_PLACE_MARGIN_UM if margin_um is None else margin_um
    return expand_box_um(dut, margin)


def looks_like_fake_pad(box: Any, child_local_bbox: Any, region: Any) -> bool:
    """Area(box)/area(child) in [0.5, 2] and center inside the expected slot.

    Skip (False) when the child local bbox is unknown. Does not key off a
    hardcoded pad width.
    """
    child = _as_box4(child_local_bbox)
    if child is None:
        return False
    child_area = box_area_um(child)
    if child_area <= 0:
        return False
    target = _as_box4(box)
    if target is None:
        return False
    ratio = box_area_um(target) / child_area
    if ratio < FAKE_PAD_RATIO_LO or ratio > FAKE_PAD_RATIO_HI:
        return False
    return point_in_box(box_center_um(target), region)


def fake_pad_reason(
    boxes: Any,
    child_local_bbox: Any = None,
    origin_um: Any = None,
    array: Any = None,
    margin_um: Any = None,
) -> str:
    """Reject the batch if any box looks like a hand-drawn stand-in for child."""
    if _as_box4(child_local_bbox) is None:
        return ""
    region = placement_region_um(origin_um, child_local_bbox, array, margin_um)
    if region is None:
        return ""
    for box in boxes or []:
        if looks_like_fake_pad(box, child_local_bbox, region):
            return (
                "拒绝手画已有单元：该矩形面积接近 child 局部 bbox，且中心落在预计放置区。"
                "请用 insert_instance 放置已有单元，不要用 insert_box/insert_boxes 冒充焊盘。"
            )
    return ""
