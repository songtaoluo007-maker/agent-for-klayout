"""True SSE streaming provider for DeepSeek and OpenAI-compatible Chat Completions.

Key design guarantees:
1. Real token-by-token streaming of BOTH `reasoning_content` and `content`, while
   simultaneously accumulating incremental `tool_calls` chunks by `index`.
2. DeepSeek Interleaved Thinking compliance: callers may preserve `reasoning_content`
   on assistant messages within the active turn; this provider only strips reasoning
   from completed prior turns (handled by ContextEngine) rather than wiping the
   in-flight turn's chain-of-thought.
3. Cooperative cancellation via `cancel_event` closes the HTTP stream cleanly without
   killing the agent subprocess.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from .base import BaseProvider, ProviderTurn, ProviderUsage, StreamCallback

DEFAULT_TIMEOUT = float(os.environ.get("DEEPSEEK_TIMEOUT", "120"))
_LOCAL_OR_LAN_RE = re.compile(
    r"^https?://(127\.0\.0\.1|localhost|\[::1\]|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)(?::\d+)?(?:/|$)",
    re.I,
)
_RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
_COMPAT_400_HINTS = (
    "thinking",
    "reasoning_effort",
    "stream_options",
    "user_id",
    "extra_forbidden",
    "unknown field",
    "unrecognized",
    "additional properties",
)


def _is_local_or_lan_url(url: str) -> bool:
    return bool(_LOCAL_OR_LAN_RE.match(str(url or "").strip()))

MAX_TOKENS_BY_EFFORT = {
    "none": 4096,
    "low": 4096,
    "high": 8192,
    "max": 12288,
}


def _log(msg: str) -> None:
    sys.stderr.write("[provider-openai] " + msg + "\n")
    sys.stderr.flush()


def normalize_effort(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in ("low", "minimal", "min", "低", "思考低"):
        return "low"
    if s in ("max", "ultra", "最强", "思考最强", "最大"):
        return "max"
    if s in ("high", "medium", "mid", "1", "true", "yes", "on", "enabled", "高", "思考高"):
        return "high"
    return "none"


def chat_completions_url(base_url: str) -> str:
    root = (base_url or "https://api.deepseek.com").rstrip("/")
    if root.endswith("/chat/completions"):
        return root
    if root.endswith("/v1"):
        return root + "/chat/completions"
    return root + "/chat/completions"


def parse_usage(raw: Any) -> ProviderUsage:
    if not isinstance(raw, dict):
        return ProviderUsage()

    def _int(key: str) -> int:
        try:
            return int(raw.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    prompt = _int("prompt_tokens")
    completion = _int("completion_tokens")
    total = _int("total_tokens")
    cached = _int("prompt_cache_hit_tokens")
    if cached <= 0:
        details = raw.get("prompt_tokens_details")
        if isinstance(details, dict):
            try:
                cached = int(details.get("cached_tokens") or 0)
            except (TypeError, ValueError):
                cached = 0
    if prompt <= 0:
        prompt = cached + _int("prompt_cache_miss_tokens")
    if total <= 0:
        total = prompt + completion
    return ProviderUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cached_tokens=cached,
    )


def _is_deepseek_endpoint(base_url: str, model: str) -> bool:
    u = (base_url or "").lower()
    m = (model or "").lower()
    return "deepseek" in u or "deepseek" in m


def build_request_body(
    messages: list[dict[str, Any]],
    *,
    model: str,
    base_url: str = "https://api.deepseek.com",
    tools: Optional[list[dict[str, Any]]] = None,
    effort: str = "none",
    supports_thinking: bool = True,
    stream: bool = True,
    max_tokens: Optional[int] = None,
    user_id: str = "",
    strict_openai_compat: bool = False,
) -> dict[str, Any]:
    eff = normalize_effort(effort)
    is_ds = _is_deepseek_endpoint(base_url, model)
    thinking_on = bool(supports_thinking and eff != "none")
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": bool(stream),
        "max_tokens": int(max_tokens or MAX_TOKENS_BY_EFFORT.get(eff, 4096)),
    }
    if stream and not strict_openai_compat:
        body["stream_options"] = {"include_usage": True}
    if not strict_openai_compat:
        if is_ds:
            body["thinking"] = {"type": "enabled" if thinking_on else "disabled"}
            if thinking_on:
                body["reasoning_effort"] = eff
        elif thinking_on:
            body["reasoning_effort"] = eff
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if user_id and is_ds and not strict_openai_compat:
        body["user_id"] = user_id
    return body


class OpenAICompatProvider(BaseProvider):
    """Streaming SSE client for DeepSeek and OpenAI-compatible Chat Completions."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash",
        supports_thinking: Optional[bool] = None,
        timeout: float = DEFAULT_TIMEOUT,
        user_id: str = "",
        name: str = "deepseek",
    ) -> None:
        self.name = name
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.model = (model or "deepseek-flash").strip()
        self.supports_thinking = (
            _is_deepseek_endpoint(self.base_url, self.model)
            if supports_thinking is None
            else bool(supports_thinking)
        )
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.user_id = user_id
        self._fake_tool_used = False

    def _run_fake(
        self,
        messages: list[dict[str, Any]],
        effort: str,
        on_chunk: Optional[StreamCallback],
    ) -> ProviderTurn:
        eff = normalize_effort(effort)
        thought = ""
        if self.supports_thinking and eff != "none":
            thought = "（离线模拟思考）先核对当前版图与需求，再决定工具调用。强度=%s。" % eff
            if on_chunk:
                on_chunk("thought", thought)
        fake_tool = (os.environ.get("AGENT_CHANNEL_FAKE_TOOLS") or "").strip()
        if fake_tool and not self._fake_tool_used:
            self._fake_tool_used = True
            tool_name = fake_tool.split(",")[0].strip()
            raw_args = os.environ.get("AGENT_CHANNEL_FAKE_TOOL_ARGS") or "{}"
            try:
                parsed = json.loads(raw_args)
                if not isinstance(parsed, dict):
                    parsed = {}
            except json.JSONDecodeError:
                parsed = {}
            tc = {
                "id": "call_fake_1",
                "type": "function",
                "function": {
                    "name": tool_name,
                    "arguments": json.dumps(parsed, ensure_ascii=False),
                },
            }
            if on_chunk:
                on_chunk("tool_call_start", {"index": 0, "id": tc["id"], "name": tool_name})
            return ProviderTurn(
                content="",
                reasoning=thought,
                tool_calls=[tc],
                finish_reason="tool_calls",
                usage=ProviderUsage(prompt_tokens=120, completion_tokens=30, total_tokens=150),
            )
        canned = os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE") or ""
        text = canned if canned not in ("1", "true", "yes", "TRUE", "") else "这是离线测试流式回复。"
        if on_chunk:
            # Emit in multiple small chunks so streaming path is genuinely exercised in tests
            step = max(1, len(text) // 4)
            for i in range(0, len(text), step):
                on_chunk("text", text[i : i + step])
        return ProviderTurn(
            content=text,
            reasoning=thought,
            tool_calls=[],
            finish_reason="stop",
            usage=ProviderUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
        )

    def stream_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Optional[list[dict[str, Any]]] = None,
        effort: str = "none",
        on_chunk: Optional[StreamCallback] = None,
        cancel_event: Optional[threading.Event] = None,
        max_tokens: Optional[int] = None,
    ) -> ProviderTurn:
        fake = os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE")
        if fake is not None and fake != "":
            return self._run_fake(messages, effort, on_chunk)

        if not self.api_key and not _is_local_or_lan_url(self.base_url):
            raise RuntimeError(
                "未配置 API 密钥。请在侧栏模型菜单点「+ 添加 OpenAI 兼容接口」保存到本机 config.json，"
                "或设置环境变量 DEEPSEEK_API_KEY。"
            )

        def _make_request(strict_compat: bool = False) -> urllib.request.Request:
            body = build_request_body(
                messages,
                model=self.model,
                base_url=self.base_url,
                tools=tools,
                effort=effort,
                supports_thinking=self.supports_thinking,
                stream=True,
                max_tokens=max_tokens,
                user_id=self.user_id,
                strict_openai_compat=strict_compat,
            )
            headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            }
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            return urllib.request.Request(
                chat_completions_url(self.base_url),
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )

        _log(
            "stream model=%s effort=%s tools=%d msgs=%d"
            % (self.model, normalize_effort(effort), len(tools or []), len(messages))
        )

        response = None
        strict_compat = False
        backoff_delays = (1.0, 2.5)
        attempt = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return ProviderTurn(content="", reasoning="", tool_calls=[], finish_reason="cancelled", cancelled=True)
            req = _make_request(strict_compat=strict_compat)
            try:
                response = urllib.request.urlopen(req, timeout=self.timeout)
                break
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:400]
                except Exception:
                    detail = str(exc)
                if exc.code in (401, 403):
                    raise RuntimeError("API 密钥无效或无权限（HTTP %s）。请点模型菜单编辑密钥或点顶部「诊断」检查。" % exc.code) from exc
                # Automatic compatibility fallback for strict OpenAI/vLLM/LiteLLM proxies rejecting optional fields
                if exc.code == 400 and not strict_compat and any(h in detail.lower() for h in _COMPAT_400_HINTS):
                    _log("HTTP 400 optional-field rejection; retrying in strict OpenAI-compat mode")
                    strict_compat = True
                    continue
                if exc.code in _RETRYABLE_HTTP_CODES and attempt < len(backoff_delays):
                    delay = backoff_delays[attempt]
                    attempt += 1
                    _log("HTTP %s transient error; retrying in %.1fs (attempt %d)" % (exc.code, delay, attempt))
                    if cancel_event is not None:
                        if cancel_event.wait(delay):
                            return ProviderTurn(content="", reasoning="", tool_calls=[], finish_reason="cancelled", cancelled=True)
                    else:
                        time.sleep(delay)
                    continue
                raise RuntimeError("模型接口 HTTP %s：%s" % (exc.code, detail)) from exc
            except urllib.error.URLError as exc:
                if attempt < len(backoff_delays):
                    delay = backoff_delays[attempt]
                    attempt += 1
                    _log("URLError %s; retrying in %.1fs" % (getattr(exc, "reason", exc), delay))
                    if cancel_event is not None:
                        if cancel_event.wait(delay):
                            return ProviderTurn(content="", reasoning="", tool_calls=[], finish_reason="cancelled", cancelled=True)
                    else:
                        time.sleep(delay)
                    continue
                raise RuntimeError("无法连接模型接口（%s）" % getattr(exc, "reason", exc)) from exc
            except TimeoutError as exc:
                raise RuntimeError("模型接口超时（%ss）" % int(self.timeout)) from exc

        reasoning_parts: list[str] = []
        content_parts: list[str] = []
        tool_calls_by_idx: dict[int, dict[str, Any]] = {}
        notified_tools: set[int] = set()
        finish_reason = "stop"
        usage = ProviderUsage()
        cancelled = False

        # Line-buffered SSE reader; read1 avoids blocking waiting to fill a large buffer.
        buf = b""
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                read_fn = getattr(response, "read1", None) or response.read
                chunk = read_fn(512)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.strip()
                    if not line or line.startswith(b":"):
                        continue
                    if line.startswith(b"data:"):
                        line = line[5:].strip()
                    if line == b"[DONE]":
                        buf = b""
                        break
                    try:
                        payload = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    if payload.get("usage"):
                        usage = parse_usage(payload.get("usage"))
                    choices = payload.get("choices") or []
                    if not choices or not isinstance(choices[0], dict):
                        continue
                    choice = choices[0]
                    if choice.get("finish_reason"):
                        finish_reason = str(choice.get("finish_reason"))
                    delta = choice.get("delta") or choice.get("message") or {}
                    if not isinstance(delta, dict):
                        continue

                    # 1. Stream reasoning / thinking deltas
                    r_chunk = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if isinstance(r_chunk, dict):
                        r_chunk = r_chunk.get("content") or r_chunk.get("text") or ""
                    if r_chunk:
                        r_str = str(r_chunk)
                        reasoning_parts.append(r_str)
                        if on_chunk:
                            on_chunk("thought", r_str)

                    # 2. Stream visible content deltas
                    c_chunk = delta.get("content") or ""
                    if c_chunk:
                        c_str = str(c_chunk)
                        content_parts.append(c_str)
                        if on_chunk:
                            on_chunk("text", c_str)

                    # 3. Accumulate streamed tool_calls fragments by index
                    tc_deltas = delta.get("tool_calls") or []
                    if isinstance(tc_deltas, list):
                        for pos, tc_delta in enumerate(tc_deltas):
                            if not isinstance(tc_delta, dict):
                                continue
                            idx = tc_delta.get("index")
                            if idx is None:
                                idx = pos
                            try:
                                idx = int(idx)
                            except (TypeError, ValueError):
                                idx = pos
                            entry = tool_calls_by_idx.get(idx)
                            if entry is None:
                                entry = {
                                    "id": "",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                }
                                tool_calls_by_idx[idx] = entry
                            if tc_delta.get("id"):
                                entry["id"] += str(tc_delta["id"])
                            fn = tc_delta.get("function")
                            if isinstance(fn, dict):
                                if fn.get("name"):
                                    entry["function"]["name"] += str(fn["name"])
                                if fn.get("arguments") is not None:
                                    args_piece = fn["arguments"]
                                    if isinstance(args_piece, str):
                                        entry["function"]["arguments"] += args_piece
                                    else:
                                        entry["function"]["arguments"] += json.dumps(
                                            args_piece, ensure_ascii=False
                                        )
                            if (
                                idx not in notified_tools
                                and entry["function"]["name"]
                                and on_chunk is not None
                            ):
                                notified_tools.add(idx)
                                on_chunk(
                                    "tool_call_start",
                                    {
                                        "index": idx,
                                        "id": entry["id"] or ("call_%d" % (idx + 1)),
                                        "name": entry["function"]["name"],
                                    },
                                )
                if cancelled:
                    break
        finally:
            try:
                response.close()
            except Exception:
                pass

        tool_calls: list[dict[str, Any]] = []
        for idx in sorted(tool_calls_by_idx.keys()):
            item = tool_calls_by_idx[idx]
            if not item["function"]["name"]:
                continue
            if not item["id"]:
                item["id"] = "call_%d" % (idx + 1)
            if not item["function"]["arguments"]:
                item["function"]["arguments"] = "{}"
            tool_calls.append(item)

        if tool_calls and finish_reason == "stop":
            finish_reason = "tool_calls"

        return ProviderTurn(
            content="".join(content_parts),
            reasoning="".join(reasoning_parts),
            tool_calls=tool_calls,
            finish_reason="cancelled" if cancelled else finish_reason,
            usage=usage,
            cancelled=cancelled,
        )
