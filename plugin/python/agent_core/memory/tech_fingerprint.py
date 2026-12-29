"""Automatic Tech/PDK fingerprinting and GDS content-fingerprint resolution.

Prevents cross-PDK contamination (e.g., 70-layer 0.01um display panel vs 0.001um silicon photonics)
and lets project memory survive GDS file moves or renames via lightweight structural fingerprints.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Optional


def extract_layer_set(live_info: Optional[dict[str, Any]]) -> list[str]:
    """Return sorted canonical 'L/D' strings from layout.info payload."""
    if not isinstance(live_info, dict):
        return []
    seen: set[str] = set()
    for ly in live_info.get("layers") or []:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            seen.add("%s/%s" % (int(ly["layer"]), int(ly.get("datatype", 0))))
        elif isinstance(ly, str) and "/" in ly:
            seen.add(ly.strip())
    return sorted(seen, key=lambda s: tuple(int(p) if p.isdigit() else 0 for p in s.split("/", 1)))


def extract_dbu(live_info: Optional[dict[str, Any]]) -> float:
    if not isinstance(live_info, dict):
        return 0.001
    try:
        val = float(live_info.get("dbu") or 0.001)
        return round(val, 6) if val > 0 else 0.001
    except (TypeError, ValueError):
        return 0.001


def jaccard_similarity(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return float(len(sa & sb)) / float(len(sa | sb))


def _slugify(name: str) -> str:
    raw = (name or "").strip()
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]+", "_", raw.lower()).strip("_")
    # Preserve clean ASCII slugs (e.g. 'sky130'), while guaranteeing non-ASCII / Chinese tech names
    # (e.g. '工艺甲' vs '工艺乙') get distinct stable cryptographic hashes instead of colliding on 'custom'!
    has_non_ascii = any(ord(ch) > 127 for ch in raw)
    if has_non_ascii or not cleaned:
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
        prefix = (cleaned[:24] + "_") if cleaned else ""
        return (prefix + h)[:40]
    return cleaned[:40]


def _read_explicit_tech_name(layout_path: str) -> str:
    if not layout_path or layout_path == "unsaved":
        return ""
    try:
        from project_files import find_project_root

        root = find_project_root(layout_path)
        if root is None:
            return ""
        for fname in ("klayout_tech.json", "tech_profile.json"):
            p = root / fname
            if p.is_file() and p.stat().st_size <= 100_000:
                data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    for key in ("tech_id", "tech_name", "technology", "pdk", "name"):
                        val = str(data.get(key) or "").strip()
                        if val:
                            return val
    except Exception:
        return ""
    return ""


def compute_layout_fingerprint(live_info: Optional[dict[str, Any]]) -> str:
    """Lightweight structural fingerprint (dbu + top cells + layers) resilient to GDS file renames."""
    if not isinstance(live_info, dict) or not live_info.get("has_view"):
        return ""
    dbu = extract_dbu(live_info)
    layers = extract_layer_set(live_info)
    tops = sorted(str(t) for t in (live_info.get("top_cells") or []) if str(t).strip())
    if not layers and (not tops or tops == ["TOP"]):
        return ""
    payload = json.dumps({"dbu": dbu, "tops": tops[:16], "layers": layers[:120]}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def resolve_tech_identity(
    live_info: Optional[dict[str, Any]],
    *,
    layout_path: str = "",
    existing_techs: Optional[list[dict[str, Any]]] = None,
    jaccard_threshold: float = 0.75,
) -> dict[str, Any]:
    """Identify or derive an isolated tech_id for the current KLayout design.

    Priority:
    1) Explicit technology name in project `klayout_tech.json` / `tech_profile.json`
    2) Match an existing registered tech profile with identical `dbu` and layer Jaccard >= 0.75
    3) Deterministic hash of `(dbu, sorted_layers)` (empty layouts without layers return tech_id="")
    """
    dbu = extract_dbu(live_info)
    layers = extract_layer_set(live_info)

    explicit = _read_explicit_tech_name(layout_path)
    if not explicit and isinstance(live_info, dict):
        raw_tech = str(live_info.get("technology") or live_info.get("tech_name") or "").strip()
        if raw_tech and raw_tech.lower() not in ("default", "none", "unknown"):
            explicit = raw_tech
    if explicit:
        return {
            "tech_id": "tech_" + _slugify(explicit),
            "label": explicit,
            "dbu": dbu,
            "layers": layers,
            "explicit": True,
        }

    if not layers:
        return {
            "tech_id": "",
            "label": "未定工艺（空白版图）",
            "dbu": dbu,
            "layers": [],
            "explicit": False,
        }

    # Check existing registered tech profiles for same dbu + high layer overlap
    best_match: Optional[tuple[float, dict[str, Any]]] = None
    for prof in existing_techs or []:
        if not isinstance(prof, dict) or not prof.get("tech_id"):
            continue
        p_dbu = float(prof.get("dbu") or 0.0)
        if abs(p_dbu - dbu) > 1e-6:
            continue
        p_layers = [str(x) for x in (prof.get("layers") or [])]
        if len(layers) >= 2 and len(p_layers) >= 2:
            sim = jaccard_similarity(layers, p_layers)
            if sim >= jaccard_threshold and (best_match is None or sim > best_match[0]):
                best_match = (sim, prof)
        elif layers == p_layers:
            best_match = (1.0, prof)

    if best_match is not None:
        prof = best_match[1]
        merged_layers = sorted(
            set(layers) | set(str(x) for x in (prof.get("layers") or [])),
            key=lambda s: tuple(int(p) if p.isdigit() else 0 for p in s.split("/", 1)),
        )
        return {
            "tech_id": str(prof["tech_id"]),
            "label": str(prof.get("label") or prof["tech_id"]),
            "dbu": dbu,
            "layers": merged_layers,
            "explicit": bool(prof.get("explicit", False)),
        }

    sig = json.dumps({"dbu": dbu, "layers": layers}, sort_keys=True)
    tid = "tech_" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:10]
    label = "自动工艺 %d层 (dbu=%gµm)" % (len(layers), dbu)
    return {
        "tech_id": tid,
        "label": label,
        "dbu": dbu,
        "layers": layers,
        "explicit": False,
    }
