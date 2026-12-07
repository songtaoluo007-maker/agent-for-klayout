"""L1.5 craft skill: practitioner 心得 as retrieval, 0-round answers, submit guards."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "python"))

from craft import (  # noqa: E402
    CRAFT_MARK,
    CraftHit,
    dispatch,
    format_craft,
    guard_submit,
)
from job_card import CAPSULE_MAP  # noqa: E402


def test_format_craft_is_practitioner_not_manual_or_pdk():
    text = format_craft("查询版图")
    assert text.startswith(CRAFT_MARK)
    assert "官网手册" in text
    assert "客户 PDK" in text
    assert "insert_instance" in text
    assert "Edit in place" in text
    assert "AREF" in text
    assert "doc.html" not in text
    assert "不得重叠" not in text
    assert "设计规则" not in text
    assert len(text) <= 900


def test_format_craft_retrieves_lyp_extra():
    text = format_craft("层颜色怎么存")
    assert ".lyp" in text
    assert text.count("- ") >= 6


def test_dispatch_skips_exact_capsules():
    for name in CAPSULE_MAP:
        assert dispatch(name) is None
    assert dispatch("按现有阵列再放一排") is None
    assert dispatch("帮我按已有单元放置") is None
    assert dispatch("查询当前版图") is None
    assert dispatch("读一下当前工程源码") is None
    assert dispatch("验收刚才") is None
    assert dispatch("保存版图") is None
    assert dispatch("当前画布里是什么") is None
    assert dispatch("放置单元") is None
    assert dispatch("在当前视口中心画一个 10 微米的方块到 2/0") is None
    assert dispatch("看选中") is None
    assert dispatch("画多边形 0,0 30,0 15,25 到 2/0") is None
    assert dispatch("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地") is None
    assert dispatch("把 ESD_CT_Pad_33 按现有 190 µm 列距放到北侧空地") is None
    assert dispatch("按现有阵列再往西放一排") is None
    assert dispatch("查询一下当前版图") is None
    assert dispatch("左侧再放一排") is None
    assert dispatch("再往西放一排") is None
    assert dispatch("往西放一排") is None
    assert dispatch("再往左放一排") is None
    assert dispatch("往左放一排") is None
    assert dispatch("再往东放一排") is None
    assert dispatch("往右放一排") is None
    assert dispatch("再往北放一排") is None
    assert dispatch("往南放一排") is None
    assert dispatch("复刻当前选中") is None
    assert dispatch("看一下全图") is None
    assert dispatch("撤销一下") is None
    assert dispatch("看一下选中") is None
    assert dispatch("放大一下选中") is None
    assert dispatch("画方块") is None
    assert dispatch("画矩形") is None
    assert dispatch("撤销三步") is None
    assert dispatch("撤销上一步") is None
    assert dispatch("往回撤一步") is None
    assert dispatch("有哪些层") is None
    assert dispatch("插入矩形") is None
    assert dispatch("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左边空地") is None
    assert dispatch("把 ESD_CT_Pad_33 按现有 190 µm 列距放到左边的空白处") is None


def test_dispatch_industrial_brief_complete_is_not_stolen():
    assert dispatch("按规格画\n层 2/0 矩形 0,0,40,8\n层 8/0 多边形 0,0 20,0 10,6") is None
    text = format_craft("按规格画\n层 2/0 矩形 0,0,10,20")
    assert "缺一行" in text
    assert len(text) <= 900
    assert "缺一行" not in format_craft("查询版图")


def test_dispatch_industrial_brief_missing_does_not_write():
    hit = dispatch("按规格画\n层 2/0 多边形 0,0 10,0")
    assert isinstance(hit, CraftHit)
    assert hit.kind == "refuse"
    assert "没有写入" in hit.spoken
    assert "至少 3 个" in hit.spoken
    asked = dispatch("按规格画怎么写")
    assert asked is not None and asked.kind == "refuse" and "没有写入" in asked.spoken
    assert dispatch("怎么对齐") is None
    assert dispatch("怎么放大") is None
    assert dispatch("保存版图") is None
    assert dispatch("画多边形 0,0 30,0 15,25 到 2/0") is None


def test_dispatch_howto_typed_polygon_without_points():
    hit = dispatch("怎么画多边形")
    assert isinstance(hit, CraftHit)
    assert hit.kind == "howto"
    assert "0,0 30,0 15,25" in hit.spoken
    assert "不要只说" in hit.spoken
    assert dispatch("画多边形") is None
    poly = dispatch("多边形怎么画")
    assert isinstance(poly, CraftHit)
    assert poly.kind == "howto"
    assert "0,0 30,0 15,25" in poly.spoken
    tri = dispatch("三角形怎么画")
    assert tri is not None
    assert "0,0 30,0 15,25" in tri.spoken


def test_dispatch_howto_edit_in_place():
    hit = dispatch("为什么改一个全变了")
    assert isinstance(hit, CraftHit)
    assert hit.kind == "howto"
    assert "Edit in place" in hit.spoken
    assert "Select top level objects" in hit.spoken


def test_dispatch_refuse_circle_and_layer_array():
    circle = dispatch("画个圆")
    assert circle is not None
    assert "没有圆图元" in circle.spoken
    asked = dispatch("圆怎么画")
    assert asked is not None
    assert asked.kind == "howto"
    assert "没有圆图元" in asked.spoken
    assert "insert_pcell" in circle.spoken
    layer = dispatch("把 2/0 层阵列一下")
    assert layer is not None
    assert "不是某一层" in layer.spoken or "不是某一层" in format_craft()
    assert "cell" in layer.spoken


def test_dispatch_howto_axis_dxf_shift_slant():
    axis = dispatch("原点轴怎么开")
    assert isinstance(axis, CraftHit)
    assert "Axis" in axis.spoken
    where = dispatch("原点在哪")
    assert where is not None
    assert "Axis" in where.spoken
    show = dispatch("原点怎么显示")
    assert show is not None
    assert "(0,0)" in show.spoken
    dxf = dispatch("DXF 为什么错 1000 倍")
    assert dxf is not None
    assert "Reader Options" in dxf.spoken
    tight = dispatch("dxf为什么错1000倍")
    assert tight is not None
    assert "Reader Options" in tight.spoken
    unit = dispatch("dbu是什么")
    assert unit is not None
    assert "Database Unit" in unit.spoken
    stuck = dispatch("为什么改不了图")
    assert stuck is not None
    assert "编辑模式" in stuck.spoken
    shift = dispatch("多选是 Ctrl 吗")
    assert shift is not None
    assert "Shift" in shift.spoken
    slant = dispatch("斜阵列怎么送光罩")
    assert slant is not None
    assert "Resolve Arrays" in slant.spoken
    ruler = dispatch("尺子怎么用")
    assert ruler is not None
    assert "µm" in ruler.spoken
    hidden = dispatch("怎么隐藏一层")
    assert hidden is not None
    assert "不改 GDS" in hidden.spoken
    unit_name = dispatch("坐标单位是什么")
    assert unit_name is not None
    assert "µm" in unit_name.spoken
    turn = dispatch("怎么旋转实例")
    assert turn is not None
    assert "Edit in place" in turn.spoken
    rows = dispatch("阵列行列怎么改")
    assert rows is not None
    assert "Select top level objects" in rows.spoken
    gap = dispatch("间距小于单元怎么办")
    assert gap is not None
    assert "周期必须大于" in gap.spoken
    note = dispatch("文字工具是注释吗")
    assert note is not None
    assert "多边形" in note.spoken
    flat = dispatch("为什么不能打平")
    assert flat is not None
    assert flat.kind == "refuse"
    assert "flatten" in flat.spoken
    redo = dispatch("怎么重做")
    assert redo is not None
    assert "没有重做" in redo.spoken
    levels = dispatch("层次在哪调")
    assert levels is not None
    assert "Hierarchy Levels" in levels.spoken
    panes = dispatch("cells在哪")
    assert panes is not None
    assert "Cells" in panes.spoken
    star = dispatch("星号是什么意思")
    assert star is not None
    assert "星号" in star.spoken
    nano = dispatch("微米还是纳米")
    assert nano is not None
    assert "µm" in nano.spoken
    gone = dispatch("怎么删除选中")
    assert gone is not None
    assert "Delete" in gone.spoken
    grid = dispatch("网格怎么开")
    assert grid is not None
    assert "Show Grid" in grid.spoken
    where_grid = dispatch("grid在哪")
    assert where_grid is not None
    assert "Grids" in where_grid.spoken
    snap = dispatch("捕捉怎么开")
    assert snap is not None
    assert "Editor grid" in snap.spoken
    save_as = dispatch("另存为怎么做")
    assert save_as is not None
    assert "Save As" in save_as.spoken
    export_gds = dispatch("怎么导出gds")
    assert export_gds is not None
    assert "保存版图" in export_gds.spoken
    assert "另存" in export_gds.spoken
    assert dispatch("保存版图") is None
    assert dispatch("保存一下版图") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转怎么做") is None
    assert dispatch("按已有单元放置到现场原点") is None


def test_dispatch_howto_boolean_layer_partial_drc_path():
    boolean = dispatch("两层怎么做布尔")
    assert boolean is not None
    assert "Boolean Operations" in boolean.spoken
    merge = dispatch("怎么合并多边形")
    assert merge is not None
    assert "Merge" in merge.spoken
    assert "至少 3 个" not in merge.spoken
    xor = dispatch("两张版图怎么比")
    assert xor is not None
    assert "XOR Tool" in xor.spoken
    layer = dispatch("怎么换层")
    assert layer is not None
    assert "Change Layer" in layer.spoken
    number = dispatch("层号怎么改")
    assert number is not None
    assert "Edit Layer Specification" in number.spoken
    vertex = dispatch("怎么改顶点")
    assert vertex is not None
    assert "Partial" in vertex.spoken
    one = dispatch("只改一个顶点")
    assert one is not None
    assert "Partial" in one.spoken
    assert "AREF" not in one.spoken
    drc = dispatch("drc怎么跑")
    assert drc is not None
    assert "不跑 DRC" in drc.spoken
    rules = dispatch("设计规则在哪")
    assert rules is not None
    assert "客户规则" in rules.spoken
    path = dispatch("路径怎么画")
    assert path is not None
    assert "Path" in path.spoken
    drawn = dispatch("画路径")
    assert drawn is not None
    assert drawn.kind == "refuse"
    assert "没有画路径" in drawn.spoken
    poly = dispatch("怎么画多边形")
    assert poly is not None
    assert "至少 3 个" in poly.spoken
    assert dispatch("画多边形 0,0 30,0 15,25 到 2/0") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("保存版图") is None
    assert dispatch("画个方块") is None
    assert dispatch("当前有哪些层") is None


def test_dispatch_howto_size_layer_fill_and_search():
    size = dispatch("这一层怎么加大")
    assert size is not None
    assert "Size" in size.spoken
    bias = dispatch("怎么偏置")
    assert bias is not None
    assert "µm" in bias.spoken
    clear = dispatch("清空一层")
    assert clear is not None
    assert "Clear Layer" in clear.spoken
    copy = dispatch("复制一层")
    assert copy is not None
    assert "Copy Layer" in copy.spoken
    drop = dispatch("怎么删除这一层")
    assert drop is not None
    assert "Delete Layer" in drop.spoken
    picked = dispatch("怎么删除选中")
    assert picked is not None
    assert "Delete" in picked.spoken
    assert "Clear Layer" not in picked.spoken
    corner = dispatch("倒角怎么做")
    assert corner is not None
    assert "Round Corners" in corner.spoken
    find = dispatch("怎么查找图形")
    assert find is not None
    assert "Search and Replace" in find.spoken
    fill = dispatch("怎么填充")
    assert fill is not None
    assert "Fill" in fill.spoken
    assert dispatch("无填充怎么看") is None
    everything = dispatch("怎么全选")
    assert everything is not None
    assert "Select All" in everything.spoken
    area = dispatch("面积怎么看")
    assert area is not None
    assert "Properties" in area.spoken
    props = dispatch("层属性怎么存")
    assert props is not None
    assert "Save Layer Properties" in props.spoken
    ruler = dispatch("尺子怎么用")
    assert ruler is not None
    assert "µm" in ruler.spoken
    assert "Clear All Rulers" not in ruler.spoken
    wipe = dispatch("尺子怎么清")
    assert wipe is not None
    assert "Clear All Rulers" in wipe.spoken
    cell = dispatch("把选中做成单元")
    assert cell is not None
    assert cell.kind == "refuse"
    assert "Make Cell" in cell.spoken
    assert "cell.create" in cell.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("放大选中") is None
    assert dispatch("拷贝选中") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("保存版图") is None


def test_dispatch_howto_view_chrome():
    texts = dispatch("字看不见")
    assert texts is not None
    assert "Show Texts" in texts.spoken
    mask = dispatch("字为什么不上掩模")
    assert mask is not None
    assert "insert_text" in mask.spoken
    assert "Show Texts" not in mask.spoken
    frame = dispatch("单元框怎么开")
    assert frame is not None
    assert "Show Cell Frames" in frame.spoken
    down = dispatch("怎么进入子单元")
    assert down is not None
    assert "Descend" in down.spoken
    up = dispatch("怎么回到上层")
    assert up is not None
    assert "Ascend" in up.spoken
    changed = dispatch("为什么点进去全变了")
    assert changed is not None
    assert "Edit in place" in changed.spoken
    assert "Descend" not in changed.spoken
    again = dispatch("别人改了怎么重新加载")
    assert again is not None
    assert "Reload" in again.spoken
    mark = dispatch("书签怎么留")
    assert mark is not None
    assert "Bookmark This View" in mark.spoken
    bird = dispatch("鸟瞰在哪")
    assert bird is not None
    assert "Navigator" in bird.spoken
    bg = dispatch("背景色怎么改")
    assert bg is not None
    assert "Background" in bg.spoken
    axis = dispatch("原点怎么显示")
    assert axis is not None
    assert "Axis" in axis.spoken
    shot = dispatch("截图怎么存")
    assert shot is not None
    assert "Screenshot" in shot.spoken
    panel = dispatch("再开一个窗口")
    assert panel is not None
    assert "New Panel" in panel.spoken
    keys = dispatch("快捷键怎么改")
    assert keys is not None
    assert "Customize Menu" in keys.spoken
    net = dispatch("怎么追网")
    assert net is not None
    assert "Trace Net" in net.spoken
    assert dispatch("当前画布里是什么") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("保存版图") is None


def test_dispatch_howto_view_history_and_import():
    back = dispatch("回到刚才的画面")
    assert back is not None
    assert "Previous State" in back.spoken
    assert "撤销" not in back.spoken
    top = dispatch("把这个单元当顶层")
    assert top is not None
    assert "Show As New Top" in top.spoken
    hide = dispatch("隐藏这个单元")
    assert hide is not None
    assert "Hide" in hide.spoken
    layer = dispatch("怎么隐藏一层")
    assert layer is not None
    assert "Save Layer Properties" in layer.spoken
    assert "Hide" not in layer.spoken
    image = dispatch("怎么加底图")
    assert image is not None
    assert "Add Image" in image.spoken
    marks = dispatch("drc结果在哪")
    assert marks is not None
    assert "Marker Browser" in marks.spoken
    drc = dispatch("drc怎么跑")
    assert drc is not None
    assert "不跑 DRC" in drc.spoken
    assert "Marker Browser" not in drc.spoken
    tech = dispatch("工艺怎么设")
    assert tech is not None
    assert "Technology Manager" in tech.spoken
    assert "不是客户 PDK" in tech.spoken
    gerber = dispatch("gerber怎么开")
    assert gerber is not None
    assert "Import" in gerber.spoken
    where = dispatch("宏在哪")
    assert where is not None
    assert where.kind == "howto"
    assert "Macro Development" in where.spoken
    run = dispatch("帮我跑宏")
    assert run is not None
    assert run.kind == "refuse"
    assert "exec.python" in run.spoken
    assert dispatch("怎么导出gds") is not None
    assert "Save As" in dispatch("怎么导出gds").spoken
    assert dispatch("验收刚才") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("怎么平移") is None
    assert dispatch("保存版图") is None
    assert dispatch("当前画布里是什么") is None


def test_dispatch_howto_mouse_and_overlay():
    mouse = dispatch("右键拉框放大")
    assert mouse is not None
    assert "Shift" in mouse.spoken
    drag = dispatch("拖动画布")
    assert drag is not None
    assert "不改图形" in drag.spoken
    turn = dispatch("画面转90")
    assert turn is not None
    assert "Global Transformation" in turn.spoken
    sync = dispatch("两个窗口一起动")
    assert sync is not None
    assert "Synchronized Views" in sync.spoken
    stack = dispatch("两张图叠在一起看")
    assert stack is not None
    assert "Same Panel" in stack.spoken
    xor = dispatch("两张版图怎么比")
    assert xor is not None
    assert "XOR Tool" in xor.spoken
    all_layers = dispatch("关掉所有层")
    assert all_layers is not None
    assert "Hide All" in all_layers.spoken
    one = dispatch("怎么隐藏一层")
    assert one is not None
    assert "Save Layer Properties" in one.spoken
    assert "Hide All" not in one.spoken
    stipple = dispatch("斜线填充怎么设")
    assert stipple is not None
    assert "Layer Toolbox" in stipple.spoken
    fill = dispatch("怎么填充")
    assert fill is not None
    assert "Utilities" in fill.spoken
    merge = dispatch("合并选中")
    assert merge is not None
    assert "Merge Shapes" in merge.spoken
    layer_merge = dispatch("怎么合并多边形")
    assert layer_merge is not None
    assert "Boolean Operations" in layer_merge.spoken or "Merge" in layer_merge.spoken
    assert "Merge Shapes" not in layer_merge.spoken
    dup = dispatch("原地复制")
    assert dup is not None
    assert "Duplicate" in dup.spoken
    find = dispatch("按名字找单元")
    assert find is not None
    assert "Select Cell" in find.spoken
    goto = dispatch("坐标怎么输入")
    assert goto is not None
    assert "Goto Position" in goto.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转怎么做") is None
    assert dispatch("拷贝选中") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("有哪些单元") is None
    assert dispatch("保存版图") is None


def test_dispatch_howto_empty_layer_and_library():
    style = dispatch("尺子样式怎么改")
    assert style is not None
    assert "annotations setup" in style.spoken
    measure = dispatch("尺子怎么用")
    assert measure is not None
    assert "µm" in measure.spoken
    assert "annotations setup" not in measure.spoken
    empty = dispatch("没用到的层")
    assert empty is not None
    assert "Hide Empty Layers" in empty.spoken
    one = dispatch("怎么隐藏一层")
    assert one is not None
    assert "Hide Empty" not in one.spoken
    wiped = dispatch("清空一层")
    assert wiped is not None
    assert "Clear Layer" in wiped.spoken
    stuck = dispatch("层点不中")
    assert stuck is not None
    assert "Make invalid" in stuck.spoken
    readonly = dispatch("为什么改不了图")
    assert readonly is not None
    assert "编辑模式" in readonly.spoken
    assert "Make invalid" not in readonly.spoken
    session = dispatch("恢复会话")
    assert session is not None
    assert "Restore Session" in session.spoken
    saved = dispatch("怎么保存会话")
    assert saved is not None
    assert "Save Session" in saved.spoken
    assert "Restore Session" not in saved.spoken
    lib = dispatch("单元库在哪")
    assert lib is not None
    assert "Library View" in lib.spoken
    browse = dispatch("图形浏览器在哪")
    assert browse is not None
    assert "Browse Shapes" in browse.spoken
    reader = dispatch("读入选项在哪")
    assert reader is not None
    assert "Reader Options" in reader.spoken
    dxf = dispatch("dxf为什么错1000倍")
    assert dxf is not None
    assert "1000" in dxf.spoken
    assert dispatch("有哪些层") is None
    assert dispatch("有哪些实例") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("保存版图") is None


def test_dispatch_howto_log_layers_and_lvs():
    log = dispatch("日志在哪")
    assert log is not None
    assert "Log Viewer" in log.spoken
    drc_log = dispatch("drc日志在哪")
    assert drc_log is not None
    assert "Log Viewer" in drc_log.spoken
    assert "DRC" not in drc_log.spoken
    rules = dispatch("设计规则在哪")
    assert rules is not None
    assert "DRC" in rules.spoken
    assert "Log Viewer" not in rules.spoken
    marked = dispatch("drc结果在哪")
    assert marked is not None
    assert "Marker Browser" in marked.spoken
    writer = dispatch("写出选项在哪")
    assert writer is not None
    assert "Writer Options" in writer.spoken
    exported = dispatch("怎么导出gds")
    assert exported is not None
    assert "Save As" in exported.spoken
    assert "Writer Options" not in exported.spoken
    reader = dispatch("读入选项在哪")
    assert reader is not None
    assert "Reader Options" in reader.spoken
    assert "Writer Options" not in reader.spoken
    flat = dispatch("单元列表改成平的")
    assert flat is not None
    assert "Flat Cell List" in flat.spoken
    assert "Flatten Cell" not in flat.spoken
    area = dispatch("单元按面积排")
    assert area is not None
    assert "By Area" in area.spoken
    wiped = dispatch("怎么打平")
    assert wiped is not None
    assert wiped.kind == "refuse"
    assert dispatch("有哪些单元") is None
    tabs = dispatch("层列表分页")
    assert tabs is not None
    assert "New Tab" in tabs.spoken
    group = dispatch("层怎么分组")
    assert group is not None
    assert "Ungroup" in group.spoken
    hidden = dispatch("怎么隐藏一层")
    assert hidden is not None
    assert "New Tab" not in hidden.spoken
    assert "Ungroup" not in hidden.spoken
    new_layer = dispatch("新建一层")
    assert new_layer is not None
    assert "New Layer" in new_layer.spoken
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"
    assert "New Layer" not in new_cell.spoken
    shown = dispatch("怎么插入层显示")
    assert shown is not None
    assert "Insert Layer Entry" in shown.spoken
    view25 = dispatch("2.5d怎么看")
    assert view25 is not None
    assert "2.5d View" in view25.spoken
    assert "z(" not in view25.spoken
    assert "nm" not in view25.spoken.lower()
    lvs = dispatch("lvs怎么做")
    assert lvs is not None
    assert "New LVS Script" in lvs.spoken
    assert "report_lvs" not in lvs.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("保存一下版图") is None


def test_dispatch_howto_cell_menus_and_view_toggles():
    renamed = dispatch("单元改名")
    assert renamed is not None
    assert "Rename Cell" in renamed.spoken
    found = dispatch("按名字找单元")
    assert found is not None
    assert "Select Cell" in found.spoken
    assert "Rename Cell" not in found.spoken
    removed = dispatch("怎么删除这个单元")
    assert removed is not None
    assert "Delete Cell" in removed.spoken
    selected = dispatch("怎么删除选中")
    assert selected is not None
    assert "Delete" in selected.spoken
    assert "Delete Cell" not in selected.spoken
    layer = dispatch("删除这一层")
    assert layer is not None
    assert "Delete Layer" in layer.spoken
    assert "Delete Layer Entry" not in layer.spoken
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"
    swapped = dispatch("替换单元")
    assert swapped is not None
    assert "Replace Cell" in swapped.spoken
    origin = dispatch("单元原点")
    assert origin is not None
    assert "Adjust Origin" in origin.spoken
    axis = dispatch("原点怎么显示")
    assert axis is not None
    assert "Adjust Origin" not in axis.spoken
    whole = dispatch("全部变成静态")
    assert whole is not None
    assert "Convert All Cells To Static" in whole.spoken
    circle = dispatch("怎么把圆变成静态")
    assert circle is not None
    assert "BASIC.CIRCLE" in circle.spoken
    assert "Convert All" not in circle.spoken
    where = dispatch("这个单元在树的哪")
    assert where is not None
    assert "Where am I?" in where.spoken
    assert dispatch("有哪些单元") is None
    saved = dispatch("只存选中的单元")
    assert saved is not None
    assert "Save Selected Cells As" in saved.spoken
    exported = dispatch("怎么导出gds")
    assert exported is not None
    assert "Save Selected" not in exported.spoken
    props = dispatch("用户属性怎么看")
    assert props is not None
    assert "User Properties" in props.spoken
    area = dispatch("面积怎么看")
    assert area is not None
    assert "Properties" in area.spoken
    assert "User Properties" not in area.spoken
    order = dispatch("层列表怎么排")
    assert order is not None
    assert "Sort By" in order.spoken
    cells = dispatch("单元列表怎么排")
    assert cells is not None
    assert "Flat Cell List" in cells.spoken
    assert "Sort By" not in cells.spoken
    row = dispatch("只删层列表里的一行")
    assert row is not None
    assert "Delete Layer Entry" in row.spoken
    assert "Clear Layer" not in row.spoken
    wiped = dispatch("清空一层")
    assert wiped is not None
    assert "Clear Layer" in wiped.spoken
    marks = dispatch("标记不显示")
    assert marks is not None
    assert "Show Markers" in marks.spoken
    browser = dispatch("标记怎么看")
    assert browser is not None
    assert "Marker Browser" in browser.spoken
    assert "Show Markers" not in browser.spoken
    ghost = dispatch("未解析引用")
    assert ghost is not None
    assert "Show Unresolved References" in ghost.spoken
    hover = dispatch("鼠标下高亮")
    assert hover is not None
    assert "Highlight Object Under Mouse" in hover.spoken
    refresh = dispatch("刷新画面")
    assert refresh is not None
    assert "Redraw" in refresh.spoken
    assert "Reload" not in refresh.spoken
    docks = dispatch("面板复位")
    assert docks is not None
    assert "Restore Window" in docks.spoken
    assert "Restore Session" not in docks.spoken
    assert "Previous State" not in docks.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("怎么打平") is not None
    assert dispatch("怎么打平").kind == "refuse"


def test_dispatch_howto_selection_file_and_hierarchy():
    spread = dispatch("均匀排开")
    assert spread is not None
    assert "Distribute" in spread.spoken
    assert dispatch("怎么对齐") is None
    picked = dispatch("选中怎么加大")
    assert picked is not None
    assert "Size Shapes" in picked.spoken
    whole = dispatch("整层加大")
    assert whole is not None
    assert "Layer" in whole.spoken
    assert "Size Shapes" not in whole.spoken
    assert dispatch("怎么放大") is None
    up = dispatch("图形提到上层")
    assert up is not None
    assert "Move Up In Hierarchy" in up.spoken
    back = dispatch("回到上层")
    assert back is not None
    assert "Ascend" in back.spoken
    assert "Move Up" not in back.spoken
    erase = dispatch("擦除模式")
    assert erase is not None
    assert "Erase" in erase.spoken
    assert "Boolean" not in erase.spoken
    merged = dispatch("合并选中")
    assert merged is not None
    assert "Merge Shapes" in merged.spoken
    assert "Erase" not in merged.spoken
    blank = dispatch("新建版图")
    assert blank is not None
    assert "New Layout" in blank.spoken
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"
    recent = dispatch("最近打开的文件")
    assert recent is not None
    assert "Open Recent" in recent.spoken
    printed = dispatch("怎么打印版图")
    assert printed is not None
    assert "Print" in printed.spoken
    clip = dispatch("截图到剪贴板")
    assert clip is not None
    assert "clipboard" in clip.spoken
    shot = dispatch("怎么截图")
    assert shot is not None
    assert "Screenshot" in shot.spoken
    assert "clipboard" not in shot.spoken
    stats = dispatch("版图统计")
    assert stats is not None
    assert "Layout Statistics" in stats.spoken
    assert dispatch("有哪些单元") is None
    source = dispatch("层来源怎么改")
    assert source is not None
    assert "Select Source" in source.spoken
    moved = dispatch("怎么换层")
    assert moved is not None
    assert "Change Layer" in moved.spoken
    assert "Select Source" not in moved.spoken
    deeper = dispatch("层次加一级")
    assert deeper is not None
    assert "Increment Hierarchy" in deeper.spoken
    top = dispatch("当顶层")
    assert top is not None
    assert "Show As New Top" in top.spoken
    assert "Top Level Only" not in top.spoken
    panels = dispatch("书签面板不见了")
    assert panels is not None
    assert "Bookmarks" in panels.spoken
    saved_view = dispatch("书签怎么留")
    assert saved_view is not None
    assert "Bookmark This View" in saved_view.spoken
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None


def test_dispatch_howto_file_close_and_layout_ops():
    closed = dispatch("关掉这张图")
    assert closed is not None
    assert "Close" in closed.spoken
    assert "Hide All" in closed.spoken
    every = dispatch("关掉所有版图")
    assert every is not None
    assert "Close All" in every.spoken
    hidden = dispatch("关掉所有层")
    assert hidden is not None
    assert "Hide All" in hidden.spoken
    assert "Close" not in hidden.spoken
    cloned = dispatch("复制当前窗口")
    assert cloned is not None
    assert "Clone Panel" in cloned.spoken
    panel = dispatch("再开一个窗口")
    assert panel is not None
    assert "New Panel" in panel.spoken
    assert "Clone Panel" not in panel.spoken
    pulled = dispatch("把其他版图拉进来")
    assert pulled is not None
    assert "Pull In Other Layout" in pulled.spoken
    compared = dispatch("两张版图怎么比")
    assert compared is not None
    assert "Pull In" not in compared.spoken
    saved = dispatch("存所有打开的")
    assert saved is not None
    assert "Save All" in saved.spoken
    asked = dispatch("怎么全部保存")
    assert asked is not None
    assert "Save All" in asked.spoken
    assert dispatch("保存版图") is None
    session_save = dispatch("怎么保存会话")
    assert session_save is not None
    assert "Save All" not in session_save.spoken
    libs = dispatch("刷新单元库")
    assert libs is not None
    assert "Refresh Libraries" in libs.spoken
    library = dispatch("单元库")
    assert library is not None
    assert "Library" in library.spoken
    assert "Refresh Libraries" not in library.spoken
    colors = dispatch("读入层属性")
    assert colors is not None
    assert "Load Layer Properties" in colors.spoken
    stored = dispatch("层属性怎么存")
    assert stored is not None
    assert "Save Layer Properties" in stored.spoken
    assert "Load Layer Properties" not in stored.spoken
    reader = dispatch("读入选项")
    assert reader is not None
    assert "Reader Options" in reader.spoken
    assert "Load Layer" not in reader.spoken
    recent = dispatch("最近的会话")
    assert recent is not None
    assert "Recent Sessions" in recent.spoken
    opened = dispatch("打开会话")
    assert opened is not None
    assert "Restore Session" in opened.spoken
    assert "Recent Sessions" not in opened.spoken
    files = dispatch("最近打开的文件")
    assert files is not None
    assert "Open Recent" in files.spoken
    assert "Recent Sessions" not in files.spoken
    listed = dispatch("撤销列表")
    assert listed is not None
    assert "Undo by List" in listed.spoken
    again = dispatch("重做列表")
    assert again is not None
    assert "Redo by List" in again.spoken
    redo = dispatch("重做")
    assert redo is not None
    assert "Redo by List" not in redo.spoken
    assert dispatch("撤销") is None
    assert dispatch("撤销上一步") is None
    packs = dispatch("管理软件包")
    assert packs is not None
    assert "Manage Packages" in packs.spoken
    plain = dispatch("层不要花纹")
    assert plain is not None
    assert "Show Layers Without Fill" in plain.spoken
    stipple = dispatch("层花纹")
    assert stipple is not None
    assert "Layer Toolbox" in stipple.spoken
    assert "Without Fill" not in stipple.spoken
    follow = dispatch("选中层跟着显示")
    assert follow is not None
    assert "Visibility Follows Selection" in follow.spoken
    only = dispatch("只显示选中的层")
    assert only is not None
    assert "Show Only Selected" in only.spoken
    assert "Visibility Follows" not in only.spoken
    top_hit = dispatch("只选顶层对象")
    assert top_hit is not None
    assert "Select Top Level Objects" in top_hit.spoken
    levels = dispatch("层次只看顶层")
    assert levels is not None
    assert "Top Level Only" in levels.spoken
    assert "Select Top Level Objects" not in levels.spoken
    as_top = dispatch("当顶层")
    assert as_top is not None
    assert "Show As New Top" in as_top.spoken
    assert "Select Top Level Objects" not in as_top.spoken
    crossed = dispatch("选中做交集")
    assert crossed is not None
    assert "Intersection - Others With First" in crossed.spoken
    cut = dispatch("选中相减")
    assert cut is not None
    assert "Subtraction - Others From First" in cut.spoken
    merged = dispatch("怎么合并多边形")
    assert merged is not None
    assert "Intersection - Others" not in merged.spoken
    both = dispatch("面积和周长")
    assert both is not None
    assert "Area and Perimeter" in both.spoken
    area = dispatch("面积怎么看")
    assert area is not None
    assert "Properties" in area.spoken
    assert "Area and Perimeter" not in area.spoken
    flipped = dispatch("整张版图左右翻")
    assert flipped is not None
    assert "Flip Horizontally" in flipped.spoken
    assert "Global Transformation" in flipped.spoken
    view_turn = dispatch("画面转一下")
    assert view_turn is not None
    assert "Global Transformation" in view_turn.spoken
    assert "Flip Horizontally" not in view_turn.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("有哪些单元") is None
    assert dispatch("怎么打平") is not None
    assert dispatch("怎么打平").kind == "refuse"
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"


def test_dispatch_howto_tap_bookmarks_and_layer_rows():
    tapped = dispatch("把边吸过来")
    assert tapped is not None
    assert "Tap" in tapped.spoken
    vertex = dispatch("改一个顶点")
    assert vertex is not None
    assert "Partial" in vertex.spoken
    assert "Tap" not in vertex.spoken
    dragged = dispatch("粘贴时拖着走")
    assert dragged is not None
    assert "Paste Interactive" in dragged.spoken
    copied = dispatch("复制时拖着走")
    assert copied is not None
    assert "Duplicate Interactive" in copied.spoken
    inplace = dispatch("原地复制")
    assert inplace is not None
    assert "Duplicate" in inplace.spoken
    assert "Interactive" not in inplace.spoken
    nxt = dispatch("选下一个图形")
    assert nxt is not None
    assert "Select Next Item" in nxt.spoken
    picked = dispatch("取消全选")
    assert picked is not None
    assert "Unselect All" in picked.spoken
    assert "Select Next" not in picked.spoken
    saved = dispatch("书签存成文件")
    assert saved is not None
    assert "Save Bookmarks" in saved.spoken
    kept = dispatch("书签怎么留")
    assert kept is not None
    assert "Bookmark This View" in kept.spoken
    assert "Save Bookmarks" not in kept.spoken
    flipped = dispatch("层列表反选")
    assert flipped is not None
    assert "Invert Selection" in flipped.spoken
    unselect = dispatch("取消全选")
    assert unselect is not None
    assert "Invert Selection" not in unselect.spoken
    renamed = dispatch("层条目改名")
    assert renamed is not None
    assert "Rename" in renamed.spoken
    cell = dispatch("单元改名")
    assert cell is not None
    assert "Rename Cell" in cell.spoken
    assert "显示名" not in cell.spoken
    layer = dispatch("怎么换层")
    assert layer is not None
    assert "Change Layer" in layer.spoken
    assert "显示名" not in layer.spoken
    window = dispatch("只看当前窗口里有没有图形")
    assert window is not None
    assert "Test For Shapes In View" in window.spoken
    empty = dispatch("隐藏空层")
    assert empty is not None
    assert "Hide Empty Layers" in empty.spoken
    leaving = dispatch("退出程序")
    assert leaving is not None
    assert "Exit" in leaving.spoken
    one = dispatch("关掉这张图")
    assert one is not None
    assert "Close" in one.spoken
    assert "Exit" not in one.spoken
    tips = dispatch("入门提示")
    assert tips is not None
    assert "Show All Tips" in tips.spoken
    brought = dispatch("其他格式导进当前图")
    assert brought is not None
    assert "Other Files Into Current" in brought.spoken
    lef = dispatch("怎么导入lef")
    assert lef is not None
    assert "Import" in lef.spoken
    assert "Other Files Into Current" not in lef.spoken
    straight = dispatch("只能横平竖直")
    assert straight is not None
    assert "Manhattan" in straight.spoken
    grid = dispatch("网格")
    assert grid is not None
    assert "Show Grid" in grid.spoken
    assert "Manhattan" not in grid.spoken
    own = dispatch("每个实例单独一份")
    assert own is not None
    assert own.kind == "howto"
    assert "Make Cell Variants" in own.spoken
    split = dispatch("拆阵列")
    assert split is not None
    assert split.kind == "refuse"
    plain = dispatch("选中变成普通图形")
    assert plain is not None
    assert "Convert To Static Cell" in plain.spoken
    whole = dispatch("全部变成静态")
    assert whole is not None
    assert "Convert All Cells To Static" in whole.spoken
    assert "Convert To Static Cell" not in whole.spoken
    circle = dispatch("怎么把圆变成静态")
    assert circle is not None
    assert "BASIC.CIRCLE" in circle.spoken
    assert "普通图形" not in circle.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("有哪些单元") is None
    assert dispatch("撤销") is None
    assert dispatch("缩放到选中") is None
    assert dispatch("怎么打平").kind == "refuse"
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"
    assert "Make Cell Variants" not in new_cell.spoken


def test_dispatch_howto_cell_copy_and_select_filter():
    copied = dispatch("复制这个单元")
    assert copied is not None
    assert copied.kind == "howto"
    assert "Shallow copy" in copied.spoken
    assert "Deep copy" in copied.spoken
    deep = dispatch("单元连下层复制")
    assert deep is not None
    assert "Deep copy" in deep.spoken
    inplace = dispatch("原地复制")
    assert inplace is not None
    assert "Duplicate" in inplace.spoken
    assert "Shallow" not in inplace.spoken
    layer = dispatch("复制一层")
    assert layer is not None
    assert "Copy Layer" in layer.spoken
    assert "Shallow" not in layer.spoken
    row = dispatch("复制层条目")
    assert row is not None
    assert "不搬图形" in row.spoken
    pasted = dispatch("复制粘贴")
    assert pasted is not None
    assert "insert_instance" in pasted.spoken
    assert "Shallow" not in pasted.spoken
    missed = dispatch("选不中实例")
    assert missed is not None
    assert "Enable All" in missed.spoken
    assert "Disable All" in missed.spoken
    cleared = dispatch("取消全选")
    assert cleared is not None
    assert "Unselect All" in cleared.spoken
    assert "Enable All" not in cleared.spoken
    stopped = dispatch("怎么取消当前操作")
    assert stopped is not None
    assert "Cancel" in stopped.spoken
    assert "Esc" in stopped.spoken
    lower = dispatch("层次减一级")
    assert lower is not None
    assert "Decrement Hierarchy" in lower.spoken
    higher = dispatch("层次加一级")
    assert higher is not None
    assert "Increment Hierarchy" in higher.spoken
    shown = dispatch("层全部重新显示")
    assert shown is not None
    assert "Show All" in shown.spoken
    hidden = dispatch("关掉所有层")
    assert hidden is not None
    assert "Hide All" in hidden.spoken
    tips = dispatch("入门提示")
    assert tips is not None
    assert "Show All Tips" in tips.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("有哪些单元") is None
    assert dispatch("撤销") is None
    assert dispatch("缩放到选中") is None
    assert dispatch("怎么打平").kind == "refuse"
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"


def test_dispatch_howto_clip_array_and_images():
    clipped = dispatch("按框裁出版图")
    assert clipped is not None
    assert clipped.kind == "howto"
    assert "Clip Tool" in clipped.spoken
    named = dispatch("裁成新单元")
    assert named is not None
    assert "Clip Tool" in named.spoken
    filled = dispatch("怎么填充")
    assert filled is not None
    assert "Fill" in filled.spoken
    assert "Clip Tool" not in filled.spoken
    flat = dispatch("怎么打平")
    assert flat is not None
    assert flat.kind == "refuse"
    assert "Clip Tool" not in flat.spoken
    arrayed = dispatch("把选中排成阵列")
    assert arrayed is not None
    assert arrayed.kind == "howto"
    assert "Make Array" in arrayed.spoken
    picked = dispatch("选中实例排成阵列")
    assert picked is not None
    assert "Make Array" in picked.spoken
    fresh = dispatch("怎么阵列")
    assert fresh is not None
    assert "Instance" in fresh.spoken
    assert "Make Array" not in fresh.spoken
    layer = dispatch("把这一层做成阵列")
    assert layer is not None
    assert layer.kind == "refuse"
    assert "Make Array" not in layer.spoken
    cleared = dispatch("清掉所有底图")
    assert cleared is not None
    assert "Clear All Images" in cleared.spoken
    front = dispatch("底图怎么放到最前")
    assert front is not None
    assert "Selected Images to Front" in front.spoken
    hidden = dispatch("底图不显示")
    assert hidden is not None
    assert "Show Images" in hidden.spoken
    added = dispatch("怎么加底图")
    assert added is not None
    assert "Add Image" in added.spoken
    assert "Clear All Images" not in added.spoken
    copied = dispatch("选中后复制")
    assert copied is not None
    assert "Edit → Copy" in copied.spoken
    assert "Edit → Paste" in copied.spoken
    cut = dispatch("选中剪切掉")
    assert cut is not None
    assert "Edit → Cut" in cut.spoken
    pasted = dispatch("复制粘贴")
    assert pasted is not None
    assert "insert_instance" in pasted.spoken
    assert "Edit → Copy" not in pasted.spoken
    inplace = dispatch("原地复制")
    assert inplace is not None
    assert "Duplicate" in inplace.spoken
    assert "Edit → Copy" not in inplace.spoken
    cell = dispatch("复制这个单元")
    assert cell is not None
    assert "Shallow copy" in cell.spoken
    assert "Edit → Copy" not in cell.spoken
    whole = dispatch("复制一层")
    assert whole is not None
    assert "Copy Layer" in whole.spoken
    assert "Edit → Copy" not in whole.spoken
    frozen = dispatch("鸟瞰冻住")
    assert frozen is not None
    assert "Freeze" in frozen.spoken
    assert "Show All Hierarchy Levels" in frozen.spoken
    into = dispatch("不带父单元进去")
    assert into is not None
    assert "Descend Into" in into.spoken
    context = dispatch("怎么进入子单元")
    assert context is not None
    assert "Descend" in context.spoken
    changed = dispatch("为什么点进去全变了")
    assert changed is not None
    assert "Edit in place" in changed.spoken
    assert "Descend" not in changed.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("无填充怎么看") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("有哪些单元") is None
    assert dispatch("撤销") is None
    assert dispatch("缩放到选中") is None
    assert dispatch("怎么打平").kind == "refuse"
    new_cell = dispatch("新建单元")
    assert new_cell is not None
    assert new_cell.kind == "refuse"
    assert "Clip Tool" not in new_cell.spoken
    assert "Make Array" not in new_cell.spoken


def test_dispatch_howto_ruler_snap_and_copy_mode():
    angle = dispatch("量个角度")
    assert angle is not None
    assert angle.kind == "howto"
    assert "Angle" in angle.spoken
    assert "Multi-ruler" in angle.spoken
    radius = dispatch("量半径")
    assert radius is not None
    assert "Radius" in radius.spoken
    cross = dispatch("十字量")
    assert cross is not None
    assert "Cross" in cross.spoken
    edge = dispatch("沿着边量")
    assert edge is not None
    assert "Measure edge" in edge.spoken
    plain = dispatch("尺子怎么用")
    assert plain is not None
    assert "鼠标模式" in plain.spoken
    assert "Multi-ruler" not in plain.spoken
    ortho = dispatch("只能横平竖直")
    assert ortho is not None
    assert "Manhattan" in ortho.spoken
    assert "Multi-ruler" not in ortho.spoken
    snapped = dispatch("怎么吸到别的图形")
    assert snapped is not None
    assert "Snap to other objects" in snapped.spoken
    moving = dispatch("挪的时候吸到格点")
    assert moving is not None
    assert "Snap to grid while moving" in moving.spoken
    grid = dispatch("网格怎么开")
    assert grid is not None
    assert "Show Grid" in grid.spoken
    assert "Snap to other objects" not in grid.spoken
    caught = dispatch("捕捉怎么开")
    assert caught is not None
    assert "Show Grid" in caught.spoken
    assert "Snap to other objects" not in caught.spoken
    asked = dispatch("复制时问带不带内容")
    assert asked is not None
    assert "Copy mode" in asked.spoken
    assert "Deep mode" in asked.spoken
    cell = dispatch("复制这个单元")
    assert cell is not None
    assert "Shallow copy" in cell.spoken
    assert "Copy mode" not in cell.spoken
    shown = dispatch("挪的时候还看见图")
    assert shown is not None
    assert "Show shapes while moving" in shown.spoken
    tapped = dispatch("把边吸过来")
    assert tapped is not None
    assert "Tap" in tapped.spoken
    assert "Measure edge" not in tapped.spoken
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("撤销") is None


def test_dispatch_howto_text_path_and_instance_options():
    size = dispatch("文字默认多大")
    assert size is not None
    assert size.kind == "howto"
    assert "Text size" in size.spoken
    aligned = dispatch("标注怎么对齐")
    assert aligned is not None
    assert "Left" in aligned.spoken
    assert "Top" in aligned.spoken
    hidden = dispatch("字看不见")
    assert hidden is not None
    assert "Show Texts" in hidden.spoken
    assert "Text size" not in hidden.spoken
    mask = dispatch("字为什么不上掩模")
    assert mask is not None
    assert "insert_text" in mask.spoken
    assert "Text size" not in mask.spoken
    wide = dispatch("路径默认多宽")
    assert wide is not None
    assert "Width" in wide.spoken
    end = dispatch("路径端头")
    assert end is not None
    assert "Flush" in end.spoken
    assert "Round" in end.spoken
    draw = dispatch("怎么画路径")
    assert draw is not None
    assert "鼠标模式" in draw.spoken
    assert "Width" not in draw.spoken
    pitch = dispatch("阵列的行距在哪填")
    assert pitch is not None
    assert "Row vector" in pitch.spoken
    assert "Array Instance" in pitch.spoken
    mirrored = dispatch("实例先勾镜像")
    assert mirrored is not None
    assert "Mirror" in mirrored.spoken
    fresh = dispatch("怎么阵列")
    assert fresh is not None
    assert "Instance" in fresh.spoken
    assert "Row vector" not in fresh.spoken
    made = dispatch("把选中排成阵列")
    assert made is not None
    assert "Make Array" in made.spoken
    assert "Row vector" not in made.spoken
    assert dispatch("怎么对齐") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("水平翻转") is None
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("撤销") is None


def test_dispatch_howto_layer_style_and_pcell_page():
    width = dispatch("层的线宽")
    assert width is not None
    assert width.kind == "howto"
    assert "0px" in width.spoken
    assert "Marked" in width.spoken
    marked = dispatch("顶点打上叉")
    assert marked is not None
    assert "Marked" in marked.spoken
    cross = dispatch("方块对角叉")
    assert cross is not None
    assert "No Cross" in cross.spoken
    blink = dispatch("层闪一下")
    assert blink is not None
    assert "Blink" in blink.spoken
    assert "/Blink" in blink.spoken
    scroll = dispatch("花纹跟着滚")
    assert scroll is not None
    assert "Animation" in scroll.spoken
    stipple = dispatch("层花纹")
    assert stipple is not None
    assert "Layer Toolbox" in stipple.spoken
    assert "Animation" not in stipple.spoken
    reach = dispatch("尺子吸点范围")
    assert reach is not None
    assert "Snap range" in reach.spoken
    plain = dispatch("尺子怎么用")
    assert plain is not None
    assert "鼠标模式" in plain.spoken
    assert "Snap range" not in plain.spoken
    params = dispatch("参数单元的参数在哪填")
    assert params is not None
    assert "PCell" in params.spoken
    assert "Not a PCell" in params.spoken
    bare = dispatch("pcell")
    assert bare is not None
    assert "BASIC.CIRCLE" in bare.spoken
    assert "Not a PCell" not in bare.spoken
    made = dispatch("收成参数单元")
    assert made is not None
    assert "Convert To PCell" in made.spoken
    assert "Not a PCell" not in made.spoken
    assert dispatch("无填充怎么看") is None
    assert dispatch("怎么对齐") is None
    assert dispatch("怎么放大") is None
    assert dispatch("怎么平移") is None
    assert dispatch("怎么镜像") is None
    assert dispatch("保存版图") is None
    assert dispatch("上边") is None
    assert dispatch("撤销") is None


def test_dispatch_howto_oasis_and_levels():
    oasis = dispatch("OASIS 和 GDS 有什么区别")
    assert isinstance(oasis, CraftHit)
    assert oasis.kind == "howto"
    assert "层名" in oasis.spoken
    levels = dispatch("层次调浅了阵列看起来没了")
    assert isinstance(levels, CraftHit)
    assert "Hierarchy Levels" in levels.spoken
    gone = dispatch("阵列不见了")
    assert isinstance(gone, CraftHit)
    assert "Hierarchy Levels" in gone.spoken
    shallow = dispatch("层次太浅了看不到阵列")
    assert isinstance(shallow, CraftHit)
    assert "Hierarchy Levels" in shallow.spoken
    assert "Edit in place" in levels.spoken
    edit = dispatch("为什么改一个全变了")
    assert edit is not None
    assert "Select top level objects" in edit.spoken
    assert dispatch("你能告诉我当前画布里的是什么东西吗") is None


def test_dispatch_howto_toolbar_and_overlap():
    bar = dispatch("能点工具栏吗")
    assert isinstance(bar, CraftHit)
    assert "鼠标模式" in bar.spoken
    refuse = dispatch("帮我点工具栏")
    assert refuse is not None
    assert refuse.kind == "refuse"
    assert "鼠标模式" in refuse.spoken
    saved = dispatch("会不会自动保存")
    assert saved is not None
    assert "不存盘" in saved.spoken
    auto = dispatch("会自动保存吗")
    assert auto is not None
    assert "保存版图" in auto.spoken
    cell = dispatch("单元和实例有什么区别")
    assert cell is not None
    assert "insert_instance" in cell.spoken
    multi = dispatch("怎么多选")
    assert multi is not None
    assert "Shift" in multi.spoken
    box = dispatch("box模式是什么")
    assert box is not None
    assert "鼠标模式" in box.spoken
    oas = dispatch("oas文件和gds有什么区别")
    assert oas is not None
    assert "OASIS" in oas.spoken or "层名" in oas.spoken
    slanted = dispatch("斜着阵列怎么送光罩")
    assert slanted is not None
    assert "Resolve Arrays" in slanted.spoken
    changed = dispatch("为什么全部都变了")
    assert changed is not None
    assert "Edit in place" in changed.spoken
    static = dispatch("怎么把圆变成静态")
    assert static is not None
    assert "Static Cell" in static.spoken
    overlap = dispatch("阵列重叠了怎么办")
    assert overlap is not None
    assert "周期必须大于" in overlap.spoken
    stacked = dispatch("阵列叠在一起了")
    assert stacked is not None
    assert "周期必须大于" in stacked.spoken
    sess = dispatch("怎么保存会话")
    assert sess is not None
    assert "Save Session" in sess.spoken
    props = dispatch("层属性怎么存")
    assert props is not None
    assert "Save Layer Properties" in props.spoken
    bare = dispatch("lyp怎么跟版图一起打开")
    assert bare is not None
    assert ".lyp" in bare.spoken
    assert dispatch("画个方块") is None


def test_dispatch_aref_and_text():
    aref = dispatch("怎么只改阵列里的一颗")
    assert aref is not None
    assert "AREF" in aref.spoken
    assert "flatten" in aref.spoken
    copy = dispatch("给这一路做个副本")
    assert copy is not None
    assert "AREF" in copy.spoken
    text = dispatch("文字为什么不上掩模")
    assert text is not None
    assert "多边形" in text.spoken
    assert "insert_text" in text.spoken
    short = dispatch("字为什么不上掩模")
    assert short is not None
    assert "insert_text" in short.spoken


def test_guard_submit_aborts_circle_draw_not_box_capsule():
    patched, abort = guard_submit({"intent": "draw", "purpose": "画个圆"}, "画个圆")
    assert patched is None
    assert abort and "圆" in abort
    patched, abort = guard_submit({"intent": "draw", "purpose": "在当前视口中心画一个 10 微米的方块到 2/0"}, "画个方块")
    assert abort is None
    patched, abort = guard_submit({"intent": "inspect", "purpose": "查询当前版图"}, "查询版图")
    assert abort is None


def test_v2_craft_howto_zero_model_rounds(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    monkeypatch.delenv("AGENT_CHANNEL_DEEPSEEK_FAKE", raising=False)
    import deepseek_acp as ds

    completes = []
    spoken = []

    def boom(*_a, **_k):
        completes.append("called")
        raise AssertionError("craft howto must not call the model")

    monkeypatch.setattr(ds, "complete_chat_deepseek", boom)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    reply = agent._agent_loop([{"role": "user", "content": "为什么改一个全变了"}])
    assert completes == []
    assert agent._tool_rounds == 0
    assert "Edit in place" in reply
    assert "Edit in place" in "\n".join(spoken)
    assert agent._stage == "done"
    assert agent._capsule_exact is True


def test_v2_alias_inspect_zero_model_rounds(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    import deepseek_acp as ds

    klink_calls = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append(method)
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        return {}

    monkeypatch.setattr(ds, "complete_chat_deepseek", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model")))
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: None
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "查询当前版图"}])
    assert agent._tool_rounds == 0
    assert "layout.info" in klink_calls
    assert "Edit in place" not in (reply or "")


def test_v2_typed_accept_last_zero_model_rounds(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    import deepseek_acp as ds

    monkeypatch.setattr(ds, "complete_chat_deepseek", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model")))
    agent = ds.DeepSeekAgent()
    spoken = []
    agent._say = lambda t: spoken.append(t)
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    reply = agent._agent_loop([{"role": "user", "content": "验收刚才"}])
    assert agent._tool_rounds == 0
    blob = "\n".join(spoken) + "\n" + (reply or "")
    assert "没有上一张作业卡可验收" in blob


def test_stub_craft_reply_does_not_steal_inspect(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    from stub_acp import StubAgent

    agent = StubAgent()
    assert agent._craft_reply("查询当前版图") is None
    assert agent._craft_reply("查询版图") is None
    circle = agent._craft_reply("画个圆")
    assert circle and "没有圆图元" in circle
    howto = agent._craft_reply("为什么改一个全变了")
    assert howto and "Edit in place" in howto


def test_v2_craft_does_not_steal_inspect_capsule(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CHANNEL_LAYOUT", str(tmp_path / "x.gds"))
    monkeypatch.setenv("AGENT_CHANNEL_LOOP", "v2")
    import deepseek_acp as ds

    klink_calls = []

    def fake_klink(method, params=None, timeout=20.0):
        klink_calls.append(method)
        if method == "layout.info":
            return {
                "has_view": True,
                "cell": "00_new",
                "file": str(tmp_path / "x.gds"),
                "dbu": 0.001,
                "layers": [{"layer": 2, "datatype": 0}],
                "top_cells": ["00_new"],
            }
        return {}

    monkeypatch.setattr(ds, "complete_chat_deepseek", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model")))
    monkeypatch.setattr(ds, "call_klink", fake_klink)
    agent = ds.DeepSeekAgent()
    agent._say = lambda t: None
    agent._think = lambda t: None
    agent._update = lambda u: None
    agent._effort = "none"
    agent._gate = lambda call_id, spec, kind: "allow-once"
    reply = agent._agent_loop([{"role": "user", "content": "查询版图"}])
    assert "layout.info" in klink_calls
    assert "Edit in place" not in (reply or "")


def test_assemble_injects_craft_without_rewriting_l0(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CHANNEL_HOME", str(tmp_path))
    from memory_store import MemoryStore

    l0 = "L0-SYSTEM-MUST-NOT-CHANGE"
    store = MemoryStore(str(tmp_path / "chip.gds"), root=tmp_path)
    msgs = store.assemble_messages(l0, "怎么做阵列", loop_mode="v2")
    assert msgs[0]["content"] == l0
    assert msgs[0]["content"] is l0
    extra = [m["content"] for m in msgs[1:] if m["role"] == "system"]
    assert any(CRAFT_MARK in text for text in extra)
    from deepseek_acp import SYSTEM

    assert hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest() == (
        "3278e01f7c0cdcee77715ff1a069bef90848b2c79efcfb0bf5acfaadb312eb23"
    )
