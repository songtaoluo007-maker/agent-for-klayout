"""Resolve Agent subprocess commands. The dock never embeds a model."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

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


def list_backends() -> list:
    return [
        {
            "id": "stub",
            "title": "本地 stub（离线初版）",
            "program": system_python(),
            "args": ["-u", str(PLUGIN_PYTHON / "stub_acp.py")],
            "cwd": workspace_cwd(),
            "mcp": False,
        },
        {
            "id": "agy",
            "title": "agy acp（Antigravity）",
            "program": agy_path(),
            "args": ["acp", "--stdio"],
            "cwd": workspace_cwd(),
            "mcp": True,
        },
    ]
