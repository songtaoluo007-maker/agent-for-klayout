"""Tests for live layout/port synchronization, turn-0 probe in approve mode, and UI CSS hygiene."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"
sys.path.insert(0, str(PY_DIR))

from agent_core.harness import AgentHarness
from agent_core.providers.base import BaseProvider, ProviderTurn, ProviderUsage
from agent_core.session_store import SessionStore
from agent_core.tools.registry import build_default_registry
from klink_bridge import klink_port, reset_klink_port_cache, set_klink_port
from project_files import list_project_files


class _CaptureProvider(BaseProvider):
    def __init__(self) -> None:
        self.seen_messages = []

    def stream_turn(self, messages, *, tools=None, effort="none", on_chunk=None, cancel_event=None):
        self.seen_messages.append(messages)
        if on_chunk:
            on_chunk("text", "已识别当前打开的版图。")
        return ProviderTurn(
            content="已识别当前打开的版图。",
            usage=ProviderUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )


def test_dynamic_klink_port_override(monkeypatch):
    reset_klink_port_cache()
    monkeypatch.setenv("AGENT_CHANNEL_KLINK_PORT", "8765")
    assert klink_port() == 8765
    set_klink_port(8766)
    assert klink_port() == 8766
    reset_klink_port_cache()
    assert klink_port() == 8765


def test_approve_mode_probes_live_layout_and_adopts_opened_file(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    gds = tmp_path / "Test_Panel_Live.gds"
    gds.write_bytes(b"")

    def fake_klink(method, params=None, timeout=20.0):
        if method == "layout.info":
            return {
                "has_view": True,
                "file": str(gds),
                "cell": "00_Panel",
                "dbu": 0.01,
                "top_cells": ["00_Panel"],
                "layers": [{"layer": 1, "datatype": 0, "name": "M1"}],
            }
        if method == "selection.get":
            return {"count": 0, "objects": []}
        return {}

    store = SessionStore("", root=tmp_path / "mem")
    provider = _CaptureProvider()
    harness = AgentHarness(
        provider=provider,
        registry=build_default_registry(),
        store=store,
        klink_call=fake_klink,
        emit_update=lambda _u: None,
        request_permission=lambda _p: "allow-once",
    )
    out = harness.run_turn("现在打开的是哪个文件？", access_mode="approve")
    assert out["stopReason"] == "end_turn"
    assert provider.seen_messages
    user_blob = str(provider.seen_messages[0][-1]["content"])
    assert "Test_Panel_Live.gds" in user_blob
    assert "00_Panel" in user_blob
    assert "dbu_um: 0.01" in user_blob
    assert Path(harness.store.layout_path).resolve() == gds.resolve()


def test_acp_server_sync_context_rebinds_layout_and_port(tmp_path):
    gds_a = tmp_path / "ChipA.gds"
    gds_b = tmp_path / "ChipB.gds"
    gds_a.write_bytes(b"")
    gds_b.write_bytes(b"")

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    env["AGENT_CHANNEL_HOME"] = str(tmp_path / "home")
    proc = subprocess.Popen(
        [sys.executable, "-u", str(PY_DIR / "agent_core" / "acp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env=env,
        bufsize=1,
    )
    try:
        frames = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"layoutPath": ""}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/sync_context",
                "params": {"layoutPath": str(gds_a), "klinkPort": "8766"},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "session/sync_context",
                "params": {"layoutPath": str(gds_b), "klinkPort": "8766"},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "session/sync_context",
                "params": {"layoutPath": ""},
            },
        ]
        replies = {}
        for frame in frames:
            proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            resp = json.loads(proc.stdout.readline())
            replies[resp["id"]] = resp["result"]
        assert Path(replies[3]["layoutPath"]).resolve() == gds_a.resolve()
        assert Path(replies[4]["layoutPath"]).resolve() == gds_b.resolve()
        assert replies[4]["projectId"] != replies[3]["projectId"]
        assert replies[5]["layoutPath"] == "unsaved"
        assert replies[5]["projectId"] != replies[4]["projectId"]
    finally:
        proc.kill()
        proc.wait(timeout=3)


def test_generic_and_unorganized_dirs_filter_unrelated_and_sensitive_files(tmp_path):
    from project_files import read_project_file

    for name in ("Downloads", "MiscClutter"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "github-recovery-codes.txt").write_text("secret", encoding="utf-8")
        (folder / "desktop.ini").write_text("[.ShellClassInfo]", encoding="utf-8")
        (folder / "游戏设计交接文档.md").write_text("game design", encoding="utf-8")
        (folder / "report_2026.csv").write_text("a,b\n1,2", encoding="utf-8")
        (folder / "Test_Panel_notes.md").write_text("panel doc", encoding="utf-8")
        (folder / "layermap.txt").write_text("1/0 M1", encoding="utf-8")

        listed = list_project_files(folder, gds_stem="Test_Panel")
        assert "Test_Panel_notes.md" in listed
        assert "layermap.txt" in listed
        assert "github-recovery-codes.txt" not in listed
        assert "desktop.ini" not in listed
        assert "游戏设计交接文档.md" not in listed
        assert "report_2026.csv" not in listed

        _n, body = read_project_file(folder, "github-recovery-codes.txt")
        assert "拒绝" in body
        _n2, body2 = read_project_file(folder, "desktop.ini")
        assert "拒绝" in body2


def test_timeline_qss_never_uses_unscoped_qframe_selector():
    src = (PY_DIR / "agent_channel" / "ui" / "timeline.py").read_text(encoding="utf-8")
    # Unscoped `QFrame {` cascades borders onto child QLabels (QLabel inherits QFrame).
    assert not re.search(r'"QFrame\s*\{', src), "Found unscoped QFrame stylesheet selector in timeline.py!"
