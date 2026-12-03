"""KLayout host version. Warn below 0.28; never refuse to start."""

from __future__ import annotations

import re
from typing import Optional

# pya.QDockWidget / QProcess are stable here. Older builds may still run.
MIN_MAJOR = 0
MIN_MINOR = 28
PROBED = "0.30.13"

_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def parse_klayout_version(raw: object) -> Optional[tuple]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    match = _VERSION_RE.search(text)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def host_status(raw: object) -> tuple:
    parsed = parse_klayout_version(raw)
    if parsed is None:
        return "unknown", "读不到 KLayout 版本，侧栏仍会启动。"
    major, minor, patch = parsed
    label = "%d.%d.%d" % (major, minor, patch)
    if (major, minor) < (MIN_MAJOR, MIN_MINOR):
        return (
            "warn",
            "KLayout %s 低于 0.28，侧栏仍会开；部分 Qt 控件可能缺。" % label,
        )
    return "ok", "KLayout %s（0.28+ 可用，本机验证 %s）" % (label, PROBED)


def read_app_version() -> str:
    try:
        import pya
    except Exception:
        return ""
    app = None
    try:
        app = pya.Application.instance()
    except Exception:
        app = None
    objs = [app, getattr(pya, "Application", None)]
    names = ("version", "kLayoutVersion", "klayout_version")
    for obj in objs:
        if obj is None:
            continue
        for name in names:
            val = getattr(obj, name, None)
            if callable(val):
                try:
                    val = val()
                except Exception:
                    val = None
            if val:
                return str(val).strip()
    return ""


def log_host_version(raw: object = None) -> str:
    text = "" if raw is None else str(raw)
    if not text:
        text = read_app_version()
    _level, note = host_status(text)
    print("[agent-channel] " + note)
    return note
