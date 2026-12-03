"""Deterministic L2 playbook curator. Not an LLM."""

from __future__ import annotations

import hashlib
import re
from typing import Optional

PLAYBOOK_KINDS = ("cell_card", "failure", "recipe")
PLAYBOOK_SOURCES = ("execution", "user", "project_file")
PLAYBOOK_MAX = 8
TEXT_MAX = 200
STRIKE_PROMOTE = 3
FORGET_MARK = "不要记这个"

# Fake PDK / design-rule claims. Case-insensitive.
DRC_RE = re.compile(r"DRC|设计规则|层用途|不得重叠|客户规则|PDK", re.IGNORECASE)
CLAIM_RE = re.compile(
    r"层用途|法定间距|legal\s*spacing|layer[-_\s]?purpose",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    return " ".join((text or "").split())


def bullet_key(kind: str, text: str) -> str:
    raw = "%s|%s" % (kind, normalize_text(text))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def reject_reason(kind: str, text: str, source: str) -> str:
    kind = (kind or "").strip()
    source = (source or "").strip()
    blob = normalize_text(text)
    if not blob:
        return "empty"
    if kind not in PLAYBOOK_KINDS:
        return "kind"
    if source not in PLAYBOOK_SOURCES:
        return "source"
    if DRC_RE.search(blob):
        return "drc"
    if CLAIM_RE.search(blob) and source != "project_file":
        return "claim"
    return ""


def _next_bullet_id(bullets: list) -> str:
    used = set()
    max_n = 0
    for item in bullets or []:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or "")
        if not ident:
            continue
        used.add(ident)
        if ident.startswith("b") and ident[1:].isdigit():
            max_n = max(max_n, int(ident[1:]))
    n = max_n + 1
    while True:
        ident = "b%03d" % n
        if ident not in used:
            return ident
        n += 1


def record_bullet(store, kind: str, text: str, source: str = "execution") -> Optional[dict]:
    kind = (kind or "").strip()
    source = (source or "").strip()
    blob = normalize_text(text)
    if len(blob) > TEXT_MAX:
        blob = blob[:TEXT_MAX]
    if reject_reason(kind, blob, source):
        return None
    key = bullet_key(kind, blob)
    bullets = list(store.load_playbook())
    now = ""
    try:
        from memory_store import _now

        now = _now()
    except Exception:
        now = ""
    for item in bullets:
        if str(item.get("key") or "") == key:
            try:
                strikes = int(item.get("strikes") or 0)
            except (TypeError, ValueError):
                strikes = 0
            item["strikes"] = min(STRIKE_PROMOTE, strikes + 1)
            item["text"] = blob
            item["updated"] = now or item.get("updated")
            store.save_playbook(bullets)
            return item
    bullet = {
        "id": _next_bullet_id(bullets),
        "kind": kind,
        "text": blob,
        "strikes": 1,
        "source": source,
        "key": key,
        "updated": now,
    }
    bullets.append(bullet)
    store.save_playbook(bullets[-PLAYBOOK_MAX:])
    return bullet


def forget_key(store, key: str) -> bool:
    ident = (key or "").strip()
    if not ident:
        return False
    bullets = list(store.load_playbook())
    kept = [item for item in bullets if str(item.get("key") or "") != ident]
    if len(kept) == len(bullets):
        return False
    store.save_playbook(kept)
    return True


def forget_user_phrase(store, user_text: str) -> bool:
    blob = (user_text or "").strip()
    if FORGET_MARK not in blob:
        return False
    rest = blob.replace(FORGET_MARK, "").strip(" \t。，,")
    bullets = list(store.load_playbook())
    if rest:
        if forget_key(store, rest):
            return True
        for item in bullets:
            if rest in (
                str(item.get("id") or ""),
                str(item.get("key") or ""),
                str(item.get("text") or "").strip(),
            ):
                return forget_key(store, str(item.get("key") or ""))
        for kind in PLAYBOOK_KINDS:
            if forget_key(store, bullet_key(kind, rest)):
                return True
        return False
    if not bullets:
        return False
    last = bullets[-1]
    return forget_key(store, str(last.get("key") or ""))
