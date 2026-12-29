"""Resolve Agent subprocess commands for KLayout Vertical Agent v3."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import shutil

KNOWN_MODEL_LABELS = {
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-flash-vision-exp": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
    "deepseek-reasoner": "DeepSeek Reasoner",
    "qwen2.5vl:3b": "千问 qwen2.5vl:3b",
}

PLUGIN_PYTHON = Path(__file__).resolve().parent.parent
GRAIN_ROOT = PLUGIN_PYTHON.parent
REPO_CANDIDATE = GRAIN_ROOT.parent
ACP_SERVER_SCRIPT = PLUGIN_PYTHON / "agent_core" / "acp_server.py"


def _is_windows_store_stub(exe_path: str) -> bool:
    p = str(exe_path or "").replace("/", "\\").lower()
    return "\\microsoft\\windowsapps\\" in p


def system_python() -> str:
    """Find a real system Python 3.10+ across Windows, Linux, and macOS (skipping WindowsApps stubs)."""
    override = (os.environ.get("AGENT_CHANNEL_PYTHON") or "").strip()
    if override and Path(override).exists():
        return override

    if os.name == "nt":
        for name in ("python", "python3"):
            found = shutil.which(name)
            if found and not _is_windows_store_stub(found):
                return found
        roots = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python",
            Path("C:/"),
            Path("C:/Program Files"),
        ]
        for root in roots:
            if not str(root).strip() or not root.is_dir():
                continue
            for ver in ("Python313", "Python312", "Python311", "Python310"):
                cand = root / ver / "python.exe"
                if cand.is_file():
                    return str(cand)
        return "python"

    # Linux / macOS: prefer python3 / versioned python3.x before bare python
    for name in ("python3", "python3.12", "python3.11", "python3.10", "python"):
        found = shutil.which(name)
        if found:
            return found
    return "python3"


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
    label = KNOWN_MODEL_LABELS.get(model) or (("%s · %s" % (short, model)) if model else short)
    return {
        "id": ident,
        "title": short,
        "short": short,
        "label": label,
        "model": model,
        "program": system_python(),
        "args": ["-u", str(ACP_SERVER_SCRIPT)],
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


_TEXT_ONLY_MODEL_HINTS = ("deepseek-chat", "deepseek-reasoner", "deepseek-r1", "deepseek-coder")


def _is_loopback_url(url: str) -> bool:
    u = str(url or "").strip().lower()
    return any(u.startswith(p) for p in ("http://127.0.0.1", "http://localhost", "http://[::1]", "https://127.0.0.1", "https://localhost"))


def _looks_text_only_model(model: str) -> bool:
    m = str(model or "").strip().lower()
    if not m:
        return False
    if any(k in m for k in ("vl", "vision", "gemini", "gpt-4o", "gpt-4.1", "claude-3", "claude-4", "omni", "pixtral")):
        return False
    return any(h in m for h in _TEXT_ONLY_MODEL_HINTS)


def list_vision_critic_profiles() -> list:
    """Dynamically list eligible Vision Critic profiles (local Ollama + user's OpenAI-compat vision APIs).

    Excludes known text-only models (e.g. deepseek-chat/reasoner) so users never trigger 400 image errors.
    """
    out = [
        {"id": "", "label": "跟随主模型（不单独路由）", "local_only": False},
        {"id": "ollama", "label": "本地 Ollama 千问视觉（qwen2.5vl · 离线 · 安全模式可用）", "local_only": True},
    ]
    try:
        from access_policy import load_custom_apis
    except Exception:
        return out
    for item in load_custom_apis():
        ident = str(item.get("id") or "").strip()
        short = str(item.get("short") or ident).strip()
        model = str(item.get("model") or "").strip()
        base_url = str(item.get("base_url") or "").strip()
        if not ident or _looks_text_only_model(model):
            continue
        is_local = _is_loopback_url(base_url)
        tag = "本地离线 · 安全模式可用" if is_local else "需出网 · 安全模式禁用"
        out.append(
            {
                "id": ident,
                "label": "%s · %s（%s）" % (short, model or ident, tag),
                "local_only": is_local,
                "model": model,
            }
        )
    return out


def list_backends() -> list:
    builtin = [
        {
            "id": "deepseek",
            "title": "DeepSeek V4.1 Flash（流式 + 思考）",
            "short": "DeepSeek",
            "label": "DeepSeek V4.1 Flash",
            "model": "deepseek-flash",
            "program": system_python(),
            "args": ["-u", str(ACP_SERVER_SCRIPT)],
            "cwd": workspace_cwd(),
            "mcp": False,
            "thinking": True,
            "env": {"AGENT_CHANNEL_API_PROFILE": "deepseek"},
        },
        {
            "id": "qwen",
            "title": "千问 本地（Ollama qwen2.5vl:3b）",
            "short": "千问 本地",
            "label": "千问 qwen2.5vl:3b",
            "model": "qwen2.5vl:3b",
            "program": system_python(),
            "args": ["-u", str(ACP_SERVER_SCRIPT), "--ollama"],
            "cwd": workspace_cwd(),
            "mcp": False,
            "thinking": False,
        },
        {
            "id": "agy",
            "title": "Antigravity（agy acp + 全量 KLayout MCP）",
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
    return ident == "deepseek" or (ident.startswith("custom_") and bool(spec.get("thinking")))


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
        total = max(0.0, float(seconds or 0))
    except (TypeError, ValueError):
        total = 0.0
    if total < 10.0:
        return "%.1fs" % total
    whole = int(round(total))
    mins, secs = divmod(whole, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return "%d小时%d分%02d秒" % (hours, mins, secs)
    if mins:
        return "%d分%02d秒" % (mins, secs)
    return "%ds" % secs


def format_token_count(usage) -> str:
    n = 0
    cached = 0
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
        try:
            cached = int(usage.get("cachedTokens") or usage.get("prompt_cache_hit_tokens") or 0)
        except (TypeError, ValueError):
            cached = 0
    else:
        try:
            n = int(usage or 0)
        except (TypeError, ValueError):
            n = 0
    if n <= 0:
        return ""
    if cached > 0:
        return "%d tok (缓存 %d)" % (n, cached)
    return "%d tok" % n


def format_turn_footer(ended, elapsed, model="", tokens="") -> str:
    clock = str(ended or "").strip()
    dur = str(elapsed or "").strip()
    name = str(model or "").strip()
    tok = str(tokens or "").strip()
    bits = [bit for bit in (name, clock, dur, tok) if bit]
    return " · ".join(bits)
