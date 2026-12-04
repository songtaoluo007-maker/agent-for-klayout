"""Sandbox tests for project_files (no shell, no GDS bytes)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"
GDS = Path(r"C:\Users\Administrator\Documents\klayout-panel\samples\00_new.gds")
PANEL = Path(r"C:\Users\Administrator\Documents\klayout-panel")

sys.path.insert(0, str(PY_DIR))

from project_files import (  # noqa: E402
    find_project_root,
    format_attachments_for_prompt,
    inspect_project,
    list_project_files,
    load_user_attachment,
    read_project_file,
    resolve_under_root,
)


def test_root_from_00_new():
    root = find_project_root(str(GDS))
    assert root is not None
    assert root.resolve() == PANEL.resolve()


def test_lists_and_reads_readme_note():
    os.environ["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    listed = list_project_files(PANEL)
    assert any(item.startswith("说明-同层重叠修复.md") for item in listed)
    assert any(item.endswith(".py") or item.endswith("agent_repair_via_klink.py") for item in listed)
    assert not any(item.lower().endswith(".gds") for item in listed)
    payload, spoken = inspect_project(str(GDS), "读一下当前工程源码")
    assert payload.get("ok") is True
    assert payload.get("root") == "klayout-panel"
    assert "说明-同层重叠修复.md" in (payload.get("read") or [])
    assert "同一层" in spoken
    assert "不是客户给的设计规则" in spoken
    assert "视口截图不是认项目的主依据" in spoken
    assert "points_dbu" not in spoken


def test_user_import_text_not_gds():
    note = PANEL / "说明-同层重叠修复.md"
    att = load_user_attachment(str(note))
    assert att.get("ok") is True, att
    assert "同一层" in att.get("text")
    blob = format_attachments_for_prompt("导入的文件在说什么", [att])
    assert "说明-同层重叠修复.md" in blob
    assert "同一层" in blob
    assert "用户导入的附件" in blob
    bad = load_user_attachment(str(GDS))
    assert bad.get("ok") is False
    assert "二进制" in (bad.get("error") or "") or "版图" in (bad.get("error") or "")
    import tempfile

    png = Path(tempfile.gettempdir()) / "agent-channel-paste-probe.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    pic = load_user_attachment(str(png))
    assert pic.get("ok") is True, pic
    assert pic.get("kind") == "image"
    blob2 = format_attachments_for_prompt("这是什么图", [pic])
    assert "图片" in blob2
    assert pic.get("name") in blob2
    assert "多边形" not in blob2


def test_rejects_escape_and_gds():
    escaped = resolve_under_root(PANEL, "..\\..\\Windows\\System32\\drivers\\etc\\hosts")
    assert escaped is None
    abs_p = resolve_under_root(PANEL, str(PANEL.parent / "secret.txt"))
    assert abs_p is None
    name, body = read_project_file(PANEL, "samples/00_new.gds")
    assert "跳过" in body or "二进制" in body
    assert "HEADER" not in body


def _run_stub(messages, env_extra=None, timeout=12):
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    env["AGENT_CHANNEL_LAYOUT"] = str(GDS)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.Popen(
        [sys.executable, "-u", str(PY_DIR / "stub_acp.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env=env,
    )
    payload = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
    out, err = proc.communicate(payload, timeout=timeout)
    lines = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return lines, err, proc.returncode


def _handshake(prompt, access="approve"):
    return [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/new",
            "params": {"cwd": ".", "mcpServers": [], "layoutPath": str(GDS), "accessMode": access},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/prompt",
            "params": {
                "sessionId": "sess_stub_1",
                "layoutPath": str(GDS),
                "accessMode": access,
                "prompt": [{"type": "text", "text": prompt}],
            },
        },
    ]


def _agent_text(lines):
    bits = []
    for msg in lines:
        if msg.get("method") != "session/update":
            continue
        upd = (msg.get("params") or {}).get("update") or {}
        if upd.get("sessionUpdate") != "agent_message_chunk":
            continue
        content = upd.get("content") or {}
        if isinstance(content, dict):
            bits.append(content.get("text") or "")
    return "".join(bits)


def test_local_mode_reads_without_permission():
    lines, err, code = _run_stub(_handshake("读一下当前工程源码", "local"))
    assert not any(m.get("method") == "session/request_permission" for m in lines), (lines, err)
    text = _agent_text(lines)
    assert "说明-同层重叠修复.md" in text or "同一层" in text, (text, err)
    assert "data:image" not in text
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)


def test_approve_mode_asks_permission():
    proc = subprocess.Popen(
        [sys.executable, "-u", str(PY_DIR / "stub_acp.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env={**os.environ, "PYTHONUNBUFFERED": "1", "AGENT_CHANNEL_SKIP_KLINK": "1", "AGENT_CHANNEL_LAYOUT": str(GDS)},
        bufsize=1,
    )
    try:
        for msg in _handshake("读一下当前工程源码", "approve"):
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        perm = None
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("method") == "session/request_permission":
                perm = msg
                break
        assert perm is not None
        title = ((perm.get("params") or {}).get("toolCall") or {}).get("title") or ""
        assert "工程" in title, perm
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": perm["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": "reject-once"}},
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        saw = False
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 3:
                saw = True
                break
        assert saw
    finally:
        proc.kill()


def test_secure_mode_denies_web():
    lines, err, code = _run_stub(_handshake("搜索 KLayout 文档", "secure"))
    assert not any(m.get("method") == "session/request_permission" for m in lines), (lines, err)
    text = _agent_text(lines)
    assert "安全访问" in text, (text, err)
    assert "不上网" in text or "不出网" in text


if __name__ == "__main__":
    test_root_from_00_new()
    test_lists_and_reads_readme_note()
    test_user_import_text_not_gds()
    test_rejects_escape_and_gds()
    test_local_mode_reads_without_permission()
    test_approve_mode_asks_permission()
    test_secure_mode_denies_web()
    print("ok")
