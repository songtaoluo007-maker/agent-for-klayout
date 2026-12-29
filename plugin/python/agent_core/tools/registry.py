"""Declarative tool registry with risk tiers, canvas preview hooks, and MCP export."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Callable, Optional

from ..events import (
    RISK_DESTRUCTIVE,
    RISK_EXTERNAL,
    RISK_MUTATE,
    RISK_PERSIST,
    RISK_READ,
    RISK_VIEW,
    TurnCheckpoint,
)

RISK_META = "meta"


@dataclass
class ToolResult:
    ok: bool = True
    model_text: str = ""
    ui_summary: str = ""
    ui_detail: str = ""
    image_data_url: str = ""
    writes: int = 0
    undo_steps: int = 0
    created_cells: list[str] = field(default_factory=list)
    touched_layers: list[str] = field(default_factory=list)
    written_bboxes: list[list[float]] = field(default_factory=list)
    saved: bool = False
    verify_status: str = ""
    verify_summary: str = ""

    @classmethod
    def success(
        cls,
        data: Any,
        ui_summary: str,
        *,
        ui_detail: str = "",
        image_data_url: str = "",
        writes: int = 0,
        undo_steps: int = 0,
        created_cells: Optional[list[str]] = None,
        touched_layers: Optional[list[str]] = None,
        written_bboxes: Optional[list[list[float]]] = None,
        saved: bool = False,
        verify_status: str = "",
        verify_summary: str = "",
    ) -> "ToolResult":
        if isinstance(data, str):
            model_text = data
        else:
            model_text = json.dumps(data, ensure_ascii=False)
        return cls(
            ok=True,
            model_text=model_text,
            ui_summary=ui_summary,
            ui_detail=ui_detail or (model_text if len(model_text) <= 2400 else model_text[:2400] + "…"),
            image_data_url=image_data_url,
            writes=writes,
            undo_steps=undo_steps,
            created_cells=list(created_cells or []),
            touched_layers=list(touched_layers or []),
            written_bboxes=list(written_bboxes or []),
            saved=saved,
            verify_status=verify_status,
            verify_summary=verify_summary,
        )

    @classmethod
    def failure(cls, message: str, *, ui_detail: str = "") -> "ToolResult":
        return cls(
            ok=False,
            model_text=json.dumps({"ok": False, "error": message}, ensure_ascii=False),
            ui_summary=message,
            ui_detail=ui_detail or message,
        )


@dataclass
class ToolContext:
    klink_call: Callable[[str, Optional[dict], float], Any]
    layout_path: str = ""
    access_mode: str = "approve"
    emit_update: Optional[Callable[[dict[str, Any]], None]] = None
    ask_user: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None
    checkpoint: TurnCheckpoint = field(default_factory=TurnCheckpoint)
    existing_bboxes: list[list[float]] = field(default_factory=list)
    dbu: float = 0.001
    active_cell: str = ""
    tech_id: str = ""
    tech_profile: dict[str, Any] = field(default_factory=dict)
    last_drc_report: Optional[dict[str, Any]] = None
    last_drc_code: str = ""
    drc_repair_history: list[str] = field(default_factory=list)
    vision_critic_fn: Optional[Callable[[str, str], dict[str, Any]]] = None
    max_writes: int = 2000

    def call_klink(self, method: str, params: Optional[dict] = None, timeout: float = 25.0) -> Any:
        return self.klink_call(method, params or {}, timeout)

    def refresh_layout_meta(self) -> dict[str, Any]:
        info = self.call_klink("layout.info", {"verbosity": "normal"}, 15.0) or {}
        if isinstance(info, dict):
            if info.get("has_view"):
                live_file = str(info.get("file") or "").strip()
                if live_file:
                    self.layout_path = live_file
            if info.get("cell"):
                self.active_cell = str(info["cell"])
            try:
                dbu = float(info.get("dbu") or 0.001)
                if dbu > 0:
                    self.dbu = dbu
            except (TypeError, ValueError):
                pass
        return info if isinstance(info, dict) else {}

    def resolve_cell(self, explicit: Optional[str] = None) -> str:
        name = str(explicit or "").strip()
        if name:
            return name
        if self.active_cell:
            return self.active_cell
        info = self.refresh_layout_meta()
        return str(info.get("cell") or "").strip()


ToolHandler = Callable[[dict[str, Any], ToolContext], ToolResult]
PreviewBuilder = Callable[[dict[str, Any], ToolContext], dict[str, Any]]
RiskResolver = Callable[[dict[str, Any]], str]


@dataclass
class ToolDef:
    name: str
    title: str
    description: str
    parameters: dict[str, Any]
    risk: str
    handler: ToolHandler
    preview: Optional[PreviewBuilder] = None
    risk_resolver: Optional[RiskResolver] = None
    mcp_exposed: bool = True
    llm_exposed: bool = True

    def effective_risk(self, args: Optional[dict[str, Any]] = None) -> str:
        if self.risk_resolver is not None:
            try:
                resolved = str(self.risk_resolver(args or {}) or "").strip()
                if resolved:
                    return resolved
            except Exception:
                pass
        return self.risk

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_mcp_schema(self) -> dict[str, Any]:
        return {
            "name": "klayout_" + self.name,
            "description": self.description,
            "inputSchema": self.parameters,
        }


def resolve_layer_spec(
    raw_layer: Any = None,
    raw_datatype: Any = None,
    *,
    ctx: Optional[ToolContext] = None,
    default: tuple[int, int] = (1, 0),
    strict: bool = True,
) -> tuple[int, int]:
    """Parse numeric 'L/D' OR physical layer name ('M1', 'VIA1') via ctx.tech_profile.

    When `strict=True` (default), an explicitly passed non-empty unknown alias (e.g. 'M1_typo')
    or malformed layer string raises `ValueError` instead of silently falling back to `1/0`.
    """
    if raw_layer is None or (isinstance(raw_layer, str) and not raw_layer.strip()):
        return default
    if isinstance(raw_layer, str):
        s = raw_layer.strip()
        if not s.isdigit() and "/" not in s and ":" not in s and "," not in s:
            if ctx is not None and isinstance(ctx.tech_profile, dict):
                from ..knowledge.tech_ingest import resolve_layer_name

                mapped = resolve_layer_name(s, ctx.tech_profile)
                if mapped:
                    return parse_layer_spec(mapped, None, default=default, strict=strict)
            if strict:
                raise ValueError(
                    "无法识别的图层名 '%s'（未在当前工艺映射中找到，请改用 'L/D' 层号或先执行 tech_inspect）" % s
                )
            return default
    return parse_layer_spec(raw_layer, raw_datatype, default=default, strict=strict)


def parse_layer_spec(
    raw_layer: Any = None,
    raw_datatype: Any = None,
    default: tuple[int, int] = (1, 0),
    *,
    strict: bool = False,
) -> tuple[int, int]:
    """Parse 'L/D', [L, D], {'layer': L, 'datatype': D}, or (int, int) into (L, D)."""
    if raw_layer is None or (isinstance(raw_layer, str) and not raw_layer.strip()):
        return default
    if isinstance(raw_layer, dict):
        return parse_layer_spec(raw_layer.get("layer"), raw_layer.get("datatype"), default, strict=strict)
    if isinstance(raw_layer, (list, tuple)) and len(raw_layer) >= 2:
        try:
            l_v, d_v = int(raw_layer[0]), int(raw_layer[1])
            if l_v < 0 or d_v < 0:
                raise ValueError("negative layer/datatype")
            return l_v, d_v
        except (TypeError, ValueError):
            if strict:
                raise ValueError("无效的图层规格：%r" % (raw_layer,))
            return default
    if isinstance(raw_layer, str):
        s = raw_layer.strip().replace(",", "/").replace(":", "/")
        if "/" in s:
            parts = s.split("/", 1)
            try:
                l_v, d_v = int(parts[0].strip()), int(parts[1].strip())
                if l_v < 0 or d_v < 0:
                    raise ValueError("negative layer/datatype")
                return l_v, d_v
            except ValueError:
                if strict:
                    raise ValueError("无效的图层格式 '%s'（应为 'L/D' 非负整数）" % raw_layer)
                return default
        if s.isdigit():
            try:
                dt = int(raw_datatype) if raw_datatype is not None else default[1]
            except (TypeError, ValueError):
                dt = default[1]
            return int(s), max(0, dt)
        if strict:
            raise ValueError("无法识别的图层规格 '%s'" % raw_layer)
        return default
    if raw_layer is not None:
        try:
            ly = int(raw_layer)
            dt = int(raw_datatype) if raw_datatype is not None else 0
            if ly < 0 or dt < 0:
                raise ValueError("negative layer/datatype")
            return ly, dt
        except (TypeError, ValueError):
            if strict:
                raise ValueError("无效的图层规格：%r" % (raw_layer,))
            return default
    return default


def snap_um(value: float, dbu: float = 0.001) -> float:
    """Snap a micron coordinate cleanly onto the layout's manufacturing DBU grid."""
    step = float(dbu) if dbu and float(dbu) > 0 else 0.001
    return round(round(float(value) / step) * step, 6)


