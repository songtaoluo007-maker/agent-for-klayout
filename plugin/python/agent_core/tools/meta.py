"""Agentic meta-tools: structured plan progress, interactive clarification, KLayout tips."""

from __future__ import annotations

from typing import Any

from ..events import make_plan_update
from ..knowledge.klayout_tips import search_tips
from ..knowledge.skills import list_available_skills, load_skill
from .registry import RISK_META, ToolContext, ToolDef, ToolRegistry, ToolResult


def _handle_update_plan(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw_steps = args.get("steps") or []
    summary = str(args.get("summary") or "").strip()
    steps = []
    for idx, item in enumerate(raw_steps[:10]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        status = str(item.get("status") or "pending").strip().lower()
        if status not in ("pending", "in_progress", "done", "failed", "skipped"):
            status = "pending"
        steps.append(
            {
                "id": str(item.get("id") or ("s%d" % (idx + 1))),
                "title": title,
                "status": status,
                "detail": str(item.get("detail") or "").strip(),
            }
        )
    if not steps:
        return ToolResult.failure("update_plan 需要至少 1 个步骤。")
    if ctx.emit_update:
        ctx.emit_update(make_plan_update(steps, summary=summary))
    done_n = sum(1 for s in steps if s["status"] == "done")
    return ToolResult.success(
        {"ok": True, "done": done_n, "total": len(steps)},
        "更新施工计划（%d/%d 已完成）" % (done_n, len(steps)),
    )


def _handle_ask_user(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    question = str(args.get("question") or "").strip()
    if not question:
        return ToolResult.failure("ask_user 需要提供清晰的 question")
    raw_opts = args.get("options") or []
    options = []
    for idx, opt in enumerate(raw_opts[:6]):
        if isinstance(opt, str):
            options.append({"id": "opt_%d" % (idx + 1), "label": opt, "description": ""})
        elif isinstance(opt, dict) and opt.get("label"):
            options.append(
                {
                    "id": str(opt.get("id") or ("opt_%d" % (idx + 1))),
                    "label": str(opt["label"]),
                    "description": str(opt.get("description") or ""),
                }
            )
    payload = {
        "question": question,
        "context": str(args.get("context") or "").strip(),
        "options": options,
        "allowCustom": bool(args.get("allow_custom", True)),
        "multiSelect": bool(args.get("multi_select", False)),
    }
    if ctx.ask_user is None:
        return ToolResult.success(
            {"answered": False, "fallback": "当前环境不支持交互弹卡，请直接在正文列出选项请用户回复。"},
            "待用户在对话中确认参数",
        )
    reply = ctx.ask_user(payload) or {}
    if reply.get("cancelled"):
        return ToolResult.success({"answered": False, "cancelled": True}, "用户取消了参数确认")
    answer_text = str(reply.get("answer") or "").strip()
    selected = reply.get("selected") or []
    return ToolResult.success(
        {"answered": True, "selected": selected, "answer": answer_text},
        "用户已确认：%s" % (answer_text or "、".join(str(x) for x in selected) or "已选择"),
    )


def _handle_lookup_tip(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = str(args.get("query") or "").strip()
    tips = search_tips(query, limit=int(args.get("limit") or 3))
    return ToolResult.success(
        {"query": query, "tips": tips},
        "检索到 %d 条 KLayout 实践经验" % len(tips),
    )


def _handle_load_domain_skill(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    skill_id = str(args.get("skill_id") or "").strip()
    if not skill_id or skill_id == "list":
        avail = list_available_skills(ctx.layout_path, tech_id=ctx.tech_id)
        return ToolResult.success(
            {"skills": avail},
            "已列出 %d 个可用垂直领域 Skill / 工程工艺配置" % len(avail),
        )
    loaded = load_skill(skill_id, ctx.layout_path, tech_id=ctx.tech_id)
    if loaded is None:
        avail = [s["id"] for s in list_available_skills(ctx.layout_path, tech_id=ctx.tech_id)]
        return ToolResult.failure("未找到领域 Skill '%s'。可用：%s" % (skill_id, ", ".join(avail)))
    return ToolResult.success(
        loaded,
        "已加载领域规范「%s」" % loaded["title"],
    )


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="update_plan",
            title="更新设计施工计划",
            description="对于 3 步以上复杂画图任务，向侧栏展示并实时更新简洁的施工进度清单（pending/in_progress/done/failed）。",
            parameters={
                "type": "object",
                "required": ["steps"],
                "properties": {
                    "summary": {"type": "string", "description": "任务一句话目标"},
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["title", "status"],
                            "properties": {
                                "id": {"type": "string"},
                                "title": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["pending", "in_progress", "done", "failed", "skipped"],
                                },
                                "detail": {"type": "string"},
                            },
                        },
                    },
                },
            },
            risk=RISK_META,
            handler=_handle_update_plan,
            mcp_exposed=False,
        )
    )
    registry.register(
        ToolDef(
            name="ask_user",
            title="向设计师确认关键参数",
            description=(
                "当画图需求缺少关键参数（如目标层号、焊盘尺寸/间距、落位方向或工艺约束）时调用。"
                "在侧栏弹出结构化选项卡片（附推荐默认值），等用户一键点击后继续执行，避免瞎猜 PDK。"
            ),
            parameters={
                "type": "object",
                "required": ["question", "options"],
                "properties": {
                    "question": {"type": "string", "description": "简明聚焦的问题"},
                    "context": {"type": "string", "description": "结合当前版图探测到的简要背景"},
                    "options": {
                        "type": "array",
                        "description": "2–5 个清晰选项，推荐项放第一位",
                        "items": {
                            "type": "object",
                            "required": ["label"],
                            "properties": {
                                "id": {"type": "string"},
                                "label": {"type": "string"},
                                "description": {"type": "string"},
                            },
                        },
                    },
                    "allow_custom": {"type": "boolean", "default": True},
                    "multi_select": {"type": "boolean", "default": False},
                },
            },
            risk=RISK_META,
            handler=_handle_ask_user,
            mcp_exposed=False,
        )
    )
    registry.register(
        ToolDef(
            name="lookup_klayout_tip",
            title="检索 KLayout 实践心得",
            description="查询传统版图师与洁净间 KLayout 使用经验及菜单路径（Edit in place、AREF、PCell 固化、.lyp、Levels、DBU、OASIS 等）。",
            parameters={
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 3},
                },
            },
            risk=RISK_META,
            handler=_handle_lookup_tip,
            mcp_exposed=False,
        )
    )
    registry.register(
        ToolDef(
            name="load_domain_skill",
            title="加载垂直领域 Skill / 工艺配置",
            description=(
                "按需加载专业子领域设计规范或当前工程自定义工艺配置文件（不编造 PDK）。"
                "内置可选：ic_analog_teg（IC/模拟/TEG）、silicon_photonics（硅光 PIC）、mems_nanodevice（MEMS/微纳光刻），"
                "传 skill_id='list' 可查看当前工程与本机扩展的全部可用 Skill/工艺配置。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "skill_id": {
                        "type": "string",
                        "description": "Skill ID（如 ic_analog_teg / silicon_photonics / mems_nanodevice / project:klayout_tech），或 'list'",
                    }
                },
            },
            risk=RISK_META,
            handler=_handle_load_domain_skill,
            mcp_exposed=False,
        )
    )
