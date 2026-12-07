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
    recall_name_reply,
)
from klink_bridge import (
    bbox_um_to_dbu,
    call_klink,
    file_to_data_url,
    parse_industrial_brief,
    parse_typed_polygon,
    plan_draw,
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
            "name": "insert_box",
            "description": "在当前单元写入单个矩形，µm。多个框请用 insert_boxes。",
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
            "description": "撤销写入。times 是撤销事务步数（insert_boxes 一批=1，insert_box=1），不是矩形个数。用户说这次/刚才/这批时不要把 times 设成框数。",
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
HOT_INTENTS = frozenset({"place", "replicate", "draw"})
V2_GLOBAL_CAP = 8
V2_STAGE_CAPS = {
    "card": 1,
    "inspect_hot": 1,
    "inspect": 4,
    "chat": 3,
    "place": 2,
    "draw": 2,
}
_FAKE_PAD_LO = 0.5
_FAKE_PAD_HI = 2.0
_FAKE_PAD_MARGIN_UM = 50.0

SUBMIT_JOB_CARD_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_job_card",
        "description": (
            "提交作业卡。只填 intent/child/origin_policy/pitch_source/array.nb/aux 规则。"
            "不要填 origin_um/pitch_um/boxes_um。"
        ),
        "parameters": {
            "type": "object",
            "required": ["intent", "purpose"],
            "properties": {
                "intent": {"type": "string"},
                "purpose": {"type": "string"},
                "child": {"type": "string"},
                "origin_policy": {"type": "string"},
                "pitch_source": {"type": "string"},
                "need_vision": {"type": "boolean"},
                "aux_geom": {"type": "object"},
                "array": {
                    "type": "object",
                    "properties": {
                        "na": {"type": "integer", "minimum": 1},
                        "nb": {"type": "integer", "minimum": 1},
                    },
                },
            },
        },
    },
}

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
    "submit_job_card": "提交作业卡",
}

MAX_TOOL_ROUNDS = 24
MAX_WRITES = 64
_FAKE_TOOLS_USED = False


def _agent_loop_mode() -> str:
    from access_policy import load_loop_mode

    profile = (os.environ.get("AGENT_CHANNEL_API_PROFILE") or "deepseek").strip() or "deepseek"
    return load_loop_mode(profile=profile)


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


def _layout_counts(info, cells) -> tuple:
    n_cells = None
    if isinstance(cells, dict):
        raw = cells.get("total")
        if raw is not None:
            try:
                n_cells = int(raw)
            except (TypeError, ValueError):
                n_cells = None
        if n_cells is None:
            rows = cells.get("cells")
            if isinstance(rows, list):
                n_cells = len(rows)
    layers = []
    for ly in (info.get("layers") or []) if isinstance(info, dict) else []:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            layers.append("%s/%s" % (ly.get("layer"), ly.get("datatype", 0)))
        elif ly is not None:
            layers.append(str(ly))
    return n_cells, layers


def fake_pad_reason(
    boxes,
    child_local_bbox=None,
    origin_um=None,
    array=None,
    margin_um=None,
) -> str:
    """Reject DUT-sized boxes drawn over the planned array slot. Unknown child bbox skips."""
    child = _as_box4(child_local_bbox)
    if child is None:
        return ""
    cl, cb, cr, ct = child
    child_area = max(0.0, cr - cl) * max(0.0, ct - cb)
    if child_area <= 0:
        return ""
    origin = _as_xy(origin_um)
    if origin is None:
        return ""
    get = array.get if isinstance(array, dict) else (lambda k, d=None: getattr(array, k, d) if array is not None else d)
    try:
        na = max(1, int(get("na") or 1))
        nb = max(1, int(get("nb") or 1))
    except (TypeError, ValueError):
        na, nb = 1, 1
    a_um = _as_xy(get("a_um")) or [0.0, 0.0]
    b_um = _as_xy(get("b_um")) or [0.0, 0.0]
    try:
        margin = _FAKE_PAD_MARGIN_UM if margin_um is None else float(margin_um)
    except (TypeError, ValueError):
        margin = _FAKE_PAD_MARGIN_UM
    ox, oy = origin
    xs: list = []
    ys: list = []
    for j in range(na):
        for i in range(nb):
            dx = j * a_um[0] + i * b_um[0]
            dy = j * a_um[1] + i * b_um[1]
            xs.extend([ox + dx + cl, ox + dx + cr])
            ys.extend([oy + dy + cb, oy + dy + ct])
    rl, rb, rr, rt = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    for box in boxes or []:
        target = _as_box4(box)
        if target is None:
            continue
        ratio = (max(0.0, target[2] - target[0]) * max(0.0, target[3] - target[1])) / child_area
        if ratio < _FAKE_PAD_LO or ratio > _FAKE_PAD_HI:
            continue
        cx = (target[0] + target[2]) / 2.0
        cy = (target[1] + target[3]) / 2.0
        if rl <= cx <= rr and rb <= cy <= rt:
            return (
                "拒绝手画已有单元：该矩形面积接近 child 局部 bbox，且中心落在预计放置区。"
                "请用 insert_instance 放置已有单元，不要用 insert_box 冒充焊盘。"
            )
    return ""


def strip_reasoning(messages: list) -> list:
    """Drop reasoning_content so it is not sent on the next complete."""
    out = []
    for item in messages:
        if not isinstance(item, dict):
            out.append(item)
            continue
        if "reasoning_content" not in item and "reasoning" not in item:
            out.append(item)
            continue
        cleaned = dict(item)
        cleaned.pop("reasoning_content", None)
        cleaned.pop("reasoning", None)
        out.append(cleaned)
    return out


