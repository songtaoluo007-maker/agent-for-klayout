"""External-team Environment Doctor & Sanitized Support Bundle Exporter (v5.1).

Provides 6-point local diagnostics (KLayout edit mode, klink TCP bridge,
Python/Pillow runtime deps, LLM backend readiness/latency, Vision Critic &
access policy compatibility, and current layout/tech discovery) plus a
strictly anonymized `.zip` support bundle safe to share across teams.
"""

from __future__ import annotations

from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import platform
import re
import sys
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.request
import zipfile

# Allow direct script execution (`python plugin/python/agent_core/diagnostics.py`)
if __name__ == "__main__" and not __package__:
    _pkg_root = str(Path(__file__).resolve().parent.parent)
    if _pkg_root not in sys.path:
        sys.path.insert(0, _pkg_root)
    __package__ = "agent_core"

from . import __version__
from .memory.schema import sanitize_memory_text
from .session_store import config_path, load_provider_settings, sanitize_text, store_root

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_\-]{12,}|Bearer\s+[A-Za-z0-9._\-]{12,})",
    re.I,
)
_KV_SECRET_RE = re.compile(
    r'("?(?:api_?key|token|secret|password|authorization)"?\s*[:=]\s*"?)([^",\s\r\n}]+)',
    re.I,
)
_LOOPBACK_PREFIXES = (
    "http://127.0.0.1",
    "http://localhost",
    "http://[::1]",
    "https://127.0.0.1",
    "https://localhost",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_loopback_url(url: str) -> bool:
    low = str(url or "").strip().lower()
    return any(low.startswith(p) for p in _LOOPBACK_PREFIXES)


def anonymize_text(text: Any, limit: int = 8000) -> str:
    """Redact API keys, tokens, home paths, usernames, and raw polygon/image dumps."""
    raw = sanitize_text(text, limit=limit)
    raw = sanitize_memory_text(raw, limit=limit)
    raw = _SECRET_RE.sub("[REDACTED_SECRET]", raw)
    raw = _KV_SECRET_RE.sub(r"\1[REDACTED]", raw)

    # Replace local user home directory & username with neutral placeholders
    homes = []
    for env_k in ("USERPROFILE", "HOME"):
        v = str(os.environ.get(env_k) or "").strip()
        if v and len(v) >= 4:
            homes.append(v)
            homes.append(v.replace("\\", "/"))
            homes.append(v.replace("/", "\\"))
    try:
        hp = str(Path.home())
        homes.extend([hp, hp.replace("\\", "/"), hp.replace("/", "\\")])
    except Exception:
        pass
    for h in sorted(set(homes), key=len, reverse=True):
        raw = raw.replace(h, "<USER_HOME>")

    for env_u in ("USERNAME", "USER"):
        u = str(os.environ.get(env_u) or "").strip()
        if u and len(u) >= 3 and u.lower() not in ("root", "user", "local", "admin"):
            raw = re.sub(r"(?i)\b" + re.escape(u) + r"\b", "<USER>", raw)
    return raw


def _anonymize_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(s in kl for s in ("api_key", "apikey", "secret", "password", "token", "authorization")):
                out[str(k)] = "[REDACTED]"
            else:
                out[str(k)] = _anonymize_obj(v)
        return out
    if isinstance(obj, list):
        return [_anonymize_obj(x) for x in obj]
    if isinstance(obj, str):
        return anonymize_text(obj)
    return obj


def _probe_http_endpoint(url: str, headers: Optional[dict[str, str]] = None, timeout: float = 2.5) -> tuple[bool, int, int, str]:
    """Lightweight connectivity probe returning (ok, http_status, latency_ms, detail)."""
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = int(getattr(resp, "status", 200) or 200)
            ms = int(round((time.monotonic() - t0) * 1000))
            return True, code, ms, "HTTP %d (%d ms)" % (code, ms)
    except urllib.error.HTTPError as exc:
        ms = int(round((time.monotonic() - t0) * 1000))
        code = int(exc.code or 0)
        # 401/403 means endpoint is reachable but credentials rejected; 404/405 may mean custom proxy lacks /models
        if code in (401, 403):
            return False, code, ms, "鉴权失败 (HTTP %d，请检查 API Key 是否有效)" % code
        if code in (404, 405):
            return True, code, ms, "端点可达 (HTTP %d，%d ms；接口未开放 /models 列表属正常)" % (code, ms)
        return False, code, ms, "HTTP %d (%d ms)" % (code, ms)
    except Exception as exc:
        ms = int(round((time.monotonic() - t0) * 1000))
        return False, 0, ms, anonymize_text(str(exc), 220)


def run_environment_doctor(
    *,
    edit_mode: Optional[bool] = None,
    klink_port: str = "",
    klink_call: Optional[Callable[[str, Optional[dict], float], Any]] = None,
    layout_path: str = "",
    provider_kind: str = "openai_compat",
    profile: str = "deepseek",
    access_mode: str = "approve",
    memory_store: Any = None,
    probe_network: bool = True,
) -> dict[str, Any]:
    """Run a 6-point external-team health check with actionable Chinese fixes."""
    checks: list[dict[str, Any]] = []

    # 1. KLayout edit mode (-e)
    if edit_mode is True:
        checks.append(
            {
                "id": "edit_mode",
                "title": "KLayout 编辑模式 (-e)",
                "status": "ok",
                "summary": "已处于编辑模式，可正常创建与修改版图",
                "detail": "画布支持原子事务写图与一键撤回。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )
    elif edit_mode is False:
        checks.append(
            {
                "id": "edit_mode",
                "title": "KLayout 编辑模式 (-e)",
                "status": "fail",
                "summary": "当前为只读查看模式，无法执行画图与修错",
                "detail": "KLayout 未带 `-e` 参数启动时，所有写图工具都会被 KLayout 拒绝。",
                "fix_cmd": '& "$env:APPDATA\\KLayout\\klayout_app.exe" -e',
                "fix_hint": "请关闭 KLayout 后使用 `-e` 参数启动（或运行 install.ps1 -CreateShortcut 创建编辑模式快捷方式）。",
            }
        )
    else:
        checks.append(
            {
                "id": "edit_mode",
                "title": "KLayout 编辑模式 (-e)",
                "status": "warn",
                "summary": "未从宿主获取到编辑模式标志",
                "detail": "离线检测模式无法读取 KLayout GUI 标志，请确认启动参数含 `-e`。",
                "fix_cmd": "",
                "fix_hint": "若画图报只读错误，请使用 klayout_app.exe -e 重启。",
            }
        )

    # 2. klink live bridge
    live_info: Optional[dict[str, Any]] = None
    if os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
        checks.append(
            {
                "id": "klink_bridge",
                "title": "klink 画布实时桥接",
                "status": "warn",
                "summary": "当前环境设置了 AGENT_CHANNEL_SKIP_KLINK=1（离线测试模式）",
                "detail": "已跳过 klink TCP 探测。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )
    elif callable(klink_call):
        t0 = time.monotonic()
        try:
            info = klink_call("layout.info", {"verbosity": "summary"}, 2.5)
            ms = int(round((time.monotonic() - t0) * 1000))
            if isinstance(info, dict):
                live_info = info
                port_tag = ("端口 %s" % klink_port) if klink_port else "默认端口"
                has_v = bool(info.get("has_view"))
                checks.append(
                    {
                        "id": "klink_bridge",
                        "title": "klink 画布实时桥接",
                        "status": "ok",
                        "summary": "连接正常（%s · %d ms · %s）" % (port_tag, ms, "已打开视图" if has_v else "当前无打开版图"),
                        "detail": "klink RPC 响应正常，可与当前 KLayout 窗口同步选区与写图。",
                        "fix_cmd": "",
                        "fix_hint": "",
                    }
                )
            else:
                raise RuntimeError("返回数据异常")
        except Exception as exc:
            checks.append(
                {
                    "id": "klink_bridge",
                    "title": "klink 画布实时桥接",
                    "status": "fail",
                    "summary": "无法连接 KLayout klink 插件（端口 %s）" % (klink_port or "8765"),
                    "detail": anonymize_text(str(exc), 200),
                    "fix_cmd": "python -m pip install -U klayout-klink && klink plugin install",
                    "fix_hint": "请确认工具栏右侧有 `K8765` 标志；如未安装请执行命令后用 `-e` 重启 KLayout。",
                }
            )
    else:
        checks.append(
            {
                "id": "klink_bridge",
                "title": "klink 画布实时桥接",
                "status": "warn",
                "summary": "未传入 klink 桥接句柄",
                "detail": "请先等待 Agent 侧栏连接完成后再次体检。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )

    # 3. System Python & runtime dependencies (klink + Pillow)
    py_ver = "%d.%d.%d" % sys.version_info[:3]
    py_ok = sys.version_info >= (3, 10)
    has_klink_pkg = False
    klink_ver = ""
    try:
        mod_k = importlib.import_module("klink")
        has_klink_pkg = True
        klink_ver = str(getattr(mod_k, "__version__", "") or "")
    except Exception:
        has_klink_pkg = False
    has_pil = False
    try:
        importlib.import_module("PIL.Image")
        has_pil = True
    except Exception:
        has_pil = False

    if py_ok and has_klink_pkg and has_pil:
        checks.append(
            {
                "id": "python_deps",
                "title": "系统 Python 与核心依赖",
                "status": "ok",
                "summary": "Python %s · klink %s · Pillow 已就绪" % (py_ver, klink_ver or "已安装"),
                "detail": "自动布线、.lyrdb 解析与隔离层 A1–D4 网格叠加视觉巡检均可正常运行。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )
    elif py_ok and has_klink_pkg and not has_pil:
        checks.append(
            {
                "id": "python_deps",
                "title": "系统 Python 与核心依赖",
                "status": "warn",
                "summary": "Python %s · klink 已就绪，但缺少 Pillow" % py_ver,
                "detail": "基础画图、布线与 DRC 正常，但 `visual_inspect` 的 A1–D4 坐标网格与图例叠加需要 Pillow。",
                "fix_cmd": "python -m pip install pillow",
                "fix_hint": "运行命令安装 Pillow 即可解锁完整视觉巡检标注。",
            }
        )
    else:
        missing = []
        if not py_ok:
            missing.append("Python>=3.10(当前 %s)" % py_ver)
        if not has_klink_pkg:
            missing.append("klayout-klink")
        if not has_pil:
            missing.append("pillow")
        checks.append(
            {
                "id": "python_deps",
                "title": "系统 Python 与核心依赖",
                "status": "fail",
                "summary": "依赖不完整：缺少 %s" % "、".join(missing),
                "detail": "Agent 运行时子进程需要系统 Python 3.10+ 与 klayout-klink、pillow。",
                "fix_cmd": "python -m pip install -U klayout-klink pillow",
                "fix_hint": "安装完成后重启 KLayout 或重新点击诊断。",
            }
        )

    # 4. Main LLM backend & API readiness
    proxy_active = any(
        str(os.environ.get(k) or "").strip()
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
    )
    proxy_note = "已检测到系统代理" if proxy_active else "直连网络（未强制注入本地代理）"
    if provider_kind == "ollama":
        host = str(os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        if probe_network:
            ok_p, _code, _ms, det = _probe_http_endpoint(host + "/api/tags", timeout=2.0)
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (Ollama)",
                    "status": "ok" if ok_p else "fail",
                    "summary": ("本机 Ollama 服务在线（%s）" % det) if ok_p else "无法连接本机 Ollama 服务",
                    "detail": "端点：%s；%s" % (host, proxy_note),
                    "fix_cmd": "" if ok_p else "ollama serve",
                    "fix_hint": "" if ok_p else "请先启动本机 Ollama 并确认已拉取所需模型。",
                }
            )
        else:
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (Ollama)",
                    "status": "ok",
                    "summary": "已选择本机 Ollama（跳过网络探测）",
                    "detail": "端点：%s" % host,
                    "fix_cmd": "",
                    "fix_hint": "",
                }
            )
    else:
        settings = load_provider_settings(profile or "deepseek")
        api_key = str(settings.get("api_key") or "").strip()
        base_url = str(settings.get("base_url") or "https://api.deepseek.com").rstrip("/")
        model = str(settings.get("model") or "deepseek-chat")
        is_local_llm = _is_loopback_url(base_url)

        if not api_key and not is_local_llm:
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (%s)" % (profile or "deepseek"),
                    "status": "fail",
                    "summary": "尚未配置 API 密钥（模型：%s）" % model,
                    "detail": "未在环境变量或 %s 中检测到当前接口的 API Key。" % anonymize_text(str(config_path())),
                    "fix_cmd": "",
                    "fix_hint": "点击左下角模型菜单中的「+ 添加 OpenAI 兼容接口」填入 Base URL、模型名与 API Key 即可。",
                }
            )
        elif access_mode == "secure" and not is_local_llm:
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (%s)" % (profile or "deepseek"),
                    "status": "ok",
                    "summary": "密钥已就绪（模型：%s；安全模式未主动发外网探测）" % model,
                    "detail": "接口地址：%s；%s" % (base_url, proxy_note),
                    "fix_cmd": "",
                    "fix_hint": "",
                }
            )
        elif probe_network:
            probe_url = base_url + ("/models" if base_url.endswith("/v1") else "/v1/models")
            if "deepseek" in base_url.lower():
                probe_url = base_url + "/models"
            hdrs = {"Authorization": "Bearer " + api_key} if api_key else {}
            ok_p, code, _ms, det = _probe_http_endpoint(probe_url, headers=hdrs, timeout=2.5)
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (%s)" % (profile or "deepseek"),
                    "status": "ok" if ok_p else "fail",
                    "summary": ("接口连通正常 · %s · %s" % (model, det)) if ok_p else ("接口连通失败 · %s" % det),
                    "detail": "接口地址：%s；%s" % (base_url, proxy_note),
                    "fix_cmd": "",
                    "fix_hint": ""
                    if ok_p
                    else (
                        "请核对 API Key、Base URL 或企业网络代理设置（可在左下角模型菜单中重新配置接口）。"
                        if code in (0, 401, 403)
                        else "请稍后重试或切换备用接口。"
                    ),
                }
            )
        else:
            checks.append(
                {
                    "id": "llm_backend",
                    "title": "主对话大模型接口 (%s)" % (profile or "deepseek"),
                    "status": "ok",
                    "summary": "配置已就绪（模型：%s）" % model,
                    "detail": "接口地址：%s；%s" % (base_url, proxy_note),
                    "fix_cmd": "",
                    "fix_hint": "",
                }
            )

    # 5. Vision Critic & Access Policy
    vp = ""
    if memory_store is not None:
        try:
            vp = str((memory_store.load_settings() or {}).get("vision_profile") or "").strip()
        except Exception:
            vp = ""
    vp_low = vp.lower()
    is_local_vlm = vp_low in ("ollama", "qwen", "local")
    if vp and not is_local_vlm and vp_low not in ("none", "off", "follow"):
        try:
            vs = load_provider_settings(vp)
            is_local_vlm = _is_loopback_url(str(vs.get("base_url") or ""))
        except Exception:
            is_local_vlm = False

    if access_mode == "secure":
        if vp and not is_local_vlm and vp_low not in ("none", "off", "follow"):
            checks.append(
                {
                    "id": "vision_policy",
                    "title": "视觉巡检与安全权限策略",
                    "status": "warn",
                    "summary": "安全模式下已自动拦截云端视觉模型（%s）" % vp,
                    "detail": "安全模式严格禁止外发截图；如需离线审图，请在「记忆 → 硬盘与隐私治理」切换为本机 Ollama 多模态模型。",
                    "fix_cmd": "",
                    "fix_hint": "打开顶部「记忆」→「硬盘与隐私治理」切换为本机 Ollama 视觉模型。",
                }
            )
        else:
            checks.append(
                {
                    "id": "vision_policy",
                    "title": "视觉巡检与安全权限策略",
                    "status": "ok",
                    "summary": "安全访问模式生效中（零外网发图 · %s）" % ("本地离线 VLM 可用" if is_local_vlm else "纯几何验证"),
                    "detail": "敏感版图截图与后台反思严格限制在本机运行。",
                    "fix_cmd": "",
                    "fix_hint": "",
                }
            )
    else:
        mode_cn = {"local": "完全本地", "approve": "审批访问"}.get(access_mode, access_mode)
        vp_desc = ("独立视觉模型：" + vp) if (vp and vp_low not in ("none", "off", "follow")) else "跟随主模型或纯预处理"
        checks.append(
            {
                "id": "vision_policy",
                "title": "视觉巡检与安全权限策略",
                "status": "ok",
                "summary": "权限模式：%s · %s" % (mode_cn, vp_desc),
                "detail": "可在左下角切换权限，或在「记忆 → 硬盘与隐私治理」单独绑定视觉巡检模型。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )

    # 6. Current layout & tech/team baseline awareness
    eff_layout = str(layout_path or (live_info or {}).get("file") or "").strip()
    if eff_layout and eff_layout not in ("unsaved", "(未保存)"):
        try:
            from .knowledge.tech_ingest import discover_and_ingest_tech

            ing = discover_and_ingest_tech(layout_path=eff_layout)
            l_cnt = int(ing.get("layer_count") or 0)
            r_cnt = int(ing.get("rule_count") or 0)
            srcs = [Path(s).name for s in (ing.get("sources") or []) if s]
            if l_cnt > 0 or r_cnt > 0:
                checks.append(
                    {
                        "id": "tech_context",
                        "title": "当前版图与工艺文件感知",
                        "status": "ok",
                        "summary": "已识别 %s（%d 层 · %d 条显式 DRC 规则）" % (Path(eff_layout).name, l_cnt, r_cnt),
                        "detail": "已加载工艺文件：%s" % ("、".join(srcs[:6]) or "活窗口层表"),
                        "fix_cmd": "",
                        "fix_hint": "",
                    }
                )
            else:
                checks.append(
                    {
                        "id": "tech_context",
                        "title": "当前版图与工艺文件感知",
                        "status": "warn",
                        "summary": "已打开 %s，但工程目录中未发现 .lyp / .lyt / .drc 工艺文件" % Path(eff_layout).name,
                        "detail": "Agent 仍可直接操作该版图；放入配套 .lyp/.drc 或导入「团队工艺包」后可直接用物理层名（如 M1/VIA1）。",
                        "fix_cmd": "",
                        "fix_hint": "将产线 .lyp/.drc 放入当前工程的 tech/ 或根目录，或在「记忆 → 工艺与避坑」导入团队工艺包。",
                    }
                )
        except Exception as exc:
            checks.append(
                {
                    "id": "tech_context",
                    "title": "当前版图与工艺文件感知",
                    "status": "warn",
                    "summary": "工艺文件扫描遇到轻微异常",
                    "detail": anonymize_text(str(exc), 200),
                    "fix_cmd": "",
                    "fix_hint": "",
                }
            )
    else:
        checks.append(
            {
                "id": "tech_context",
                "title": "当前版图与工艺文件感知",
                "status": "ok",
                "summary": "当前为新建/未保存画布（打开任意 GDS 后自动匹配工艺档）",
                "detail": "支持直接新建单元画图，或在 KLayout 中打开已有 GDS/OAS 版图。",
                "fix_cmd": "",
                "fix_hint": "",
            }
        )

    n_fail = sum(1 for c in checks if c["status"] == "fail")
    n_warn = sum(1 for c in checks if c["status"] == "warn")
    n_ok = sum(1 for c in checks if c["status"] == "ok")
    if n_fail > 0:
        overall = "fail"
        summary = "发现 %d 项异常、%d 项提醒（%d/%d 项通过）" % (n_fail, n_warn, n_ok, len(checks))
    elif n_warn > 0:
        overall = "warn"
        summary = "核心可用，有 %d 项可优化提醒（%d/%d 项通过）" % (n_warn, n_ok, len(checks))
    else:
        overall = "ok"
        summary = "全部 %d/%d 项体检通过，环境状态良好！" % (n_ok, len(checks))

    return {
        "ok": True,
        "overall": overall,
        "summary": summary,
        "checked_at": _utc_now(),
        "version": __version__,
        "checks": checks,
    }


def export_support_bundle(
    zip_path: Path,
    *,
    doctor_report: Optional[dict[str, Any]] = None,
    recent_errors: Optional[list[str]] = None,
    memory_store: Any = None,
    access_mode: str = "approve",
    extra_meta: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Export a strictly anonymized `.zip` diagnostic bundle for external-team troubleshooting.

    Guarantees:
    - ZERO `config.json` / API keys / Bearer tokens
    - ZERO personal/project memory text or chat logs
    - ZERO GDS geometry coordinates or screenshots
    - Local usernames & home directories replaced with `<USER>` / `<USER_HOME>`
    """
    dest = Path(zip_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    tool_stats: dict[str, int] = {}
    try:
        from .tools.registry import build_default_registry

        reg = build_default_registry()
        tool_stats = {
            "registered": len(reg._tools),
            "llm_exposed": len(reg.openai_tools()),
            "mcp_exposed": len(reg.mcp_tools()),
        }
    except Exception:
        tool_stats = {}

    runtime_meta = {
        "schema": "klayout-agent-support-bundle-v1",
        "exported_at": _utc_now(),
        "agent_version": __version__,
        "platform": platform.platform(),
        "python_version": "%d.%d.%d" % sys.version_info[:3],
        "access_mode": access_mode,
        "proxy_configured": any(
            str(os.environ.get(k) or "").strip()
            for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
        ),
        "tools": tool_stats,
        "store_root": anonymize_text(str(store_root())),
    }
    if isinstance(extra_meta, dict):
        runtime_meta["extra"] = _anonymize_obj(extra_meta)

    storage_summary: dict[str, Any] = {}
    if memory_store is not None:
        try:
            st = memory_store.storage_stats()
            buckets = st.get("buckets") or {}
            storage_summary = {
                "total_bytes": int(st.get("total_bytes") or 0),
                "buckets": {
                    k: {"bytes": int(v.get("bytes") or 0), "files": int(v.get("files") or 0)}
                    for k, v in buckets.items()
                    if isinstance(v, dict)
                },
                "tech_profile_count": len(memory_store.list_tech_profiles()),
            }
        except Exception:
            storage_summary = {}

    clean_doctor = _anonymize_obj(doctor_report or {})
    err_lines = [anonymize_text(line, limit=1000) for line in (recent_errors or [])[-30:]]
    err_text = "\n".join(err_lines) if err_lines else "(近期无报错记录)"

    readme = (
        "Agent Channel for KLayout 脱敏故障诊断包\n"
        "========================================\n"
        "本压缩包仅包含环境体检状态、版本号、存储容量计数与脱敏报错摘要。\n"
        "已自动剔除 config.json、所有 API 密钥/Token、对话原文、个人记忆原文与版图几何顶点。\n"
    )

    with zipfile.ZipFile(str(dest), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt", readme.encode("utf-8"))
        zf.writestr("runtime_meta.json", json.dumps(runtime_meta, ensure_ascii=False, indent=2).encode("utf-8"))
        zf.writestr("doctor_report.json", json.dumps(clean_doctor, ensure_ascii=False, indent=2).encode("utf-8"))
        zf.writestr("storage_summary.json", json.dumps(storage_summary, ensure_ascii=False, indent=2).encode("utf-8"))
        zf.writestr("recent_errors.txt", err_text.encode("utf-8"))

    return {"ok": True, "path": str(dest), "files": 5}


def cli_main(argv: Optional[list[str]] = None) -> int:
    """Standalone headless CLI Doctor & `.klayout-agent/` team initializer (works even without KLayout open)."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="klayout-agent-doctor",
        description="Agent Channel for KLayout 独立命令行环境体检、脱敏排障包导出与团队规范初始化工具",
    )
    parser.add_argument("--probe-network", action="store_true", help="主动探测主模型 API 连通性与延迟（安全模式自动跳过）")
    parser.add_argument("--klink-port", default="8765", help="检测已运行 KLayout 的 klink TCP 端口（默认 8765）")
    parser.add_argument("--profile", default="deepseek", help="待检测模型配置档（默认 deepseek）")
    parser.add_argument("--access-mode", default="", help="覆盖权限模式（local / approve / secure）")
    parser.add_argument("--export-bundle", default="", help="导出严格脱敏的排障压缩包路径（.zip）")
    parser.add_argument("--init-team-dir", default="", help="在指定工程根目录初始化 .klayout-agent/ 团队规范目录")
    parser.add_argument("--team-label", default="", help="配合 --init-team-dir 使用的团队/工艺标签名")
    parser.add_argument("--json", dest="as_json", action="store_true", help="以 JSON 格式输出（便于自动化脚本集成）")
    ns = parser.parse_args(argv)

    # Mode 1: Initialize `.klayout-agent/` team project directory
    if ns.init_team_dir:
        from .memory.store import scaffold_project_team_dir

        res = scaffold_project_team_dir(Path(ns.init_team_dir), label=ns.team_label)
        if ns.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print("已初始化团队工程规范目录：%s" % res.get("dir"))
            if res.get("created"):
                print("  新建文件：%s" % ", ".join(res["created"]))
            if res.get("skipped"):
                print("  保留已有：%s" % ", ".join(res["skipped"]))
        else:
            print("初始化失败：%s" % res.get("error"), file=sys.stderr)
        return 0 if res.get("ok") else 1

    # Mode 2: 6-point headless Environment Doctor (+ optional Support Bundle)
    from access_policy import load_access_mode
    from .memory.store import MemoryStore

    access_mode = (ns.access_mode or load_access_mode() or "approve").strip()
    mstore = MemoryStore(store_root())

    def _cli_klink_call(method: str, params: Optional[dict] = None, timeout: float = 2.0) -> Any:
        from klink import KLinkClient

        with KLinkClient(port=int(ns.klink_port)) as cli:
            return cli.call(method, params or {}, timeout=timeout)

    report = run_environment_doctor(
        edit_mode=None,
        klink_port=str(ns.klink_port),
        klink_call=_cli_klink_call,
        provider_kind="openai_compat",
        profile=str(ns.profile or "deepseek"),
        access_mode=access_mode,
        memory_store=mstore,
        probe_network=bool(ns.probe_network),
    )

    bundle_res: Optional[dict[str, Any]] = None
    if ns.export_bundle:
        bundle_res = export_support_bundle(
            Path(ns.export_bundle),
            doctor_report=report,
            memory_store=mstore,
            access_mode=access_mode,
            extra_meta={"invoked_from": "cli_doctor"},
        )

    if ns.as_json:
        out = {"doctor": report}
        if bundle_res is not None:
            out["bundle"] = bundle_res
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        icons = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]"}
        print("Agent Channel for KLayout v%s — 环境体检报告 (%s)" % (__version__, report.get("overall", "").upper()))
        print("=" * 68)
        for chk in report.get("checks") or []:
            st = str(chk.get("status") or "warn")
            print("%s %s — %s" % (icons.get(st, "[INFO]"), chk.get("title"), chk.get("summary")))
            if chk.get("fix_cmd") and st != "ok":
                print("       修复命令: %s" % chk["fix_cmd"])
        if bundle_res is not None:
            print("-" * 68)
            print("已导出脱敏排障包：%s（含 %d 个脱敏文件）" % (bundle_res.get("path"), int(bundle_res.get("files") or 0)))

    return 0 if report.get("overall") != "fail" else 2


if __name__ == "__main__":
    sys.exit(cli_main())

