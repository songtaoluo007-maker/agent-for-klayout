"""Tiny klink TCP helper for Agent-side processes (stub ACP / MCP).

Runs in system Python, never inside klayout_app.exe. Layout coordinates
are not expanded here: callers must pass only the RPC they already showed
the designer.
"""

from __future__ import annotations

from typing import Any, Optional


def call_klink(method: str, params: Optional[dict] = None, timeout: float = 20.0) -> Any:
    from klink import KLinkClient

    with KLinkClient() as client:
        return client.call(method, params or {}, timeout=timeout)


def summarize_layout_info(info: dict) -> str:
    """Human summary without polygon coordinates."""
    if not info or not info.get("has_view"):
        return "KLayout 里当前没有打开的版图视图。"
    layers = info.get("layers") or []
    tops = info.get("top_cells") or []
    return (
        "当前版图：单元 {cell}；文件 {file}；dbu {dbu}；"
        "顶层单元 {n_top} 个；图层 {n_layers} 个。"
    ).format(
        cell=info.get("cell") or "(无)",
        file=info.get("file") or "(未保存)",
        dbu=info.get("dbu"),
        n_top=len(tops),
        n_layers=len(layers),
    )
