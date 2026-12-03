"""DeepSeek Open API ACP Agent (default backend).

Same ACP socket as stub/qwen. Chat Completions are stateless; durable
memory is plugin/python/memory_store.py on this machine, keyed by GDS.
The dock never holds the API key.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Optional

from memory_store import (
    MEMORY_POLICY,
    MemoryStore,
    digest_from_info,
    layout_from_params,
    load_deepseek_settings,
    load_loop_mode,
    recall_name_reply,
)
from klink_bridge import (
    bbox_um_to_dbu,
    call_klink,
    file_to_data_url,
    resolve_undo_times,
    run_undos,
    screenshot_params,
    summarize_cells,
    summarize_draw,
    summarize_instances,
    summarize_layout_info,
    summarize_screenshot,
    summarize_selection,
    summarize_shape_query,
    summarize_undos,
    with_deepseek_image,
)
from project_files import inspect_project
from stub_acp import StubAgent, _error, _result
from web_lookup import format_hits, search_web
from aci import fake_pad_reason, is_banned

PROTOCOL_VERSION = 1
DEEPSEEK_TIMEOUT = float(os.environ.get("DEEPSEEK_TIMEOUT", "120"))
MAX_TOKENS = 800
MAX_TOKENS_THINKING = 2400
MAX_TOKENS_BY_EFFORT = {
    "none": 800,
    "low": 1600,
    "high": 3200,
    "max": 8000,
}

SYSTEM = (
    "你是嵌在 KLayout 侧栏的版图助手。自己判断、自己选工具，用简体中文把任务做完。"
    "单位微米。bbox_um=[left,bottom,right,top]。改图要等侧栏允许，默认可撤销、不存盘。"
    "复刻/拷贝/放到右边：先 cell_list、instance_query、selection_get，优先 insert_instance "
    "放置已有单元，或 transform 平移已有图形。不要用几个大矩形去冒充复杂焊盘或阵列。"
    "图上 ESD_CT_Pad_33、FPC1 这类字先当单元名在 cell_list 里对。"
    "看不清就 screenshot / viewport / shape_summary。禁止发明客户 PDK，禁止 exec.python 和终端。"
    + MEMORY_POLICY
)

KLAYOUT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "layout_info",
            "description": "当前打开版图的单元名、文件、图层号。不含多边形点列。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "viewport",
            "description": "当前视口 µm 范围 bbox_um=[left,bottom,right,top] 和像素尺寸。按图下笔前先调。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "截取当前视口。用户已经贴图时不必再截。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "selection_get",
            "description": "当前选中对象的数量和类型，不含点列。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "zoom_fit",
            "description": "视口缩放到整张版图。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "zoom_selection",
            "description": "视口缩放到当前选中。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "highlight_box",
            "description": "临时高亮框，不写 GDS。不传 bbox_um 时高亮当前视口。",
            "parameters": {
                "type": "object",
                "properties": {
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "insert_box",
            "description": "在当前单元写入矩形，µm。按图复刻时对每个主要块调用一次，可连调多次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layer": {"type": "integer"},
                    "datatype": {"type": "integer"},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                },
                "required": ["bbox_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "insert_boxes",
            "description": (
                "一次写入多个矩形到当前单元，µm。一批一个撤销事务。"
                "cell 由包装从 layout.info 填入。不要用手画矩形冒充已有焊盘。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "layer": {"type": "integer"},
                    "datatype": {"type": "integer"},
                    "boxes_um": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "number"},
                            "minItems": 4,
                            "maxItems": 4,
                        },
                    },
                },
                "required": ["boxes_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "insert_polygon",
            "description": "写入多边形，points_um 为 µm 顶点，至少 3 个点。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layer": {"type": "integer"},
                    "datatype": {"type": "integer"},
                    "points_um": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}},
                    },
                },
                "required": ["points_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "undo",
            "description": "撤销写入。用户说这次/所有/继续时把 times 设为刚画的块数或 20，直到没有可撤销。",
            "parameters": {
                "type": "object",
                "properties": {"times": {"type": "integer"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_gds",
            "description": "保存当前版图到磁盘。仅当用户明确说保存时调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_project",
            "description": "读取当前 GDS 工程目录里的说明/README/脚本，不含 GDS 坐标。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "上网搜索，只返回标题和链接。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cell_list",
            "description": "列出当前版图单元名和 bbox_um，可按 name_prefix 过滤。复刻前先查。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name_prefix": {"type": "string"},
                    "top_only": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "instance_query",
            "description": "列出某单元里已放置的子实例（子单元名、位置、bbox），不含多边形点列。",
            "parameters": {
                "type": "object",
                "properties": {
                    "parent": {"type": "string"},
                    "child": {"type": "string"},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shape_summary",
            "description": "按范围汇总图形数量和 bbox，不含点列。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "layers": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "zoom_box",
            "description": "视口缩放到 bbox_um。",
            "parameters": {
                "type": "object",
                "properties": {
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    }
                },
                "required": ["bbox_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "select_box",
            "description": "按 bbox_um 框选图形和实例，不改 GDS。",
            "parameters": {
                "type": "object",
                "properties": {
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "include_instances": {"type": "boolean"},
                },
                "required": ["bbox_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "insert_instance",
            "description": "在当前或指定 parent 单元里放置已有 child 单元。复刻/拷到右侧用这个，不要手画焊盘。",
            "parameters": {
                "type": "object",
                "properties": {
                    "parent": {"type": "string"},
                    "child": {"type": "string"},
                    "position_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                    "array": {"type": "object"},
                },
                "required": ["child", "position_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transform_shapes",
            "description": "平移/旋转已有图形。layers 为 ['2/0'] 这种，bbox_um 限定范围。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "layers": {"type": "array", "items": {"type": "string"}},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "move_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                },
                "required": ["move_um"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transform_instances",
            "description": "平移/旋转已放置的子实例。",
            "parameters": {
                "type": "object",
                "properties": {
                    "parent": {"type": "string"},
                    "child": {"type": "string"},
                    "bbox_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "move_um": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "rotation": {"type": "number"},
                    "mirror": {"type": "boolean"},
                },
                "required": ["move_um"],
            },
        },
    },
]

TOOL_KIND = {
    "layout_info": "info",
    "viewport": "info",
    "screenshot": "see",
    "selection_get": "selection",
    "zoom_fit": "zoom",
    "zoom_selection": "zoom_sel",
    "highlight_box": "highlight",
    "insert_box": "draw_box",
    "insert_boxes": "draw_box",
    "insert_polygon": "draw_polygon",
    "undo": "undo",
    "save_gds": "save_gds",
    "read_project": "project",
    "web_search": "web",
    "cell_list": "info",
    "instance_query": "info",
    "shape_summary": "info",
    "zoom_box": "zoom",
    "select_box": "selection",
    "insert_instance": "instance_write",
    "transform_shapes": "transform",
    "transform_instances": "transform",
}

WRITE_KINDS = {"draw_box", "draw_polygon", "save_gds", "instance_write", "transform"}

TOOL_TITLE = {
    "layout_info": "查询当前版图",
    "viewport": "读取当前视口",
    "screenshot": "辅助：当前视口截图",
    "selection_get": "查看当前选中",
    "zoom_fit": "适应全图",
    "zoom_selection": "缩放到当前选中",
    "highlight_box": "高亮",
    "insert_box": "写入版图 · 画矩形",
    "insert_boxes": "写入版图 · 画矩形（批）",
    "insert_polygon": "写入版图 · 画多边形",
    "undo": "撤销",
    "save_gds": "写入磁盘 · 保存当前 GDS",
    "read_project": "读取当前工程文本",
    "web_search": "上网搜索",
    "cell_list": "列出单元",
    "instance_query": "查询子实例",
    "shape_summary": "图形范围摘要",
    "zoom_box": "缩放到范围",
    "select_box": "按范围框选",
    "insert_instance": "写入版图 · 放置单元",
    "transform_shapes": "写入版图 · 平移图形",
    "transform_instances": "写入版图 · 平移实例",
}

MAX_TOOL_ROUNDS = 24
MAX_WRITES = 64
_FAKE_TOOLS_USED = False


def _as_xy(raw) -> Optional[list]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return [float(raw[0]), float(raw[1])]
        except (TypeError, ValueError):
            return None
    return None


def _as_box4(raw) -> Optional[list]:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [float(v) for v in raw]
        except (TypeError, ValueError):
            return None
    return None


def _parse_boxes_um(raw) -> Optional[list]:
    if not isinstance(raw, (list, tuple)):
        return None
    out = []
    for item in raw:
        box = _as_box4(item)
        if box is None:
            return None
        out.append(box)
    return out


def _card_get(card, key, default=None):
    if card is None:
        return default
    if isinstance(card, dict):
        return card.get(key, default)
    return getattr(card, key, default)


def _usage_from_api(raw) -> dict:
    if not isinstance(raw, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    try:
        prompt = int(raw.get("prompt_tokens") or 0)
    except (TypeError, ValueError):
        prompt = 0
    try:
        completion = int(raw.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        completion = 0
    try:
        total = int(raw.get("total_tokens") or 0)
    except (TypeError, ValueError):
        total = 0
    if prompt <= 0:
        try:
            prompt = int(raw.get("prompt_cache_hit_tokens") or 0) + int(
                raw.get("prompt_cache_miss_tokens") or 0
            )
        except (TypeError, ValueError):
            prompt = 0
    if total <= 0:
        total = prompt + completion
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


def _one_fake_tool_call() -> list:
    """Tests only: emit one tool_call then stop, so FAKE never loops 24 rounds."""
    global _FAKE_TOOLS_USED
    if _FAKE_TOOLS_USED:
        return []
    name = (os.environ.get("AGENT_CHANNEL_FAKE_TOOLS") or "").strip()
    if not name:
        return []
    _FAKE_TOOLS_USED = True
    name = name.split(",")[0].strip()
    raw_args = os.environ.get("AGENT_CHANNEL_FAKE_TOOL_ARGS") or "{}"
    try:
        parsed = json.loads(raw_args)
        if not isinstance(parsed, dict):
            parsed = {}
    except json.JSONDecodeError:
        parsed = {}
    return [
        {
            "id": "call_fake_1",
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(parsed, ensure_ascii=False),
            },
        }
    ]

def _log(msg: str) -> None:
    sys.stderr.write("[deepseek-acp] " + msg + "\n")
    sys.stderr.flush()


def _chat_url(base_url: str) -> str:
    root = (base_url or "https://api.deepseek.com").rstrip("/")
    if root.endswith("/chat/completions"):
        return root
    if root.endswith("/v1"):
        return root + "/chat/completions"
    return root + "/chat/completions"


def _fake_reply(messages: list) -> str:
    remembered = recall_name_reply(messages)
    if remembered:
        return remembered
    canned = os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE") or ""
    if canned and canned not in ("1", "true", "yes", "TRUE"):
        return canned
    return "这是 DeepSeek 测试回复。"


def _truthy(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on", "enabled")


def normalize_effort(raw: Any) -> str:
    try:
        from access_policy import normalize_effort as _norm

        return _norm(raw)
    except Exception:
        s = str(raw or "").strip().lower()
        if s in ("low", "minimal", "min"):
            return "low"
        if s in ("max", "ultra"):
            return "max"
        if s in ("high", "medium", "mid", "1", "true", "yes", "on", "enabled"):
            return "high"
        return "none"


def thinking_effort(params: Optional[dict] = None) -> str:
    if isinstance(params, dict) and params.get("reasoning_effort") not in (None, ""):
        return normalize_effort(params.get("reasoning_effort"))
    if isinstance(params, dict) and "thinking" in params:
        return "high" if _truthy(params.get("thinking")) else "none"
    env_effort = os.environ.get("AGENT_CHANNEL_EFFORT")
    if env_effort is not None and str(env_effort).strip() != "":
        return normalize_effort(env_effort)
    env = os.environ.get("AGENT_CHANNEL_THINKING")
    if env is not None and str(env).strip() != "":
        return "high" if _truthy(env) else "none"
    try:
        from access_policy import load_thinking_effort

        return load_thinking_effort()
    except Exception:
        return "none"


def thinking_enabled(params: Optional[dict] = None) -> bool:
    return thinking_effort(params) != "none"


def max_tokens_for_effort(effort: str) -> int:
    return int(MAX_TOKENS_BY_EFFORT.get(normalize_effort(effort), MAX_TOKENS))


def build_chat_payload(
    messages: list,
    effort: str = "none",
    model: str = "deepseek-flash",
    tools: Optional[list] = None,
    stream: bool = True,
) -> dict:
    """Chat Completions body. reasoning_effort is DeepSeek official low/high/max."""
    effort = normalize_effort(effort)
    thinking = effort != "none"
    body = {
        "model": model,
        "messages": messages,
        "stream": bool(stream),
        "max_tokens": max_tokens_for_effort(effort),
        "thinking": {"type": "enabled" if thinking else "disabled"},
    }
    if stream:
        body["stream_options"] = {"include_usage": True}
    if thinking:
        body["reasoning_effort"] = effort
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    return body


def _tool_calls_from_message(message: dict) -> list:
    raw = message.get("tool_calls") or []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        args = fn.get("arguments")
        if not isinstance(args, str):
            args = json.dumps(args or {}, ensure_ascii=False)
        ident = str(item.get("id") or "call_%s" % (len(out) + 1))
        out.append(
            {
                "id": ident,
                "type": "function",
                "function": {"name": str(fn.get("name") or item.get("name") or ""), "arguments": args},
            }
        )
    return out


def complete_chat_deepseek(messages: list, effort: str = "none") -> dict:
    """One non-stream Chat Completions turn. May return tool_calls."""
    effort = normalize_effort(effort)
    fake = os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE")
    if fake is not None and fake != "":
        thought = ""
        if effort != "none":
            thought = "（测试）先看问题，再给简短结论。强度 %s。" % effort
        calls = _one_fake_tool_call()
        if calls:
            return {
                "content": "",
                "reasoning": thought,
                "tool_calls": calls,
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {
            "content": _fake_reply(messages),
            "reasoning": thought,
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {},
        }
    settings = load_deepseek_settings()
    key = settings.get("api_key") or ""
    if not key:
        raise RuntimeError(
            "没有 API 密钥。点模型菜单「添加接口」写入本机 config.json，"
            "或设 DEEPSEEK_API_KEY。不要把密钥放进插件仓库。"
        )
    body = build_chat_payload(
        messages,
        effort=effort,
        model=settings["model"],
        tools=KLAYOUT_TOOLS,
        stream=False,
    )
    body["user_id"] = "klayout-" + (os.environ.get("AGENT_CHANNEL_USER_HASH") or "local")
    _log("complete thinking=%s effort=%s tools=%s" % (effort != "none", effort, len(KLAYOUT_TOOLS)))
    request = urllib.request.Request(
        _chat_url(settings["base_url"]),
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
        },
        method="POST",
    )
    response = None
    try:
        response = urllib.request.urlopen(request, timeout=DEEPSEEK_TIMEOUT)
        raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            detail = str(exc)
        if exc.code in (401, 403):
            raise RuntimeError("DeepSeek 密钥无效（HTTP %s）。检查密钥，不要写进仓库。" % exc.code) from exc
        raise RuntimeError("DeepSeek HTTP %s：%s" % (exc.code, detail)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("连不上 DeepSeek（%s）" % getattr(exc, "reason", exc)) from exc
    except TimeoutError as exc:
        raise RuntimeError("DeepSeek 超时（%ss）" % int(DEEPSEEK_TIMEOUT)) from exc
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("DeepSeek 返回非 JSON") from exc
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("DeepSeek 没有返回 choices：%s" % raw[:240])
    choice = choices[0]
    message = choice.get("message") or {}
    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
    if isinstance(reasoning, dict):
        reasoning = reasoning.get("content") or reasoning.get("text") or ""
    return {
        "content": message.get("content") or "",
        "reasoning": str(reasoning or ""),
        "tool_calls": _tool_calls_from_message(message),
        "finish_reason": choice.get("finish_reason") or "stop",
        "usage": _usage_from_api(payload.get("usage")),
    }


def iter_chat_deepseek(messages: list, thinking: bool = False, effort: Optional[str] = None):
    if effort is None:
        effort = "high" if thinking else "none"
    effort = normalize_effort(effort)
    thinking = effort != "none"
    fake = os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE")
    if fake is not None and fake != "":
        if thinking:
            yield ("thought", "（测试）先看问题，再给简短结论。强度 %s。" % effort)
        yield ("text", _fake_reply(messages))
        return
    settings = load_deepseek_settings()
    key = settings.get("api_key") or ""
    if not key:
        raise RuntimeError(
            "没有 API 密钥。点模型菜单「添加接口」写入本机 config.json，"
            "或设 DEEPSEEK_API_KEY。不要把密钥放进插件仓库。"
        )
    body = build_chat_payload(messages, effort=effort, model=settings["model"])
    body["user_id"] = "klayout-" + (os.environ.get("AGENT_CHANNEL_USER_HASH") or "local")
    _log("request thinking=%s effort=%s max_tokens=%s" % (thinking, effort, body.get("max_tokens")))
    request = urllib.request.Request(
        _chat_url(settings["base_url"]),
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    try:
        response = urllib.request.urlopen(request, timeout=DEEPSEEK_TIMEOUT)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            detail = str(exc)
        if exc.code in (401, 403):
            raise RuntimeError("DeepSeek 密钥无效（HTTP %s）。检查密钥，不要写进仓库。" % exc.code) from exc
        raise RuntimeError("DeepSeek HTTP %s：%s" % (exc.code, detail)) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError("连不上 DeepSeek（%s）" % reason) from exc
    except TimeoutError as exc:
        raise RuntimeError("DeepSeek 超时（%ss）" % int(DEEPSEEK_TIMEOUT)) from exc
    buf = b""
    usage = None
    logged_keys = False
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
                if line.startswith(b"data:"):
                    line = line[5:].strip()
                if line == b"[DONE]":
                    if usage:
                        _log(
                            "usage hit=%s miss=%s out=%s"
                            % (
                                usage.get("prompt_cache_hit_tokens"),
                                usage.get("prompt_cache_miss_tokens"),
                                usage.get("completion_tokens"),
                            )
                        )
                    return
                try:
                    payload = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if payload.get("usage"):
                    usage = payload.get("usage")
                choices = payload.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                message = choices[0].get("message") or {}
                if thinking and not logged_keys:
                    logged_keys = True
                    _log(
                        "delta_keys=%s"
                        % ",".join(sorted(str(k) for k in list(delta.keys()) + list(message.keys())))
                    )
                thought = (
                    delta.get("reasoning_content")
                    or delta.get("reasoning")
                    or message.get("reasoning_content")
                    or ""
                )
                if isinstance(thought, dict):
                    thought = thought.get("content") or thought.get("text") or ""
                if thought:
                    yield ("thought", thought)
                piece = delta.get("content") or message.get("content") or ""
                if piece:
                    yield ("text", piece)
    finally:
        try:
            response.close()
        except Exception:
            pass


class DeepSeekAgent(StubAgent):
    def __init__(self) -> None:
        super().__init__()
        self._store = MemoryStore(os.environ.get("AGENT_CHANNEL_LAYOUT") or "")
        os.environ["AGENT_CHANNEL_USER_HASH"] = self._store.project_id
        self._last_user = ""
        self._last_thought = ""
        self._effort = thinking_effort()
        self._thinking = self._effort != "none"
        self._write_ok = False
        self._write_count = 0
        self._turn_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def _bind_layout(self, params: dict) -> None:
        path = layout_from_params(params)
        if path:
            self._store = self._store.rebind(path)
        os.environ["AGENT_CHANNEL_USER_HASH"] = self._store.project_id

    def _assemble_messages(self, user_text: str, extra_user: str = "") -> list:
        return self._store.assemble_messages(
            SYSTEM, user_text, extra_user, loop_mode=load_loop_mode()
        )

    def _remember(self, user: str, assistant: str, tool: str = "") -> None:
        if user:
            self._store.append("user", user)
        if tool:
            self._store.append("tool", tool, {"kind": "replicate"})
        if getattr(self, "_last_thought", ""):
            self._store.append("thought", self._last_thought)
        if assistant:
            self._store.append("assistant", assistant)

    def _stream_reply(self, messages: list, speak: bool = True) -> str:
        from memory_store import sanitize_text

        self._last_thought = ""
        parts = []
        thoughts = []
        effort = getattr(self, "_effort", None) or ("high" if getattr(self, "_thinking", False) else "none")
        for kind, piece in iter_chat_deepseek(messages, effort=effort):
            if not piece:
                continue
            if kind == "thought":
                safe = sanitize_text(piece, 4000)
                if safe:
                    thoughts.append(safe)
                    self._think(safe)
                continue
            parts.append(piece)
            if speak:
                self._say(piece)
        thought = "".join(thoughts).strip()
        if thought:
            self._last_thought = thought
        reply = "".join(parts).strip()
        if not reply:
            raise RuntimeError("DeepSeek 返回空内容")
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
            messages = self._assemble_messages(question, extra)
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
            messages = with_deepseek_image(
                self._assemble_messages(question, extra),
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
            messages = self._assemble_messages(question, extra)
        try:
            reply = self._stream_reply(messages)
        except Exception as exc:
            _log(str(exc))
            self._say(spoken)
            reply = spoken
        self._store.append("user", question)
        self._store.append("tool", spoken, {"kind": kind})
        if getattr(self, "_last_thought", ""):
            self._store.append("thought", self._last_thought)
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
                        "name": "klayout-deepseek-acp",
                        "title": "KLayout DeepSeek",
                        "version": "0.1.1",
                    },
                    "authMethods": [],
                },
            )
            return
        if method == "session/new":
            self._bind_params(params)
            self._bind_layout(params)
            self.session_id = "sess_ds_" + self._store.project_id
            _result(req_id, {"sessionId": self.session_id})
            return
        super().handle(msg)

    def _on_prompt(self, req_id: Any, params: dict) -> None:
        self._bind_layout(params)
        self._effort = thinking_effort(params)
        self._thinking = self._effort != "none"
        self._last_thought = ""
        self._write_ok = False
        self._write_count = 0
        self._turn_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        _log(
            "thinking=%s effort=%s param=%s effort_param=%s tools=on"
            % (self._thinking, self._effort, params.get("thinking"), params.get("reasoning_effort"))
        )
        prompt = params.get("prompt") or []
        text_parts = []
        for block in prompt:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(block.get("text") or "")
            elif isinstance(block, str):
                text_parts.append(block)
        text = "\n".join(text_parts).strip() or "请看我发的图。"
        self._last_user = text
        try:
            messages = self._assemble_messages(text)
            for item in params.get("attachments") or []:
                if not isinstance(item, dict) or item.get("kind") != "image":
                    continue
                url = file_to_data_url(str(item.get("path") or ""))
                if url:
                    messages = with_deepseek_image(messages, url)
                    break
            reply = self._agent_loop(messages)
            if int(getattr(self, "_write_count", 0) or 0) > 0:
                self._last_draw_writes = int(self._write_count)
        except Exception as exc:
            _log(str(exc))
            self._say(str(exc))
            if text:
                self._store.append("user", text)
                self._store.append("assistant", str(exc))
            self._emit_usage()
            _result(req_id, {"stopReason": "end_turn"})
            return
        self._store.append("user", text)
        if getattr(self, "_last_thought", ""):
            self._store.append("thought", self._last_thought)
        self._store.append("assistant", reply or "")
        _result(req_id, {"stopReason": "end_turn"})

    def _add_usage(self, usage) -> None:
        piece = _usage_from_api(usage)
        bag = getattr(self, "_turn_usage", None)
        if not isinstance(bag, dict):
            bag = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            self._turn_usage = bag
        bag["prompt_tokens"] = int(bag.get("prompt_tokens") or 0) + int(piece.get("prompt_tokens") or 0)
        bag["completion_tokens"] = int(bag.get("completion_tokens") or 0) + int(
            piece.get("completion_tokens") or 0
        )
        bag["total_tokens"] = int(bag.get("total_tokens") or 0) + int(piece.get("total_tokens") or 0)

    def _emit_usage(self) -> None:
        bag = getattr(self, "_turn_usage", None) or {}
        used = int(bag.get("total_tokens") or 0)
        if used <= 0:
            return
        self._update(
            {
                "sessionUpdate": "usage_update",
                "usedTokens": used,
                "promptTokens": int(bag.get("prompt_tokens") or 0),
                "completionTokens": int(bag.get("completion_tokens") or 0),
            }
        )

    def _agent_loop(self, messages: list) -> str:
        spoken_bits = []
        for _round in range(MAX_TOOL_ROUNDS):
            if getattr(self, "_cancelled", False):
                break
            turn = complete_chat_deepseek(messages, effort=self._effort)
            self._add_usage(turn.get("usage"))
            reasoning = (turn.get("reasoning") or "").strip()
            if reasoning:
                self._think(reasoning)
                self._last_thought = (self._last_thought or "") + reasoning
            content = (turn.get("content") or "").strip()
            calls = turn.get("tool_calls") or []
            if not calls:
                if content:
                    self._say(content)
                    spoken_bits.append(content)
                break
            assistant = {"role": "assistant", "content": content or None, "tool_calls": calls}
            if reasoning:
                assistant["reasoning_content"] = reasoning
            messages.append(assistant)
            if content:
                self._say(content)
                spoken_bits.append(content)
            pending_shot = ""
            for call in calls:
                spoken, shot = self._run_model_tool(call)
                spoken_bits.append(spoken)
                fn = (call.get("function") or {}) if isinstance(call, dict) else {}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or ""),
                        "content": spoken,
                    }
                )
                if shot:
                    pending_shot = shot
            if pending_shot:
                messages.append({"role": "user", "content": "（工具刚截的视口，按它继续）"})
                messages = with_deepseek_image(messages, pending_shot)
        else:
            extra = "工具轮次用完了。已做的步骤见上方，可撤销。"
            self._say(extra)
            spoken_bits.append(extra)
        self._emit_usage()
        return "\n".join(bit for bit in spoken_bits if bit).strip() or "已结束这一轮。"

    def _parse_tool_args(self, call: dict) -> dict:
        fn = call.get("function") if isinstance(call.get("function"), dict) else {}
        raw = fn.get("arguments") or "{}"
        if isinstance(raw, dict):
            return raw
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _layout_ctx(self):
        info = call_klink("layout.info", {"verbosity": "summary"}) or {}
        cell = str(info.get("cell") or "")
        try:
            dbu = float(info.get("dbu") or 0.001)
        except (TypeError, ValueError):
            dbu = 0.001
        if dbu <= 0:
            dbu = 0.001
        return cell, dbu, info

    def _draw_geom_ctx(self):
        card = getattr(self, "_job_card", None)
        child_bbox = getattr(self, "_child_local_bbox_um", None)
        origin = getattr(self, "_place_origin_um", None)
        array = getattr(self, "_place_array", None)
        margin = getattr(self, "_aux_margin_um", None)
        if child_bbox is None:
            child_bbox = _card_get(card, "child_local_bbox_um")
        if origin is None:
            origin = _card_get(card, "origin_um")
        if array is None:
            array = _card_get(card, "array")
        if margin is None:
            aux = _card_get(card, "aux_geom")
            margin = _card_get(aux, "margin_um") if aux is not None else None
        return child_bbox, origin, array, margin

    def _boxes_um_for_draw(self, args: dict) -> Optional[list]:
        card = getattr(self, "_job_card", None)
        aux = _card_get(card, "aux_geom")
        injected = _card_get(aux, "boxes_um") if aux is not None else None
        parsed = _parse_boxes_um(injected)
        if parsed:
            return parsed
        return _parse_boxes_um(args.get("boxes_um"))

    def _reject_fake_pads(self, boxes: list) -> str:
        child_bbox, origin, array, margin = self._draw_geom_ctx()
        return fake_pad_reason(
            boxes,
            child_local_bbox=child_bbox,
            origin_um=origin,
            array=array,
            margin_um=margin,
        )

    def _run_model_tool(self, call: dict):
        fn = call.get("function") if isinstance(call.get("function"), dict) else {}
        name = str(fn.get("name") or "")
        args = self._parse_tool_args(call)
        if is_banned(name):
            spoken = (
                "禁止调用 %s。Agent 不暴露 insert_many / insert_text / cell.create / exec.python。"
                "画多个矩形请用 insert_boxes；放置已有单元请用 insert_instance。"
                % name
            )
            call_id = str(call.get("id") or ("call_%s" % name))
            self._update(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": call_id,
                    "title": name,
                    "name": name,
                    "kind": "read",
                    "status": "failed",
                    "rawInput": {"method": name, "params": args},
                }
            )
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""
        kind = TOOL_KIND.get(name) or "info"
        title = TOOL_TITLE.get(name, name)
        call_id = str(call.get("id") or ("call_%s" % name))
        spec = {
            "title": title,
            "name": "klink.%s" % name,
            "kind": "edit" if kind in WRITE_KINDS or kind == "undo" else "read",
            "method": name,
            "params": args,
        }
        self._update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "title": title,
                "name": spec["name"],
                "kind": spec["kind"],
                "status": "pending",
                "rawInput": {"method": name, "params": {k: v for k, v in args.items() if k != "data_url"}},
            }
        )
        option = "allow-once"
        write = kind in WRITE_KINDS
        if write and kind != "save_gds" and self._write_ok:
            option = "allow-once"
        else:
            option = self._gate(call_id, spec, kind)
        if option == "denied":
            from access_policy import deny_message

            spoken = deny_message(kind)
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""
        if option not in ("allow-once", "allow-always"):
            spoken = "已取消，版图未改。"
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""
        if write and kind != "save_gds":
            self._write_ok = True
        self._update({"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "in_progress"})
        try:
            spoken, shot = self._exec_model_tool(name, args, kind)
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, shot
        except Exception as exc:
            spoken = "工具失败：%s" % exc
            _log(str(exc))
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""

    def _exec_model_tool(self, name: str, args: dict, kind: str):
        if is_banned(name):
            return (
                "禁止调用 %s。Agent 不暴露 insert_many / insert_text / cell.create / exec.python。"
                "画多个矩形请用 insert_boxes；放置已有单元请用 insert_instance。"
                % name
            ), ""
        if name == "layout_info":
            result = call_klink("layout.info", {"verbosity": "normal"})
            return summarize_layout_info(result), ""
        if name == "viewport":
            result = call_klink("view.viewport", {}) or {}
            box = result.get("bbox_um")
            return (
                "当前视口 bbox_um=%s，像素 %sx%s。"
                % (box, result.get("width_px"), result.get("height_px")),
                "",
            )
        if name == "screenshot":
            viewport = call_klink("view.viewport", {}) or {}
            shot = call_klink("view.screenshot", screenshot_params(viewport), timeout=40.0) or {}
            return summarize_screenshot(shot), str(shot.get("data_url") or "")
        if name == "selection_get":
            raw = call_klink("selection.get", {"limit": 80})
            return summarize_selection(raw), ""
        if name == "zoom_fit":
            call_klink("view.zoom_fit", {})
            return "已经把视口缩放到整张版图。", ""
        if name == "zoom_selection":
            from klink_bridge import selection_union_bbox_dbu

            sel = call_klink("selection.get", {"limit": 80})
            bbox = selection_union_bbox_dbu(sel)
            if not bbox:
                return "当前没有选中对象，没有缩放。", ""
            call_klink("view.zoom_box", {"bbox_dbu": bbox})
            return "已把视口缩放到当前选中。", ""
        if name == "highlight_box":
            box = args.get("bbox_um")
            if not (isinstance(box, list) and len(box) == 4):
                viewport = call_klink("view.viewport", {}) or {}
                box = viewport.get("bbox_um")
            if not box:
                return "没有可高亮的范围。", ""
            call_klink(
                "view.highlight",
                {"boxes_um": [box], "color": "#2F6FED", "line_width": 3, "halo": True, "expire_s": 12},
            )
            return "已画临时高亮框，不写入 GDS。", ""
        if name == "insert_box":
            if self._write_count >= MAX_WRITES:
                return "本轮写入已达上限。", ""
            box = _as_box4(args.get("bbox_um"))
            if box is None:
                return "insert_box 需要 bbox_um=[left,bottom,right,top]。", ""
            refused = self._reject_fake_pads([box])
            if refused:
                return refused, ""
            layer = int(args.get("layer") if args.get("layer") is not None else 2)
            datatype = int(args.get("datatype") if args.get("datatype") is not None else 0)
            info = call_klink("layout.info", {"verbosity": "summary"}) or {}
            params = {
                "cell": str(info.get("cell") or ""),
                "layer": layer,
                "datatype": datatype,
                "bbox_um": box,
            }
            result = call_klink("shape.insert_box", params)
            self._write_count += 1
            try:
                call_klink(
                    "view.highlight",
                    {"boxes_um": [params["bbox_um"]], "color": "#C2410C", "line_width": 2, "halo": True, "expire_s": 12},
                )
            except Exception:
                pass
            plan = {"layer": layer, "datatype": datatype, "params": params}
            return summarize_draw("draw_box", plan, result), ""
        if name == "insert_boxes":
            boxes = self._boxes_um_for_draw(args)
            if not boxes:
                return "insert_boxes 需要 boxes_um，每项 [left,bottom,right,top]。", ""
            n = len(boxes)
            if self._write_count + n > MAX_WRITES:
                return "本轮写入已达上限。", ""
            refused = self._reject_fake_pads(boxes)
            if refused:
                return refused, ""
            layer = int(args.get("layer") if args.get("layer") is not None else 2)
            datatype = int(args.get("datatype") if args.get("datatype") is not None else 0)
            card = getattr(self, "_job_card", None)
            aux = _card_get(card, "aux_geom")
            aux_layer = _card_get(aux, "layer") if aux is not None else None
            if isinstance(aux_layer, (list, tuple)) and len(aux_layer) >= 2:
                try:
                    layer = int(aux_layer[0])
                    datatype = int(aux_layer[1])
                except (TypeError, ValueError):
                    pass
            info = call_klink("layout.info", {"verbosity": "summary"}) or {}
            params = {
                "cell": str(info.get("cell") or ""),
                "layer": layer,
                "datatype": datatype,
                "boxes_um": boxes,
            }
            result = call_klink("shape.insert_boxes", params)
            self._write_count += n
            try:
                call_klink(
                    "view.highlight",
                    {"boxes_um": boxes, "color": "#C2410C", "line_width": 2, "halo": True, "expire_s": 12},
                )
            except Exception:
                pass
            cell = (result or {}).get("cell") if isinstance(result, dict) else None
            cell = cell or params["cell"] or "当前单元"
            spoken = (
                "已在 %s 的 %s/%s 写入 %s 个矩形（一批一次事务）。可用撤销撤回。没有保存到磁盘。"
                % (cell, layer, datatype, n)
            )
            return spoken, ""
        if name == "insert_polygon":
            if self._write_count >= MAX_WRITES:
                return "本轮写入已达上限。", ""
            pts = args.get("points_um")
            if not (isinstance(pts, list) and len(pts) >= 3):
                return "insert_polygon 需要至少 3 个 points_um。", ""
            layer = int(args.get("layer") if args.get("layer") is not None else 2)
            datatype = int(args.get("datatype") if args.get("datatype") is not None else 0)
            info = call_klink("layout.info", {"verbosity": "summary"}) or {}
            points = [[float(p[0]), float(p[1])] for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            params = {
                "cell": str(info.get("cell") or ""),
                "layer": layer,
                "datatype": datatype,
                "points_um": points,
            }
            result = call_klink("shape.insert_polygon", params)
            self._write_count += 1
            plan = {"layer": layer, "datatype": datatype, "params": params}
            return summarize_draw("draw_polygon", plan, result), ""
        if name == "undo":
            raw_times = args.get("times")
            if raw_times is None:
                times = resolve_undo_times(self._last_user or "", getattr(self, "_last_draw_writes", 0))
            else:
                times = int(raw_times or 1)
            results = run_undos(times)
            from klink_bridge import summarize_undo

            done = sum(
                1
                for item in results
                if "没有可撤销" not in summarize_undo(item if isinstance(item, dict) else {})
            )
            self._last_draw_writes = max(0, int(getattr(self, "_last_draw_writes", 0) or 0) - done)
            return summarize_undos(results, times), ""
        if name == "save_gds":
            info = call_klink("layout.info", {"verbosity": "summary"}) or {}
            path = str(info.get("file") or "")
            if not path:
                return "当前版图还没有文件路径，无法保存。", ""
            call_klink("layout.save_file", {"path": path})
            return "已保存当前版图到磁盘。", ""
        if name == "read_project":
            _payload, spoken = inspect_project(self._layout_path, self._last_user or "")
            return spoken, ""
        if name == "web_search":
            query = str(args.get("query") or "")[:80]
            if not query:
                return "没有搜索词。", ""
            hits = search_web(query)
            return format_hits(query, hits), ""
        if name == "cell_list":
            _cell, dbu, _info = self._layout_ctx()
            params = {"with_bbox": True, "limit": 200}
            prefix = str(args.get("name_prefix") or "").strip()
            if prefix:
                params["name_prefix"] = prefix
            if args.get("top_only"):
                params["top_only"] = True
            raw = call_klink("cell.list", params) or {}
            return summarize_cells(raw, dbu), ""
        if name == "instance_query":
            cell, dbu, _info = self._layout_ctx()
            parent = str(args.get("parent") or cell or "").strip()
            if not parent:
                return "instance_query 需要 parent 单元名。", ""
            params = {"parent": parent, "limit": 200}
            child = str(args.get("child") or "").strip()
            if child:
                params["child"] = child
            box = _as_box4(args.get("bbox_um"))
            if box:
                params["bbox_um"] = box
            raw = call_klink("instance.query", params) or {}
            return summarize_instances(raw, dbu), ""
        if name == "shape_summary":
            cell, dbu, _info = self._layout_ctx()
            target = str(args.get("cell") or cell or "").strip()
            if not target:
                return "shape_summary 需要 cell 单元名。", ""
            params = {"cell": target, "limit": 80}
            box = _as_box4(args.get("bbox_um"))
            if box:
                params["bbox_dbu"] = bbox_um_to_dbu(box, dbu)
            layers = args.get("layers")
            if isinstance(layers, list) and layers:
                params["layers"] = layers
            raw = call_klink("shape.query", params) or {}
            return summarize_shape_query(raw, dbu), ""
        if name == "zoom_box":
            box = _as_box4(args.get("bbox_um"))
            if not box:
                return "zoom_box 需要 bbox_um=[left,bottom,right,top]。", ""
            call_klink("view.zoom_box", {"bbox_um": box})
            return "已把视口缩放到 bbox_um=%s。" % box, ""
        if name == "select_box":
            cell, _dbu, _info = self._layout_ctx()
            target = str(args.get("cell") or cell or "").strip()
            box = _as_box4(args.get("bbox_um"))
            if not target:
                return "select_box 需要 cell 单元名。", ""
            if not box:
                return "select_box 需要 bbox_um=[left,bottom,right,top]。", ""
            include = args.get("include_instances")
            if include is None:
                include = True
            call_klink(
                "selection.set_box",
                {
                    "cell": target,
                    "bbox_um": box,
                    "include_instances": bool(include),
                },
            )
            raw = call_klink("selection.get", {"limit": 80})
            return summarize_selection(raw), ""
        if name == "insert_instance":
            if self._write_count >= MAX_WRITES:
                return "本轮写入已达上限。", ""
            cell, _dbu, _info = self._layout_ctx()
            child = str(args.get("child") or "").strip()
            pos = _as_xy(args.get("position_um"))
            if not child:
                return "insert_instance 需要 child 单元名。先 cell_list 核对。", ""
            if not pos:
                return "insert_instance 需要 position_um=[x,y]。", ""
            params = {
                "parent": str(args.get("parent") or cell or "").strip(),
                "child": child,
                "position_um": pos,
            }
            if not params["parent"]:
                return "insert_instance 需要 parent 单元名。", ""
            if args.get("rotation") is not None:
                try:
                    params["rotation"] = float(args.get("rotation"))
                except (TypeError, ValueError):
                    pass
            if args.get("mirror"):
                params["mirror"] = True
            if isinstance(args.get("array"), dict):
                params["array"] = args.get("array")
            result = call_klink("instance.insert", params) or {}
            self._write_count += 1
            box = result.get("bbox_dbu")
            return (
                "已放置单元 %s 到 %s，pos_um=%s，bbox_dbu=%s。可撤销。"
                % (result.get("child") or child, result.get("parent") or params["parent"], pos, box)
            ), ""
        if name == "transform_shapes":
            if self._write_count >= MAX_WRITES:
                return "本轮写入已达上限。", ""
            cell, _dbu, _info = self._layout_ctx()
            target = str(args.get("cell") or cell or "").strip()
            move = _as_xy(args.get("move_um"))
            if not target:
                return "transform_shapes 需要 cell 单元名。", ""
            params = {"cell": target}
            if move:
                params["move_um"] = move
            if args.get("rotation") is not None:
                try:
                    params["rotation"] = float(args.get("rotation"))
                except (TypeError, ValueError):
                    pass
            if args.get("mirror"):
                params["mirror"] = True
            layers = args.get("layers")
            if isinstance(layers, list) and layers:
                params["layers"] = layers
            box = _as_box4(args.get("bbox_um"))
            if box:
                params["bbox_um"] = box
            if "move_um" not in params and "rotation" not in params and not params.get("mirror"):
                return "transform_shapes 需要 move_um 或 rotation 或 mirror。", ""
            if "layers" not in params and "bbox_um" not in params:
                return "transform_shapes 需要 layers 或 bbox_um，避免改到整张单元。", ""
            result = call_klink("shape.transform", params) or {}
            self._write_count += 1
            return (
                "已变换 %s 个图形，bbox_um=%s。可撤销。"
                % (result.get("transformed"), result.get("bbox_um"))
            ), ""
        if name == "transform_instances":
            if self._write_count >= MAX_WRITES:
                return "本轮写入已达上限。", ""
            cell, _dbu, _info = self._layout_ctx()
            parent = str(args.get("parent") or cell or "").strip()
            move = _as_xy(args.get("move_um"))
            if not parent:
                return "transform_instances 需要 parent 单元名。", ""
            params = {"parent": parent}
            if move:
                params["move_um"] = move
            if args.get("rotation") is not None:
                try:
                    params["rotation"] = float(args.get("rotation"))
                except (TypeError, ValueError):
                    pass
            if args.get("mirror"):
                params["mirror"] = True
            child = str(args.get("child") or "").strip()
            if child:
                params["child"] = child
            box = _as_box4(args.get("bbox_um"))
            if box:
                params["bbox_um"] = box
            if "move_um" not in params and "rotation" not in params and not params.get("mirror"):
                return "transform_instances 需要 move_um 或 rotation 或 mirror。", ""
            if "child" not in params and "bbox_um" not in params:
                return "transform_instances 需要 child 或 bbox_um。", ""
            result = call_klink("instance.transform", params) or {}
            self._write_count += 1
            return (
                "已变换 %s 个子实例，bbox_um=%s。可撤销。"
                % (result.get("transformed"), result.get("bbox_um"))
            ), ""
        return "未知工具 %s。" % name, ""


def main() -> None:
    settings = load_deepseek_settings()
    agent = DeepSeekAgent()
    _log(
        "ready on stdio model=%s layout=%s project=%s key=%s"
        % (
            settings.get("model"),
            agent._store.layout_path,
            agent._store.project_id,
            "yes" if settings.get("api_key") else "no",
        )
    )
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
