"""Local Qwen ACP Agent (Ollama qwen2.5vl:3b on CPU).

Same ACP socket as stub_acp.py. Chat turns call Ollama; klink tools still
go through session/request_permission then klink_bridge. The dock never
loads the model.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

from klink_bridge import (
    build_replicate_prompt,
    file_to_data_url,
    parse_replicate_shapes,
    with_ollama_image,
)
from memory_store import MEMORY_POLICY, MemoryStore, digest_from_info, layout_from_params, recall_name_reply
from stub_acp import LIMIT_REPLY, StubAgent, _error, _result

PROTOCOL_VERSION = 1
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5vl:3b")
OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "180"))

SYSTEM = (
    "你是嵌在 KLayout 侧栏里的版图助手。用简体中文回答。"
    "短段落，必要时用 Markdown 分点（- 列表、**加粗**）。"
    "可执行的有：画矩形、画多边形、读取当前工程文本、查询当前版图、查看当前选中、看全图、"
    "缩放到选中、高亮当前视口、撤销、上网搜索、视口截图。"
    "认当前项目时：主依据是工程目录里的文本（说明、README、脚本）和 layout.info 的单元/图层。"
    "视口截图只作辅助判断，不要只根据视口那一小块下结论，也不要假装看见整张 GDS。"
    "没有读到工程文本之前，不要编项目名称或功能。不要点 KLayout 工具栏按钮。"
    "画图用侧栏工具：用户说「画一个 10 微米方块到 2/0」就走插入矩形。"
    "用户说「当前画布里是什么」就走视口截图。完全本地访问直接截，审批访问仍要点允许。不要假装已经看见像素。"
    "完全本地访问选定后直接写入；审批访问允许后才写入。默认可撤销、不存盘。"
    "用户说「按图复刻 / 照着画 / 在画布上复刻」时：根据图和当前视口 µm 范围估矩形/多边形并写入；"
    "标明按图估算，不是规格书；不要停在三选一，不要只描述像素。"
    "禁止：发明客户 PDK 或设计规则、用 exec.python、跑 cmd/powershell/任意终端、合并图层。"
    "用户要查网上资料时，完全本地访问直接搜；审批访问等侧栏允许后再根据搜索标题回答，不要假装已经打开了页面正文。"
    + MEMORY_POLICY
)


def _log(msg: str) -> None:
    sys.stderr.write("[qwen-acp] " + msg + "\n")
    sys.stderr.flush()


def iter_chat_qwen(messages: list, num_predict: int = 400):
    fake = os.environ.get("AGENT_CHANNEL_QWEN_FAKE")
    if fake is not None and fake != "":
        remembered = recall_name_reply(messages)
        yield remembered if remembered else fake
        return
    body = {
        "model": OLLAMA_MODEL,
        "stream": True,
        "keep_alive": "10m",
        "options": {
            "temperature": 0.3,
            "num_gpu": 0,
            "num_predict": int(num_predict or 400),
            "num_ctx": 8192,
        },
        "messages": messages,
    }
    request = urllib.request.Request(
        OLLAMA_HOST + "/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urllib.request.urlopen(request, timeout=OLLAMA_TIMEOUT)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            detail = str(exc)
        raise RuntimeError("Ollama HTTP %s：%s" % (exc.code, detail)) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError("连不上 Ollama %s（%s）" % (OLLAMA_HOST, reason)) from exc
    except TimeoutError as exc:
        raise RuntimeError("本机千问超时（%ss）" % int(OLLAMA_TIMEOUT)) from exc
    buf = b""
    try:
        while True:
            chunk = response.read(256)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                piece = ((payload.get("message") or {}).get("content") or "")
                if piece:
                    yield piece
                if payload.get("done"):
                    return
    finally:
        try:
            response.close()
        except Exception:
            pass


def chat_qwen(messages: list) -> str:
    text = "".join(iter_chat_qwen(messages)).strip()
    if not text:
        raise RuntimeError("千问返回空内容")
    return text


class QwenAgent(StubAgent):
    def __init__(self) -> None:
        super().__init__()
        self._store = MemoryStore(os.environ.get("AGENT_CHANNEL_LAYOUT") or "")
        self._last_user = ""

    def _bind_layout(self, params: dict) -> None:
        path = layout_from_params(params)
        if path:
            self._store = self._store.rebind(path)

    def _remember(self, user: str, assistant: str, tool: str = "") -> None:
        if user:
            self._store.append("user", user)
        if tool:
            self._store.append("tool", tool, {"kind": "replicate"})
        if assistant:
            self._store.append("assistant", assistant)

    def _extract_replicate_shapes(self, user_text: str, viewport: dict, info: dict, data_url: str, source: str):
        extra = build_replicate_prompt(user_text, viewport, info, source)
        messages = with_ollama_image(
            self._store.assemble_messages(SYSTEM, user_text or "按图复刻", extra),
            data_url or "",
        )
        reply = self._stream_reply(messages, speak=False, num_predict=1600)
        plans = parse_replicate_shapes(reply, viewport=viewport, shot=viewport)
        note = ""
        if plans:
            n_box = sum(1 for p in plans if p.get("kind") == "draw_box")
            n_poly = len(plans) - n_box
            note = "按图估算了 %s 个矩形、%s 个多边形，写入当前视口（不是规格书）。" % (n_box, n_poly)
        else:
            note = (reply or "").strip() or "模型没有给出可写入的图形 JSON。"
        return plans, note

    def _stream_reply(self, messages: list, speak: bool = True, num_predict: int = 400) -> str:
        parts = []
        for piece in iter_chat_qwen(messages, num_predict=num_predict):
            if piece:
                parts.append(piece)
                if speak:
                    self._say(piece)
        reply = "".join(parts).strip()
        if not reply:
            raise RuntimeError("千问返回空内容")
        return reply

    def _speak_tool_result(self, kind: str, spoken: str, result: Any, user_text: str) -> None:
        if kind == "info" and isinstance(result, dict):
            self._store.set_digest(digest_from_info(result))
            raw_file = result.get("file") or ""
            if raw_file:
                self._store = self._store.rebind(raw_file)
        question = (user_text or self._last_user or "").strip() or "请根据工具结果说明当前版图。"
        if kind in (
            "web",
            "draw_box",
            "draw_polygon",
            "undo",
            "zoom",
            "zoom_sel",
            "highlight",
            "save_gds",
            "replicate",
        ):
            self._say(spoken)
            self._store.append("user", question)
            self._store.append("tool", spoken, {"kind": kind})
            self._store.append("assistant", spoken)
            return
        if kind == "project":
            extra = (
                "[工程文本已读取，无 GDS 坐标、无多边形。视口截图不是主依据。]\n"
                + spoken
                + "\n\n请根据工程文本回答上面的问题。用简体中文，短段落，必要时分点。"
                "主依据是说明/README/脚本和单元图层摘要。截图视觉只作辅助，不要只根据视口那一小块下结论。"
                "不要发明客户 PDK 或设计规则，不要报多边形坐标，不要建议跑终端或 exec.python。"
                "不要把工具结果原样复述成一行。"
            )
            messages = self._store.assemble_messages(SYSTEM, question, extra)
        elif kind == "see":
            extra = (
                "[当前视口截图只作辅助判断，无多边形坐标]\n"
                + spoken
                + "\n\n截图只是当前视口的一小块像素，不是认项目的主依据。"
                "若工程文本或版图摘要已在上下文里，以它们为准，截图只用来对照你看见的局部。"
                "用简体中文，短段落，必要时分点。"
                "只描述你真正看见的图形、文字、走线、焊盘、标注；看不清就说看不清。"
                "用户若要求按图复刻，不要停在三选一：按视口 µm 范围给出可写入的矩形/多边形 JSON。"
                "不要发明客户 PDK 或设计规则，不要假装看见视口以外的内容。"
            )
            messages = with_ollama_image(
                self._store.assemble_messages(SYSTEM, question, extra),
                (result.get("data_url") if isinstance(result, dict) else "") or "",
            )
        else:
            extra = (
                "[工具已返回，无多边形坐标]\n"
                + spoken
                + "\n\n请直接回答上面的问题。用简体中文，短段落，必要时分点。"
                "不要发明客户 PDK 或设计规则。"
                "不要建议检查多边形坐标，也不要建议合并图层或改 GDS。"
                "若问改进：明说依据是工程文本、单元名和图层号，截图只辅助，不能给改图步骤；"
                "可做的是读工程、查询版图、看全图、高亮视口。"
                "不要再问项目名称，不要把工具结果原样复述成一行。"
            )
            messages = self._store.assemble_messages(SYSTEM, question, extra)
        try:
            reply = self._stream_reply(messages)
        except Exception as exc:
            _log(str(exc))
            self._say(spoken)
            reply = spoken
        self._store.append("user", question)
        self._store.append("tool", spoken, {"kind": kind})
        self._store.append("assistant", reply)

    def handle(self, msg: dict) -> None:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            _result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "agentCapabilities": {
                        "loadSession": False,
                        "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                    },
                    "agentInfo": {
                        "name": "klayout-qwen-acp",
                        "title": "KLayout 千问（本地）",
                        "version": "0.1.1",
                    },
                    "authMethods": [],
                },
            )
            return
        if method == "session/new":
            self._bind_params(params)
            self._bind_layout(params)
            self.session_id = "sess_qwen_" + self._store.project_id
            _result(req_id, {"sessionId": self.session_id})
            return
        super().handle(msg)

    def _on_prompt(self, req_id: Any, params: dict) -> None:
        self._bind_layout(params)
        prompt = params.get("prompt") or []
        text_parts = []
        for block in prompt:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(block.get("text") or "")
            elif isinstance(block, str):
                text_parts.append(block)
        text = "\n".join(text_parts).strip()
        self._last_user = text
        craft = self._craft_reply(text)
        if craft:
            self._say(craft)
            if text:
                self._store.append("user", text)
                self._store.append("assistant", craft)
            _result(req_id, {"stopReason": "end_turn"})
            return
        kind = self._classify(text)
        if kind != "chat":
            if kind == "limit":
                self._say(LIMIT_REPLY)
                if text:
                    self._store.append("user", text)
                    self._store.append("assistant", LIMIT_REPLY)
                _result(req_id, {"stopReason": "end_turn"})
                return
            super()._on_prompt(req_id, params)
            return
        try:
            messages = self._store.assemble_messages(SYSTEM, text)
            for item in params.get("attachments") or []:
                if not isinstance(item, dict) or item.get("kind") != "image":
                    continue
                url = file_to_data_url(str(item.get("path") or ""))
                if url:
                    messages = with_ollama_image(messages, url)
                    break
            reply = self._stream_reply(messages)
        except Exception as exc:
            _log(str(exc))
            self._say(
                "本机千问没接上：%s。确认 Ollama 在 127.0.0.1:11434，"
                "模型是 qwen2.5vl:3b。此卡 GPU 会炸，必须 num_gpu=0。" % exc
            )
            if text:
                self._store.append("user", text)
                self._store.append(
                    "assistant",
                    "本机千问没接上：%s。确认 Ollama 在 127.0.0.1:11434，模型是 qwen2.5vl:3b。" % exc,
                )
            _result(req_id, {"stopReason": "end_turn"})
            return
        self._store.append("user", text)
        self._store.append("assistant", reply)
        _result(req_id, {"stopReason": "end_turn"})


def main() -> None:
    agent = QwenAgent()
    _log("ready on stdio model=%s host=%s" % (OLLAMA_MODEL, OLLAMA_HOST))
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            _log("skip non-json: " + line[:200])
            continue
        try:
            agent.handle(msg)
        except Exception:
            import traceback

            _log(traceback.format_exc())
            if msg.get("id") is not None:
                _error(msg.get("id"), -32603, "internal error")


if __name__ == "__main__":
    main()
