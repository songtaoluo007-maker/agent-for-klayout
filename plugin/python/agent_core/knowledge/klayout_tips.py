"""Searchable practitioner KLayout tips & menu reference (on-demand tool, never blocks LLM)."""

from __future__ import annotations

import re
from typing import Any

KLAYOUT_TIPS: list[dict[str, Any]] = [
    {
        "id": "edit_mode",
        "title": "进入编辑模式（Edit Mode）",
        "tags": ["编辑模式", "只读", "viewer", "edit mode", "-e"],
        "body": (
            "KLayout 默认常为只读查看器，工具栏缺少绘制工具。需用命令行 `klayout_app.exe -e` 启动，"
            "或在 File → Setup → Application → Editing Mode 勾选 Use Editing Mode by default 后重启。"
        ),
    },
    {
        "id": "edit_in_place",
        "title": "Edit in Place 与选中顶层实例",
        "tags": ["edit in place", "一起变", "实例", "子单元", "select top level", "层次"],
        "body": (
            "默认是 Edit in Place：直接点进子单元图形修改会改动子 cell 定义，导致所有实例同步变化。"
            "若只改当前实例的位置/旋转/阵列属性，应勾选 View → Select Top Level Objects 或将层次深度调浅到可见 cell 框后再选。"
        ),
    },
    {
        "id": "array_aref",
        "title": "阵列是 Cell（AREF）而非 Layer，及拆分单颗",
        "tags": ["阵列", "aref", "array", "resolve arrays", "make cell variants", "斜阵列", "单颗"],
        "body": (
            "GDS 阵列（AREF）是针对 Cell 的实例化阵列，不是针对某一层做阵列。周期必须大于单元尺寸以免重叠。"
            "若需单独修改阵列中的某一颗，使用 Edit → Selection → Resolve Arrays 拆散为独立实例，"
            "或 Make Cell Variants 派生副本。斜向（非正交）阵列送光罩前通常也需先 Resolve Arrays。"
        ),
    },
    {
        "id": "circle_and_text_mask",
        "title": "圆、弧与上掩模文字（PCell 与固化）",
        "tags": ["圆", "circle", "文字", "text", "掩模", "mask", "pcell", "static", "basic"],
        "body": (
            "GDSII 没有原生圆图元，且普通 Text 对象默认仅作标注不上掩模。"
            "标准做法是使用 Basic 库的 PCell（BASIC.CIRCLE、BASIC.ARC、BASIC.DONUT、BASIC.TEXT、BASIC.ROUND_PATH），"
            "流片/送光罩前执行 Convert to Static Cell 固化为静态多边形（本 Agent 的 `place_pcell` 支持一键固化）。"
        ),
    },
    {
        "id": "dbu_and_grid",
        "title": "数据库单位（DBU）与制造网格",
        "tags": ["dbu", "database unit", "网格", "grid", "snap", "dxf", "单位"],
        "body": (
            "用户面对的坐标单位是 µm，常见 dbu=0.001（1 nm）。画完图后切勿直接修改 Database Unit，否则所有多边形会按比例整体缩放。"
            "从 AutoCAD 导入 DXF 时常出现 1000 倍单位偏差，需在 File → Reader Options → DXF 核对缩放比例。"
            "网格显示：View → Show Grid；绘制格点：Edit → Editor Options (F3) → Editor grid。"
        ),
    },
    {
        "id": "lyp_and_layers",
        "title": "图层样式（.lyp）、显示开关与清层",
        "tags": ["lyp", "层颜色", "layer properties", "隐藏", "空层", "clear layer", "session"],
        "body": (
            "Layers 面板的显示开关、颜色与花纹（stipple）只影响显示，不写入 GDS。"
            "要保存配色与可见性，使用 File → Save Layer Properties（.lyp，同名 .lyp 可随 GDS 自动加载）或 File → Save Session（.lys）。"
            "隐藏图层不等于删图形；真正清空一层图形需 Edit → Layer → Clear Layer（或本 Agent 的 `edit_modify`）。"
        ),
    },
    {
        "id": "hierarchy_levels",
        "title": "层次显示深度（Hierarchy Levels）与下钻",
        "tags": ["levels", "层次", "消失", "descend", "ascend", "top level", "full hierarchy", "show as new top"],
        "body": (
            "阵列或子单元看起来“消失”只剩外框时，多半是 Hierarchy Levels 调浅了。"
            "可用 Display → Full Hierarchy（快捷键 *）看全层次，Increment/Decrement Hierarchy（+/-）逐级增减，"
            "Display → Descend / Ascend 带上下文下钻/返回；Cells 右键 Show As New Top 可将某子单元临时当顶层查看。"
        ),
    },
    {
        "id": "oasis_vs_gds",
        "title": "OASIS（.oas）与 GDSII（.gds）选择",
        "tags": ["oasis", "oas", "gds", "格式", "另存为", "save as"],
        "body": (
            "OASIS 体积更小且原生保留层名，适合编辑与大容量芯片；部分直写/掩模机台（如 Heidelberg MLA）仍要求 GDSII，"
            "可在编辑期用 OASIS，交付前通过 File → Save As 或 `save_layout` 导出为 GDS。"
        ),
    },
    {
        "id": "boolean_size_xor",
        "title": "布尔运算、胀缩（Size）、合并与 XOR 比对",
        "tags": ["布尔", "boolean", "merge", "size", "胀缩", "xor", "diff", "倒角", "round corners"],
        "body": (
            "层间布尔（AND/OR/NOT/XOR）：Edit → Layer → Boolean Operations（或本 Agent `geometry_boolean`）；"
            "胀缩偏置：Edit → Layer → Size；倒圆角：Edit → Selection → Round Corners；"
            "两版图几何差异比对：Tools → XOR Tool（或 `layout_verify` / `geometry.cell_xor`）。"
        ),
    },
    {
        "id": "drc_lvs_25d",
        "title": "DRC、LVS、追网与 2.5D 视图",
        "tags": ["drc", "lvs", "trace net", "追网", "2.5d", "立体", "marker", "fill", "填充"],
        "body": (
            "KLayout 内置层次化 DRC（Tools → DRC，支持 deep 模式）和 LVS（Tools → LVS）引擎，"
            "本 Agent 可直接通过 `drc_run` 执行项目 `.drc` 或定制线宽/间距检查。"
            "2.5D 截面立体预览在 Tools → 2.5d View（需指定各层 z 高度）；Dummy Fill 在 Edit → Utilities → Fill；"
            "电气追网在 Tools → Trace Net。"
        ),
    },
    {
        "id": "navigation_selection",
        "title": "常用画布交互（多选、原点轴、尺子、底图、书签）",
        "tags": ["shift", "多选", "原点", "axis", "尺子", "ruler", "底图", "image", "书签", "bookmark", "partial", "tap"],
        "body": (
            "KLayout 多选按 Shift（不是 Ctrl）；右键拉框放大，Shift+右键拖动平移；"
            "显示 (0,0) 原点轴：Preferences → Display → Background → Axis；"
            "改单个顶点/边用工具栏 Partial；加光学/SEM 底图对齐用 Edit → Add Image；"
            "标尺不进 GDS，可用 Edit → Clear All Rulers 清除，本 Agent 亦可通过 `port_anchor_mark` 添加测量标尺。"
        ),
    },
]


def search_tips(query: str, limit: int = 3) -> list[dict[str, Any]]:
    raw = (query or "").strip().lower()
    if not raw:
        return KLAYOUT_TIPS[: max(1, int(limit))]
    tokens = [t for t in re.split(r"[\s,，。？?、/]+", raw) if t]
    scored: list[tuple[int, dict[str, Any]]] = []
    for tip in KLAYOUT_TIPS:
        haystack = (
            tip["title"].lower()
            + " "
            + " ".join(str(t).lower() for t in tip["tags"])
            + " "
            + tip["body"].lower()
        )
        score = 0
        for tag in tip["tags"]:
            t_low = str(tag).lower()
            if t_low in raw:
                score += 6
        for tok in tokens:
            if tok in haystack:
                score += 2
        if score > 0:
            scored.append((score, tip))
    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    if not scored:
        return KLAYOUT_TIPS[: max(1, min(2, int(limit)))]
    return [item[1] for item in scored[: max(1, int(limit))]]
