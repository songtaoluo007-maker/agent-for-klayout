"""Local Ollama streaming provider (supports text, vision, and tool_calls)."""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from typing import Any, Optional

from .base import BaseProvider, ProviderTurn, ProviderUsage, StreamCallback

DEFAULT_OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5vl:3b")
DEFAULT_OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "180"))


def _convert_messages_for_ollama(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert OpenAI-style multimodal messages (image_url) to Ollama's `images` list."""
    out: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        item = dict(msg)
        item.pop("reasoning_content", None)
        content = item.get("content")
        if isinstance(content, list):
            texts = []
            images = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    texts.append(str(part.get("text") or ""))
                elif part.get("type") == "image_url":
                    url = str((part.get("image_url") or {}).get("url") or "")
                    if url:
                        raw = url.split(",", 1)[-1] if "," in url else url
                        images.append(raw)
            item["content"] = "\n".join(texts)
            if images:
                item["images"] = images
        elif content is None:
            item["content"] = ""
        # Normalize tool_calls arguments from JSON string to dict for Ollama
        if isinstance(item.get("tool_calls"), list):
            fixed_tcs = []
            for tc in item["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                fn = dict(tc.get("function") or {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                fn["arguments"] = args if isinstance(args, dict) else {}
                fixed_tcs.append({"type": "function", "function": fn})
            item["tool_calls"] = fixed_tcs
        out.append(item)
    return out


class OllamaProvider(BaseProvider):
    """Streaming provider for local Ollama chat API (auto GPU, auto model fallback, tool fallback)."""

    def __init__(
        self,
        *,
        host: str = DEFAULT_OLLAMA_HOST,
        model: str = DEFAULT_OLLAMA_MODEL,
        timeout: float = DEFAULT_OLLAMA_TIMEOUT,
        num_gpu: Optional[int] = None,
        num_ctx: int = 8192,
    ) -> None:
        self.name = "ollama"
        self.host = (host or DEFAULT_OLLAMA_HOST).rstrip("/")
        self.model = (model or DEFAULT_OLLAMA_MODEL).strip()
        self.timeout = float(timeout or DEFAULT_OLLAMA_TIMEOUT)
        # Only pass explicit num_gpu when caller or OLLAMA_NUM_GPU env explicitly requests it;
        # otherwise let Ollama use native CUDA / ROCm / Metal GPU acceleration automatically!
        if num_gpu is None:
            raw_gpu = (os.environ.get("OLLAMA_NUM_GPU") or "").strip()
            if raw_gpu:
                try:
                    num_gpu = int(raw_gpu)
                except ValueError:
                    num_gpu = None
        self.num_gpu: Optional[int] = int(num_gpu) if num_gpu is not None else None
        self.num_ctx = int(num_ctx)
        self.supports_thinking = False

    def _list_installed_models(self) -> list[str]:
        try:
            req = urllib.request.Request(self.host + "/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = data.get("models") if isinstance(data, dict) else []
            return [str(m.get("name") or "").strip() for m in (models or []) if isinstance(m, dict) and m.get("name")]
        except Exception:
            return []

    def _pick_fallback_model(self, installed: list[str]) -> str:
        if not installed:
            return ""
        # Prefer qwen / vl models first, then any installed chat model
        for kw in ("qwen2.5vl", "qwen3", "qwen2.5", "qwen", "vl", "llama", "deepseek"):
            for name in installed:
                if kw in name.lower():
                    return name
        return installed[0]

    def _build_body(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        tools: Optional[list[dict[str, Any]]] = None,
        max_tokens: Optional[int] = None,
    ) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "temperature": 0.2,
            "num_ctx": self.num_ctx,
            "num_predict": int(max_tokens or 4096),
        }
        if self.num_gpu is not None:
            opts["num_gpu"] = self.num_gpu
        body: dict[str, Any] = {
            "model": model,
            "stream": True,
            "keep_alive": "10m",
            "options": opts,
            "messages": _convert_messages_for_ollama(messages),
        }
        if tools:
            body["tools"] = tools
        return body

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
        fake = os.environ.get("AGENT_CHANNEL_QWEN_FAKE")
        if fake is not None and fake != "":
            if on_chunk:
                on_chunk("text", fake)
            return ProviderTurn(content=fake, finish_reason="stop")

        active_model = self.model
        use_tools = tools
        tried_fallback_model = False
        tried_without_tools = False
        response = None

        while True:
            body = self._build_body(messages, model=active_model, tools=use_tools, max_tokens=max_tokens)
            req = urllib.request.Request(
                self.host + "/api/chat",
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                response = urllib.request.urlopen(req, timeout=self.timeout)
                break
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    detail = str(exc)
                low = detail.lower()
                # Fallback 1: Model not pulled -> auto-pick installed local Ollama model if available
                if exc.code == 404 and ("not found" in low or "pull" in low) and not tried_fallback_model:
                    tried_fallback_model = True
                    installed = self._list_installed_models()
                    cand = self._pick_fallback_model(installed)
                    if cand and cand != active_model:
                        active_model = cand
                        self.model = cand
                        continue
                    hint = (
                        "当前已安装模型：%s。" % "、".join(installed[:6])
                        if installed
                        else "当前本机尚未拉取任何 Ollama 模型，请先执行：ollama pull %s" % self.model
                    )
                    raise RuntimeError("Ollama 未找到模型 `%s`。%s" % (self.model, hint)) from exc
                # Fallback 2: Selected Ollama model does not support tool calling -> retry without tools
                if exc.code == 400 and use_tools and ("does not support tools" in low or "tools" in low) and not tried_without_tools:
                    tried_without_tools = True
                    use_tools = None
                    continue
                raise RuntimeError("Ollama HTTP %s：%s" % (exc.code, detail)) from exc
            except urllib.error.URLError as exc:
                raise RuntimeError("连不上本机 Ollama %s（%s）。请确认已运行 `ollama serve`。" % (self.host, getattr(exc, "reason", exc))) from exc
            except TimeoutError as exc:
                raise RuntimeError("本机 Ollama 超时（%ss）" % int(self.timeout)) from exc

        content_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        usage = ProviderUsage()
        cancelled = False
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
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        continue
                    msg = payload.get("message") or {}
                    piece = msg.get("content") or ""
                    if piece:
                        content_parts.append(str(piece))
                        if on_chunk:
                            on_chunk("text", str(piece))
                    raw_tcs = msg.get("tool_calls") or []
                    for tc in raw_tcs:
                        if not isinstance(tc, dict):
                            continue
                        fn = tc.get("function") or {}
                        name = str(fn.get("name") or "")
                        if not name:
                            continue
                        args = fn.get("arguments")
                        if not isinstance(args, str):
                            args = json.dumps(args or {}, ensure_ascii=False)
                        ident = "call_ollama_%d" % (len(tool_calls) + 1)
                        tool_calls.append(
                            {
                                "id": ident,
                                "type": "function",
                                "function": {"name": name, "arguments": args},
                            }
                        )
                        if on_chunk:
                            on_chunk("tool_call_start", {"index": len(tool_calls) - 1, "id": ident, "name": name})
                    if payload.get("done"):
                        pt = int(payload.get("prompt_eval_count") or 0)
                        ct = int(payload.get("eval_count") or 0)
                        usage = ProviderUsage(prompt_tokens=pt, completion_tokens=ct, total_tokens=pt + ct)
                        break
        finally:
            try:
                response.close()
            except Exception:
                pass

        return ProviderTurn(
            content="".join(content_parts),
            tool_calls=tool_calls,
            finish_reason="cancelled" if cancelled else ("tool_calls" if tool_calls else "stop"),
            usage=usage,
            cancelled=cancelled,
        )
