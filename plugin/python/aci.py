"""Draw whitelist and write-path guards. insert_many is banned (can insert text)."""

from __future__ import annotations

from typing import Any

BANNED_TOOLS = frozenset(
    {
        "insert_many",
        "insert_text",
        "insert_pcell",
        "cell.create",
        "exec.python",
    }
)
_BANNED_PREFIXES = ("shape.", "cell.", "instance.", "exec.")

DRAW_TOOLS = ("insert_boxes", "insert_box", "insert_polygon", "undo")

_FAKE_PAD_LO = 0.5
_FAKE_PAD_HI = 2.0
_DEFAULT_MARGIN_UM = 50.0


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


def tools_for(stage: str) -> list:
    if str(stage or "").strip().lower() == "draw":
        return list(DRAW_TOOLS)
    return []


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
