"""v5.1 External-Team GA test suite:
- Environment Doctor 6-point diagnostics & secure-mode zero-egress guarantee
- Strictly anonymized Support Bundle export (zero keys, zero memory/coords/home paths)
- Team Tech Pack single-tech key-free export & idempotent merge import
- Project-local `.klayout-agent/` team baseline (respecting generic dir guardrails)
- Selection context enrichment (layer_index -> physical layer name + union bbox)
- Physical multi-layer connectivity & open/short tracer (`net_trace`, incl. L-bend path accuracy)
- External-team proxy hygiene (no hardcoded personal Clash proxy) & installer/QSS checks
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_PYTHON = REPO_ROOT / "plugin" / "python"
if str(PLUGIN_PYTHON) not in sys.path:
    sys.path.insert(0, str(PLUGIN_PYTHON))

from agent_core.diagnostics import anonymize_text, export_support_bundle, run_environment_doctor
from agent_core.memory.schema import (
    KIND_LESSON,
    KIND_LEXICON,
    SCOPE_GLOBAL,
    SCOPE_PROJECT,
    SCOPE_TECH,
    STATE_CANDIDATE,
    STATE_CONFIRMED,
)
from agent_core.memory.store import MemoryStore, load_project_team_baseline
from agent_core.tools.observe import summarize_selection
from agent_core.tools.registry import ToolContext, build_default_registry


# ---------------------------------------------------------------------------
# 1. Environment Doctor & Anonymized Support Bundle
# ---------------------------------------------------------------------------


def test_doctor_detects_readonly_missing_key_and_respects_secure_mode(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.delenv("AGENT_CHANNEL_SKIP_KLINK", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Isolate from machine's Windows Credential Manager / real keyring
    import agent_core.diagnostics as diag_mod

    monkeypatch.setattr(
        diag_mod,
        "load_provider_settings",
        lambda prof: {"api_key": "", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    )

    # Plant a valid key for secure-mode check in second call, first call has NO key
    ms = MemoryStore(tmp_path)

    def _fake_klink(method, params=None, timeout=5.0):
        if method == "layout.info":
            return {"has_view": True, "file": "", "cell": "TOP", "dbu": 0.001}
        return {}

    rep = run_environment_doctor(
        edit_mode=False,
        klink_port="8765",
        klink_call=_fake_klink,
        provider_kind="openai_compat",
        profile="deepseek",
        access_mode="approve",
        memory_store=ms,
        probe_network=False,
    )
    assert rep["ok"] is True
    assert rep["overall"] == "fail"
    by_id = {c["id"]: c for c in rep["checks"]}
    assert by_id["edit_mode"]["status"] == "fail"
    assert "-e" in by_id["edit_mode"]["fix_cmd"]
    assert by_id["klink_bridge"]["status"] == "ok"
    assert by_id["llm_backend"]["status"] == "fail"

    # Secure mode with configured key MUST NOT call urllib.request.urlopen!
    monkeypatch.setattr(
        diag_mod,
        "load_provider_settings",
        lambda prof: {
            "api_key": "sk-SECURETEST1234567890ABCDEF",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-chat",
        },
    )

    def _forbid_network(*args, **kwargs):
        raise AssertionError("secure mode must never send outbound network probe!")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)
    rep_sec = run_environment_doctor(
        edit_mode=True,
        klink_port="8765",
        klink_call=_fake_klink,
        provider_kind="openai_compat",
        profile="deepseek",
        access_mode="secure",
        memory_store=ms,
        probe_network=True,
    )
    by_id_sec = {c["id"]: c for c in rep_sec["checks"]}
    assert by_id_sec["edit_mode"]["status"] == "ok"
    assert by_id_sec["llm_backend"]["status"] == "ok"
    assert "sk-SECURETEST" not in json.dumps(rep_sec, ensure_ascii=False)


def test_support_bundle_strictly_redacts_secrets_paths_and_private_memories(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    ms = MemoryStore(tmp_path)
    (tmp_path / "config.json").write_text(
        json.dumps({"api_key": "sk-MYPRIVATEKEY999999999999"}),
        encoding="utf-8",
    )
    ms.upsert_entry(
        kind=KIND_LEXICON,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="绝密内部代号",
        content="客户绝密工艺 99/9 内部机密",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    home_str = str(Path.home())
    fake_errors = [
        f"Authorization: Bearer tok_super_secret_987654321 at {home_str}\\secret_chip.gds",
        "Key leak sk-ANOTHERSECRET1234567890 in traceback",
    ]
    bundle = tmp_path / "support.zip"
    res = export_support_bundle(
        bundle,
        doctor_report={"ok": True, "api_key": "sk-SHOULDBEREDACTED12345678", "detail": home_str},
        recent_errors=fake_errors,
        memory_store=ms,
        access_mode="approve",
    )
    assert res["ok"] is True
    assert bundle.is_file()

    with zipfile.ZipFile(bundle, "r") as zf:
        names = set(zf.namelist())
        assert {"README.txt", "runtime_meta.json", "doctor_report.json", "storage_summary.json", "recent_errors.txt"} <= names
        assert not any("config.json" in n.lower() for n in names)
        for name in names:
            body = zf.read(name).decode("utf-8", errors="ignore")
            assert "sk-MYPRIVATEKEY" not in body
            assert "sk-ANOTHERSECRET" not in body
            assert "sk-SHOULDBEREDACTED" not in body
            assert "tok_super_secret" not in body
            assert "绝密内部代号" not in body
            assert "客户绝密工艺" not in body
            assert home_str not in body


# ---------------------------------------------------------------------------
# 2. Team Tech Pack Sharing & Project `.klayout-agent/` Baseline
# ---------------------------------------------------------------------------


def test_team_tech_pack_single_tech_export_and_idempotent_import(tmp_path: Path):
    src_root = tmp_path / "lead_home"
    dst_root = tmp_path / "member_home"
    ms_src = MemoryStore(src_root)

    # Plant secrets, global memory, project memory, and two different techs
    (src_root / "config.json").write_text(json.dumps({"api_key": "sk-TEAMLEADSECRET999999999"}), encoding="utf-8")
    ms_src.upsert_entry(
        kind=KIND_LEXICON,
        scope=SCOPE_GLOBAL,
        scope_id="global",
        title="个人私密习惯",
        content="不要发给团队",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    ms_src.upsert_entry(
        kind=KIND_LESSON,
        scope=SCOPE_PROJECT,
        scope_id="proj_secret",
        title="单图笔记",
        content="机密芯片位置",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    t1 = ms_src.register_tech_context({"dbu": 0.001, "layers": ["11/0", "12/0", "13/0"]})["tech_id"]
    ms_src.rename_tech_label(t1, "6代显示面板产线")
    ms_src.save_tech_ingest(
        t1,
        {
            "sources": ["C:/Users/SecretLead/pdk/panel.lyp"],
            "layers": {"11/0": {"name": "M1"}, "12/0": {"name": "VIA1"}, "13/0": {"name": "M2"}},
            "rules": [{"id": "M1_W", "kind": "min_width", "value_um": 3.0}],
            "layer_count": 3,
            "rule_count": 1,
        },
    )
    ms_src.upsert_entry(
        kind=KIND_LESSON,
        scope=SCOPE_TECH,
        scope_id=t1,
        title="M1 过孔包边规范",
        content="VIA1 必须被 M1 四周包边至少 2.0 µm",
        tags=["M1", "VIA1"],
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )
    # Candidate (unconfirmed) should NOT be exported into team pack
    ms_src.upsert_entry(
        kind=KIND_LESSON,
        scope=SCOPE_TECH,
        scope_id=t1,
        title="未确认草稿",
        content="尚未复核的猜测",
        provenance="ask_user",
        initial_state=STATE_CANDIDATE,
    )
    ms_src.save_skill_markdown(
        scope=SCOPE_TECH,
        scope_id=t1,
        slug="panel_pad_ring",
        title="产线标准焊盘环",
        markdown_body="# 步骤\n1. 画 M1 焊盘\n2. 加护环",
    )

    # Unrelated tech t2 must NOT leak into t1 pack
    t2 = ms_src.register_tech_context({"dbu": 0.005, "layers": ["88/0", "89/0"]})["tech_id"]
    ms_src.upsert_entry(
        kind=KIND_LESSON,
        scope=SCOPE_TECH,
        scope_id=t2,
        title="其他工艺规则",
        content="仅属于另一产线",
        provenance="user_stated",
        initial_state=STATE_CONFIRMED,
    )

    pack_zip = tmp_path / "panel_team_pack.zip"
    exp = ms_src.export_team_tech_pack(t1, pack_zip)
    assert exp["ok"] is True
    assert exp["entries"] == 1
    assert exp["skills"] == 1
    assert exp["has_tech_ingest"] is True

    with zipfile.ZipFile(pack_zip, "r") as zf:
        raw_all = "\n".join(zf.read(n).decode("utf-8", errors="ignore") for n in zf.namelist())
        assert "sk-TEAMLEADSECRET" not in raw_all
        assert "个人私密习惯" not in raw_all
        assert "单图笔记" not in raw_all
        assert "未确认草稿" not in raw_all
        assert "其他工艺规则" not in raw_all
        assert "SecretLead" not in raw_all  # absolute path stripped to basename `panel.lyp`
        assert "panel.lyp" in raw_all

    # Import twice into fresh team member home -> must be idempotent!
    ms_dst = MemoryStore(dst_root)
    imp1 = ms_dst.import_team_tech_pack(pack_zip)
    imp2 = ms_dst.import_team_tech_pack(pack_zip)
    assert imp1["ok"] is True and imp1["imported_entries"] == 1 and imp1["imported_skills"] == 1
    assert imp2["ok"] is True

    entries_dst = ms_dst.list_entries(scope=SCOPE_TECH, scope_id=t1)
    assert len(entries_dst) == 1
    assert entries_dst[0].provenance == "team_pack"
    assert entries_dst[0].title == "M1 过孔包边规范"
    assert (ms_dst.load_tech_ingest(t1) or {}).get("layer_count") == 3
    skills_dst = ms_dst.list_custom_skills(tech_id=t1)
    assert any(s["slug"] == "panel_pad_ring" for s in skills_dst)


def test_project_team_baseline_loads_in_real_project_and_skips_downloads(tmp_path: Path):
    proj = tmp_path / "my_panel_project"
    (proj / ".klayout-agent").mkdir(parents=True)
    gds = proj / "chip.gds"
    gds.write_bytes(b"")
    (proj / ".klayout-agent" / "team_pack.json").write_text(
        json.dumps({"label": "面板二组基线", "rules": [{"title": "禁止使用 99/0", "content": "99/0 保留给掩模标识"}]}),
        encoding="utf-8",
    )
    (proj / ".klayout-agent" / "team_rules.md").write_text(
        "# 团队规范\n- 所有焊盘子单元以 PAD_ 命名\n",
        encoding="utf-8",
    )
    tb = load_project_team_baseline(str(gds))
    assert "面板二组基线" in tb["summary"]
    assert "禁止使用 99/0" in tb["summary"]
    assert "PAD_" in tb["summary"]

    # Generic Downloads folder must be strictly ignored
    dl = tmp_path / "Downloads"
    (dl / ".klayout-agent").mkdir(parents=True)
    (dl / ".klayout-agent" / "team_rules.md").write_text("- should not load\n", encoding="utf-8")
    dl_gds = dl / "random.gds"
    dl_gds.write_bytes(b"")
    tb_dl = load_project_team_baseline(str(dl_gds))
    assert tb_dl["summary"] == ""


# ---------------------------------------------------------------------------
# 3. Selection Context Enrichment
# ---------------------------------------------------------------------------


def test_summarize_selection_resolves_layer_index_and_physical_names():
    raw_sel = {
        "count": 2,
        "objects": [
            {"kind": "shape", "cell": "TOP", "layer_index": 0, "shape": {"type": "box", "layer_index": 0, "bbox_dbu": [0, 0, 10000, 5000]}},
            {"kind": "shape", "cell": "TOP", "layer_index": 1, "shape": {"type": "path", "layer_index": 1, "bbox_dbu": [10000, 0, 25000, 5000]}},
        ],
    }
    live_info = {
        "dbu": 0.001,
        "layers": [
            {"layer": 11, "datatype": 0, "layer_index": 0},
            {"layer": 13, "datatype": 0, "layer_index": 1},
        ],
    }
    tech_profile = {"layers": {"11/0": {"name": "M1"}, "13/0": {"name": "M2"}}}
    s = summarize_selection(raw_sel, dbu=0.001, live_info=live_info, tech_profile=tech_profile)
    assert s["count"] == 2
    assert s["by_layer"] == {"M1(11/0)": 1, "M2(13/0)": 1}
    assert s["by_kind"] == {"box": 1, "path": 1}
    assert s["union_bbox_um"] == [0.0, 0.0, 25.0, 5.0]
    assert s["size_um"] == [25.0, 5.0]
    assert "M1(11/0)" in s["summary_text"] and "25.00×5.00" in s["summary_text"]


# ---------------------------------------------------------------------------
# 4. Physical Connectivity & Open/Short Tracer (`net_trace`)
# ---------------------------------------------------------------------------


def test_net_trace_multilayer_connected_open_and_l_bend_no_false_short():
    reg = build_default_registry()
    tool = reg.get("net_trace")
    assert tool is not None
    assert tool.llm_exposed is True
    assert tool.mcp_exposed is True

    # Layout scene (dbu = 0.001 => 1 um = 1000 dbu):
    # - M1 (11/0): L-shaped path from (0, 0) -> (20, 0) -> (20, 20), width 2 um
    #              AND an isolated neighbor pad INSIDE the L-corner at [4, 6, 12, 14] (inside L's AABB [0..21, -1..21]!)
    # - VIA1 (12/0): via box at [19, 19, 21, 21] connecting M1 to M2
    # - M2 (13/0): bridge box at [18, 18, 40, 22] (connected!) AND disconnected pad at [42, 18, 50, 22] (2 um open gap!)
    shapes_by_layer = {
        "11/0": [
            {
                "type": "path",
                "bbox_dbu": [-1000, -1000, 21000, 21000],
                "points_dbu": [[0, 0], [20000, 0], [20000, 20000]],
                "width_dbu": 2000,
            },
            {
                "type": "box",
                "bbox_dbu": [4000, 6000, 12000, 14000],
            },
        ],
        "12/0": [
            {"type": "box", "bbox_dbu": [19000, 19000, 21000, 21000]},
        ],
        "13/0": [
            {"type": "box", "bbox_dbu": [18000, 18000, 40000, 22000]},
            {"type": "box", "bbox_dbu": [42000, 18000, 50000, 22000]},
        ],
    }

    def _fake_klink(method, params=None, timeout=10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["11/0", "12/0", "13/0"]}
        if method == "shape.query":
            ly = (params.get("layers") or [""])[0]
            return {"shapes": shapes_by_layer.get(ly, []), "truncated": False}
        if method == "view.highlight":
            return {"ok": True}
        return {}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={
            "layers": {"11/0": {"name": "M1"}, "12/0": {"name": "VIA1"}, "13/0": {"name": "M2"}},
            "conductors": ["11/0", "13/0"],
            "vias": [{"layer": "12/0", "bottom": "11/0", "top": "13/0"}],
        },
    )

    # Case A: M1 start -> VIA1 -> M2 end is CONNECTED, and isolated pad inside L-bend is NOT falsely shorted!
    r_ok = tool.handler(
        {
            "start_point_um": [1.0, 0.0],
            "end_point_um": [38.0, 20.0],
            "forbid_point_um": [8.0, 10.0],
        },
        ctx,
    )
    assert r_ok.ok is True
    d_ok = json.loads(r_ok.model_text)
    assert d_ok["connected"] is True
    assert d_ok["short_detected"] is False
    assert d_ok["via_count"] == 1
    assert set(d_ok["layers_reached"]) == {"11/0", "12/0", "13/0"}

    # Case B: M1 start -> disconnected M2 pad at (45, 20) is OPEN with exact 2.0 um gap!
    r_open = tool.handler(
        {
            "start_point_um": [1.0, 0.0],
            "end_point_um": [45.0, 20.0],
        },
        ctx,
    )
    assert r_open.ok is True
    d_open = json.loads(r_open.model_text)
    assert d_open["connected"] is False
    assert abs(float(d_open["min_gap_um"]) - 2.0) < 1e-3
    assert d_open["break_bbox_um"] is not None


# ---------------------------------------------------------------------------
# 5. External-Team Proxy Hygiene, Installer Scripts & QSS Guardrails
# ---------------------------------------------------------------------------


def test_external_team_proxy_installer_and_qss_guardrails():
    acp_client_src = (PLUGIN_PYTHON / "agent_channel" / "acp_client.py").read_text(encoding="utf-8")
    assert "127.0.0.1:7897" not in acp_client_src, "must never hardcode a personal local proxy!"
    assert "NO_PROXY" in acp_client_src

    doc_src = (PLUGIN_PYTHON / "agent_channel" / "ui" / "doctor_dialog.py").read_text(encoding="utf-8")
    assert "QPushButton {" not in doc_src, "doctor_dialog QSS must scope button rules by objectName"

    ps1 = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
    sh = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    assert "-DevLink" in ps1 and "pillow" in ps1 and "CreateShortcut" in ps1
    assert "--dev-link" in sh and "pillow" in sh


def test_acp_stdio_diagnostics_and_team_pack_rpc_e2e(tmp_path: Path):
    import os
    import subprocess

    env = dict(os.environ)
    env["AGENT_CHANNEL_HOME"] = str(tmp_path)
    env["AGENT_CHANNEL_SKIP_KLINK"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.Popen(
        [sys.executable, str(PLUGIN_PYTHON / "agent_core" / "acp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        def rpc(req_id: int, method: str, params: dict) -> dict:
            assert proc.stdin and proc.stdout
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                assert line, "ACP server closed unexpectedly"
                msg = json.loads(line)
                if msg.get("id") == req_id:
                    return msg

        init = rpc(1, "initialize", {"protocolVersion": 1})
        assert init["result"]["agentInfo"]["version"] == "0.5.10"

        doc = rpc(2, "diagnostics/doctor", {"editMode": True, "probeNetwork": False})
        assert doc["result"]["ok"] is True
        assert len(doc["result"]["checks"]) == 6

        sup_zip = tmp_path / "diag_e2e.zip"
        exp = rpc(3, "diagnostics/export_bundle", {"path": str(sup_zip), "editMode": True})
        assert exp["result"]["ok"] is True
        assert sup_zip.is_file()

        # Upsert a Tech entry -> export Team Tech Pack -> import back cleanly via RPC
        ms = MemoryStore(tmp_path)
        tid = ms.register_tech_context({"dbu": 0.001, "layers": ["11/0", "12/0"]})["tech_id"]
        rpc(
            4,
            "memory/upsert",
            {"kind": "lesson", "scope": "tech", "scopeId": tid, "title": "测试团队规范", "content": "M1 最小线宽 3µm"},
        )
        tpack = tmp_path / "team_e2e.zip"
        texp = rpc(5, "memory/export_team_pack", {"techId": tid, "path": str(tpack)})
        assert texp["result"]["ok"] is True and texp["result"]["entries"] == 1

        timp = rpc(6, "memory/import_team_pack", {"path": str(tpack)})
        assert timp["result"]["ok"] is True and timp["result"]["imported_entries"] == 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


# ---------------------------------------------------------------------------
# 6. Provider Hardening, Custom API CRUD, Cross-Platform Python & Batch DRC
# ---------------------------------------------------------------------------


def test_custom_api_crud_and_selected_backend_persistence(tmp_path: Path):
    from access_policy import (
        delete_custom_api,
        load_custom_apis,
        load_selected_backend,
        save_custom_api,
        save_selected_backend,
    )

    cfg = tmp_path / "config.json"
    cid = save_custom_api(
        {
            "short": "公司千问",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "model": "qwen-max",
            "api_key": "sk-original-key-12345",
            "thinking": False,
        },
        path=cfg,
    )
    save_selected_backend(cid, path=cfg)
    assert load_selected_backend(path=cfg) == cid

    # Edit without typing api_key preserves original key!
    cid2 = save_custom_api(
        {
            "id": cid,
            "short": "公司千问Max",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "model": "qwen-max-latest",
            "api_key": "",
            "thinking": True,
        },
        path=cfg,
    )
    assert cid2 == cid
    rows = load_custom_apis(path=cfg)
    assert len(rows) == 1
    assert rows[0]["short"] == "公司千问Max"
    assert rows[0]["api_key"] == "sk-original-key-12345"
    assert rows[0]["thinking"] is True

    # Delete removes entry and clears selected_backend pointing to it
    assert delete_custom_api(cid, path=cfg) is True
    assert load_custom_apis(path=cfg) == []
    assert load_selected_backend(path=cfg) == ""


def test_session_store_preserves_explicit_public_deepseek_models(tmp_path: Path, monkeypatch):
    from agent_core.session_store import load_provider_settings

    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-public-ds-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    s = load_provider_settings("deepseek")
    assert s["model"] == "deepseek-chat"

    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    s2 = load_provider_settings("deepseek")
    assert s2["model"] == "deepseek-reasoner"


def test_openai_provider_keyless_local_strict_compat_fallback_and_429_retry(monkeypatch):
    import io
    import urllib.error
    from agent_core.providers.openai_compat import OpenAICompatProvider, build_request_body

    # Non-DeepSeek without thinking must NOT inject `thinking` or `user_id`
    b_std = build_request_body(
        [{"role": "user", "content": "hi"}],
        model="qwen-max",
        base_url="http://127.0.0.1:8000/v1",
        effort="none",
        supports_thinking=False,
        user_id="klayout-123",
    )
    assert "thinking" not in b_std
    assert "user_id" not in b_std

    # Keyless local vLLM server: first call fails with HTTP 400 (stream_options rejected),
    # second fails with HTTP 429, third succeeds cleanly!
    calls: list[dict] = []

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._bio = io.BytesIO(payload)

        def read1(self, n: int) -> bytes:
            return self._bio.read(n)

        def close(self) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=30):
        body = json.loads(req.data.decode("utf-8"))
        calls.append({"headers": dict(req.header_items()), "body": body})
        if len(calls) == 1:
            raise urllib.error.HTTPError(
                req.full_url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"extra_forbidden: stream_options"}')
            )
        if len(calls) == 2:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))
        sse = b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        return _FakeResp(sse)

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr("agent_core.providers.openai_compat.time.sleep", lambda _s: None)
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)

    prov = OpenAICompatProvider(api_key="", base_url="http://127.0.0.1:8000/v1", model="local-vllm", supports_thinking=False)
    turn = prov.stream_turn([{"role": "user", "content": "hello"}])
    assert turn.content == "OK"
    assert len(calls) == 3
    assert "Authorization" not in calls[0]["headers"]
    assert "stream_options" in calls[0]["body"]
    assert "stream_options" not in calls[1]["body"]  # strict compat stripped optional fields


def test_system_python_skips_windowsapps_stub(monkeypatch):
    from agent_channel import backends

    assert backends._is_windows_store_stub(r"C:\Users\Alice\AppData\Local\Microsoft\WindowsApps\python.exe") is True
    assert backends._is_windows_store_stub(r"C:\Python312\python.exe") is False

    monkeypatch.delenv("AGENT_CHANNEL_PYTHON", raising=False)
    monkeypatch.setattr(backends.os, "name", "posix")
    monkeypatch.setattr(backends.shutil, "which", lambda cmd: "/usr/bin/python3" if cmd == "python3" else None)
    assert backends.system_python() == "/usr/bin/python3"


def test_dock_no_missing_method_typos():
    dock_src = (PLUGIN_PYTHON / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    assert "self._add_custom_api" not in dock_src
    assert "self.input_edit" not in dock_src


def test_drc_batch_auto_fix_skips_frozen_and_repairs_safe_clusters():
    from agent_core.tools.drc_repair import _handle_drc_apply_fix

    state = {"fixed_c1": False, "undo_calls": 0}

    def _fake_klink(method, params=None, timeout=10.0):
        params = params or {}
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["11/0", "13/0"]}
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "bbox_dbu": [0, 0, 1500, 10000]},
                ]
            }
        if method == "shape.delete":
            return {"matched": 1, "deleted": 1}
        if method == "shape.insert_many":
            state["fixed_c1"] = True
            return {"inserted": 1}
        if method == "edit.undo":
            state["undo_calls"] += 1
            return {"undone": True}
        if method == "drc.run":
            rdb_path = Path(str(params.get("output_rdb") or ""))
            items_xml = (
                '<item><category>M2_W</category><cell>TOP</cell><values><value>edge-pair: (50,0;50,10)|(51.5,0;51.5,10)</value></values></item>'
            )
            if not state["fixed_c1"]:
                items_xml = (
                    '<item><category>M1_W</category><cell>TOP</cell><values><value>edge-pair: (0,0;0,10)|(1.5,0;1.5,10)</value></values></item>'
                    + items_xml
                )
            rdb_xml = (
                '<?xml version="1.0" encoding="utf-8"?><report-database><description>d</description>'
                '<categories>'
                '<category><name>M1_W</name><description>11/0 M1 width &lt; 3.0 um</description></category>'
                '<category><name>M2_W</name><description>13/0 M2 width &lt; 3.0 um</description></category>'
                '</categories>'
                '<cells><cell><name>TOP</name></cell></cells><items>'
                + items_xml
                + '</items></report-database>'
            )
            rdb_path.parent.mkdir(parents=True, exist_ok=True)
            rdb_path.write_text(rdb_xml, encoding="utf-8")
            return {"ok": True, "rdb_path": str(rdb_path)}
        return {"ok": True}

    ctx = ToolContext(klink_call=_fake_klink, active_cell="TOP", dbu=0.001)
    ctx.last_drc_code = 'report("demo", $output_rdb)\ninput(11, 0).width(3.0.um).output("M1_W", "11/0 M1 width < 3.0 um")'
    ctx.last_drc_report = {
        "total_violations": 2,
        "clusters": [
            {
                "cluster_id": "C01",
                "rule_id": "M1_W",
                "primary_kind": "min_width",
                "layers": ["11/0"],
                "cell": "TOP",
                "count": 1,
                "required_um": 3.0,
                "worst_actual_um": 1.5,
                "max_deficit_um": 1.5,
                "bbox_um": [0.0, 0.0, 1.5, 10.0],
                "context_window_um": [-5.0, -5.0, 10.0, 15.0],
                "normal_vec": [1.0, 0.0],
                "items": [{"kind": "edge-pair", "bbox_um": [0.0, 0.0, 1.5, 10.0], "actual_dist_um": 1.5, "normal_vec": [1.0, 0.0]}],
            },
            {
                "cluster_id": "C02",
                "rule_id": "M2_W",
                "primary_kind": "min_width",
                "layers": ["13/0"],
                "cell": "TOP",
                "count": 1,
                "required_um": 3.0,
                "worst_actual_um": 1.5,
                "max_deficit_um": 1.5,
                "bbox_um": [50.0, 0.0, 51.5, 10.0],
                "context_window_um": [45.0, -5.0, 60.0, 15.0],
                "normal_vec": [1.0, 0.0],
                "items": [],
            },
        ],
    }

    res = _handle_drc_apply_fix({"cluster_id": "ALL", "frozen_layers": ["13/0"]}, ctx)
    assert res.ok is True
    data = json.loads(res.model_text)
    assert data["batch"] is True
    assert data["fixed_count"] == 1
    assert data["skipped_count"] == 1
    assert data["after_violations"] == 1
    assert res.undo_steps >= 2  # delete + insert clean replacement


# ---------------------------------------------------------------------------
# 7. Ollama Native GPU / Fallbacks, GDS Auto-Backup, Tolerant JSON & Report Export
# ---------------------------------------------------------------------------


def test_ollama_native_gpu_and_404_400_fallbacks(monkeypatch):
    import io
    import urllib.error
    from agent_core.providers.ollama import OllamaProvider

    monkeypatch.delenv("OLLAMA_NUM_GPU", raising=False)
    monkeypatch.delenv("AGENT_CHANNEL_QWEN_FAKE", raising=False)
    prov = OllamaProvider(host="http://127.0.0.1:11434", model="qwen2.5vl:3b")
    b = prov._build_body([{"role": "user", "content": "hi"}], model="qwen2.5vl:3b")
    assert "num_gpu" not in b["options"]  # must not cripple user GPU with num_gpu=0!
    assert b["options"]["num_predict"] == 4096

    calls: list[dict] = []

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._bio = io.BytesIO(payload)

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def read1(self, n: int) -> bytes:
            return self._bio.read(n)

        def close(self) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=30):
        url = req.full_url
        if url.endswith("/api/tags"):
            return _FakeResp(json.dumps({"models": [{"name": "qwen2.5:14b"}]}).encode("utf-8"))
        body = json.loads(req.data.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b'{"error":"model qwen2.5vl:3b not found"}'))
        if len(calls) == 2:
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"qwen2.5:14b does not support tools"}'))
        return _FakeResp(b'{"message":{"content":"LOCAL_OK"},"done":true,"prompt_eval_count":10,"eval_count":5}\n')

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    turn = prov.stream_turn([{"role": "user", "content": "hello"}], tools=[{"type": "function", "function": {"name": "x"}}])
    assert turn.content == "LOCAL_OK"
    assert len(calls) == 3
    assert calls[1]["model"] == "qwen2.5:14b"
    assert "tools" not in calls[2]


def test_save_layout_creates_safety_backup_before_overwrite(tmp_path: Path):
    from agent_core.tools.verify import _handle_save_layout

    gds = tmp_path / "tapeout_top.gds"
    gds.write_bytes(b"ORIGINAL_GDS_CONTENT_V1")

    def _fake_klink(method, params=None, timeout=10.0):
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001}
        if method == "layout.save_file":
            Path(params["path"]).write_bytes(b"UPDATED_GDS_CONTENT_V2")
            return {"ok": True, "path": params["path"]}
        return {"ok": True}

    ctx = ToolContext(klink_call=_fake_klink, layout_path=str(gds), active_cell="TOP")
    res = _handle_save_layout({"path": str(gds)}, ctx)
    assert res.ok is True and res.saved is True
    data = json.loads(res.model_text)
    bak = Path(data["backup_path"])
    assert bak.is_file()
    assert bak.parent.name == ".klayout_agent_backups"
    assert bak.read_bytes() == b"ORIGINAL_GDS_CONTENT_V1"
    assert gds.read_bytes() == b"UPDATED_GDS_CONTENT_V2"


def test_harness_parse_args_tolerant_for_local_models():
    from agent_core.harness import _parse_args

    parsed1, err1 = _parse_args('```json\n{"layer": "11/0", "width": 2.5,}\n```')
    assert err1 == "" and parsed1 == {"layer": "11/0", "width": 2.5}

    parsed2, err2 = _parse_args('参数如下：{"cell": "TOP", "items": [1, 2,]} 完成')
    assert err2 == "" and parsed2 == {"cell": "TOP", "items": [1, 2]}


def test_render_transcript_markdown_and_lym_macro():
    from agent_core.session_store import render_transcript_markdown

    blocks = [
        {"kind": "user", "text": "帮我跑 DRC 并修复"},
        {"kind": "tool_group", "items": [{"title": "运行 DRC", "status": "completed", "summary": "发现 3 处违例"}]},
        {"kind": "drc_clusters", "totalViolations": 3, "clusters": [{"cluster_id": "C01", "rule_id": "M1_W", "layers": ["11/0"], "count": 1}]},
        {"kind": "agent", "text": "已全部修复。data:image/png;base64,AAAA", "model": "DeepSeek", "elapsed": "2.1s"},
        {"kind": "checkpoint", "writes_count": 3, "undo_steps": 5, "verify_summary": "DRC 3 -> 0"},
    ]
    md = render_transcript_markdown(blocks, layout_path="D:/work/panel_v2.gds")
    assert "panel_v2.gds" in md
    assert "M1_W" in md
    assert "data:image" not in md
    assert "DRC 3 -> 0" in md

    lym = (REPO_ROOT / "plugin" / "pymacros" / "agent_channel.lym").read_text(encoding="utf-8")
    assert "<version>0.5.10</version>" in lym
    assert "QMessageBox.warning" in lym


# ---------------------------------------------------------------------------
# 8. Round 3: Physical Layer Resolution, use_selection, fill_region, 2.5D Auto-Stack & Copy Btn
# ---------------------------------------------------------------------------


def test_physical_layer_resolution_across_build_and_observe_tools():
    reg = build_default_registry()
    calls: list[tuple[str, dict]] = []

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001, "layers": ["11/0", "12/0", "13/0"]}
        return {"ok": True, "shapes": [], "total": 0}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={"layers": {"11/0": {"name": "M1"}, "12/0": {"name": "VIA1"}, "13/0": {"name": "M2"}}},
    )

    # draw_shapes with physical layer name 'M1'
    r1 = reg.get("draw_shapes").handler({"layer": "M1", "bbox_um": [0, 0, 10, 5]}, ctx)
    assert r1.ok is True
    ins_call = [p for m, p in calls if m == "shape.insert_many"][-1]
    assert ins_call["items"][0]["layer"] == 11 and ins_call["items"][0]["datatype"] == 0

    # geometry_boolean with 'M1' OR 'M2' -> 'VIA1'
    r2 = reg.get("geometry_boolean").handler({"layer_a": "M1", "layer_b": "M2", "op": "and", "out_layer": "VIA1"}, ctx)
    assert r2.ok is True
    bool_call = [p for m, p in calls if m == "geometry.boolean"][-1]
    assert bool_call["a"]["layer"] == "11/0"
    assert bool_call["b"]["layer"] == "13/0"
    assert bool_call["write_to"]["layer"] == "12/0"

    # layer_display & shape_summary with physical layer names
    r3 = reg.get("layer_display").handler({"action": "set_visible", "layers": ["M1", "M2"], "exclusive": True}, ctx)
    assert r3.ok is True
    vis_call = [p for m, p in calls if m == "layer.set_visible"][-1]
    assert vis_call["layers"] == ["11/0", "13/0"]

    r4 = reg.get("shape_summary").handler({"layers": ["M1"]}, ctx)
    assert r4.ok is True
    sq_call = [p for m, p in calls if m == "shape.query"][-1]
    assert sq_call["layers"] == ["11/0"]


def test_edit_modify_use_selection_and_cell_flatten():
    reg = build_default_registry()
    calls: list[tuple[str, dict]] = []

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "layer.list":
            return {"layers": [{"layer": 11, "datatype": 0, "layer_index": 0}]}
        if method == "selection.get":
            return {
                "count": 1,
                "objects": [
                    {"kind": "shape", "cell": "TOP", "layer_index": 0, "shape": {"type": "box", "layer_index": 0, "bbox_dbu": [1000, 2000, 6000, 7000]}}
                ],
            }
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={"layers": {"11/0": {"name": "M1"}, "13/0": {"name": "M2"}}},
    )

    # transform_shapes using current selection
    r1 = reg.get("edit_modify").handler({"action": "transform_shapes", "use_selection": True, "move_um": [5.0, 0.0]}, ctx)
    assert r1.ok is True
    tr_call = [p for m, p in calls if m == "shape.transform"][-1]
    assert tr_call["bbox_um"] == [1.0, 2.0, 6.0, 7.0]
    assert tr_call["layers"] == ["11/0"]
    assert tr_call["move_um"] == [5.0, 0.0]

    # change_layer using single-layer selection -> auto-fills from_layer='11/0', resolves to_layer='M2' -> '13/0'
    r2 = reg.get("edit_modify").handler({"action": "change_layer", "use_selection": True, "to_layer": "M2"}, ctx)
    assert r2.ok is True
    cl_call = [p for m, p in calls if m == "shape.change_layer"][-1]
    assert cl_call["from_layer"] == "11/0" and cl_call["to_layer"] == "13/0"
    assert cl_call["bbox_um"] == [1.0, 2.0, 6.0, 7.0]

    # cell_flatten
    r3 = reg.get("edit_modify").handler({"action": "cell_flatten", "levels": 1, "prune": True}, ctx)
    assert r3.ok is True
    fl_call = [p for m, p in calls if m == "cell.flatten"][-1]
    assert fl_call == {"cell": "TOP", "levels": 1, "prune": True, "dry_run": False}


def test_fill_region_auto_tile_and_exclude_layers():
    reg = build_default_registry()
    tool = reg.get("fill_region")
    assert tool is not None and tool.llm_exposed is True and tool.mcp_exposed is True

    calls: list[tuple[str, dict]] = []

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "cell.list":
            return {"cells": [{"name": "TOP"}]}
        if method == "cell.fill_region":
            return {"placed": 42, "remaining_area_um2": 12.5, "cell": "TOP", "fill_cell": params.get("fill_cell")}
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={"layers": {"11/0": {"name": "M1"}, "13/0": {"name": "M2"}}},
    )

    res = tool.handler(
        {
            "auto_tile": {"layer": "M1", "width_um": 2.0, "height_um": 2.0, "cell_name": "DUMMY_M1"},
            "boxes_um": [[0, 0, 40, 40]],
            "exclude_layers": ["M1", "M2"],
            "exclude_margin_um": 2.0,
            "row_step_um": [0, 4],
            "column_step_um": [4, 0],
        },
        ctx,
    )
    assert res.ok is True
    assert res.undo_steps == 3  # cell+tile + fill_region
    assert "DUMMY_M1" in res.created_cells
    fr_call = [p for m, p in calls if m == "cell.fill_region"][-1]
    assert fr_call["fill_cell"] == "DUMMY_M1"
    assert fr_call["exclude_layers"] == ["11/0", "13/0"]
    assert fr_call["exclude_margin_um"] == 2.0
    # Swapped [0, 4]/[4, 0] must be auto-normalized to KLayout convention (row_step.x > 0, column_step.y > 0)!
    assert fr_call["row_step_um"] == [4.0, 0.0]
    assert fr_call["column_step_um"] == [0.0, 4.0]

    # Shorthand pitch_x_um / pitch_y_um
    res2 = tool.handler(
        {"fill_cell": "DUMMY_M1", "boxes_um": [[0, 0, 20, 20]], "pitch_x_um": 5.0, "pitch_y_um": 6.0},
        ctx,
    )
    assert res2.ok is True
    fr_call2 = [p for m, p in calls if m == "cell.fill_region"][-1]
    assert fr_call2["row_step_um"] == [5.0, 0.0] and fr_call2["column_step_um"] == [0.0, 6.0]


def test_show_25d_auto_derives_schematic_z_stack():
    reg = build_default_registry()
    calls: list[tuple[str, dict]] = []

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={
            "layers": {"11/0": {"name": "M1"}, "12/0": {"name": "VIA1"}, "13/0": {"name": "M2"}},
            "conductors": ["11/0", "13/0"],
            "vias": [{"layer": "12/0", "bottom": "11/0", "top": "13/0"}],
        },
    )
    res = reg.get("view_navigate").handler({"action": "show_25d"}, ctx)
    assert res.ok is True
    data = json.loads(res.model_text)
    assert data["schematic_z"] is True
    assert data["layers_count"] == 3
    d_call = [p for m, p in calls if m == "view.show_25d"][-1]
    assert [d["layer"] for d in d_call["displays"]] == ["11/0", "12/0", "13/0"]
    assert d_call["displays"][0]["zstart_um"] < d_call["displays"][1]["zstart_um"] < d_call["displays"][2]["zstart_um"]


def test_timeline_agent_copy_btn_and_dock_wiring():
    tl_src = (PLUGIN_PYTHON / "agent_channel" / "ui" / "timeline.py").read_text(encoding="utf-8")
    dock_src = (PLUGIN_PYTHON / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    assert "QPushButton#agentCopyBtn" in tl_src
    assert 'callbacks.get("copy_agent")' in tl_src
    assert '"copy_agent": self._copy_agent_block' in dock_src
    assert "def _copy_agent_block(" in dock_src


# ---------------------------------------------------------------------------
# 9. Round 4: Parametric/Verify Physical Layers, layout_import, lvs_run, Tabs & Tech Attachments
# ---------------------------------------------------------------------------


def test_parametric_and_verify_physical_layer_resolution_and_single_drc_autodiscovery(tmp_path: Path):
    reg = build_default_registry()
    calls: list[tuple[str, dict]] = []

    proj = tmp_path / "panel_proj"
    proj.mkdir()
    gds = proj / "chip.gds"
    gds.write_bytes(b"")
    (proj / "rules.drc").write_text('report("p")\ninput(11, 0).width(2.0.um).output("W")', encoding="utf-8")

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "file": str(gds), "cell": "TOP", "dbu": 0.001}
        if method == "geometry.density":
            return {"density": 0.25}
        if method == "layout.export_clean":
            return {"ok": True, "verified": True, "layers_written": params.get("allowlist_layers")}
        if method == "drc.run":
            return {"ok": True, "rdb_summary": {"total": 0, "categories": []}}
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        layout_path=str(gds),
        active_cell="TOP",
        dbu=0.001,
        tech_profile={
            "layers": {
                "11/0": {"name": "M1"},
                "12/0": {"name": "VIA1"},
                "13/0": {"name": "M2"},
                "74/0": {"name": "PASSIV"},
            },
            "project_drc_files": ["rules.drc"],
        },
    )

    # draw_parametric pad_array with physical layers 'M1' & 'PASSIV'
    r_pad = reg.get("draw_parametric").handler(
        {"primitive": "pad_array", "params": {"rows": 1, "cols": 2, "layer": "M1", "opening_layer": "PASSIV"}},
        ctx,
    )
    assert r_pad.ok is True
    ins = [p for m, p in calls if m == "shape.insert_many"][-1]
    layers_used = {(it["layer"], it["datatype"]) for it in ins["items"]}
    assert layers_used == {(11, 0), (74, 0)}

    # draw_parametric via_array with physical layers 'M1'/'VIA1'/'M2'
    r_via = reg.get("draw_parametric").handler(
        {
            "primitive": "via_array",
            "params": {"bbox_um": [0, 0, 10, 10], "bottom_layer": "M1", "via_layer": "VIA1", "top_layer": "M2"},
        },
        ctx,
    )
    assert r_via.ok is True
    ins_v = [p for m, p in calls if m == "shape.insert_many"][-1]
    assert {(it["layer"], it["datatype"]) for it in ins_v["items"]} == {(11, 0), (12, 0), (13, 0)}

    # layout_verify density_layer='M1' -> '11/0'
    r_ver = reg.get("layout_verify").handler({"density_layer": "M1"}, ctx)
    assert r_ver.ok is True
    d_call = [p for m, p in calls if m == "geometry.density"][-1]
    assert d_call["layer"] == "11/0"

    # save_layout allowlist_layers=['M1', 'M2'] -> ['11/0', '13/0']
    r_exp = reg.get("save_layout").handler(
        {"path": str(proj / "clean.gds"), "allowlist_layers": ["M1", "M2"], "backup_existing": False},
        ctx,
    )
    assert r_exp.ok is True
    ec_call = [p for m, p in calls if m == "layout.export_clean"][-1]
    assert ec_call["allowlist_layers"] == ["11/0", "13/0"]

    # drc_run auto-picks single discovered project_drc_files without fabricating rules
    r_drc = reg.get("drc_run").handler({}, ctx)
    assert r_drc.ok is True
    drc_call = [p for m, p in calls if m == "drc.run"][-1]
    assert "input(11, 0)" in drc_call["code"]


def test_layout_import_lvs_run_and_multi_tab_navigation(tmp_path: Path):
    reg = build_default_registry()
    imp_tool = reg.get("layout_import")
    lvs_tool = reg.get("lvs_run")
    nav_tool = reg.get("view_navigate")
    assert imp_tool is not None and imp_tool.llm_exposed is True and imp_tool.mcp_exposed is True
    assert lvs_tool is not None and lvs_tool.llm_exposed is True and lvs_tool.mcp_exposed is True
    assert imp_tool.effective_risk({"action": "inspect"}) == "read"
    assert imp_tool.effective_risk({"action": "merge"}) == "mutate"
    assert nav_tool.effective_risk({"action": "list_tabs"}) == "read"

    calls: list[tuple[str, dict]] = []
    ip_gds = tmp_path / "pad_lib.gds"
    ip_gds.write_bytes(b"")

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {"has_view": True, "cell": "TOP", "dbu": 0.001}
        if method == "layout.file_info":
            return {"path": str(ip_gds), "dbu": 0.001, "cells_total": 2, "top_cells": ["PAD_ESD"], "layers": [{"layer": 1, "datatype": 0}]}
        if method == "layout.import_file":
            return {"path": str(ip_gds), "cells_added": 2, "new_cells": ["PAD_ESD", "PAD_CORE"], "layers_added": ["11/0"], "on_conflict": "rename"}
        if method == "lvs.run":
            return {"match": True, "device_count": 2, "lvsdb_path": str(tmp_path / "TOP.lvsdb"), "shown": True}
        if method == "view.list_tabs":
            return {"current_index": 0, "tabs": [{"index": 0, "title": "a.gds"}, {"index": 1, "title": "b.gds"}]}
        if method == "view.activate_tab":
            return {"current_index": params.get("index"), "title": "b.gds"}
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={
            "layers": {"11/0": {"name": "M1"}, "12/0": {"name": "VIA1"}, "13/0": {"name": "M2"}},
            "stack": {
                "conductors": [{"layer": "11/0"}, {"layer": "13/0"}],
                "vias": [{"from": "11/0", "via_layer": "12/0", "to": "13/0"}],
            },
        },
    )

    # layout_import inspect & merge with physical layer remapping
    r_insp = imp_tool.handler({"action": "inspect", "path": str(ip_gds)}, ctx)
    assert r_insp.ok is True and "PAD_ESD" in r_insp.ui_summary
    r_mrg = imp_tool.handler(
        {"action": "merge", "path": str(ip_gds), "layer_map": [{"from": "1/0", "to": "M1"}], "on_conflict": "rename"},
        ctx,
    )
    assert r_mrg.ok is True and r_mrg.undo_steps == 1
    mrg_call = [p for m, p in calls if m == "layout.import_file"][-1]
    assert mrg_call["layer_map"] == [{"from": "1/0", "to": "11/0"}]

    # lvs_run auto-fills conductors & vias from tech_profile and resolves device terminal_layer
    r_lvs = lvs_tool.handler(
        {
            "devices": {"RES": {"terminals": ["A", "B"], "terminal_layer": {"A": "M1", "B": "M2"}}},
            "reference_netlist": {
                "instances": [{"instance_id": "R1", "device_cell": "RES"}, {"instance_id": "R2", "device_cell": "RES"}],
                "nets": [{"net_id": "N1", "terminals": ["R1.B", "R2.A"]}],
            },
        },
        ctx,
    )
    assert r_lvs.ok is True and r_lvs.verify_status == "passed"
    lvs_call = [p for m, p in calls if m == "lvs.run"][-1]
    assert lvs_call["conductors"] == ["11/0", "13/0"]
    assert lvs_call["vias"] == [["11/0", "12/0", "13/0"]]
    assert lvs_call["devices"]["RES"]["terminal_layer"] == {"A": "11/0", "B": "13/0"}

    # view_navigate list_tabs & activate_tab
    r_lt = nav_tool.handler({"action": "list_tabs"}, ctx)
    assert r_lt.ok is True and "2 个" in r_lt.ui_summary
    r_at = nav_tool.handler({"action": "activate_tab", "tab_index": 1}, ctx)
    assert r_at.ok is True
    assert [p for m, p in calls if m == "view.activate_tab"][-1] == {"index": 1}


def test_tech_and_spice_attachments_supported_while_gds_stays_blocked(tmp_path: Path):
    from project_files import format_attachments_for_prompt, load_user_attachment

    lyp = tmp_path / "panel.lyp"
    lyp.write_text("<layer-properties><properties><name>M1</name><source>11/0</source></properties></layer-properties>", encoding="utf-8")
    sp = tmp_path / "ref.spice"
    sp.write_text(".SUBCKT TOP\nX1 N1 N2 RES\n.ENDS\n", encoding="utf-8")
    gds = tmp_path / "raw.gds"
    gds.write_bytes(b"\x00\x06\x00\x02")

    a_lyp = load_user_attachment(str(lyp))
    a_sp = load_user_attachment(str(sp))
    a_gds = load_user_attachment(str(gds))
    assert a_lyp["ok"] is True and a_lyp["kind"] == "text"
    assert a_sp["ok"] is True and a_sp["kind"] == "text"
    assert a_gds["ok"] is False

    prompt = format_attachments_for_prompt("请按这个工艺与网表检查", [a_lyp, a_sp])
    assert "panel.lyp" in prompt and "本地路径" in prompt
    assert "ref.spice" in prompt and ".SUBCKT TOP" in prompt


# ---------------------------------------------------------------------------
# 10. Round 5: tapeout_audit, layout_diff, CLI Doctor, .klayout-agent Scaffold & Slash Commands
# ---------------------------------------------------------------------------


def test_tapeout_audit_and_layout_diff_comprehensive(tmp_path: Path):
    reg = build_default_registry()
    audit_tool = reg.get("tapeout_audit")
    diff_tool = reg.get("layout_diff")
    assert audit_tool is not None and audit_tool.llm_exposed is True and audit_tool.mcp_exposed is True
    assert diff_tool is not None and diff_tool.llm_exposed is True and diff_tool.mcp_exposed is True

    calls: list[tuple[str, dict]] = []
    ref_gds = tmp_path / "golden.gds"
    ref_gds.write_bytes(b"")

    def _fake_klink(method, params=None, timeout=10.0):
        calls.append((method, dict(params or {})))
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "TOP",
                "dbu": 0.001,
                "top_cells": ["TOP", "SCRATCH_TOP"],
                "cells_total": 4,
                "layers": [
                    {"layer": 11, "datatype": 0, "name": "M1"},
                    {"layer": 999, "datatype": 99, "name": "PORT"},
                ],
            }
        if method == "layer.list":
            return {"layers": [{"layer": 11, "datatype": 0}, {"layer": 999, "datatype": 99}]}
        if method == "cell.list":
            return {
                "total": 4,
                "cells": [
                    {"name": "TOP", "is_top": True, "is_proxy": False, "bbox_dbu": [0, 0, 20000, 20000]},
                    {"name": "SCRATCH_TOP", "is_top": True, "is_proxy": False, "bbox_dbu": [0, 0, 1000, 1000]},
                    {"name": "EMPTY_TMP", "is_top": False, "is_proxy": False, "bbox_dbu": None},
                    {"name": "CIRCLE$1", "is_top": False, "is_proxy": True, "bbox_dbu": [0, 0, 5000, 5000]},
                ],
            }
        if method == "shape.query":
            return {
                "shapes": [
                    {"type": "box", "bbox_dbu": [0, 0, 10000, 10000]},
                    {"type": "box", "bbox_dbu": [15003, 0, 25003, 10000]},  # off 0.01 um (10 dbu) grid!
                ]
            }
        if method == "geometry.density":
            return {"area_um2": 100.0, "window_area_um2": 1000.0, "density": 0.10}
        if method == "geometry.cell_xor":
            return {
                "equal": False,
                "layers_compared": 1,
                "layers_differing": 1,
                "diff": [{"layer": "11/0", "polygon_count": 1, "area_um2": 25.0, "bbox_um": [0.0, 0.0, 5.0, 5.0]}],
            }
        if method == "layout.file_info":
            return {
                "path": str(ref_gds),
                "dbu": 0.001,
                "cells_total": 2,
                "top_cells": ["TOP"],
                "layers": [{"layer": 11, "datatype": 0}],
                "layer_shape_counts": {"11/0": {"boxes": 1, "total": 1}},
                "bbox_dbu_of": {"TOP": [0, 0, 20000, 20000]},
            }
        return {"ok": True}

    ctx = ToolContext(
        klink_call=_fake_klink,
        active_cell="TOP",
        dbu=0.001,
        tech_profile={"layers": {"11/0": {"name": "M1"}}},
    )

    r_aud = audit_tool.handler(
        {"mfg_grid_um": 0.01, "density_bounds": {"M1": [0.20, 0.70]}, "golden_cell": "TOP_GOLDEN"},
        ctx,
    )
    assert r_aud.ok is True
    assert r_aud.verify_status == "failed"
    aud_d = json.loads(r_aud.model_text)
    by_id = {c["id"]: c for c in aud_d["checks"]}
    assert by_id["reserved_leaks"]["status"] == "warning" and by_id["reserved_leaks"]["count"] == 1
    assert by_id["unflattened_pcells"]["status"] == "warning" and "CIRCLE$1" in by_id["unflattened_pcells"]["proxy_cells"]
    assert by_id["cell_hygiene"]["status"] == "warning" and "EMPTY_TMP" in by_id["cell_hygiene"]["empty_cells"]
    assert by_id["off_grid"]["status"] == "failed"
    assert by_id["layer_density"]["status"] == "failed"  # 10% < 20% bound
    assert by_id["golden_xor"]["status"] == "warning" and by_id["golden_xor"]["equal"] is False

    # layout_diff cell-vs-cell XOR
    r_dx = diff_tool.handler({"cell_a": "TOP", "cell_b": "TOP_GOLDEN", "layers": ["M1"]}, ctx)
    assert r_dx.ok is True
    dx_d = json.loads(r_dx.model_text)
    assert dx_d["mode"] == "cell_xor" and dx_d["equal"] is False
    assert [p for m, p in calls if m == "geometry.cell_xor"][-1]["layers"] == ["11/0"]
    assert [p for m, p in calls if m == "view.highlight"][-1]["color"] == "#D946EF"

    # layout_diff external GDS structural diff
    r_de = diff_tool.handler({"reference_gds_path": str(ref_gds)}, ctx)
    assert r_de.ok is True
    de_d = json.loads(r_de.model_text)
    assert de_d["mode"] == "external_structural_diff"
    assert "999/99" in de_d["added_layers"]


def test_scaffold_team_dir_and_standalone_cli_doctor(tmp_path: Path):
    import os
    import subprocess
    from agent_core.memory.store import load_project_team_baseline, scaffold_project_team_dir

    # Generic Downloads folder must be rejected
    dl = tmp_path / "Downloads"
    dl.mkdir()
    bad = scaffold_project_team_dir(dl)
    assert bad["ok"] is False

    # Valid project folder scaffolds cleanly and immediately feeds load_project_team_baseline
    proj = tmp_path / "asic_tapeout_repo"
    proj.mkdir()
    ok1 = scaffold_project_team_dir(
        proj,
        label="模拟版图一组",
        tech_entries=[{"title": "M1 密度规范", "content": "M1 覆盖率维持在 25%~65%"}],
    )
    assert ok1["ok"] is True
    assert len(ok1["created"]) == 3
    # Second run preserves existing files without overwriting
    ok2 = scaffold_project_team_dir(proj, label="不应覆盖")
    assert ok2["ok"] is True and len(ok2["created"]) == 0 and len(ok2["skipped"]) == 3

    gds = proj / "top.gds"
    gds.write_bytes(b"")
    tb = load_project_team_baseline(str(gds))
    assert "模拟版图一组" in tb["summary"]
    assert "M1 密度规范" in tb["summary"]

    # Standalone CLI Doctor subprocess works directly even without KLayout running!
    cli_proj = tmp_path / "cli_repo"
    cli_proj.mkdir()
    bundle_zip = tmp_path / "cli_support.zip"
    env = dict(os.environ)
    env["AGENT_CHANNEL_HOME"] = str(tmp_path / "agent_home")
    env["PYTHONIOENCODING"] = "utf-8"

    p_init = subprocess.run(
        [sys.executable, str(PLUGIN_PYTHON / "agent_core" / "diagnostics.py"), "--init-team-dir", str(cli_proj), "--team-label", "CLI团队", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert p_init.returncode == 0
    assert json.loads(p_init.stdout)["ok"] is True
    assert (cli_proj / ".klayout-agent" / "team_rules.md").is_file()

    p_doc = subprocess.run(
        [sys.executable, str(PLUGIN_PYTHON / "agent_core" / "diagnostics.py"), "--klink-port", "59999", "--export-bundle", str(bundle_zip), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert p_doc.returncode in (0, 2)
    doc_out = json.loads(p_doc.stdout)
    assert len(doc_out["doctor"]["checks"]) == 6
    assert doc_out["bundle"]["ok"] is True and bundle_zip.is_file()


def test_dock_slash_commands_and_composer_history_wiring():
    dock_src = (PLUGIN_PYTHON / "agent_channel" / "dock.py").read_text(encoding="utf-8")
    comp_src = (PLUGIN_PYTHON / "agent_channel" / "ui" / "composer.py").read_text(encoding="utf-8")
    for cmd in ("/inspect", "/audit", "/drc", "/lvs", "/net", "/fill", "/diff", "/25d", "/doctor", "/export", "/new"):
        assert f'"{cmd}"' in dock_src
    assert "def _on_composer_text_changed(" in dock_src
    assert "def record_history(" in comp_src and "def _browse_history(" in comp_src






