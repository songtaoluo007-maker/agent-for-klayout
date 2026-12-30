"""Structured ACP-aligned streaming events and data contracts for Agent Runtime v3."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# Tool risk tiers (OpenHands SecurityAnalyzer / Claude Code style).
RISK_READ = "read"              # Read-only layout / project inspection
RISK_VIEW = "view"              # Non-mutating viewport / highlight / ruler / layer display
RISK_MUTATE = "mutate"          # Reversible layout geometry / cell / instance writes
RISK_DESTRUCTIVE = "destructive"  # Shape/instance/cell deletions
RISK_PERSIST = "persist"        # Writing GDS/OASIS to disk
RISK_EXTERNAL = "external"      # Sending pixels/queries outside local machine (screenshot/web)


@dataclass
class PlanStep:
    id: str
    title: str
    status: str = "pending"  # pending | in_progress | done | failed | skipped
    detail: str = ""

    def to_dict(self) -> dict:
        out = {"id": self.id, "title": self.title, "status": self.status}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass
class TurnCheckpoint:
    writes_count: int = 0
    undo_steps: int = 0
    created_cells: list[str] = field(default_factory=list)
    touched_layers: list[str] = field(default_factory=list)
    target_bbox_um: Optional[list[float]] = None
    verify_status: str = "none"  # none | passed | warning | failed | incomplete
    verify_summary: str = ""
    verify_by_category: dict[str, dict[str, Any]] = field(default_factory=dict)
    saved: bool = False
    turn_id: str = ""
    layout_path: str = ""
    active_cell: str = ""
    undo_top_label: str = ""
    expected_has_redo: Optional[bool] = None
    pre_geom_hash: str = ""
    pre_geom_complete: bool = False
    post_geom_hash: str = ""
    post_geom_complete: bool = False
    post_geom_incomplete: bool = False
    turn_contiguous: bool = True
    write_steps: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "writes_count": int(self.writes_count),
            "undo_steps": int(self.undo_steps),
            "created_cells": list(self.created_cells),
            "touched_layers": list(self.touched_layers),
            "target_bbox_um": list(self.target_bbox_um) if self.target_bbox_um else None,
            "verify_status": self.verify_status,
            "verify_summary": self.verify_summary,
            "verify_by_category": dict(self.verify_by_category),
            "saved": bool(self.saved),
            "turn_id": self.turn_id,
            "layout_path": self.layout_path,
            "active_cell": self.active_cell,
            "undo_top_label": self.undo_top_label,
            "expected_has_redo": self.expected_has_redo,
            "pre_geom_hash": self.pre_geom_hash,
            "pre_geom_complete": bool(self.pre_geom_complete),
            "post_geom_hash": self.post_geom_hash,
            "post_geom_complete": bool(self.post_geom_complete),
            "post_geom_incomplete": bool(self.post_geom_incomplete),
            "turn_contiguous": bool(self.turn_contiguous),
            "write_steps": [dict(ws) for ws in self.write_steps],
        }


def make_text_delta(text: str) -> dict:
    return {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": text},
    }


def make_thought_delta(text: str) -> dict:
    return {
        "sessionUpdate": "agent_thought_chunk",
        "content": {"type": "text", "text": text},
    }


def make_thought_done(elapsed_ms: int, chars: int = 0) -> dict:
    return {
        "sessionUpdate": "thought_done",
        "elapsedMs": int(max(0, elapsed_ms)),
        "chars": int(max(0, chars)),
    }


def make_plan_update(steps: list[dict], summary: str = "") -> dict:
    return {
        "sessionUpdate": "plan_update",
        "summary": summary,
        "steps": steps,
    }


def make_tool_call(
    call_id: str,
    name: str,
    title: str,
    risk: str,
    *,
    group_id: str = "",
    args_preview: str = "",
    raw_input: Optional[dict] = None,
) -> dict:
    return {
        "sessionUpdate": "tool_call",
        "toolCallId": call_id,
        "name": name,
        "title": title,
        "kind": "edit" if risk in (RISK_MUTATE, RISK_DESTRUCTIVE, RISK_PERSIST) else "read",
        "risk": risk,
        "groupId": group_id,
        "argsPreview": args_preview,
        "status": "pending",
        "rawInput": raw_input or {},
    }


def make_tool_update(
    call_id: str,
    status: str,
    *,
    summary: str = "",
    detail: str = "",
    elapsed_ms: int = 0,
    group_id: str = "",
    title: str = "",
) -> dict:
    payload: dict[str, Any] = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": status,
        "elapsedMs": int(max(0, elapsed_ms)),
    }
    if group_id:
        payload["groupId"] = group_id
    if title:
        payload["title"] = title
    if summary:
        payload["summary"] = summary
        payload["content"] = [{"type": "content", "content": {"type": "text", "text": summary}}]
    if detail:
        payload["detail"] = detail
    return payload


def make_turn_checkpoint(cp: TurnCheckpoint) -> dict:
    return {
        "sessionUpdate": "turn_checkpoint",
        **cp.to_dict(),
    }


def make_usage_update(
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    tool_rounds: int,
    screenshots: int = 0,
    cached_tokens: int = 0,
) -> dict:
    return {
        "sessionUpdate": "usage_update",
        "usedTokens": int(total_tokens),
        "promptTokens": int(prompt_tokens),
        "completionTokens": int(completion_tokens),
        "cachedTokens": int(cached_tokens),
        "toolRounds": int(tool_rounds),
        "screenshots": int(screenshots),
    }


def make_status_notice(phase: str, text: str) -> dict:
    return {
        "sessionUpdate": "status_notice",
        "phase": phase,
        "text": text,
    }


def make_memory_used(items: list[dict[str, Any]]) -> dict:
    return {
        "sessionUpdate": "memory_used",
        "items": list(items or []),
    }


def make_memory_proposal(entry: dict[str, Any], *, auto_confirmed: bool = False) -> dict:
    return {
        "sessionUpdate": "memory_proposal",
        "entry": dict(entry or {}),
        "autoConfirmed": bool(auto_confirmed),
    }


def make_skill_proposal(proposal: dict[str, Any]) -> dict:
    return {
        "sessionUpdate": "skill_proposal",
        "proposal": dict(proposal or {}),
    }


def make_moved_project_notice(from_meta: dict[str, Any], to_project_id: str) -> dict:
    return {
        "sessionUpdate": "moved_project_notice",
        "fromProjectId": str(from_meta.get("project_id") or ""),
        "fromLayoutPath": str(from_meta.get("layout_path") or ""),
        "toProjectId": str(to_project_id or ""),
    }


def make_drc_clusters(
    total_violations: int,
    clusters: list[dict[str, Any]],
    *,
    total_clusters: Optional[int] = None,
    count_is_lower_bound: bool = False,
    unverified_subcategories: bool = False,
    clusters_is_lower_bound: bool = False,
) -> dict:
    compact = []
    for c in (clusters or [])[:8]:
        if not isinstance(c, dict):
            continue
        compact.append(
            {
                "cluster_id": str(c.get("cluster_id") or ""),
                "cell": str(c.get("cell") or ""),
                "count": int(c.get("count") or 1),
                "primary_kind": str(c.get("primary_kind") or "unknown"),
                "categories": list(c.get("categories") or [])[:3],
                "layers": list(c.get("layers") or [])[:3],
                "bbox_um": list(c["bbox_um"]) if isinstance(c.get("bbox_um"), list) and len(c["bbox_um"]) == 4 else None,
                "worst_actual_um": c.get("worst_actual_um"),
                "required_um": c.get("required_um"),
                "max_deficit_um": c.get("max_deficit_um"),
            }
        )
    tot_c = int(total_clusters) if total_clusters is not None else len(clusters or [])
    if tot_c < len(compact):
        tot_c = len(compact)
    return {
        "sessionUpdate": "drc_clusters",
        "totalViolations": int(total_violations or 0),
        "totalClusters": tot_c,
        "shownClusters": len(compact),
        "countIsLowerBound": bool(count_is_lower_bound),
        "unverifiedSubcategories": bool(unverified_subcategories),
        "clustersIsLowerBound": bool(clusters_is_lower_bound or count_is_lower_bound),
        "clusters": compact,
    }
