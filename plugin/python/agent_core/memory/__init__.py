"""Glass-Box Three-Domain Self-Evolving Memory Subsystem (v4).

Architecture:
- `schema.py`: Typed MemoryEntry (Lexicon / Preference / Lesson / Skill), EpisodeRecord, SkillProposal
- `tech_fingerprint.py`: Automatic Tech/PDK fingerprinting (dbu + layer Jaccard) & GDS content fingerprint
- `index.py`: Zero-dependency SQLite FTS5 + CJK/ASCII hybrid BM25 + RRF + hard-scope isolation index
- `store.py`: Three-domain JSON/MD source-of-truth store (Global / Tech / Project), 4-state lifecycle,
  export/import (key-free), paste cache cleanup, and confidentiality purge
- `diff_observer.py`: Post-turn KLayout canvas manual-edit diff observer (metadata-only, zero vertices)
- `reflector.py`: Asynchronous Sleep-Time/Post-Turn Reflector & Skill Auto-Distiller
"""

from __future__ import annotations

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
    SkillProposal,
)
from .store import MemoryStore

__all__ = [
    "SCOPE_GLOBAL",
    "SCOPE_TECH",
    "SCOPE_PROJECT",
    "KIND_LEXICON",
    "KIND_PREF",
    "KIND_LESSON",
    "KIND_SKILL",
    "STATE_OBSERVED",
    "STATE_CANDIDATE",
    "STATE_CONFIRMED",
    "STATE_SUPERSEDED",
    "STATE_DECAYED",
    "STATE_DISCARDED",
    "MemoryEntry",
    "EpisodeRecord",
    "SkillProposal",
    "MemoryStore",
]
