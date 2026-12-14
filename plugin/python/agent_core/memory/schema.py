"""Data contracts and sanitization rules for v4 Glass-Box Three-Domain Memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import re
from typing import Any, Optional

SCOPE_GLOBAL = "global"
SCOPE_TECH = "tech"
SCOPE_PROJECT = "project"
VALID_SCOPES = (SCOPE_GLOBAL, SCOPE_TECH, SCOPE_PROJECT)

KIND_LEXICON = "lexicon"
KIND_PREF = "preference"
KIND_LESSON = "lesson"
KIND_SKILL = "skill"
VALID_KINDS = (KIND_LEXICON, KIND_PREF, KIND_LESSON, KIND_SKILL)

STATE_OBSERVED = "observed"
STATE_CANDIDATE = "candidate"
STATE_CONFIRMED = "confirmed"
STATE_SUPERSEDED = "superseded"
STATE_DECAYED = "decayed"
STATE_DISCARDED = "discarded"
VALID_STATES = (
    STATE_OBSERVED,
    STATE_CANDIDATE,
    STATE_CONFIRMED,
    STATE_SUPERSEDED,
    STATE_DECAYED,
    STATE_DISCARDED,
)

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9\-_]{14,}|Bearer\s+[A-Za-z0-9\-_\.]{16,})"
)
_LONG_COORDS_RE = re.compile(r"(-?\d+(?:\.\d+)?\s*,\s*){12,}")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_memory_text(raw: Any, limit: int = 800) -> str:
    """Strip secrets, base64 screenshots, and raw polygon dumps before persisting."""
    text = str(raw or "").strip()
    if not text:
        return ""
    low = text.lower()
    if "data:image" in low or "base64," in low[:200]:
        return ""
    if "points_dbu" in text or "polygon_points" in text:
        return ""
    text = _SECRET_RE.sub("[REDACTED]", text)
    text = _LONG_COORDS_RE.sub("[coords_omitted] ", text)
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def make_entry_id(kind: str, scope: str, scope_id: str, key_text: str) -> str:
    prefix = {"lexicon": "lex", "preference": "prf", "lesson": "les", "skill": "skl"}.get(kind, "mem")
    basis = "%s|%s|%s|%s" % (kind, scope, scope_id, (key_text or "").strip().lower())
    return "%s_%s" % (prefix, hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12])


@dataclass
class MemoryEntry:
    """Inspectable, bi-temporal memory item stored in human-readable JSON."""

    id: str
    kind: str  # lexicon | preference | lesson | skill
    scope: str  # global | tech | project
    scope_id: str  # "global" | tech_id | project_id
    title: str  # Short display headline (for lexicon: phrase)
    content: str  # Normalized rule / meaning / guidance
    aliases: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    avoid: str = ""  # Optional negative guardrail (what NOT to do)
    situation: str = ""  # Optional trigger condition for lessons
    params_hint: dict[str, Any] = field(default_factory=dict)
    state: str = STATE_CANDIDATE
    provenance: str = "observed"  # user_stated | ask_user | undo_retry | drc_repair | canvas_diff | repeated_workflow
    valid_from: str = field(default_factory=utc_now)
    valid_until: Optional[str] = None
    superseded_by: Optional[str] = None
    helpful_count: int = 0
    harmful_count: int = 0
    seen_count: int = 1
    last_used_at: Optional[str] = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def searchable_text(self) -> str:
        bits = [self.title, self.content, self.situation, self.avoid]
        bits.extend(self.aliases)
        bits.extend(self.tags)
        if self.params_hint:
            for k, v in self.params_hint.items():
                bits.append("%s %s" % (k, v))
        return " ".join(str(b) for b in bits if b)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "scope": self.scope,
            "scope_id": self.scope_id,
            "title": sanitize_memory_text(self.title, 140),
            "content": sanitize_memory_text(self.content, 600),
            "aliases": [sanitize_memory_text(a, 80) for a in self.aliases if sanitize_memory_text(a, 80)][:12],
            "tags": [sanitize_memory_text(t, 50) for t in self.tags if sanitize_memory_text(t, 50)][:16],
            "avoid": sanitize_memory_text(self.avoid, 300),
            "situation": sanitize_memory_text(self.situation, 240),
            "params_hint": dict(self.params_hint or {}),
            "state": self.state if self.state in VALID_STATES else STATE_CANDIDATE,
            "provenance": sanitize_memory_text(self.provenance, 60) or "observed",
            "valid_from": self.valid_from or utc_now(),
            "valid_until": self.valid_until,
            "superseded_by": self.superseded_by,
            "helpful_count": max(0, int(self.helpful_count or 0)),
            "harmful_count": max(0, int(self.harmful_count or 0)),
            "seen_count": max(1, int(self.seen_count or 1)),
            "last_used_at": self.last_used_at,
            "created_at": self.created_at or utc_now(),
            "updated_at": self.updated_at or utc_now(),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Optional["MemoryEntry"]:
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("kind") or KIND_PREF).strip().lower()
        if kind not in VALID_KINDS:
            kind = KIND_PREF
        scope = str(raw.get("scope") or SCOPE_GLOBAL).strip().lower()
        if scope not in VALID_SCOPES:
            scope = SCOPE_GLOBAL
        scope_id = str(raw.get("scope_id") or ("global" if scope == SCOPE_GLOBAL else "")).strip()
        title = sanitize_memory_text(raw.get("title") or raw.get("phrase") or "", 140)
        content = sanitize_memory_text(raw.get("content") or raw.get("meaning") or raw.get("rule") or "", 600)
        if not title and not content:
            return None
        if not title:
            title = content[:48]
        eid = str(raw.get("id") or "").strip() or make_entry_id(kind, scope, scope_id, title)
        state = str(raw.get("state") or STATE_CANDIDATE).strip().lower()
        if state not in VALID_STATES:
            state = STATE_CANDIDATE
        return cls(
            id=eid,
            kind=kind,
            scope=scope,
            scope_id=scope_id or ("global" if scope == SCOPE_GLOBAL else "default"),
            title=title,
            content=content,
            aliases=[str(a) for a in (raw.get("aliases") or []) if str(a).strip()],
            tags=[str(t) for t in (raw.get("tags") or []) if str(t).strip()],
            avoid=sanitize_memory_text(raw.get("avoid") or "", 300),
            situation=sanitize_memory_text(raw.get("situation") or "", 240),
            params_hint=dict(raw.get("params_hint") or {}) if isinstance(raw.get("params_hint"), dict) else {},
            state=state,
            provenance=str(raw.get("provenance") or "observed"),
            valid_from=str(raw.get("valid_from") or raw.get("created_at") or utc_now()),
            valid_until=str(raw["valid_until"]) if raw.get("valid_until") else None,
            superseded_by=str(raw["superseded_by"]) if raw.get("superseded_by") else None,
            helpful_count=int(raw.get("helpful_count") or 0),
            harmful_count=int(raw.get("harmful_count") or 0),
            seen_count=max(1, int(raw.get("seen_count") or 1)),
            last_used_at=str(raw["last_used_at"]) if raw.get("last_used_at") else None,
            created_at=str(raw.get("created_at") or utc_now()),
            updated_at=str(raw.get("updated_at") or utc_now()),
        )

    def prompt_line(self) -> str:
        """Compact single-line representation injected into <personalized_memory>."""
        scope_tag = {"global": "全局", "tech": "本工艺", "project": "本图"}.get(self.scope, self.scope)
        if self.kind == KIND_LEXICON:
            alias_s = ("（别名：%s）" % "/".join(self.aliases[:4])) if self.aliases else ""
            return "- [%s·术语] 「%s」%s => %s" % (scope_tag, self.title, alias_s, self.content)
        if self.kind == KIND_LESSON:
            bits = []
            if self.situation:
                bits.append("场景：%s" % self.situation)
            bits.append("经验：%s" % self.content)
            if self.avoid:
                bits.append("避坑：%s" % self.avoid)
            return "- [%s·经验] %s" % (scope_tag, "；".join(bits))
        return "- [%s·偏好] %s：%s" % (scope_tag, self.title, self.content)


@dataclass
class EpisodeRecord:
    """Compact, coordinate-free structured record of a completed agent turn."""

    turn_id: str
    ts: str = field(default_factory=utc_now)
    project_id: str = ""
    tech_id: str = ""
    user_text: str = ""
    tools_used: list[str] = field(default_factory=list)
    primitives_used: list[str] = field(default_factory=list)
    touched_layers: list[str] = field(default_factory=list)
    created_cells: list[str] = field(default_factory=list)
    rejected_tools: list[dict[str, Any]] = field(default_factory=list)
    ask_user_qa: list[dict[str, Any]] = field(default_factory=list)
    drc_events: list[dict[str, Any]] = field(default_factory=list)
    verify_status: str = "none"
    writes_count: int = 0
    undo_steps: int = 0
    undone: bool = False
    target_bbox_um: Optional[list[float]] = None
    post_snapshot: Optional[dict[str, Any]] = None
    canvas_delta: Optional[dict[str, Any]] = None
    used_memory_ids: list[str] = field(default_factory=list)
    workflow_signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "ts": self.ts,
            "project_id": self.project_id,
            "tech_id": self.tech_id,
            "user_text": sanitize_memory_text(self.user_text, 400),
            "tools_used": list(self.tools_used[:30]),
            "primitives_used": list(self.primitives_used[:12]),
            "touched_layers": list(self.touched_layers[:16]),
            "created_cells": list(self.created_cells[:10]),
            "rejected_tools": list(self.rejected_tools[:8]),
            "ask_user_qa": list(self.ask_user_qa[:6]),
            "drc_events": list(self.drc_events[:6]),
            "verify_status": self.verify_status,
            "writes_count": int(self.writes_count),
            "undo_steps": int(self.undo_steps),
            "undone": bool(self.undone),
            "target_bbox_um": list(self.target_bbox_um) if self.target_bbox_um else None,
            "post_snapshot": self.post_snapshot,
            "canvas_delta": self.canvas_delta,
            "used_memory_ids": list(self.used_memory_ids[:16]),
            "workflow_signature": self.workflow_signature,
        }


@dataclass
class SkillProposal:
    """Declarative Markdown workflow skill draft proposed from repeated successful layouts."""

    slug: str
    title: str
    summary: str
    scope: str  # global | tech
    scope_id: str
    markdown_body: str
    evidence_count: int = 2
    workflow_signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": sanitize_memory_text(self.title, 100),
            "summary": sanitize_memory_text(self.summary, 220),
            "scope": self.scope,
            "scope_id": self.scope_id,
            "markdown_body": sanitize_memory_text(self.markdown_body, 6000),
            "evidence_count": int(self.evidence_count),
            "workflow_signature": self.workflow_signature,
        }
