"""Three-domain Glass-Box Memory Store (Global / Tech-PDK / Project-GDS).

All persistent memory lives as inspectable JSON/Markdown files under `AGENT_CHANNEL_HOME`
(default `%USERPROFILE%/KLayout/agent_channel/`), with `memory_index.sqlite` maintained
strictly as a rebuildable derived index.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Optional
import zipfile

from ..session_store import _atomic_write, store_root
from .index import MemoryIndex
from .schema import (
    KIND_LESSON,
    KIND_LEXICON,
    KIND_PREF,
    KIND_SKILL,
    SCOPE_GLOBAL,
    SCOPE_PROJECT,
    SCOPE_TECH,
    STATE_CANDIDATE,
    STATE_CONFIRMED,
    STATE_DECAYED,
    STATE_DISCARDED,
    STATE_OBSERVED,
    STATE_SUPERSEDED,
    EpisodeRecord,
    MemoryEntry,
    make_entry_id,
    sanitize_memory_text,
    utc_now,
)
from .tech_fingerprint import compute_layout_fingerprint, resolve_tech_identity

DEFAULT_MEMORY_SETTINGS = {
    "learning_enabled": True,
    "require_confirmation": True,
    "auto_promote_after_3": False,
    "reflector_profile": "",
    "vision_profile": "",
}


def _safe_slug(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+", "_", (raw or "").strip()).strip("_")
    return s[:48] or "custom_skill"


def _dir_size_and_count(folder: Path) -> tuple[int, int]:
    if not folder.exists():
        return 0, 0
    if folder.is_file():
        try:
            return folder.stat().st_size, 1
        except OSError:
            return 0, 0
    total = 0
    count = 0
    for p in folder.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
                count += 1
            except OSError:
                pass
    return total, count


# Semantic subject + attribute signature extractor so rule updates in the same tech/scope
# (e.g. "以后焊盘一律放 11/0" -> "以后焊盘改放 74/0") cleanly supersede older conflicting rules
# even when their phrasing / titles differ!
_RULE_SUBJECT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("pad", re.compile(r"(焊盘|压焊|bonding|bond\s*pad|\bpad\b|铝垫)", re.I)),
    ("via", re.compile(r"(过孔|通孔|\bvia\d*\b)", re.I)),
    ("guard_ring", re.compile(r"(护环|保护环|guard[\s_]*ring)", re.I)),
    ("align_mark", re.compile(r"(对准标|角标|alignment|fiducial)", re.I)),
    ("trace", re.compile(r"(走线|连线|总线|扇出|fanout|trace|bus)", re.I)),
    ("opening", re.compile(r"(开窗|钝化|passiv|opening)", re.I)),
    ("cell_naming", re.compile(r"(单元命名|子单元前缀|命名规范|前缀|cell\s*name)", re.I)),
    ("grid", re.compile(r"(制造网格|栅格|\bgrid\b|\bdbu\b)", re.I)),
]
_RULE_LD_RE = re.compile(r"\b\d{1,4}\s*/\s*\d{1,4}\b")
_RULE_UM_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:um|µm|μm|nm)", re.I)


def _rule_semantic_key(kind: str, title: str, content: str) -> Optional[tuple[str, str]]:
    """Return `(subject, attribute)` if an entry states a structured layout rule that can be superseded."""
    if kind not in (KIND_PREF, KIND_LESSON, KIND_LEXICON):
        return None
    blob = "%s %s" % (title or "", content or "")
    subject = ""
    for subj, pat in _RULE_SUBJECT_PATTERNS:
        if pat.search(blob):
            subject = subj
            break
    if not subject:
        return None
    if _RULE_LD_RE.search(blob) or any(w in blob.lower() for w in ("放", "图层", "层", "layer", "改到", "改为", "一律")):
        if _RULE_LD_RE.search(blob):
            return (subject, "layer")
    if any(w in blob.lower() for w in ("线宽", "width")) and _RULE_UM_RE.search(blob):
        return (subject, "width")
    if any(w in blob.lower() for w in ("间距", "space", "pitch")) and _RULE_UM_RE.search(blob):
        return (subject, "space")
    if any(w in blob.lower() for w in ("包边", "内缩", "enclosure", "inset")) and _RULE_UM_RE.search(blob):
        return (subject, "enclosure")
    if subject == "cell_naming":
        return (subject, "naming")
    return None


class MemoryStore:
    """Manages three-domain inspectable memory files, bi-temporal lifecycle, and FTS5 index."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root is not None else store_root()
        self.global_dir = self.root / "global"
        self.tech_dir = self.root / "tech"
        self.projects_dir = self.root / "projects"
        self.settings_path = self.global_dir / "settings.json"
        self.index_path = self.root / "memory_index.sqlite"
        self._lock = threading.RLock()
        self.index = MemoryIndex(self.index_path)

    # --- Settings ---

    def load_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_MEMORY_SETTINGS)
        if not self.settings_path.exists():
            return out
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in DEFAULT_MEMORY_SETTINGS:
                    if k in data:
                        out[k] = data[k]
        except Exception:
            pass
        return out

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cur = self.load_settings()
            for k in DEFAULT_MEMORY_SETTINGS:
                if k in patch:
                    cur[k] = patch[k]
            _atomic_write(self.settings_path, json.dumps(cur, ensure_ascii=False, indent=2))
            return cur

    # --- File path mapping per domain ---

    def _bucket_path(self, scope: str, scope_id: str) -> Path:
        if scope == SCOPE_GLOBAL:
            return self.global_dir / "entries.json"
        if scope == SCOPE_TECH:
            return self.tech_dir / (scope_id or "default") / "entries.json"
        return self.projects_dir / (scope_id or "unsaved") / "v4_entries.json"

    def _tech_profile_path(self, tech_id: str) -> Path:
        return self.tech_dir / tech_id / "profile.json"

    def _tech_ingest_path(self, tech_id: str) -> Path:
        return self.tech_dir / tech_id / "tech_ingest.json"

    def save_tech_ingest(self, tech_id: str, ingested: dict[str, Any]) -> None:
        """Persist parsed .lyp/.lyt/.drc layer dictionary & rules under the isolated Tech domain."""
        if not tech_id or not isinstance(ingested, dict):
            return
        with self._lock:
            payload = dict(ingested)
            payload["tech_id"] = tech_id
            payload["updated"] = utc_now()
            _atomic_write(self._tech_ingest_path(tech_id), json.dumps(payload, ensure_ascii=False, indent=2))

    def load_tech_ingest(self, tech_id: str) -> dict[str, Any]:
        if not tech_id:
            return {}
        p = self._tech_ingest_path(tech_id)
        if not p.is_file():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _read_bucket(self, path: Path) -> list[MemoryEntry]:
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []
        items = raw.get("entries") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        out: list[MemoryEntry] = []
        for item in items:
            e = MemoryEntry.from_dict(item)
            if e is not None:
                out.append(e)
        return out

    def _write_bucket(self, path: Path, entries: list[MemoryEntry]) -> None:
        payload = {"schema": "klayout-agent-memory-v4", "updated": utc_now(), "entries": [e.to_dict() for e in entries]}
        _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2))

    # --- Tech & Layout Fingerprints ---

    def list_tech_profiles(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.tech_dir.is_dir():
            return out
        for sub in sorted(self.tech_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sub.is_dir():
                continue
            pp = sub / "profile.json"
            if pp.is_file():
                try:
                    data = json.loads(pp.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        out.append(data)
                except Exception:
                    pass
        return out

    def register_tech_context(
        self, live_info: Optional[dict[str, Any]], *, layout_path: str = ""
    ) -> dict[str, Any]:
        """Resolve and persist the isolated Tech/PDK identity for the active layout."""
        with self._lock:
            existing = self.list_tech_profiles()
            resolved = resolve_tech_identity(live_info, layout_path=layout_path, existing_techs=existing)
            tid = str(resolved.get("tech_id") or "")
            if tid:
                pp = self._tech_profile_path(tid)
                prev: dict[str, Any] = {}
                if pp.is_file():
                    try:
                        prev = json.loads(pp.read_text(encoding="utf-8"))
                    except Exception:
                        prev = {}
                merged = {
                    "tech_id": tid,
                    "label": prev.get("custom_label") or resolved.get("label") or tid,
                    "custom_label": prev.get("custom_label") or "",
                    "dbu": resolved.get("dbu", 0.001),
                    "layers": resolved.get("layers") or prev.get("layers") or [],
                    "explicit": bool(resolved.get("explicit") or prev.get("explicit")),
                    "updated": utc_now(),
                }
                _atomic_write(pp, json.dumps(merged, ensure_ascii=False, indent=2))
                return merged
            return resolved

    def rename_tech_label(self, tech_id: str, new_label: str) -> bool:
        with self._lock:
            pp = self._tech_profile_path(tech_id)
            if not pp.is_file():
                return False
            try:
                data = json.loads(pp.read_text(encoding="utf-8"))
            except Exception:
                return False
            clean = sanitize_memory_text(new_label, 80)
            if not clean:
                return False
            data["label"] = clean
            data["custom_label"] = clean
            data["updated"] = utc_now()
            _atomic_write(pp, json.dumps(data, ensure_ascii=False, indent=2))
            return True

    def record_layout_fingerprint(self, project_id: str, layout_path: str, live_info: Optional[dict[str, Any]]) -> str:
        """Store lightweight structural fingerprint inside project meta.json for rename/move resilience."""
        fp = compute_layout_fingerprint(live_info)
        if not fp or not project_id:
            return fp
        with self._lock:
            mp = self.projects_dir / project_id / "meta.json"
            data: dict[str, Any] = {}
            if mp.is_file():
                try:
                    data = json.loads(mp.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
            data.setdefault("project_id", project_id)
            if layout_path:
                data["layout_path"] = layout_path
            data["layout_fingerprint"] = fp
            data["updated"] = utc_now()
            _atomic_write(mp, json.dumps(data, ensure_ascii=False, indent=2))
        return fp

    def find_moved_project_by_fingerprint(self, current_project_id: str, fingerprint: str) -> Optional[dict[str, Any]]:
        """If a GDS was moved/renamed, locate an earlier project directory with the same structural fingerprint."""
        if not fingerprint or not self.projects_dir.is_dir():
            return None
        for sub in self.projects_dir.iterdir():
            if not sub.is_dir() or sub.name == current_project_id:
                continue
            mp = sub / "meta.json"
            if not mp.is_file():
                continue
            try:
                meta = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("layout_fingerprint") == fingerprint:
                # Only suggest if that earlier project actually holds v4 memory entries
                if (sub / "v4_entries.json").is_file():
                    return meta
        return None

    def migrate_project_entries(self, from_project_id: str, to_project_id: str) -> int:
        if not from_project_id or not to_project_id or from_project_id == to_project_id:
            return 0
        with self._lock:
            src_entries = self._read_bucket(self._bucket_path(SCOPE_PROJECT, from_project_id))
            if not src_entries:
                return 0
            dst_path = self._bucket_path(SCOPE_PROJECT, to_project_id)
            dst_entries = self._read_bucket(dst_path)
            existing_titles = {e.title.lower() for e in dst_entries}
            moved = 0
            for e in src_entries:
                if e.state in (STATE_DISCARDED, STATE_SUPERSEDED):
                    continue
                if e.title.lower() in existing_titles:
                    continue
                cloned = MemoryEntry.from_dict(
                    dict(e.to_dict(), scope=SCOPE_PROJECT, scope_id=to_project_id, id=make_entry_id(e.kind, SCOPE_PROJECT, to_project_id, e.title))
                )
                if cloned is not None:
                    dst_entries.append(cloned)
                    self.index.upsert(cloned)
                    moved += 1
            if moved:
                self._write_bucket(dst_path, dst_entries)
            return moved

    # --- Entry Listing & Lifecycle CRUD ---

    def all_entries(self, *, include_inactive: bool = False) -> list[MemoryEntry]:
        entries: list[MemoryEntry] = []
        paths: list[Path] = [self.global_dir / "entries.json"]
        if self.tech_dir.is_dir():
            for sub in self.tech_dir.iterdir():
                if sub.is_dir():
                    paths.append(sub / "entries.json")
        if self.projects_dir.is_dir():
            for sub in self.projects_dir.iterdir():
                if sub.is_dir():
                    paths.append(sub / "v4_entries.json")
        for p in paths:
            for e in self._read_bucket(p):
                if include_inactive or e.state not in (STATE_DISCARDED, STATE_SUPERSEDED):
                    entries.append(e)
        return entries

    def list_entries(
        self,
        *,
        scope: Optional[str] = None,
        scope_id: Optional[str] = None,
        kind: Optional[str] = None,
        states: Optional[tuple[str, ...]] = None,
    ) -> list[MemoryEntry]:
        out: list[MemoryEntry] = []
        for e in self.all_entries(include_inactive=True):
            if scope and e.scope != scope:
                continue
            if scope_id and e.scope_id != scope_id:
                continue
            if kind and e.kind != kind:
                continue
            if states and e.state not in states:
                continue
            out.append(e)
        out.sort(key=lambda x: x.updated_at or "", reverse=True)
        return out

    def get_entry(self, entry_id: str) -> Optional[MemoryEntry]:
        for e in self.all_entries(include_inactive=True):
            if e.id == entry_id:
                return e
        return None

    def rebuild_index(self) -> int:
        with self._lock:
            return self.index.rebuild(self.all_entries(include_inactive=True))

    def upsert_entry(
        self,
        *,
        kind: str,
        scope: str,
        scope_id: str,
        title: str,
        content: str,
        aliases: Optional[list[str]] = None,
        tags: Optional[list[str]] = None,
        avoid: str = "",
        situation: str = "",
        params_hint: Optional[dict[str, Any]] = None,
        provenance: str = "observed",
        initial_state: Optional[str] = None,
    ) -> tuple[MemoryEntry, bool]:
        """Insert or update an entry with deduplication, bi-temporal superseding, and 4-state promotion.

        Returns `(entry, should_propose_to_user)`.
        """
        clean_title = sanitize_memory_text(title, 140)
        clean_content = sanitize_memory_text(content, 600)
        if not clean_title and not clean_content:
            raise ValueError("empty memory entry")
        if not clean_title:
            clean_title = clean_content[:48]
        sid = "global" if scope == SCOPE_GLOBAL else (scope_id or "default")
        settings = self.load_settings()

        with self._lock:
            bpath = self._bucket_path(scope, sid)
            entries = self._read_bucket(bpath)
            now = utc_now()

            # Check existing active entries in the same bucket for exact match, title conflict, OR semantic rule update!
            title_low = clean_title.lower()
            new_sem_key = _rule_semantic_key(kind, clean_title, clean_content)
            exact_idx = None
            conflict_indices: list[int] = []
            for idx, old in enumerate(entries):
                if old.state in (STATE_DISCARDED, STATE_SUPERSEDED):
                    continue
                if old.kind == kind and old.title.lower() == title_low:
                    if old.content.strip().lower() == clean_content.strip().lower():
                        exact_idx = idx
                    else:
                        conflict_indices.append(idx)
                elif (
                    new_sem_key is not None
                    and old.kind == kind
                    and _rule_semantic_key(old.kind, old.title, old.content) == new_sem_key
                ):
                    if old.content.strip().lower() == clean_content.strip().lower():
                        exact_idx = idx
                    else:
                        conflict_indices.append(idx)

            if exact_idx is not None:
                old = entries[exact_idx]
                old.seen_count += 1
                old.updated_at = now
                if aliases:
                    old.aliases = list(dict.fromkeys(old.aliases + [a for a in aliases if a]))[:12]
                if tags:
                    old.tags = list(dict.fromkeys(old.tags + [t for t in tags if t]))[:16]
                if params_hint:
                    old.params_hint.update(params_hint)
                should_propose = False
                if initial_state == STATE_CONFIRMED or provenance == "user_stated":
                    old.state = STATE_CONFIRMED
                elif old.state == STATE_OBSERVED and old.seen_count >= 2:
                    old.state = STATE_CANDIDATE
                    should_propose = True
                elif old.state == STATE_CANDIDATE:
                    if settings.get("auto_promote_after_3") and not settings.get("require_confirmation") and old.seen_count >= 3:
                        old.state = STATE_CONFIRMED
                    else:
                        should_propose = True
                self._write_bucket(bpath, entries)
                self.index.upsert(old)
                return old, should_propose

            # Determine initial lifecycle state
            if initial_state in (STATE_OBSERVED, STATE_CANDIDATE, STATE_CONFIRMED):
                state = initial_state
            elif provenance == "user_stated":
                state = STATE_CONFIRMED
            elif provenance in ("ask_user", "undo_retry", "drc_repair", "canvas_diff"):
                state = STATE_CANDIDATE
            else:
                state = STATE_OBSERVED

            existing_ids = {e.id for e in entries}
            nonce = len(entries)
            eid = make_entry_id(kind, scope, sid, "%s|%s|%s|%d" % (clean_title, clean_content, now, nonce))
            while eid in existing_ids:
                nonce += 1
                eid = make_entry_id(kind, scope, sid, "%s|%s|%s|%d" % (clean_title, clean_content, now, nonce))
            new_entry = MemoryEntry(
                id=eid,
                kind=kind,
                scope=scope,
                scope_id=sid,
                title=clean_title,
                content=clean_content,
                aliases=list(dict.fromkeys(a for a in (aliases or []) if a))[:12],
                tags=list(dict.fromkeys(t for t in (tags or []) if t))[:16],
                avoid=sanitize_memory_text(avoid, 300),
                situation=sanitize_memory_text(situation, 240),
                params_hint=dict(params_hint or {}),
                state=state,
                provenance=provenance,
                valid_from=now,
                valid_until=None,
                superseded_by=None,
                created_at=now,
                updated_at=now,
            )

            # Bi-temporal non-destructive superseding: only confirmed entries supersede old confirmed ones
            if state == STATE_CONFIRMED and conflict_indices:
                for cidx in conflict_indices:
                    old = entries[cidx]
                    old.state = STATE_SUPERSEDED
                    old.valid_until = now
                    old.superseded_by = new_entry.id
                    old.updated_at = now
                    self.index.upsert(old)

            entries.append(new_entry)
            self._write_bucket(bpath, entries)
            self.index.upsert(new_entry)
            should_propose = state == STATE_CANDIDATE
            return new_entry, should_propose

    def confirm_entry(
        self,
        entry_id: str,
        *,
        new_scope: Optional[str] = None,
        new_scope_id: Optional[str] = None,
        new_title: Optional[str] = None,
        new_content: Optional[str] = None,
    ) -> Optional[MemoryEntry]:
        """Confirm a candidate entry, optionally moving it to a different domain scope."""
        with self._lock:
            target = self.get_entry(entry_id)
            if target is None:
                return None
            old_path = self._bucket_path(target.scope, target.scope_id)
            old_entries = self._read_bucket(old_path)
            now = utc_now()

            dst_scope = new_scope if new_scope in (SCOPE_GLOBAL, SCOPE_TECH, SCOPE_PROJECT) else target.scope
            dst_sid = (
                "global"
                if dst_scope == SCOPE_GLOBAL
                else (new_scope_id if new_scope_id is not None else target.scope_id)
            )
            moving = (dst_scope != target.scope) or (dst_sid != target.scope_id)

            if new_title is not None and sanitize_memory_text(new_title, 140):
                target.title = sanitize_memory_text(new_title, 140)
            if new_content is not None and sanitize_memory_text(new_content, 600):
                target.content = sanitize_memory_text(new_content, 600)
            target.scope = dst_scope
            target.scope_id = dst_sid or ("global" if dst_scope == SCOPE_GLOBAL else "default")
            target.state = STATE_CONFIRMED
            target.valid_until = None
            target.superseded_by = None
            target.updated_at = now

            if moving:
                old_entries = [e for e in old_entries if e.id != entry_id]
                self._write_bucket(old_path, old_entries)
                dst_path = self._bucket_path(target.scope, target.scope_id)
                dst_entries = self._read_bucket(dst_path)
            else:
                dst_path = old_path
                dst_entries = [e for e in old_entries if e.id != entry_id]

            # Supersede conflicting confirmed entry in destination bucket with same title+kind
            for other in dst_entries:
                if (
                    other.state == STATE_CONFIRMED
                    and other.kind == target.kind
                    and other.title.lower() == target.title.lower()
                ):
                    other.state = STATE_SUPERSEDED
                    other.valid_until = now
                    other.superseded_by = target.id
                    other.updated_at = now
                    self.index.upsert(other)

            dst_entries.append(target)
            self._write_bucket(dst_path, dst_entries)
            self.index.upsert(target)
            return target

    def set_entry_state(self, entry_id: str, new_state: str, *, mark_harmful: bool = False) -> bool:
        with self._lock:
            target = self.get_entry(entry_id)
            if target is None:
                return False
            bpath = self._bucket_path(target.scope, target.scope_id)
            entries = self._read_bucket(bpath)
            now = utc_now()
            changed = False
            for e in entries:
                if e.id == entry_id:
                    e.state = new_state
                    if new_state in (STATE_DISCARDED, STATE_DECAYED, STATE_SUPERSEDED):
                        e.valid_until = now
                    elif new_state == STATE_CONFIRMED:
                        e.valid_until = None
                    if mark_harmful:
                        e.harmful_count += 1
                    e.updated_at = now
                    self.index.upsert(e)
                    changed = True
                    break
            if changed:
                self._write_bucket(bpath, entries)
            return changed

    def delete_entry(self, entry_id: str) -> bool:
        with self._lock:
            target = self.get_entry(entry_id)
            if target is None:
                return False
            bpath = self._bucket_path(target.scope, target.scope_id)
            entries = [e for e in self._read_bucket(bpath) if e.id != entry_id]
            self._write_bucket(bpath, entries)
            self.index.delete(entry_id)
            return True

    def record_usage_feedback(self, entry_ids: list[str], *, helpful: bool = True) -> None:
        if not entry_ids:
            return
        wanted = set(entry_ids)
        now = utc_now()
        with self._lock:
            # Group updates by bucket path
            buckets: dict[Path, list[MemoryEntry]] = {}
            for eid in wanted:
                e = self.get_entry(eid)
                if e is None:
                    continue
                bp = self._bucket_path(e.scope, e.scope_id)
                if bp not in buckets:
                    buckets[bp] = self._read_bucket(bp)
            for bp, entries in buckets.items():
                dirty = False
                for e in entries:
                    if e.id in wanted:
                        if helpful:
                            e.helpful_count += 1
                        else:
                            e.harmful_count += 1
                            if e.harmful_count >= 2 and e.harmful_count > e.helpful_count:
                                e.state = STATE_DECAYED
                                e.valid_until = now
                        e.last_used_at = now
                        e.updated_at = now
                        self.index.upsert(e)
                        dirty = True
                if dirty:
                    self._write_bucket(bp, entries)

    # --- Turn-Time Fast Hybrid Retrieval ---

    def retrieve_for_turn(
        self,
        user_text: str,
        *,
        tech_id: str = "",
        project_id: str = "",
        active_layers: Optional[list[str]] = None,
        max_items: int = 8,
        max_chars: int = 2000,
    ) -> dict[str, Any]:
        """Fast (<10ms) strictly domain-isolated retrieval for <personalized_memory> injection."""
        if not self.index_path.exists():
            self.rebuild_index()
        hits = self.index.search_ids(
            user_text,
            tech_id=tech_id,
            project_id=project_id,
            states=(STATE_CONFIRMED,),
            extra_tags=list(active_layers or [])[:16],
            limit=max_items * 2,
        )
        # Also include high-priority global/project confirmed preferences if slots remain
        by_id: dict[str, MemoryEntry] = {}
        selected: list[MemoryEntry] = []
        used_chars = 0

        for eid, _score in hits:
            if len(selected) >= max_items:
                break
            entry = self.get_entry(eid)
            if entry is None or entry.state != STATE_CONFIRMED or entry.valid_until:
                continue
            # Double-check hard isolation boundary in Python as defense-in-depth
            if entry.scope == SCOPE_TECH and entry.scope_id != tech_id:
                continue
            if entry.scope == SCOPE_PROJECT and entry.scope_id != project_id:
                continue
            line = entry.prompt_line()
            if used_chars + len(line) > max_chars:
                continue
            selected.append(entry)
            by_id[entry.id] = entry
            used_chars += len(line) + 1

        if not selected:
            return {"entries": [], "block": "", "provenance": []}

        lines = [
            "<personalized_memory>",
            "（以下为你历史上已确认的个人习惯与当前工艺/版图经验；若与用户本轮新指令冲突，永远以本轮用户指令为准）",
        ]
        prov: list[dict[str, Any]] = []
        for e in selected:
            lines.append(e.prompt_line())
            prov.append(
                {
                    "id": e.id,
                    "kind": e.kind,
                    "scope": e.scope,
                    "scope_id": e.scope_id,
                    "title": e.title,
                    "content": e.content,
                }
            )
        lines.append("</personalized_memory>")
        return {
            "entries": selected,
            "block": "\n".join(lines),
            "provenance": prov,
        }

    # --- Episode Logging (Source of Truth for Async Reflection & Skill Distillation) ---

    def _episodes_path(self, project_id: str) -> Path:
        return self.projects_dir / (project_id or "unsaved") / "episodes.jsonl"

    def append_episode(self, ep: EpisodeRecord) -> None:
        with self._lock:
            p = self._episodes_path(ep.project_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ep.to_dict(), ensure_ascii=False) + "\n")

    def load_recent_episodes(self, project_id: str, limit: int = 20) -> list[dict[str, Any]]:
        p = self._episodes_path(project_id)
        if not p.is_file():
            return []
        episodes: list[dict[str, Any]] = []
        undone_ids: set[str] = set()
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
                if obj.get("event") == "turn_undone":
                    tid = str(obj.get("turn_id") or "").strip()
                    if tid:
                        undone_ids.add(tid)
                    continue
                episodes.append(obj)
        except Exception:
            pass
        if undone_ids:
            for ep in episodes:
                if str(ep.get("turn_id") or "") in undone_ids:
                    ep["undone"] = True
        return episodes[-limit:] if limit > 0 else episodes

    def mark_last_episode_undone(self, project_id: str, *, turn_id: str = "") -> Optional[dict[str, Any]]:
        """Append a non-destructive `turn_undone` event (zero truncation of historical episodes)."""
        with self._lock:
            p = self._episodes_path(project_id)
            if not p.is_file():
                return None
            rows = self.load_recent_episodes(project_id, limit=0)
            target = None
            req_tid = str(turn_id or "").strip()
            for idx in range(len(rows) - 1, -1, -1):
                ep = rows[idx]
                if req_tid:
                    if str(ep.get("turn_id") or "") == req_tid and not ep.get("undone"):
                        target = ep
                        break
                elif int(ep.get("writes_count") or 0) > 0 and not ep.get("undone"):
                    target = ep
                    break
            if target is not None:
                target["undone"] = True
                ev = {
                    "event": "turn_undone",
                    "turn_id": str(target.get("turn_id") or ""),
                    "ts": utc_now(),
                }
                with p.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                used = target.get("used_memory_ids") or []
                if used:
                    self.record_usage_feedback(used, helpful=False)
            return target

    # --- Declarative Skill Persistence ---

    def save_skill_markdown(
        self,
        *,
        scope: str,
        scope_id: str,
        slug: str,
        title: str,
        markdown_body: str,
    ) -> Path:
        clean_slug = _safe_slug(slug)
        if scope == SCOPE_TECH and scope_id:
            folder = self.tech_dir / scope_id / "skills"
        else:
            folder = self.root / "skills"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / ("%s.md" % clean_slug)
        header = "# %s\n\n" % sanitize_memory_text(title, 100) if not markdown_body.lstrip().startswith("#") else ""
        _atomic_write(target, header + sanitize_memory_text(markdown_body, 12_000))
        return target

    def list_custom_skills(self, tech_id: str = "") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        dirs = [("global", self.root / "skills")]
        if tech_id:
            dirs.append(("tech", self.tech_dir / tech_id / "skills"))
        for scope, folder in dirs:
            if not folder.is_dir():
                continue
            for f in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                if f.is_file() and f.suffix.lower() in (".md", ".txt", ".json"):
                    try:
                        size = f.stat().st_size
                        preview = f.read_text(encoding="utf-8", errors="replace")[:260]
                    except OSError:
                        size, preview = 0, ""
                    out.append(
                        {
                            "scope": scope,
                            "scope_id": tech_id if scope == "tech" else "global",
                            "slug": f.stem,
                            "name": f.name,
                            "path": str(f),
                            "size_bytes": size,
                            "preview": preview,
                        }
                    )
        return out

    # --- Storage Governance, Key-Free Export/Import & Confidentiality Purge ---

    def storage_stats(self) -> dict[str, Any]:
        cfg_b, cfg_n = _dir_size_and_count(self.root / "config.json")
        g_b, g_n = _dir_size_and_count(self.global_dir)
        s_b, s_n = _dir_size_and_count(self.root / "skills")
        t_b, t_n = _dir_size_and_count(self.tech_dir)
        p_b, p_n = _dir_size_and_count(self.projects_dir)
        paste_b, paste_n = _dir_size_and_count(self.root / "paste")
        idx_b, idx_n = _dir_size_and_count(self.index_path)
        return {
            "root": str(self.root),
            "total_bytes": cfg_b + g_b + s_b + t_b + p_b + paste_b + idx_b,
            "buckets": {
                "config": {"bytes": cfg_b, "files": cfg_n, "safe_to_clear": False, "label": "接口配置 (config.json)"},
                "global": {"bytes": g_b + s_b, "files": g_n + s_n, "safe_to_clear": False, "label": "个人话语与全局技能"},
                "tech": {"bytes": t_b, "files": t_n, "safe_to_clear": False, "label": "工艺/PDK 经验与技能"},
                "projects": {"bytes": p_b, "files": p_n, "safe_to_clear": True, "label": "单图历史对话与轨迹"},
                "paste": {"bytes": paste_b, "files": paste_n, "safe_to_clear": True, "label": "临时剪贴板截图缓存"},
                "index": {"bytes": idx_b, "files": idx_n, "safe_to_clear": True, "label": "本地检索索引（可重建）"},
            },
        }

    def clear_paste_cache(self) -> dict[str, Any]:
        paste_dir = self.root / "paste"
        freed = 0
        removed = 0
        failed: list[str] = []
        if paste_dir.is_dir():
            for f in list(paste_dir.iterdir()):
                try:
                    if f.is_file():
                        sz = f.stat().st_size
                        f.unlink()
                        if f.exists():
                            failed.append(f.name)
                        else:
                            freed += sz
                            removed += 1
                    elif f.is_dir():
                        shutil.rmtree(f)
                        if f.exists():
                            failed.append(f.name)
                        else:
                            removed += 1
                except OSError as exc:
                    failed.append("%s (%s)" % (f.name, exc))
        out: dict[str, Any] = {
            "ok": len(failed) == 0,
            "removed_files": removed,
            "freed_bytes": freed,
            "failed": failed,
        }
        if failed:
            out["error"] = "部分缓存被占用或无权限删除：%s" % ", ".join(failed[:5])
        return out

    def purge_sensitive_history(
        self, *, include_projects: bool = True, include_paste: bool = True, include_tech: bool = False
    ) -> dict[str, Any]:
        """Confidentiality purge: clears session histories & paste screenshots while keeping config.json.

        Strictly verifies every target was actually removed; never reports ok=True when a file/dir is locked!
        """
        with self._lock:
            removed_dirs = 0
            failed: list[str] = []
            paste_res = self.clear_paste_cache() if include_paste else {"ok": True, "removed_files": 0, "freed_bytes": 0, "failed": []}
            failed.extend(str(x) for x in (paste_res.get("failed") or []))
            if include_projects and self.projects_dir.is_dir():
                for sub in list(self.projects_dir.iterdir()):
                    try:
                        if sub.is_dir():
                            shutil.rmtree(sub)
                        else:
                            sub.unlink(missing_ok=True)
                        if sub.exists():
                            failed.append(sub.name)
                        else:
                            removed_dirs += 1
                    except OSError as exc:
                        failed.append("%s (%s)" % (sub.name, exc))
            if include_tech and self.tech_dir.is_dir():
                for sub in list(self.tech_dir.iterdir()):
                    try:
                        if sub.is_dir():
                            shutil.rmtree(sub)
                        else:
                            sub.unlink(missing_ok=True)
                        if sub.exists():
                            failed.append(sub.name)
                        else:
                            removed_dirs += 1
                    except OSError as exc:
                        failed.append("%s (%s)" % (sub.name, exc))
            self.rebuild_index()
            out: dict[str, Any] = {
                "ok": len(failed) == 0,
                "removed_dirs": removed_dirs,
                "paste_removed": paste_res["removed_files"],
                "paste_freed_bytes": paste_res["freed_bytes"],
                "failed": failed,
            }
            if failed:
                out["error"] = "部分目录或文件被占用/无权限，未完全清除：%s" % ", ".join(failed[:5])
            return out

    def export_memory_bundle(self, zip_path: Path) -> dict[str, Any]:
        """Export portable personal & tech memory bundle (.zip) — STRICTLY excludes config.json/secrets!"""
        dest = Path(zip_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        include_roots = [
            ("global", self.global_dir),
            ("skills", self.root / "skills"),
            ("tech", self.tech_dir),
        ]
        written = 0
        with self._lock:
            with zipfile.ZipFile(str(dest), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for prefix, folder in include_roots:
                    if not folder.is_dir():
                        continue
                    for p in folder.rglob("*"):
                        if not p.is_file():
                            continue
                        low = p.name.lower()
                        if low == "config.json" or "secret" in low or "key" in low:
                            continue
                        rel = "%s/%s" % (prefix, p.relative_to(folder).as_posix())
                        zf.write(str(p), rel)
                        written += 1
        return {"ok": True, "path": str(dest), "files": written}

    def import_memory_bundle(self, zip_path: Path) -> dict[str, Any]:
        """Safely import a personal memory bundle without overwriting config.json or escaping root."""
        src = Path(zip_path)
        if not src.is_file():
            return {"ok": False, "error": "文件不存在"}
        imported = 0
        with self._lock:
            with zipfile.ZipFile(str(src), "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = info.filename.replace("\\", "/").lstrip("/")
                    if ".." in Path(rel).parts:
                        continue
                    top = rel.split("/", 1)[0]
                    if top not in ("global", "skills", "tech"):
                        continue
                    if Path(rel).name.lower() == "config.json":
                        continue
                    target = (self.root / rel).resolve()
                    try:
                        target.relative_to(self.root.resolve())
                    except ValueError:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info.filename))
                    imported += 1
            self.rebuild_index()
        return {"ok": True, "imported_files": imported}

    # --- Team Tech Pack Sharing (Single-Tech Key-Free Export / Merge Import) ---

    def export_team_tech_pack(self, tech_id: str, zip_path: Path) -> dict[str, Any]:
        """Export a single Tech/PDK pack for team-wide sharing (zero keys, zero personal/project data)."""
        tid = str(tech_id or "").strip()
        if not tid:
            return {"ok": False, "error": "请先选择要导出的工艺域"}
        dest = Path(zip_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            profiles = {str(p.get("tech_id") or ""): p for p in self.list_tech_profiles()}
            prof = profiles.get(tid) or {"tech_id": tid, "label": tid, "dbu": 0.001, "layers": []}
            raw_entries = self.list_entries(scope=SCOPE_TECH, scope_id=tid)
            confirmed = [e for e in raw_entries if e.state == STATE_CONFIRMED]

            clean_entries: list[dict[str, Any]] = []
            for e in confirmed:
                clean_entries.append(
                    {
                        "kind": e.kind,
                        "title": sanitize_memory_text(e.title, 140),
                        "content": sanitize_memory_text(e.content, 600),
                        "aliases": list(e.aliases or [])[:12],
                        "tags": list(e.tags or [])[:16],
                        "avoid": sanitize_memory_text(e.avoid, 300),
                        "situation": sanitize_memory_text(e.situation, 240),
                    }
                )

            ingest = self.load_tech_ingest(tid)
            clean_ingest: Optional[dict[str, Any]] = None
            if isinstance(ingest, dict) and (ingest.get("layers") or ingest.get("rules")):
                clean_ingest = dict(ingest)
                # Strip absolute local file paths from sources -> basenames only
                clean_ingest["sources"] = [Path(str(s)).name for s in (ingest.get("sources") or []) if s]

            skills_dir = self.tech_dir / tid / "skills"
            skill_files: list[tuple[str, bytes]] = []
            if skills_dir.is_dir():
                for sf in sorted(skills_dir.glob("*.md")):
                    if sf.is_file():
                        body = sanitize_memory_text(sf.read_text(encoding="utf-8", errors="ignore"), 16000)
                        skill_files.append((sf.name, body.encode("utf-8")))

            manifest = {
                "schema": "klayout-team-tech-pack-v1",
                "exported_at": utc_now(),
                "tech_id": tid,
                "label": sanitize_memory_text(str(prof.get("label") or tid), 80),
                "dbu": float(prof.get("dbu") or 0.001),
                "layers": list(prof.get("layers") or [])[:128],
                "entry_count": len(clean_entries),
                "skill_count": len(skill_files),
                "has_tech_ingest": clean_ingest is not None,
            }

            with zipfile.ZipFile(str(dest), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                zf.writestr("entries.json", json.dumps(clean_entries, ensure_ascii=False, indent=2).encode("utf-8"))
                if clean_ingest is not None:
                    zf.writestr("tech_ingest.json", json.dumps(clean_ingest, ensure_ascii=False, indent=2).encode("utf-8"))
                for sname, sbytes in skill_files:
                    zf.writestr("skills/%s" % sname, sbytes)

        return {
            "ok": True,
            "path": str(dest),
            "tech_id": tid,
            "label": manifest["label"],
            "entries": len(clean_entries),
            "skills": len(skill_files),
            "has_tech_ingest": clean_ingest is not None,
        }

    def import_team_tech_pack(self, zip_path: Path, target_tech_id: str = "") -> dict[str, Any]:
        """Merge a shared Team Tech Pack (.zip) into target (or manifest) Tech domain idempotently."""
        src = Path(zip_path)
        if not src.is_file():
            return {"ok": False, "error": "文件不存在"}
        try:
            with zipfile.ZipFile(str(src), "r") as zf:
                names = set(zf.namelist())
                if "manifest.json" not in names:
                    return {"ok": False, "error": "不是有效的团队工艺包（缺少 manifest.json）"}
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                if not isinstance(manifest, dict) or manifest.get("schema") != "klayout-team-tech-pack-v1":
                    return {"ok": False, "error": "不支持的工艺包版本格式"}

                tid = str(target_tech_id or manifest.get("tech_id") or "").strip()
                if not tid:
                    return {"ok": False, "error": "工艺包缺少 tech_id"}
                label = sanitize_memory_text(str(manifest.get("label") or tid), 80)

                raw_entries = []
                if "entries.json" in names:
                    loaded = json.loads(zf.read("entries.json").decode("utf-8"))
                    if isinstance(loaded, list):
                        raw_entries = loaded

                ingest_data = None
                if "tech_ingest.json" in names:
                    loaded_ing = json.loads(zf.read("tech_ingest.json").decode("utf-8"))
                    if isinstance(loaded_ing, dict):
                        ingest_data = loaded_ing

                skill_payloads: list[tuple[str, str]] = []
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = info.filename.replace("\\", "/").lstrip("/")
                    if ".." in Path(rel).parts:
                        continue
                    if rel.startswith("skills/") and rel.lower().endswith(".md"):
                        safe_name = Path(rel).name
                        if safe_name and safe_name not in (".", ".."):
                            skill_payloads.append(
                                (safe_name, sanitize_memory_text(zf.read(info.filename).decode("utf-8", errors="ignore"), 16000))
                            )
        except Exception as exc:
            return {"ok": False, "error": "读取团队工艺包失败：%s" % exc}

        # Ensure tech profile exists in tech/<tid>/profile.json
        pp = self._tech_profile_path(tid)
        if not pp.is_file():
            merged = {
                "tech_id": tid,
                "label": label,
                "custom_label": label,
                "dbu": float(manifest.get("dbu") or 0.001),
                "layers": list(manifest.get("layers") or [])[:128],
                "explicit": True,
                "updated": utc_now(),
            }
            _atomic_write(pp, json.dumps(merged, ensure_ascii=False, indent=2))
        else:
            try:
                existing_prof = json.loads(pp.read_text(encoding="utf-8"))
            except Exception:
                existing_prof = {}
            cur_lbl = str(existing_prof.get("label") or "")
            if label and (not cur_lbl or cur_lbl.startswith("自动工艺")):
                self.rename_tech_label(tid, label)

        # Merge tech_ingest snapshot if richer or absent
        if isinstance(ingest_data, dict):
            cur_ing = self.load_tech_ingest(tid)
            if not cur_ing or (
                len(ingest_data.get("layers") or {}) >= len((cur_ing or {}).get("layers") or {})
                and len(ingest_data.get("rules") or []) >= len((cur_ing or {}).get("rules") or [])
            ):
                self.save_tech_ingest(tid, ingest_data)

        # Idempotent entry merge
        imported_entries = 0
        for item in raw_entries:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if not title and not content:
                continue
            self.upsert_entry(
                kind=str(item.get("kind") or "lesson"),
                scope=SCOPE_TECH,
                scope_id=tid,
                title=title,
                content=content,
                aliases=list(item.get("aliases") or []),
                tags=list(dict.fromkeys(list(item.get("tags") or []) + ["team_pack"])),
                avoid=str(item.get("avoid") or ""),
                situation=str(item.get("situation") or ""),
                provenance="team_pack",
                initial_state=STATE_CONFIRMED,
            )
            imported_entries += 1

        # Copy team skills under tech/<tid>/skills/
        skills_dir = self.tech_dir / tid / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)
        imported_skills = 0
        for sname, sbody in skill_payloads:
            (skills_dir / sname).write_text(sbody, encoding="utf-8")
            imported_skills += 1

        self.rebuild_index()
        return {
            "ok": True,
            "tech_id": tid,
            "label": label,
            "imported_entries": imported_entries,
            "imported_skills": imported_skills,
            "has_tech_ingest": ingest_data is not None,
        }


def load_project_team_baseline(layout_path: str) -> dict[str, Any]:
    """Read optional read-only `.klayout-agent/` team baseline rules inside a genuine project root.

    Strictly respects project_files generic/unorganized directory guardrails (never reads Downloads/Desktop).
    """
    out: dict[str, Any] = {"sources": [], "label": "", "rules": [], "summary": ""}
    lp = str(layout_path or "").strip()
    if not lp or lp in ("unsaved", "(未保存)"):
        return out
    try:
        from project_files import _is_generic_user_dir, find_project_root

        root = find_project_root(lp)
        if root is None or _is_generic_user_dir(root):
            return out
    except Exception:
        return out

    cfg_dir = root / ".klayout-agent"
    if not cfg_dir.is_dir():
        return out

    lines: list[str] = []
    # 1. Optional JSON team_pack.json
    jp = cfg_dir / "team_pack.json"
    if jp.is_file():
        try:
            data = json.loads(jp.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict):
                out["sources"].append(str(jp))
                lbl = sanitize_memory_text(str(data.get("label") or ""), 80)
                if lbl:
                    out["label"] = lbl
                for r in (data.get("rules") or [])[:15]:
                    if isinstance(r, dict):
                        t = sanitize_memory_text(str(r.get("title") or ""), 100)
                        c = sanitize_memory_text(str(r.get("content") or ""), 240)
                        if t or c:
                            out["rules"].append({"title": t, "content": c})
                            lines.append(("- [团队规范] %s：%s" % (t, c)) if t and c else ("- [团队规范] %s" % (t or c)))
        except Exception:
            pass

    # 2. Optional Markdown team_rules.md
    mp = cfg_dir / "team_rules.md"
    if mp.is_file():
        try:
            raw = sanitize_memory_text(mp.read_text(encoding="utf-8", errors="ignore"), 2500)
            if raw:
                out["sources"].append(str(mp))
                for ln in raw.splitlines():
                    s = ln.strip()
                    if not s or s.startswith("#"):
                        continue
                    lines.append(s[:220])
                    if len(lines) >= 18:
                        break
        except Exception:
            pass

    if lines:
        head = ("团队工程基线（%s）：" % out["label"]) if out["label"] else "团队工程基线（.klayout-agent）："
        out["summary"] = head + "\n" + "\n".join(lines[:18])
    return out


def scaffold_project_team_dir(
    project_dir: Path,
    *,
    label: str = "",
    tech_entries: Optional[list[dict[str, Any]]] = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Bootstrap a git-ready `.klayout-agent/` team baseline folder inside an engineering repo.

    Never writes API keys or personal logs; refuses generic folders like Downloads/Desktop.
    """
    root = Path(project_dir).expanduser().resolve()
    if not root.is_dir():
        return {"ok": False, "error": "目标工程目录不存在：%s" % root}
    try:
        from project_files import _is_generic_user_dir

        if _is_generic_user_dir(root):
            return {"ok": False, "error": "拒绝在系统通用目录（如 Downloads/Desktop/用户根目录）初始化 .klayout-agent/，请选择独立版图工程目录。"}
    except Exception:
        pass

    cfg_dir = root / ".klayout-agent"
    skills_dir = cfg_dir / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    team_label = sanitize_memory_text(label or root.name, 80) or "TeamBaseline"
    created: list[str] = []
    skipped: list[str] = []

    def _write_once(target: Path, content: str) -> None:
        if target.exists() and not overwrite:
            skipped.append(str(target.relative_to(root).as_posix()))
            return
        target.write_text(content, encoding="utf-8")
        created.append(str(target.relative_to(root).as_posix()))

    clean_rules: list[dict[str, str]] = []
    for ent in (tech_entries or [])[:25]:
        if not isinstance(ent, dict):
            continue
        t = sanitize_memory_text(str(ent.get("title") or ""), 100)
        c = sanitize_memory_text(str(ent.get("content") or ""), 240)
        if t or c:
            clean_rules.append({"title": t, "content": c})
    if not clean_rules:
        clean_rules = [
            {"title": "Cell-First 层次约定", "content": "重复焊盘与器件必须封装为独立子单元再实例化，命名统一大写加下划线。"},
            {"title": "流片洁净导出", "content": "交付前须运行 tapeout_audit 并使用 save_layout(allowlist_layers=...) 剔除 999/x 辅助标记层。"},
        ]

    pack_payload = {
        "schema": "klayout-agent-project-baseline-v1",
        "label": team_label,
        "updated_at": utc_now(),
        "rules": clean_rules,
    }
    _write_once(cfg_dir / "team_pack.json", json.dumps(pack_payload, ensure_ascii=False, indent=2) + "\n")

    rules_md = (
        "# %s — 团队版图工程规范 (.klayout-agent)\n\n"
        "> 提交到团队 Git 仓库后，全组同事在 KLayout 中打开本工程任意 GDS 时，Agent 会自动只读加载本目录规范。\n"
        "> 请勿在此目录写入 API 密钥或个人隐私信息。\n\n"
        "- 所有正式交付单元命名须遵循团队前缀约定（例如 `TOP_` / `PAD_` / `TEG_`）。\n"
        "- 不允许在未提供正式 `.drc` 文件时凭空假设代工厂线宽/间距数值。\n"
        "- 交付前建议在侧栏输入 `/audit` 执行 6 项流片前全面体检。\n"
    ) % team_label
    _write_once(cfg_dir / "team_rules.md", rules_md)

    skill_md = (
        "# %s 标准交付巡检流程\n\n"
        "适用场景：团队成员在本工程完成绘制或修改后准备交付前。\n\n"
        "1. 先调用 `tech_inspect` 确认已识别本工程的 `.lyp`/`.drc` 文件。\n"
        "2. 调用 `tapeout_audit` 检查保留标记层、未固化动态 PCell、空单元、制造网格与逐层密度。\n"
        "3. 如有工程 `.drc` 文件，调用 `drc_run` 复核并定位违例簇。\n"
        "4. 如需合图或比对旧版，调用 `layout_diff` 验证 ECO 修改范围。\n"
    ) % team_label
    _write_once(skills_dir / "team_signoff_workflow.md", skill_md)

    return {
        "ok": True,
        "dir": str(cfg_dir),
        "label": team_label,
        "created": created,
        "skipped": skipped,
    }

