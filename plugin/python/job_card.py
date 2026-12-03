"""JobCard schema, validation, capsule map, and geometry fill.

No ACP, no model, no klink I/O. Coupon aux is a plugin drawing
convention, not a foundry PDK.
"""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

INTENTS = ("inspect", "place", "draw", "replicate", "undo", "chat")
ORIGIN_POLICIES = ("query_live", "user_given", "west_gap")
PITCH_SOURCES = ("instance_query", "user_spec", "unknown")
CORNER_NAMES = ("NE", "NW", "SE", "SW")
LAYER_RE = re.compile(r"^[0-9]+/[0-9]+$")

DEFAULT_CHECKS = [
    "origin_matches",
    "pitch_matches",
    "bbox_in_slot",
    "no_save",
    "cell_count",
    "layer_count",
    "child_name",
    "not_west_south_collision",
    "aux_box_count",
    "aux_layer",
    "aux_boxes_match",
    "identity_trans",
]

DEFAULT_FORBIDDEN = [
    "save_gds",
    "cell.create",
    "shape.insert_text",
    "shape.insert_many",
    "exec.python",
    "flatten",
    "invent_pitch",
    "invent_layer_purpose",
    "invent_aux_coords",
    "draw_existing_cell_as_boxes",
    "web_search",
]

DEFAULT_LAYERS = ["2/0"]
DEFAULT_NA = 1
DEFAULT_NB = 4
# Street south of the frame; plugin coupon convention, not a PDK rule.
RULER_SOUTH_GAP_UM = 10.0


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_float_pair(value: Any) -> Optional[list]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    try:
        return [float(value[0]), float(value[1])]
    except (TypeError, ValueError):
        return None


def _as_bbox(value: Any) -> Optional[list]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        return None
    try:
        return [float(value[0]), float(value[1]), float(value[2]), float(value[3])]
    except (TypeError, ValueError):
        return None


def dbu_to_um(vals: Any, dbu: float = 0.001) -> Optional[list]:
    pair = _as_float_pair(vals)
    if pair is None:
        return None
    scale = float(dbu or 0.001)
    return [pair[0] * scale, pair[1] * scale]


def _vec_um(obj: Any, um_key: str, dbu_key: str, dbu: float) -> Optional[list]:
    um = _as_float_pair(_get(obj, um_key))
    if um is not None:
        return um
    return dbu_to_um(_get(obj, dbu_key), dbu)


def _union_defaults(provided: Optional[list], defaults: list) -> list:
    if not provided:
        return list(defaults)
    out = []
    seen = set()
    for item in list(provided) + list(defaults):
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


@dataclass
class ArraySpec:
    na: int = DEFAULT_NA
    nb: int = DEFAULT_NB
    a_um: Optional[list] = None
    b_um: Optional[list] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FidsSpec:
    size_um: float = 20.0
    gap_um: float = 8.0
    omit: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RulerSpec:
    height_um: float = 8.0
    pitches: int = 3
    side: str = "south"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AuxGeom:
    layer: list = field(default_factory=lambda: [2, 0])
    margin_um: float = 30.0
    stroke_um: float = 8.0
    corner_policy: str = "no_overlap"
    fids: Optional[FidsSpec] = None
    ruler: Optional[RulerSpec] = None
    boxes_um: Optional[list] = None

    def to_dict(self) -> dict:
        return asdict(self)


# Plugin coupon drawing convention — not a customer PDK.
COUPON_AUX_DEFAULT = AuxGeom(
    layer=[2, 0],
    margin_um=30.0,
    stroke_um=8.0,
    corner_policy="no_overlap",
    fids=FidsSpec(size_um=20.0, gap_um=8.0, omit=["NE"]),
    ruler=RulerSpec(height_um=8.0, pitches=3, side="south"),
    boxes_um=None,
)


