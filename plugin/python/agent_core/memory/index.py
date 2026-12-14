"""Zero-dependency local SQLite FTS5 + BM25 + RRF hybrid retriever with hard domain isolation.

Design principles:
- Uses only Python standard library `sqlite3` (WAL mode + FTS5); zero external DB or PyTorch deps.
- SQLite index is strictly a rebuildable materialized view derived from human-readable JSON files.
- Enforces HARD SQL `WHERE` isolation across `(global, tech_id, project_id)` so memories from Tech A
  can NEVER bleed into Tech B.
- Supports mixed CJK bigrams + intact ASCII/layer tokens (`74/0`, `guard_ring`, `ESD_CT_Pad`).
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Optional

from .schema import (
    SCOPE_GLOBAL,
    SCOPE_PROJECT,
    SCOPE_TECH,
    STATE_CONFIRMED,
    MemoryEntry,
)

_ASCII_TOK_RE = re.compile(r"[A-Za-z0-9]+(?:[/_\-\.][A-Za-z0-9]+)*")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

_SCOPE_WEIGHTS = {
    SCOPE_PROJECT: 1.25,
    SCOPE_TECH: 1.15,
    SCOPE_GLOBAL: 1.00,
}


def tokenize_mixed(text: str) -> list[str]:
    """Tokenize mixed Chinese + EDA/ASCII identifiers without external NLP packages."""
    raw = str(text or "").strip()
    if not raw:
        return []
    tokens: list[str] = []
    # 1. Preserve exact ASCII/EDA tokens (`74/0`, `guard_ring`, `0.01`, `pad_array`)
    for m in _ASCII_TOK_RE.finditer(raw):
        tok = m.group(0).lower()
        tokens.append(tok)
        # Also split composite identifiers so `guard_ring` matches `guard` and `ring`
        if any(sep in tok for sep in ("_", "-", "/", ".")):
            for part in re.split(r"[/_\-\.]+", tok):
                if len(part) >= 2 and part != tok:
                    tokens.append(part)
    # 2. CJK bigrams + unigrams for flexible Chinese phrase recall
    for m in _CJK_RUN_RE.finditer(raw):
        run = m.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
            if len(run) <= 6:
                tokens.append(run)
    # Deduplicate preserving order
    return list(dict.fromkeys(t for t in tokens if t))


def _fts_doc(text: str) -> str:
    return " ".join(tokenize_mixed(text))


def _fts_query(text: str, max_terms: int = 18) -> str:
    toks = tokenize_mixed(text)[:max_terms]
    if not toks:
        return ""
    escaped = ['"' + t.replace('"', "") + '"' for t in toks if t.replace('"', "")]
    return " OR ".join(escaped)


def _days_since(iso_ts: Optional[str]) -> float:
    if not iso_ts:
        return 0.0
    try:
        clean = iso_ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0
        return max(0.0, delta)
    except Exception:
        return 0.0


class MemoryIndex:
    """SQLite FTS5 derived index supporting fast hybrid retrieval and lossless rebuilds."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._fts_available = True
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except sqlite3.Error:
            pass
        return conn

    def _ensure_schema(self) -> None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS memory_entries (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        scope TEXT NOT NULL,
                        scope_id TEXT NOT NULL,
                        state TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        aliases_text TEXT NOT NULL,
                        tags_text TEXT NOT NULL,
                        searchable_tokens TEXT NOT NULL,
                        valid_until TEXT,
                        helpful_count INTEGER NOT NULL DEFAULT 0,
                        harmful_count INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_mem_scope ON memory_entries(scope, scope_id, state);"
                )
                try:
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                            id UNINDEXED,
                            body,
                            tokenize='unicode61'
                        );
                        """
                    )
                except sqlite3.OperationalError:
                    self._fts_available = False

    def upsert(self, entry: MemoryEntry) -> None:
        if not self.db_path.exists():
            self._ensure_schema()
        tok_body = _fts_doc(entry.searchable_text())
        aliases_txt = " | ".join(entry.aliases)
        tags_txt = " | ".join(entry.tags)
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO memory_entries (
                        id, kind, scope, scope_id, state, title, content,
                        aliases_text, tags_text, searchable_tokens, valid_until,
                        helpful_count, harmful_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        kind=excluded.kind,
                        scope=excluded.scope,
                        scope_id=excluded.scope_id,
                        state=excluded.state,
                        title=excluded.title,
                        content=excluded.content,
                        aliases_text=excluded.aliases_text,
                        tags_text=excluded.tags_text,
                        searchable_tokens=excluded.searchable_tokens,
                        valid_until=excluded.valid_until,
                        helpful_count=excluded.helpful_count,
                        harmful_count=excluded.harmful_count,
                        updated_at=excluded.updated_at;
                    """,
                    (
                        entry.id,
                        entry.kind,
                        entry.scope,
                        entry.scope_id,
                        entry.state,
                        entry.title,
                        entry.content,
                        aliases_txt,
                        tags_txt,
                        tok_body,
                        entry.valid_until,
                        entry.helpful_count,
                        entry.harmful_count,
                        entry.updated_at,
                    ),
                )
                if self._fts_available:
                    conn.execute("DELETE FROM memory_fts WHERE id = ?;", (entry.id,))
                    conn.execute("INSERT INTO memory_fts(id, body) VALUES (?, ?);", (entry.id, tok_body))

    def delete(self, entry_id: str) -> None:
        if not self.db_path.exists():
            return
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("DELETE FROM memory_entries WHERE id = ?;", (entry_id,))
                if self._fts_available:
                    conn.execute("DELETE FROM memory_fts WHERE id = ?;", (entry_id,))

    def rebuild(self, entries: list[MemoryEntry]) -> int:
        """Drop and rebuild the entire derived index from JSON source-of-truth entries."""
        self._ensure_schema()
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("DELETE FROM memory_entries;")
                if self._fts_available:
                    conn.execute("DELETE FROM memory_fts;")
                for entry in entries:
                    tok_body = _fts_doc(entry.searchable_text())
                    conn.execute(
                        """
                        INSERT INTO memory_entries (
                            id, kind, scope, scope_id, state, title, content,
                            aliases_text, tags_text, searchable_tokens, valid_until,
                            helpful_count, harmful_count, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            entry.id,
                            entry.kind,
                            entry.scope,
                            entry.scope_id,
                            entry.state,
                            entry.title,
                            entry.content,
                            " | ".join(entry.aliases),
                            " | ".join(entry.tags),
                            tok_body,
                            entry.valid_until,
                            entry.helpful_count,
                            entry.harmful_count,
                            entry.updated_at,
                        ),
                    )
                    if self._fts_available:
                        conn.execute("INSERT INTO memory_fts(id, body) VALUES (?, ?);", (entry.id, tok_body))
        return len(entries)

    def search_ids(
        self,
        query: str,
        *,
        tech_id: str = "",
        project_id: str = "",
        kinds: Optional[tuple[str, ...]] = None,
        states: tuple[str, ...] = (STATE_CONFIRMED,),
        extra_tags: Optional[list[str]] = None,
        limit: int = 8,
    ) -> list[tuple[str, float]]:
        """Hybrid BM25 + exact phrase/tag + RRF + utility + recency retrieval with hard scope isolation."""
        scope_clauses = ["scope = 'global'"]
        params: list[Any] = []
        if tech_id:
            scope_clauses.append("(scope = 'tech' AND scope_id = ?)")
            params.append(tech_id)
        if project_id:
            scope_clauses.append("(scope = 'project' AND scope_id = ?)")
            params.append(project_id)

        where_parts = [
            "(%s)" % " OR ".join(scope_clauses),
            "valid_until IS NULL",
        ]
        if states:
            where_parts.append("state IN (%s)" % ",".join("?" for _ in states))
            params.extend(states)
        if kinds:
            where_parts.append("kind IN (%s)" % ",".join("?" for _ in kinds))
            params.extend(kinds)

        where_sql = " AND ".join(where_parts)
        q_raw = str(query or "").strip().lower()
        q_tags = {str(t).strip().lower() for t in (extra_tags or []) if str(t).strip()}
        q_tokens = set(tokenize_mixed(query + " " + " ".join(q_tags)))

        bm25_ranks: dict[str, int] = {}
        fts_expr = _fts_query(query + " " + " ".join(q_tags))

        with closing(self._connect()) as conn:
            # 1. Fetch scope-isolated candidate rows (hard boundary enforced in SQL!)
            rows = conn.execute(
                "SELECT id, kind, scope, title, content, aliases_text, tags_text, "
                "searchable_tokens, helpful_count, harmful_count, updated_at "
                "FROM memory_entries WHERE %s;" % where_sql,
                params,
            ).fetchall()
            if not rows:
                return []

            allowed_ids = {str(r["id"]) for r in rows}

            # 2. Native SQLite FTS5 BM25 ranking
            if self._fts_available and fts_expr:
                try:
                    fts_rows = conn.execute(
                        "SELECT id, bm25(memory_fts) AS score FROM memory_fts "
                        "WHERE memory_fts MATCH ? ORDER BY score LIMIT 60;",
                        (fts_expr,),
                    ).fetchall()
                    rank_i = 0
                    for fr in fts_rows:
                        fid = str(fr["id"])
                        if fid in allowed_ids:
                            rank_i += 1
                            bm25_ranks[fid] = rank_i
                except sqlite3.OperationalError:
                    bm25_ranks = {}

        scored: list[tuple[str, float]] = []
        for r in rows:
            eid = str(r["id"])
            title_low = str(r["title"] or "").lower()
            aliases = [a.strip().lower() for a in str(r["aliases_text"] or "").split("|") if a.strip()]
            tags = {t.strip().lower() for t in str(r["tags_text"] or "").split("|") if t.strip()}
            doc_tokens = set(str(r["searchable_tokens"] or "").split())

            # RRF component from FTS5 BM25
            rrf_bm25 = (1.0 / (25.0 + bm25_ranks[eid])) if eid in bm25_ranks else 0.0

            # Exact phrase / alias hit bonus (huge win for personal jargon & layer numbers)
            exact_bonus = 0.0
            if q_raw and title_low and len(title_low) >= 2 and title_low in q_raw:
                exact_bonus += 0.08
            for al in aliases:
                if al and len(al) >= 2 and al in q_raw:
                    exact_bonus += 0.07
                    break
            tag_overlap = len(tags & q_tags) + len(tags & q_tokens)
            if tag_overlap > 0:
                exact_bonus += min(0.05, 0.02 * tag_overlap)
            if not bm25_ranks and q_tokens and doc_tokens:
                overlap = len(q_tokens & doc_tokens)
                if overlap > 0:
                    rrf_bm25 = 0.025 * (overlap / max(1, len(q_tokens)))

            base = rrf_bm25 + exact_bonus
            # Global/project preferences still surface weakly even on broad queries when relevant
            if base <= 0.0:
                continue

            helpful = max(0, int(r["helpful_count"] or 0))
            harmful = max(0, int(r["harmful_count"] or 0))
            utility = float(1 + helpful) / float(1 + helpful + 2 * harmful)

            days = _days_since(str(r["updated_at"] or ""))
            recency = math.exp(-0.008 * min(days, 180.0))  # gentle ~86-day half-life
            scope_w = _SCOPE_WEIGHTS.get(str(r["scope"]), 1.0)

            final_score = base * scope_w * utility * (0.75 + 0.25 * recency)
            scored.append((eid, round(final_score, 6)))

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[: max(1, int(limit))]
