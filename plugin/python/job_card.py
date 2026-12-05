"""JobCard schema, validation, capsule map, and geometry fill.

Coupon aux is a plugin drawing convention, not a foundry PDK.
"""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

INTENTS = ("inspect", "place", "draw", "replicate", "undo", "chat")
ORIGIN_POLICIES = ("query_live", "user_given", "west_gap", "north_gap", "south_gap", "east_gap")
GAP_POLICIES = frozenset(("west_gap", "north_gap", "south_gap", "east_gap"))
PITCH_SOURCES = ("instance_query", "user_spec", "unknown")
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

# Draw without coupon aux: skip origin/pitch/aux noise; require a box write.
DRAW_CHECKS = [
    "no_save",
    "cell_count",
    "layer_count",
    "box_written",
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
    if not isinstance(obj, dict):
        return None
    um = _as_float_pair(obj.get(um_key))
    if um is not None:
        return um
    return dbu_to_um(obj.get(dbu_key), dbu)


def _union_defaults(provided: Optional[list], defaults: list) -> list:
    return list(dict.fromkeys(list(provided or []) + list(defaults)))


def _default_checks_for(intent: str, aux_geom: Optional["AuxGeom"]) -> list:
    if str(intent or "") == "draw" and aux_geom is None:
        return list(DRAW_CHECKS)
    return list(DEFAULT_CHECKS)


@dataclass
class ArraySpec:
    na: int = DEFAULT_NA
    nb: int = DEFAULT_NB
    a_um: Optional[list] = None
    b_um: Optional[list] = None


@dataclass
class FidsSpec:
    size_um: float = 20.0
    gap_um: float = 8.0
    omit: list = field(default_factory=list)


@dataclass
class RulerSpec:
    height_um: float = 8.0
    pitches: int = 3
    side: str = "south"


@dataclass
class AuxGeom:
    layer: list = field(default_factory=lambda: [2, 0])
    margin_um: float = 30.0
    stroke_um: float = 8.0
    corner_policy: str = "no_overlap"
    fids: Optional[FidsSpec] = None
    ruler: Optional[RulerSpec] = None
    boxes_um: Optional[list] = None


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
        layers = raw.get("layers") or list(DEFAULT_LAYERS)
        min_gap = raw.get("min_gap_um")
        intent = str(raw.get("intent") or "")
        aux_geom = _parse_aux(raw.get("aux_geom"))
        card = cls(
            id=str(raw.get("id") or _new_id()),
            intent=intent,
            purpose=str(raw.get("purpose") or ""),
            parent=str(raw.get("parent") or ""),
            child=raw.get("child"),
            origin_um=_as_float_pair(raw.get("origin_um")),
            origin_policy=str(raw.get("origin_policy") or "query_live"),
            pitch_um=_as_float_pair(raw.get("pitch_um")),
            pitch_source=str(raw.get("pitch_source") or "unknown"),
            array=_parse_array(raw.get("array")),
            layers=[str(x) for x in layers],
            need_vision=bool(raw.get("need_vision") or False),
            min_gap_um=None if min_gap is None else float(min_gap),
            aux_geom=aux_geom,
            checks=_union_defaults(raw.get("checks"), _default_checks_for(intent, aux_geom)),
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
        parsed_boxes = [b for b in (_as_bbox(item) for item in boxes) if b is not None]
    return AuxGeom(
        layer=[int(layer[0]), int(layer[1])] if len(layer) >= 2 else [2, 0],
        margin_um=float(raw["margin_um"]) if raw.get("margin_um") is not None else 30.0,
        stroke_um=float(raw["stroke_um"]) if raw.get("stroke_um") is not None else 8.0,
        corner_policy=str(raw.get("corner_policy") or "no_overlap"),
        fids=_parse_fids(raw.get("fids")),
        ruler=_parse_ruler(raw.get("ruler")),
        boxes_um=parsed_boxes,
    )


# Capsule name → partial JobCard; extra keys are ignored.
CAPSULE_MAP: dict = {
    "查询版图": {
        "intent": "inspect",
        "purpose": "查询当前版图",
    },
    "看全图": {
        "intent": "inspect",
        "purpose": "看全图",
    },
    "画个方块": {
        "intent": "draw",
        "purpose": "在当前视口中心画一个 10 微米的方块到 2/0",
        "aux_geom": None,
    },
    "读工程": {
        "intent": "inspect",
        "purpose": "读一下当前工程源码",
    },
    "当前选中": {
        "intent": "inspect",
        "purpose": "当前选中",
    },
    "高亮视口": {
        "intent": "inspect",
        "purpose": "高亮当前视口",
    },
    "缩放到选中": {
        "intent": "inspect",
        "purpose": "缩放到选中",
    },
    "撤销": {
        "intent": "undo",
        "purpose": "撤销",
    },
    "按已有单元放置": {
        "intent": "place",
        "purpose": "按已有单元放置",
        "aux_geom": None,
        "origin_policy": "west_gap",
        "pitch_source": "instance_query",
        "min_gap_um": 100,
        "array": {"na": DEFAULT_NA, "nb": DEFAULT_NB},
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
    "按现有阵列再往北放一排": {
        "intent": "place",
        "purpose": "按现有阵列再往北放一排",
        "origin_policy": "north_gap",
        "pitch_source": "instance_query",
        "aux_geom": COUPON_AUX_DEFAULT,
        "min_gap_um": 100,
        "array": {"na": DEFAULT_NA, "nb": DEFAULT_NB},
    },
    "按现有阵列再往南放一排": {
        "intent": "place",
        "purpose": "按现有阵列再往南放一排",
        "origin_policy": "south_gap",
        "pitch_source": "instance_query",
        "aux_geom": COUPON_AUX_DEFAULT,
        "min_gap_um": 100,
        "array": {"na": DEFAULT_NA, "nb": DEFAULT_NB},
    },
    "按现有阵列再往东放一排": {
        "intent": "place",
        "purpose": "按现有阵列再往东放一排",
        "origin_policy": "east_gap",
        "pitch_source": "instance_query",
        "aux_geom": COUPON_AUX_DEFAULT,
        "min_gap_um": 100,
        "array": {"na": DEFAULT_NA, "nb": DEFAULT_NB},
    },
    "复刻选中": {
        "intent": "replicate",
        "purpose": "复刻选中",
        "aux_geom": None,
        "origin_policy": "west_gap",
        "pitch_source": "instance_query",
        "min_gap_um": 100,
    },
}

INSPECT_CAPSULE_TOOLS = {
    "查询版图": "layout_info",
    "看全图": "zoom_fit",
    "读工程": "read_project",
    "当前选中": "selection_get",
    "高亮视口": "highlight_box",
    "缩放到选中": "zoom_selection",
}

# Capsules that still need the model to name a child or selection.
CAPSULE_NEED_MODEL = frozenset()

ACCEPT_LAST_CHIP = "验收刚才"
SAVE_CHIP = "保存版图"
SEE_CHIP = "当前画布里是什么"
# Button text; click still sends the CAPSULE_MAP key (exact match).
CHIP_LABELS = {
    "按已有单元放置": "放置单元",
    "按现有阵列再放一排": "西侧再放一排",
    "按现有阵列再往北放一排": "北侧再放一排",
    "按现有阵列再往南放一排": "南侧再放一排",
    "按现有阵列再往东放一排": "东侧再放一排",
}
# Exact-string aliases only. Tailed sentences still go through the model.
# 往上/往下 stay unmatched: screen up/down is not layout north/south.
CAPSULE_ALIASES = {
    "查询当前版图": "查询版图",
    "查询一下版图": "查询版图",
    "查询一下当前版图": "查询版图",
    "查一下版图": "查询版图",
    "查一下当前版图": "查询版图",
    "有哪些层": "查询版图",
    "有什么层": "查询版图",
    "当前有哪些层": "查询版图",
    "图层有哪些": "查询版图",
    "有几层": "查询版图",
    "适应全图": "看全图",
    "适应窗口": "看全图",
    "读一下当前工程源码": "读工程",
    "读一下工程源码": "读工程",
    "读取当前工程文本": "读工程",
    "读一下工程": "读工程",
    "读一下当前工程": "读工程",
    "读一下源码": "读工程",
    "按现有阵列再往西放一排": "按现有阵列再放一排",
    "按现有阵列再往左放一排": "按现有阵列再放一排",
    "按现有阵列再往右放一排": "按现有阵列再往东放一排",
    "左侧再放一排": "按现有阵列再放一排",
    "再往西放一排": "按现有阵列再放一排",
    "往西放一排": "按现有阵列再放一排",
    "再往左放一排": "按现有阵列再放一排",
    "往左放一排": "按现有阵列再放一排",
    "右侧再放一排": "按现有阵列再往东放一排",
    "再往东放一排": "按现有阵列再往东放一排",
    "往东放一排": "按现有阵列再往东放一排",
    "再往右放一排": "按现有阵列再往东放一排",
    "往右放一排": "按现有阵列再往东放一排",
    "再往北放一排": "按现有阵列再往北放一排",
    "往北放一排": "按现有阵列再往北放一排",
    "再往南放一排": "按现有阵列再往南放一排",
    "往南放一排": "按现有阵列再往南放一排",
    "复刻当前选中": "复刻选中",
    "复刻一下选中": "复刻选中",
    "看一下全图": "看全图",
    "适应一下全图": "看全图",
    "适应一下窗口": "看全图",
    "缩放到全图": "看全图",
    "放大全图": "看全图",
    "读一下项目": "读工程",
    "高亮一下视口": "高亮视口",
    "高亮一下当前视口": "高亮视口",
    "标一下当前视口": "高亮视口",
    "画一个方块": "画个方块",
    "画方块": "画个方块",
    "画矩形": "画个方块",
    "插入矩形": "画个方块",
    "画个矩形": "画个方块",
    "画一个矩形": "画个方块",
    "在当前视口中心画一个 10 微米的方块到 2/0": "画个方块",
    "画一个 10 微米方块到 2/0": "画个方块",
    "当前选中了什么": "当前选中",
    "看选中": "当前选中",
    "看一下选中": "当前选中",
    "看一下当前选中": "当前选中",
    "选中了什么": "当前选中",
    "选了什么": "当前选中",
    "有没有选中": "当前选中",
    "高亮当前视口": "高亮视口",
    "标一下视口": "高亮视口",
    "缩放到当前选中": "缩放到选中",
    "放大选中": "缩放到选中",
    "放大一下选中": "缩放到选中",
    "放大到选中": "缩放到选中",
    "撤销一步": "撤销",
    "撤销一下": "撤销",
    "撤销一次": "撤销",
    "撤销上一步": "撤销",
    "撤销上一次": "撤销",
    "往回撤一步": "撤销",
    "撤一下": "撤销",
    "悔一步": "撤销",
    "悔一下": "撤销",
    "撤销两个": "撤销",
    "撤销两步": "撤销",
    "撤销三个": "撤销",
    "撤销三步": "撤销",
    "撤销四个": "撤销",
    "撤销四步": "撤销",
    "撤销五个": "撤销",
    "撤销五步": "撤销",
    "全部撤销": "撤销",
    "都撤销": "撤销",
    "都撤": "撤销",
    "全撤": "撤销",
    "撤销所有": "撤销",
}
# Empty-state chips: first-use inspect only. Typed capsule names still exact-match.
_CHIP_ORDER = (
    "查询版图",
    "看全图",
    "读工程",
)


def _dock_suggestions() -> tuple:
    seen = set()
    out = []
    for name in _CHIP_ORDER:
        if name in seen:
            continue
        if name in CAPSULE_MAP:
            out.append((CHIP_LABELS.get(name, name), name))
            seen.add(name)
    return tuple(out)


SUGGESTIONS = _dock_suggestions()


def resolve_capsule(name: str) -> Optional[str]:
    """Map typed text to a CAPSULE_MAP key. Exact match only."""
    blob = (name or "").strip()
    if not blob:
        return None
    if blob in CAPSULE_MAP:
        return blob
    alias = CAPSULE_ALIASES.get(blob)
    if alias in CAPSULE_MAP:
        return alias
    for full, short in CHIP_LABELS.items():
        if blob == short and full in CAPSULE_MAP:
            return full
    return None


_TYPED_PLACE = re.compile(
    r"^把\s*(?P<child>[A-Za-z_][A-Za-z0-9_]*)\s*"
    r"按现有\s*(?P<pitch>\d+(?:\.\d+)?)\s*(?:um|μm|µm|微米)\s*"
    r"列距放到(?P<side>左侧|左边|西侧|西边|北侧|北边|南侧|南边|东侧|东边|右侧|右边)的?(?:空地|空白处)$"
)
_TYPED_PLACE_HOWTO = re.compile(r"怎么|如何|为什么|为何|什么意思|\?")
_TYPED_PLACE_SIDES = {
    "左侧": "west_gap",
    "左边": "west_gap",
    "西侧": "west_gap",
    "西边": "west_gap",
    "北侧": "north_gap",
    "北边": "north_gap",
    "南侧": "south_gap",
    "南边": "south_gap",
    "东侧": "east_gap",
    "东边": "east_gap",
    "右侧": "east_gap",
    "右边": "east_gap",
}
_PITCH_MATCH_TOL_UM = 0.51


def parse_typed_place(text: str) -> Optional[dict]:
    """Typed place: 把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地.

    Pins child + a gap policy. Live column pitch must match the stated µm
    after prefetch. Tailed sentences and how-to questions are not writes.
    """
    blob = " ".join((text or "").split())
    if not blob or _TYPED_PLACE_HOWTO.search(blob):
        return None
    match = _TYPED_PLACE.match(blob)
    if not match:
        return None
    pitch = float(match.group("pitch"))
    policy = _TYPED_PLACE_SIDES.get(match.group("side"))
    if pitch <= 0 or not policy:
        return None
    return {
        "child": match.group("child"),
        "pitch_um": pitch,
        "origin_policy": policy,
    }


def live_pitch_matches(card: Any, want_um: Any, tol_um: float = _PITCH_MATCH_TOL_UM) -> bool:
    pitch = getattr(card, "pitch_um", None) if card is not None else None
    if not isinstance(pitch, (list, tuple)) or not pitch:
        return False
    try:
        return abs(float(pitch[0]) - float(want_um)) <= float(tol_um)
    except (TypeError, ValueError):
        return False


def card_from_capsule(name: str) -> JobCard:
    spec = CAPSULE_MAP.get(name)
    if spec is None:
        raise KeyError("unknown capsule: %s" % name)
    return JobCard.from_dict(spec)


def capsule_submit_payload(name: str) -> dict:
    """JSON-safe JobCard submit dict. No origin/pitch/boxes_um keys."""
    spec = CAPSULE_MAP.get(name)
    if spec is None:
        raise KeyError("unknown capsule: %s" % name)
    payload = dict(spec)
    aux = payload.get("aux_geom")
    if aux is None:
        return payload
    if not isinstance(aux, dict):
        aux = asdict(aux)
    else:
        aux = dict(aux)
    aux.pop("boxes_um", None)
    payload["aux_geom"] = aux
    return payload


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
    for key in ("origin_um", "pitch_um", "boxes_um"):
        if key in payload:
            errors.append("%s must not be set on submit" % key)
    aux = payload.get("aux_geom")
    if isinstance(aux, dict) and "boxes_um" in aux:
        errors.append("boxes_um must not be set on submit")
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
    if card.origin_policy in GAP_POLICIES:
        if _as_float_pair(card.origin_um) is None:
            errors.append("origin_um is required when origin_policy=%s" % card.origin_policy)
        if _array_spreads(card) and _as_float_pair(card.pitch_um) is None:
            errors.append("pitch_um is required when origin_policy=%s" % card.origin_policy)
    return errors


def _instance_list(instances: Any) -> list:
    if isinstance(instances, list):
        return instances
    if isinstance(instances, dict):
        items = instances.get("instances")
        return items if isinstance(items, list) else []
    return []


def _inst_child(inst: Any) -> str:
    if not isinstance(inst, dict):
        return ""
    return str(inst.get("child") or inst.get("cell") or inst.get("name") or "")


def _inst_origin_um(inst: Any) -> Optional[list]:
    if not isinstance(inst, dict):
        return None
    origin = _as_float_pair(inst.get("origin_um"))
    if origin is not None:
        return origin
    pos = _as_float_pair(inst.get("position_um"))
    if pos is not None:
        return pos
    trans = inst.get("trans") if isinstance(inst.get("trans"), dict) else {}
    return _as_float_pair(trans.get("disp_um"))


def _inst_bbox_um(inst: Any) -> Optional[list]:
    if not isinstance(inst, dict):
        return None
    return _as_bbox(inst.get("bbox_um"))


def pick_pitch_instance(instances: Any, child: Optional[str]) -> Any:
    """First matching array. Prefer nb>1 (columns along b); else na>1.

    Empty child means the first array in query order — used by the west-gap capsule.
    """
    want = str(child or "").strip()
    fallback = None
    for inst in _instance_list(instances):
        if not isinstance(inst, dict):
            continue
        if want and _inst_child(inst) != want:
            continue
        arr = inst.get("array")
        if not isinstance(arr, dict):
            continue
        try:
            na = int(arr.get("na") or 1)
            nb = int(arr.get("nb") or 1)
        except (TypeError, ValueError):
            continue
        if nb > 1:
            return inst
        if na > 1 and fallback is None:
            fallback = inst
    return fallback


def pick_child_instance(instances: Any, child: Optional[str]) -> Any:
    """First same-child instance, array or 1x1. Empty child → first instance."""
    want = str(child or "").strip()
    for inst in _instance_list(instances):
        if not isinstance(inst, dict):
            continue
        if want and _inst_child(inst) != want:
            continue
        return inst
    return None


def _array_spreads(obj: Any) -> bool:
    if obj is None:
        return False
    src = obj
    nested = getattr(obj, "array", None)
    if nested is not None:
        src = nested
    elif isinstance(obj, dict) and "na" not in obj and "nb" not in obj:
        nested = obj.get("array")
        if nested is not None:
            src = nested
    try:
        if isinstance(src, dict):
            na = int(src.get("na") or 1)
            nb = int(src.get("nb") or 1)
        else:
            na = int(getattr(src, "na", 1) or 1)
            nb = int(getattr(src, "nb", 1) or 1)
    except (TypeError, ValueError):
        return False
    return na > 1 or nb > 1


def pick_selected_child(selection: Any) -> Optional[str]:
    """First selected instance's child cell. Parent lives in obj.cell."""
    if isinstance(selection, dict):
        objects = selection.get("objects") or []
    elif isinstance(selection, list):
        objects = selection
    else:
        objects = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        kind = str(obj.get("kind") or "").lower()
        if kind not in ("instance", "cell_inst", "cellinst"):
            continue
        name = obj.get("target_cell") or obj.get("child")
        if name:
            return str(name)
    return None


def _array_origin_span(na: int, nb: int, a_um: list, b_um: list) -> list:
    """Min/max of j*a + i*b over the array, in µm."""
    xs = []
    ys = []
    for j in range(max(int(na), 1)):
        for i in range(max(int(nb), 1)):
            xs.append(j * float(a_um[0]) + i * float(b_um[0]))
            ys.append(j * float(a_um[1]) + i * float(b_um[1]))
    return [min(xs), min(ys), max(xs), max(ys)]


def child_local_bbox_um(inst: Any, dbu: float = 0.001) -> Optional[list]:
    """Child cell bbox in the instance's local frame, not the live array union."""
    origin = _inst_origin_um(inst)
    bbox = _inst_bbox_um(inst)
    if origin is None or bbox is None or not isinstance(inst, dict):
        return None
    arr = inst.get("array") if isinstance(inst.get("array"), dict) else {}
    try:
        live_na = int(arr.get("na") or 1)
        live_nb = int(arr.get("nb") or 1)
    except (TypeError, ValueError):
        live_na, live_nb = 1, 1
    b_um = _vec_um(arr, "b_um", "b_dbu", dbu) or [0.0, 0.0]
    a_um = _vec_um(arr, "a_um", "a_dbu", dbu) or [0.0, 0.0]
    span = _array_origin_span(live_na, live_nb, a_um, b_um)
    ox, oy = origin
    local = [
        bbox[0] - ox - span[0],
        bbox[1] - oy - span[1],
        bbox[2] - ox - span[2],
        bbox[3] - oy - span[3],
    ]
    if local[0] >= local[2] or local[1] >= local[3]:
        return None
    return local


def _gap_array(card: JobCard, inst: Any, dbu: float) -> ArraySpec:
    """Card na/nb with vectors from the card, else live, else pitch_um as b."""
    spec = card.array if card.array is not None else ArraySpec()
    na = int(spec.na or DEFAULT_NA)
    nb = int(spec.nb or DEFAULT_NB)
    if na < 1:
        na = DEFAULT_NA
    if nb < 1:
        nb = DEFAULT_NB
    live = inst.get("array") if isinstance(inst, dict) else None
    a_um = _as_float_pair(spec.a_um) or _vec_um(live, "a_um", "a_dbu", dbu) or [0.0, 0.0]
    b_um = _as_float_pair(spec.b_um) or _vec_um(live, "b_um", "b_dbu", dbu) or _as_float_pair(card.pitch_um)
    if b_um is None:
        b_um = [0.0, 0.0]
    return ArraySpec(na=na, nb=nb, a_um=list(a_um), b_um=list(b_um))


def resolve_origin_west_gap(snap: Any, card: JobCard) -> list:
    """Place a new array west of existing geometry. Fiducial overhang is not slot width."""
    if not isinstance(snap, dict):
        raise ValueError("west_gap snap must be a dict")
    dbu = float(snap.get("dbu") or 0.001)
    instances = snap.get("instances") if isinstance(snap.get("instances"), list) else []
    inst = pick_pitch_instance(instances, card.child)
    if inst is None:
        inst = pick_child_instance(instances, card.child)
    if inst is None:
        raise ValueError("west_gap needs a live same-child instance")
    origin = _inst_origin_um(inst)
    if origin is None:
        raise ValueError("pitch instance is missing origin_um")
    local = child_local_bbox_um(inst, dbu)
    if local is None:
        raise ValueError("pitch instance is missing bbox_um")
    arr = _gap_array(card, inst, dbu)
    if _array_spreads(arr) and _as_float_pair(card.pitch_um) is None and (
        arr.b_um is None or arr.b_um == [0.0, 0.0]
    ) and (arr.a_um is None or arr.a_um == [0.0, 0.0]):
        raise ValueError("west_gap needs pitch_um")
    margin = float(card.aux_geom.margin_um) if card.aux_geom is not None else 0.0
    min_gap = 0.0 if card.min_gap_um is None else float(card.min_gap_um)
    existing_left = snap.get("existing_left_um")
    if existing_left is None:
        box = _as_bbox(snap.get("bbox_um"))
        existing_left = box[0] if box is not None else None
    if existing_left is None:
        raise ValueError("west_gap needs existing_left_um")
    # Slot width is DUT + margin + min_gap; fiducials sit outside and do not count.
    probe = _dut_bbox(local, [0.0, float(origin[1])], arr)
    x = float(existing_left) - min_gap - margin - float(probe[2])
    return [x, float(origin[1])]


def resolve_origin_north_gap(snap: Any, card: JobCard) -> list:
    """Place a new array north of existing geometry. Fiducial overhang is not slot height."""
    if not isinstance(snap, dict):
        raise ValueError("north_gap snap must be a dict")
    dbu = float(snap.get("dbu") or 0.001)
    instances = snap.get("instances") if isinstance(snap.get("instances"), list) else []
    inst = pick_pitch_instance(instances, card.child)
    if inst is None:
        inst = pick_child_instance(instances, card.child)
    if inst is None:
        raise ValueError("north_gap needs a live same-child instance")
    origin = _inst_origin_um(inst)
    if origin is None:
        raise ValueError("pitch instance is missing origin_um")
    local = child_local_bbox_um(inst, dbu)
    if local is None:
        raise ValueError("pitch instance is missing bbox_um")
    arr = _gap_array(card, inst, dbu)
    if _array_spreads(arr) and _as_float_pair(card.pitch_um) is None and (
        arr.b_um is None or arr.b_um == [0.0, 0.0]
    ) and (arr.a_um is None or arr.a_um == [0.0, 0.0]):
        raise ValueError("north_gap needs pitch_um")
    margin = float(card.aux_geom.margin_um) if card.aux_geom is not None else 0.0
    min_gap = 0.0 if card.min_gap_um is None else float(card.min_gap_um)
    existing_top = snap.get("existing_top_um")
    if existing_top is None:
        box = _as_bbox(snap.get("bbox_um"))
        existing_top = box[3] if box is not None else None
    if existing_top is None:
        raise ValueError("north_gap needs existing_top_um")
    probe = _dut_bbox(local, [float(origin[0]), 0.0], arr)
    y = float(existing_top) + min_gap + margin - float(probe[1])
    return [float(origin[0]), y]


def resolve_origin_south_gap(snap: Any, card: JobCard) -> list:
    """Place a new array south of existing geometry. Fiducial overhang is not slot height."""
    if not isinstance(snap, dict):
        raise ValueError("south_gap snap must be a dict")
    dbu = float(snap.get("dbu") or 0.001)
    instances = snap.get("instances") if isinstance(snap.get("instances"), list) else []
    inst = pick_pitch_instance(instances, card.child)
    if inst is None:
        inst = pick_child_instance(instances, card.child)
    if inst is None:
        raise ValueError("south_gap needs a live same-child instance")
    origin = _inst_origin_um(inst)
    if origin is None:
        raise ValueError("pitch instance is missing origin_um")
    local = child_local_bbox_um(inst, dbu)
    if local is None:
        raise ValueError("pitch instance is missing bbox_um")
    arr = _gap_array(card, inst, dbu)
    if _array_spreads(arr) and _as_float_pair(card.pitch_um) is None and (
        arr.b_um is None or arr.b_um == [0.0, 0.0]
    ) and (arr.a_um is None or arr.a_um == [0.0, 0.0]):
        raise ValueError("south_gap needs pitch_um")
    margin = float(card.aux_geom.margin_um) if card.aux_geom is not None else 0.0
    min_gap = 0.0 if card.min_gap_um is None else float(card.min_gap_um)
    existing_bottom = snap.get("existing_bottom_um")
    if existing_bottom is None:
        box = _as_bbox(snap.get("bbox_um"))
        existing_bottom = box[1] if box is not None else None
    if existing_bottom is None:
        raise ValueError("south_gap needs existing_bottom_um")
    probe = _dut_bbox(local, [float(origin[0]), 0.0], arr)
    y = float(existing_bottom) - min_gap - margin - float(probe[3])
    return [float(origin[0]), y]


def resolve_origin_east_gap(snap: Any, card: JobCard) -> list:
    """Place a new array east of existing geometry. Fiducial overhang is not slot width."""
    if not isinstance(snap, dict):
        raise ValueError("east_gap snap must be a dict")
    dbu = float(snap.get("dbu") or 0.001)
    instances = snap.get("instances") if isinstance(snap.get("instances"), list) else []
    inst = pick_pitch_instance(instances, card.child)
    if inst is None:
        inst = pick_child_instance(instances, card.child)
    if inst is None:
        raise ValueError("east_gap needs a live same-child instance")
    origin = _inst_origin_um(inst)
    if origin is None:
        raise ValueError("pitch instance is missing origin_um")
    local = child_local_bbox_um(inst, dbu)
    if local is None:
        raise ValueError("pitch instance is missing bbox_um")
    arr = _gap_array(card, inst, dbu)
    if _array_spreads(arr) and _as_float_pair(card.pitch_um) is None and (
        arr.b_um is None or arr.b_um == [0.0, 0.0]
    ) and (arr.a_um is None or arr.a_um == [0.0, 0.0]):
        raise ValueError("east_gap needs pitch_um")
    margin = float(card.aux_geom.margin_um) if card.aux_geom is not None else 0.0
    min_gap = 0.0 if card.min_gap_um is None else float(card.min_gap_um)
    existing_right = snap.get("existing_right_um")
    if existing_right is None:
        box = _as_bbox(snap.get("bbox_um"))
        existing_right = box[2] if box is not None else None
    if existing_right is None:
        raise ValueError("east_gap needs existing_right_um")
    probe = _dut_bbox(local, [0.0, float(origin[1])], arr)
    x = float(existing_right) + min_gap + margin - float(probe[0])
    return [x, float(origin[1])]


def _array_vectors(array: Any) -> tuple:
    if isinstance(array, ArraySpec):
        na = int(array.na or DEFAULT_NA)
        nb = int(array.nb or DEFAULT_NB)
        a_um = _as_float_pair(array.a_um) or [0.0, 0.0]
        b_um = _as_float_pair(array.b_um) or [0.0, 0.0]
        return na, nb, a_um, b_um
    if isinstance(array, dict):
        na = int(array.get("na") or DEFAULT_NA)
        nb = int(array.get("nb") or DEFAULT_NB)
        a_um = _as_float_pair(array.get("a_um")) or [0.0, 0.0]
        b_um = _as_float_pair(array.get("b_um")) or [0.0, 0.0]
        return na, nb, a_um, b_um
    return DEFAULT_NA, DEFAULT_NB, [0.0, 0.0], [0.0, 0.0]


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
    aux = aux_geom if isinstance(aux_geom, AuxGeom) else _parse_aux(aux_geom)
    if aux is None:
        return []
    L, B, R, T = _dut_bbox(local_bbox_um, origin_um, array)
    m = float(aux.margin_um)
    s = float(aux.stroke_um)
    ol, ob, oright, ot = L - m, B - m, R + m, T + m
    # Verticals stop at the inner edge of the horizontals so corners do not overlap.
    boxes = [
        [ol, ob, oright, ob + s],
        [ol, ot - s, oright, ot],
        [ol, ob + s, ol + s, ot - s],
        [oright - s, ob + s, oright, ot - s],
    ]
    fids = aux.fids
    if fids is not None:
        g = float(fids.gap_um)
        z = float(fids.size_um)
        omit = set(str(x) for x in (fids.omit or []))
        corners = {
            "SW": [ol - g - z, ob - g - z, ol - g, ob - g],
            "SE": [oright + g, ob - g - z, oright + g + z, ob - g],
            "NW": [ol - g - z, ot + g, ol - g, ot + g + z],
            "NE": [oright + g, ot + g, oright + g + z, ot + g + z],
        }
        for name in ("SW", "SE", "NW", "NE"):
            if name not in omit:
                boxes.append(corners[name])
    ruler = aux.ruler
    if ruler is not None:
        _na, nb, _a_um, b_um = _array_vectors(array)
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
    if int(card.array.na) < 1:
        card.array.na = DEFAULT_NA
    if int(card.array.nb) < 1:
        card.array.nb = DEFAULT_NB
    return card.array


def _union_instance_bbox_um(instances: Any) -> Optional[list]:
    boxes = [b for b in (_inst_bbox_um(item) for item in _instance_list(instances)) if b is not None]
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _unswap_1d_array(spec: ArraySpec, live_arr: Any) -> ArraySpec:
    """If the card put a live 1-D count on the wrong axis, put it back."""
    if not isinstance(live_arr, dict):
        return spec
    try:
        live_na = int(live_arr.get("na") or 1)
        live_nb = int(live_arr.get("nb") or 1)
    except (TypeError, ValueError):
        return spec
    try:
        card_na = int(spec.na or DEFAULT_NA)
        card_nb = int(spec.nb or DEFAULT_NB)
    except (TypeError, ValueError):
        return spec
    if live_na == 1 and live_nb > 1 and card_nb == 1 and card_na == live_nb:
        spec.na, spec.nb = 1, card_na
    elif live_nb == 1 and live_na > 1 and card_na == 1 and card_nb == live_na:
        spec.na, spec.nb = card_nb, 1
    return spec


def fill_from_klink_raw(card: JobCard, info: Any, instances: Any, cells: Any = None) -> JobCard:
    """Fill parent/pitch/vectors from live klink raw.

    Place cards keep their own na/nb. Replicate copies live na/nb so 复刻选中
    matches the selected array.
    """
    info = info if isinstance(info, dict) else {}
    dbu = float(info.get("dbu") or 0.001)
    parent = info.get("cell")
    if parent:
        card.parent = str(parent)
    inst_list = _instance_list(instances)
    want_child = str(card.child or "").strip()
    place_like = str(card.intent or "") in ("place", "replicate")
    inst = pick_pitch_instance(inst_list, card.child) if (want_child or place_like) else None
    if inst is None and (want_child or place_like):
        inst = pick_child_instance(inst_list, card.child)
    if inst is not None:
        if not want_child:
            name = _inst_child(inst)
            if name:
                card.child = name
        arr = inst.get("array") if isinstance(inst, dict) else None
        b_um = _vec_um(arr, "b_um", "b_dbu", dbu)
        a_um = _vec_um(arr, "a_um", "a_dbu", dbu)
        spec = _ensure_array_for_fill(card)
        spec = _unswap_1d_array(spec, arr)
        if str(card.intent or "") == "replicate":
            live_na, live_nb = 1, 1
            if isinstance(arr, dict):
                try:
                    live_na = int(arr.get("na") or 1)
                    live_nb = int(arr.get("nb") or 1)
                except (TypeError, ValueError):
                    live_na, live_nb = 1, 1
            spec.na = max(1, live_na)
            spec.nb = max(1, live_nb)
        if a_um is not None:
            spec.a_um = [float(a_um[0]), float(a_um[1])]
        if b_um is not None:
            spec.b_um = [float(b_um[0]), float(b_um[1])]
            card.pitch_um = [float(b_um[0]), float(b_um[1])]
            if card.pitch_source == "unknown":
                card.pitch_source = "instance_query"
        elif a_um is not None and card.pitch_um is None:
            card.pitch_um = [float(a_um[0]), float(a_um[1])]
            if card.pitch_source == "unknown":
                card.pitch_source = "instance_query"
    existing_bbox = _as_bbox(info.get("bbox_um")) or _union_instance_bbox_um(inst_list)
    existing_left = info.get("existing_left_um")
    if existing_left is None and existing_bbox is not None:
        existing_left = existing_bbox[0]
    existing_top = info.get("existing_top_um")
    if existing_top is None and existing_bbox is not None:
        existing_top = existing_bbox[3]
    existing_right = info.get("existing_right_um")
    if existing_right is None and existing_bbox is not None:
        existing_right = existing_bbox[2]
    existing_bottom = info.get("existing_bottom_um")
    if existing_bottom is None and existing_bbox is not None:
        existing_bottom = existing_bbox[1]
    snap = {
        "dbu": dbu,
        "instances": inst_list,
        "existing_left_um": existing_left,
        "existing_top_um": existing_top,
        "existing_right_um": existing_right,
        "existing_bottom_um": existing_bottom,
        "bbox_um": existing_bbox,
    }
    if card.origin_policy == "west_gap":
        card.origin_um = resolve_origin_west_gap(snap, card)
    elif card.origin_policy == "north_gap":
        card.origin_um = resolve_origin_north_gap(snap, card)
    elif card.origin_policy == "south_gap":
        card.origin_um = resolve_origin_south_gap(snap, card)
    elif card.origin_policy == "east_gap":
        card.origin_um = resolve_origin_east_gap(snap, card)
    if card.aux_geom is not None and card.origin_um is not None and inst is not None:
        local = child_local_bbox_um(inst, dbu)
        if local is not None:
            card.aux_geom.boxes_um = expand_aux_geom(
                card.aux_geom, local, card.origin_um, card.array or ArraySpec()
            )
    return card
