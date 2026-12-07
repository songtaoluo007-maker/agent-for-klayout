"""KLayout host version parser. No pya, no GUI."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from host_compat import host_status, parse_klayout_version  # noqa: E402


@pytest.mark.parametrize(
    "raw, want",
    [
        ("0.30.13", (0, 30, 13)),
        ("0.28.17", (0, 28, 17)),
        ("0.29.6", (0, 29, 6)),
        ("KLayout 0.30.2", (0, 30, 2)),
        ("0.28", (0, 28, 0)),
        ("0.27.11", (0, 27, 11)),
        ("", None),
        (None, None),
        ("nightly", None),
    ],
)
def test_parse_klayout_version(raw, want):
    assert parse_klayout_version(raw) == want


def test_status_ok_on_028_and_030():
    assert host_status("0.28.0")[0] == "ok"
    assert host_status("0.30.13")[0] == "ok"
    assert host_status("0.29.6")[0] == "ok"
    assert "0.30.13" in host_status("0.29.6")[1]


def test_status_warns_below_028_but_does_not_block():
    level, note = host_status("0.27.11")
    assert level == "warn"
    assert "仍会开" in note


def test_status_unknown_does_not_block():
    level, note = host_status("nightly")
    assert level == "unknown"
    assert "仍会启动" in note
