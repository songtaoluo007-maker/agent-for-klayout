"""Sandbox tests for project_files (no shell, no GDS bytes)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import atexit
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "plugin" / "python"

_TMP_FIXTURE_ROOT = Path(tempfile.mkdtemp(prefix="klayout-panel-test-"))
atexit.register(lambda: shutil.rmtree(_TMP_FIXTURE_ROOT, ignore_errors=True))
PANEL = _TMP_FIXTURE_ROOT / "klayout-panel"
(PANEL / ".git").mkdir(parents=True, exist_ok=True)
(PANEL / "samples").mkdir(parents=True, exist_ok=True)
GDS = PANEL / "samples" / "00_new.gds"
GDS.write_bytes(b"HEADER\x00\x06\x00\x02\x02X")
(PANEL / "说明-同层重叠修复.md").write_text(
    "# 同层重叠修复说明\n\n本说明仅针对同一层重叠排查，不是客户给的设计规则。\n",
    encoding="utf-8",
)
(PANEL / "agent_repair_via_klink.py").write_text("# sample helper\n", encoding="utf-8")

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


def _run_v3_acp(messages, env_extra=None, timeout=12):
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    env["AGENT_CHANNEL_LAYOUT"] = str(GDS)
    env["AGENT_CHANNEL_DEEPSEEK_FAKE"] = "已根据工具结果整理说明。"
    if env_extra:
        env.update(env_extra)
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
    lines = []
    try:
        for msg in messages:
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                parsed = json.loads(line)
                lines.append(parsed)
                if parsed.get("id") == 3:
                    break
            except json.JSONDecodeError:
                pass
    finally:
        proc.kill()
        err = proc.stderr.read() if proc.stderr else ""
        proc.wait(timeout=3)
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
                "sessionId": "sess_v3_test",
                "layoutPath": str(GDS),
                "accessMode": access,
                "prompt": [{"type": "text", "text": prompt}],
            },
        },
    ]


def _tool_summaries(lines):
    bits = []
    for msg in lines:
        if msg.get("method") != "session/update":
            continue
        upd = (msg.get("params") or {}).get("update") or {}
        if upd.get("sessionUpdate") == "tool_call_update":
            if upd.get("summary"):
                bits.append(str(upd["summary"]))
            if upd.get("detail"):
                bits.append(str(upd["detail"]))
    return "\n".join(bits)


def test_local_mode_reads_without_permission():
    lines, err, _code = _run_v3_acp(
        _handshake("读一下当前工程源码", "local"),
        env_extra={"AGENT_CHANNEL_FAKE_TOOLS": "project_read"},
    )
    assert not any(m.get("method") == "session/request_permission" for m in lines), (lines, err)
    blob = _tool_summaries(lines)
    assert "说明-同层重叠修复.md" in blob or "klayout-panel" in blob, (blob, err)
    assert "data:image" not in blob
    assert any(m.get("id") == 3 and (m.get("result") or {}).get("stopReason") == "end_turn" for m in lines)


def test_approve_mode_asks_permission():
    proc = subprocess.Popen(
        [sys.executable, "-u", str(PY_DIR / "agent_core" / "acp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(PY_DIR),
        env={
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "AGENT_CHANNEL_SKIP_KLINK": "1",
            "AGENT_CHANNEL_LAYOUT": str(GDS),
            "AGENT_CHANNEL_DEEPSEEK_FAKE": "已拒绝。",
            "AGENT_CHANNEL_FAKE_TOOLS": "project_read",
        },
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
        proc.wait(timeout=3)


def test_secure_mode_denies_web():
    lines, err, _code = _run_v3_acp(
        _handshake("搜索 KLayout 文档", "secure"),
        env_extra={
            "AGENT_CHANNEL_FAKE_TOOLS": "web_search",
            "AGENT_CHANNEL_FAKE_TOOL_ARGS": '{"query":"KLayout"}',
        },
    )
    assert not any(m.get("method") == "session/request_permission" for m in lines), (lines, err)
    blob = _tool_summaries(lines)
    assert "安全访问" in blob, (blob, err)
    assert "不上网" in blob or "不出网" in blob


if __name__ == "__main__":
    test_root_from_00_new()
    test_lists_and_reads_readme_note()
    test_user_import_text_not_gds()
    test_rejects_escape_and_gds()
    test_local_mode_reads_without_permission()
    test_approve_mode_asks_permission()
    test_secure_mode_denies_web()
    print("ok")