def snap_bbox(bbox: list[float], dbu: float = 0.001) -> list[float]:
    x1, y1, x2, y2 = [float(v) for v in bbox[:4]]
    l, r = (x1, x2) if x1 <= x2 else (x2, x1)
    b, t = (y1, y2) if y1 <= y2 else (y2, y1)
    return [snap_um(l, dbu), snap_um(b, dbu), snap_um(r, dbu), snap_um(t, dbu)]


def union_bboxes(bboxes: list[list[float]]) -> Optional[list[float]]:
    valid = [b for b in bboxes if isinstance(b, (list, tuple)) and len(b) >= 4]
    if not valid:
        return None
    return [
        min(float(b[0]) for b in valid),
        min(float(b[1]) for b in valid),
        max(float(b[2]) for b in valid),
        max(float(b[3]) for b in valid),
    ]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDef] = {}
        self._order: list[str] = []

    def register(self, tool: ToolDef) -> None:
        if tool.name not in self._tools:
            self._order.append(tool.name)
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDef]:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._order)

    def openai_tools(self, *, include_meta: bool = True) -> list[dict[str, Any]]:
        out = []
        for name in self._order:
            t = self._tools[name]
            if not t.llm_exposed:
                continue
            if not include_meta and t.risk == RISK_META:
                continue
            out.append(t.to_openai_schema())
        return out

    def mcp_tools(self) -> list[dict[str, Any]]:
        out = []
        for name in self._order:
            t = self._tools[name]
            if t.mcp_exposed and t.risk != RISK_META:
                out.append(t.to_mcp_schema())
        return out


def build_default_registry() -> ToolRegistry:
    from . import audit, build, compute, connectivity, drc_repair, meta, observe, parametric, route, verify, vision_critic

    reg = ToolRegistry()
    for mod in (observe, build, parametric, compute, route, connectivity, verify, audit, drc_repair, vision_critic, meta):
        mod.register_tools(reg)
    return reg
