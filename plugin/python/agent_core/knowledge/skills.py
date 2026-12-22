"""Pluggable vertical domain skills and user/project tech profile discovery.

Progressive disclosure design (Claude Code / gdsfactory style):
- Static L0 SYSTEM_PROMPT stays compact and cache-stable across all domains.
- Built-in vertical skills (IC/Analog/TEG, Silicon Photonics, MEMS/Nanodevice)
  and user/project custom skills/tech configs are listed by name and loaded on
  demand via `load_domain_skill`, never inventing customer foundry PDK rules.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from ..session_store import store_root

BUILTIN_SKILLS: dict[str, dict[str, Any]] = {
    "ic_analog_teg": {
        "id": "ic_analog_teg",
        "title": "IC / 模拟 / TEG 测试结构设计规范",
        "summary": "焊盘阵（GS/GSG）、护环与衬底接触、过孔阵包边、匹配结构与 TEG 布局经验",
        "tags": ["ic", "analog", "teg", "esd", "pad", "guard ring", "via", "matching", "cmos"],
        "body": """### IC / 模拟 / TEG 版图设计要点
1. **焊盘与探针排布（GS / GSG / Pad Row）**：
   - 先核对现有版图是否已有现成焊盘 Cell（如 `ESD_CT_Pad_*`），优先用 `place_instance` 复用并保持已有列距（pitch）。
   - 新建焊盘 Cell 时，原点设在焊盘中心，金属层与钝化开窗（Passivation Opening）同心对齐并留出开窗内缩量（如用户未指定则先通过 `ask_user` 确认）。
2. **护环（Guard Ring）与隔离**：
   - 使用 `draw_parametric(primitive="guard_ring")` 四边无重叠拼接，可叠加多层金属与 stitched via array；若需信号引出，用 `opening_side` + `opening_width_um` 预留开口。
3. **过孔阵与大电流互连**：
   - 严禁只打单颗过孔承载大电流；使用 `via_array` 在重叠区居中铺满过孔阵并确保上下金属包边（enclosure）。
4. **模拟匹配与对称性**：
   - 差分对、电阻/叉指电容（`meander` / `interdigitated`）优先封装为独立对称子单元；两侧可留 dummy 结构减少刻蚀边缘效应。
5. **验收重点**：
   - 核查新结构与原有电路的安全间距（`layout_verify`）、网格对齐（`dbu`）以及项目自带的 `.drc` 规则（`drc_run`）。
""",
    },
    "silicon_photonics": {
        "id": "silicon_photonics",
        "title": "硅光 PIC（光子集成电路）版图设计规范",
        "summary": "波导弯曲半径、光纤阵列 pitch（127/250 µm）、锥形过渡、端口对齐与热光隔离",
        "tags": ["photonics", "pic", "waveguide", "波导", "硅光", "grating", "coupler", "taper", "ring", "mzi"],
        "body": """### 硅光 PIC 版图设计要点
1. **光学 I/O 与 Floorplan 优先**：
   - 光栅耦合器（Grating Coupler）或边缘耦合器（Edge Coupler）优先沿芯片边缘按标准光纤阵列周期（常见 `127 µm` 或 `250 µm`，以用户/工艺要求为准）排布。
2. **波导弯曲与过渡**：
   - 波导转弯禁止 90° 尖角！使用 `place_pcell(pcell="ROUND_PATH")` 或 `geometry_compute` 生成平滑圆弧/Euler 弯道，并严格遵守最小弯曲半径约束（绝不私自猜测，缺失时通过 `ask_user` 确认）。
   - 宽窄波导连接使用 `draw_parametric(primitive="taper")` 实现绝热线性过渡。
3. **端口驱动组装与路由走廊**：
   - 关键光口用 `port_anchor_mark(action="mark_port", port_type="optical")` 标记位置与朝向（0/90/180/270°），主干波导预留独立走线走廊，避免无意交叉。
4. **热光相移器与金属隔离**：
   - 微加热器（Heater）与金属电极跨接波导时需注意层间氧化层与最小水平间距，防止金属光学吸收损耗及相邻器件热串扰。
5. **掩模固化与验收**：
   - 使用 PCell 生成圆环/弯波导后，如面向流片可开启 `convert_to_static=true`；完成后聚焦波导接口做 `view_screenshot` 检查是否出现微小断口或错位。
