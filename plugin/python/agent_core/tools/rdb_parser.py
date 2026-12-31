"""Zero-dependency KLayout .lyrdb XML parser, edge-pair analytics, and spatial clustering.

Design grounded in:
- KLayout ReportDatabase XML specification (`edge-pair`, `polygon`, `box`, `edge` values)
- EvoDRC (arXiv:2607.20019): spatial layout decomposition into bounded repair clusters
- AgentDRC (2026): structured violation localization instead of raw polygon dumps
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Optional
import xml.etree.ElementTree as ET

_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_PT_RE = re.compile(r"\(\s*(%s)\s*,\s*(%s)\s*\)" % (_NUM, _NUM))
_EDGE_PAIR_RE = re.compile(
    r"edge-pair\s*:\s*\(\s*(%s)\s*,\s*(%s)\s*;\s*(%s)\s*,\s*(%s)\s*\)\s*[|/]\s*"
    r"\(\s*(%s)\s*,\s*(%s)\s*;\s*(%s)\s*,\s*(%s)\s*\)"
    % (_NUM, _NUM, _NUM, _NUM, _NUM, _NUM, _NUM, _NUM),
    re.I,
)
_BOX_RE = re.compile(
    r"box\s*:\s*\(\s*(%s)\s*,\s*(%s)\s*;\s*(%s)\s*,\s*(%s)\s*\)"
    % (_NUM, _NUM, _NUM, _NUM),
    re.I,
)
_EDGE_RE = re.compile(
    r"edge\s*:\s*\(\s*(%s)\s*,\s*(%s)\s*;\s*(%s)\s*,\s*(%s)\s*\)"
    % (_NUM, _NUM, _NUM, _NUM),
    re.I,
)
_POLY_RE = re.compile(r"polygon\s*:\s*\(([^)]+)\)", re.I)
_PAIR_RE = re.compile(r"(%s)\s*,\s*(%s)" % (_NUM, _NUM))
_REQUIRED_UM_RE = re.compile(r"(?:<=?|min(?:imum)?\s*[:=]?)\s*(%s)\s*(?:um|µm|μm)" % _NUM, re.I)
_REQUIRED_UM2_RE = re.compile(r"(?:<=?|min(?:imum)?\s*[:=]?)\s*(%s)\s*(?:um2|µm2|um\^2)" % _NUM, re.I)
_LAYER_LD_RE = re.compile(r"\b(\d{1,4})\s*/\s*(\d{1,4})\b")


def _pt_to_seg_closest(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> tuple[float, float, float]:
    """Return (dist, closest_x, closest_y) from point P to segment AB."""
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - x1, py - y1), x1, y1
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    cx, cy = x1 + t * dx, y1 + t * dy
    return math.hypot(px - cx, py - cy), cx, cy


def _segments_intersect(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> bool:
    def orient(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on_seg(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
        return (
            min(p[0], r[0]) - 1e-12 <= q[0] <= max(p[0], r[0]) + 1e-12
            and min(p[1], r[1]) - 1e-12 <= q[1] <= max(p[1], r[1]) + 1e-12
        )

    o1, o2 = orient(a1, a2, b1), orient(a1, a2, b2)
    o3, o4 = orient(b1, b2, a1), orient(b1, b2, a2)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) <= 1e-12 and on_seg(a1, b1, a2):
        return True
    if abs(o2) <= 1e-12 and on_seg(a1, b2, a2):
        return True
    if abs(o3) <= 1e-12 and on_seg(b1, a1, b2):
        return True
    if abs(o4) <= 1e-12 and on_seg(b1, a2, b2):
        return True
    return False


def segment_to_segment_vector(
    e1: tuple[tuple[float, float], tuple[float, float]],
    e2: tuple[tuple[float, float], tuple[float, float]],
) -> tuple[float, list[float]]:
    """Exact minimum Euclidean distance and unit vector from edge1 -> edge2."""
    if _segments_intersect(e1[0], e1[1], e2[0], e2[1]):
        m1 = ((e1[0][0] + e1[1][0]) * 0.5, (e1[0][1] + e1[1][1]) * 0.5)
        m2 = ((e2[0][0] + e2[1][0]) * 0.5, (e2[0][1] + e2[1][1]) * 0.5)
        vx, vy = m2[0] - m1[0], m2[1] - m1[1]
        norm = math.hypot(vx, vy)
        return 0.0, ([round(vx / norm, 4), round(vy / norm, 4)] if norm > 1e-9 else [1.0, 0.0])

    candidates: list[tuple[float, float, float]] = []
    for p in e1:
        d, cx, cy = _pt_to_seg_closest(p[0], p[1], e2[0][0], e2[0][1], e2[1][0], e2[1][1])
        candidates.append((d, cx - p[0], cy - p[1]))
    for q in e2:
        d, cx, cy = _pt_to_seg_closest(q[0], q[1], e1[0][0], e1[0][1], e1[1][0], e1[1][1])
        candidates.append((d, q[0] - cx, q[1] - cy))

    best_d, vx, vy = min(candidates, key=lambda c: c[0])
    norm = math.hypot(vx, vy)
    unit = [round(vx / norm, 4), round(vy / norm, 4)] if norm > 1e-9 else [1.0, 0.0]
    return round(best_d, 6), unit


def _polygon_area(pts: list[list[float]]) -> float:
    if len(pts) < 3:
        return 0.0
    acc = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return round(abs(acc) * 0.5, 6)


def parse_rdb_value(raw_text: str) -> Optional[dict[str, Any]]:
    """Parse a single KLayout RDB `<value>` string into structured micron geometry."""
    text = str(raw_text or "").strip()
    if not text:
        return None

    m = _EDGE_PAIR_RE.search(text)
    if m:
        nums = [float(m.group(i)) for i in range(1, 9)]
        e1 = ((nums[0], nums[1]), (nums[2], nums[3]))
        e2 = ((nums[4], nums[5]), (nums[6], nums[7]))
        xs = [nums[0], nums[2], nums[4], nums[6]]
        ys = [nums[1], nums[3], nums[5], nums[7]]
        dist, normal = segment_to_segment_vector(e1, e2)
        bb = [round(min(xs), 6), round(min(ys), 6), round(max(xs), 6), round(max(ys), 6)]
        return {
            "kind": "edge_pair",
            "edge1_um": [[round(e1[0][0], 6), round(e1[0][1], 6)], [round(e1[1][0], 6), round(e1[1][1], 6)]],
            "edge2_um": [[round(e2[0][0], 6), round(e2[0][1], 6)], [round(e2[1][0], 6), round(e2[1][1], 6)]],
            "edges": [
                [round(e1[0][0], 6), round(e1[0][1], 6), round(e1[1][0], 6), round(e1[1][1], 6)],
                [round(e2[0][0], 6), round(e2[0][1], 6), round(e2[1][0], 6), round(e2[1][1], 6)],
            ],
            "bbox_um": bb,
            "center_um": [round((bb[0] + bb[2]) * 0.5, 6), round((bb[1] + bb[3]) * 0.5, 6)],
            "actual_dist_um": dist,
            "normal_vec": normal,
        }

    m = _BOX_RE.search(text)
    if m:
        x1, y1, x2, y2 = [float(m.group(i)) for i in range(1, 5)]
        l, r = (x1, x2) if x1 <= x2 else (x2, x1)
        b, t = (y1, y2) if y1 <= y2 else (y2, y1)
        bb = [round(l, 6), round(b, 6), round(r, 6), round(t, 6)]
        return {
            "kind": "box",
            "bbox_um": bb,
            "center_um": [round((l + r) * 0.5, 6), round((b + t) * 0.5, 6)],
            "area_um2": round((r - l) * (t - b), 6),
        }

    m = _POLY_RE.search(text)
    if m:
        body = m.group(1).split("/", 1)[0]  # outer hull before optional hole separator
        pts = [[round(float(a), 6), round(float(b), 6)] for a, b in _PAIR_RE.findall(body)]
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            bb = [min(xs), min(ys), max(xs), max(ys)]
            return {
                "kind": "polygon",
                "bbox_um": bb,
                "center_um": [round((bb[0] + bb[2]) * 0.5, 6), round((bb[1] + bb[3]) * 0.5, 6)],
                "area_um2": _polygon_area(pts),
                "vertex_count": len(pts),
            }

    m = _EDGE_RE.search(text)
    if m:
        x1, y1, x2, y2 = [float(m.group(i)) for i in range(1, 5)]
        bb = [round(min(x1, x2), 6), round(min(y1, y2), 6), round(max(x1, x2), 6), round(max(y1, y2), 6)]
        return {
            "kind": "edge",
            "bbox_um": bb,
            "center_um": [round((bb[0] + bb[2]) * 0.5, 6), round((bb[1] + bb[3]) * 0.5, 6)],
            "length_um": round(math.hypot(x2 - x1, y2 - y1), 6),
        }

    return None


def infer_rule_semantics(category: str, description: str = "", comment: str = "") -> dict[str, Any]:
    """Infer rule kind and explicitly stated threshold from category/description (never invents)."""
    blob = " ".join(x for x in (category, description, comment) if x).strip()
    low = blob.lower()
    kind = "unknown"
    if any(k in low for k in ("enclos", "enc_", "包边", "overlap")):
        kind = "enclosure"
    elif any(k in low for k in ("separat", "sep_", "异层间距")):
        kind = "separation"
    elif any(k in low for k in ("space", "spacing", "s_", "间距", "notch")):
        kind = "min_space"
    elif any(k in low for k in ("width", "w_", "线宽")):
        kind = "min_width"
    elif any(k in low for k in ("area", "面积")):
        kind = "min_area"

    req_um: Optional[float] = None
    req_um2: Optional[float] = None
    m2 = _REQUIRED_UM2_RE.search(blob)
    if m2:
        try:
            req_um2 = float(m2.group(1))
        except ValueError:
            req_um2 = None
    m1 = _REQUIRED_UM_RE.search(blob)
    if m1 and req_um2 is None:
        try:
            req_um = float(m1.group(1))
        except ValueError:
            req_um = None

    layers = list(dict.fromkeys("%s/%s" % (a, b) for a, b in _LAYER_LD_RE.findall(blob)))
    return {
        "rule_kind": kind,
        "required_um": req_um,
        "required_um2": req_um2,
        "layers": layers,
    }


def _collect_categories(parent: ET.Element, prefix: str, out: dict[str, dict[str, Any]]) -> None:
    cats_node = parent.find("categories")
    if cats_node is None:
        return
    for cat in cats_node.findall("category"):
        raw_name = (cat.findtext("name") or "").strip()
        desc = (cat.findtext("description") or "").strip()
        full_name = ("%s.%s" % (prefix, raw_name)) if (prefix and raw_name) else (raw_name or prefix)
        if full_name:
            out[full_name] = {"name": full_name, "description": desc, "count": 0}
        _collect_categories(cat, full_name, out)


def parse_lyrdb_xml(xml_text: str, *, max_items: int = 500) -> dict[str, Any]:
    """Parse KLayout .lyrdb XML string into structured categories, items, and spatial clusters."""
    text = (xml_text or "").strip()
    if not text:
        return {"ok": False, "error": "empty lyrdb xml", "total_violations": 0, "categories": [], "items": [], "clusters": []}
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"ok": False, "error": "lyrdb XML 解析失败: %s" % exc, "total_violations": 0, "categories": [], "items": [], "clusters": []}

    root_tag = str(root.tag or "").split("}")[-1].strip().lower()
    if root_tag != "report-database":
        return {
            "ok": False,
            "error": "lyrdb XML 根节点非法（%r，预期 report-database）" % root.tag,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    if root.find("categories") is None and root.find("cells") is None and root.find("items") is None:
        return {
            "ok": False,
            "error": "lyrdb XML 缺少 <categories>/<cells>/<items> 结构节点，报告不完整",
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    cat_map: dict[str, dict[str, Any]] = {}
    _collect_categories(root, "", cat_map)

    items: list[dict[str, Any]] = []
    total_count = 0
    items_node = root.find("items")
    if items_node is not None:
        for idx, it in enumerate(items_node.findall("item")):
            cat_name = (it.findtext("category") or "").strip().strip("'\"")
            cell_name = (it.findtext("cell") or "").strip().strip("'\"")
            comment = (it.findtext("comment") or "").strip()
            try:
                mult = int(it.findtext("multiplicity") or 1)
            except ValueError:
                mult = 1
            total_count += 1
            if cat_name not in cat_map:
                cat_map[cat_name] = {"name": cat_name, "description": "", "count": 0}
            cat_map[cat_name]["count"] = int(cat_map[cat_name]["count"]) + 1

            if len(items) >= max_items:
                continue

            desc = str(cat_map[cat_name].get("description") or "")
            sem = infer_rule_semantics(cat_name, desc, comment)

            values_node = it.find("values")
            parsed_vals: list[dict[str, Any]] = []
            raw_vals: list[str] = []
            if values_node is not None:
                for vn in values_node.findall("value"):
                    vt = (vn.text or "").strip()
                    if vt:
                        raw_vals.append(vt)
                        pv = parse_rdb_value(vt)
                        if pv is not None:
                            parsed_vals.append(pv)

            primary = parsed_vals[0] if parsed_vals else {}
            item_rec: dict[str, Any] = {
                "id": "V%03d" % (idx + 1),
                "category": cat_name,
                "description": desc,
                "cell": cell_name,
                "multiplicity": mult,
                "comment": comment,
                "rule_kind": sem["rule_kind"],
                "required_um": sem["required_um"],
                "required_um2": sem["required_um2"],
                "layers": sem["layers"],
                "geometry": primary,
                "bbox_um": primary.get("bbox_um"),
                "center_um": primary.get("center_um"),
                "actual_dist_um": primary.get("actual_dist_um"),
                "normal_vec": primary.get("normal_vec"),
                "area_um2": primary.get("area_um2"),
                "raw_value": raw_vals[0] if raw_vals else "",
            }
            if item_rec["required_um"] is not None and item_rec["actual_dist_um"] is not None:
                item_rec["deficit_um"] = round(max(0.0, float(item_rec["required_um"]) - float(item_rec["actual_dist_um"])), 6)
            else:
                item_rec["deficit_um"] = None
            items.append(item_rec)

    categories_out = [c for c in cat_map.values() if int(c.get("count") or 0) > 0]
    categories_out.sort(key=lambda c: (-int(c["count"]), c["name"]))
    clusters, total_clusters, clusters_truncated = cluster_violations_with_meta(items)
    located_items = sum(1 for it in items if isinstance(it.get("bbox_um"), list) and len(it["bbox_um"]) == 4)
    return {
        "ok": True,
        "description": (root.findtext("description") or "").strip(),
        "top_cell": (root.findtext("top-cell") or "").strip(),
        "total_violations": total_count,
        "truncated": total_count > len(items),
        "categories": categories_out,
        "items": items,
        "clusters": clusters,
        "total_clusters": total_clusters,
        "clusters_truncated": clusters_truncated,
        "located_items": located_items,
    }


def parse_lyrdb_file(path: str | Path, *, max_items: int = 500) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": "RDB 文件不存在: %s" % p, "total_violations": 0, "categories": [], "items": [], "clusters": []}
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": "读取 RDB 失败: %s" % exc, "total_violations": 0, "categories": [], "items": [], "clusters": []}
    return parse_lyrdb_xml(text, max_items=max_items)


def _parse_strict_nonneg_int(raw: Any) -> Optional[int]:
    """Parse an exact non-negative integer; strictly rejects bools, fractional floats (e.g. 0.5), NaN, negatives."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer() or raw < 0:
            return None
        return int(raw)
    if isinstance(raw, str):
        s = raw.strip()
        if not s or not s.isdigit():
            return None
        return int(s)
    return None


