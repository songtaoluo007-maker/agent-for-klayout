"""Autonomous single-loop KLayout Agent Harness (true streaming + visual/DRC closed loop)."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Optional

from access_policy import DECISION_ASK, DECISION_DENY, decide, deny_message

from .context_engine import ContextEngine, strip_prior_turn_reasoning
from .events import (
    RISK_DESTRUCTIVE,
    RISK_EXTERNAL,
    RISK_MUTATE,
    RISK_PERSIST,
    RISK_READ,
    RISK_VIEW,
    TurnCheckpoint,
    make_status_notice,
    make_text_delta,
    make_thought_delta,
    make_thought_done,
    make_tool_call,
    make_tool_update,
    make_turn_checkpoint,
    make_usage_update,
)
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


def _parse_args(raw: Any) -> tuple[Optional[dict[str, Any]], str]:
    if isinstance(raw, dict):
        return raw, ""
    text = str(raw or "{}").strip() or "{}"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, "JSON 参数解析失败：%s" % exc
    if not isinstance(parsed, dict):
        return None, "工具参数必须是 JSON 对象"
    return parsed, ""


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
        max_rounds: int = DEFAULT_MAX_ROUNDS,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.store = store
        self.klink_call = klink_call
        self.emit_update = emit_update
        self.request_permission = request_permission
        self.ask_user = ask_user
        self.max_rounds = int(max_rounds or DEFAULT_MAX_ROUNDS)
        self.context = ContextEngine(store)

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
                objs = sel.get("objects") or []
                cells = list(dict.fromkeys(str(o.get("target_cell") or o.get("cell") or "") for o in objs if isinstance(o, dict)))
                cells = [c for c in cells if c]
                sel_summary = "%d 个对象（%s）" % (int(sel.get("count") or len(objs)), "、".join(cells[:4]) or "图形")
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
        checkpoint = TurnCheckpoint()
        ctx = ToolContext(
            klink_call=self.klink_call,
            layout_path=self.store.layout_path,
            access_mode=access_mode,
            emit_update=self.emit_update,
            ask_user=self.ask_user,
            checkpoint=checkpoint,
        )

        live_info, sel_summary = self._probe_live_context(access_mode)
        if isinstance(live_info, dict):
            live_file = str(live_info.get("file") or "").strip()
            if live_info.get("has_view") and live_file and (not ctx.layout_path or ctx.layout_path == "unsaved"):
                ctx.layout_path = live_file
                self.store = self.store.rebind(live_file)
                self.context = ContextEngine(self.store)
            if live_info.get("cell"):
                ctx.active_cell = str(live_info["cell"])
            try:
                dbu = float(live_info.get("dbu") or 0.001)
                if dbu > 0:
                    ctx.dbu = dbu
            except (TypeError, ValueError):
                pass

        messages = self.context.assemble(
            user_text,
            live_info=live_info,
            selection_summary=sel_summary,
            image_data_urls=image_data_urls,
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

                t0 = time.monotonic()
                try:
                    res = tool_def.handler(args or {}, ctx)
                except Exception as exc:
                    res = ToolResult.failure("工具执行异常：%s" % exc)
                elapsed_ms = int((time.monotonic() - t0) * 1000)

                # Update checkpoint accumulator
                if res.ok:
                    checkpoint.writes_count += int(res.writes or 0)
                    checkpoint.undo_steps += int(res.undo_steps or 0)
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
                    if res.verify_status:
                        checkpoint.verify_status = res.verify_status
                        checkpoint.verify_summary = res.verify_summary
                    if res.image_data_url:
                        screenshots += 1
                        pending_images.append(res.image_data_url)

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

        return {
            "stopReason": stop_reason,
            "reply": final_reply,
            "usage": total_usage.to_dict(),
            "checkpoint": checkpoint.to_dict(),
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

        grant_mutate = chosen in ("allow-turn", "allow-always") and eff_risk == RISK_MUTATE
        grant_read = chosen in ("allow-turn", "allow-always") and eff_risk in (RISK_READ, RISK_VIEW)
        return {
            "decision": "allow",
            "allow_turn_mutate": grant_mutate,
            "allow_turn_read": grant_read,
        }