@dataclass
class JobCard:
    id: str = ""
    intent: str = ""
    purpose: str = ""
    parent: str = ""
    child: Optional[str] = None
    origin_um: Optional[list] = None
    origin_policy: str = "query_live"
    pitch_um: Optional[list] = None
    pitch_source: str = "unknown"
    array: Optional[ArraySpec] = None
    layers: list = field(default_factory=lambda: list(DEFAULT_LAYERS))
    need_vision: bool = False
    min_gap_um: Optional[float] = None
    aux_geom: Optional[AuxGeom] = None
    checks: list = field(default_factory=lambda: list(DEFAULT_CHECKS))
    forbidden: list = field(default_factory=lambda: list(DEFAULT_FORBIDDEN))
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "JobCard":
        raw = dict(data or {})
        array = _parse_array(raw.get("array"))
        aux = _parse_aux(raw.get("aux_geom"))
        origin = _as_float_pair(raw.get("origin_um"))
        pitch = _as_float_pair(raw.get("pitch_um"))
        layers = raw.get("layers")
        if not layers:
            layers = list(DEFAULT_LAYERS)
        min_gap = raw.get("min_gap_um")
        card = cls(
            id=str(raw.get("id") or _new_id()),
            intent=str(raw.get("intent") or ""),
            purpose=str(raw.get("purpose") or ""),
            parent=str(raw.get("parent") or ""),
            child=raw.get("child"),
            origin_um=origin,
            origin_policy=str(raw.get("origin_policy") or "query_live"),
            pitch_um=pitch,
            pitch_source=str(raw.get("pitch_source") or "unknown"),
            array=array,
            layers=[str(x) for x in layers],
            need_vision=bool(raw.get("need_vision") or False),
            min_gap_um=None if min_gap is None else float(min_gap),
            aux_geom=aux,
            checks=_union_defaults(raw.get("checks"), DEFAULT_CHECKS),
            forbidden=_union_defaults(raw.get("forbidden"), DEFAULT_FORBIDDEN),
            notes=str(raw.get("notes") or ""),
        )
        if card.child is not None:
            card.child = str(card.child) or None
        return card


def _parse_array(raw: Any) -> Optional[ArraySpec]:
    if raw is None:
        return None
    if isinstance(raw, ArraySpec):
        return raw
    if not isinstance(raw, dict):
        return None
    na = raw.get("na")
    nb = raw.get("nb")
    return ArraySpec(
        na=DEFAULT_NA if na is None else int(na),
        nb=DEFAULT_NB if nb is None else int(nb),
        a_um=_as_float_pair(raw.get("a_um")),
        b_um=_as_float_pair(raw.get("b_um")),
    )


def _parse_fids(raw: Any) -> Optional[FidsSpec]:
    if raw is None:
        return None
    if isinstance(raw, FidsSpec):
        return raw
    if not isinstance(raw, dict):
        return None
    omit = raw.get("omit") or []
    return FidsSpec(
        size_um=float(raw["size_um"]) if raw.get("size_um") is not None else 20.0,
        gap_um=float(raw["gap_um"]) if raw.get("gap_um") is not None else 8.0,
        omit=[str(x) for x in omit],
    )


def _parse_ruler(raw: Any) -> Optional[RulerSpec]:
    if raw is None:
        return None
    if isinstance(raw, RulerSpec):
        return raw
    if not isinstance(raw, dict):
        return None
    pitches = raw.get("pitches")
    return RulerSpec(
        height_um=float(raw["height_um"]) if raw.get("height_um") is not None else 8.0,
        pitches=3 if pitches is None else int(pitches),
        side=str(raw.get("side") or "south"),
    )


def _parse_aux(raw: Any) -> Optional[AuxGeom]:
    if raw is None:
        return None
    if isinstance(raw, AuxGeom):
        return copy.deepcopy(raw)
    if not isinstance(raw, dict):
        return None
    layer = raw.get("layer") or [2, 0]
    boxes = raw.get("boxes_um")
    parsed_boxes = None
    if isinstance(boxes, list):
        parsed_boxes = [_as_bbox(b) for b in boxes]
        parsed_boxes = [b for b in parsed_boxes if b is not None]
    return AuxGeom(
        layer=[int(layer[0]), int(layer[1])] if len(layer) >= 2 else [2, 0],
        margin_um=float(raw["margin_um"]) if raw.get("margin_um") is not None else 30.0,
        stroke_um=float(raw["stroke_um"]) if raw.get("stroke_um") is not None else 8.0,
        corner_policy=str(raw.get("corner_policy") or "no_overlap"),
        fids=_parse_fids(raw.get("fids")),
        ruler=_parse_ruler(raw.get("ruler")),
        boxes_um=parsed_boxes,
    )