""",
    },
    "mems_nanodevice": {
        "id": "mems_nanodevice",
        "title": "MEMS / 2D 材料微纳器件光刻掩模设计规范",
        "summary": "多级光刻套刻对准标、微米电极扇出至百微米焊盘、掩模文字固化与机台兼容性",
        "tags": ["mems", "nanodevice", "2d", "graphene", "hall bar", "微纳", "光刻", "套刻", "对准标", "ebl", "mla"],
        "body": """### MEMS / 微纳器件光刻掩模设计要点
1. **套刻对准标（Alignment Marks & Fiducials）**：
   - 多步光刻（如 EBL + UV 光刻）必须规划粗/精两级对准标：使用 `draw_parametric(primitive="alignment_mark")` 生成十字标（`cross`）与非对称角标（`corner_fids` 缺省 `NE` 角防晶圆装反）。
2. **多级引线扇出（Fine-to-Coarse Fanout）**：
   - 器件核心区细电极（亚微米~数微米）先经 `taper` 过渡到中继走线，再经 `bus_route` 或 `route_auto(strategy="fanout_bundle")` 扇出至外围百微米级引线键合焊盘（`pad_array`），避免细线长距离跨场带来高串联电阻或断线风险。
3. **上掩模文字与编号**：
   - 普通 GDS `Text` 默认仅作查看标注、**不会曝光上掩模**！芯片编号/器件 ID 必须用 `place_pcell(pcell="TEXT", convert_to_static=True)` 生成静态多边形文字。
4. **掩模机与直写机兼容（如 Heidelberg MLA / EBL）**：
   - 所有圆形、弧形与文字在交付前固化为静态多边形；避免非正交斜阵列直接送机台；优先保留清晰层次方便按层分次曝光。
5. **防刻蚀/释放检查**：
   - 对释放孔、镂空窗或电极间窄缝，用 `geometry_boolean(op="not")` 精确成型，并通过 `drc_run(quick_rules=...)` 验证关键最小线宽与缝宽。
""",
    },
    "display_panel": {
        "id": "display_panel",
        "title": "显示面板（OLED / Micro-LED / TFT Panel）版图设计规范",
        "summary": "像素阵列、GOA 边框驱动、Fanout 等长/等阻扇出、FPC Bonding 焊盘与多层遮光/过孔检查",
        "tags": ["panel", "display", "oled", "microled", "tft", "goa", "fanout", "bonding", "fpc", "pixel", "面板", "扇出", "邦定"],
        "body": """### 显示面板（Display Panel）版图设计要点
1. **大图分层与工艺先行**：
   - 面板 GDS 常含 50~100+ 图层与上百个层次单元（Pixel / GOA / Fanout / Bonding / TEG）。动笔前先调用 `tech_inspect` 解析 `.lyp` 层名与 `.drc` 规则，再用 `cell_tree(top_only=True)` 厘清主分区。
2. **Fanout 扇出与等长匹配**：
   - 驱动 IC / FPC Bonding 区到像素列（Data/Scan）的扇出走线优先使用 `route_auto(strategy="fanout_bundle", length_match=True)` 或 `draw_parametric(primitive="bus_route")` 保持单调不交叉，并控制各通道阻抗/线长偏差。
3. **GOA 与边框走线避障**：
   - 窄边框区电源主干（VDD/VSS）与 GOA 时钟线密集，新增走线务必显式传入同层 `obstacle_layers`，使用 `route_auto(strategy="obstacle_avoid", angle_mode="fortyfive")` 或 `manhattan` 避让，绝不盲穿既有总线。
4. **Bonding Pad / 测试焊盘**：
   - 优先复用面板原有 Bonding/TEG 单元（`place_instance`），保持标准探针 pitch；金属与绝缘层开窗对齐后执行 `drc_run` 检查最小间距与包边。
5. **局部隔离巡检**：
   - 面对 70 层级大版图，视觉复核务必使用 `visual_inspect(isolate_layers=[...])` 仅独显相关的 2~4 层并聚焦局部窗口，防止全层叠加遮挡。
