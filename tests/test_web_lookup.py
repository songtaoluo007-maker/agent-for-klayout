"""Unit tests for web_lookup and selection summaries (no live Bing required)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from klink_bridge import selection_union_bbox_dbu, summarize_selection  # noqa: E402
from web_lookup import decode_bing_url, format_hits, parse_bing_html  # noqa: E402


SAMPLE = """
<h2><a target="_blank" href="https://www.bing.com/ck/a?!&amp;u=a1aHR0cHM6Ly93d3cua2xheW91dC5kZS8&amp;ntb=1">KLayout Layout Viewer</a></h2>
<h2><a target="_blank" href="https://www.klayout.de/doc.html">KLayout documentation</a></h2>
"""


def test_parse_bing():
    url = decode_bing_url("https://www.bing.com/ck/a?!&u=a1aHR0cHM6Ly93d3cua2xheW91dC5kZS8&ntb=1")
    assert url == "https://www.klayout.de/", url
    hits = parse_bing_html(SAMPLE, limit=5)
    assert hits[0]["url"] == "https://www.klayout.de/"
    assert "KLayout" in hits[0]["title"]
    assert hits[1]["url"] == "https://www.klayout.de/doc.html"
    text = format_hits("KLayout", hits)
    assert "www.klayout.de" in text


def test_selection_summary_drops_points():
    spoken = summarize_selection(
        {
            "count": 2,
            "truncated": False,
            "objects": [
                {
                    "kind": "shape",
                    "cell": "00_new",
                    "layer_index": 0,
                    "bbox_dbu": [0, 0, 10, 10],
                    "shape": {
                        "type": "polygon",
                        "bbox_dbu": [0, 0, 10, 10],
                        "points_dbu": [[0, 0], [10, 0], [10, 10]],
                    },
                },
                {"kind": "instance", "cell": "00_new", "target_cell": "A", "bbox_dbu": [1, 1, 2, 2]},
            ],
        }
    )
    assert "2" in spoken and "00_new" in spoken
    assert "points_dbu" not in spoken
    assert "[0, 0]" not in spoken
    box = selection_union_bbox_dbu(
        {"objects": [{"bbox_dbu": [0, 0, 10, 10]}, {"shape": {"bbox_dbu": [5, -1, 12, 8]}}]}
    )
    assert box == [0, -1, 12, 10], box


if __name__ == "__main__":
    test_parse_bing()
    test_selection_summary_drops_points()
    print("ok")