def coupon_aux() -> AuxGeom:
    return copy.deepcopy(COUPON_AUX_DEFAULT)


# Capsule → partial card. UI wiring is a later PR; this table is the contract.
CAPSULE_MAP: dict = {
    "查询版图": {
        "intent": "inspect",
        "purpose": "查询当前版图",
    },
    "看全图": {
        "intent": "inspect",
        "purpose": "看全图",
        "allow_zoom_fit": True,
    },
    "画个方块": {
        "intent": "draw",
        "purpose": "在当前视口中心画一个 10 微米的方块到 2/0",
        "aux_geom": None,
    },
    "读工程": {
        "intent": "inspect",
        "purpose": "读一下当前工程源码",
        "allow_read_project": True,
        "skip_v2_draw": True,
    },
    "按已有单元放置": {
        "intent": "place",
        "purpose": "按已有单元放置",
        "aux_geom": None,
        "origin_policy": "query_live",
        "pitch_source": "instance_query",
    },
    "按现有阵列再放一排": {
        "intent": "place",
        "purpose": "按现有阵列再放一排",
        "origin_policy": "west_gap",
        "pitch_source": "instance_query",
        "aux_geom": COUPON_AUX_DEFAULT,
        "min_gap_um": 100,
        "array": {"na": DEFAULT_NA, "nb": DEFAULT_NB},
    },
    "复刻选中": {
        "intent": "replicate",
        "purpose": "复刻选中",
        "inspect_selection": True,
    },
    "验收刚才": {
        "intent": None,
        "purpose": "验收刚才",
        "direct_layout_check": True,
    },
}

_CARD_KEYS = {
    "id",
    "intent",
    "purpose",
    "parent",
    "child",
    "origin_um",
    "origin_policy",
    "pitch_um",
    "pitch_source",
    "array",
    "layers",
    "need_vision",
    "min_gap_um",
    "aux_geom",
    "checks",
    "forbidden",
    "notes",
}


def card_from_capsule(name: str) -> JobCard:
    spec = CAPSULE_MAP.get(name)
    if spec is None:
        raise KeyError("unknown capsule: %s" % name)
    payload = {k: v for k, v in spec.items() if k in _CARD_KEYS}
    if payload.get("aux_geom") is COUPON_AUX_DEFAULT:
        payload = dict(payload)
        payload["aux_geom"] = coupon_aux()
    card = JobCard.from_dict(payload)
    if not card.checks:
        card.checks = list(DEFAULT_CHECKS)
    return card


def validate_submit(payload: Any) -> list:
    """Submit-time check: only intent + purpose. Do not require parent/origin."""
    errors = []
    if not isinstance(payload, dict):
        return ["payload must be an object"]
    intent = payload.get("intent")
    purpose = payload.get("purpose")
    if intent is None or str(intent).strip() == "":
        errors.append("intent is required")
    elif str(intent) not in INTENTS:
        errors.append("intent must be one of %s" % ",".join(INTENTS))
    if purpose is None or str(purpose).strip() == "":
        errors.append("purpose is required")
    elif len(str(purpose)) > 200:
        errors.append("purpose exceeds 200 characters")
    return errors


def validate_ready(card: Any) -> list:
    """Place-time check: full required fields after prefetch/fill."""
    if isinstance(card, dict):
        card = JobCard.from_dict(card)
    errors = []
    if not isinstance(card, JobCard):
        return ["card must be a JobCard"]
    if not (card.id or "").strip():
        errors.append("id is required")
    if not (card.intent or "").strip():
        errors.append("intent is required")
    elif card.intent not in INTENTS:
        errors.append("intent must be one of %s" % ",".join(INTENTS))
    if not (card.purpose or "").strip():
        errors.append("purpose is required")
    elif len(card.purpose) > 200:
        errors.append("purpose exceeds 200 characters")
    if not (card.parent or "").strip():
        errors.append("parent is required")
    if not (card.origin_policy or "").strip():
        errors.append("origin_policy is required")
    elif card.origin_policy not in ORIGIN_POLICIES:
        errors.append("origin_policy must be one of %s" % ",".join(ORIGIN_POLICIES))
    if not (card.pitch_source or "").strip():
        errors.append("pitch_source is required")
    elif card.pitch_source not in PITCH_SOURCES:
        errors.append("pitch_source must be one of %s" % ",".join(PITCH_SOURCES))
    if not card.layers:
        errors.append("layers is required")
    else:
        for layer in card.layers:
            if not LAYER_RE.match(str(layer)):
                errors.append("layers items must match layer/datatype")
                break
    if not card.checks:
        errors.append("checks is required")
    if card.forbidden is None:
        errors.append("forbidden is required")
    if card.notes and len(card.notes) > 500:
        errors.append("notes exceeds 500 characters")
    if card.origin_policy == "west_gap":
        if _as_float_pair(card.origin_um) is None:
            errors.append("origin_um is required when origin_policy=west_gap")
        if _as_float_pair(card.pitch_um) is None:
            errors.append("pitch_um is required when origin_policy=west_gap")
    return errors


