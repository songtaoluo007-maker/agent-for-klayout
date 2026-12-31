"""Autonomous single-loop KLayout Agent Harness (true streaming + visual/DRC closed loop)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Optional

from access_policy import DECISION_ASK, DECISION_DENY, decide, deny_message

from urllib.parse import urlparse

from .context_engine import ContextEngine, strip_prior_turn_reasoning
from .events import (
    RISK_DESTRUCTIVE,
    RISK_EXTERNAL,
    RISK_MUTATE,
    RISK_PERSIST,
    RISK_READ,
    RISK_VIEW,
    TurnCheckpoint,
    make_memory_used,
    make_moved_project_notice,
    make_status_notice,
    make_text_delta,
    make_thought_delta,
    make_thought_done,
    make_tool_call,
    make_tool_update,
    make_turn_checkpoint,
    make_usage_update,
)
from .memory.diff_observer import capture_region_snapshot, compute_canvas_delta
from .memory.schema import SCOPE_PROJECT, EpisodeRecord
from .memory.store import MemoryStore
from .memory.tech_fingerprint import extract_layer_set
from .providers.base import BaseProvider, ProviderUsage
from .session_store import SessionStore, sanitize_text
from .tools.registry import RISK_META, ToolContext, ToolDef, ToolRegistry, ToolResult, union_bboxes

DEFAULT_MAX_ROUNDS = 24
_READ_GROUP_RISKS = frozenset({RISK_READ, RISK_VIEW})


def _args_preview(args: dict[str, Any], limit: int = 120) -> str:
    if not args:
        return ""
    bits = []
    for k, v in args.items():
        if k in ("code", "items", "boxes_um", "points_um"):
            if isinstance(v, list):
                bits.append("%s=[%d项]" % (k, len(v)))
            else:
                bits.append("%s=…" % k)
            continue
        s = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        if len(s) > 40:
            s = s[:37] + "…"
        bits.append("%s=%s" % (k, s))
    joined = ", ".join(bits)
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


_FENCE_JSON_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S | re.I)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _parse_args(raw: Any) -> tuple[Optional[dict[str, Any]], str]:
    """Parse tool-call JSON arguments with tolerant cleanup for open-source/local LLMs."""
    if isinstance(raw, dict):
        return raw, ""
    text = str(raw or "{}").strip() or "{}"
    candidates = [text]
    m = _FENCE_JSON_RE.match(text)
    if m:
        candidates.append(m.group(1).strip())
    # Also try extracting outermost `{ ... }` if model emitted stray wrapper text
    if "{" in text and "}" in text:
        l_idx = text.find("{")
        r_idx = text.rfind("}")
        if r_idx > l_idx:
            candidates.append(text[l_idx : r_idx + 1].strip())

    last_err: Optional[Exception] = None
    for cand in candidates:
        for variant in (cand, _TRAILING_COMMA_RE.sub(r"\1", cand)):
            try:
                parsed = json.loads(variant)
                if isinstance(parsed, dict):
                    return parsed, ""
                return None, "工具参数必须是 JSON 对象"
            except json.JSONDecodeError as exc:
                last_err = exc
    return None, "JSON 参数解析失败：%s" % last_err


_VERIFY_CATEGORY_BY_TOOL = {
    "drc_run": "drc",
    "drc_apply_fix": "drc",
    "layout_verify": "geometry",
    "tapeout_audit": "audit",
    "lvs_run": "lvs",
    "route_auto": "route",
    "layout_diff": "diff",
    "net_trace": "connectivity",
    "visual_inspect": "vision",
}
_VERIFY_SEVERITY = {
    "none": 0,
    "passed": 1,
    "warning": 2,
    "incomplete": 3,
    "needs_recheck": 4,
    "failed": 5,
}


def _recompute_checkpoint_verification(checkpoint: TurnCheckpoint) -> None:
    """Aggregate per-category verification states so one passing check never erases an unresolved failure."""
    by_cat = checkpoint.verify_by_category
    if not by_cat:
        checkpoint.verify_status = "none"
        checkpoint.verify_summary = ""
        return
    worst = "none"
    worst_rank = 0
    bad_summaries: list[str] = []
    ok_summaries: list[str] = []
    for _cat, rec in by_cat.items():
        st = str(rec.get("status") or "none")
        rk = _VERIFY_SEVERITY.get(st, 0)
        if rk > worst_rank:
            worst_rank = rk
            worst = st
        sm = str(rec.get("summary") or "").strip()
        if sm:
            if rk >= 2:
                bad_summaries.append(sm)
            else:
                ok_summaries.append(sm)
    # Any category awaiting re-check after a subsequent write prevents overall status from becoming "passed"
    checkpoint.verify_status = "incomplete" if worst == "needs_recheck" else worst
    parts = bad_summaries + ok_summaries
    checkpoint.verify_summary = "；".join(parts[:3])


def is_local_provider(provider: Any) -> tuple[bool, str]:
    """Verify whether an LLM provider targets strictly local loopback (required in `secure` mode).

    Returns (is_local, endpoint_description).
    Offline unit-test fake env modes are respected ONLY for their matching concrete providers.
    """
    from .providers.ollama import OllamaProvider
    from .providers.openai_compat import OpenAICompatProvider

    if isinstance(provider, OpenAICompatProvider) and (os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE") or "").strip():
        return True, "offline-fake"
    if isinstance(provider, OllamaProvider) and (os.environ.get("AGENT_CHANNEL_QWEN_FAKE") or "").strip():
        return True, "offline-fake"

    raw_url = str(getattr(provider, "base_url", "") or getattr(provider, "host", "") or "").strip()
    if raw_url:
        try:
            parsed = urlparse(raw_url if "://" in raw_url else ("http://" + raw_url))
            host = (parsed.hostname or "").strip().lower()
        except Exception:
            host = ""
        if host in ("127.0.0.1", "localhost", "::1"):
            return True, raw_url
        return False, raw_url

    explicit_local = getattr(provider, "is_local", None)
    if explicit_local is not None:
        return bool(explicit_local), str(getattr(provider, "name", "provider"))
    return True, str(getattr(provider, "name", "in-memory-provider"))


class AgentHarness:
    """Executes one complete autonomous user turn with real-time streaming & checkpoints."""

    def __init__(
        self,
        *,
        provider: BaseProvider,
        registry: ToolRegistry,
        store: SessionStore,
        klink_call: Callable[[str, Optional[dict], float], Any],
        emit_update: Callable[[dict[str, Any]], None],
        request_permission: Callable[[dict[str, Any]], str],
        ask_user: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
        memory_store: Optional[MemoryStore] = None,
        vision_critic_fn: Optional[Callable[[str, str], dict[str, Any]]] = None,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        session_state: Optional[dict[str, Any]] = None,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.store = store
        self.klink_call = klink_call
        self.emit_update = emit_update
        self.request_permission = request_permission
        self.ask_user = ask_user
        self.memory_store = memory_store
        self.vision_critic_fn = vision_critic_fn
        self.max_rounds = int(max_rounds or DEFAULT_MAX_ROUNDS)
        self.context = ContextEngine(store)
        self._session_state: dict[str, Any] = session_state if isinstance(session_state, dict) else {}
        self._turn_seq = 0

    def _probe_live_context(self, access_mode: str) -> tuple[Optional[dict[str, Any]], str]:
        """Snapshot local KLayout metadata & selection on turn 0 in all access modes.

        This only reads local in-window metadata (file, active cell, dbu, layer list,
        selection count) — no disk writes, no polygon vertex dumps, no network egress.
        """
        if os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
            return None, ""
        live_info: Optional[dict[str, Any]] = None
        sel_summary = ""
        try:
            info = self.klink_call("layout.info", {"verbosity": "normal"}, 4.0)
            if isinstance(info, dict):
                live_info = info
        except Exception:
            live_info = None
        try:
            sel = self.klink_call("selection.get", {"limit": 20}, 3.0)
            if isinstance(sel, dict) and int(sel.get("count") or 0) > 0:
                from .tools.observe import summarize_selection

                dbu = float((live_info or {}).get("dbu") or 0.001)
                sel_info = summarize_selection(sel, dbu=dbu, live_info=live_info, max_items=20)
                sel_summary = sel_info.get("summary_text") or ("%d 个对象" % int(sel.get("count") or 0))
        except Exception:
            sel_summary = ""
        return live_info, sel_summary

    def run_turn(
        self,
        user_text: str,
        *,
        access_mode: str = "approve",
        effort: str = "none",
        image_data_urls: Optional[list[str]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        cancel = cancel_event or threading.Event()
        self._turn_seq += 1
        turn_id = "turn_%d_%d" % (int(time.time() * 1000), self._turn_seq)
        checkpoint = TurnCheckpoint(turn_id=turn_id, layout_path=self.store.layout_path)
        ask_user_qa: list[dict[str, Any]] = []

        # Enforce strict local-only LLM boundary in `secure` mode BEFORE sending any layout context
        if access_mode == "secure":
            ok_local, endpoint_desc = is_local_provider(self.provider)
            if not ok_local:
                block_msg = (
                    "🔒 安全访问模式（零出网）已拦截本次请求：当前主模型端点 `%s` 属于非本机外部服务，"
                    "为防止版图上下文与对话历史外发，已拒绝发送任何数据。\n\n"
                    "请任选其一后重试：\n"
                    "1. 切换为本机 Ollama（`http://127.0.0.1:11434`）或本机 loopback OpenAI 兼容端点；\n"
                    "2. 或将权限模式改为「审批访问 / 完全本地访问」后再使用云端模型。"
                ) % endpoint_desc
                self.emit_update(make_text_delta(block_msg))
                self.store.append_record("user", user_text)
                self.store.append_record(
                    "assistant",
                    block_msg,
                    extra={"model": getattr(self.provider, "model", ""), "ended": "blocked_secure_mode"},
                )
                return {
                    "stopReason": "blocked_secure_mode",
                    "text": block_msg,
                    "usage": ProviderUsage().to_dict(),
                    "tool_rounds": 0,
                    "checkpoint": checkpoint.to_dict(),
                    "episode": None,
                    "previous_episode": None,
                    "recent_episodes": [],
                    "tech_info": {},
                }

        def _tracked_ask_user(payload: dict[str, Any]) -> dict[str, Any]:
            reply = self.ask_user(payload) if self.ask_user else {"cancelled": True}
            if isinstance(reply, dict):
                ans = str(reply.get("answer") or "").strip()
                sel = reply.get("selected") or []
                if not ans and sel:
                    ans = "、".join(str(x) for x in sel)
                ask_user_qa.append(
                    {
                        "question": str(payload.get("question") or ""),
                        "answer": ans,
                        "selected": list(sel),
                        "cancelled": bool(reply.get("cancelled")),
                    }
                )
            return reply if isinstance(reply, dict) else {}

        ctx = ToolContext(
            klink_call=self.klink_call,
            layout_path=self.store.layout_path,
            access_mode=access_mode,
            emit_update=self.emit_update,
            ask_user=_tracked_ask_user if self.ask_user is not None else None,
            checkpoint=checkpoint,
            vision_critic_fn=self.vision_critic_fn,
        )

        live_info, sel_summary = self._probe_live_context(access_mode)
        if isinstance(live_info, dict):
            live_file = str(live_info.get("file") or "").strip()
            if live_info.get("has_view") and live_file and (not ctx.layout_path or ctx.layout_path == "unsaved"):
                ctx.layout_path = live_file
                self.store = self.store.rebind(live_file)
                self.context = ContextEngine(self.store)
                checkpoint.layout_path = self.store.layout_path
            if live_info.get("cell"):
                ctx.active_cell = str(live_info["cell"])
            try:
                dbu = float(live_info.get("dbu") or 0.001)
                if dbu > 0:
                    ctx.dbu = dbu
            except (TypeError, ValueError):
                pass

        # Restore cross-turn DRC cache strictly bound to unique document identity (`project_id`,
        # which isolates BOTH saved GDS paths AND distinct unsaved tabs!), revision, active cell,
        # live geometry fingerprint, and undo/redo stack boundary (catching host manual edits/undo/redo!).
        from .tools.verify import capture_cell_geometry_fingerprint, read_edit_status_sig

        doc_cache_key = self.store.project_id
        revs = self._session_state.setdefault("revisions", {})
        cur_rev = int(revs.get(doc_cache_key) or 0)
        drc_cache_map = self._session_state.setdefault("drc_cache", {})

        def _get_doc_drc_bucket() -> dict[str, Any]:
            rec = drc_cache_map.get(doc_cache_key)
            if not isinstance(rec, dict):
                rec = {"code": "", "by_cell": {}}
                drc_cache_map[doc_cache_key] = rec
            elif "by_cell" not in rec or not isinstance(rec.get("by_cell"), dict):
                # Migrate legacy single-slot cache entry cleanly into `by_cell`
                legacy_cell = str(rec.get("cell") or "")
                by_c: dict[str, dict[str, Any]] = {}
                if rec.get("report") is not None:
                    by_c[legacy_cell] = dict(rec)
                rec = {"code": str(rec.get("code") or ""), "by_cell": by_c}
                drc_cache_map[doc_cache_key] = rec
            return rec

        def _invalidate_all_doc_drc_reports() -> None:
            bucket = drc_cache_map.get(doc_cache_key)
            if isinstance(bucket, dict):
                if isinstance(bucket.get("by_cell"), dict):
                    for crec in bucket["by_cell"].values():
                        if isinstance(crec, dict):
                            crec["report"] = None
                            crec["stale"] = True
                bucket["report"] = None
                bucket["stale"] = True

        def _sync_live_active_cell() -> str:
            if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                ctx.refresh_layout_meta()
            return str(ctx.active_cell or "").strip()

        def _check_drc_cache_fresh(cached_rec: dict[str, Any], active_cell: str) -> tuple[bool, bool]:
            """Verify cached DRC report still matches live document revision, exact active cell, geometry, and edit stack."""
            cached_cell = str(cached_rec.get("cell") or "").strip()
            cur_c = str(active_cell or "").strip()
            rep = cached_rec.get("report")
            rep_cell = str(rep.get("cell") or rep.get("top_cell") or "").strip() if isinstance(rep, dict) else ""
            # Strict cross-cell isolation: when live cell is known, cached cell and report cell MUST match it!
            if cur_c:
                cell_ok = (cached_cell == cur_c) and (not rep_cell or rep_cell == cur_c)
            else:
                cell_ok = (not rep_cell) or (not cached_cell) or (rep_cell == cached_cell)
            rev_ok = int(cached_rec.get("revision") or 0) == cur_rev
            geom_ok = True
            edit_ok = True
            if rep and rev_ok and cell_ok and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                cached_ghash = str(cached_rec.get("geom_hash") or "")
                if cached_rec.get("geom_complete") and cached_ghash:
                    live_fp = capture_cell_geometry_fingerprint(self.klink_call, cur_c or cached_cell)
                    if (
                        (not live_fp.get("available"))
                        or (not live_fp.get("complete"))
                        or (live_fp.get("hash") != cached_ghash)
                    ):
                        geom_ok = False
                elif cached_rec.get("geom_available"):
                    # Geometry fingerprint at DRC time was incomplete (e.g. instance.query failed, >64 cells, or truncated):
                    # never blindly serve stale hierarchical/large-cell DRC candidates without rechecking!
                    geom_ok = False
                cached_esig = cached_rec.get("edit_sig")
                if cached_esig is not None:
                    live_esig = read_edit_status_sig(self.klink_call)
                    if live_esig is None or tuple(live_esig) != tuple(cached_esig):
                        edit_ok = False
            return bool(rev_ok and cell_ok and geom_ok and edit_ok), bool(geom_ok and edit_ok)

        doc_drc_bucket = _get_doc_drc_bucket()
        if doc_drc_bucket.get("code"):
            ctx.last_drc_code = str(doc_drc_bucket.get("code") or "")
        init_cell_key = str(ctx.active_cell or "").strip()
        cached_drc = doc_drc_bucket["by_cell"].get(init_cell_key)
        if cached_drc is None and not init_cell_key and os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
            cached_drc = doc_drc_bucket["by_cell"].get(str(doc_drc_bucket.get("cell") or "").strip())
        if isinstance(cached_drc, dict):
            if cached_drc.get("code") and not ctx.last_drc_code:
                ctx.last_drc_code = str(cached_drc.get("code") or "")
            is_fresh, live_ok = _check_drc_cache_fresh(cached_drc, init_cell_key)
            if cached_drc.get("report") and is_fresh:
                ctx.last_drc_report = cached_drc.get("report")
                ctx.drc_repair_history = list(cached_drc.get("history") or [])
            else:
                # Document/cell was edited, reverted, or modified out-of-band; keep script for auto-refresh, drop stale clusters!
                ctx.last_drc_report = None
                if not live_ok:
                    cur_rev += 1
                    revs[doc_cache_key] = cur_rev
                    _invalidate_all_doc_drc_reports()
        else:
            ctx.last_drc_report = None

        # v4/v5 Three-Domain Glass-Box Memory + Automatic .lyp/.lyt/.drc Tech Ingest
        tech_info: dict[str, Any] = {}
        tech_label = ""
        tech_ingest_summary = ""
        team_baseline_summary = ""
        personalized_block = ""
        used_memory_ids: list[str] = []
        recent_episodes: list[dict[str, Any]] = []
        previous_episode: Optional[dict[str, Any]] = None
        canvas_delta: Optional[dict[str, Any]] = None
        canvas_delta_summary = ""

        # Automatic passive .lyp/.lyt/.drc ingestion (never modifies GDS, never sends network)
        try:
            from .knowledge.tech_ingest import discover_and_ingest_tech, format_tech_summary_for_context

            live_dl = None
            if (
                isinstance(live_info, dict)
                and live_info.get("has_view")
                and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK")
            ):
                try:
                    dl_res = self.klink_call("layer.display_list", {}, 2.5) or {}
                    if isinstance(dl_res, dict) and isinstance(dl_res.get("layers"), list):
                        live_dl = dl_res["layers"]
                    elif isinstance(dl_res, list):
                        live_dl = dl_res
                except Exception:
                    live_dl = None
            ingested = discover_and_ingest_tech(layout_path=ctx.layout_path, live_display_list=live_dl)
            if ingested.get("layers") or ingested.get("rules"):
                ctx.tech_profile = ingested
                tech_ingest_summary = format_tech_summary_for_context(ingested)
        except Exception:
            tech_ingest_summary = ""

        # Passive project-local `.klayout-agent/` team baseline (read-only, strictly genuine project roots)
        try:
            from .memory.store import load_project_team_baseline

            tb = load_project_team_baseline(ctx.layout_path)
            team_baseline_summary = str(tb.get("summary") or "")
        except Exception:
            team_baseline_summary = ""

        if self.memory_store is not None:
            try:
                tech_info = self.memory_store.register_tech_context(live_info, layout_path=ctx.layout_path)
                ctx.tech_id = str(tech_info.get("tech_id") or "")
                tech_label = str(tech_info.get("label") or "")
                if ctx.tech_id and ctx.tech_profile:
                    self.memory_store.save_tech_ingest(ctx.tech_id, ctx.tech_profile)

                fp = self.memory_store.record_layout_fingerprint(self.store.project_id, ctx.layout_path, live_info)
                if fp and not self.memory_store.list_entries(scope=SCOPE_PROJECT, scope_id=self.store.project_id):
                    moved_from = self.memory_store.find_moved_project_by_fingerprint(self.store.project_id, fp)
                    if moved_from:
                        self.emit_update(make_moved_project_notice(moved_from, self.store.project_id))

                recent_episodes = self.memory_store.load_recent_episodes(self.store.project_id, limit=25)
                previous_episode = recent_episodes[-1] if recent_episodes else None

                # Detect implicit human manual edits made on canvas since the previous turn
                if (
                    previous_episode
                    and isinstance(previous_episode.get("post_snapshot"), dict)
                    and not previous_episode.get("undone")
                    and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK")
                ):
                    prev_snap = previous_episode["post_snapshot"]
                    cur_snap = capture_region_snapshot(
                        self.klink_call,
                        cell=str(prev_snap.get("cell") or ctx.active_cell or ""),
                        bbox_um=prev_snap.get("bbox_um"),
                        dbu=float(prev_snap.get("dbu") or ctx.dbu or 0.001),
                    )
                    canvas_delta = compute_canvas_delta(prev_snap, cur_snap)
                    if isinstance(canvas_delta, dict):
                        canvas_delta_summary = str(canvas_delta.get("summary") or "")

                active_layers = extract_layer_set(live_info)
                mem_res = self.memory_store.retrieve_for_turn(
                    user_text,
                    tech_id=ctx.tech_id,
                    project_id=self.store.project_id,
                    active_layers=active_layers,
                )
                personalized_block = str(mem_res.get("block") or "")
                used_memory_ids = [e.id for e in (mem_res.get("entries") or [])]
                if mem_res.get("provenance"):
                    self.emit_update(make_memory_used(mem_res["provenance"]))
            except Exception:
                personalized_block = ""

        messages = self.context.assemble(
            user_text,
            live_info=live_info,
            selection_summary=sel_summary,
            image_data_urls=image_data_urls,
            personalized_memory_block=personalized_block,
            tech_id=ctx.tech_id,
            tech_label=tech_label,
            tech_ingest_summary=tech_ingest_summary,
            team_baseline_summary=team_baseline_summary,
            canvas_delta_summary=canvas_delta_summary,
        )
        active_turn_start = len(messages) - 1
        tools_schema = self.registry.openai_tools(include_meta=True)

        total_usage = ProviderUsage()
        tool_rounds = 0
        screenshots = 0
        allow_turn_mutate = False
        allow_turn_read = False
        all_assistant_parts: list[str] = []
        all_thought_parts: list[str] = []
        tool_logs: list[dict[str, Any]] = []
        tools_used: list[str] = []
        primitives_used: list[str] = []
        rejected_tools: list[dict[str, Any]] = []
        drc_events: list[dict[str, Any]] = []
        stop_reason = "end_turn"
        group_counter = 0

        for round_idx in range(self.max_rounds):
            if cancel.is_set():
                stop_reason = "cancelled"
                break

            # Prepare messages: keep reasoning_content inside active turn (DeepSeek interleaved thinking),
            # strip reasoning from completed prior turns, and apply L1 tool-result clearing.
            send_msgs = self.context.maybe_compact_in_flight(messages, active_turn_start)
            send_msgs = strip_prior_turn_reasoning(send_msgs, keep_from_index=active_turn_start)

            thought_started_at: Optional[float] = None
            thought_chars = 0
            thought_closed = False
            round_text_emitted = False

            def _finish_thought_if_open() -> None:
                nonlocal thought_closed
                if thought_started_at is not None and not thought_closed:
                    thought_closed = True
                    elapsed_ms = int((time.monotonic() - thought_started_at) * 1000)
                    self.emit_update(make_thought_done(elapsed_ms, thought_chars))

            def _on_chunk(kind: str, payload: Any) -> None:
                nonlocal thought_started_at, thought_chars, round_text_emitted
                if cancel.is_set():
                    return
                if kind == "thought":
                    piece = str(payload or "")
                    if not piece:
                        return
                    if thought_started_at is None:
                        thought_started_at = time.monotonic()
                    thought_chars += len(piece)
                    self.emit_update(make_thought_delta(piece))
                elif kind == "text":
                    piece = str(payload or "")
                    if not piece:
                        return
                    _finish_thought_if_open()
                    round_text_emitted = True
                    self.emit_update(make_text_delta(piece))
                elif kind == "tool_call_start":
                    _finish_thought_if_open()
                    if isinstance(payload, dict) and payload.get("name"):
                        tdef = self.registry.get(str(payload["name"]))
                        label = tdef.title if tdef else str(payload["name"])
                        self.emit_update(make_status_notice("preparing_tool", "准备调用：%s…" % label))

            turn = self.provider.stream_turn(
                send_msgs,
                tools=tools_schema,
                effort=effort,
                on_chunk=_on_chunk,
                cancel_event=cancel,
            )
            _finish_thought_if_open()

            tool_rounds += 1
            total_usage.prompt_tokens += turn.usage.prompt_tokens
            total_usage.completion_tokens += turn.usage.completion_tokens
            total_usage.total_tokens += turn.usage.total_tokens
            total_usage.cached_tokens += turn.usage.cached_tokens

            if turn.reasoning:
                all_thought_parts.append(turn.reasoning)
            if turn.content:
                all_assistant_parts.append(turn.content)
                if not round_text_emitted and not cancel.is_set():
                    self.emit_update(make_text_delta(turn.content))

            if turn.cancelled or cancel.is_set():
                stop_reason = "cancelled"
                break

            if not turn.tool_calls:
                break

            # Append assistant message preserving `reasoning_content` for interleaved thinking
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": turn.content if turn.content else None,
                "tool_calls": turn.tool_calls,
            }
            if turn.reasoning:
                assistant_msg["reasoning_content"] = turn.reasoning
            messages.append(assistant_msg)

            # Determine if this batch of read-only calls should be grouped visually
            batch_group_id = ""
            read_count = 0
            for tc in turn.tool_calls:
                fn_i = tc.get("function") or {}
                tname = str(fn_i.get("name") or "")
                tdef = self.registry.get(tname)
                parsed_i, _ = _parse_args(fn_i.get("arguments"))
                if tdef and tdef.effective_risk(parsed_i or {}) in _READ_GROUP_RISKS:
                    read_count += 1
            if read_count >= 2:
                group_counter += 1
                batch_group_id = "grp_%d" % group_counter

            pending_images: list[str] = []

            for tc in turn.tool_calls:
                if cancel.is_set():
                    stop_reason = "cancelled"
                    break
                call_id = str(tc.get("id") or ("call_%d_%d" % (round_idx, len(tool_logs) + 1)))
                fn = tc.get("function") or {}
                tool_name = str(fn.get("name") or "").strip()
                tool_def = self.registry.get(tool_name)
                args, parse_err = _parse_args(fn.get("arguments"))

                if tool_def is None:
                    err_msg = "未知工具：%s。请仅使用工具列表中的名称。" % tool_name
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": err_msg})
                    continue

                eff_risk = tool_def.effective_risk(args or {})
                gid = batch_group_id if eff_risk in _READ_GROUP_RISKS else ""
                preview_args = _args_preview(args or {})
                is_meta_silent = tool_def.name in ("update_plan", "ask_user")

                if not is_meta_silent:
                    self.emit_update(
                        make_tool_call(
                            call_id,
                            tool_def.name,
                            tool_def.title,
                            eff_risk,
                            group_id=gid,
                            args_preview=preview_args,
                            raw_input={"method": tool_def.name, "params": args or {}},
                        )
                    )

                if parse_err:
                    res = ToolResult.failure(parse_err)
                    if not is_meta_silent:
                        self.emit_update(make_tool_update(call_id, "failed", summary=parse_err, group_id=gid))
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": res.model_text})
                    continue

                # Permission & live canvas preview gate
                gate_res = self._check_permission(
                    call_id=call_id,
                    tool_def=tool_def,
                    args=args or {},
                    ctx=ctx,
                    access_mode=access_mode,
                    allow_turn_mutate=allow_turn_mutate,
                    allow_turn_read=allow_turn_read,
                )
                decision = gate_res["decision"]
                if gate_res.get("allow_turn_mutate"):
                    allow_turn_mutate = True
                if gate_res.get("allow_turn_read"):
                    allow_turn_read = True

                if decision != "allow":
                    reason = gate_res.get("message") or "操作已取消，版图未改。"
                    if decision == "reject":
                        rejected_tools.append(
                            {"tool": tool_def.name, "title": tool_def.title, "args_preview": preview_args}
                        )
                    if not is_meta_silent:
                        self.emit_update(make_tool_update(call_id, "failed", summary=reason, group_id=gid))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": json.dumps({"ok": False, "rejected": True, "reason": reason}, ensure_ascii=False),
                        }
                    )
                    tool_logs.append({"title": tool_def.title, "summary": reason, "status": "failed", "group_id": gid})
                    continue

                if not is_meta_silent:
                    self.emit_update(make_tool_update(call_id, "in_progress", group_id=gid))

                tools_used.append(tool_def.name)
                if tool_def.name == "draw_parametric" and isinstance(args, dict):
                    prim = str(args.get("primitive") or "").strip().lower()
                    if prim:
                        primitives_used.append(prim)
                elif tool_def.name == "place_pcell" and isinstance(args, dict):
                    pcell = str(args.get("pcell") or "").strip()
                    if pcell:
                        primitives_used.append("pcell:" + pcell)

                t0 = time.monotonic()
                exec_args = dict(args or {})
                if isinstance(gate_res.get("approved_args_override"), dict):
                    exec_args.update(gate_res["approved_args_override"])

                # Capture pre-write geometry & undo-stack boundary for mutating tools, and verify
                # contiguity with any earlier write step in this same turn (catches interleaved manual edits!).
                is_write_candidate = (
                    tool_def.risk in (RISK_MUTATE, RISK_DESTRUCTIVE)
                    or eff_risk in (RISK_MUTATE, RISK_DESTRUCTIVE)
                    or tool_def.name in ("history_undo_redo", "drc_apply_fix")
                )
                pre_step_fp: Optional[dict[str, Any]] = None
                pre_step_esig: Optional[tuple[bool, bool, str, str]] = None
                target_cell = str(exec_args.get("cell") or exec_args.get("parent") or "").strip()
                step_cell = str(ctx.active_cell or target_cell or "").strip()
                step_extra_cells = [target_cell] if (target_cell and step_cell and target_cell != step_cell) else []
                if is_write_candidate and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                    if checkpoint.write_steps:
                        prev_ws = checkpoint.write_steps[-1]
                        chk_cell = str(prev_ws.get("cell") or step_cell or "").strip()
                        chk_extra = list(prev_ws.get("extra_cells") or [])
                        mid_fp = capture_cell_geometry_fingerprint(self.klink_call, chk_cell, extra_cells=chk_extra)
                        mid_esig = read_edit_status_sig(self.klink_call)
                        prev_geom_verified = False
                        if prev_ws.get("post_geom_complete") and prev_ws.get("post_geom_hash"):
                            if (
                                (not mid_fp.get("available"))
                                or (not mid_fp.get("complete"))
                                or (mid_fp.get("hash") != prev_ws.get("post_geom_hash"))
                            ):
                                checkpoint.turn_contiguous = False
                            else:
                                prev_geom_verified = True
                        elif prev_ws.get("post_geom_available"):
                            checkpoint.turn_contiguous = False
                        if prev_ws.get("post_edit_sig") is not None:
                            prev_sig = list(prev_ws.get("post_edit_sig"))
                            if mid_esig is None:
                                checkpoint.turn_contiguous = False
                            elif prev_geom_verified:
                                # When live geometry matches `post_geom_hash` identically, an intervening
                                # manual edit that was immediately undone leaves only `has_redo/redo_label`
                                # set while undo-stack top `(has_undo, undo_label)` is unchanged; the next
                                # write discards the redo branch so the undo stack remains strictly contiguous!
                                if (bool(mid_esig[0]), str(mid_esig[2])) != (bool(prev_sig[0]), str(prev_sig[2])):
                                    checkpoint.turn_contiguous = False
                            elif list(mid_esig) != prev_sig:
                                checkpoint.turn_contiguous = False
                        if chk_cell == step_cell and chk_extra == step_extra_cells:
                            pre_step_fp = mid_fp
                            pre_step_esig = mid_esig
                    if pre_step_fp is None:
                        pre_step_fp = capture_cell_geometry_fingerprint(
                            self.klink_call, step_cell, extra_cells=step_extra_cells
                        )
                        if (not pre_step_fp.get("available")) and target_cell and step_cell != target_cell:
                            step_cell = target_cell
                            step_extra_cells = []
                            pre_step_fp = capture_cell_geometry_fingerprint(self.klink_call, step_cell)
                    if pre_step_esig is None:
                        pre_step_esig = read_edit_status_sig(self.klink_call)

                # Before consuming cached DRC report in the SAME turn (e.g. `drc_run` -> host manual edit or cell switch -> `drc_repair_plan`),
                # ALWAYS sync live active view cell from KLayout and re-verify live view cell, geometry & undo-stack boundary!
                # Note: `exec_args["cell"]` may legitimately name a child subcell `SUB` inside active view `TOP`, so
                # `by_cell` lookup MUST always key on `live_cell_now` (the audited view cell), never `exec_args["cell"]`.
                if tool_def.name in ("drc_repair_plan", "drc_apply_fix"):
                    live_cell_now = _sync_live_active_cell()
                    check_cell_key = live_cell_now
                    doc_bucket_now = _get_doc_drc_bucket()
                    cur_cached_drc = doc_bucket_now["by_cell"].get(check_cell_key)
                    if cur_cached_drc is None and not check_cell_key and os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                        cur_cached_drc = doc_bucket_now["by_cell"].get(str(doc_bucket_now.get("cell") or "").strip())
                    if isinstance(cur_cached_drc, dict) and cur_cached_drc.get("report"):
                        is_fresh_now, live_ok_now = _check_drc_cache_fresh(cur_cached_drc, check_cell_key)
                        if is_fresh_now:
                            ctx.last_drc_report = cur_cached_drc.get("report")
                            ctx.drc_repair_history = list(cur_cached_drc.get("history") or [])
                        else:
                            ctx.last_drc_report = None
                            if not live_ok_now:
                                cur_rev += 1
                                revs[doc_cache_key] = cur_rev
                                _invalidate_all_doc_drc_reports()
                            else:
                                cur_cached_drc["report"] = None
                                cur_cached_drc["stale"] = True
                    else:
                        # No cached report for this live cell (e.g. switched TOP <-> ALT mid-turn!):
                        # NEVER reuse another cell's `ctx.last_drc_report`!
                        if isinstance(ctx.last_drc_report, dict):
                            rep_c = str(ctx.last_drc_report.get("cell") or ctx.last_drc_report.get("top_cell") or "").strip()
                            if check_cell_key and rep_c != check_cell_key:
                                ctx.last_drc_report = None

                report_before_tool = ctx.last_drc_report
                try:
                    res = tool_def.handler(exec_args, ctx)
                except Exception as exc:
                    res = ToolResult.failure("工具执行异常：%s" % exc)
                elapsed_ms = int((time.monotonic() - t0) * 1000)

                if tool_def.name in ("drc_run", "layout_verify", "drc_apply_fix", "tapeout_audit", "lvs_run") and res.ok:
                    drc_events.append(
                        {
                            "tool": tool_def.name,
                            "passed": res.verify_status == "passed",
                            "status": res.verify_status or "none",
                            "summary": sanitize_text(res.verify_summary or res.ui_summary, 220),
                        }
                    )

                # Update checkpoint accumulator & per-category verification state
                if res.ok:
                    did_write = int(res.writes or 0) > 0 or int(res.undo_steps or 0) > 0
                    if not did_write and tool_def.name == "history_undo_redo":
                        try:
                            hd = json.loads(res.model_text or "{}")
                            if isinstance(hd, dict) and int(hd.get("done") or hd.get("undone") or hd.get("redone") or 0) > 0:
                                did_write = True
                        except Exception:
                            pass
                    if tool_def.name == "history_undo_redo" and did_write and checkpoint.write_steps:
                        checkpoint.turn_contiguous = False
                    checkpoint.writes_count += int(res.writes or 0)
                    checkpoint.undo_steps += int(res.undo_steps or 0)
                    if int(res.undo_steps or 0) > 0 and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                        post_cell = str(step_cell or ctx.active_cell or "").strip()
                        post_extra = list(step_extra_cells)
                        post_step_fp = capture_cell_geometry_fingerprint(
                            self.klink_call, post_cell, extra_cells=post_extra
                        )
                        if (not post_step_fp.get("available")) and ctx.active_cell and post_cell != ctx.active_cell:
                            post_cell = str(ctx.active_cell).strip()
                            post_extra = []
                            post_step_fp = capture_cell_geometry_fingerprint(self.klink_call, post_cell)
                        post_step_esig = read_edit_status_sig(self.klink_call)
                        pre_ok = bool(
                            isinstance(pre_step_fp, dict)
                            and pre_step_fp.get("available")
                            and pre_step_fp.get("complete")
                            and (not step_cell or step_cell == post_cell)
                            and post_extra == step_extra_cells
                        )
                        post_ok = bool(post_step_fp.get("available") and post_step_fp.get("complete"))
                        checkpoint.write_steps.append(
                            {
                                "tool": tool_def.name,
                                "cell": post_cell,
                                "extra_cells": post_extra,
                                "undo_steps": int(res.undo_steps),
                                "pre_geom_hash": str(pre_step_fp.get("hash") or "") if pre_ok else "",
                                "pre_geom_complete": pre_ok,
                                "pre_geom_available": bool(isinstance(pre_step_fp, dict) and pre_step_fp.get("available")),
                                "pre_geom_error": bool(isinstance(pre_step_fp, dict) and pre_step_fp.get("error")),
                                "post_geom_hash": str(post_step_fp.get("hash") or "") if post_ok else "",
                                "post_geom_complete": post_ok,
                                "post_geom_available": bool(post_step_fp.get("available")),
                                "post_geom_error": bool(post_step_fp.get("error")),
                                "pre_edit_sig": list(pre_step_esig) if pre_step_esig is not None else None,
                                "post_edit_sig": list(post_step_esig) if post_step_esig is not None else None,
                                "post_undo_label": str(post_step_esig[2]) if post_step_esig is not None else "",
                                "post_has_redo": bool(post_step_esig[1]) if post_step_esig is not None else None,
                            }
                        )
                    for c in res.created_cells:
                        if c and c not in checkpoint.created_cells:
                            checkpoint.created_cells.append(c)
                    for ly in res.touched_layers:
                        if ly and ly not in checkpoint.touched_layers:
                            checkpoint.touched_layers.append(ly)
                    if res.written_bboxes:
                        all_bbs = ([checkpoint.target_bbox_um] if checkpoint.target_bbox_um else []) + list(res.written_bboxes)
                        checkpoint.target_bbox_um = union_bboxes(all_bbs)
                    if res.saved:
                        checkpoint.saved = True
                    # A new write bumps revision, invalidates same-turn & session DRC caches,
                    # drops stale `passed` checks, and marks unresolved prior failures/warnings as `needs_recheck`
                    # so a later passing check of another category can NEVER mask an unresolved DRC failure!
                    if did_write:
                        cur_rev += 1
                        revs[doc_cache_key] = cur_rev
                        if tool_def.name != "drc_apply_fix":
                            ctx.last_drc_report = None
                            _invalidate_all_doc_drc_reports()
                            retained: dict[str, dict[str, Any]] = {}
                            for prev_cat, prev_rec in checkpoint.verify_by_category.items():
                                prev_st = str(prev_rec.get("status") or "none")
                                if prev_st in ("failed", "incomplete", "warning", "needs_recheck"):
                                    prior_root = str(prev_rec.get("prior_status") or prev_st)
                                    retained[prev_cat] = {
                                        **prev_rec,
                                        "status": "needs_recheck",
                                        "prior_status": prior_root,
                                        "stale": True,
                                        "summary": "有新写入，原有 %s 未决项待复查（%s）"
                                        % (prev_cat, str(prev_rec.get("summary") or prior_root)),
                                    }
                            checkpoint.verify_by_category = retained
                            _recompute_checkpoint_verification(checkpoint)
                    if res.verify_status:
                        cat = _VERIFY_CATEGORY_BY_TOOL.get(tool_def.name, tool_def.name)
                        checkpoint.verify_by_category[cat] = {
                            "status": res.verify_status,
                            "summary": res.verify_summary or res.ui_summary,
                            "tool": tool_def.name,
                            "revision": cur_rev,
                        }
                        _recompute_checkpoint_verification(checkpoint)
                    if res.image_data_url:
                        screenshots += 1
                        pending_images.append(res.image_data_url)
                elif res.verify_status:
                    cat = _VERIFY_CATEGORY_BY_TOOL.get(tool_def.name, tool_def.name)
                    checkpoint.verify_by_category[cat] = {
                        "status": res.verify_status,
                        "summary": res.verify_summary or res.ui_summary,
                        "tool": tool_def.name,
                        "revision": cur_rev,
                    }
                    _recompute_checkpoint_verification(checkpoint)

                # Persist latest DRC report & code in session_state strictly bound to `(project_id, cell, cur_rev, live geometry)`.
                # INVARIANT: ONLY stamp live `(geom_hash, edit_sig, revision)` under the EXACT live cell when
                # `ctx.last_drc_report` was ACTUALLY replaced by a brand-new FULL-CHIP DRC report object!
                if tool_def.name in ("drc_run", "drc_apply_fix", "drc_repair_plan"):
                    live_cell_post = _sync_live_active_cell()
                    doc_bucket_post = _get_doc_drc_bucket()
                    if ctx.last_drc_code:
                        doc_bucket_post["code"] = ctx.last_drc_code
                    if ctx.last_drc_report is None:
                        cell_rec = doc_bucket_post["by_cell"].get(live_cell_post)
                        if isinstance(cell_rec, dict):
                            cell_rec["report"] = None
                            cell_rec["stale"] = True
                        doc_bucket_post["report"] = None
                        doc_bucket_post["stale"] = True
                    else:
                        new_full_report = (ctx.last_drc_report is not report_before_tool) and not (
                            tool_def.name == "drc_apply_fix" and int(res.writes or 0) == 0
                        )
                        rep_cell_key = str(
                            ctx.last_drc_report.get("cell")
                            or ctx.last_drc_report.get("top_cell")
                            or live_cell_post
                            or ""
                        ).strip()
                        if new_full_report:
                            drc_fp = (
                                capture_cell_geometry_fingerprint(self.klink_call, rep_cell_key)
                                if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK")
                                else {"available": False, "complete": False, "hash": ""}
                            )
                            drc_esig = (
                                read_edit_status_sig(self.klink_call)
                                if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK")
                                else None
                            )
                            cell_entry = {
                                "revision": cur_rev,
                                "cell": rep_cell_key,
                                "code": ctx.last_drc_code,
                                "report": ctx.last_drc_report,
                                "history": list(ctx.drc_repair_history),
                                "geom_hash": str(drc_fp.get("hash") or "") if (drc_fp.get("available") and drc_fp.get("complete")) else "",
                                "geom_complete": bool(drc_fp.get("available") and drc_fp.get("complete")),
                                "geom_available": bool(drc_fp.get("available")),
                                "edit_sig": list(drc_esig) if drc_esig is not None else None,
                            }
                            doc_bucket_post["by_cell"][rep_cell_key] = cell_entry
                            # Keep top-level mirror for backward-compatible inspection while authoritative lookups use `by_cell`
                            doc_bucket_post["report"] = ctx.last_drc_report
                            doc_bucket_post["cell"] = rep_cell_key
                        else:
                            cur_rec = doc_bucket_post["by_cell"].get(live_cell_post)
                            if isinstance(cur_rec, dict):
                                cur_rec["history"] = list(ctx.drc_repair_history)
                                if cur_rec.get("report") and tool_def.name == "drc_run":
                                    # Clipped or failed `drc_run` did NOT produce a new full-chip report:
                                    # verify whether the cached full-chip report is already stale on the live canvas!
                                    is_fr, live_fr = _check_drc_cache_fresh(cur_rec, live_cell_post)
                                    if not is_fr:
                                        ctx.last_drc_report = None
                                        if not live_fr:
                                            cur_rev += 1
                                            revs[doc_cache_key] = cur_rev
                                            _invalidate_all_doc_drc_reports()
                                        else:
                                            cur_rec["report"] = None
                                            cur_rec["stale"] = True

                status = "completed" if res.ok else "failed"
                if not is_meta_silent:
                    self.emit_update(
                        make_tool_update(
                            call_id,
                            status,
                            summary=res.ui_summary,
                            detail=res.ui_detail,
                            elapsed_ms=elapsed_ms,
                            group_id=gid,
                            title=tool_def.title,
                        )
                    )
                    tool_logs.append(
                        {
                            "title": tool_def.title,
                            "summary": res.ui_summary,
                            "detail": sanitize_text(res.ui_detail, 1200),
                            "status": status,
                            "group_id": gid,
                            "elapsed_ms": elapsed_ms,
                        }
                    )

                messages.append({"role": "tool", "tool_call_id": call_id, "content": res.model_text})

            if pending_images and not cancel.is_set():
                parts: list[dict[str, Any]] = [
                    {
                        "type": "text",
                        "text": "（以上为工具刚截取的当前 KLayout 视口截图，请结合版图坐标信息做视觉核对并继续。）",
                    }
                ]
                for url in pending_images[:2]:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                messages.append({"role": "user", "content": parts})

            if cancel.is_set():
                stop_reason = "cancelled"
                break
        else:
            limit_note = "\n\n（已达到本轮最大工具步数 %d，已完成的更改均保留且可一键撤回。可继续发指令让我接着完成。）" % self.max_rounds
            all_assistant_parts.append(limit_note)
            self.emit_update(make_text_delta(limit_note))

        self.emit_update(
            make_usage_update(
                total_usage.prompt_tokens,
                total_usage.completion_tokens,
                total_usage.total_tokens,
                tool_rounds,
                screenshots=screenshots,
                cached_tokens=total_usage.cached_tokens,
            )
        )

        if checkpoint.writes_count > 0 or checkpoint.undo_steps > 0:
            checkpoint.layout_path = ctx.layout_path or self.store.layout_path
            checkpoint.active_cell = str(ctx.active_cell or "")
            if checkpoint.write_steps:
                # Derive exact turn boundaries from recorded per-write step chain so late manual edits
                # made while the LLM finishes text output can NEVER be absorbed into this turn's snapshot!
                first_ws = checkpoint.write_steps[0]
                last_ws = checkpoint.write_steps[-1]
                checkpoint.active_cell = str(last_ws.get("cell") or checkpoint.active_cell or "")
                checkpoint.pre_geom_hash = str(first_ws.get("pre_geom_hash") or "")
                checkpoint.pre_geom_complete = bool(first_ws.get("pre_geom_complete", False))
                checkpoint.post_geom_hash = str(last_ws.get("post_geom_hash") or "")
                checkpoint.post_geom_complete = bool(last_ws.get("post_geom_complete", False))
                checkpoint.post_geom_incomplete = bool(
                    last_ws.get("post_geom_available") and not last_ws.get("post_geom_complete")
                )
                if last_ws.get("post_undo_label"):
                    checkpoint.undo_top_label = str(last_ws["post_undo_label"])
                if last_ws.get("post_has_redo") is not None:
                    checkpoint.expected_has_redo = bool(last_ws["post_has_redo"])
            elif not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
                try:
                    est = self.klink_call("edit.status", {}, 2.0) or {}
                    if isinstance(est, dict):
                        if est.get("undo_label"):
                            checkpoint.undo_top_label = str(est["undo_label"])
                        if "has_redo" in est:
                            checkpoint.expected_has_redo = bool(est.get("has_redo"))
                except Exception:
                    pass
                try:
                    post_fp = capture_cell_geometry_fingerprint(self.klink_call, ctx.active_cell)
                    if post_fp.get("available") and post_fp.get("complete"):
                        checkpoint.post_geom_hash = str(post_fp.get("hash") or "")
                        checkpoint.post_geom_complete = True
                    elif post_fp.get("available"):
                        checkpoint.post_geom_incomplete = True
                except Exception:
                    pass
            self.emit_update(make_turn_checkpoint(checkpoint))

        final_reply = "".join(all_assistant_parts).strip()
        final_thought = "\n".join(p.strip() for p in all_thought_parts if p.strip())

        # Persist durable transcript (excluding raw screenshots/coordinates)
        self.store.append_record("user", user_text)
        if final_thought:
            self.store.append_record("thought", final_thought)
        for tl in tool_logs:
            self.store.append_record("tool", tl["summary"], extra=tl)
        if final_reply:
            self.store.append_record("assistant", final_reply)
        if checkpoint.writes_count > 0 or checkpoint.undo_steps > 0:
            self.store.append_record("checkpoint", "本轮改图交付", extra={"checkpoint": checkpoint.to_dict()})

        # v4 Post-turn episode snapshot & ACE utility feedback
        episode: Optional[EpisodeRecord] = None
        if self.memory_store is not None:
            post_snap: Optional[dict[str, Any]] = None
            if (
                checkpoint.writes_count > 0
                and stop_reason != "cancelled"
                and not os.environ.get("AGENT_CHANNEL_SKIP_KLINK")
                and ctx.active_cell
                and checkpoint.target_bbox_um
            ):
                try:
                    post_snap = capture_region_snapshot(
                        self.klink_call,
                        cell=ctx.active_cell,
                        bbox_um=checkpoint.target_bbox_um,
                        dbu=ctx.dbu,
                    )
                except Exception:
                    post_snap = None

            uniq_prims = list(dict.fromkeys(primitives_used))
            sig_parts = list(uniq_prims)
            if len(sig_parts) < 2:
                for tn in tools_used:
                    if (
                        tn in ("place_instance", "geometry_boolean", "draw_shapes", "place_pcell", "fill_region", "layout_import", "route_auto", "drc_apply_fix", "net_trace", "lvs_run")
                        and tn not in sig_parts
                    ):
                        sig_parts.append(tn)
            workflow_sig = "+".join(sig_parts[:4]) if len(sig_parts) >= 2 else ""

            episode = EpisodeRecord(
                turn_id=turn_id,
                project_id=self.store.project_id,
                tech_id=ctx.tech_id,
                user_text=user_text,
                tools_used=list(dict.fromkeys(tools_used)),
                primitives_used=uniq_prims,
                touched_layers=list(checkpoint.touched_layers),
                created_cells=list(checkpoint.created_cells),
                rejected_tools=rejected_tools,
                ask_user_qa=ask_user_qa,
                drc_events=drc_events,
                verify_status=checkpoint.verify_status,
                writes_count=checkpoint.writes_count,
                undo_steps=checkpoint.undo_steps,
                undone=False,
                target_bbox_um=list(checkpoint.target_bbox_um) if checkpoint.target_bbox_um else None,
                post_snapshot=post_snap,
                canvas_delta=canvas_delta,
                used_memory_ids=used_memory_ids,
                workflow_signature=workflow_sig,
            )
            try:
                self.memory_store.append_episode(episode)
                recent_episodes.append(episode.to_dict())
                if (
                    used_memory_ids
                    and stop_reason == "end_turn"
                    and not rejected_tools
                    and checkpoint.verify_status != "failed"
                ):
                    self.memory_store.record_usage_feedback(used_memory_ids, helpful=True)
            except Exception:
                pass

        return {
            "stopReason": stop_reason,
            "reply": final_reply,
            "usage": total_usage.to_dict(),
            "checkpoint": checkpoint.to_dict(),
            "episode": episode,
            "previous_episode": previous_episode,
            "recent_episodes": recent_episodes,
            "tech_info": tech_info,
        }

    def _check_permission(
        self,
        *,
        call_id: str,
        tool_def: ToolDef,
        args: dict[str, Any],
        ctx: ToolContext,
        access_mode: str,
        allow_turn_mutate: bool,
        allow_turn_read: bool,
    ) -> dict[str, Any]:
        eff_risk = tool_def.effective_risk(args)
        if eff_risk == RISK_META:
            return {"decision": "allow"}
        # Local loopback Ollama Vision Critic never leaves the host even in `secure` mode
        if (
            tool_def.name == "visual_inspect"
            and access_mode == "secure"
            and getattr(ctx.vision_critic_fn, "_local_only", False)
        ):
            eff_risk = RISK_VIEW

        policy = decide(access_mode, eff_risk)
        if policy == DECISION_DENY:
            kind_for_msg = "web" if tool_def.name == "web_search" else "see"
            return {"decision": "deny", "message": deny_message(kind_for_msg)}

        if policy != DECISION_ASK:
            return {"decision": "allow"}

        # Check turn-level blanket grants (destructive & persist ALWAYS confirm in approve mode)
        if eff_risk in (RISK_READ, RISK_VIEW) and allow_turn_read:
            return {"decision": "allow"}
        if eff_risk == RISK_MUTATE and allow_turn_mutate:
            return {"decision": "allow"}

        preview: dict[str, Any] = {}
        if tool_def.preview is not None:
            try:
                preview = tool_def.preview(args, ctx) or {}
            except Exception:
                preview = {}

        # Live canvas highlight preview BEFORE human approval (CAD equivalent of diff preview!)
        preview_bbox = preview.get("preview_bbox_um")
        preview_highlighted = False
        if isinstance(preview_bbox, list) and len(preview_bbox) == 4:
            try:
                ctx.call_klink(
                    "view.highlight",
                    {
                        "boxes_um": [preview_bbox],
                        "color": "#D97706",
                        "line_width": 3,
                        "halo": True,
                        "expire_s": 45,
                    },
                )
                preview_highlighted = True
            except Exception:
                preview_highlighted = False

        options = [
            {"optionId": "allow-once", "name": "允许本次", "kind": "allow_once"},
        ]
        if eff_risk in (RISK_READ, RISK_VIEW, RISK_MUTATE):
            options.append(
                {
                    "optionId": "allow-turn",
                    "name": "本轮同类均允许",
                    "kind": "allow_always",
                }
            )
        options.append({"optionId": "reject-once", "name": "拒绝", "kind": "reject_once"})

        perm_payload = {
            "toolCall": {
                "toolCallId": call_id,
                "title": tool_def.title,
                "name": tool_def.name,
                "kind": "edit" if eff_risk in (RISK_MUTATE, RISK_DESTRUCTIVE, RISK_PERSIST) else "read",
                "risk": eff_risk,
                "preview": preview,
                "argsPreview": _args_preview(args),
            },
            "options": options,
        }
        chosen = str(self.request_permission(perm_payload) or "reject-once")

        if chosen not in ("allow-once", "allow-turn", "allow-always"):
            if preview_highlighted:
                try:
                    ctx.call_klink("view.highlight_clear", {})
                except Exception:
                    pass
            return {"decision": "reject", "message": "用户已拒绝执行「%s」，版图未改。" % tool_def.title}

        # For disk writes (save_layout), re-verify active document identity AFTER approval!
        approved_override: dict[str, Any] = {}
        if eff_risk == RISK_PERSIST:
            from .session_store import normalize_layout_path

            exp_active = str(preview.get("expected_active_file") or "").strip()
            exp_target = str(preview.get("resolved_path") or "").strip()
            if exp_active:
                try:
                    now_info = ctx.call_klink("layout.info", {"verbosity": "summary"}, 2.5) or {}
                    now_file = str(now_info.get("file") or "").strip() if isinstance(now_info, dict) else ""
                except Exception:
                    now_file = ""
                if now_file and normalize_layout_path(now_file).lower() != normalize_layout_path(exp_active).lower():
                    return {
                        "decision": "reject",
                        "message": "等待确认期间活动版图已切换（确认时：%s → 当前：%s），已中止保存以防误覆写其他文件。"
                        % (Path(exp_active).name, Path(now_file).name),
                    }
                approved_override["_approved_active_file"] = exp_active
            if exp_target:
                approved_override["_approved_target_path"] = exp_target

        grant_mutate = chosen in ("allow-turn", "allow-always") and eff_risk == RISK_MUTATE
        grant_read = chosen in ("allow-turn", "allow-always") and eff_risk in (RISK_READ, RISK_VIEW)
        return {
            "decision": "allow",
            "allow_turn_mutate": grant_mutate,
            "allow_turn_read": grant_read,
            "approved_args_override": approved_override,
        }
