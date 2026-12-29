"""Prefix-cache-stable Context Engine with L1 Tool-Result Clearing & L2 Compaction."""

from __future__ import annotations

from typing import Any, Optional

from .knowledge.designer_tenets import SYSTEM_PROMPT
from .session_store import SessionStore, sanitize_text

MAX_HISTORY_MESSAGES = 24
MAX_HISTORY_CHARS = 36_000
TOOL_CLEARING_KEEP_RECENT = 6
TOOL_CLEARING_THRESHOLD = 450


def _info_matches_layout(layout_path: str, live_info: dict[str, Any]) -> bool:
    if not layout_path or layout_path == "unsaved":
        return True
    info_file = str(live_info.get("file") or "").strip()
    if not info_file or info_file == "(未保存)":
        return True
    from pathlib import Path

    return Path(info_file).name.lower() == Path(layout_path).name.lower()


def build_workspace_context_block(
    *,
    layout_path: str = "",
    live_info: Optional[dict[str, Any]] = None,
    selection_summary: str = "",
    facts: Optional[list[dict[str, Any]]] = None,
    compaction_summary: str = "",
    tech_id: str = "",
    tech_label: str = "",
    tech_ingest_summary: str = "",
    team_baseline_summary: str = "",
    canvas_delta_summary: str = "",
) -> str:
    """Compact dynamic context injected into the user turn (never mutating L0 System)."""
    lines: list[str] = ["<workspace_context>"]
    if live_info and live_info.get("has_view") and _info_matches_layout(layout_path, live_info):
        layers = live_info.get("layers") or []
        layer_strs = []
        for ly in layers[:24]:
            if isinstance(ly, dict) and ly.get("layer") is not None:
                name = str(ly.get("name") or "").strip()
                ld = "%s/%s" % (ly.get("layer"), ly.get("datatype", 0))
                layer_strs.append(("%s(%s)" % (ld, name)) if name else ld)
            elif ly is not None:
                layer_strs.append(str(ly))
        tops = live_info.get("top_cells") or []
        lines.append("file: %s" % (live_info.get("file") or layout_path or "(未保存)"))
        lines.append("active_cell: %s" % (live_info.get("cell") or "(无)"))
        lines.append("dbu_um: %s" % (live_info.get("dbu") or 0.001))
        if tops:
            lines.append("top_cells: %s" % ", ".join(str(t) for t in tops[:12]))
        lines.append(
            "layers (%d): %s"
            % (len(layers), ", ".join(layer_strs) if layer_strs else "none")
        )
    elif layout_path and layout_path != "unsaved":
        lines.append("file: %s" % layout_path)

    if tech_label or tech_id:
        lines.append("tech_profile: %s" % (tech_label or tech_id))
    if tech_ingest_summary:
        lines.append(tech_ingest_summary)
    if team_baseline_summary:
        lines.append(team_baseline_summary)

    if selection_summary:
        lines.append("selection: %s" % selection_summary)

    if canvas_delta_summary:
        lines.append("recent_manual_canvas_edits: %s" % canvas_delta_summary)

    if facts:
        fact_texts = [str(f.get("text") or "").strip() for f in facts if f.get("text")]
        if fact_texts:
            lines.append("user_facts: " + " | ".join(fact_texts[:10]))

    try:
        from .knowledge.skills import list_available_skills

        custom_skills = [
            s for s in list_available_skills(layout_path, tech_id=tech_id) if s.get("scope") != "builtin"
        ]
        if custom_skills:
            lines.append(
                "custom_domain_skills: "
                + ", ".join("%s(%s)" % (s["id"], s["title"]) for s in custom_skills[:8])
            )
    except Exception:
        pass

    if compaction_summary:
        lines.append("earlier_session_summary:\n" + compaction_summary)

    lines.append("</workspace_context>")
    if len(lines) == 2:
        return ""
    return "\n".join(lines)