def _instance_list(instances: Any) -> list:
    if instances is None:
        return []
    if isinstance(instances, dict):
        items = instances.get("instances")
        if isinstance(items, list):
            return items
        return []
    if isinstance(instances, list):
        return instances
    return []


def _inst_child(inst: Any) -> str:
    return str(_get(inst, "child") or _get(inst, "cell") or _get(inst, "name") or "")


def _inst_array(inst: Any) -> Any:
    return _get(inst, "array")


def _inst_origin_um(inst: Any, dbu: float) -> Optional[list]:
    origin = _as_float_pair(_get(inst, "origin_um"))
    if origin is not None:
        return origin
    pos = _as_float_pair(_get(inst, "position_um"))
    if pos is not None:
        return pos
    trans = _get(inst, "trans") or {}
    disp = _as_float_pair(_get(trans, "disp_um"))
    if disp is not None:
        return disp
    dx = _get(trans, "dx_dbu")
    dy = _get(trans, "dy_dbu")
    if dx is not None and dy is not None:
        scale = float(dbu or 0.001)
        return [float(dx) * scale, float(dy) * scale]
    return None


def _inst_bbox_um(inst: Any, dbu: float) -> Optional[list]:
    box = _as_bbox(_get(inst, "bbox_um"))
    if box is not None:
        return box
    box_dbu = _get(inst, "bbox_dbu")
    if isinstance(box_dbu, (list, tuple)) and len(box_dbu) >= 4:
        scale = float(dbu or 0.001)
        try:
            return [float(v) * scale for v in box_dbu[:4]]
        except (TypeError, ValueError):
            return None
    return None


def pick_pitch_instance(instances: Any, child: Optional[str]) -> Any:
    """First same-child instance that has an array with nb>1, query order."""
    if not child:
        return None
    for inst in _instance_list(instances):
        if _inst_child(inst) != child:
            continue
        arr = _inst_array(inst)
        if not arr:
            continue
        nb = _get(arr, "nb")
        try:
            if nb is not None and int(nb) > 1:
                return inst
        except (TypeError, ValueError):
            continue
    return None


def child_local_bbox_um(inst: Any, dbu: float = 0.001) -> Optional[list]:
    """Child cell bbox in the instance's local frame, not the live array union."""
    origin = _inst_origin_um(inst, dbu)
    bbox = _inst_bbox_um(inst, dbu)
    if origin is None or bbox is None:
        return None
    arr = _inst_array(inst) or {}
    try:
        live_na = int(_get(arr, "na") or 1)
        live_nb = int(_get(arr, "nb") or 1)
    except (TypeError, ValueError):
        live_na, live_nb = 1, 1
    b_um = _vec_um(arr, "b_um", "b_dbu", dbu) or [0.0, 0.0]
    a_um = _vec_um(arr, "a_um", "a_dbu", dbu) or [0.0, 0.0]
    pitch_x = float(b_um[0])
    pitch_y = float(a_um[1]) if live_na > 1 else 0.0
    ox, oy = origin
    left = bbox[0] - ox
    bottom = bbox[1] - oy
    right = bbox[2] - ox - (live_nb - 1) * pitch_x
    top = bbox[3] - oy - (live_na - 1) * pitch_y
    return [left, bottom, right, top]


