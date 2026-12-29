"""Three access modes for Agent Channel tools.

Modes (user-facing): 完全本地访问 / 审批访问 / 安全访问.
Not a shell and not exec.python. 完全本地访问 runs the whole task,
including screenshot, web, replicate, GDS writes, and save, with no
mid-run permission card. 审批访问 still asks. 安全访问 still blocks
anything that leaves the machine.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Optional

MODE_LOCAL = "local"
MODE_APPROVE = "approve"
MODE_SECURE = "secure"

MODES = (
    (MODE_LOCAL, "完全本地访问"),
    (MODE_APPROVE, "审批访问"),
    (MODE_SECURE, "安全访问"),
)

_ALIASES = {
    "local": MODE_LOCAL,
    "完全本地访问": MODE_LOCAL,
    "完全本地": MODE_LOCAL,
    "approve": MODE_APPROVE,
    "审批访问": MODE_APPROVE,
    "审批": MODE_APPROVE,
    "secure": MODE_SECURE,
    "安全访问": MODE_SECURE,
    "安全": MODE_SECURE,
}

# local = user already chose full access: no mid-run permission card
# approve = same tools, but ask first
# secure = leaves the machine (web, cloud vision) is denied
BAND_LOCAL = "local"
BAND_APPROVE = "approve"
BAND_SECURE = "secure"

TOOL_BANDS = {
    "project": BAND_LOCAL,
    "info": BAND_LOCAL,
    "read": BAND_LOCAL,
    "view": BAND_APPROVE,
    "selection": BAND_APPROVE,
    "zoom": BAND_APPROVE,
    "zoom_sel": BAND_APPROVE,
    "highlight": BAND_APPROVE,
    "see": BAND_APPROVE,
    "undo": BAND_APPROVE,
    "web": BAND_SECURE,
    "external": BAND_SECURE,
    "draw_box": BAND_APPROVE,
    "draw_polygon": BAND_APPROVE,
    "mutate": BAND_APPROVE,
    "destructive": BAND_APPROVE,
    "persist": BAND_APPROVE,
    "save_gds": BAND_APPROVE,
    "instance_write": BAND_APPROVE,
    "transform": BAND_APPROVE,
    "replicate": BAND_SECURE,
}

DECISION_AUTO = "auto"
DECISION_ASK = "ask"
DECISION_DENY = "deny"

_DENY_SECURE = (
    "当前是「安全访问」，不出网、不把画面送出本机。"
    "认项目请说「读一下当前工程源码」，或把权限改成「审批访问」。"
)
_DENY_WEB = (
    "当前是「安全访问」，不上网搜索。"
    "把权限改成「审批访问」后再说「搜索 …」。"
)


def normalize_mode(raw: Optional[str]) -> str:
    key = str(raw or "").strip()
    if not key:
        return MODE_APPROVE
    found = _ALIASES.get(key) or _ALIASES.get(key.lower())
    return found or MODE_APPROVE


def mode_label(mode: str) -> str:
    wanted = normalize_mode(mode)
    for key, label in MODES:
        if key == wanted:
            return label
    return "审批访问"


def band_for(kind: str) -> str:
    return TOOL_BANDS.get(kind) or BAND_APPROVE


def decide(mode: str, kind: str) -> str:
    """How this tool call is gated in the current mode.

    完全本地访问 means the user already opted in. Screenshot, search,
    replicate, draw, place, transform, and save then run without another
    allow card. 审批访问 still asks for every tool. 安全访问 still denies
    screenshot, replicate, and web.
    """
    access = normalize_mode(mode)
    band = band_for(kind)
    if access == MODE_LOCAL:
        return DECISION_AUTO
    if access == MODE_SECURE:
        if band == BAND_SECURE or kind == "see":
            return DECISION_DENY
        return DECISION_ASK
    return DECISION_ASK


def deny_message(kind: str) -> str:
    if kind == "web":
        return _DENY_WEB
    return _DENY_SECURE


def mode_from_params(params: Optional[dict]) -> str:
    if not isinstance(params, dict):
        return normalize_mode(os.environ.get("AGENT_CHANNEL_ACCESS"))
    raw = params.get("accessMode") or params.get("access_mode")
    if raw:
        return normalize_mode(str(raw))
    return normalize_mode(os.environ.get("AGENT_CHANNEL_ACCESS"))


def _config_path() -> Path:
    override = os.environ.get("AGENT_CHANNEL_HOME")
    if override:
        return Path(override) / "config.json"
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    return Path(home) / "KLayout" / "agent_channel" / "config.json"


def load_access_mode(path: Optional[Path] = None) -> str:
    cfg = Path(path) if path is not None else _config_path()
    if not cfg.exists():
        return MODE_APPROVE
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return MODE_APPROVE
    if not isinstance(data, dict):
        return MODE_APPROVE
    return normalize_mode(data.get("access_mode") or data.get("accessMode"))


def save_access_mode(mode: str, path: Optional[Path] = None) -> None:
    """Write only access_mode. Leave api_key and other keys untouched."""
    cfg = Path(path) if path is not None else _config_path()
    data = {}
    if cfg.exists():
        try:
            loaded = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}
    data["access_mode"] = normalize_mode(mode)
    _write_config(cfg, data)


def _write_config(cfg: Path, data: dict) -> None:
    cfg.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg.with_suffix(cfg.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(cfg))


def _read_config(path: Optional[Path] = None) -> dict:
    cfg = Path(path) if path is not None else _config_path()
    if not cfg.exists():
        return {}
    try:
        loaded = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


EFFORT_NONE = "none"
EFFORT_LOW = "low"
EFFORT_HIGH = "high"
EFFORT_MAX = "max"

EFFORTS = (
    (EFFORT_NONE, "思考关"),
    (EFFORT_LOW, "思考低"),
    (EFFORT_HIGH, "思考高"),
    (EFFORT_MAX, "思考最强"),
)

_EFFORT_ALIASES = {
    "none": EFFORT_NONE,
    "off": EFFORT_NONE,
    "0": EFFORT_NONE,
    "false": EFFORT_NONE,
    "disabled": EFFORT_NONE,
    "关": EFFORT_NONE,
    "思考关": EFFORT_NONE,
    "low": EFFORT_LOW,
    "minimal": EFFORT_LOW,
    "min": EFFORT_LOW,
    "低": EFFORT_LOW,
    "思考低": EFFORT_LOW,
    "high": EFFORT_HIGH,
    "medium": EFFORT_HIGH,
    "mid": EFFORT_HIGH,
    "高": EFFORT_HIGH,
    "思考高": EFFORT_HIGH,
    "max": EFFORT_MAX,
    "ultra": EFFORT_MAX,
    "最强": EFFORT_MAX,
    "思考最强": EFFORT_MAX,
    "最大": EFFORT_MAX,
}


def normalize_effort(raw) -> str:
    s = str(raw or "").strip()
    if s in _EFFORT_ALIASES:
        return _EFFORT_ALIASES[s]
    low = s.lower()
    if low in _EFFORT_ALIASES:
        return _EFFORT_ALIASES[low]
    return EFFORT_NONE


def load_thinking(path: Optional[Path] = None) -> bool:
    return load_thinking_effort(path) != EFFORT_NONE


def save_thinking(on: bool, path: Optional[Path] = None) -> None:
    """Write only thinking. Leave api_key and other keys untouched."""
    save_thinking_effort(EFFORT_HIGH if on else EFFORT_NONE, path=path)


def load_thinking_effort(path: Optional[Path] = None) -> str:
    data = _read_config(path)
    if "thinking_effort" in data:
        return normalize_effort(data.get("thinking_effort"))
    raw = data.get("thinking")
    if isinstance(raw, bool):
        return EFFORT_HIGH if raw else EFFORT_NONE
    if str(raw or "").strip().lower() in ("1", "true", "yes", "on", "enabled"):
        return EFFORT_HIGH
    return EFFORT_NONE


def save_thinking_effort(effort: str, path: Optional[Path] = None) -> None:
    """Write thinking_effort. Leave api_key and other keys untouched."""
    cfg = Path(path) if path is not None else _config_path()
    data = _read_config(cfg)
    effort = normalize_effort(effort)
    data["thinking_effort"] = effort
    data["thinking"] = effort != EFFORT_NONE
    _write_config(cfg, data)


def load_custom_apis(path: Optional[Path] = None) -> list:
    raw = _read_config(path).get("custom_apis")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or "").strip()
        short = str(item.get("short") or item.get("name") or "").strip()
        base_url = str(item.get("base_url") or "").strip().rstrip("/")
        model = str(item.get("model") or "").strip()
        if not ident or not short or not base_url or not model:
            continue
        out.append(
            {
                "id": ident,
                "short": short,
                "base_url": base_url,
                "model": model,
                "api_key": str(item.get("api_key") or "").strip(),
                "thinking": bool(item.get("thinking")),
            }
        )
    return out


def save_custom_api(entry: dict, path: Optional[Path] = None) -> str:
    """Append or update one OpenAI-compatible API. Leave other keys untouched."""
    cfg = Path(path) if path is not None else _config_path()
    data = _read_config(cfg)
    rows = load_custom_apis(cfg)
    short = str(entry.get("short") or entry.get("name") or "").strip() or "自定义"
    base_url = str(entry.get("base_url") or "").strip().rstrip("/")
    model = str(entry.get("model") or "").strip()
    if not base_url or not model:
        raise ValueError("需要接口地址和模型名")
    ident = str(entry.get("id") or "").strip()
    if not ident:
        ident = "custom_" + hashlib.sha256(("%s|%s" % (short, base_url)).encode("utf-8")).hexdigest()[:10]
    thinking = entry.get("thinking")
    if thinking is None:
        thinking = "deepseek" in base_url.lower()
    row = {
        "id": ident,
        "short": short,
        "base_url": base_url,
        "model": model,
        "api_key": str(entry.get("api_key") or "").strip(),
        "thinking": bool(thinking),
    }
    replaced = False
    for i, old in enumerate(rows):
        if old.get("id") == ident:
            if not row["api_key"]:
                row["api_key"] = old.get("api_key") or ""
            rows[i] = row
            replaced = True
            break
    if not replaced:
        rows.append(row)
    data["custom_apis"] = rows
    _write_config(cfg, data)
    return ident


def delete_custom_api(ident: str, path: Optional[Path] = None) -> bool:
    """Remove a saved custom OpenAI-compatible API entry by id. Leave other keys untouched."""
    target = str(ident or "").strip()
    if not target:
        return False
    cfg = Path(path) if path is not None else _config_path()
    data = _read_config(cfg)
    rows = load_custom_apis(cfg)
    kept = [r for r in rows if str(r.get("id") or "") != target]
    if len(kept) == len(rows):
        return False
    data["custom_apis"] = kept
    if str(data.get("selected_backend") or "") == target:
        data["selected_backend"] = ""
    _write_config(cfg, data)
    return True


def load_selected_backend(path: Optional[Path] = None) -> str:
    """Return the user's last selected model backend id (empty string if unset)."""
    data = _read_config(path)
    return str(data.get("selected_backend") or "").strip()


