"""Offline ACP Agent for the KLayout channel (v1).

Speaks Agent Client Protocol v1 over stdio JSON-RPC. After the designer
allows a tool, this process calls klink itself. agy/codex/grok replace
this binary; the dock does not change.
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Optional

from access_policy import (
    DECISION_AUTO,
    DECISION_DENY,
    deny_message,
    decide,
    mode_from_params,
    normalize_mode,
)
from klink_bridge import (
    call_klink,
    first_attachment_image_url,
    plan_draw,
    public_tool_payload,
    resolve_undo_times,
    run_undos,
    screenshot_params,
    selection_union_bbox_dbu,
    summarize_draw,
    summarize_replicate,
    summarize_undos,
    summarize_layout_info,
    summarize_screenshot,
    summarize_selection,
    summarize_undo,
)
from memory_store import layout_from_params
from project_files import inspect_project
from web_lookup import format_hits, search_web

PROTOCOL_VERSION = 1

LIMIT_REPLY = (
    "那句「开始改进」太含糊，做不到按猜测去改图，也不发明客户 PDK。\n\n"
    "**现在能做的**：\n"
    "- 画矩形 / 画多边形（允许后写入当前打开的版图，可撤销，默认不存盘）\n"
    "- 按图复刻（Ctrl+V 贴图后说「在画布上复刻」，按图像素估算，不是规格书）\n"
    "- 读取当前工程文本（源码 / 说明）\n"
    "- 查询当前版图 / 当前选中\n"
    "- 视口截图（只作辅助判断）\n"
    "- 看全图 / 缩放到选中 / 高亮当前视口\n"
    "- 撤销\n"
    "- 上网搜索（说「搜索 …」）\n\n"
    "要画图请直接说尺寸和图层，例如「在视口中心画一个 10 微米方块到 2/0」。"
)


def _log(msg: str) -> None:
    sys.stderr.write("[stub-acp] " + msg + "\n")
    sys.stderr.flush()


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(req_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _notify(method: str, params: dict) -> None:
    _write({"jsonrpc": "2.0", "method": method, "params": params})


def intent_text(text: str) -> str:
    """User sentence only. Attachment boilerplate must not steal 多边形/图层 classify."""
    blob = text or ""
    for mark in ("[用户导入的附件", "\n### 图片 `", "\n### `"):
        idx = blob.find(mark)
        if idx >= 0:
            blob = blob[:idx]
    return blob.strip()


def _web_query(text: str) -> str:
    raw = (text or "").strip()
    for prefix in ("联网搜", "上网搜", "网上搜", "网上查", "搜索一下", "搜索", "google", "bing"):
        idx = raw.lower().find(prefix.lower()) if prefix.isascii() else raw.find(prefix)
        if idx >= 0:
            rest = raw[idx + len(prefix) :].strip(" ：:，,。")
            return rest[:80] if rest else raw[:80]
    return raw[:80]


class StubAgent:
    def __init__(self) -> None:
        self._next_id = 1000
        self.session_id: Optional[str] = None
        self._pending: dict[int, dict] = {}
        self._layout_path = layout_from_params({})
        self._access_mode = normalize_mode(None)
        self._cancelled = False
        self._last_draw_writes = 0

    def _bind_params(self, params: dict) -> None:
        path = layout_from_params(params if isinstance(params, dict) else {})
        if path:
            self._layout_path = path
        self._access_mode = mode_from_params(params if isinstance(params, dict) else {})

    def _agent_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def handle(self, msg: dict) -> None:
        if "method" not in msg:
            req_id = msg.get("id")
            waiter = self._pending.pop(req_id, None) if req_id is not None else None
            if waiter is not None:
                waiter["response"] = msg
            return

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
                        "name": "klayout-stub-acp",
                        "title": "KLayout stub Agent",
                        "version": "0.1.0",
                    },
                    "authMethods": [],
                },
            )
            return

        if method == "session/new":
            self._bind_params(params)
            self.session_id = "sess_stub_1"
            _result(req_id, {"sessionId": self.session_id})
            return

        if method == "session/prompt":
            self._bind_params(params)
            self._cancelled = False
            self._on_prompt(req_id, params)
            return

        if method == "session/cancel":
            self._cancelled = True
            return

        if req_id is not None:
            _error(req_id, -32601, "method not found: %s" % method)

    def _update(self, update: dict) -> None:
        sid = self.session_id or "sess_stub_1"
        _notify("session/update", {"sessionId": sid, "update": update})

    def _say(self, text: str) -> None:
        self._update(
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": text},
            }
        )

    def _think(self, text: str) -> None:
        if not text:
            return
        self._update(
            {
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": text},
            }
        )

    def _classify(self, text: str) -> str:
        t = intent_text(text).lower()
        if any(k in t for k in ("高亮", "标一下", "highlight")):
            return "highlight"
        if any(k in t for k in ("缩放到选中", "放大选中", "缩放到当前选中")):
            return "zoom_sel"
        if any(k in t for k in ("看全图", "zoom_fit", "适应窗口")):
            return "zoom"
        if any(k in t for k in ("撤销", "undo", "悔一步", "都撤")):
            return "undo"
        if any(
            k in t
            for k in (
                "复刻",
                "照着画",
                "照这个画",
                "按图",
                "按截图",
                "按图片",
                "抄到画布",
                "临摹",
                "照图画",
            )
        ):
            return "replicate"
        if any(
            k in t
            for k in ("画多边形", "插入多边形", "insert_polygon", "画个多边形", "画三角形", "多边形", "三角形")
        ):
            return "draw_polygon"
        if any(
            k in t
            for k in (
                "画矩形",
                "画方块",
                "画个方块",
                "画一个方",
                "插入矩形",
                "insert_box",
                "画个矩形",
                "画一个矩形",
                "方块",
                "矩形",
            )
        ):
            return "draw_box"
        if any(k in t for k in ("保存版图", "保存gds", "保存 gds", "layout.save")):
            return "save_gds"
        try:
            from job_card import SEE_CHIP
        except Exception:
            SEE_CHIP = "当前画布里是什么"
        if intent_text(text).strip() == SEE_CHIP:
            return "see"
        if any(k in t for k in ("当前选中", "选中了什么", "选了什么", "有没有选中", "看选中")):
            return "selection"
        if any(k in t for k in ("搜索", "上网搜", "网上搜", "网上查", "联网搜", "google", "bing")):
            return "web"
        if any(
            k in t
            for k in (
                "视口截图",
                "识别视口",
                "识别当前视口",
                "截一下视口",
                "截个图",
                "当前视口",
            )
        ) or ( "截图" in t and "工程" not in t and "源码" not in t):
            return "see"
        if any(
            k in t
            for k in (
                "源码",
                "项目文件",
                "工程文件",
                "读一下项目",
                "读一下工程",
                "读工程",
                "这个工程",
                "当前工程",
                "工程源码",
                "工程目录",
                "项目目录",
                "项目里有",
                "说明文件",
                "readme",
                "认项目",
                "这是什么项目",
                "是什么东西",
                "什么东西",
                "什么图形",
                "什么器件",
                "看看画布",
                "看一下画布",
                "画布里的是",
                "画布上是",
                "画面上",
                "看到了什么",
                "看见了什么",
                "看到什么",
                "当前画布",
                "画布里",
                "画布上",
                "这张图",
                "这幅图",
                "当前视图",
            )
        ):
            return "project"
        if any(
            k in t
            for k in (
                "开始改进",
                "那么开始",
                "那就改",
                "开始做",
                "动手改",
                "执行建议",
                "按你说的",
                "已经给出建议",
                "你不是已经",
            )
        ):
            return "limit"
        if any(
            k in t
            for k in (
                "版图",
                "layout",
                "查询",
                "klink",
                "单元",
                "图层",
                "hello",
                "ping",
                "当前打开",
                "打开的是",
                "有哪些层",
                "有什么层",
                "当前的项目",
                "这个项目",
                "改进的地方",
                "可以改进",
            )
        ):
            return "info"
        return "chat"

    def _craft_reply(self, text: str) -> Optional[str]:
        from craft import dispatch
        from job_card import ACCEPT_LAST_CHIP, SAVE_CHIP, SEE_CHIP, parse_typed_place, resolve_capsule

        blob = (text or "").strip()
        if (
            not blob
            or blob in (ACCEPT_LAST_CHIP, SAVE_CHIP, SEE_CHIP)
            or resolve_capsule(blob)
            or parse_typed_place(blob)
        ):
            return None
        try:
            from klink_bridge import parse_typed_polygon
        except Exception:
            parse_typed_polygon = None
        if parse_typed_polygon and parse_typed_polygon(blob):
            return None
        hit = dispatch(blob)
        return hit.spoken if hit is not None else None

    def _on_prompt(self, req_id: Any, params: dict) -> None:
        prompt = params.get("prompt") or []
        text_parts = []
        for block in prompt:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(block.get("text") or "")
            elif isinstance(block, str):
                text_parts.append(block)
        text = "\n".join(text_parts).strip()
        craft = self._craft_reply(text)
        if craft:
            self._say(craft)
            _result(req_id, {"stopReason": "end_turn"})
            return
        try:
            from klink_bridge import parse_industrial_brief
        except Exception:
            parse_industrial_brief = None
        brief = parse_industrial_brief(text) if parse_industrial_brief else None
        if brief and brief.get("ok"):
            self._say(
                (brief.get("summary") or "规格已看懂。")
                + "这个离线助手不会补坐标，也没有写入。接到 DeepSeek 后，允许一次就按这些行落笔。"
            )
            _result(req_id, {"stopReason": "end_turn"})
            return
        kind = self._classify(text)
        if (
            kind not in ("draw_box", "draw_polygon", "undo", "save_gds", "web")
            and first_attachment_image_url(params)
            and any(
                k in intent_text(text)
                for k in ("复刻", "照着", "按图", "按截图", "临摹", "右边", "左边", "旁边")
            )
        ):
            kind = "replicate"

        if kind == "replicate":
            self._on_replicate(req_id, params, text)
            return

        if kind == "chat":
            self._say(
                "通道已接通。我是嵌在 KLayout 里的助手，不会打开外面的聊天窗。"
                "可以说「画一个 10 微米方块到 2/0」「画多边形」「读一下当前工程源码」"
                "「查询当前版图」「看全图」「高亮当前视口」「撤销」或「搜索 …」。"
                "画图会在允许后写入当前打开的版图，可撤销。不发明客户 PDK，也不跑终端。"
            )
            _result(req_id, {"stopReason": "end_turn"})
            return
        if kind == "limit":
            self._say(LIMIT_REPLY)
            _result(req_id, {"stopReason": "end_turn"})
            return

        spec = {
            "project": {
                "title": "读取当前工程文本",
                "name": "project.files",
                "kind": "read",
                "method": "project.files",
                "params": {"action": "inspect"},
            },
            "see": {
                "title": "辅助：当前视口截图",
                "name": "klink.view.screenshot",
                "kind": "read",
                "method": "view.screenshot",
                "params": {"mode": "base64"},
            },
            "info": {
                "title": "查询当前版图",
                "name": "klink.layout.info",
                "kind": "read",
                "method": "layout.info",
                "params": {"verbosity": "normal"},
            },
            "zoom": {
                "title": "适应全图",
                "name": "klink.view.zoom_fit",
                "kind": "other",
                "method": "view.zoom_fit",
                "params": {},
            },
            "zoom_sel": {
                "title": "缩放到当前选中",
                "name": "klink.view.zoom_box",
                "kind": "other",
                "method": "view.zoom_box",
                "params": None,
            },
            "highlight": {
                "title": "高亮当前视口",
                "name": "klink.view.highlight",
                "kind": "other",
                "method": "view.highlight",
                "params": None,
            },
            "selection": {
                "title": "查看当前选中",
                "name": "klink.selection.get",
                "kind": "read",
                "method": "selection.get",
                "params": {"limit": 80},
            },
            "undo": {
                "title": "撤销上一步",
                "name": "klink.edit.undo",
                "kind": "edit",
                "method": "edit.undo",
                "params": {},
            },
            "web": {
                "title": "上网搜索",
                "name": "web.search",
                "kind": "read",
                "method": "web.search",
                "params": {},
            },
            "draw_box": {
                "title": "写入版图 · 画矩形",
                "name": "klink.shape.insert_box",
                "kind": "edit",
                "method": "shape.insert_box",
                "params": {},
            },
            "draw_polygon": {
                "title": "写入版图 · 画多边形",
                "name": "klink.shape.insert_polygon",
                "kind": "edit",
                "method": "shape.insert_polygon",
                "params": {},
            },
            "save_gds": {
                "title": "写入磁盘 · 保存当前 GDS",
                "name": "klink.layout.save_file",
                "kind": "edit",
                "method": "layout.save_file",
                "params": {},
            },
        }[kind]
        if kind == "web":
            query = _web_query(text)
            spec["query"] = query
            spec["title"] = "上网搜索：%s" % (query[:40] or "（空）")
            spec["params"] = {"q": query}
        if kind == "undo":
            times = resolve_undo_times(text, getattr(self, "_last_draw_writes", 0))
            spec["params"] = {"times": times}
            spec["title"] = "撤销上一步" if times == 1 else "撤销最近 %s 步" % times
        if kind == "project":
            spec["user_text"] = text
            spec["params"] = {"action": "inspect", "layout": self._layout_path}
        if kind in ("draw_box", "draw_polygon"):
            try:
                viewport = call_klink("view.viewport", {})
                info = call_klink("layout.info", {"verbosity": "summary"})
            except Exception as exc:
                self._say("读不到当前视口，无法规划图形：%s" % exc)
                _result(req_id, {"stopReason": "end_turn"})
                return
            cell = str((info or {}).get("cell") or "")
            plan = plan_draw(kind, text, viewport, cell)
            spec["title"] = plan["title"]
            spec["name"] = plan["name"]
            spec["kind"] = "edit"
            spec["method"] = plan["method"]
            spec["params"] = plan["params"]
            spec["plan"] = plan
        if kind == "save_gds":
            try:
                info = call_klink("layout.info", {"verbosity": "summary"})
            except Exception as exc:
                self._say("读不到当前版图，无法保存：%s" % exc)
                _result(req_id, {"stopReason": "end_turn"})
                return
            path = str((info or {}).get("file") or "")
            if not path:
                self._say("当前版图还没有文件路径，无法保存。")
                _result(req_id, {"stopReason": "end_turn"})
                return
            spec["title"] = "写入磁盘 · 保存当前 GDS"
            spec["params"] = {"path": path}

        call_id = "call_%s" % kind
        self._update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "title": spec["title"],
                "name": spec["name"],
                "kind": spec["kind"],
                "status": "pending",
                "rawInput": {"method": spec["method"], "params": spec["params"]},
            }
        )

        option = self._gate(call_id, spec, kind)
        if option == "denied":
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": deny_message(kind)},
                        }
                    ],
                }
            )
            self._say(deny_message(kind))
            _result(req_id, {"stopReason": "end_turn"})
            return
        if option not in ("allow-once", "allow-always"):
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": "已拒绝或取消"},
                        }
                    ],
                }
            )
            self._say("已取消，版图未改。")
            _result(req_id, {"stopReason": "cancelled" if option == "cancelled" else "end_turn"})
            return

        self._update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call_id,
                "status": "in_progress",
            }
        )
        try:
            result, spoken = self._execute(kind, spec)
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "completed",
                    "rawOutput": public_tool_payload(result),
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": spoken},
                        }
                    ],
                }
            )
            self._speak_tool_result(kind, spoken, result, text)
        except Exception as exc:
            _log(traceback.format_exc())
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": str(exc)},
                        }
                    ],
                }
            )
            self._say("操作失败：%s" % exc)

        _result(req_id, {"stopReason": "end_turn"})

    def _speak_tool_result(self, kind: str, spoken: str, result: Any, user_text: str) -> None:
        self._say(spoken)

    def _remember(self, user: str, assistant: str, tool: str = "") -> None:
        return

    def _extract_replicate_shapes(self, user_text: str, viewport: dict, info: dict, data_url: str, source: str):
        _ = (user_text, viewport, info, data_url, source)
        return [], "离线 stub 看不了图，没法按像素估几何。请换 DeepSeek，或直接说尺寸和图层，例如「在视口中心画一个 10 微米方块到 2/0」。"

    def _on_replicate(self, req_id: Any, params: dict, text: str) -> None:
        try:
            viewport = call_klink("view.viewport", {})
            info = call_klink("layout.info", {"verbosity": "normal"})
        except Exception as exc:
            spoken = "读不到当前视口，无法按图复刻：%s" % exc
            self._say(spoken)
            self._remember(text, spoken)
            _result(req_id, {"stopReason": "end_turn"})
            return
        data_url = first_attachment_image_url(params)
        source = "用户粘贴的图" if data_url else "当前视口截图"
        call_id = "call_replicate"
        spec = {
            "title": "写入版图 · 按图复刻",
            "name": "klink.shape.insert_box",
            "kind": "edit",
            "method": "shape.insert_box",
            "params": {"source": source},
        }
        self._update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "title": spec["title"],
                "name": spec["name"],
                "kind": spec["kind"],
                "status": "pending",
                "rawInput": {"method": spec["method"], "params": spec["params"]},
            }
        )
        option = self._gate(call_id, spec, "replicate")
        if option == "denied":
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": deny_message("replicate")}}],
                }
            )
            spoken = deny_message("replicate")
            self._say(spoken)
            self._remember(text, spoken)
            _result(req_id, {"stopReason": "end_turn"})
            return
        if option not in ("allow-once", "allow-always"):
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "已拒绝或取消"}}],
                }
            )
            spoken = "已取消，版图未改。"
            self._say(spoken)
            self._remember(text, spoken)
            _result(req_id, {"stopReason": "cancelled" if option == "cancelled" else "end_turn"})
            return
        self._update({"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "in_progress"})
        shot = {}
        try:
            if not data_url:
                shot = call_klink("view.screenshot", screenshot_params(viewport), timeout=40.0) or {}
                data_url = str(shot.get("data_url") or "")
                if shot.get("width_px"):
                    viewport = dict(viewport or {})
                    viewport["width_px"] = shot.get("width_px")
                    viewport["height_px"] = shot.get("height_px")
            if not data_url:
                raise RuntimeError("没有可贴的图，也没有截到当前视口。")
            plans, note = self._extract_replicate_shapes(text, viewport, info if isinstance(info, dict) else {}, data_url, source)
            if not plans:
                spoken = note or "没能从这张图估出可画的矩形或多边形。请再贴一张更清楚的图，或直接给 µm 顶点。"
                self._update(
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "status": "failed",
                        "rawOutput": public_tool_payload(shot) if shot else {"source": source},
                        "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                    }
                )
                self._say(spoken)
                self._remember(text, spoken, note)
                _result(req_id, {"stopReason": "end_turn"})
                return
            cell = str((info or {}).get("cell") or "")
            written = 0
            last = {}
            boxes = []
            for plan in plans:
                payload = dict(plan.get("params") or {})
                payload["cell"] = cell
                last = call_klink(plan.get("method") or "shape.insert_box", payload)
                written += 1
                bbox = payload.get("bbox_um")
                if isinstance(bbox, list) and len(bbox) == 4:
                    boxes.append(bbox)
            if boxes:
                try:
                    call_klink(
                        "view.highlight",
                        {
                            "boxes_um": boxes[:12],
                            "color": "#C2410C",
                            "line_width": 2,
                            "halo": True,
                            "expire_s": 12,
                        },
                    )
                except Exception:
                    pass
            spoken = summarize_replicate(plans, cell, written)
            if note:
                spoken = note.rstrip("。") + "。" + spoken
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "completed",
                    "rawOutput": {
                        "source": source,
                        "count": written,
                        "cell": cell,
                    },
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            self._say(spoken)
            self._last_draw_writes = int(written or 0)
            self._remember(text, spoken, "按图复刻 %s 个图形" % written)
        except Exception as exc:
            _log(traceback.format_exc())
            spoken = "按图复刻失败：%s" % exc
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            self._say(spoken)
            self._remember(text, spoken)
        _result(req_id, {"stopReason": "end_turn"})

    def _execute(self, kind: str, spec: dict):
        if kind == "web":
            query = spec.get("query") or ""
            if not query:
                return {"hits": []}, "没有搜索词。请说「搜索 KLayout 文档」这样的句子。"
            hits = search_web(query)
            payload = {"query": query, "hits": hits}
            return payload, format_hits(query, hits)
        if kind == "highlight":
            viewport = call_klink("view.viewport", {})
            bbox = viewport.get("bbox_um")
            if not bbox:
                raise RuntimeError("view.viewport 没有 bbox_um")
            result = call_klink(
                "view.highlight",
                {
                    "boxes_um": [bbox],
                    "color": "#2F6FED",
                    "line_width": 3,
                    "halo": True,
                    "expire_s": 12,
                },
            )
            return result, "已在当前视口画了高亮框，不写入 GDS，约 12 秒后消失。"
        if kind == "zoom_sel":
            sel = call_klink("selection.get", {"limit": 80})
            bbox = selection_union_bbox_dbu(sel)
            count = int((sel or {}).get("count") or 0)
            if not bbox:
                return {"count": count}, "当前没有选中对象，没有缩放。"
            result = call_klink("view.zoom_box", {"bbox_dbu": bbox})
            return result, "已把视口缩放到当前选中（%s 个对象）。" % count
        if kind == "selection":
            raw = call_klink("selection.get", {"limit": 80})
            spoken = summarize_selection(raw)
            safe = {"count": (raw or {}).get("count"), "truncated": (raw or {}).get("truncated")}
            return safe, spoken
        if kind == "undo":
            times = int((spec.get("params") or {}).get("times") or 1)
            results = run_undos(times)
            done = sum(1 for item in results if "没有可撤销" not in summarize_undo(item if isinstance(item, dict) else {}))
            left = max(0, int(getattr(self, "_last_draw_writes", 0) or 0) - done)
            self._last_draw_writes = left
            return {"times": done, "last": results[-1] if results else {}}, summarize_undos(
                results, times
            )
        if kind == "see":
            viewport = call_klink("view.viewport", {})
            shot = call_klink("view.screenshot", screenshot_params(viewport), timeout=40.0)
            spoken = summarize_screenshot(shot)
            spoken += " 这只是当前视口的辅助像素，不是认项目的主依据。"
            return shot, spoken
        if kind == "project":
            payload, spoken = inspect_project(self._layout_path, spec.get("user_text") or "")
            return payload, spoken
        if kind == "info":
            result = call_klink(spec["method"], spec["params"] or {})
            return result, summarize_layout_info(result)
        if kind == "zoom":
            result = call_klink(spec["method"], spec["params"] or {})
            return result, "已经把视口缩放到整张版图。"
        if kind in ("draw_box", "draw_polygon"):
            plan = spec.get("plan") or {}
            params = dict((plan.get("params") or spec.get("params") or {}))
            if not params.get("cell"):
                info = call_klink("layout.info", {"verbosity": "summary"})
                params["cell"] = str((info or {}).get("cell") or "")
            result = call_klink(plan.get("method") or spec["method"], params)
            bbox = params.get("bbox_um")
            if bbox:
                try:
                    call_klink(
                        "view.highlight",
                        {
                            "boxes_um": [bbox],
                            "color": "#C2410C",
                            "line_width": 3,
                            "halo": True,
                            "expire_s": 12,
                        },
                    )
                except Exception:
                    pass
            self._last_draw_writes = 1
            return result, summarize_draw(kind, plan, result)
        if kind == "save_gds":
            path = (spec.get("params") or {}).get("path") or ""
            result = call_klink("layout.save_file", {"path": path})
            return result, "已保存当前版图到磁盘。"
        result = call_klink(spec["method"], spec["params"] or {})
        return result, "已执行 %s。" % spec.get("title")

    def _gate(self, call_id: str, spec: dict, kind: str) -> str:
        decision = decide(self._access_mode, kind)
        if decision == DECISION_DENY:
            return "denied"
        if decision == DECISION_AUTO:
            return "allow-once"
        return self._request_permission(call_id, spec)

    def _request_permission(self, call_id: str, spec: dict) -> str:
        req_id = self._agent_id()
        waiter: dict = {}
        self._pending[req_id] = waiter
        _write(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "session/request_permission",
                "params": {
                    "sessionId": self.session_id or "sess_stub_1",
                    "toolCall": {
                        "toolCallId": call_id,
                        "title": spec["title"],
                        "kind": spec["kind"],
                        "status": "pending",
                        "rawInput": {"method": spec["method"]},
                    },
                    "options": [
                        {"optionId": "allow-once", "name": "允许这次", "kind": "allow_once"},
                        {"optionId": "reject-once", "name": "拒绝", "kind": "reject_once"},
                    ],
                },
            }
        )
        while "response" not in waiter:
            line = sys.stdin.readline()
            if not line:
                return "cancelled"
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                _log("bad json while waiting permission: " + line[:200])
                continue
            if msg.get("id") == req_id and "method" not in msg:
                waiter["response"] = msg
                continue
            self.handle(msg)
            if getattr(self, "_cancelled", False):
                return "cancelled"

        resp = waiter.get("response") or {}
        if "error" in resp:
            return "cancelled"
        outcome = ((resp.get("result") or {}).get("outcome")) or {}
        if outcome.get("outcome") == "cancelled":
            return "cancelled"
        return str(outcome.get("optionId") or "reject-once")


def main() -> None:
    agent = StubAgent()
    _log("ready on stdio")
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
            _log(traceback.format_exc())
            if msg.get("id") is not None:
                _error(msg.get("id"), -32603, "internal error")


if __name__ == "__main__":
    main()