def _existing_left_um(snap: Any, instances: list, dbu: float) -> Optional[float]:
    left = _get(snap, "existing_left_um")
    if left is not None:
        return float(left)
    info_box = _as_bbox(_get(snap, "bbox_um"))
    if info_box is not None:
        return float(info_box[0])
    boxes = [_inst_bbox_um(inst, dbu) for inst in instances]
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    return min(b[0] for b in boxes)


def _array_nb(card: JobCard) -> int:
    arr = card.array
    if arr is None:
        return DEFAULT_NB
    try:
        nb = int(_get(arr, "nb"))
    except (TypeError, ValueError):
        return DEFAULT_NB
    return nb if nb >= 1 else DEFAULT_NB


def _array_na(card: JobCard) -> int:
    arr = card.array
    if arr is None:
        return DEFAULT_NA
    try:
        na = int(_get(arr, "na"))
    except (TypeError, ValueError):
        return DEFAULT_NA
    return na if na >= 1 else DEFAULT_NA


def resolve_origin_west_gap(snap: Any, card: JobCard) -> list:
    """Place a new array west of existing geometry. Fiducial overhang is not slot width."""
    dbu = float(_get(snap, "dbu") or 0.001)
    instances = _instance_list(_get(snap, "instances") if not isinstance(snap, list) else snap)
    if not instances and isinstance(snap, dict):
        instances = _instance_list(snap)
    inst = pick_pitch_instance(instances, card.child)
    if inst is None:
        raise ValueError("west_gap needs a live same-child array with nb>1")
    origin = _inst_origin_um(inst, dbu)
    if origin is None:
        raise ValueError("pitch instance is missing origin_um")
    local = child_local_bbox_um(inst, dbu)
    if local is None:
        raise ValueError("pitch instance is missing bbox_um")
    local_right = local[2]
    nb = _array_nb(card)
    pitch = _as_float_pair(card.pitch_um)
    if pitch is None:
        arr = _inst_array(inst)
        pitch = _vec_um(arr, "b_um", "b_dbu", dbu)
    if pitch is None:
        raise ValueError("west_gap needs pitch_um")
    pitch_x = float(pitch[0])
    aux = card.aux_geom
    margin = float(_get(aux, "margin_um") or 0) if aux is not None else 0.0
    min_gap = 0.0 if card.min_gap_um is None else float(card.min_gap_um)
    existing_left = _existing_left_um(snap, instances, dbu)
    if existing_left is None:
        raise ValueError("west_gap needs existing_left_um")
    # Slot width is DUT + margin + min_gap; fiducials sit outside and do not count.
    x = existing_left - min_gap - margin - local_right - (nb - 1) * pitch_x
    y = float(origin[1])
    return [x, y]


def _array_vectors(array: Any) -> tuple:
    na = int(_get(array, "na") or DEFAULT_NA)
    nb = int(_get(array, "nb") or DEFAULT_NB)
    a_um = _as_float_pair(_get(array, "a_um")) or [0.0, 0.0]
    b_um = _as_float_pair(_get(array, "b_um")) or [0.0, 0.0]
    return na, nb, a_um, b_um


def _dut_bbox(local_bbox_um: list, origin_um: list, array: Any) -> list:
    l, b, r, t = [float(v) for v in local_bbox_um[:4]]
    ox, oy = float(origin_um[0]), float(origin_um[1])
    na, nb, a_um, b_um = _array_vectors(array)
    left = ox + l
    bottom = oy + b
    right = ox + l
    top = oy + b
    for j in range(max(na, 1)):
        for i in range(max(nb, 1)):
            x0 = ox + j * a_um[0] + i * b_um[0]
            y0 = oy + j * a_um[1] + i * b_um[1]
            left = min(left, x0 + l)
            bottom = min(bottom, y0 + b)
            right = max(right, x0 + r)
            top = max(top, y0 + t)
    return [left, bottom, right, top]


