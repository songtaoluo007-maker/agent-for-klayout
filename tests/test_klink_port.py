"""A second KLayout window must not be queried through port 8765."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from klink_bridge import call_klink, klink_port, reset_klink_port_cache  # noqa: E402
from memory_store import MemoryStore  # noqa: E402


def _session(path: Path, port: int, layout: str, last_seen: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "session_id": path.stem,
                "rpc_port": port,
                "layout_path": layout,
                "last_seen": last_seen,
            }
        ),
        encoding="utf-8",
    )


def test_explicit_port_wins(monkeypatch):
    reset_klink_port_cache()
    monkeypatch.setenv("AGENT_CHANNEL_KLINK_PORT", "8767")
    assert klink_port() == 8767


def test_layout_picks_its_own_window(monkeypatch, tmp_path):
    reset_klink_port_cache()
    monkeypatch.delenv("AGENT_CHANNEL_KLINK_PORT", raising=False)
    root = tmp_path / "registry"
    now = time.time()
    panel = tmp_path / "Test_Panel_20250603_AI.gds"
    old = tmp_path / "00_new.gds"
    _session(root / "sessions" / "klayout-8765.json", 8765, str(old), now)
    _session(root / "sessions" / "klayout-8767.json", 8767, str(panel), now)
    _session(root / "sessions" / "klayout-8766.json", 8766, str(tmp_path / "dead.gds"), now - 3600)
    monkeypatch.setenv("KLINK_REGISTRY_ROOT", str(root))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(panel))
    assert klink_port() == 8767
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(old))
    assert klink_port() == 8767


def test_stale_session_is_not_a_match(monkeypatch, tmp_path):
    reset_klink_port_cache()
    monkeypatch.delenv("AGENT_CHANNEL_KLINK_PORT", raising=False)
    root = tmp_path / "registry"
    dead = tmp_path / "dead.gds"
    _session(root / "sessions" / "klayout-8766.json", 8766, str(dead), time.time() - 3600)
    monkeypatch.setenv("KLINK_REGISTRY_ROOT", str(root))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(dead))
    assert klink_port() == 8765


def test_unmatched_layout_does_not_stick(monkeypatch, tmp_path):
    reset_klink_port_cache()
    monkeypatch.delenv("AGENT_CHANNEL_KLINK_PORT", raising=False)
    root = tmp_path / "registry"
    panel = tmp_path / "Test_Panel_20250603_AI.gds"
    _session(root / "sessions" / "klayout-8767.json", 8767, str(panel), time.time())
    monkeypatch.setenv("KLINK_REGISTRY_ROOT", str(root))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "missing.gds"))
    assert klink_port() == 8765
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(panel))
    assert klink_port() == 8767


def test_call_klink_dials_that_port(monkeypatch):
    reset_klink_port_cache()
    monkeypatch.setenv("AGENT_CHANNEL_KLINK_PORT", "8767")
    seen = {}

    class Fake:
        def __init__(self, port=8765, **_kwargs):
            seen["port"] = port

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def call(self, method, params, timeout=20.0):
            seen["method"] = method
            seen["timeout"] = timeout
            return {"ok": True}

    monkeypatch.setattr("klink.KLinkClient", Fake)
    assert call_klink("layout.info", {"verbosity": "summary"}, timeout=4.0) == {"ok": True}
    assert seen == {"port": 8767, "method": "layout.info", "timeout": 4.0}


def test_foreign_info_does_not_replace_this_file(tmp_path):
    panel = tmp_path / "Test_Panel_20250603_AI.gds"
    panel.write_bytes(b"")
    other = tmp_path / "00_new.gds"
    store = MemoryStore(str(panel), root=tmp_path / "mem")
    store.set_digest(
        {
            "has_view": True,
            "cell": "00_Panel",
            "file": panel.name,
            "n_layers": 1,
            "n_top": 1,
            "layers": ["1/0"],
        }
    )
    nxt = store.apply_info(
        {
            "has_view": True,
            "file": str(other),
            "cell": "00_new",
            "layers": [{"layer": 2, "datatype": 0}],
            "top_cells": ["00_new"],
        }
    )
    assert nxt is store
    assert nxt.load_digest()["cell"] == "00_Panel"
    blob = "\n".join(item["content"] for item in nxt.assemble_messages("SYS", "现在打开的是哪张图"))
    assert panel.name in blob
    assert "00_new.gds" not in blob


def test_poisoned_digest_is_not_injected(tmp_path):
    panel = tmp_path / "Test_Panel_20250603_AI.gds"
    store = MemoryStore(str(panel), root=tmp_path / "mem")
    store.set_digest(
        {
            "has_view": True,
            "cell": "00_new",
            "file": "00_new.gds",
            "n_layers": 8,
            "n_top": 1,
            "layers": ["2/0"],
        }
    )
    blob = "\n".join(item["content"] for item in store.assemble_messages("SYS", "当前文件"))
    assert "【当前版图摘要】" not in blob
    assert "00_new.gds" not in blob