""",
    },
}


def _discover_custom_files(layout_path: str = "", tech_id: str = "") -> list[dict[str, Any]]:
    """Discover optional user-global, tech-scoped, or project-local domain skills / tech profiles."""
    found: list[dict[str, Any]] = []
    search_dirs: list[tuple[str, Path]] = []

    # 1. User-global custom skills under ~/KLayout/agent_channel/skills/
    global_skills = store_root() / "skills"
    if global_skills.is_dir():
        search_dirs.append(("global", global_skills))

    # 1b. Tech/PDK-scoped distilled or user-authored skills under ~/KLayout/agent_channel/tech/<tech_id>/skills/
    if tech_id:
        tech_skills = store_root() / "tech" / tech_id / "skills"
        if tech_skills.is_dir():
            search_dirs.append(("tech", tech_skills))

    # 2. Project-local skills / tech config under inferred GDS project root
    if layout_path and layout_path != "unsaved":
        try:
            from project_files import find_project_root

            root = find_project_root(layout_path)
            if root is not None:
                for tech_name in ("klayout_tech.json", "tech_profile.json", "klayout_agent.md"):
                    p = root / tech_name
                    if p.is_file() and p.stat().st_size <= 100_000:
                        found.append(
                            {
                                "id": "project:" + p.stem,
                                "title": "当前工程工艺/规范配置 (%s)" % p.name,
                                "summary": "来自当前工程根目录的 %s（真实项目配置）" % p.name,
                                "scope": "project",
                                "path": str(p),
                            }
                        )
                proj_skills = root / ".klayout-agent" / "skills"
                if proj_skills.is_dir():
                    search_dirs.append(("project", proj_skills))
        except Exception:
            pass

    for scope, folder in search_dirs:
        try:
            entries = sorted(folder.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        scope_label = {"project": "工程", "tech": "当前工艺", "global": "本机"}.get(scope, "本机")
        for item in entries[:16]:
            if not item.is_file() or item.suffix.lower() not in (".md", ".txt", ".json"):
                continue
            try:
                if item.stat().st_size > 100_000:
                    continue
            except OSError:
                continue
            found.append(
                {
                    "id": "%s:%s" % (scope, item.stem),
                    "title": "%s 领域配置 (%s)" % (scope_label, item.name),
                    "summary": "可扩展技能/工艺文件 `%s`" % item.name,
                    "scope": scope,
                    "path": str(item),
                }
            )
    return found


def list_available_skills(layout_path: str = "", tech_id: str = "") -> list[dict[str, str]]:
    out = [
        {"id": s["id"], "title": s["title"], "summary": s["summary"], "scope": "builtin"}
        for s in BUILTIN_SKILLS.values()
    ]
    for item in _discover_custom_files(layout_path, tech_id=tech_id):
        out.append(
            {
                "id": item["id"],
                "title": item["title"],
                "summary": item["summary"],
                "scope": item["scope"],
            }
        )
    return out


def load_skill(skill_id: str, layout_path: str = "", tech_id: str = "") -> Optional[dict[str, Any]]:
    key = (skill_id or "").strip().lower()
    if not key:
        return None
    if key in BUILTIN_SKILLS:
        s = BUILTIN_SKILLS[key]
        return {"id": s["id"], "title": s["title"], "scope": "builtin", "content": s["body"]}

    # Match custom discovered files by exact id or stem
    for item in _discover_custom_files(layout_path, tech_id=tech_id):
        if item["id"].lower() == key or Path(item["path"]).stem.lower() == key:
            p = Path(item["path"])
            try:
                text = p.read_text(encoding="utf-8", errors="replace")[:16_000]
                if p.suffix.lower() == ".json":
                    # Validate & pretty-format JSON tech profile cleanly
                    parsed = json.loads(text)
                    text = json.dumps(parsed, ensure_ascii=False, indent=2)
            except Exception as exc:
                return {"id": item["id"], "title": item["title"], "scope": item["scope"], "content": "读取失败：%s" % exc}
            return {"id": item["id"], "title": item["title"], "scope": item["scope"], "content": text}

    # Fuzzy fallback over builtin tags
    for s in BUILTIN_SKILLS.values():
        if any(t in key or key in t for t in s["tags"]):
            return {"id": s["id"], "title": s["title"], "scope": "builtin", "content": s["body"]}
    return None