def expand_aux_geom(
    aux_geom: Any,
    local_bbox_um: list,
    origin_um: list,
    array: Any,
) -> list:
    """Return boxes_um: 4 frame + fids (omit listed corners) + south ruler."""
    aux = _parse_aux(aux_geom) if not isinstance(aux_geom, AuxGeom) else aux_geom
    if aux is None:
        return []
    dut = _dut_bbox(local_bbox_um, origin_um, array)
    L, B, R, T = dut
    m = float(aux.margin_um)
    s = float(aux.stroke_um)
    ol, ob, oright, ot = L - m, B - m, R + m, T + m
    # Verticals stop at the inner edge of the horizontals so corners do not overlap.
    frame_bottom = [ol, ob, oright, ob + s]
    frame_top = [ol, ot - s, oright, ot]
    frame_left = [ol, ob + s, ol + s, ot - s]
    frame_right = [oright - s, ob + s, oright, ot - s]
    boxes = [frame_bottom, frame_top, frame_left, frame_right]
    fids = aux.fids
    if fids is not None:
        g = float(fids.gap_um)
        z = float(fids.size_um)
        omit = set(str(x) for x in (fids.omit or []))
        fid_sw = [ol - g - z, ob - g - z, ol - g, ob - g]
        fid_se = [oright + g, ob - g - z, oright + g + z, ob - g]
        fid_nw = [ol - g - z, ot + g, ol - g, ot + g + z]
        fid_ne = [oright + g, ot + g, oright + g + z, ot + g + z]
        for name, box in (("SW", fid_sw), ("SE", fid_se), ("NW", fid_nw), ("NE", fid_ne)):
            if name not in omit:
                boxes.append(box)
    ruler = aux.ruler
    if ruler is not None:
        na, nb, a_um, b_um = _array_vectors(array)
        pitches = int(ruler.pitches) if ruler.pitches else max(nb - 1, 0)
        ruler_len = pitches * float(b_um[0])
        height = float(ruler.height_um)
        ruler_y0 = ob - RULER_SOUTH_GAP_UM - height
        ox = float(origin_um[0])
        boxes.append([ox, ruler_y0, ox + ruler_len, ruler_y0 + height])
    return boxes


def _ensure_array_for_fill(card: JobCard) -> ArraySpec:
    if card.array is None:
        card.array = ArraySpec(na=DEFAULT_NA, nb=DEFAULT_NB)
        return card.array
    if card.array.na is None or int(card.array.na) < 1:
        card.array.na = DEFAULT_NA
    if card.array.nb is None or int(card.array.nb) < 1:
        card.array.nb = DEFAULT_NB
    return card.array


def fill_from_klink_raw(card: JobCard, info: Any, instances: Any, cells: Any = None) -> JobCard:
    """Fill parent/pitch/vectors from live klink raw. Never overwrite card na/nb."""
    info = info or {}
    dbu = float(_get(info, "dbu") or 0.001)
    parent = _get(info, "cell")
    if parent:
        card.parent = str(parent)
    inst_list = _instance_list(instances)
    inst = pick_pitch_instance(inst_list, card.child)
    if inst is not None:
        arr = _inst_array(inst)
        b_um = _vec_um(arr, "b_um", "b_dbu", dbu)
        a_um = _vec_um(arr, "a_um", "a_dbu", dbu)
        if b_um is not None:
            card.pitch_um = [float(b_um[0]), float(b_um[1])]
            if card.pitch_source == "unknown":
                card.pitch_source = "instance_query"
        # Keep capsule/submit na/nb; only vectors come from live.
        spec = _ensure_array_for_fill(card)
        if a_um is not None:
            spec.a_um = [float(a_um[0]), float(a_um[1])]
        if b_um is not None:
            spec.b_um = [float(b_um[0]), float(b_um[1])]
    if card.origin_policy == "west_gap":
        snap = {
            "dbu": dbu,
            "instances": inst_list,
            "existing_left_um": _get(info, "existing_left_um"),
            "bbox_um": _get(info, "bbox_um"),
        }
        if snap["existing_left_um"] is None:
            snap["existing_left_um"] = _existing_left_um(info, inst_list, dbu)
        card.origin_um = resolve_origin_west_gap(snap, card)
    if card.aux_geom is not None and card.origin_um is not None:
        local = None
        if inst is not None:
            local = child_local_bbox_um(inst, dbu)
        if local is None and inst is not None:
            local = _inst_bbox_um(inst, dbu)
        if local is not None:
            array = card.array or ArraySpec()
            card.aux_geom.boxes_um = expand_aux_geom(
                card.aux_geom, local, card.origin_um, array
            )
    return card
