"""Asynchronous Sleep-Time / Post-Turn Reflector & Declarative Skill Auto-Distiller.

Anti-pollution principles (grounded in Claude Code / ACE / PRELUDE / EmbodiSkill lessons):
1. Ephemeral guard: temporary remarks ("这次先", "临时", "仅此一次") NEVER become long-term rules.
2. No graveyard of failed ideas: unverified hypotheses/dead-ends stay in episodes.jsonl, NEVER in confirmed rules.
3. Explicit user directives confirm immediately; implicit signals (ask_user, undo+retry, DRC repair,
   canvas manual edits) enter as `candidate` proposals for 1-click user confirmation.
4. `secure` mode runs strictly offline deterministic extraction with ZERO outbound LLM requests.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

from .schema import (
    KIND_LESSON,
    KIND_LEXICON,
    KIND_PREF,
    SCOPE_GLOBAL,
    SCOPE_PROJECT,
    SCOPE_TECH,
    STATE_CANDIDATE,
    STATE_CONFIRMED,
    EpisodeRecord,
    SkillProposal,
    sanitize_memory_text,
)
from .store import MemoryStore

# Guard against over-generalizing temporary one-off constraints into permanent rules.
_EPHEMERAL_RE = re.compile(
    r"(?:这次先|本次先|先临时|临时[画改用调加]|仅此一次|只这一次|暂时先|先随便|just this once|for now|temporarily)",
    re.I,
)

# Explicit jargon/lexicon definitions by the designer.
_LEXICON_PATTERNS = (
    re.compile(
        r"(?:以后|平时|默认)?(?:我说的|所谓|叫|把)?[「“\"']?([A-Za-z0-9_\-\u4e00-\u9fff]{2,18})[」”\"']?"
        r"\s*(?:默认|一般|通常)?(?:是指|就是|指代|代表|对应|意思是)\s*(.{4,160})"
    ),
    re.compile(
        r"(?:记住|请记住)[：:，,\s]*[「“\"']?([A-Za-z0-9_\-\u4e00-\u9fff]{2,18})[」”\"']?\s*(?:用|是|为|对应|=)\s*(.{3,160})"
    ),
)

# Explicit durable preference / workflow rule statements.
_EXPLICIT_RULE_RE = re.compile(
    r"(?:以后|往后|从现在起|记住|请记住|默认|永远|每次|统一)[：:，,\s]*(.{5,180})"
)

_LAYER_SPEC_RE = re.compile(r"\b\d{1,4}\s*/\s*\d{1,4}\b")
_TECH_HINT_RE = re.compile(r"(?:\b\d{1,4}/\d{1,4}\b|dbu|pdk|drc|开窗|钝化|金属层|过孔|线宽|间距|护环|焊盘)", re.I)

_REFLECTOR_SYSTEM = (
    "你是 KLayout 版图 Agent 的后台记忆整理器（Reflector）。"
    "从单轮对话与交互信号中，最多提炼 2 条高价值、可复用的长期偏好/术语/工艺避坑经验。\n"
    "严格禁忌：\n"
    "1. 绝对不要记录临时一次性要求（如“这次先画 200um”）。\n"
    "2. 绝对不要记录未验证的失败猜想或排错死胡同。\n"
    "3. 绝对不要编造任何用户或文档未提及的 PDK 数值。\n"
    "4. 若没有值得长期保留的规律，必须返回空数组 {\"items\": []}。\n"
    "仅输出合法 JSON：{\"items\": [{\"kind\": \"lexicon|preference|lesson\", \"scope\": \"global|tech|project\", "
    "\"title\": \"短标题或术语词\", \"content\": \"具体规则或含义\", \"situation\": \"可选触发场景\", "
    "\"avoid\": \"可选避坑提示\", \"tags\": [\"标签\"]}]}"
)


def is_ephemeral_utterance(text: str) -> bool:
    return bool(_EPHEMERAL_RE.search(text or ""))


def _infer_scope(text: str, tech_id: str, project_id: str) -> tuple[str, str]:
    if any(k in text for k in ("本图", "这张图", "当前版图", "这个文件")):
        return SCOPE_PROJECT, project_id or "unsaved"
    if tech_id and _TECH_HINT_RE.search(text):
        return SCOPE_TECH, tech_id
    return SCOPE_GLOBAL, "global"


def _extract_tags(text: str) -> list[str]:
    tags: list[str] = []
    for m in _LAYER_SPEC_RE.finditer(text or ""):
        tags.append(m.group(0).replace(" ", ""))
    for kw in (
        "焊盘", "护环", "过孔", "对准标", "蛇形", "波导", "开窗", "文字", "阵列",
        "pad", "guard_ring", "via", "drc", "taper", "bus_route", "meander", "pcell",
    ):
        if kw in (text or "").lower():
            tags.append(kw)
    return list(dict.fromkeys(tags))[:10]


def extract_deterministic_proposals(
    *,
    episode: EpisodeRecord,
    previous_episode: Optional[dict[str, Any]],
    memory_store: MemoryStore,
) -> list[dict[str, Any]]:
    """Zero-network deterministic extraction from explicit statements, ask_user, undo+retry, DRC, and canvas diffs."""
    proposals: list[dict[str, Any]] = []
    text = (episode.user_text or "").strip()
    tech_id = episode.tech_id or ""
    project_id = episode.project_id or "unsaved"
    ephemeral = is_ephemeral_utterance(text)

    # 1. Explicit lexicon / jargon definition ("我说的铝垫开窗就是 74/0 + 73/0 内缩 5um")
    if text and not ephemeral and len(text) <= 320:
        matched_lex = False
        for pat in _LEXICON_PATTERNS:
            m = pat.search(text)
            if m:
                phrase = m.group(1).strip(" ，。！？,.")
                meaning = m.group(2).strip(" 。！？")
                if len(phrase) >= 2 and len(meaning) >= 3 and phrase not in ("我", "你", "它", "这", "那", "什么"):
                    scope, sid = _infer_scope(text, tech_id, project_id)
                    entry, should_prop = memory_store.upsert_entry(
                        kind=KIND_LEXICON,
                        scope=scope,
                        scope_id=sid,
                        title=phrase,
                        content=meaning,
                        tags=_extract_tags(text),
                        provenance="user_stated",
                        initial_state=STATE_CONFIRMED,
                    )
                    proposals.append({"entry": entry.to_dict(), "auto_confirmed": True, "propose": should_prop})
                    matched_lex = True
                    break

        # 2. Explicit durable rule ("以后画焊盘都建独立子单元并加 SUB_ 前缀")
        if not matched_lex:
            m2 = _EXPLICIT_RULE_RE.search(text)
            if m2:
                rule_body = m2.group(1).strip(" 。！？")
                # Skip simple identity statements already handled or questions
                if len(rule_body) >= 6 and not rule_body.endswith(("?", "？", "吗")):
                    scope, sid = _infer_scope(text, tech_id, project_id)
                    title = rule_body[:24] + ("…" if len(rule_body) > 24 else "")
                    entry, should_prop = memory_store.upsert_entry(
                        kind=KIND_PREF,
                        scope=scope,
                        scope_id=sid,
                        title=title,
                        content=rule_body,
                        tags=_extract_tags(rule_body),
                        provenance="user_stated",
                        initial_state=STATE_CONFIRMED,
                    )
                    proposals.append({"entry": entry.to_dict(), "auto_confirmed": True, "propose": should_prop})

    # 3. Structured `ask_user` answers (durable parameter choices when non-ephemeral)
    for qa in episode.ask_user_qa or []:
        if not isinstance(qa, dict) or qa.get("cancelled"):
            continue
        ans = str(qa.get("answer") or "").strip()
        q = str(qa.get("question") or "").strip()
        if not ans or len(ans) < 3 or is_ephemeral_utterance(ans):
            continue
        if _TECH_HINT_RE.search(q + " " + ans) or _LAYER_SPEC_RE.search(ans):
            scope = SCOPE_TECH if tech_id else SCOPE_PROJECT
            sid = tech_id if tech_id else project_id
            title = sanitize_memory_text(q[:36] if q else ans[:36], 60)
            entry, should_prop = memory_store.upsert_entry(
                kind=KIND_PREF,
                scope=scope,
                scope_id=sid,
                title=title,
                content="参数选择：%s（针对：%s）" % (ans[:140], q[:90]),
                tags=_extract_tags(q + " " + ans),
                provenance="ask_user",
                initial_state=STATE_CANDIDATE,
            )
            if should_prop:
                proposals.append({"entry": entry.to_dict(), "auto_confirmed": False, "propose": True})

    # 4. Undo + Successful Retry contrast pair (PRELUDE negative -> positive)
    if (
        previous_episode
        and previous_episode.get("undone")
        and episode.writes_count > 0
        and not episode.undone
        and episode.verify_status in ("passed", "none")
        and not ephemeral
    ):
        prev_u = sanitize_memory_text(previous_episode.get("user_text") or "", 100)
        cur_u = sanitize_memory_text(episode.user_text or "", 120)
        if cur_u:
            scope = SCOPE_TECH if tech_id else SCOPE_PROJECT
            sid = tech_id if tech_id else project_id
            entry, should_prop = memory_store.upsert_entry(
                kind=KIND_LESSON,
                scope=scope,
                scope_id=sid,
                title="撤回重画纠偏：" + cur_u[:28],
                situation="同类绘版任务（上轮被撤回：%s）" % (prev_u[:60] or "前次方案"),
                content="采纳方案：%s（涉及图层：%s）" % (cur_u, ", ".join(episode.touched_layers[:6]) or "同原图"),
                avoid="避免按上轮被撤回的参数/位置直接落笔",
                tags=_extract_tags(cur_u + " " + " ".join(episode.touched_layers)),
                provenance="undo_retry",
                initial_state=STATE_CANDIDATE,
            )
            if should_prop:
                proposals.append({"entry": entry.to_dict(), "auto_confirmed": False, "propose": True})

    # 5. Verified DRC / layout_verify repair trajectory (failed -> fixed -> passed)
    drc_fails = [d for d in (episode.drc_events or []) if not d.get("passed")]
    if drc_fails and episode.verify_status == "passed" and episode.writes_count > 0:
        first_fail = sanitize_memory_text(drc_fails[0].get("summary") or "", 140)
        scope = SCOPE_TECH if tech_id else SCOPE_PROJECT
        sid = tech_id if tech_id else project_id
        entry, should_prop = memory_store.upsert_entry(
            kind=KIND_LESSON,
            scope=scope,
            scope_id=sid,
            title="校验修复经验：" + (episode.primitives_used[0] if episode.primitives_used else "版图检查"),
            situation="执行 %s 时曾出现校验违例：%s" % (", ".join(episode.primitives_used[:3] or ["绘版"]), first_fail),
            content="按最终通过参数调整间距/网格/线宽后再跑 layout_verify/drc_run 复核通过",
            avoid=first_fail,
            tags=_extract_tags(first_fail + " " + " ".join(episode.touched_layers) + " " + " ".join(episode.primitives_used)),
            provenance="drc_repair",
            initial_state=STATE_CANDIDATE,
        )
        if should_prop:
            proposals.append({"entry": entry.to_dict(), "auto_confirmed": False, "propose": True})

    # 6. Implicit human canvas manual-edit diff (layer swap / manual refinement)
    delta = episode.canvas_delta
    if isinstance(delta, dict):
        for sw in (delta.get("layer_swaps") or [])[:2]:
            fr = str(sw.get("from_layer") or "")
            to = str(sw.get("to_layer") or "")
            if fr and to and fr != to:
                scope = SCOPE_TECH if tech_id else SCOPE_PROJECT
                sid = tech_id if tech_id else project_id
                entry, should_prop = memory_store.upsert_entry(
                    kind=KIND_PREF,
                    scope=scope,
                    scope_id=sid,
                    title="常用层替换：%s → %s" % (fr, to),
                    content="设计师在画布上手动把 %s 换到了 %s，同类结构后续优先考虑层 %s" % (fr, to, to),
                    avoid="避免未经确认默认画在 %s" % fr,
                    tags=[fr, to, "换层", "layer"],
                    params_hint={"preferred_layer": to, "replaced_layer": fr},
                    provenance="canvas_diff",
                    initial_state=STATE_CANDIDATE,
                )
                if should_prop:
                    proposals.append({"entry": entry.to_dict(), "auto_confirmed": False, "propose": True})

    return proposals


def detect_repeated_workflow_skill(
    *,
    episode: EpisodeRecord,
    recent_episodes: list[dict[str, Any]],
    memory_store: MemoryStore,
) -> Optional[SkillProposal]:
    """Propose a declarative Markdown Skill ONLY after >= 2 consecutive verified-passed runs."""
    sig = (episode.workflow_signature or "").strip()
    if not sig or episode.writes_count <= 0 or episode.undone or episode.verify_status != "passed":
        return None
    parts = [p for p in sig.split("+") if p]
    if len(parts) < 2:
        return None

    # Walk matching-signature write episodes from newest backwards: require an UNBROKEN consecutive streak
    # of verified-passed, non-undone executions (rejecting success -> fail -> success and unverified 'none' runs!)
    history = list(recent_episodes)
    if not history or (episode.turn_id and history[-1].get("turn_id") != episode.turn_id):
        history.append(episode.to_dict())
    same_sig = [
        ep
        for ep in history
        if ep.get("workflow_signature") == sig and int(ep.get("writes_count") or 0) > 0
    ]
    streak: list[dict[str, Any]] = []
    for ep in reversed(same_sig):
        if ep.get("undone") or ep.get("verify_status") != "passed":
            break
        streak.append(ep)
    if len(streak) < 2:
        return None
    matches = list(reversed(streak))

    slug = "workflow_" + "_".join(parts[:3]).lower()
    existing_skills = memory_store.list_custom_skills(tech_id=episode.tech_id)
    if any(s.get("slug", "").lower() == slug for s in existing_skills):
        return None

    scope = SCOPE_TECH if episode.tech_id else SCOPE_GLOBAL
    scope_id = episode.tech_id if episode.tech_id else "global"
    layers_seen = list(
        dict.fromkeys(
            ly for ep in matches[-3:] for ly in (ep.get("touched_layers") or []) if str(ly).strip()
        )
    )
    prims_seen = list(
        dict.fromkeys(
            pr for ep in matches[-3:] for pr in (ep.get("primitives_used") or []) if str(pr).strip()
        )
    )
    sample_prompts = [sanitize_memory_text(ep.get("user_text") or "", 80) for ep in matches[-2:] if ep.get("user_text")]
    title = "自定义组合模板：%s" % " + ".join(prims_seen or parts[:3])
    md_lines = [
        "# %s" % title,
        "",
        "- **适用范围**：`%s`（由连续 %d 次成功绘版轨迹自动提炼）" % (scope, len(matches)),
        "- **核心原语 / 工具链**：`%s`" % (" → ".join(parts)),
        "- **常用图层**：%s" % (", ".join("`%s`" % l for l in layers_seen[:8]) if layers_seen else "沿用当前版图图层"),
        "",
        "## 典型触发场景",
    ]
    for sp in sample_prompts:
        md_lines.append("- %s" % sp)
    md_lines.extend(
        [
            "",
            "## 推荐施工步骤",
            "1. 调用 `layout_inspect` 与 `region_occupancy` 确认空闲区域与 `dbu`。",
            "2. 优先创建/复用独立子单元（Cell-First），依次调用 `%s` 生成参数化结构。"
            % ("`, `".join(prims_seen or parts[:3])),
            "3. 写入后执行 `layout_verify` 核对网格与间距，并按需 `view_navigate` + `view_screenshot` 视觉巡检。",
            "4. 默认仅留在内存画布并输出交付卡，不擅自存盘。",
        ]
    )
    return SkillProposal(
        slug=slug,
        title=title,
        summary="检测到你已成功复用「%s」流程 %d 次，可沉淀为专属技能模板" % (" + ".join(prims_seen or parts[:3]), len(matches)),
        scope=scope,
        scope_id=scope_id,
        markdown_body="\n".join(md_lines),
        evidence_count=len(matches),
        workflow_signature=sig,
    )


def run_post_turn_reflection(
    *,
    episode: EpisodeRecord,
    previous_episode: Optional[dict[str, Any]],
    recent_episodes: list[dict[str, Any]],
    memory_store: MemoryStore,
    access_mode: str = "approve",
    provider_factory: Optional[Callable[[], Any]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """Run fast deterministic reflection + optional low-cost async LLM distillation + skill detection."""
    settings = memory_store.load_settings()
    if not settings.get("learning_enabled", True):
        return {"proposals": [], "skill_proposal": None}

    proposals = extract_deterministic_proposals(
        episode=episode,
        previous_episode=previous_episode,
        memory_store=memory_store,
    )

    # Optional event-driven LLM reflection ONLY when:
    # - not in secure mode (zero outbound egress)
    # - not ephemeral
    # - high-signal event occurred and deterministic extractor didn't already capture it
    has_signal = bool(
        episode.rejected_tools
        or episode.canvas_delta
        or (previous_episode and previous_episode.get("undone") and episode.writes_count > 0)
    )
    if (
        has_signal
        and not proposals
        and access_mode != "secure"
        and provider_factory is not None
        and not is_ephemeral_utterance(episode.user_text)
        and not (cancel_check and cancel_check())
    ):
        try:
            provider = provider_factory()
            brief = json.dumps(
                {
                    "user_text": episode.user_text,
                    "touched_layers": episode.touched_layers,
                    "primitives_used": episode.primitives_used,
                    "rejected_tools": episode.rejected_tools,
                    "canvas_delta": episode.canvas_delta,
                    "previous_undone": bool(previous_episode and previous_episode.get("undone")),
                },
                ensure_ascii=False,
            )
            turn = provider.stream_turn(
                [
                    {"role": "system", "content": _REFLECTOR_SYSTEM},
                    {"role": "user", "content": brief},
                ],
                tools=None,
                effort="none",
            )
            raw_txt = (turn.content or "").strip()
            m = re.search(r"\{.*\}", raw_txt, re.S)
            if m and not (cancel_check and cancel_check()):
                parsed = json.loads(m.group(0))
                for item in (parsed.get("items") or [])[:2]:
                    if not isinstance(item, dict):
                        continue
                    kind = str(item.get("kind") or KIND_PREF).strip().lower()
                    scope = str(item.get("scope") or SCOPE_TECH).strip().lower()
                    if scope == SCOPE_TECH and not episode.tech_id:
                        scope = SCOPE_PROJECT
                    sid = "global" if scope == SCOPE_GLOBAL else (episode.tech_id if scope == SCOPE_TECH else episode.project_id)
                    title = str(item.get("title") or "").strip()
                    content = str(item.get("content") or "").strip()
                    if not title or not content or is_ephemeral_utterance(content):
                        continue
                    entry, should_prop = memory_store.upsert_entry(
                        kind=kind,
                        scope=scope,
                        scope_id=sid,
                        title=title,
                        content=content,
                        situation=str(item.get("situation") or ""),
                        avoid=str(item.get("avoid") or ""),
                        tags=[str(t) for t in (item.get("tags") or []) if str(t).strip()],
                        provenance="async_reflection",
                        initial_state=STATE_CANDIDATE,
                    )
                    if should_prop:
                        proposals.append({"entry": entry.to_dict(), "auto_confirmed": False, "propose": True})
        except Exception:
            pass

    skill_prop = detect_repeated_workflow_skill(
        episode=episode,
        recent_episodes=recent_episodes,
        memory_store=memory_store,
    )
    return {
        "proposals": proposals,
        "skill_proposal": skill_prop.to_dict() if skill_prop is not None else None,
    }
