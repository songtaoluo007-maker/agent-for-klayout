"""Resolve Agent subprocess commands. The dock never embeds a model."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path

KNOWN_MODEL_LABELS = {
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-flash-vision-exp": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
    "qwen2.5vl:3b": "千问 qwen2.5vl:3b",
}

PLUGIN_PYTHON = Path(__file__).resolve().parent.parent
GRAIN_ROOT = PLUGIN_PYTHON.parent
REPO_CANDIDATE = GRAIN_ROOT.parent


def system_python() -> str:
    override = os.environ.get("AGENT_CHANNEL_PYTHON")
    if override:
        return override
    found = shutil.which("python")
    if found:
        return found
    fallback = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312" / "python.exe"
    if fallback.exists():
        return str(fallback)
    return "python"


def agy_path() -> str:
    override = os.environ.get("AGENT_CHANNEL_AGY")
    if override:
        return override
    found = shutil.which("agy")
    if found:
        return found
    fallback = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
    return str(fallback)


def workspace_cwd() -> str:
    if (REPO_CANDIDATE / "README.md").exists():
        return str(REPO_CANDIDATE)
    return str(GRAIN_ROOT)


def klink_mcp_server() -> dict:
    return {
        "name": "klink",
        "command": system_python(),
        "args": [str(PLUGIN_PYTHON / "klink_mcp.py")],
        "env": [],
    }


def _openai_compat_spec(ident: str, short: str, thinking: bool, model: str = "") -> dict:
    model = str(model or "").strip()
    label = KNOWN_MODEL_LABELS.get(model) or (
        ("%s · %s" % (short, model)) if model else short
    )
    return {
        "id": ident,
        "title": short,
        "short": short,
        "label": label,
        "model": model,
        "program": system_python(),
        "args": ["-u", str(PLUGIN_PYTHON / "deepseek_acp.py")],
        "cwd": workspace_cwd(),
        "mcp": False,
        "thinking": bool(thinking),
        "env": {"AGENT_CHANNEL_API_PROFILE": ident},
    }


def custom_backend_specs() -> list:
    try:
        from access_policy import load_custom_apis
    except Exception:
        return []
    out = []
    for item in load_custom_apis():
        ident = str(item.get("id") or "")
        short = str(item.get("short") or ident)
        if not ident:
            continue
        out.append(
            _openai_compat_spec(
                ident, short, bool(item.get("thinking")), str(item.get("model") or "")
            )
        )
    return out


def list_backends() -> list:
    builtin = [
        {
            "id": "deepseek",
            "title": "DeepSeek V4.1 Flash（中国开放 API · deepseek-flash）",
            "short": "DeepSeek",
            "label": "DeepSeek V4.1 Flash",
            "model": "deepseek-flash",
            "program": system_python(),
            "args": ["-u", str(PLUGIN_PYTHON / "deepseek_acp.py")],
            "cwd": workspace_cwd(),
            "mcp": False,
            "thinking": True,
        },
        {
            "id": "stub",
            "title": "本地 stub（离线初版）",
            "short": "本地 stub",
            "label": "本地 stub",
            "program": system_python(),
            "args": ["-u", str(PLUGIN_PYTHON / "stub_acp.py")],
            "cwd": workspace_cwd(),
            "mcp": False,
            "thinking": False,
        },
        {
            "id": "qwen",
            "title": "千问 本地（Ollama qwen2.5vl:3b / CPU）",
            "short": "千问 本地",
            "label": "千问 qwen2.5vl:3b",
            "model": "qwen2.5vl:3b",
            "program": system_python(),
            "args": ["-u", str(PLUGIN_PYTHON / "qwen_acp.py")],
            "cwd": workspace_cwd(),
            "mcp": False,
            "thinking": False,
        },
        {
            "id": "agy",
            "title": "agy acp（Antigravity）",
            "short": "Antigravity",
            "label": "Antigravity",
            "program": agy_path(),
            "args": ["acp", "--stdio"],
            "cwd": workspace_cwd(),
            "mcp": True,
            "thinking": False,
        },
    ]
    return builtin + custom_backend_specs()


def backend_supports_thinking(spec: dict) -> bool:
    if not spec:
        return False
    if spec.get("thinking") is True:
        return True
    ident = str(spec.get("id") or "")
    return ident == "deepseek" or ident.startswith("custom_") and bool(spec.get("thinking"))


def default_backend_index() -> int:
    for i, spec in enumerate(list_backends()):
        if spec.get("id") == "deepseek":
            return i
    return 0


def model_display_name(spec=None, backend_id: str = "", api_model: str = "") -> str:
    spec = spec if isinstance(spec, dict) else {}
    label = str(spec.get("label") or "").strip()
    if label:
        return label
    model = str(spec.get("model") or api_model or "").strip()
    if model in KNOWN_MODEL_LABELS:
        return KNOWN_MODEL_LABELS[model]
    ident = str(spec.get("id") or backend_id or "")
    if ident == "deepseek":
        return "DeepSeek V4.1 Flash"
    if ident == "qwen":
        return "千问 qwen2.5vl:3b"
    short = str(spec.get("short") or ident or "AI").strip()
    if model and model.lower() not in short.lower():
        return "%s · %s" % (short, model)
    return short or "AI"


def format_clock(when=None) -> str:
    dt = when if isinstance(when, datetime) else datetime.now()
    return dt.strftime("%H:%M")


def format_elapsed(seconds) -> str:
    try:
        total = int(round(max(0.0, float(seconds or 0))))
    except (TypeError, ValueError):
        total = 0
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return "%d小时%d分%02d秒" % (hours, mins, secs)
    return "%d分%02d秒" % (mins, secs)


def format_token_count(usage) -> str:
    n = 0
    if isinstance(usage, dict):
        for key in ("usedTokens", "total_tokens", "used", "total"):
            try:
                n = int(usage.get(key) or 0)
            except (TypeError, ValueError):
                n = 0
            if n > 0:
                break
        if n <= 0:
            try:
                n = int(usage.get("promptTokens") or usage.get("prompt_tokens") or 0) + int(
                    usage.get("completionTokens") or usage.get("completion_tokens") or 0
                )
            except (TypeError, ValueError):
                n = 0
    else:
        try:
            n = int(usage or 0)
        except (TypeError, ValueError):
            n = 0
    if n <= 0:
        return ""
    return "%d token" % n


def format_turn_footer(ended, elapsed, model="", tokens="") -> str:
    clock = str(ended or "").strip()
    dur = str(elapsed or "").strip()
    name = str(model or "").strip()
    tok = str(tokens or "").strip()
    bits = [bit for bit in (name, clock, ("用时 %s" % dur) if dur else "", tok) if bit]
    return " · ".join(bits)