def parse_klink_rdb_summary(rdb_summary: Any, *, max_items: int = 200) -> dict[str, Any]:
    """Fallback parser when only klink's JSON rdb_summary is available (e.g. unit tests / remote JSON).

    Strictly enforces:
    1) Reject any explicit error flags (`error`, `items_error`, `categories_error`) — never pass as 0 violations!
    2) Reject empty `{}`, fractional totals (`0.5`), NaN/negatives, and category entries missing valid integer `count`.
    3) Recursively aggregate nested `sub_categories`/`subcategories`/`children` when provided, and cross-check
       against `rdb_num_items`/`num_items` if supplied.
    4) Guard against KLink 0.7.0 top-level-only summary blind spot: when `total == 0` AND declared top-level
       categories are non-empty WITHOUT `.lyrdb` or explicit `rdb_num_items`/`subcategories_checked` proof,
       return `ok=False, incomplete=True, unverified_subcategories=True` rather than falsely claiming 0 violations!
    """
    if not isinstance(rdb_summary, dict) or not rdb_summary:
        return {"ok": False, "error": "rdb_summary 为空，缺少可核对的违例计数", "total_violations": 0, "categories": [], "items": [], "clusters": []}

    # 1. Fail closed on ANY explicit error / exception / failure status inside the summary payload
    if rdb_summary.get("ok") is False:
        return {
            "ok": False,
            "error": "rdb_summary 明确返回 ok=false：%s" % str(rdb_summary.get("error") or rdb_summary.get("message") or ""),
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    st_val = str(rdb_summary.get("status") or "").strip().lower()
    if st_val in ("error", "failed", "exception", "incomplete"):
        return {
            "ok": False,
            "incomplete": st_val == "incomplete",
            "error": "rdb_summary 状态异常（status=%s）：%s" % (st_val, str(rdb_summary.get("error") or "")),
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    for err_key in ("error", "errors", "items_error", "categories_error", "exception"):
        err_val = rdb_summary.get(err_key)
        if err_val:
            return {
                "ok": False,
                "error": "rdb_summary 包含读取错误（%s）：%s" % (err_key, str(err_val)),
                "total_violations": 0,
                "categories": [],
                "items": [],
                "clusters": [],
            }
    raw_status = str(rdb_summary.get("status") or "").strip().lower()
    if raw_status in ("error", "failed", "fail", "timeout", "timed_out", "incomplete", "partial", "aborted", "cancelled"):
        return {
            "ok": False,
            "incomplete": raw_status in ("incomplete", "partial", "timeout", "timed_out"),
            "error": "rdb_summary.status 报告异常状态（%s），拒绝判定通过" % raw_status,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    for bflag in ("incomplete", "partial", "timed_out", "truncated", "items_truncated", "categories_truncated", "subcategories_truncated"):
        if bflag in rdb_summary and rdb_summary.get(bflag) is not None and not isinstance(rdb_summary.get(bflag), bool):
            return {
                "ok": False,
                "incomplete": True,
                "error": "rdb_summary.%s 格式非法（预期布尔值，实际 %r）" % (bflag, rdb_summary.get(bflag)),
                "total_violations": 0,
                "categories": [],
                "items": [],
                "clusters": [],
            }
    for sflag in ("subcategories_checked", "recursive_categories"):
        if sflag in rdb_summary and rdb_summary.get(sflag) is not None and not isinstance(rdb_summary.get(sflag), bool):
            return {
                "ok": False,
                "incomplete": True,
                "unverified_subcategories": True,
                "error": "rdb_summary.%s 必须为布尔值（实际 %r），拒绝判定子分类已核实" % (sflag, rdb_summary.get(sflag)),
                "total_violations": 0,
                "categories": [],
                "items": [],
                "clusters": [],
            }
    if (
        rdb_summary.get("incomplete") is True
        or rdb_summary.get("partial") is True
        or rdb_summary.get("timed_out") is True
    ):
        return {
            "ok": False,
            "incomplete": True,
            "unverified_subcategories": True,
            "error": "rdb_summary 明确标示结果不完整或超时（incomplete/partial/timed_out），拒绝判定通过",
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    # 2. Strict non-negative integer check across ALL present total fields (never break on first key!)
    explicit_total: Optional[int] = None
    for tkey in ("total_items", "total_violations", "total", "item_count", "violation_count", "count"):
        if tkey in rdb_summary and rdb_summary.get(tkey) is not None:
            parsed_n = _parse_strict_nonneg_int(rdb_summary.get(tkey))
            if parsed_n is None:
                return {
                    "ok": False,
                    "error": "rdb_summary.%s 不是有效的非负整数（%r）" % (tkey, rdb_summary.get(tkey)),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                }
            explicit_total = parsed_n if explicit_total is None else max(explicit_total, parsed_n)

    # Optional total report count cross-check (`rdb.num_items()`) across ALL present num_items keys
    rdb_num_items: Optional[int] = None
    for nkey in ("rdb_num_items", "num_items"):
        if nkey in rdb_summary and rdb_summary.get(nkey) is not None:
            parsed_ni = _parse_strict_nonneg_int(rdb_summary.get(nkey))
            if parsed_ni is None:
                return {
                    "ok": False,
                    "error": "rdb_summary.%s 不是有效的非负整数（%r）" % (nkey, rdb_summary.get(nkey)),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                }
            rdb_num_items = parsed_ni if rdb_num_items is None else max(rdb_num_items, parsed_ni)

    # Validate container types strictly: non-list `categories` or `items` MUST fail closed (never coerce to [])!
    cats_raw = rdb_summary.get("categories")
    if "categories" in rdb_summary and cats_raw is not None and not isinstance(cats_raw, list):
        return {
            "ok": False,
            "error": "rdb_summary.categories 格式非法（预期 list，实际 %s）" % type(cats_raw).__name__,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    items_raw = rdb_summary.get("items")
    if "items" in rdb_summary and items_raw is not None and not isinstance(items_raw, list):
        return {
            "ok": False,
            "error": "rdb_summary.items 格式非法（预期 list，实际 %s）" % type(items_raw).__name__,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }
    cats_list = cats_raw if isinstance(cats_raw, list) else []
    items_list = items_raw if isinstance(items_raw, list) else []

    cat_desc_map: dict[str, str] = {}
    categories_out: list[dict[str, Any]] = []
    valid_cat_counts = 0
    missing_cat_counts = 0
    branch_verified_flags: list[bool] = []
    any_node_truncated = False
    top_cat_names: list[str] = []

    def _walk_cat(node: Any, prefix: str) -> tuple[Optional[dict[str, Any]], bool]:
        nonlocal valid_cat_counts, missing_cat_counts, any_node_truncated
        if not isinstance(node, dict):
            return (
                {
                    "ok": False,
                    "error": "rdb_summary 分类节点格式非法（预期 dict，实际 %s）" % type(node).__name__,
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                },
                False,
            )
        raw_name = str(node.get("name") or "").strip()
        full_name = ("%s.%s" % (prefix, raw_name)) if (prefix and raw_name) else (raw_name or prefix)
        desc = str(node.get("description") or "")
        for err_key in ("error", "errors", "items_error", "categories_error", "exception"):
            if node.get(err_key):
                return (
                    {
                        "ok": False,
                        "error": "rdb_summary 分类 '%s' 包含读取错误（%s）：%s"
                        % (full_name or "未命名分类", err_key, str(node.get(err_key))),
                        "total_violations": 0,
                        "categories": [],
                        "items": [],
                        "clusters": [],
                    },
                    False,
                )
        if node.get("ok") is False:
            return (
                {
                    "ok": False,
                    "error": "rdb_summary 分类 '%s' 明确返回 ok=false" % (full_name or "未命名分类"),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                },
                False,
            )
        node_status = str(node.get("status") or "").strip().lower()
        if node_status in ("error", "failed", "fail", "timeout", "timed_out", "incomplete", "partial", "aborted", "cancelled"):
            return (
                {
                    "ok": False,
                    "error": "rdb_summary 分类 '%s' 报告异常 status=%s" % (full_name or "未命名分类", node_status),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                },
                False,
            )
        for nb_flag in ("incomplete", "partial", "timed_out", "truncated", "items_truncated", "categories_truncated", "subcategories_truncated"):
            if nb_flag in node and node.get(nb_flag) is not None and not isinstance(node.get(nb_flag), bool):
                return (
                    {
                        "ok": False,
                        "error": "rdb_summary 分类 '%s' 的 %s 格式非法（预期布尔值，实际 %r）"
                        % (full_name or "未命名分类", nb_flag, node.get(nb_flag)),
                        "total_violations": 0,
                        "categories": [],
                        "items": [],
                        "clusters": [],
                    },
                    False,
                )
        if node.get("incomplete") is True or node.get("partial") is True or node.get("timed_out") is True:
            any_node_truncated = True
        node_trunc = bool(
            node.get("truncated") is True
            or node.get("items_truncated") is True
            or node.get("categories_truncated") is True
            or node.get("subcategories_truncated") is True
            or node.get("incomplete") is True
            or node.get("partial") is True
            or node.get("timed_out") is True
        )
        if node_trunc:
            any_node_truncated = True
        if full_name:
            cat_desc_map[full_name] = desc
            if not prefix:
                top_cat_names.append(full_name)

        # Inspect ALL present child-list keys (never break early on empty `sub_categories: []` when `children` has items!)
        sub_lists: list[list[Any]] = []
        has_explicit_sub_list = False
        for skey in ("sub_categories", "subcategories", "children"):
            if skey in node and node.get(skey) is not None:
                if not isinstance(node.get(skey), list):
                    return (
                        {
                            "ok": False,
                            "error": "rdb_summary 分类 '%s' 的 %s 格式非法（预期 list，实际 %s）"
                            % (full_name or "未命名分类", skey, type(node.get(skey)).__name__),
                            "total_violations": 0,
                            "categories": [],
                            "items": [],
                            "clusters": [],
                        },
                        False,
                    )
                has_explicit_sub_list = True
                sub_lists.append(node.get(skey))

        has_own_count = False
        if "count" not in node or node.get("count") is None:
            # Every category node MUST declare its own non-negative integer count (even if `children: []` is present,
            # because parent categories in KLayout can hold direct items of their own!).
            missing_cat_counts += 1
        else:
            cnt = _parse_strict_nonneg_int(node.get("count"))
            if cnt is None:
                return (
                    {
                        "ok": False,
                        "error": "rdb_summary 分类 '%s' 的 count 不是有效的非负整数（%r）" % (full_name, node.get("count")),
                        "total_violations": 0,
                        "categories": [],
                        "items": [],
                        "clusters": [],
                    },
                    False,
                )
            has_own_count = True
            valid_cat_counts += 1
            if cnt > 0:
                categories_out.append({"name": full_name, "description": desc, "count": cnt})

        branch_ok = has_explicit_sub_list and has_own_count and (not node_trunc)
        for sub_list in sub_lists:
            for sub in sub_list:
                err_res, sub_ok = _walk_cat(sub, full_name)
                if err_res is not None:
                    return err_res, False
                if not sub_ok:
                    branch_ok = False
        return None, branch_ok

    for c in cats_list:
        err_res, branch_ok = _walk_cat(c, "")
        if err_res is not None:
            return err_res
        branch_verified_flags.append(branch_ok)

    for raw_it in items_list:
        if not isinstance(raw_it, dict):
            return {
                "ok": False,
                "error": "rdb_summary 明细项格式非法（预期 dict，实际 %s）" % type(raw_it).__name__,
                "total_violations": 0,
                "categories": [],
                "items": [],
                "clusters": [],
            }
        for err_key in ("error", "errors", "items_error", "categories_error", "exception"):
            if raw_it.get(err_key):
                return {
                    "ok": False,
                    "error": "rdb_summary 明细项包含读取错误（%s）：%s" % (err_key, str(raw_it.get(err_key))),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                }
        if raw_it.get("ok") is False:
            return {
                "ok": False,
                "error": "rdb_summary 明细项明确返回 ok=false",
                "total_violations": 0,
                "categories": [],
                "items": [],
                "clusters": [],
            }

    if missing_cat_counts > 0 and (explicit_total is None or explicit_total == 0):
        return {
            "ok": False,
            "unverified_subcategories": True,
            "error": "rdb_summary 中有 %d 个分类节点缺少自身有效 count 字段，无法确认 0 违例" % missing_cat_counts,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    if explicit_total is None and rdb_num_items is None and valid_cat_counts == 0 and len(items_list) == 0:
        return {
            "ok": False,
            "error": "rdb_summary 缺少明确违例总数（total_items/total_violations/total）且无有效分类/明细，无法确认 0 违例",
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    cat_sum = sum(int(c["count"]) for c in categories_out)
    total = explicit_total if explicit_total is not None else 0
    if cat_sum > total:
        total = cat_sum
    if len(items_list) > total:
        total = len(items_list)
    if rdb_num_items is not None and rdb_num_items > total:
        total = rdb_num_items

    if total == 0 and missing_cat_counts > 0:
        return {
            "ok": False,
            "unverified_subcategories": True,
            "error": "rdb_summary 中有 %d 个分类节点缺少自身有效 count 字段，无法确认 0 违例" % missing_cat_counts,
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    # Explicit truncation flags in summary payload
    items_truncated = bool(rdb_summary.get("items_truncated") is True)
    summary_truncated = bool(
        rdb_summary.get("truncated") is True
        or rdb_summary.get("categories_truncated") is True
        or rdb_summary.get("subcategories_truncated") is True
        or any_node_truncated
    )
    if total == 0 and (items_truncated or summary_truncated):
        return {
            "ok": False,
            "incomplete": True,
            "unverified_subcategories": True,
            "count_complete": False,
            "count_is_lower_bound": False,
            "error": "rdb_summary 存在截断标记（truncated/items_truncated/categories_truncated）且违例数为 0，无法确认 0 违例。",
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    # 4. Guard against KLink 0.7.0 top-level-only summary dropping nested sub-category items:
    #    - Only accept strict Python boolean `True` for `subcategories_checked` / `recursive_categories` (reject "false"!).
    #    - Explicit `False` for `subcategories_checked` / `recursive_categories` marks subcategories unverified!
    #    - Require EVERY declared category branch to have explicit sub-category coverage (not just one of many!).
    #    - When total == 0 and categories are non-empty (or explicit False) without verification -> fail closed as `incomplete`!
    #    - When total > 0 without verification (or truncated totals) -> report `count_is_lower_bound=True`!
    explicit_subcats_false = (rdb_summary.get("subcategories_checked") is False) or (
        rdb_summary.get("recursive_categories") is False
    )
    strict_subcats_flag = (rdb_summary.get("subcategories_checked") is True) or (
        rdb_summary.get("recursive_categories") is True
    )
    all_branches_verified = bool(branch_verified_flags) and all(branch_verified_flags)
    if explicit_subcats_false:
        subcats_verified = False
    else:
        subcats_verified = bool(strict_subcats_flag or (rdb_num_items is not None) or all_branches_verified)
    if summary_truncated:
        subcats_verified = False
    if items_truncated and explicit_total is None and rdb_num_items is None and valid_cat_counts == 0:
        subcats_verified = False

    if total == 0 and ((len(cats_list) > 0 and not subcats_verified) or explicit_subcats_false):
        return {
            "ok": False,
            "incomplete": True,
            "unverified_subcategories": True,
            "count_complete": False,
            "count_is_lower_bound": False,
            "error": "仅收到 KLink 顶层摘要且存在 0 计数父分类或未核实子分类标记（%s），缺少完整 .lyrdb 或全部子分类递归/rdb.num_items() 交叉核对证据，无法排除子分类违规，拒绝判定为 0 违例。"
            % (", ".join(top_cat_names[:6]) or "未命名分类"),
            "total_violations": 0,
            "categories": [],
            "items": [],
            "clusters": [],
        }

    items_only_truncated_lb = bool(items_truncated and explicit_total is None and rdb_num_items is None and valid_cat_counts == 0)
    count_complete = bool(
        (subcats_verified or len(cats_list) == 0)
        and (not summary_truncated)
        and not items_only_truncated_lb
        and missing_cat_counts == 0
        and not explicit_subcats_false
    )
    count_is_lower_bound = bool(total > 0 and not count_complete)

    items: list[dict[str, Any]] = []
    for idx, raw in enumerate(items_list[:max_items]):
        cat_name = str(raw.get("category") or "")
        desc = cat_desc_map.get(cat_name, "")
        txt = str(raw.get("text") or raw.get("value") or "")
        sem = infer_rule_semantics(cat_name, desc, "")
        pv = parse_rdb_value(txt) or {}
        raw_mult = raw.get("multiplicity")
        if raw_mult is None:
            mult_val = 1
        else:
            parsed_mult = _parse_strict_nonneg_int(raw_mult)
            if parsed_mult is None or parsed_mult < 1:
                return {
                    "ok": False,
                    "error": "rdb_summary 明细项 #%d 的 multiplicity 非法（%r）" % (idx + 1, raw_mult),
                    "total_violations": 0,
                    "categories": [],
                    "items": [],
                    "clusters": [],
                }
            mult_val = parsed_mult
        rec: dict[str, Any] = {
            "id": "V%03d" % (idx + 1),
            "category": cat_name,
            "description": desc,
            "cell": str(raw.get("cell") or ""),
            "multiplicity": mult_val,
            "comment": "",
            "rule_kind": sem["rule_kind"],
            "required_um": sem["required_um"],
            "required_um2": sem["required_um2"],
            "layers": sem["layers"],
            "geometry": pv,
            "bbox_um": pv.get("bbox_um"),
            "center_um": pv.get("center_um"),
            "actual_dist_um": pv.get("actual_dist_um"),
            "normal_vec": pv.get("normal_vec"),
            "area_um2": pv.get("area_um2"),
            "raw_value": txt,
        }
        if rec["required_um"] is not None and rec["actual_dist_um"] is not None:
            rec["deficit_um"] = round(max(0.0, float(rec["required_um"]) - float(rec["actual_dist_um"])), 6)
        else:
            rec["deficit_um"] = None
        items.append(rec)

    clusters, total_clusters, clusters_truncated = cluster_violations_with_meta(items)
    located_items = sum(1 for it in items if isinstance(it.get("bbox_um"), list) and len(it["bbox_um"]) == 4)
    any_items_truncated = bool(items_truncated or len(items_list) > len(items) or (total > 0 and len(items_list) > 0 and len(items_list) < total))
    return {
        "ok": True,
        "description": "",
        "top_cell": "",
        "total_violations": total,
        "count_complete": count_complete,
        "count_is_lower_bound": count_is_lower_bound,
        "unverified_subcategories": not count_complete,
        "truncated": any_items_truncated,
        "categories": categories_out,
        "items": items,
        "clusters": clusters,
        "total_clusters": total_clusters,
        "clusters_truncated": clusters_truncated,
        "located_items": located_items,
    }


def _boxes_within(a: list[float], b: list[float], pad: float) -> bool:
    return (
        a[0] - pad <= b[2]
        and b[0] - pad <= a[2]
        and a[1] - pad <= b[3]
        and b[1] - pad <= a[3]
    )


def _merge_box(a: list[float], b: list[float]) -> list[float]:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def cluster_violations_with_meta(
    items: list[dict[str, Any]],
    *,
    cluster_radius_um: float = 5.0,
    context_pad_um: float = 8.0,
    max_clusters: int = 24,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Group nearby DRC items in the same cell into bounded repair clusters (EvoDRC-style).

    Returns `(capped_clusters, true_total_cluster_count, clusters_truncated)` so callers
    never under-report cluster counts when more than `max_clusters` (24) separated clusters exist.
    """
    geo_items = [it for it in items if isinstance(it.get("bbox_um"), list) and len(it["bbox_um"]) == 4]
    if not geo_items:
        return [], 0, False

    raw_clusters: list[dict[str, Any]] = []
    for it in geo_items:
        bb = [float(v) for v in it["bbox_um"]]
        cell = str(it.get("cell") or "")
        matched_indices = [
            i
            for i, cl in enumerate(raw_clusters)
            if cl["cell"] == cell and _boxes_within(cl["bbox_um"], bb, cluster_radius_um)
        ]
        if not matched_indices:
            raw_clusters.append({"cell": cell, "bbox_um": list(bb), "items": [it]})
        else:
            primary = raw_clusters[matched_indices[0]]
            primary["bbox_um"] = _merge_box(primary["bbox_um"], bb)
            primary["items"].append(it)
            for idx in reversed(matched_indices[1:]):
                other = raw_clusters.pop(idx)
                primary["bbox_um"] = _merge_box(primary["bbox_um"], other["bbox_um"])
                primary["items"].extend(other["items"])

    raw_clusters.sort(key=lambda c: (-len(c["items"]), c["cell"], c["bbox_um"][0], c["bbox_um"][1]))
    true_total = len(raw_clusters)
    cap = max(1, int(max_clusters))
    out: list[dict[str, Any]] = []
    for cidx, cl in enumerate(raw_clusters[:cap], start=1):
        c_items = cl["items"]
        bb = [round(v, 4) for v in cl["bbox_um"]]
        win = [
            round(bb[0] - context_pad_um, 4),
            round(bb[1] - context_pad_um, 4),
            round(bb[2] + context_pad_um, 4),
            round(bb[3] + context_pad_um, 4),
        ]
        cats = list(dict.fromkeys(str(x.get("category") or "") for x in c_items if x.get("category")))
        kinds = [str(x.get("rule_kind") or "unknown") for x in c_items]
        primary_kind = next((k for k in kinds if k != "unknown"), "unknown")
        layers = list(dict.fromkeys(ly for x in c_items for ly in (x.get("layers") or [])))
        deficits = [float(x["deficit_um"]) for x in c_items if x.get("deficit_um") is not None]
        actuals = [float(x["actual_dist_um"]) for x in c_items if x.get("actual_dist_um") is not None]
        reqs = [float(x["required_um"]) for x in c_items if x.get("required_um") is not None]
        first_normal = next((x["normal_vec"] for x in c_items if x.get("normal_vec")), None)
        out.append(
            {
                "cluster_id": "C%02d" % cidx,
                "cell": cl["cell"],
                "count": len(c_items),
                "categories": cats[:6],
                "primary_kind": primary_kind,
                "layers": layers[:6],
                "bbox_um": bb,
                "context_window_um": win,
                "worst_actual_um": round(min(actuals), 4) if actuals else None,
                "required_um": round(max(reqs), 4) if reqs else None,
                "max_deficit_um": round(max(deficits), 4) if deficits else None,
                "normal_vec": first_normal,
                "sample_items": c_items[:5],
            }
        )
    return out, true_total, true_total > len(out)


def cluster_violations(
    items: list[dict[str, Any]],
    *,
    cluster_radius_um: float = 5.0,
    context_pad_um: float = 8.0,
    max_clusters: int = 24,
) -> list[dict[str, Any]]:
    """Group nearby DRC items in the same cell into bounded repair clusters (EvoDRC-style)."""
    out, _total, _trunc = cluster_violations_with_meta(
        items,
        cluster_radius_um=cluster_radius_um,
        context_pad_um=context_pad_um,
        max_clusters=max_clusters,
    )
    return out
