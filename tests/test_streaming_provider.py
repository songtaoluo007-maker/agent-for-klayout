"""Tests for true SSE streaming provider (reasoning + text + incremental tool_calls + cancel)."""

from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "python"))

from agent_core.providers.openai_compat import (
    OpenAICompatProvider,
    build_request_body,
    chat_completions_url,
    normalize_effort,
    parse_usage,
)


class _FakeSSEResponse:
    def __init__(self, lines: list[str]) -> None:
        self._data = io.BytesIO(("\n".join(lines) + "\n").encode("utf-8"))
        self.closed = False

    def read1(self, n: int = 512) -> bytes:
        # Return small slices to verify cross-chunk line buffering
        return self._data.read(min(n, 37))

    def read(self, n: int = 512) -> bytes:
        return self.read1(n)

    def close(self) -> None:
        self.closed = True


def test_build_request_body_deepseek_thinking():
    body = build_request_body(
        [{"role": "user", "content": "hi"}],
        model="deepseek-flash",
        base_url="https://api.deepseek.com",
        effort="high",
        tools=[{"type": "function", "function": {"name": "layout_inspect", "parameters": {}}}],
        stream=True,
    )
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"
    assert body["tool_choice"] == "auto"
    assert chat_completions_url("https://api.deepseek.com") == "https://api.deepseek.com/chat/completions"
    assert chat_completions_url("https://x.test/v1") == "https://x.test/v1/chat/completions"
    assert normalize_effort("思考最强") == "max"


def test_parse_usage_with_prompt_cache():
    u = parse_usage(
        {
            "prompt_tokens": 1000,
            "completion_tokens": 200,
            "total_tokens": 1200,
            "prompt_cache_hit_tokens": 850,
        }
    )
    assert u.prompt_tokens == 1000
    assert u.completion_tokens == 200
    assert u.total_tokens == 1200
    assert u.cached_tokens == 850


def test_true_sse_streams_thought_text_and_incremental_tool_calls():
    sse_lines = [
        "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": "先检查"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": "图层与空地"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"content": "好的，"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"content": "我先摸底。"}}]}),
        "data: "
        + json.dumps(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "draw_parametric", "arguments": '{"primitive":'},
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        "data: "
        + json.dumps(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"arguments": '"pad_array","params":{"cols":4}}'},
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            }
        ),
        "data: "
        + json.dumps(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 90,
                    "total_tokens": 590,
                    "prompt_cache_hit_tokens": 400,
                },
            }
        ),
        "data: [DONE]",
    ]
    fake_resp = _FakeSSEResponse(sse_lines)
    chunks: list[tuple[str, object]] = []
    provider = OpenAICompatProvider(api_key="test-key", model="deepseek-flash")
    with mock.patch("urllib.request.urlopen", return_value=fake_resp):
        turn = provider.stream_turn(
            [{"role": "user", "content": "画焊盘"}],
            effort="high",
            on_chunk=lambda k, v: chunks.append((k, v)),
        )

    assert fake_resp.closed is True
    assert turn.reasoning == "先检查图层与空地"
    assert turn.content == "好的，我先摸底。"
    assert turn.finish_reason == "tool_calls"
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0]["id"] == "call_1"
    assert turn.tool_calls[0]["function"]["name"] == "draw_parametric"
    assert json.loads(turn.tool_calls[0]["function"]["arguments"]) == {
        "primitive": "pad_array",
        "params": {"cols": 4},
    }
    assert turn.usage.total_tokens == 590
    assert turn.usage.cached_tokens == 400
    assert [c[0] for c in chunks] == ["thought", "thought", "text", "text", "tool_call_start"]


def test_sse_cooperative_cancellation():
    sse_lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": "chunk1"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"content": "chunk2"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"content": "chunk3"}}]}),
        "data: [DONE]",
    ]
    fake_resp = _FakeSSEResponse(sse_lines)
    cancel_ev = threading.Event()
    received = []

    def _on_chunk(kind, val):
        received.append((kind, val))
        if kind == "text":
            cancel_ev.set()

    provider = OpenAICompatProvider(api_key="test-key", model="deepseek-flash")
    with mock.patch("urllib.request.urlopen", return_value=fake_resp):
        turn = provider.stream_turn(
            [{"role": "user", "content": "test"}],
            on_chunk=_on_chunk,
            cancel_event=cancel_ev,
        )

    assert turn.cancelled is True
    assert turn.finish_reason == "cancelled"
    assert len(received) == 1
    assert fake_resp.closed is True
