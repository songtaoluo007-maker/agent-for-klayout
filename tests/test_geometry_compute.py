"""Tests for AST-sandboxed pure-math geometry calculator (`geometry_compute`)."""

from __future__ import annotations

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.tools.compute import run_safe_geometry_math


def test_compute_spiral_and_grid_snapping():
    code = """
pts = []
for i in range(16):
    ang = i * pi / 4
    r = 10.0 + i * 2.5
    pts.append([snap(r * cos(ang)), snap(r * sin(ang))])
result = {"points_um": pts, "count": len(pts)}
"""
    out = run_safe_geometry_math(code, dbu=0.005)
    assert out["count"] == 16
    assert len(out["points_um"]) == 16
    # Verify coordinates snapped cleanly to 0.005 um
    for x, y in out["points_um"]:
        assert abs(round(x / 0.005) * 0.005 - x) < 1e-6
        assert abs(round(y / 0.005) * 0.005 - y) < 1e-6


def test_compute_blocks_imports_dunders_and_exec():
    with pytest.raises(ValueError):
        run_safe_geometry_math("import os\nresult = {'x': 1}")
    with pytest.raises(ValueError):
        run_safe_geometry_math("x = ().__class__.__base__")
    with pytest.raises(ValueError):
        run_safe_geometry_math("open('secret.txt')")
    with pytest.raises(ValueError):
        run_safe_geometry_math("for i in range(100000):\n    x = i")
