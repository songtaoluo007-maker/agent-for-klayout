"""Access mode decisions and config persistence (no API key echo)."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from access_policy import (  # noqa: E402
    DECISION_ASK,
    DECISION_AUTO,
    DECISION_DENY,
    decide,
    load_access_mode,
    load_loop_mode,
    load_thinking,
    load_custom_apis,
    load_thinking_effort,
    mode_label,
    normalize_effort,
    normalize_loop_mode,
    normalize_mode,
    save_access_mode,
    save_custom_api,
    save_loop_mode,
    save_thinking,
    save_thinking_effort,
)


def test_normalize_and_labels():
    assert normalize_mode("完全本地访问") == "local"
    assert normalize_mode("审批") == "approve"
    assert normalize_mode("安全访问") == "secure"
    assert normalize_mode("") == "approve"
    assert mode_label("local") == "完全本地访问"


def test_decisions():
    assert decide("local", "project") == DECISION_AUTO
    assert decide("local", "info") == DECISION_AUTO
    assert decide("local", "zoom") == DECISION_AUTO
    assert decide("local", "highlight") == DECISION_AUTO
    assert decide("local", "selection") == DECISION_AUTO
    assert decide("local", "undo") == DECISION_AUTO
    assert decide("local", "see") == DECISION_AUTO
    assert decide("local", "replicate") == DECISION_AUTO
    assert decide("local", "web") == DECISION_AUTO
    assert decide("local", "draw_box") == DECISION_AUTO
    assert decide("local", "draw_polygon") == DECISION_AUTO
    assert decide("local", "save_gds") == DECISION_AUTO
    assert decide("local", "instance_write") == DECISION_AUTO
    assert decide("local", "transform") == DECISION_AUTO
    assert decide("approve", "see") == DECISION_ASK
    assert decide("approve", "draw_box") == DECISION_ASK
    assert decide("approve", "save_gds") == DECISION_ASK
    assert decide("approve", "instance_write") == DECISION_ASK
    assert decide("approve", "project") == DECISION_ASK
    assert decide("approve", "web") == DECISION_ASK
    assert decide("secure", "project") == DECISION_ASK
    assert decide("secure", "info") == DECISION_ASK
    assert decide("secure", "see") == DECISION_DENY
    assert decide("secure", "replicate") == DECISION_DENY
    assert decide("secure", "web") == DECISION_DENY
    assert decide("secure", "undo") == DECISION_ASK


def test_save_roundtrip_preserves_other_keys(tmp_path: Path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"api_key": "secret-not-for-repo", "model": "deepseek-flash"}), encoding="utf-8")
    save_access_mode("local", path=cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["access_mode"] == "local"
    assert data["api_key"] == "secret-not-for-repo"
    assert data["model"] == "deepseek-flash"
    assert load_access_mode(cfg) == "local"
    save_thinking(True, path=cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["thinking"] is True
    assert data["api_key"] == "secret-not-for-repo"
    assert load_thinking(cfg) is True
    save_thinking(False, path=cfg)
    assert load_thinking(cfg) is False
    assert json.loads(cfg.read_text(encoding="utf-8"))["api_key"] == "secret-not-for-repo"
    save_thinking_effort("最强", path=cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["thinking_effort"] == "max"
    assert data["thinking"] is True
    assert data["api_key"] == "secret-not-for-repo"
    assert load_thinking_effort(cfg) == "max"
    assert normalize_effort("思考低") == "low"
    assert normalize_effort("high") == "high"
    ident = save_custom_api(
        {
            "short": "演示接口",
            "base_url": "https://api.example.com/v1",
            "model": "demo-model",
            "api_key": "secret-not-for-repo",
            "thinking": False,
        },
        path=cfg,
    )
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["api_key"] == "secret-not-for-repo"
    rows = load_custom_apis(cfg)
    assert rows and rows[0]["id"] == ident
    assert rows[0]["model"] == "demo-model"
    assert rows[0]["api_key"] == "secret-not-for-repo"
    assert rows[0]["thinking"] is False


def test_loop_mode_default_v1_env_invalid_and_save(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AGENT_CHANNEL_LOOP", raising=False)
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    cfg = tmp_path / "config.json"
    assert load_loop_mode(cfg) == "v1"
    assert normalize_loop_mode("") == "v1"
    assert normalize_loop_mode("V2") == "v2"
    cfg.write_text(
        json.dumps({"loop_mode": "v2", "api_key": "secret-not-for-repo", "model": "deepseek-flash"}),
        encoding="utf-8",
    )
    assert load_loop_mode(cfg) == "v2"
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "V1")
    assert load_loop_mode(cfg) == "v1"
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    assert load_loop_mode(cfg) == "v2"
    monkeypatch.delenv("AGENT_CHANNEL_LOOP", raising=False)
    cfg.write_text(
        json.dumps({"loop_mode": "nope", "api_key": "secret-not-for-repo"}),
        encoding="utf-8",
    )
    assert load_loop_mode(cfg) == "v1"
    cfg.write_text(
        json.dumps({"loop_mode": "", "api_key": "secret-not-for-repo"}),
        encoding="utf-8",
    )
    assert load_loop_mode(cfg) == "v1"
    cfg.write_text(
        json.dumps({"api_key": "secret-not-for-repo", "model": "deepseek-flash"}),
        encoding="utf-8",
    )
    save_loop_mode("v2", path=cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["loop_mode"] == "v2"
    assert data["api_key"] == "secret-not-for-repo"
    assert data["model"] == "deepseek-flash"
    save_loop_mode("bogus", path=cfg)
    assert json.loads(cfg.read_text(encoding="utf-8"))["loop_mode"] == "v1"
    assert json.loads(cfg.read_text(encoding="utf-8"))["api_key"] == "secret-not-for-repo"


def test_loop_mode_profile_defaults_env_wins(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AGENT_CHANNEL_LOOP", raising=False)
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    cfg = tmp_path / "config.json"
    assert load_loop_mode(cfg) == "v1"
    assert load_loop_mode(cfg, profile=None) == "v1"
    assert load_loop_mode(cfg, profile="qwen") == "v1"
    assert load_loop_mode(cfg, profile="stub") == "v1"
    assert load_loop_mode(cfg, profile="agy") == "v1"
    assert load_loop_mode(cfg, profile="custom_ab12cd") == "v1"
    assert load_loop_mode(cfg, profile="deepseek") == "v2"
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v1")
    assert load_loop_mode(cfg, profile="deepseek") == "v1"
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    assert load_loop_mode(cfg, profile="qwen") == "v2"
    monkeypatch.delenv("AGENT_CHANNEL_LOOP", raising=False)
    cfg.write_text(json.dumps({"loop_mode": "v1"}), encoding="utf-8")
    assert load_loop_mode(cfg, profile="deepseek") == "v1"
    cfg.write_text(json.dumps({"loop_mode": "v2"}), encoding="utf-8")
    assert load_loop_mode(cfg, profile="custom_ab12cd") == "v2"


def test_grain_version_is_051():
    tree = ET.parse(ROOT / "plugin" / "grain.xml")
    assert tree.getroot().findtext("version") == "0.5.10"


if __name__ == "__main__":
    test_normalize_and_labels()
    test_decisions()
    test_save_roundtrip_preserves_other_keys(Path(__file__).resolve().parents[1] / "out" / "_access_cfg")
    print("ok")