def apply_l1_tool_result_clearing(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Claude Code / Qwen-Agent style L1 clearing: fold old bulky tool outputs."""
    n = len(messages)
    cutoff = max(0, n - TOOL_CLEARING_KEEP_RECENT)
    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "tool":
            content = str(msg.get("content") or "")
            if len(content) > TOOL_CLEARING_THRESHOLD:
                first_line = content.splitlines()[0][:140] if content else ""
                folded = "[早期工具输出已折叠: %s …]" % first_line
                out.append(dict(msg, content=folded))
                continue
        out.append(msg)
    return out


def strip_prior_turn_reasoning(
    messages: list[dict[str, Any]], *, keep_from_index: Optional[int] = None
) -> list[dict[str, Any]]:
    """Strip reasoning_content from prior completed turns while preserving the active turn's."""
    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        if keep_from_index is not None and idx >= keep_from_index:
            out.append(msg)
            continue
        if "reasoning_content" in msg or "reasoning" in msg:
            cleaned = dict(msg)
            cleaned.pop("reasoning_content", None)
            cleaned.pop("reasoning", None)
            out.append(cleaned)
        else:
            out.append(msg)
    return out


class ContextEngine:
    """Assembles prefix-cache-friendly prompt contexts and compacts long sessions."""

    def __init__(self, store: SessionStore, system_prompt: str = SYSTEM_PROMPT) -> None:
        self.store = store
        self.system_prompt = system_prompt

    def assemble(
        self,
        user_text: str,
        *,
        live_info: Optional[dict[str, Any]] = None,
        selection_summary: str = "",
        image_data_urls: Optional[list[str]] = None,
        personalized_memory_block: str = "",
        tech_id: str = "",
        tech_label: str = "",
        tech_ingest_summary: str = "",
        team_baseline_summary: str = "",
        canvas_delta_summary: str = "",
    ) -> list[dict[str, Any]]:
        # L0: Byte-stable static system prompt for maximum prefix KV-cache reuse.
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]

        # Load recent clean user/assistant pairs from durable store.
        history = self._load_recent_chat()
        messages.extend(history)

        ctx_block = build_workspace_context_block(
            layout_path=self.store.layout_path,
            live_info=live_info,
            selection_summary=selection_summary,
            facts=self.store.load_facts(),
            compaction_summary=self.store.load_compaction_summary(),
            tech_id=tech_id,
            tech_label=tech_label,
            tech_ingest_summary=tech_ingest_summary,
            team_baseline_summary=team_baseline_summary,
            canvas_delta_summary=canvas_delta_summary,
        )
        blocks = [b for b in (ctx_block, (personalized_memory_block or "").strip(), user_text) if b]
        full_user = "\n\n".join(blocks)

        urls = [u for u in (image_data_urls or []) if u]
        if urls:
            parts: list[dict[str, Any]] = [{"type": "text", "text": full_user}]
            for url in urls[:3]:
                parts.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": "user", "content": parts})
        else:
            messages.append({"role": "user", "content": full_user})
        return messages

    def _load_recent_chat(self) -> list[dict[str, Any]]:
        raw = self.store.load_records(limit=120)
        chat: list[dict[str, Any]] = []
        for rec in raw:
            role = rec.get("role")
            if role not in ("user", "assistant"):
                continue
            text = str(rec.get("content") or "").strip()
            if not text:
                continue
            chat.append({"role": role, "content": text})

        # Trim by message count and char budget while ensuring starts on user turn.
        kept: list[dict[str, Any]] = []
        used = 0
        for item in reversed(chat[-MAX_HISTORY_MESSAGES:]):
            size = len(item["content"])
            if kept and used + size > MAX_HISTORY_CHARS:
                break
            kept.append(item)
            used += size
        kept.reverse()
        while kept and kept[0]["role"] != "user":
            kept.pop(0)
        return kept

    def maybe_compact_in_flight(
        self, messages: list[dict[str, Any]], active_turn_start: int
    ) -> list[dict[str, Any]]:
        """Apply L1 tool clearing and gentle truncation if an active turn grows huge."""
        cleared = apply_l1_tool_result_clearing(messages)
        total_chars = sum(len(str(m.get("content") or "")) for m in cleared)
        if total_chars <= MAX_HISTORY_CHARS * 2:
            return cleared
        # Fold pre-active-turn history into a concise memo to protect context window.
        if active_turn_start > 2:
            earlier = cleared[1:active_turn_start]
            memo_lines = []
            for m in earlier[-8:]:
                role = m.get("role", "")
                snippet = sanitize_text(str(m.get("content") or "").replace("\n", " "), 160)
                memo_lines.append("- %s: %s" % (role, snippet))
            memo = "\n".join(memo_lines)
            self.store.save_compaction_summary(memo)
            return [cleared[0]] + cleared[active_turn_start:]
        return cleared