def save_selected_backend(backend_id: str, path: Optional[Path] = None) -> None:
    """Persist the user's selected model backend across KLayout restarts."""
    cfg = Path(path) if path is not None else _config_path()
    data = _read_config(cfg)
    data["selected_backend"] = str(backend_id or "").strip()
    _write_config(cfg, data)


LOOP_V1 = "v1"
LOOP_V2 = "v2"


def normalize_loop_mode(raw: Optional[str]) -> str:
    key = str(raw or "").strip().lower()
    if key in (LOOP_V1, LOOP_V2):
        return key
    return LOOP_V1


def load_loop_mode(path: Optional[Path] = None, profile: Optional[str] = None) -> str:
    """AGENT_CHANNEL_LOOP → config.json loop_mode → profile default.

    Builtin DeepSeek (`deepseek`) falls back to v2; Qwen / stub / agy / custom_* stay v1.
    """
    env = str(os.environ.get("AGENT_CHANNEL_LOOP") or "").strip().lower()
    if env in (LOOP_V1, LOOP_V2):
        return env
    raw = _read_config(path).get("loop_mode")
    key = str(raw or "").strip().lower()
    if key in (LOOP_V1, LOOP_V2):
        return key
    ident = str(profile or "").strip().lower()
    if ident == "deepseek":
        return LOOP_V2
    return LOOP_V1


def save_loop_mode(mode: str, path: Optional[Path] = None) -> None:
    """Write only loop_mode. Leave api_key and other keys untouched."""
    cfg = Path(path) if path is not None else _config_path()
    data = _read_config(cfg)
    data["loop_mode"] = normalize_loop_mode(mode)
    _write_config(cfg, data)