def _tool_names(tools) -> str:
    names = []
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        names.append(str(fn.get("name") or ""))
    return ",".join(names)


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
    tool_choice: Any = None,
) -> dict:
    """Chat Completions body. reasoning_effort is DeepSeek official low/high/max."""
    effort = normalize_effort(effort)
    thinking = effort != "none"
    body = {
        "model": model,
        "messages": strip_reasoning(messages),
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
        body["tool_choice"] = tool_choice if tool_choice is not None else "auto"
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


def complete_chat_deepseek(
    messages: list,
    effort: str = "none",
    tools: Optional[list] = None,
    tool_choice: Any = None,
) -> dict:
    """One non-stream Chat Completions turn. May return tool_calls."""
    effort = normalize_effort(effort)
    if tools is None:
        tools = KLAYOUT_TOOLS
    _log(
        "complete thinking=%s effort=%s tools=%s names=%s"
        % (effort != "none", effort, len(tools or []), _tool_names(tools))
    )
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
        tools=tools,
        stream=False,
        tool_choice=tool_choice,
    )
    body["user_id"] = "klayout-" + (os.environ.get("AGENT_CHANNEL_USER_HASH") or "local")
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
        self._write_txn_count = 0
        self._this_turn_writes = []
        self._n_cells_before = None
        self._layers_before = None
        self._existing_bbox_um = None
        self._saved_this_turn = False
        self._turn_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self._reflect_tokens = 0
        self._turn_tool_names = []
        self._stage = ""
        self._job_card = None
        self._card_ready = False
        self._placed = False
        self._ask_rejected = False
        self._aux_box_index = 0
        self._child_local_bbox = None
        self._tool_rounds = 0
        self._screenshots = 0
        self._capsule_exact = False
        self._last_selection = None

    def _bind_layout(self, params: dict) -> None:
        path = layout_from_params(params)
        if path:
            self._store = self._store.rebind(path)
        os.environ["AGENT_CHANNEL_USER_HASH"] = self._store.project_id

    def _assemble_messages(self, user_text: str, extra_user: str = "") -> list:
        return self._store.assemble_messages(
            SYSTEM, user_text, extra_user, loop_mode=_agent_loop_mode()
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
        self._write_txn_count = 0
        self._this_turn_writes = []
        self._n_cells_before = None
        self._layers_before = None
        self._existing_bbox_um = None
        self._saved_this_turn = False
        self._tool_rounds = 0
        self._screenshots = 0
        self._stage = ""
        self._job_card = None
        self._card_ready = False
        self._child_local_bbox = None
        self._aux_box_index = 0
        self._placed = False
        self._ask_rejected = False
        self._capsule_exact = False
        self._last_selection = None
        self._turn_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self._reflect_tokens = 0
        self._turn_tool_names = []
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
            if int(getattr(self, "_write_txn_count", 0) or 0) > 0:
                self._last_draw_writes = int(self._write_txn_count)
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
        rounds = int(getattr(self, "_tool_rounds", 0) or 0)
        shots = int(getattr(self, "_screenshots", 0) or 0)
        reflect = int(getattr(self, "_reflect_tokens", 0) or 0)
        if used <= 0 and rounds <= 0 and shots <= 0 and reflect <= 0:
            return
        payload = {
            "sessionUpdate": "usage_update",
            "usedTokens": used,
            "promptTokens": int(bag.get("prompt_tokens") or 0),
            "completionTokens": int(bag.get("completion_tokens") or 0),
            "toolRounds": rounds,
            "screenshots": shots,
        }
        if reflect:
            payload["reflectTokens"] = reflect
        self._update(payload)

    def _complete_turn(self, messages: list, tools=None, tool_choice=None) -> dict:
        turn = complete_chat_deepseek(
            strip_reasoning(messages),
            effort=self._effort,
            tools=tools,
            tool_choice=tool_choice,
        )
        self._tool_rounds = int(getattr(self, "_tool_rounds", 0) or 0) + 1
        self._add_usage(turn.get("usage"))
        reasoning = (turn.get("reasoning") or "").strip()
        if reasoning:
            self._think(reasoning)
            self._last_thought = (self._last_thought or "") + reasoning
        return turn

    def _try_craft_howto(self, messages, spoken_bits=None) -> Optional[str]:
        from craft import dispatch
        from job_card import ACCEPT_LAST_CHIP, SAVE_CHIP, SEE_CHIP, parse_typed_place, resolve_capsule

        name = self._user_prompt_text(messages)
        if (
            name in (ACCEPT_LAST_CHIP, SAVE_CHIP, SEE_CHIP)
            or resolve_capsule(name)
            or parse_typed_polygon(name)
            or parse_typed_place(name)
        ):
            return None
        hit = dispatch(name)
        if hit is None:
            return None
        self._say(hit.spoken)
        if spoken_bits is not None:
            spoken_bits.append(hit.spoken)
        self._stage = "done"
        self._capsule_exact = True
        return hit.spoken

    def _agent_loop(self, messages: list) -> str:
        if _agent_loop_mode() == "v2":
            return self._agent_loop_v2(messages)
        howto = self._try_craft_howto(messages)
        if howto:
            self._emit_usage()
            return howto
        parsed_poly = parse_typed_polygon(self._user_prompt_text(messages))
        if parsed_poly:
            spoken = self._flush_plan_polygon(parsed_poly)
            if spoken:
                self._say(spoken)
            self._emit_usage()
            return spoken or "已结束这一轮。"
        brief = parse_industrial_brief(self._user_prompt_text(messages))
        if brief and brief.get("ok"):
            spoken = self._flush_industrial_brief(brief)
            if spoken:
                self._say(spoken)
            self._emit_usage()
            return spoken or "已结束这一轮。"
        spoken_bits = []
        if self._try_see_chip(messages, spoken_bits):
            self._emit_usage()
            return "\n".join(bit for bit in spoken_bits if bit).strip() or "已结束这一轮。"
        for _round in range(MAX_TOOL_ROUNDS):
            if getattr(self, "_cancelled", False):
                break
            turn = self._complete_turn(messages)
            content = (turn.get("content") or "").strip()
            calls = turn.get("tool_calls") or []
            if not calls:
                if content:
                    self._say(content)
                    spoken_bits.append(content)
                break
            assistant = {"role": "assistant", "content": content or None, "tool_calls": calls}
            messages.append(assistant)
            if content:
                self._say(content)
                spoken_bits.append(content)
            pending_shot = ""
            for call in calls:
                spoken, shot = self._run_model_tool(call)
                spoken_bits.append(spoken)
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

    def _agent_loop_v2(self, messages: list) -> str:
        from aci import tools_for

        spoken_bits = []
        self._stage = "card"
        self._tool_rounds = int(getattr(self, "_tool_rounds", 0) or 0)
        self._capsule_exact = False
        stage_used = {"card": 0, "inspect": 0, "place": 0, "draw": 0}

        def finish(reason: str = "") -> str:
            if reason:
                self._say(reason)
                spoken_bits.append(reason)
            self._emit_usage()
            return "\n".join(bit for bit in spoken_bits if bit).strip() or "已结束这一轮。"

        def intent_of() -> str:
            card = getattr(self, "_job_card", None)
            return str(getattr(card, "intent", "") or "") if card is not None else ""

        def over_global() -> bool:
            return intent_of() in HOT_INTENTS and int(getattr(self, "_tool_rounds", 0) or 0) >= V2_GLOBAL_CAP

        def append_calls(content: str, calls: list) -> None:
            messages.append({"role": "assistant", "content": content or None, "tool_calls": calls})
            if content:
                self._say(content)
                spoken_bits.append(content)

        def run_calls(calls: list, allow_names=None) -> str:
            pending_shot = ""
            for call in calls:
                fn = (call.get("function") or {}) if isinstance(call, dict) else {}
                name = str(fn.get("name") or "")
                if allow_names is not None and name not in allow_names:
                    spoken = "当前阶段请先提交作业卡 submit_job_card。"
                else:
                    spoken, shot = self._run_model_tool(call)
                    if shot:
                        pending_shot = shot
                spoken_bits.append(spoken)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or ""),
                        "content": spoken,
                    }
                )
            if pending_shot:
                messages.append({"role": "user", "content": "（工具刚截的视口，按它继续）"})
                messages[:] = with_deepseek_image(messages, pending_shot)
            return pending_shot

        while self._stage not in ("done", "aborted") and not getattr(self, "_cancelled", False):
            if self._stage == "check":
                spoken = self._run_layout_check()
                if spoken:
                    self._say(spoken)
                    spoken_bits.append(spoken)
                self._reflect_once(spoken)
                break
            if over_global():
                self._stage = "aborted"
                return finish("已达工具轮次上限，停止。已做：" + ("；".join(spoken_bits) or "尚无步骤"))

            if self._stage == "card":
                if self._try_exact_capsule(messages, spoken_bits):
                    if self._stage == "aborted":
                        if spoken_bits:
                            self._say(spoken_bits[-1])
                        return finish()
                    continue
                if self._try_craft_howto(messages, spoken_bits):
                    return finish()
                turn = self._complete_turn(
                    messages,
                    tools=[SUBMIT_JOB_CARD_TOOL],
                    tool_choice={"type": "function", "function": {"name": "submit_job_card"}},
                )
                stage_used["card"] += 1
                content = (turn.get("content") or "").strip()
                calls = turn.get("tool_calls") or []
                if not calls:
                    if content:
                        self._say(content)
                        spoken_bits.append(content)
                    self._stage = "done"
                    break
                append_calls(content, calls)
                run_calls(calls, allow_names={"submit_job_card"})
                if self._stage == "aborted":
                    if spoken_bits:
                        self._say(spoken_bits[-1])
                    return finish()
                if getattr(self, "_card_ready", False) and intent_of() in HOT_INTENTS:
                    self._advance_after_inspect()
                else:
                    self._stage = "inspect"
                continue

            if self._stage == "inspect":
                intent = intent_of()
                if intent == "chat":
                    cap = V2_STAGE_CAPS["chat"]
                    tools = tools_for("chat", self._job_card)
                elif intent in HOT_INTENTS and getattr(self, "_card_ready", False):
                    cap = V2_STAGE_CAPS["inspect_hot"]
                    tools = tools_for("inspect", self._job_card)
                else:
                    cap = V2_STAGE_CAPS["inspect"]
                    tools = list(tools_for("inspect", self._job_card))
                    if not getattr(self, "_card_ready", False):
                        tools = tools + [SUBMIT_JOB_CARD_TOOL]
                turn = self._complete_turn(messages, tools=tools)
                stage_used["inspect"] += 1
                content = (turn.get("content") or "").strip()
                calls = turn.get("tool_calls") or []
                if calls:
                    append_calls(content, calls)
                    run_calls(calls)
                    if getattr(self, "_stage", "") == "aborted":
                        if spoken_bits:
                            self._say(spoken_bits[-1])
                        return finish()
                elif content:
                    self._say(content)
                    spoken_bits.append(content)
                if not calls or stage_used["inspect"] >= cap:
                    self._advance_after_inspect()
                continue

            if self._stage == "place":
                if getattr(self, "_card_ready", False) and not getattr(self, "_placed", False):
                    spoken = self._flush_place()
                    if spoken:
                        self._say(spoken)
                        spoken_bits.append(spoken)
                    if getattr(self, "_ask_rejected", False) and not self._placed:
                        self._stage = "aborted"
                        return finish("已取消，版图未改。")
                    card = self._job_card
                    if self._placed:
                        self._stage = "draw" if (card is not None and card.aux_geom) else "check"
                        continue
                    self._stage = "aborted"
                    return finish("放置未完成。已做：" + ("；".join(spoken_bits) or "尚无步骤"))
                if stage_used["place"] >= V2_STAGE_CAPS["place"]:
                    if self._placed:
                        card = self._job_card
                        self._stage = "draw" if (card is not None and card.aux_geom) else "check"
                        continue
                    self._stage = "aborted"
                    return finish("放置未完成。已做：" + ("；".join(spoken_bits) or "尚无步骤"))
                turn = self._complete_turn(messages, tools=tools_for("place", self._job_card))
                stage_used["place"] += 1
                content = (turn.get("content") or "").strip()
                calls = turn.get("tool_calls") or []
                if calls:
                    append_calls(content, calls)
                    run_calls(calls)
                elif content:
                    self._say(content)
                    spoken_bits.append(content)
                if getattr(self, "_ask_rejected", False) and not self._placed:
                    self._stage = "aborted"
                    return finish("已取消，版图未改。")
                card = self._job_card
                if self._placed:
                    self._stage = "draw" if (card is not None and card.aux_geom) else "check"
                    continue
                if not calls or stage_used["place"] >= V2_STAGE_CAPS["place"]:
                    self._stage = "aborted"
                    return finish("放置未完成。已做：" + ("；".join(spoken_bits) or "尚无步骤"))
                continue

            if self._stage == "draw":
                card = self._job_card
                aux = getattr(card, "aux_geom", None) if card is not None else None
                raw_boxes = getattr(aux, "boxes_um", None) if aux is not None else None
                if aux is not None:
                    if raw_boxes:
                        spoken = self._flush_expanded_boxes()
                        if spoken:
                            self._say(spoken)
                            spoken_bits.append(spoken)
                        if getattr(self, "_ask_rejected", False) and not self._write_ok:
                            self._stage = "aborted"
                            return finish("已取消，版图未改。")
                    self._stage = "check"
                    continue
                if stage_used["draw"] >= V2_STAGE_CAPS["draw"]:
                    self._stage = "check"
                    continue
                turn = self._complete_turn(messages, tools=tools_for("draw", self._job_card))
                stage_used["draw"] += 1
                content = (turn.get("content") or "").strip()
                calls = turn.get("tool_calls") or []
                if calls:
                    append_calls(content, calls)
                    run_calls(calls)
                elif content:
                    self._say(content)
                    spoken_bits.append(content)
                if getattr(self, "_ask_rejected", False) and not self._write_ok:
                    self._stage = "aborted"
                    return finish("已取消，版图未改。")
                if not calls or stage_used["draw"] >= V2_STAGE_CAPS["draw"]:
                    self._stage = "check"
                continue

            self._stage = "done"

        return finish()

    def _user_prompt_text(self, messages=None) -> str:
        text = str(getattr(self, "_last_user", "") or "").strip()
        if text:
            return text
        for msg in reversed(list(messages or [])):
            if not isinstance(msg, dict) or msg.get("role") != "user":
                continue
            content = msg.get("content")
            if not isinstance(content, str):
                continue
            blob = content.strip()
            if blob.startswith("（工具刚截"):
                continue
            if blob:
                return blob
        return ""

    def _synthetic_call(self, name: str, args=None, ident: str = "") -> dict:
        return {
            "id": ident or ("capsule_%s" % name),
            "type": "function",
            "function": {"name": name, "arguments": args if isinstance(args, dict) else {}},
        }

    def _flush_named_tool(self, name: str) -> str:
        spoken, _shot = self._run_model_tool(self._synthetic_call(name, {}))
        return spoken or ""

    def _flush_plan_box(self) -> str:
        viewport = {}
        try:
            viewport = call_klink("view.viewport", {}) or {}
        except Exception:
            viewport = {}
        cell, _dbu, info = self._layout_ctx()
        card = getattr(self, "_job_card", None)
        text = str(getattr(card, "purpose", "") or "") if card is not None else ""
        if not text:
            text = self._user_prompt_text()
        plan = plan_draw(
            "draw_box",
            text,
            viewport=viewport if isinstance(viewport, dict) else {},
            cell=cell or str((info or {}).get("cell") or ""),
        )
        params = dict(plan.get("params") or {})
        args = {
            "bbox_um": params.get("bbox_um") or plan.get("bbox_um"),
            "layer": params.get("layer", plan.get("layer")),
            "datatype": params.get("datatype", plan.get("datatype")),
        }
        spoken, _shot = self._run_model_tool(self._synthetic_call("insert_box", args, "capsule_plan_box"))
        return spoken or ""

    def _flush_plan_polygon(self, parsed=None) -> str:
        parsed = parsed or parse_typed_polygon(self._user_prompt_text())
        if not parsed:
            return "画多边形需要至少 3 个显式顶点（µm），不会代填。"
        args = {
            "points_um": list(parsed.get("points_um") or []),
            "layer": parsed.get("layer"),
            "datatype": parsed.get("datatype"),
        }
        spoken, _shot = self._run_model_tool(
            self._synthetic_call("insert_polygon", args, "capsule_plan_polygon")
        )
        return spoken or ""

    def _flush_industrial_brief(self, brief: dict) -> str:
        """Write an already-parsed explicit spec. Coordinates stay on the brief, not the model."""
        bits = [str(brief.get("summary") or "").strip()]
        for op in brief.get("ops") or []:
            if not isinstance(op, dict):
                bits.append("规格里有一条无法执行，后面的不再写入。已写入的可以撤销，没有保存。")
                break
            tool = str(op.get("tool") or "")
            args = {key: value for key, value in op.items() if key != "tool"}
            spoken, _shot = self._run_model_tool(
                self._synthetic_call(tool, args, "industrial_%s" % (tool or "op"))
            )
            text = spoken or ""
            if text:
                bits.append(text)
            if text.startswith("已取消") or text.startswith("已中止") or not (
                text.startswith("已放置") or text.startswith("已在")
            ):
                if self._write_ok:
                    bits.append("后面的不再写入。已写入的可以撤销，没有保存。")
                break
        return "\n".join(bit for bit in bits if bit)

    def _try_see_chip(self, messages, spoken_bits: list) -> bool:
        from job_card import SEE_CHIP

        raw = self._user_prompt_text(messages)
        if raw != SEE_CHIP:
            return False
        self._capsule_exact = True
        before = int(getattr(self, "_screenshots", 0) or 0)
        spoken, shot = self._run_model_tool(self._synthetic_call("screenshot", {}, "capsule_see"))
        if not shot:
            note = spoken or "没有截到当前视口。"
            spoken_bits.append(note)
            self._say(note)
            refused = int(getattr(self, "_screenshots", 0) or 0) == before
            self._stage = "aborted" if refused else "done"
            return True
        extra = (
            "[当前视口截图只作辅助判断，无多边形坐标]\n"
            + (spoken or "")
            + "\n只描述你真正看见的当前视口：图形、文字、走线、焊盘、标注；看不清就说看不清。"
            "不要发明客户 PDK，不要假装看见视口以外，不要建议改 GDS。"
        )
        messages.append({"role": "user", "content": extra})
        messages[:] = with_deepseek_image(messages, shot)
        turn = self._complete_turn(messages, tools=[], tool_choice=None)
        content = (turn.get("content") or "").strip()
        if content:
            self._say(content)
            spoken_bits.append(content)
        else:
            spoken_bits.append(spoken)
            self._say(spoken)
        self._stage = "done"
        return True

    def _try_exact_capsule(self, messages, spoken_bits: list) -> bool:
        from job_card import (
            ACCEPT_LAST_CHIP,
            CAPSULE_NEED_MODEL,
            INSPECT_CAPSULE_TOOLS,
            SAVE_CHIP,
            capsule_submit_payload,
            live_pitch_matches,
            parse_typed_place,
            pick_selected_child,
            resolve_capsule,
        )

        raw = self._user_prompt_text(messages)
        if raw == ACCEPT_LAST_CHIP:
            from layout_check import report_from_last_check

            spoken = report_from_last_check(self._store)
            self._say(spoken)
            spoken_bits.append(spoken)
            self._stage = "done"
            self._capsule_exact = True
            return True
        if raw == SAVE_CHIP:
            spoken, _shot = self._run_model_tool(
                self._synthetic_call("save_gds", {}, "capsule_save")
            )
            if spoken:
                spoken_bits.append(spoken)
                self._say(spoken)
            self._stage = "done"
            self._capsule_exact = True
            return True
        if self._try_see_chip(messages, spoken_bits):
            return True
        brief = parse_industrial_brief(raw)
        if brief and brief.get("ok"):
            spoken = self._flush_industrial_brief(brief)
            if spoken:
                spoken_bits.append(spoken)
                self._say(spoken)
            self._capsule_exact = True
            if getattr(self, "_ask_rejected", False) and not self._write_ok:
                self._stage = "aborted"
                return True
            self._stage = "done"
            return True
        parsed_poly = parse_typed_polygon(raw)
        if parsed_poly:
            spoken = self._flush_plan_polygon(parsed_poly)
            if spoken:
                spoken_bits.append(spoken)
                self._say(spoken)
            self._capsule_exact = True
            if getattr(self, "_ask_rejected", False) and not self._write_ok:
                self._stage = "aborted"
                return True
            self._stage = "done"
            return True
        parsed_place = parse_typed_place(raw)
        if parsed_place:
            spec = capsule_submit_payload("按已有单元放置")
            spec["child"] = parsed_place["child"]
            spec["origin_policy"] = parsed_place["origin_policy"]
            spec["purpose"] = raw
            self._capsule_exact = True
            spoken, _shot = self._run_model_tool(
                self._synthetic_call("submit_job_card", spec, "capsule_card")
            )
            if spoken:
                spoken_bits.append(spoken)
            if getattr(self, "_stage", "") == "aborted" or "未通过" in (spoken or "") or "已中止" in (spoken or ""):
                self._stage = "aborted"
                return True
            card = getattr(self, "_job_card", None)
            if not live_pitch_matches(card, parsed_place["pitch_um"]):
                live = getattr(card, "pitch_um", None) if card is not None else None
                shown = live[0] if isinstance(live, (list, tuple)) and live else "—"
                note = "现场列距是 %s µm，不是 %s µm。已中止。按现有阵列的真实列距放置，不会改 pitch。" % (
                    shown,
                    parsed_place["pitch_um"],
                )
                spoken_bits.append(note)
                self._say(note)
                self._stage = "aborted"
                return True
            if getattr(self, "_card_ready", False):
                self._advance_after_inspect()
            else:
                self._stage = "inspect"
            return True
        name = resolve_capsule(raw)
        if name is None or name in CAPSULE_NEED_MODEL:
            return False
        self._capsule_exact = True
        if name == "撤销":
            from klink_bridge import resolve_undo_times

            times = resolve_undo_times(raw, getattr(self, "_last_draw_writes", 0))
            spoken, _shot = self._run_model_tool(
                self._synthetic_call("undo", {"times": times}, "capsule_undo")
            )
            if spoken:
                spoken_bits.append(spoken)
                self._say(spoken)
            self._stage = "done"
            return True
        spec = capsule_submit_payload(name)
        if name == "复刻选中":
            sel_spoken = self._flush_named_tool("selection_get")
            if sel_spoken:
                spoken_bits.append(sel_spoken)
            child = pick_selected_child(getattr(self, "_last_selection", None))
            if not child:
                spoken_bits.append("请先在画布上选中要复刻的子实例，再点「复刻选中」。")
                self._stage = "aborted"
                return True
            spec["child"] = child
        tool = INSPECT_CAPSULE_TOOLS.get(name)
        if tool:
            spoken = self._accept_job_card(spec)
            if spoken:
                spoken_bits.append(spoken)
            result = self._flush_named_tool(tool)
            if result:
                spoken_bits.append(result)
                self._say(result)
            self._stage = "done"
            return True
        spoken, _shot = self._run_model_tool(self._synthetic_call("submit_job_card", spec, "capsule_card"))
        if spoken:
            spoken_bits.append(spoken)
        if getattr(self, "_stage", "") == "aborted" or "未通过" in (spoken or "") or "已中止" in (spoken or ""):
            self._stage = "aborted"
            return True
        if name == "画个方块":
            result = self._flush_plan_box()
            if result:
                spoken_bits.append(result)
            if getattr(self, "_ask_rejected", False) and not self._write_ok:
                self._stage = "aborted"
                return True
            self._stage = "check"
            return True
        if getattr(self, "_card_ready", False):
            self._advance_after_inspect()
        else:
            self._stage = "inspect"
        return True

    def _advance_after_inspect(self) -> None:
        card = getattr(self, "_job_card", None)
        intent = str(getattr(card, "intent", "") or "") if card is not None else ""
        ready = bool(getattr(self, "_card_ready", False))
        if intent == "draw" and ready:
            self._stage = "draw"
        elif intent in ("place", "replicate", "undo") and ready:
            self._stage = "place"
        else:
            self._stage = "done"

    def _accept_job_card(self, args: dict) -> str:
        from craft import guard_submit
        from job_card import JobCard, validate_submit

        _patched, abort = guard_submit(args, self._user_prompt_text())
        if abort:
            self._job_card = None
            self._card_ready = False
            self._stage = "aborted"
            return abort
        errors = validate_submit(args)
        if errors:
            self._job_card = None
            self._card_ready = False
            return "作业卡未通过：" + "；".join(errors)
        card = JobCard.from_dict(args)
        self._job_card = card
        self._card_ready = False
        if card.intent in HOT_INTENTS:
            filled, note = self._prefetch_and_fill(card)
            if not filled:
                self._stage = "aborted"
                return note
            self._card_ready = True
        elif card.intent in ("inspect", "chat"):
            note = ""
        else:
            note = "已收下作业卡 intent=%s purpose=%s。" % (card.intent, card.purpose)
        if card.intent not in ("inspect", "chat"):
            try:
                self._store.upsert_card(self._job_card.to_dict())
            except Exception:
                pass
        return note

    def _prefetch_and_fill(self, card) -> tuple:
        from job_card import (
            ArraySpec,
            child_local_bbox_um,
            expand_aux_geom,
            fill_from_klink_raw,
            pick_pitch_instance,
            validate_ready,
        )

        try:
            info = call_klink("layout.info", {"verbosity": "normal"}) or {}
            cells = call_klink("cell.list", {"with_bbox": True, "limit": 200}) or {}
            parent = str(card.parent or info.get("cell") or "").strip()
            query = {"parent": parent, "limit": 200} if parent else {"limit": 200}
            if card.child:
                query["child"] = card.child
            need_instances = str(card.intent or "") in ("place", "replicate")
            instances = call_klink("instance.query", query) if parent and need_instances else {}
            instances = instances or {}
        except Exception as exc:
            return False, "预读取版图失败：%s" % exc
        n_cells, layers = _layout_counts(
            info if isinstance(info, dict) else {},
            cells if isinstance(cells, dict) else {},
        )
        self._n_cells_before = n_cells
        self._layers_before = layers
        child = str(card.child or "").strip()
        if child:
            names = set()
            for item in (cells.get("cells") or []) if isinstance(cells, dict) else []:
                if isinstance(item, dict):
                    names.add(str(item.get("name") or item.get("cell") or ""))
            if names and child not in names:
                return False, "库中没有单元 %s，已中止。不是模型漏读。" % child
        try:
            fill_from_klink_raw(card, info, instances, cells)
        except ValueError as exc:
            return False, "库中没有可放置的单元（%s）。不是模型漏读。" % exc
        inst = pick_pitch_instance(instances, card.child)
        rows = instances.get("instances") if isinstance(instances, dict) else instances
        if inst is None:
            if not isinstance(rows, list):
                rows = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                if str(item.get("child") or item.get("cell") or item.get("name") or "") == child:
                    inst = item
                    break
        if isinstance(inst, dict):
            box = inst.get("bbox_um")
            if isinstance(box, (list, tuple)) and len(box) >= 4:
                try:
                    self._existing_bbox_um = [float(box[0]), float(box[1]), float(box[2]), float(box[3])]
                except (TypeError, ValueError):
                    self._existing_bbox_um = None
        if card.origin_policy == "query_live" and _as_xy(card.origin_um) is None and isinstance(inst, dict):
            origin = _as_xy(inst.get("origin_um")) or _as_xy(inst.get("position_um"))
            if origin is None and isinstance(inst.get("trans"), dict):
                origin = _as_xy(inst.get("trans", {}).get("disp_um"))
            if origin is not None:
                card.origin_um = origin
        aux = getattr(card, "aux_geom", None)
        need_origin = card.intent in ("place", "replicate") or (
            aux is not None and not getattr(aux, "boxes_um", None)
        )
        if need_origin and _as_xy(card.origin_um) is None:
            return False, "现场没有可注入的原点 origin_um，已中止。不是模型漏读。"
        try:
            dbu = float(info.get("dbu") or 0.001)
        except (TypeError, ValueError):
            dbu = 0.001
        if inst is not None:
            self._child_local_bbox = child_local_bbox_um(inst, dbu)
            if (
                card.aux_geom is not None
                and card.origin_um is not None
                and not card.aux_geom.boxes_um
                and self._child_local_bbox is not None
            ):
                card.aux_geom.boxes_um = expand_aux_geom(
                    card.aux_geom, self._child_local_bbox, card.origin_um, card.array or ArraySpec()
                )
        ready_errors = validate_ready(card)
        if ready_errors:
            return False, "库中没有可放置的单元（%s）。不是模型漏读。" % "；".join(ready_errors)
        arr = getattr(card, "array", None)
        na = getattr(arr, "na", None) if arr is not None else None
        nb = getattr(arr, "nb", None) if arr is not None else None
        note = "已预读取现场。parent=%s child=%s origin_um=%s" % (
            card.parent or "—",
            card.child or "—",
            card.origin_um,
        )
        if na is not None:
            note += " array=%sx%s" % (na, nb)
        return True, note

    def _card_array_payload(self, card) -> Optional[dict]:
        arr = getattr(card, "array", None) if card is not None else None
        if arr is None:
            return None
        payload = {
            "na": int(getattr(arr, "na", 1) or 1),
            "nb": int(getattr(arr, "nb", 1) or 1),
        }
        if getattr(arr, "a_um", None):
            payload["a_um"] = list(arr.a_um)
        if getattr(arr, "b_um", None):
            payload["b_um"] = list(arr.b_um)
        return payload

    def _record_write(self, rec: dict) -> None:
        log = getattr(self, "_this_turn_writes", None)
        if log is None:
            self._this_turn_writes = []
            log = self._this_turn_writes
        item = dict(rec)
        item["txn_index"] = len(log)
        log.append(item)

    def _run_layout_check(self) -> str:
        from klink_bridge import summarize_undo
        from layout_check import LayoutSnapshot, evaluate, format_report

        writes = list(getattr(self, "_this_turn_writes", None) or [])
        n_cells = None
        layers = None
        try:
            info = call_klink("layout.info", {"verbosity": "normal"}) or {}
            cells = call_klink("cell.list", {"with_bbox": True, "limit": 200}) or {}
            n_cells, layers = _layout_counts(info, cells)
        except Exception:
            pass
        dut = None
        for item in writes:
            if not isinstance(item, dict):
                continue
            if str(item.get("kind") or "") not in ("instance_write", "instance"):
                continue
            box = item.get("bbox_um")
            if isinstance(box, (list, tuple)) and len(box) >= 4:
                dut = list(box)
                break
        card = getattr(self, "_job_card", None)
        if card is None:
            self._stage = "done"
            return ""
        snap_dict = {
            "this_turn_writes": writes,
            "n_cells": n_cells,
            "n_cells_before": getattr(self, "_n_cells_before", None),
            "layers": layers,
            "layers_before": getattr(self, "_layers_before", None),
            "saved": bool(getattr(self, "_saved_this_turn", False)),
            "undo_txn_count": int(getattr(self, "_write_txn_count", 0) or 0),
            "existing_bbox_um": getattr(self, "_existing_bbox_um", None),
            "dut_bbox_um": dut,
        }
        report = evaluate(card, LayoutSnapshot.from_dict(snap_dict))
        try:
            self._store.save_last_check(card.to_dict(), snap_dict)
        except Exception:
            pass
        spoken = format_report(report)
        if report.ok:
            self._stage = "done"
            return spoken
        n = int(report.undo_txn_count or 0)
        # run_undos clamps max(1, times); 0 would undo 1.
        if n > 0:
            results = run_undos(n)
            done = sum(
                1
                for item in results
                if "没有可撤销" not in summarize_undo(item if isinstance(item, dict) else {})
            )
            self._write_count = max(0, int(getattr(self, "_write_count", 0) or 0) - done)
        self._write_ok = False
        self._stage = "aborted"
        return spoken

    def _reflect_once(self, check_spoken: str) -> None:
        """Post-Check none complete."""
        if getattr(self, "_capsule_exact", False):
            return
        if os.environ.get("AGENT_CHANNEL_DEEPSEEK_FAKE"):
            return
        from playbook import FORGET_MARK, forget_user_phrase, record_bullet

        user_text = (self._last_user or "").strip()
        if FORGET_MARK in user_text:
            forget_user_phrase(self._store, user_text)
            return
        card = getattr(self, "_job_card", None)
        if card is not None:
            card_blob = "intent=%s purpose=%s child=%s" % (
                getattr(card, "intent", "") or "",
                getattr(card, "purpose", "") or "",
                getattr(card, "child", None) or "",
            )
        else:
            card_blob = "(无)"
        tools = getattr(self, "_turn_tool_names", None) or []
        ok = getattr(self, "_stage", "") == "done"
        messages = [
            {
                "role": "system",
                "content": (
                    "你是配方提炼器。根据作业卡和自检抽出 0 或 1 条可复用短句。"
                    "不要调用工具，不要重写对话，不要提 PDK、DRC、设计规则、层用途或客户规则。"
                    "没有可记的就输出空行。"
                ),
            },
            {
                "role": "user",
                "content": (
                    "作业卡：%s\n自检：\n%s\n用户：%s\n本轮工具：%s\n"
                    "只输出一条不超过 200 字的配方正文，或空行。"
                )
                % (card_blob, (check_spoken or "").strip(), user_text, ",".join(str(n) for n in tools)),
            },
        ]
        try:
            turn = complete_chat_deepseek(messages, effort="none", tools=[], tool_choice=None)
        except Exception:
            return
        usage = _usage_from_api(turn.get("usage"))
        self._reflect_tokens = int(usage.get("total_tokens") or 0)
        if turn.get("tool_calls"):
            return
        line = (turn.get("content") or "").strip().splitlines()
        text = line[0].strip() if line else ""
        if not text or text in ("无", "无。", "none", "None", "0", "[]"):
            return
        lower = text.lower()
        for prefix in ("failure:", "recipe:", "cell_card:", "failure：", "recipe：", "cell_card："):
            if lower.startswith(prefix):
                text = text[len(prefix) :].strip()
                break
        if not text:
            return
        kind = "recipe" if ok else "failure"
        record_bullet(self._store, kind, text, "execution")

    def _card_aux_boxes(self):
        card = getattr(self, "_job_card", None)
        aux = None
        if isinstance(card, dict):
            aux = card.get("aux_geom")
        elif card is not None:
            aux = getattr(card, "aux_geom", None)
        boxes = None
        if isinstance(aux, dict):
            boxes = aux.get("boxes_um")
        elif aux is not None:
            boxes = getattr(aux, "boxes_um", None)
        if isinstance(boxes, list) and boxes:
            return boxes
        return None

    def _next_aux_box(self) -> Optional[list]:
        card = getattr(self, "_job_card", None)
        boxes = getattr(getattr(card, "aux_geom", None), "boxes_um", None) if card is not None else None
        if not isinstance(boxes, list) or not boxes:
            return None
        idx = int(getattr(self, "_aux_box_index", 0) or 0)
        if idx >= len(boxes):
            return None
        box = _as_box4(boxes[idx])
        self._aux_box_index = idx + 1
        return box

    def _flush_place(self) -> str:
        """Place from the JobCard. Model coordinates are not used."""
        spoken, _shot = self._run_model_tool(
            {
                "id": "place_card",
                "type": "function",
                "function": {"name": "insert_instance", "arguments": "{}"},
            }
        )
        return spoken or ""

    def _flush_expanded_boxes(self) -> str:
        """Write expanded JobCard boxes in one insert_boxes txn. Coordinates stay on the card."""
        spoken, _shot = self._run_model_tool(
            {
                "id": "draw_aux_batch",
                "type": "function",
                "function": {"name": "insert_boxes", "arguments": "{}"},
            }
        )
        boxes, _err = self._boxes_um_for_draw({})
        if boxes:
            self._aux_box_index = len(boxes)
        return spoken or ""

    def _apply_card_inject(self, name: str, args: dict) -> dict:
        card = getattr(self, "_job_card", None)
        if card is None or not getattr(self, "_card_ready", False):
            return args
        args = dict(args or {})
        if name == "insert_instance":
            args.pop("position_um", None)
            args.pop("array", None)
            if card.origin_um:
                args["position_um"] = list(card.origin_um)
            payload = self._card_array_payload(card)
            if payload:
                args["array"] = payload
            if card.child and not str(args.get("child") or "").strip():
                args["child"] = card.child
            if card.parent:
                args["parent"] = card.parent
        elif name == "insert_box":
            if self._card_aux_boxes():
                args.pop("bbox_um", None)
                box = self._next_aux_box()
                if box:
                    args["bbox_um"] = box
            layer = getattr(getattr(card, "aux_geom", None), "layer", None)
            if isinstance(layer, (list, tuple)) and len(layer) >= 2:
                if args.get("layer") is None:
                    args["layer"] = layer[0]
                if args.get("datatype") is None:
                    args["datatype"] = layer[1]
        elif name == "insert_boxes":
            if self._card_aux_boxes():
                args.pop("boxes_um", None)
                boxes, _err = self._boxes_um_for_draw({})
                if boxes:
                    args["boxes_um"] = boxes
            layer = getattr(getattr(card, "aux_geom", None), "layer", None)
            if isinstance(layer, (list, tuple)) and len(layer) >= 2:
                if args.get("layer") is None:
                    args["layer"] = layer[0]
                if args.get("datatype") is None:
                    args["datatype"] = layer[1]
        elif name == "insert_polygon":
            args.pop("points_um", None)
        elif name == "transform_instances":
            args.pop("move_um", None)
        return args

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

    def _note_write(self, n_geom: int) -> None:
        self._write_count += int(n_geom)
        self._write_txn_count += 1

    def _boxes_um_for_draw(self, args: dict):
        card = getattr(self, "_job_card", None)
        aux = None
        if isinstance(card, dict):
            aux = card.get("aux_geom")
        elif card is not None:
            aux = getattr(card, "aux_geom", None)
        boxes_um = None
        if isinstance(aux, dict):
            if "boxes_um" in aux:
                boxes_um = aux.get("boxes_um")
        elif aux is not None:
            boxes_um = getattr(aux, "boxes_um", None)
        if boxes_um is not None:
            parsed = _parse_boxes_um(boxes_um)
            if not parsed:
                return None, "JobCard aux_geom.boxes_um 无效或为空，已忽略模型坐标。"
            return parsed, ""
        parsed = _parse_boxes_um((args or {}).get("boxes_um"))
        if not parsed:
            return None, "insert_boxes 需要 boxes_um，每项 [left,bottom,right,top]。"
        return parsed, ""

    def _run_model_tool(self, call: dict):
        from aci import is_banned

        fn = call.get("function") if isinstance(call.get("function"), dict) else {}
        name = str(fn.get("name") or "")
        names = getattr(self, "_turn_tool_names", None)
        if names is None:
            self._turn_tool_names = []
            names = self._turn_tool_names
        names.append(name)
        args = self._apply_card_inject(name, self._parse_tool_args(call))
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
        if name == "submit_job_card":
            spoken = self._accept_job_card(args)
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "completed" if "未通过" not in spoken and "已中止" not in spoken and "失败" not in spoken else "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""
        if is_banned(name):
            spoken = "禁止调用 %s。" % name
            self._update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": spoken}}],
                }
            )
            return spoken, ""
        if name == "insert_box":
            card = getattr(self, "_job_card", None)
            aux = getattr(card, "aux_geom", None) if card is not None else None
            refused = fake_pad_reason(
                [args.get("bbox_um")] if args.get("bbox_um") is not None else [],
                child_local_bbox=getattr(self, "_child_local_bbox", None),
                origin_um=getattr(card, "origin_um", None) if card is not None else None,
                array=getattr(card, "array", None) if card is not None else None,
                margin_um=getattr(aux, "margin_um", None) if aux is not None else None,
            )
            if refused:
                self._update(
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "status": "failed",
                        "content": [{"type": "content", "content": {"type": "text", "text": refused}}],
                    }
                )
                return refused, ""
        option = "allow-once"
        write = kind in WRITE_KINDS
        if write and kind != "save_gds" and self._write_ok:
            option = "allow-once"
        else:
            option = self._gate(call_id, spec, kind)
        if option == "denied":
            from access_policy import deny_message

            spoken = deny_message(kind)
            if write:
                self._ask_rejected = True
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
            if write:
                self._ask_rejected = True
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
            before = int(getattr(self, "_write_count", 0) or 0)
            spoken, shot = self._exec_model_tool(name, args, kind)
            if name == "insert_instance" and int(getattr(self, "_write_count", 0) or 0) > before:
                intent = str(getattr(getattr(self, "_job_card", None), "intent", "") or "")
                if intent in ("place", "replicate"):
                    self._placed = True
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
            self._screenshots = int(getattr(self, "_screenshots", 0) or 0) + 1
            return summarize_screenshot(shot), str(shot.get("data_url") or "")
        if name == "selection_get":
            raw = call_klink("selection.get", {"limit": 80})
            self._last_selection = raw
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
            card = getattr(self, "_job_card", None)
            aux = None
            origin_um = None
            array = None
            child_bbox = getattr(self, "_child_local_bbox", None)
            if isinstance(card, dict):
                aux = card.get("aux_geom") if isinstance(card.get("aux_geom"), dict) else {}
                origin_um = card.get("origin_um")
                array = card.get("array")
                if child_bbox is None:
                    child_bbox = card.get("child_local_bbox_um")
            elif card is not None:
                aux = getattr(card, "aux_geom", None)
                origin_um = getattr(card, "origin_um", None)
                array = getattr(card, "array", None)
            margin = None
            if isinstance(aux, dict):
                margin = aux.get("margin_um")
            elif aux is not None:
                margin = getattr(aux, "margin_um", None)
            refused = fake_pad_reason(
                [box],
                child_local_bbox=child_bbox,
                origin_um=origin_um,
                array=array,
                margin_um=margin,
            )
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
            self._note_write(1)
            self._record_write(
                {
                    "kind": "draw_box",
                    "bbox_um": list(params["bbox_um"]),
                    "layer": [layer, datatype],
                }
            )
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
            boxes, err = self._boxes_um_for_draw(args)
            if not boxes:
                return err or "insert_boxes 需要 boxes_um，每项 [left,bottom,right,top]。", ""
            n = len(boxes)
            if self._write_count + n > MAX_WRITES:
                return "本轮写入已达上限。", ""
            card = getattr(self, "_job_card", None)
            aux = None
            origin_um = None
            array = None
            child_bbox = getattr(self, "_child_local_bbox", None)
            if isinstance(card, dict):
                aux = card.get("aux_geom") if isinstance(card.get("aux_geom"), dict) else {}
                origin_um = card.get("origin_um")
                array = card.get("array")
                if child_bbox is None:
                    child_bbox = card.get("child_local_bbox_um")
            elif card is not None:
                aux = getattr(card, "aux_geom", None)
                origin_um = getattr(card, "origin_um", None)
                array = getattr(card, "array", None)
            margin = None
            aux_layer = None
            if isinstance(aux, dict):
                margin = aux.get("margin_um")
                aux_layer = aux.get("layer")
            elif aux is not None:
                margin = getattr(aux, "margin_um", None)
                aux_layer = getattr(aux, "layer", None)
            refused = fake_pad_reason(
                boxes,
                child_local_bbox=child_bbox,
                origin_um=origin_um,
                array=array,
                margin_um=margin,
            )
            if refused:
                return refused, ""
            layer = int(args.get("layer") if args.get("layer") is not None else 2)
            datatype = int(args.get("datatype") if args.get("datatype") is not None else 0)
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
            self._note_write(n)
            for box in boxes:
                self._record_write(
                    {
                        "kind": "draw_box",
                        "bbox_um": list(box),
                        "layer": [layer, datatype],
                    }
                )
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
                return "insert_polygon 需要至少 3 个 points_um，不会代填顶点。", ""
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
            self._note_write(1)
            self._record_write({"kind": "draw_polygon", "layer": [layer, datatype]})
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
            self._saved_this_turn = True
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
            self._note_write(1)
            rec = {
                "kind": "instance_write",
                "child": result.get("child") or child,
                "origin_um": list(pos),
                "trans": {
                    "rotation_deg": float(params.get("rotation") or 0),
                    "mirror": bool(params.get("mirror") or False),
                    "magnification": 1,
                },
            }
            if isinstance(params.get("array"), dict):
                rec["array"] = params.get("array")
            bbox_um = result.get("bbox_um") if isinstance(result, dict) else None
            if isinstance(bbox_um, (list, tuple)) and len(bbox_um) >= 4:
                rec["bbox_um"] = [float(v) for v in bbox_um[:4]]
            self._record_write(rec)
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
            self._note_write(1)
            self._record_write({"kind": "transform"})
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
            self._note_write(1)
            self._record_write({"kind": "transform"})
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
