"""L1.5 layout-craft skill: practitioner rules as retrieval + guards.

Not the official KLayout manual. Not a customer PDK.
Injected as an extra system message; L0 SYSTEM stays byte-frozen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

CRAFT_MARK = "【版图师心得】"
CRAFT_MAX_CHARS = 900

CORE = (
    CRAFT_MARK
    + "传统洁净间/论坛做法，不是客户 PDK，也不是官网手册。\n"
    "- 重复结构用已有 cell 的 insert_instance（Array Instance），不要复制多边形或手画大矩形冒充焊盘。\n"
    "- 阵列的是 cell，不是某一层。\n"
    "- 默认 Edit in place：点进去改的是子 cell，所有实例一起变。改位置/行列要改实例本身。\n"
    "- GDS 没有圆图元；文字工具默认不上掩模。本助手不能 insert_text / insert_pcell / cell.create / flatten。\n"
    "- GDS 阵列是整块 AREF，不能改其中一颗；不要默认存盘，不要改 dbu。"
)

_EXTRAS = (
    (
        re.compile(r"lyp|层颜色|图层颜色|layer\s*propert", re.I),
        "- 层颜色在 .lyp / Save Layer Properties，不进 GDS。",
    ),
    (
        re.compile(r"oasis|\.oas\b|gds\s*vs", re.I),
        "- OASIS 通常更小且保留层名；有的机台仍要 GDS，编辑用 OAS、导出前再转。",
    ),
    (
        re.compile(r"(?<![A-Za-z])dbu(?![A-Za-z])|数据库单位", re.I),
        "- 画完不要改 Database Unit，多边形会按比例缩放。",
    ),
    (
        re.compile(r"按规格画|画一套|工业画图"),
        "- 按规格画要逐行写明层号和 µm，缺一行整套不画、不补顶点。重复结构写单元名、原点和阵列间距，不手画焊盘。",
    ),
)

_ANSWER_EDIT = (
    "这是 Edit in place：默认点进去改的是子 cell 定义，所有实例一起变。"
    "要改这一颗的位置、旋转或阵列，先 View → Select top level objects，"
    "或把层次降到能看见 cell 框再点实例。"
    "本助手不能替你点工具栏，也不能改 AREF 里的单独一颗。"
)
_ANSWER_ARRAY = (
    "阵列的是 cell，不是某一层。先做一个单元，再 Instance → Array Instance。"
    "往被阵列的 cell 里加图形，整排都会出现。"
    "把某层拿去阵列不会得到另一层的阵列。周期必须大于 cell 尺寸，且不要重叠。"
)
_ANSWER_TEXT = (
    "文字工具默认是注释，只有多边形才上掩模。"
    "传统做法是 Convert to PCell → BASIC.TEXT。"
    "本助手不开放 insert_text / insert_pcell，不能替你把字变成掩模多边形。"
)
_ANSWER_CIRCLE = (
    "GDS 没有圆图元。洁净间做法是方块 → Convert to PCell → BASIC.CIRCLE，"
    "送光罩前再 Convert to Static Cell。"
    "本助手不能 insert_pcell，也不会用手画大方块冒充圆。"
)
_ANSWER_AREF = (
    "GDS 阵列是一整块 AREF，不能单独改其中一颗。"
    "人工会 Edit → Selection → Resolve Arrays 或 Make Cell Variants。"
    "本助手不能点这些菜单，也不能 flatten；要再放一排请用已有 cell 的 insert_instance。"
)
_ANSWER_INSTANCE = (
    "不要靠复制粘贴铺相同多边形。正确做法是先做一个 cell，再在父 cell 里 Instance 它。"
    "改子 cell 里的图形，所有实例一起变。本助手放置已有单元走 insert_instance，不手画焊盘。"
)
_ANSWER_LYP = (
    "Layers / Layer Toolbox 只改显示，不改 GDS。"
    "要记住颜色：File → Save Layer Properties（.lyp），或 File → Save Session。"
    "论坛老做法是让同名 .lyp 跟 GDS 一起自动加载。"
)
_ANSWER_DBU = (
    "面对用户的坐标是 µm。"
    "画完不要改 Database Unit，多边形会按比例缩放。"
    "本机样例 dbu=0.001（1 nm）。本助手不会改 dbu。"
)
_ANSWER_SAVE = (
    "标题上的星号表示还没写进磁盘。"
    "默认可撤销、默认不存盘。关掉 KLayout 且不保存，磁盘上的 GDS 不变。"
    "只有你明确说「保存版图」才 save_gds。"
)
_ANSWER_REDO = (
    "没有重做。要退回上一步，打「撤销」或「撤销上一步」。全部退回打「都撤」。"
)
_ANSWER_PANES = (
    "左边是 Cells、Layers、Layer Toolbox：选层和开关显示，不改 GDS。"
    "中间是画布。右边是 Agent Channel，允许和拒绝在这里。"
    "本助手不能替你拖面板。"
)
_ANSWER_DELETE = (
    "本助手没有删除工具。请在编辑模式里自己选中后按 Delete。"
    "如果是刚才这次写入，打「撤销」。"
)
_ANSWER_EDIT_MODE = (
    "默认经常是只读查看器。要改图必须进编辑模式：klayout_app.exe -e，"
    "或 Preferences → Editing mode → Use Editing Mode by default 后重启。"
)
_ANSWER_POLYGON = (
    "请给出至少 3 个 µm 顶点，例如：画多边形 0,0 30,0 15,25 到 2/0。"
    "好几层、好几个图形用「按规格画」，一行一个，缺的不补。"
    "GDS 多边形是点列，没有圆。不要只说「画多边形」。"
    "允许后才写入，默认可撤销、不存盘。"
)
_ANSWER_AXIS = (
    "打开后把原点轴显示出来：Preferences → Display → Background → Axis。"
    "(0,0) 默认在画布上是隐形的。本助手不能替你点这个菜单。"
)
_ANSWER_DXF = (
    "从 AutoCAD 来的 DXF 经常单位错 1000 倍。"
    "先看 File → Reader Options → DXF。本助手不读 DXF、不改 dbu。"
)
_ANSWER_SHIFT = (
    "KLayout 多选是 Shift，不是 Ctrl。"
    "本助手不能替你点画布或工具栏。"
)
_ANSWER_SLANT = (
    "斜向（非正交）阵列送光罩前要先 Edit → Selection → Resolve Arrays。"
    "很多掩模机不吃斜 AREF。本助手不能点这个菜单，也不能 flatten。"
)
_ANSWER_OASIS = (
    "OASIS 通常更小，还保留层名。"
    "有的机台（例如 Heidelberg MLA）仍只要 GDS：编辑用 OAS，导出前再转。"
    "本助手不负责格式转换。"
)
_ANSWER_LEVELS = (
    "层次 Levels 调浅了，阵列看起来会「没了」，其实实例还在。"
    "把 Hierarchy Levels 加深一档：Display → Increment Hierarchy。减一档：Display → Decrement Hierarchy。看全：Display → Full Hierarchy。"
    "只留顶层：Display → Top Level Only。只看框：Display → Box Only。"
    "这和 Edit in place、把某个单元当顶层，都不是一回事。本助手不能替你点。"
)
_ANSWER_TOOLBAR = (
    "Select / Move / Box 是鼠标模式，不是一句命令。"
    "本助手不能替你点工具栏或画布。"
    "画方块请打「画方块」或「画个方块」，放置请打完整胶囊名。"
)
_ANSWER_RULER = (
    "尺子是鼠标模式，用来量 µm 距离，不是一句命令。"
    "本助手不能替你点工具栏，也不会把量到的数写进版图。"
)
_ANSWER_LAYER_VIS = (
    "Layers 里关显示只影响看图，不改 GDS。"
    "要记住开关和颜色：File → Save Layer Properties（.lyp），或 File → Save Session。"
    "本助手不能替你点层开关。"
)
_ANSWER_GRID = (
    "网格是显示和鼠标捕捉，不是一句写入命令。"
    "显示：View → Show Grid。换一档：View → Grids"
    "（档位在 File → Setup → Application → Default Grids）。"
    "画图格点：Edit → Editor Options（F3）里的 Editor grid，可关、跟全局网格、或单独指定。"
    "尺子吸边或吸点：Edit → Ruler and annotations setup 里的 Snap to grid / Snap to edge。"
    "本助手不能替你开网格，也不会把已有图形吸到格点上。"
)
_ANSWER_SAVE_AS = (
    "另存为是 File → Save As，可以换路径或换成 GDS。"
    "本助手只有你明确说「保存版图」才写回当前打开的文件。"
    "完全本地访问选定后直接写，不再弹卡片；审批访问仍要点允许。"
    "不会另存成新文件，也不会做格式转换。"
)
_ANSWER_BOOLEAN = (
    "层运算在 Edit → Layer → Boolean Operations；同一层并起来用同菜单的 Merge。"
    "比较两张版图：Tools → XOR Tool 看几何差，Tools → Diff Tool 按单元和对象比。"
    "本助手不做布尔、不合并多边形、不跑 XOR，也不会为了运算打平。"
)
_ANSWER_LAYER_MOVE = (
    "选中后换层：先在 Layers 里点目标层（带框的是当前层），再 Edit → Selection → Change Layer。"
    "只在同一张版图、同一个 cell 里搬，不跨层次。"
    "要改整层的层号：Edit → Layer → Edit Layer Specification，存盘时图形跟着重映射。"
    "本助手不能换层，也不会改层号。"
)
_ANSWER_PARTIAL = (
    "改一个顶点或一条边，要点工具栏的 Partial，不是整颗搬走。"
    "点中顶点或边再拖；删掉选中的点按 Delete。"
    "本助手不能点 Partial，也不能只改一个顶点。"
)
_ANSWER_DRC = (
    "DRC 在 Tools → DRC，要自己写脚本。"
    "本助手不跑 DRC，也没有客户规则，不会编间距或层用途。"
)
_ANSWER_PATH = (
    "Path 是鼠标模式，用来画有线宽的路径，不是一句命令。"
    "本助手没有画路径的工具。"
    "要多边形就给出至少 3 个 µm 顶点，例如：画多边形 0,0 30,0 15,25 到 2/0。"
)
_ANSWER_CLEAR_RULER = (
    "清掉尺子：先选中再按 Delete，或一次清光用 Edit → Clear All Rulers。"
    "尺子不进 GDS。本助手不能替你清。"
)
_ANSWER_LAYER_CLEAR = (
    "清掉一层里的图形：Edit → Layer → Clear Layer，可按当前 cell、顺着层次或全部 cell。"
    "整层复制：Edit → Layer → Copy Layer。删掉层条目：Edit → Layer → Delete Layer。"
    "这和隐藏显示不是一回事，隐藏不改 GDS。"
    "本助手不能清层、复制整层或删层。"
)
_ANSWER_SIZE = (
    "整层胀缩在 Edit → Layer → Size。正数胀、负数缩，单位是 µm。"
    "本助手不会偏置，也不会按客户规则去加大。"
)
_ANSWER_ROUND = (
    "倒圆角：先选中直角图形，再 Edit → Selection → Round Corners。"
    "这不是画圆。本助手不能倒角，也不能 insert_pcell。"
)
_ANSWER_SEARCH = (
    "按条件找图形或单元：Edit → Search and Replace。"
    "可以限定当前 cell、层、面积。"
    "本助手不能替你开这个框，也不会按搜到的结果改图。"
)
_ANSWER_FILL = (
    "填充在 Edit → Utilities → Fill，用一个已有单元按间距铺满区域。"
    "本助手不铺 dummy fill，也没有客户密度规则。"
)
_ANSWER_SELECT_ALL = (
    "全选是 Edit → Select All。取消全选是 Unselect All。"
    "本助手只能按一个框选，不能替你全选。"
)
_ANSWER_PROPS = (
    "选中后看属性：Edit → Properties。面积和周长在这个框里。"
    "换层不在这里，用 Edit → Selection → Change Layer。"
    "本助手不能替你开属性框。"
)
_ANSWER_SHOW_TEXT = (
    "标注文字看不见，多半是显示关了：View → Show Texts。"
    "这只影响看图。文字要上掩模仍得变成多边形，本助手不开放 insert_text。"
)
_ANSWER_CELL_FRAME = (
    "单元外框：View → Show Cell Frames。"
    "层次调浅时靠这个框认实例。本助手不能替你开关。"
)
_ANSWER_DESCEND = (
    "带着父单元的上下文看子单元：选中实例，Display → Descend。"
    "不带上下文、当前单元换成这一颗：Display → Descend Into。"
    "返回用 Display → Ascend。"
    "这是看层次，不是改子 cell。点进去改图形，所有实例会一起变。"
    "本助手不能替你下钻。"
)
_ANSWER_RELOAD = (
    "磁盘上的文件被改过：File → Reload 重新读入。"
    "KLayout 通常也会自己提示。这会丢掉还没存的改动。"
    "本助手不会重新加载，也不会自动存盘。"
)
_ANSWER_BOOKMARK = (
    "记下当前窗口：Bookmarks → Bookmark This View。"
    "列表可在 View → Bookmark List 里点回去。"
    "本助手不能替你存书签。"
)
_ANSWER_NAVIGATOR = (
    "鸟瞰小窗：View → Navigator。"
    "窗口里的 Options：Freeze 让画面不跟着动，"
    "Show All Hierarchy Levels 画全层次，Show Images 只影响鸟瞰里的底图。"
    "它不改版图。本助手不能替你开。"
)
_ANSWER_BACKGROUND = (
    "背景色在 Preferences → Display → Background，和原点轴同一页。"
    "本助手不能替你改配色。"
)
_ANSWER_SCREENSHOT = (
    "要把画面存成图片：File → Screenshot。"
    "侧栏描述画布不是存文件。本助手不能替你写出图片。"
)
_ANSWER_PANEL = (
    "再开一个视图：File → Open in New Panel，空视图用 File → New Panel。"
    "本助手不能替你分屏。"
)
_ANSWER_KEYS = (
    "快捷键在 File → Setup → Application → Customize Menu。"
    "本助手不能改你的键位。"
)
_ANSWER_TRACE = (
    "追网：Tools → Trace Net，先设好层和层之间的连接，再点图形。"
    "整片提取用 Tools → Trace All Nets。"
    "本助手不追网，也不编连接关系。"
)
_ANSWER_PREVIOUS = (
    "回到刚才的窗口：Display → Previous State。再向前是 Display → Next State。"
    "这只退画面，不改版图。本助手不能替你退视图。"
)
_ANSWER_NEW_TOP = (
    "把某个单元单独当顶层看：左边 Cells 里右键 Show As New Top，中键点它也行，"
    "或 Display → Show As New Top。"
    "回到刚才的画面用 Display → Previous State。这不改层次。"
    "本助手不能替你换顶层。"
)
_ANSWER_HIDE_CELL = (
    "藏起一个单元：左边 Cells 里对它右键 Hide。再显示用 Show，全部用 Show All。"
    "只影响看图，不改 GDS。和 Layers 里关一层不是一回事。"
    "本助手不能替你藏单元。"
)
_ANSWER_IMAGE = (
    "加底图或 SEM：Edit → Add Image。"
    "像素尺寸和中心按 µm 填，对准用 landmarks。图片不进 GDS。"
    "本助手不能加图片。"
)
_ANSWER_MARKER = (
    "DRC 或检查打出来的标记在 Tools → Marker Browser。"
    "本助手不打开标记，也不编规则。"
)
_ANSWER_TECH = (
    "本机工艺包在 Tools → Technology Manager，可以带层颜色和连接，存成 .lyt。"
    "这不是客户 PDK。本助手不设工艺，也不编规则。"
)
_ANSWER_IMPORT = (
    "Gerber、LEF、DEF 用 File → Import。GDS 直接 File → Open。"
    "本助手不能替你导入。"
)
_ANSWER_MACRO = (
    "宏在 Macros → Macro Development。"
    "本助手不跑宏，不开放 exec.python。"
)
_ANSWER_MOUSE = (
    "放大：右键拉一个框，或滚轮。"
    "挪画面：按住 Shift 再右键拖。方向键也能挪。"
    "这只动窗口，不改图形。本助手不能替你拖鼠标。"
)
_ANSWER_GLOBAL = (
    "整个窗口转一下或翻一下：Display → Global Transformation。"
    "只改看的方向，不改图形。要真的镜像图形，得自己说平移或镜像。"
)
_ANSWER_SYNC = (
    "两个窗口一起动：View → Synchronized Views。"
    "本助手不能替你开同步。"
)
_ANSWER_SAME_PANEL = (
    "两张图叠在同一个窗口：File → Open in Same Panel。"
    "要并排看用 File → Open in New Panel。比差异用 Tools → XOR Tool，不是叠开。"
    "本助手不能替你叠文件。"
)
_ANSWER_HIDE_ALL = (
    "所有层一起关或开：层列表里右键 Hide All、Show All，或 Show Only Selected。"
    "只影响看图，不改 GDS。本助手不能替你点层列表。"
)
_ANSWER_STIPPLE = (
    "层的斜线、点状是显示花纹，在层列表下面的 Layer Toolbox 里改。"
    "不进 GDS，也不是铺 dummy fill。"
    "本助手不能替你改花纹。"
)
_ANSWER_MERGE_SEL = (
    "把选中的几块并成一块：Edit → Selection → Merge Shapes。"
    "整层合并用 Edit → Layer → Merge，不是这一条。"
    "本助手不能替你并。"
)
_ANSWER_DUPLICATE = (
    "原地再来一份：Edit → Duplicate。"
    "这不是复刻选中，也不是复制整层。本助手不能替你 Duplicate。"
)
_ANSWER_SELECT_CELL = (
    "按名字找单元：Display → Select Cell。"
    "也可以在左边 Cells 里点。本助手不能替你点单元树。"
)
_ANSWER_GOTO = (
    "输入坐标跳过去：Display → Goto Position。"
    "本助手不能替你填这个框。"
)
_ANSWER_RULER_STYLE = (
    "尺子的颜色、样式和吸点：Edit → Ruler and annotations setup。"
    "这只改尺子怎么画，不改版图。本助手不能替你改。"
)
_ANSWER_EMPTY = (
    "空层会变灰。层列表右键 Hide Empty Layers 可以把空层藏起来。"
    "要按当前窗口判断有没有图形：Test For Shapes in View。"
    "这只影响看图，不是 Clear Layer，不删图形。本助手不能替你点。"
)
_ANSWER_INVALID = (
    "层看得见但点不中：层列表里对它右键 Make invalid，旁边会有一个小 x。"
    "改回来用 Make valid。这不是只读模式，图形还在。"
    "本助手不能替你改这一项。"
)
_ANSWER_SESSION = (
    "打开上次的窗口、书签和层颜色：File → Restore Session，文件是 .lys。"
    "保存用 File → Save Session。这不是「保存版图」，不写 GDS。"
    "本助手不能替你恢复会话。"
)
_ANSWER_LIBRARY = (
    "单元库在左边 Cells 下面的 Library View。可以从库里拖到版图，含 PCell。"
    "本助手不能从库里放，只能对已经在这张图里的单元用 insert_instance。"
)
_ANSWER_BROWSE = (
    "按列表翻图形：Tools → Browse Shapes。翻实例：Tools → Browse Instances。"
    "本助手不能替你开这两个框。"
)
_ANSWER_READER = (
    "读入时的单位和层映射：File → Reader Options。"
    "DXF 错 1000 倍就看里面的 DXF 页。本助手不改读入选项。"
)
_ANSWER_LOG = (
    "程序打出来的消息在 File → Log Viewer。"
    "只看日志，不改版图。本助手不能替你开。"
)
_ANSWER_WRITER = (
    "写出时的格式选项在 File → Writer Options。"
    "这不是另存为，也不会自己存盘。本助手不改写出选项。"
)
_ANSWER_CELL_LIST = (
    "左边 Cells 里右键可以改列表。"
    "改成一列、不用树：Flat Cell List。"
    "按名字或按面积排：Sorting → By Name，或 By Area - Small To Large / By Area - Large To Small。"
    "多张图的单元树并排：Split Mode。"
    "这只改看的列表，不改版图里的层次。本助手不能替你点。"
)
_ANSWER_LAYER_TAB = (
    "层列表分成几套显示：右键 Tabs → New Tab。"
    "改名用 Rename Tab，去掉用 Remove Tab。"
    "只影响看图，可以跟层颜色一起存进 .lyp。本助手不能替你分页。"
)
_ANSWER_LAYER_GROUP = (
    "把几层收成一组：层列表里选中后右键 Group，散开用 Ungroup。"
    "按每张图分开：Regroup Layer Entries → By Layout Index，也可以 By Datatype 或 By Layer。"
    "只改层列表怎么收，不改 GDS。本助手不能替你分组。"
)
_ANSWER_NEW_LAYER = (
    "在版图里新建一层：Edit → Layer → New Layer。"
    "只在列表里加一条显示、不新建版图层：层列表右键 Insert Layer Entry。"
    "本助手不能加层。"
)
_ANSWER_25D = (
    "立体看一下：Tools → 2.5d View。"
    "要自己写挤出脚本，新建用 New 2.5d Script，窗口关了用 Open Window。"
    "这只是看，不进 GDS。本助手不编高度，也不写脚本。"
)
_ANSWER_LVS = (
    "版图对原理图：Tools → LVS，自己写脚本，新建用 New LVS Script。"
    "本助手不跑 LVS，也不编网表或规则。"
)
_ANSWER_RENAME_CELL = (
    "给单元改名：Edit → Cell → Rename Cell。"
    "左边 Cells 里右键也有这一项。这改的是单元名，不是按名字去选。"
    "本助手不能改名。"
)
_ANSWER_DELETE_CELL = (
    "删掉一个单元：Edit → Cell → Delete Cell。"
    "对话框会问浅删、深删，还是连子单元一起删。"
    "这不是选中后按 Delete，也不是删一层。本助手不能删单元。"
)
_ANSWER_REPLACE_CELL = (
    "把一个单元换成另一个：Edit → Cell → Replace Cell。"
    "对话框会问替换多深。本助手不能替你换。"
)
_ANSWER_ORIGIN_CELL = (
    "改某个单元自己的原点：Edit → Cell → Adjust Origin。"
    "这改的是单元参考点，不是画面上的坐标轴。本助手不能改原点。"
)
_ANSWER_STATIC_CELL = (
    "把当前单元转成普通单元：Edit → Cell → Convert Cell To Static。"
    "整张图一起转：Edit → Convert All Cells To Static。"
    "转完就不再跟着 PCell 参数变。本助手不能转。"
)
_ANSWER_WHERE_CELL = (
    "当前单元在左边树的哪一条：Cells 里右键 Where am I?。"
    "这只是定位，不改层次。本助手不能替你点。"
)
_ANSWER_SAVE_CELLS = (
    "只把选中的单元另存出去：左边 Cells 里右键 Save Selected Cells As。"
    "这不是「保存版图」，也不是整张图另存为。本助手不能替你另存单元。"
)
_ANSWER_USER_PROPS = (
    "单元上的用户属性：Edit → Cell → User Properties，左边 Cells 右键也有。"
    "这不是选中图形后的面积和周长。本助手不能改这些属性。"
)
_ANSWER_LAYER_SORT = (
    "层列表怎么排：层列表里右键 Sort By。"
    "可以按 Name，或按 Layout Index, Layer And Datatype 这几种顺序。"
    "只改列表顺序，不改 GDS。本助手不能替你排。"
)
_ANSWER_LAYER_ENTRY = (
    "只删层列表里的一行、图形还在：右键 Delete Layer Entry。"
    "列表里多出来、版图里没有的行：Clean Up Layer Entries。"
    "版图里有、列表里没有的层：Add Other Layer Entries。"
    "真要删掉版图里的这一层，用 Edit → Layer → Delete Layer。"
    "本助手不能改层列表。"
)
_ANSWER_MARKERS_VIEW = (
    "标记整片不显示：View → Show Markers 把它勾上。"
    "要看检查打出来的条目，仍是 Tools → Marker Browser。"
    "本助手不能替你开关。"
)
_ANSWER_UNRESOLVED = (
    "缺引用的单元要不要画出来：View → Show Unresolved References。"
    "只影响看图。本助手不能替你开关。"
)
_ANSWER_POINTER = (
    "鼠标指到图形上就亮一下：View → Highlight Object Under Mouse。"
    "坐标跟着鼠标：View → Mouse Tracking。十字线：View → Crosshair Cursor。"
    "只影响看，不改图。本助手不能替你开。"
)
_ANSWER_REDRAW = (
    "画面卡住要重画：Display → Redraw。"
    "这只刷新窗口，不改版图，也不是重新读文件。"
    "本助手不能替你重画。"
)
_ANSWER_RESTORE_WIN = (
    "面板拖乱了要回到默认：View → Restore Window。"
    "这恢复的是窗口布局，不是上一画面，也不是恢复会话。"
    "本助手不能替你复位。"
)
_ANSWER_DISTRIBUTE = (
    "把选中的几块均匀排开：Edit → Selection → Distribute。"
    "这不是对齐到网格。本助手不能替你排。"
)
_ANSWER_SIZE_SHAPES = (
    "只胀缩选中的图形：Edit → Selection → Size Shapes。"
    "整层用 Edit → Layer → Size。正数胀、负数缩，单位是 µm。"
    "本助手不会偏置。"
)
_ANSWER_MOVE_UP = (
    "把选中图形提进父单元：Edit → Selection → Move Up In Hierarchy。"
    "这是改层次，不是 Display → Ascend 那种只看上层。本助手不能提。"
)
_ANSWER_COMBINE = (
    "画的时候和底下的图形做运算，是工具栏的背景模式，不是层运算。"
    "正常是 Add。和背景并成一块是 Merge，减掉是 Erase，只留重叠是 Mask，取差是 Diff。"
    "画完切回 Add。这和 Edit → Selection → Merge Shapes 不是一回事。"
    "本助手不能替你改这个模式。"
)
_ANSWER_NEW_LAYOUT = (
    "新开一张空版图：File → New Layout。"
    "对话框里填顶层单元名和数据库单位。"
    "这不是新建一个单元，也不是新建一层。本助手不能新建版图。"
)
_ANSWER_RECENT = (
    "最近开过的文件：File → Open Recent。"
    "本助手不能替你打开。"
)
_ANSWER_PRINT = (
    "打印版图：File → Print。"
    "本助手不能替你打印。"
)
_ANSWER_CLIP = (
    "截图进剪贴板：File → Screenshot to clipboard。"
    "存成文件仍是 File → Screenshot。本助手不能替你截。"
)
_ANSWER_STATS = (
    "看这张图的统计：File → Layout Statistics。只看数字，不改图。"
    "数据库单位和技术在 File → Layout Properties。画完不要改数据库单位，多边形会按比例缩放。"
    "本助手不改这些。"
)
_ANSWER_SOURCE = (
    "改层列表里这一行指向哪一层：右键 Select Source。"
    "这只改显示从哪取，不搬图形。"
    "要搬图形用 Edit → Selection → Change Layer，要改层号用 Edit → Layer → Edit Layer Specification。"
    "本助手不能改来源。"
)
_ANSWER_PANELS = (
    "面板被关掉时再打开：View → Cells 是单元树，View → Libraries 是单元库，"
    "View → Bookmarks 是书签列表，View → Layer Toolbox 是层花纹。"
    "只是把面板打开，不改图。本助手不能替你拖面板。"
)
_ANSWER_CLOSE = (
    "关掉当前这张图：File → Close。"
    "关掉打开的每一张：File → Close All。"
    "这不是关层。层全关是层列表右键 Hide All。"
    "本助手不能替你关文件。"
)
_ANSWER_CLONE = (
    "把当前窗口再复制一份：File → Clone Panel。"
    "另开一个空窗口是 File → New Panel，或 File → Open in New Panel。"
    "本助手不能替你复制窗口。"
)
_ANSWER_PULL = (
    "把其他窗口里的版图收进当前这张：File → Pull In Other Layout。"
    "这是拷进当前文件，不是 File → Open in Same Panel 那种叠着看。"
    "本助手不能替你拉。"
)
_ANSWER_SAVE_ALL = (
    "把打开的文件都存盘：File → Save All。"
    "只存当前这张，仍要精确说「保存版图」，侧栏点允许后才写。"
    "本助手不会因为这句话去存盘。"
)
_ANSWER_REFRESH_LIB = (
    "单元库内容变了要重读：File → Refresh Libraries。"
    "这不是 File → Reload，也不打开 Library View。"
    "本助手不能替你刷新库。"
)
_ANSWER_LOAD_LYP = (
    "读入一套层颜色：File → Load Layer Properties。"
    "最近用过的在 File → Recent Layer Properties。"
    "存回去仍是 File → Save Layer Properties。只改显示，不改图形。"
    "本助手不能替你读。"
)
_ANSWER_RECENT_SESSION = (
    "最近的会话文件：File → Recent Sessions。"
    "指定打开一个 .lys 仍是 File → Restore Session。"
    "本助手不能替你打开。"
)
_ANSWER_UNDO_LIST = (
    "从列表里挑一步撤销：Edit → Undo by List。"
    "重做列表是 Edit → Redo by List。"
    "直接退回上一步仍是打「撤销」。本助手不能替你点这个列表。"
)
_ANSWER_PACKAGES = (
    "安装或更新 KLayout 软件包：Tools → Manage Packages。"
    "这是 Salt 包管理，不是 Tools → Manage Technologies，也不是宏。"
    "本助手不能替你装包。"
)
_ANSWER_NO_STIPPLE = (
    "看图时不要斜线和点状：View → Show Layers Without Fill。"
    "这只改显示。层花纹本身在 Layer Toolbox，铺假填充是 Edit → Utilities → Fill。"
    "本助手不能替你改这个开关。"
)
_ANSWER_VIS_FOLLOWS = (
    "点中哪一层就显示哪一层：层列表右键勾 Visibility Follows Selection。"
    "只显示一次选中的层是右键 Show Only Selected，不是这个开关。"
    "本助手不能替你勾。"
)
_ANSWER_TOP_OBJECTS = (
    "选择时只点到最上面的对象：View → Select Top Level Objects。"
    "这不是把单元 Display → Show As New Top，也不是层次里的 Top Level Only。"
    "本助手不能替你改这个开关。"
)
_ANSWER_SEL_BOOL = (
    "只对选中的图形做运算：Edit → Selection 里，"
    "交是 Intersection - Others With First，"
    "减是 Subtraction - Others From First，"
    "按第一块切开内外是 Separate - First into Inside/Outside Others。"
    "整层运算仍是 Edit → Layer → Boolean Operations。"
    "并成一块仍是 Merge Shapes。本助手不会做这些运算。"
)
_ANSWER_AREA_PERI = (
    "选中图形的面积和周长一起算：Edit → Selection → Area and Perimeter。"
    "重叠的块会并成一次再算。单个图形的属性框仍是 Edit → Properties。"
    "本助手不能替你算。"
)
_ANSWER_LAYOUT_XFORM = (
    "整张版图一起变，不是只改选中，也不是只转画面："
    "Edit → Layout 里，左右翻是 Flip Horizontally，上下翻是 Flip Vertically，"
    "顺时针是 Rotate Clockwise，逆时针是 Rotate Counterclockwise，"
    "任意角度是 Rotation By Angle，按比例是 Scale，挪开一段是 Move By。"
    "只转看的方向用 Display → Global Transformation。"
    "本助手不能改整张版图的方向和比例。"
)
_ANSWER_TAP = (
    "把离鼠标最近的边或角吸过来：Edit → Selection → Tap。"
    "这是一次性吸过去，不是工具栏 Partial 那种一直改顶点。"
    "本助手不能替你吸。"
)
_ANSWER_INTERACTIVE = (
    "粘贴后还能拖到位置：Edit → Paste Interactive。"
    "复制一份再拖：Edit → Duplicate Interactive。"
    "原地再来一份、不跟着走，仍是 Edit → Duplicate。"
    "本助手不能替你拖。"
)
_ANSWER_SELECT_NEXT = (
    "选中下一个图形：Edit → Select Next Item。"
    "要加进已选的、不换掉原来的，按住 Shift 用 Select Next Item too。"
    "一次全选仍是 Edit → Select All。本助手不能替你逐个点。"
)
_ANSWER_BOOKMARK_FILE = (
    "书签存成文件：Bookmarks → Save Bookmarks。读回来：Bookmarks → Load Bookmarks。"
    "最近用过的在 Bookmarks → Recent Bookmark Files。整理列表：Bookmarks → Manage Bookmarks。"
    "跳到某个书签：Bookmarks → Goto Bookmark。"
    "书签跟着当前选中走：书签面板右键 Follow Selection。"
    "记下现在这个窗口仍是 Bookmarks → Bookmark This View。"
    "本助手不能替你读写书签。"
)
_ANSWER_LAYER_INVERT = (
    "层列表里反着选：右键 Invert Selection。"
    "这是选层，不是画布上取消全选。取消全选是 Edit → Unselect All。"
    "本助手不能替你反选。"
)
_ANSWER_LAYER_TOGGLE = (
    "把层列表里选中行的显示反过来：右键 Toggle Visibility。"
    "全部关掉仍是 Hide All。本助手不能替你点。"
)
_ANSWER_LAYER_RENAME = (
    "只改层列表里这一行的显示名：右键 Rename。"
    "不改层号。改层号用 Edit → Layer → Edit Layer Specification。"
    "给单元改名是 Edit → Cell → Rename Cell。本助手不能改显示名。"
)
_ANSWER_SHAPES_IN_VIEW = (
    "按当前窗口判断哪些层是空的：层列表右键 Test For Shapes In View。"
    "整个文件里的空层变灰，仍是 Hide Empty Layers。"
    "只改显示。本助手不能替你勾。"
)
_ANSWER_EXIT = (
    "退出 KLayout：File → Exit。"
    "只关当前这张图是 File → Close，不是退出程序。"
    "本助手不能替你退出。"
)
_ANSWER_TIPS = (
    "把入门提示再打开：Help → Show All Tips。"
    "说明书在 Help → Assistant。"
    "本助手不能替你开帮助。"
)
_ANSWER_IMPORT_CURRENT = (
    "把别的格式导进当前这张图：File → Import → Other Files Into Current。"
    "这不是另开一个文件，也不是把已经打开的另一张版图 Pull In 进来。"
    "DXF 比例不对仍看 File → Reader Options。本助手不能替你导。"
)
_ANSWER_ANGLE = (
    "画的时候限制方向：Edit → Editor Options（F3）里的 Angle Constraints。"
    "横平竖直是 Manhattan，斜向 45 度是 Diagonal，任意角度是 Any Angle。"
    "这是鼠标约束，不是网格，也不改已经画好的图形。本助手不能替你改。"
)
_ANSWER_VARIANTS = (
    "让每个实例各自一份、改一个不影响其他：Edit → Selection → Make Cell Variants。"
    "这不是新建单元，也不是把阵列拆开。本助手不开放 cell.create，也不能替你做。"
)
_ANSWER_SEL_STATIC = (
    "把选中的参数图形收成普通图形：Edit → Selection → Convert To Static Cell。"
    "整个单元转成普通单元是 Edit → Cell → Convert Cell To Static。"
    "整张图是 Edit → Convert All Cells To Static。"
    "本助手不能转。"
)
_ANSWER_SEL_PCELL = (
    "把选中的多边形收成参数单元：Edit → Selection → Convert To PCell。"
    "画圆仍是先画方块，再转 BASIC.CIRCLE。本助手不开放 insert_pcell。"
)
_ANSWER_CELL_COPY = (
    "在左边单元树里复制一个单元：对它右键 Copy。"
    "对话框里 Shallow copy 不带下层，Deep copy 连同下层一起复制。"
    "剪切、粘贴也在这个右键里：Cut、Paste。"
    "这不是画布上的 Ctrl+C，也不是 Edit → Duplicate，更不是 Edit → Layer → Copy Layer。"
    "本助手不能替你复制单元。"
)
_ANSWER_LAYER_ROW_COPY = (
    "只复制层列表里的一行显示：层列表右键 Copy，剪切用 Cut，粘到另一处用 Paste。"
    "这不搬图形。整层图形复制仍是 Edit → Layer → Copy Layer。"
    "本助手不能替你复制层条目。"
)
_ANSWER_SELECT_FILTER = (
    "某一类对象点不中：Edit → Select 里看勾选。"
    "全部重新允许选：Enable All。全部不让选：Disable All。"
    "这不是取消已经选中的东西。取消全选仍是 Unselect All。"
    "本助手不能替你改这个过滤。"
)
_ANSWER_CANCEL = (
    "停掉正在进行的鼠标操作：Edit → Cancel，或按 Esc。"
    "这不撤销已经画完的图形。退回上一步仍是打「撤销」。"
    "本助手不能替你按 Esc。"
)
_ANSWER_CLIP_TOOL = (
    "按矩形把当前单元裁出去：Edit → Utilities → Clip Tool。"
    "可以填四个坐标，用某一层上的方块，或用尺子两端当角。对话框里填新单元的名字。"
    "裁完多出一个顶层单元，子层次还留着。转过任意角度的实例裁不准。"
    "这不是填充，也不是打平。本助手不能替你裁。"
)
_ANSWER_MAKE_ARRAY = (
    "把已经选中的实例或图形排成阵列：Edit → Selection → Make Array。"
    "填行数、列数和间距。这不是把整层拿去阵列，也不是拆开已有阵列。"
    "从零做阵列仍是先做单元再 Instance。本助手不能替你排。"
)
_ANSWER_IMAGE_STACK = (
    "清掉全部底图：Edit → Images → Clear All Images。"
    "选中的底图挪到最前或最后：同一菜单里的 "
    "Image Stack: Selected Images to Front，或 Selected Images to Back。"
    "只是不显示：View → Show Images。图片不进 GDS。新加仍是 Edit → Add Image。"
    "本助手不能替你改底图。"
)
_ANSWER_CANVAS_COPY = (
    "把选中的图形或实例复制：Edit → Copy。剪切是 Edit → Cut，贴回来是 Edit → Paste。"
    "原地再来一份仍是 Edit → Duplicate。粘贴时拖着走是 Paste Interactive。"
    "单元树右键 Copy 是复制单元，层列表右键 Copy 不搬图形，整层图形是 Copy Layer。"
    "本助手不能替你复制。"
)
_ANSWER_RULER_KIND = (
    "尺子有几种模板，在尺子按钮的下拉里选，也可以在 Edit → Ruler And Annotation Setup 的 Templates 页里改。"
    "折线是 Multi-ruler，十字是 Cross，沿着边量是 Measure edge，量角度是 Angle，量半径是 Radius。"
    "量椭圆是 Ellipse，量方框是 Box。这些只是标注，不进 GDS。"
    "清掉仍是 Clear All Rulers。本助手不能替你量。"
)
_ANSWER_SNAP_OBJECTS = (
    "画的时候吸到别的图形：Edit → Editor Options（F3）→ Basic Editing → Snapping 里的 Snap to other objects。"
    "挪的时候吸到格点：同一处的 Snap to grid while moving。"
    "这不是 View → Show Grid，也不是尺子设置里的 Snap to edge。本助手不能替你开。"
)
_ANSWER_COPY_MODE = (
    "复制实例时带不带里面的图形：Edit → Editor Options（F3）→ Basic Editing → Hierarchical Features → Copy mode。"
    "只复制实例是 Shallow mode (instance only)，连同单元内容是 Deep mode (instance and cell)，每次问是 Ask。"
    "这不是单元树右键的 Shallow copy / Deep copy。本助手不能替你改。"
)
_ANSWER_MOVE_SHAPES = (
    "拖动时还看得到图形：Edit → Editor Options（F3）→ Basic Editing → Instance Display 里的 Show shapes while moving。"
    "后面的数字是最多画多少个。这只影响拖动时的显示，不改版图。本助手不能替你改。"
)
_ANSWER_TEXT_OPT = (
    "文字工具打开后看 Edit → Editor Options（F3）的 Text 页。"
    "字号是 Text size。对齐在 Alignment：横是 Left、Center、Right，竖是 Top、Center、Bottom。"
    "字号和对齐写不进 OASIS。这是标注，不上掩模。本助手不开放 insert_text。"
)
_ANSWER_PATH_OPT = (
    "路径工具打开后看 Edit → Editor Options（F3）的 Path 页。"
    "线宽是 Width，单位 µm。端头 Type 有 Flush、Square、Variable、Round。"
    "两端伸出在 Extensions 的 start 和 end。本助手不能替你画路径。"
)
_ANSWER_INST_OPT = (
    "放实例时看 Edit → Editor Options（F3）的 Instance 页。"
    "阵列勾 Array Instance，填 Rows、Columns、Row vector、Column vector。斜的向量有些系统不认。"
    "先镜像勾 Mirror，角度是 Rotation angle，倍数是 Scaling factor。按单元原点放下勾 Place origin of cell。"
    "这不是把已经选中的东西用 Make Array 排成阵列。本助手不能替你放。"
)
_ANSWER_LAYER_STYLE = (
    "层边线的粗细：选中层，在 Style 面板里选。0px 不画边，1px 是默认，2px 更粗。"
    "顶点上打叉是 Marked，普通是 Simple。"
    "方块上的对角叉在 Styles 里选 Cross，去掉是 No Cross，只对方块有效。"
    "这些只改显示，不进 GDS。本助手不能替你改。"
)
_ANSWER_LAYER_ANIM = (
    "让层闪，或让花纹滚动：选中层，在 Animation 面板里选。"
    "闪是 Blink，反相是 /Blink。两层相位不同会交替出现。"
    "只改显示，不进 GDS。本助手不能替你设。"
)
_ANSWER_RULER_SNAP = (
    "尺子吸多远：Rulers And Annotations → Snapping 里的 Snap range，单位是 pixel。"
    "同一页 Snap to grid 吸格点，Snap to edge / vertex 吸边和顶点，模板里关掉就无效。"
    "从 File → Setup 打开，或 Edit → Ruler And Annotation Setup。"
    "这不是 View → Show Grid，也不是画图时的 Snap to other objects。本助手不能替你改。"
)
_ANSWER_PCELL_OPT = (
    "放参数单元时改参数：先选 Instance 工具，再看 Edit → Editor Options（F3）的 PCell 页。"
    "普通单元这一页写 Not a PCell。"
    "这不是把多边形收成参数单元。本助手不开放 insert_pcell。"
)

_HOWTO = (
    (re.compile(r"层次.{0,16}(没了|看不见|看不到|不见了|消失)|阵列.{0,8}(没了|看不见|看不到|不见了)|hierarchy\s*levels?|层次在哪|显示层次|层次加一级|层次减一级|层次只看顶层|(?<![A-Za-z])levels(?![A-Za-z])|(?<![A-Za-z])full\s*hierarchy(?![A-Za-z])|(?<![A-Za-z])box\s*only(?![A-Za-z])|(?<![A-Za-z])top\s*level\s*only(?![A-Za-z])|increment\s*hierarchy|decrement\s*hierarchy", re.I), _ANSWER_LEVELS),
    (re.compile(r"点工具栏|工具栏.{0,8}(画|点)|box\s*工具|box\s*模式|move\s*模式|select\s*模式|选择模式|移动模式|鼠标模式|select\s*/\s*move", re.I), _ANSWER_TOOLBAR),
    (re.compile(
        r"清掉尺子|清尺子|尺子怎么清|清除尺子|清空尺子|clear\s*all\s*rulers",
        re.I,
    ), _ANSWER_CLEAR_RULER),
    (re.compile(
        r"尺子样式|尺子颜色|尺子怎么设|ruler\s*propert",
        re.I,
    ), _ANSWER_RULER_STYLE),
    (re.compile(
        r"量个角度|量半径|十字量|折线量距离|沿着边量|量一个椭圆|量一个方框|multi-ruler|measure\s*edge",
        re.I,
    ), _ANSWER_RULER_KIND),
    (re.compile(
        r"尺子吸点范围|尺子吸多远",
        re.I,
    ), _ANSWER_RULER_SNAP),
    (re.compile(r"尺子|怎么量距离|怎么量尺寸|量一下间距|量间距|(?<![A-Za-z])ruler(?![A-Za-z])", re.I), _ANSWER_RULER),
    (re.compile(
        r"关掉所有层|所有层都关|层全关|只显示选中的层|只显示选中层|层全部重新显示|hide\s*all|show\s*only\s*selected|show\s*all\s*layers",
        re.I,
    ), _ANSWER_HIDE_ALL),
    (re.compile(
        r"隐藏空层|空层怎么|哪些层是空|没用到的层|灰色的层|灰掉的层|层变灰|hide\s*empty",
        re.I,
    ), _ANSWER_EMPTY),
    (re.compile(
        r"新建一层|新加一层|(?<![A-Za-z])new\s*layer(?![A-Za-z])|插入层显示|插入层条目|(?<![A-Za-z])insert\s*layer\s*entry(?![A-Za-z])",
        re.I,
    ), _ANSWER_NEW_LAYER),
    (re.compile(r"隐藏.{0,6}层|层显示|层开关|只看某一层|关掉.{0,8}层", re.I), _ANSWER_LAYER_VIS),
    (re.compile(r"阵列.{0,10}重叠|重叠.{0,10}阵列|阵列.{0,6}叠|周期.{0,8}(太小|小于)|间距.{0,6}小于|间距太小|小于单元", re.I), _ANSWER_ARRAY),
    (re.compile(
        r"oasis|(?<![A-Za-z])oas(?![A-Za-z])|gds.{0,8}(?:和|vs|还是).{0,8}oas|oas.{0,8}(?:和|vs|还是).{0,8}gds|只要\s*gds|海德堡|heidelberg",
        re.I,
    ), _ANSWER_OASIS),
    (re.compile(
        r"只选顶层对象|只选最上面的对象|(?<![A-Za-z])select\s*top\s*level\s*objects(?![A-Za-z])",
        re.I,
    ), _ANSWER_TOP_OBJECTS),
    (re.compile(r"edit\s*in\s*place|就地编辑|改一个.{0,6}全变|点进去.{0,6}全变|点进.{0,12}全变|全部都变|全都变了|所有实例一起|旋转实例|实例.{0,4}转|改旋转", re.I), _ANSWER_EDIT),
    (re.compile(r"改实例|实例属性|select\s*top\s*level|层次.*(阵列|实例)|阵列行列|改阵列的行列|行列怎么改|实例还是单元|单元还是实例|level\s*1(?!\d)", re.I), _ANSWER_EDIT),
    (re.compile(r"阵列.{0,8}(?:层(?!次)|图层)|把.{0,6}(?:层(?!次)|图层).{0,8}阵列|(?:层(?!次)|图层).{0,8}阵列", re.I), _ANSWER_ARRAY),
    (re.compile(r"怎么.{0,6}(阵列|instance\s*array)|如何.{0,6}阵列|array\s*instance", re.I), _ANSWER_ARRAY),
    (re.compile(r"文字.{0,8}(掩模|上板|上图|打印)|字怎么上(?:掩模|板)|字.{0,6}不上(?:掩模|板)|文字工具|字是注释|文本工具|insert_text|印字", re.I), _ANSWER_TEXT),
    (re.compile(
        r"全部变成静态|所有单元转成静态|转成静态单元|转换成静态单元|convert\s*all\s*cells\s*to\s*static|convert\s*cell\s*to\s*static",
        re.I,
    ), _ANSWER_STATIC_CELL),
    (re.compile(
        r"收成参数单元|(?<![A-Za-z])convert\s*to\s*pcell(?![A-Za-z])",
        re.I,
    ), _ANSWER_SEL_PCELL),
    (re.compile(
        r"选中变成普通图形|(?<![A-Za-z])convert\s*to\s*static\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_SEL_STATIC),
    (re.compile(r"画圆|圆形|圆怎么画|圆变成|变成静态|静态单元|static\s*cell|pcell|basic\.circle|没有圆", re.I), _ANSWER_CIRCLE),
    (re.compile(r"阵列里的?(一颗|一个|单个)|拆阵列|打散阵列|resolve\s*arrays|cell\s*variants|做个?副本", re.I), _ANSWER_AREF),
    (re.compile(
        r"复制这个单元|单元树里复制|单元连下层复制|浅复制|深复制|(?<![A-Za-z])shallow\s*copy(?![A-Za-z])|(?<![A-Za-z])deep\s*copy(?![A-Za-z])",
        re.I,
    ), _ANSWER_CELL_COPY),
    (re.compile(r"复制粘贴|copy\s*paste|实例和单元|单元和实例|cell.{0,4}instance", re.I), _ANSWER_INSTANCE),
    (re.compile(
        r"读入层属性|载入层属性|加载层属性|(?<![A-Za-z])load\s*layer\s*propert",
        re.I,
    ), _ANSWER_LOAD_LYP),
    (re.compile(r"层颜色|层属性|\.lyp|(?<![A-Za-z])lyp(?![A-Za-z])|layer\s*propert|保存会话|save\s*session", re.I), _ANSWER_LYP),
    (re.compile(r"(?<![A-Za-z])dbu(?![A-Za-z])|数据库单位|坐标单位|显示单位|单位是微米|单位是\s*um|微米还是纳米", re.I), _ANSWER_DBU),
    (re.compile(r"默认存盘|默认.{0,4}保存|会不会.{0,6}(?:保存|存盘)|会自动保存|不保存|存盘|没存|未保存|星号|save_gds", re.I), _ANSWER_SAVE),
    (re.compile(
        r"撤销列表|重做列表|(?<![A-Za-z])undo\s*by\s*list(?![A-Za-z])|(?<![A-Za-z])redo\s*by\s*list(?![A-Za-z])",
        re.I,
    ), _ANSWER_UNDO_LIST),
    (re.compile(r"重做|(?<![A-Za-z])redo(?![A-Za-z])", re.I), _ANSWER_REDO),
    (re.compile(r"cells在哪|层面板|窗口左边|右边栏|面板在哪", re.I), _ANSWER_PANES),
    (re.compile(
        r"只删层列表|删掉层显示这一行|(?<![A-Za-z])delete\s*layer\s*entry(?![A-Za-z])|清掉多余的层显示|(?<![A-Za-z])clean\s*up\s*layer(?![A-Za-z])|把缺的层补进列表|(?<![A-Za-z])add\s*other\s*layer(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_ENTRY),
    (re.compile(
        r"复制层条目|层条目复制|层条目剪切|层条目粘贴|层列表这一行复制|(?<![A-Za-z])copy\s*layer\s*entry(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_ROW_COPY),
    (re.compile(
        r"清空一层|清掉这一层|清层|清空这层|复制一层|整层复制|复制整层|删掉这一层|删除这一层|删层|clear\s*layer|copy\s*layer|delete\s*layer",
        re.I,
    ), _ANSWER_LAYER_CLEAR),
    (re.compile(
        r"删除这个单元|删掉这个单元|删除一个单元|删掉一个单元|怎么删除单元|怎么删单元|(?<![A-Za-z])delete\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_DELETE_CELL),
    (re.compile(r"怎么删除|删掉选中|(?<![A-Za-z])delete(?![A-Za-z])", re.I), _ANSWER_DELETE),
    (re.compile(r"编辑模式|viewer\s*only|只读查看|只读模式|改不了图|改不了版图|进不了编辑", re.I), _ANSWER_EDIT_MODE),
    (re.compile(
        r"选中做交集|选中相减|选中切开|(?<![A-Za-z])intersection\s*-\s*others(?![A-Za-z])|(?<![A-Za-z])subtraction\s*-\s*others(?![A-Za-z])|(?<![A-Za-z])separate\s*-\s*first(?![A-Za-z])",
        re.I,
    ), _ANSWER_SEL_BOOL),
    (re.compile(
        r"布尔|层运算|合并多边形|合并图形|版图对比|两张版图|两张图怎么比|(?<![A-Za-z])xor(?![A-Za-z])|(?<![A-Za-z])boolean(?![A-Za-z])|diff\s*tool",
        re.I,
    ), _ANSWER_BOOLEAN),
    (re.compile(r"怎么.{0,8}(画)?(多边形|三角形)|如何.{0,8}(画)?(多边形|三角形)|多边形怎么画|三角形怎么画"), _ANSWER_POLYGON),
    (re.compile(
        r"单元原点|调单元原点|(?<![A-Za-z])adjust\s*origin(?![A-Za-z])",
        re.I,
    ), _ANSWER_ORIGIN_CELL),
    (re.compile(
        r"原点轴|显示原点|原点在哪|原点怎么(?:显示|开|看|找)|原点看不见|坐标轴|background.{0,8}axis"
        r"|\(0\s*,\s*0\).{0,8}(?:看不见|在哪|隐形)",
        re.I,
    ), _ANSWER_AXIS),
    (re.compile(r"(?<![A-Za-z])dxf(?![A-Za-z])|autocad|1000\s*倍", re.I), _ANSWER_DXF),
    (re.compile(r"shift.{0,8}多选|多选.{0,8}(ctrl|control)|ctrl.{0,8}多选|怎么多选|如何多选|多选怎么", re.I), _ANSWER_SHIFT),
    (re.compile(r"斜向|斜阵列|斜着阵列|非正交", re.I), _ANSWER_SLANT),
    (re.compile(
        r"网格|捕捉|吸附|(?<![A-Za-z])grid(?![A-Za-z])|(?<![A-Za-z])snap(?![A-Za-z])|snap\s*to",
        re.I,
    ), _ANSWER_GRID),
    (re.compile(
        r"写出选项|写出设置|(?<![A-Za-z])writer\s*options(?![A-Za-z])",
        re.I,
    ), _ANSWER_WRITER),
    (re.compile(
        r"另存为|另存一个|另存成|怎么导出|导出(?:成|为|gds|gdsii)?|(?<![A-Za-z])save\s*as(?![A-Za-z])|(?<![A-Za-z])export(?![A-Za-z])",
        re.I,
    ), _ANSWER_SAVE_AS),
    (re.compile(
        r"换层|换到另一层|改层号|层号怎么|(?<![A-Za-z])change\s*layer(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_MOVE),
    (re.compile(
        r"改顶点|改一个顶点|拉顶点|顶点怎么|挪一个角|拉一个角|改一个角|(?<![A-Za-z])partial(?![A-Za-z])",
        re.I,
    ), _ANSWER_PARTIAL),
    (re.compile(
        r"drc结果|标记怎么|报错标记|marker\s*browser|标记浏览器",
        re.I,
    ), _ANSWER_MARKER),
    (re.compile(
        r"日志|log\s*viewer",
        re.I,
    ), _ANSWER_LOG),
    (re.compile(
        r"设计规则|规则检查|工艺规则|(?<![A-Za-z])drc(?![A-Za-z])",
        re.I,
    ), _ANSWER_DRC),
    (re.compile(
        r"路径怎么|怎么画路径|走线怎么|(?<![A-Za-z])path(?![A-Za-z])",
        re.I,
    ), _ANSWER_PATH),
    (re.compile(
        r"选中怎么加大|选中怎么缩小|选中的图形加大|选中的图形缩小|(?<![A-Za-z])size\s*shapes(?![A-Za-z])",
        re.I,
    ), _ANSWER_SIZE_SHAPES),
    (re.compile(
        r"偏置|胀大|图形怎么?加大|图形怎么?缩小|整层加大|整层缩小|层怎么?加大|层怎么?缩小|(?<![A-Za-z])sizing(?![A-Za-z])",
        re.I,
    ), _ANSWER_SIZE),
    (re.compile(r"倒角|圆角|倒圆角|round\s*corners", re.I), _ANSWER_ROUND),
    (re.compile(
        r"搜索替换|查找替换|查找图形|搜索图形|search\s*and\s*replace",
        re.I,
    ), _ANSWER_SEARCH),
    (re.compile(
        r"填充图案|斜线填充|点状填充|层花纹|斜线怎么设|(?<![A-Za-z])stipple(?![A-Za-z])",
        re.I,
    ), _ANSWER_STIPPLE),
    (re.compile(
        r"(?<![不无])填充|假填充|金属填充|dummy\s*fill|(?<![A-Za-z])tiling(?![A-Za-z])",
        re.I,
    ), _ANSWER_FILL),
    (re.compile(
        r"选不中实例|实例选不中|什么都选不中|选择过滤|(?<![A-Za-z])enable\s*all(?![A-Za-z])|(?<![A-Za-z])disable\s*all(?![A-Za-z])",
        re.I,
    ), _ANSWER_SELECT_FILTER),
    (re.compile(
        r"怎么取消当前操作|正在做的怎么取消|按esc取消|(?<![A-Za-z])cancel(?![A-Za-z])",
        re.I,
    ), _ANSWER_CANCEL),
    (re.compile(
        r"(?<![完安])全选|取消全选|(?<![A-Za-z])select\s*all(?![A-Za-z])|(?<![A-Za-z])unselect(?![A-Za-z])",
        re.I,
    ), _ANSWER_SELECT_ALL),
    (re.compile(
        r"用户属性|(?<![A-Za-z])user\s*properties(?![A-Za-z])",
        re.I,
    ), _ANSWER_USER_PROPS),
    (re.compile(
        r"面积和周长|周长和面积|(?<![A-Za-z])area\s*and\s*perimeter(?![A-Za-z])",
        re.I,
    ), _ANSWER_AREA_PERI),
    (re.compile(r"属性怎么|怎么看属性|图形属性|面积怎么|怎么量面积|周长怎么", re.I), _ANSWER_PROPS),
    (re.compile(
        r"文字不显示|文字看不见|文字怎么显示|字看不见|字不显示|show\s*texts",
        re.I,
    ), _ANSWER_SHOW_TEXT),
    (re.compile(
        r"单元框|单元外框|cell\s*frames|show\s*cell\s*frames",
        re.I,
    ), _ANSWER_CELL_FRAME),
    (re.compile(
        r"下到子|进入子单元|进入子cell|回到上层|返回上层|上到父单元|下钻|不带父单元进去|不带上下文进去|(?<![A-Za-z])descend(?:\s*into)?(?![A-Za-z])|(?<![A-Za-z])ascend(?![A-Za-z])",
        re.I,
    ), _ANSWER_DESCEND),
    (re.compile(
        r"重新加载|重新读入|别人改了|外部改了|磁盘上改了|(?<![A-Za-z])reload(?![A-Za-z])",
        re.I,
    ), _ANSWER_RELOAD),
    (re.compile(
        r"单元面板不见|单元树不见|库面板不见|书签面板不见|层工具箱不见|layer\s*toolbox",
        re.I,
    ), _ANSWER_PANELS),
    (re.compile(
        r"书签存成文件|读入书签|保存书签|管理书签|跳到某个书签|书签跟着选中|最近的书签|(?<![A-Za-z])load\s*bookmarks(?![A-Za-z])|(?<![A-Za-z])save\s*bookmarks(?![A-Za-z])|(?<![A-Za-z])goto\s*bookmark(?![A-Za-z])",
        re.I,
    ), _ANSWER_BOOKMARK_FILE),
    (re.compile(r"书签|(?<![A-Za-z])bookmark(?![A-Za-z])", re.I), _ANSWER_BOOKMARK),
    (re.compile(r"鸟瞰|导航器|(?<![A-Za-z])navigator(?![A-Za-z])", re.I), _ANSWER_NAVIGATOR),
    (re.compile(r"背景色|背景颜色|深色背景|黑底|背景怎么改", re.I), _ANSWER_BACKGROUND),
    (re.compile(
        r"剪贴板|screenshot\s*to\s*clipboard",
        re.I,
    ), _ANSWER_CLIP),
    (re.compile(r"怎么截图|截图怎么|截图存成|存成图片|画面存成|怎么存截图", re.I), _ANSWER_SCREENSHOT),
    (re.compile(
        r"新面板|新视图|再开一个窗口|分屏|open\s*in\s*new\s*panel|new\s*panel",
        re.I,
    ), _ANSWER_PANEL),
    (re.compile(r"快捷键|热键|键位怎么|customize\s*menu", re.I), _ANSWER_KEYS),
    (re.compile(r"追网|顺网|连通关系|trace\s*net", re.I), _ANSWER_TRACE),
    (re.compile(
        r"上一视图|回到刚才的画面|刚才那个窗口|上一画面|previous\s*state|last\s*state",
        re.I,
    ), _ANSWER_PREVIOUS),
    (re.compile(
        r"当顶层|当成顶层|设为顶层|当新顶|显示成顶层|show\s*as\s*new\s*top",
        re.I,
    ), _ANSWER_NEW_TOP),
    (re.compile(
        r"隐藏单元|隐藏这个单元|单元别显示|显示全部单元|(?<![A-Za-z])hide\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_HIDE_CELL),
    (re.compile(
        r"加底图|套底图|加图片|叠图片|套图|add\s*image",
        re.I,
    ), _ANSWER_IMAGE),
    (re.compile(
        r"工艺怎么|绑定工艺|(?<![A-Za-z])technology(?![A-Za-z])|\.lyt",
        re.I,
    ), _ANSWER_TECH),
    (re.compile(
        r"gerber|导入lef|导入def|(?<![A-Za-z])lef(?![A-Za-z])|def怎么|def文件",
        re.I,
    ), _ANSWER_IMPORT),
    (re.compile(
        r"宏怎么|宏在哪|宏开发|macro\s*development|(?<![A-Za-z])macro(?![A-Za-z])",
        re.I,
    ), _ANSWER_MACRO),
    (re.compile(
        r"右键.{0,8}放大|滚轮缩放|滚轮怎么|拖动画布|怎么拖画面|画面怎么拖|画布怎么拖|shift.{0,6}右键",
        re.I,
    ), _ANSWER_MOUSE),
    (re.compile(
        r"画面转|视图转|整个窗口转|窗口转|global\s*transformation",
        re.I,
    ), _ANSWER_GLOBAL),
    (re.compile(
        r"视图同步|两个窗口一起|一起缩放|窗口跟着动|synchronized\s*views",
        re.I,
    ), _ANSWER_SYNC),
    (re.compile(
        r"同一窗口打开|叠着打开|叠在一起看|同一面板|open\s*in\s*same\s*panel",
        re.I,
    ), _ANSWER_SAME_PANEL),
    (re.compile(r"合并选中|把选中合并", re.I), _ANSWER_MERGE_SEL),
    (re.compile(
        r"粘贴时拖着走|粘贴到鼠标|(?<![A-Za-z])paste\s*interactive(?![A-Za-z])|复制时拖着走|(?<![A-Za-z])duplicate\s*interactive(?![A-Za-z])",
        re.I,
    ), _ANSWER_INTERACTIVE),
    (re.compile(
        r"原地复制|原地再复制|(?<![A-Za-z])duplicate(?![A-Za-z])",
        re.I,
    ), _ANSWER_DUPLICATE),
    (re.compile(
        r"按名字找单元|按名字选单元|单元怎么搜|搜单元名|select\s*cell",
        re.I,
    ), _ANSWER_SELECT_CELL),
    (re.compile(
        r"坐标怎么输入|怎么输入坐标|跳到坐标怎么|goto\s*position",
        re.I,
    ), _ANSWER_GOTO),
    (re.compile(
        r"层点不中|层选不中|层不能选|无效层|make\s*invalid|层上有个x|层上有个叉",
        re.I,
    ), _ANSWER_INVALID),
    (re.compile(
        r"最近的会话|最近打开的会话|(?<![A-Za-z])recent\s*sessions(?![A-Za-z])",
        re.I,
    ), _ANSWER_RECENT_SESSION),
    (re.compile(
        r"恢复会话|打开会话|restore\s*session|\.lys",
        re.I,
    ), _ANSWER_SESSION),
    (re.compile(
        r"刷新单元库|单元库刷新|(?<![A-Za-z])refresh\s*libraries(?![A-Za-z])",
        re.I,
    ), _ANSWER_REFRESH_LIB),
    (re.compile(
        r"单元库|库视图|从库里拖|library\s*view",
        re.I,
    ), _ANSWER_LIBRARY),
    (re.compile(
        r"图形浏览器|实例浏览器|browse\s*shapes|browse\s*instances",
        re.I,
    ), _ANSWER_BROWSE),
    (re.compile(r"读入选项|reader\s*options", re.I), _ANSWER_READER),
    (re.compile(
        r"单元列表怎么排|单元按面积排|单元列表改成平的|单元列表改成一列|(?<![A-Za-z])flat\s*cell\s*list(?![A-Za-z])|(?<![A-Za-z])split\s*mode(?![A-Za-z])|单元树并排",
        re.I,
    ), _ANSWER_CELL_LIST),
    (re.compile(
        r"层标签页|层列表分页|层分页|(?<![A-Za-z])new\s*tab(?![A-Za-z])|(?<![A-Za-z])remove\s*tab(?![A-Za-z])|(?<![A-Za-z])rename\s*tab(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_TAB),
    (re.compile(
        r"层怎么分组|层分组|把层分成组|把层分组|(?<![A-Za-z])ungroup(?![A-Za-z])|regroup\s*layer",
        re.I,
    ), _ANSWER_LAYER_GROUP),
    (re.compile(r"2\.5\s*d|立体怎么看|立体看一下", re.I), _ANSWER_25D),
    (re.compile(
        r"(?<![A-Za-z])lvs(?![A-Za-z])|版图对原理图|原理图比对",
        re.I,
    ), _ANSWER_LVS),
    (re.compile(
        r"单元改名|改单元名|(?<![A-Za-z])rename\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_RENAME_CELL),
    (re.compile(
        r"替换单元|换成另一个单元|(?<![A-Za-z])replace\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_REPLACE_CELL),
    (re.compile(
        r"这个单元在树的哪|单元树里定位|(?<![A-Za-z])where\s*am\s*i(?![A-Za-z])",
        re.I,
    ), _ANSWER_WHERE_CELL),
    (re.compile(
        r"只存选中的单元|另存选中单元|(?<![A-Za-z])save\s*selected\s*cells(?![A-Za-z])",
        re.I,
    ), _ANSWER_SAVE_CELLS),
    (re.compile(
        r"层怎么排序|层列表怎么排|层按名字排|(?<![A-Za-z])sort\s*layers(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_SORT),
    (re.compile(
        r"标记不显示|标记看不见|(?<![A-Za-z])show\s*markers(?![A-Za-z])",
        re.I,
    ), _ANSWER_MARKERS_VIEW),
    (re.compile(
        r"未解析引用|悬空引用|(?<![A-Za-z])show\s*unresolved(?![A-Za-z])|(?<![A-Za-z])ghost\s*cell(?![A-Za-z])",
        re.I,
    ), _ANSWER_UNRESOLVED),
    (re.compile(
        r"鼠标下高亮|指着就高亮|十字光标|十字线|鼠标跟踪|(?<![A-Za-z])crosshair(?![A-Za-z])|(?<![A-Za-z])mouse\s*tracking(?![A-Za-z])|highlight\s*object\s*under\s*mouse",
        re.I,
    ), _ANSWER_POINTER),
    (re.compile(
        r"刷新画面|怎么重画|(?<![A-Za-z])redraw(?![A-Za-z])",
        re.I,
    ), _ANSWER_REDRAW),
    (re.compile(
        r"面板复位|窗口布局恢复|(?<![A-Za-z])restore\s*window(?![A-Za-z])",
        re.I,
    ), _ANSWER_RESTORE_WIN),
    (re.compile(
        r"均匀排开|等间距摆开|均匀分布|(?<![A-Za-z])distribute(?![A-Za-z])",
        re.I,
    ), _ANSWER_DISTRIBUTE),
    (re.compile(
        r"图形提到上层|提到父单元|提进父单元|move\s*up\s*in\s*hierarchy",
        re.I,
    ), _ANSWER_MOVE_UP),
    (re.compile(
        r"擦除模式|背景模式|画的时候减掉|和背景合并|(?<![A-Za-z])combine\s*mode(?![A-Za-z])",
        re.I,
    ), _ANSWER_COMBINE),
    (re.compile(
        r"新建版图|新开一张空|(?<![A-Za-z])new\s*layout(?![A-Za-z])",
        re.I,
    ), _ANSWER_NEW_LAYOUT),
    (re.compile(
        r"最近打开|最近开过|(?<![A-Za-z])open\s*recent(?![A-Za-z])",
        re.I,
    ), _ANSWER_RECENT),
    (re.compile(r"怎么打印|打印版图", re.I), _ANSWER_PRINT),
    (re.compile(
        r"版图统计|统计这张图|(?<![A-Za-z])layout\s*statistics(?![A-Za-z])|版图属性|(?<![A-Za-z])layout\s*properties(?![A-Za-z])",
        re.I,
    ), _ANSWER_STATS),
    (re.compile(
        r"层来源|显示来源|改这一行指向|(?<![A-Za-z])select\s*source(?![A-Za-z])",
        re.I,
    ), _ANSWER_SOURCE),
    (re.compile(
        r"关掉这张图|关掉当前这张|关掉所有版图|关掉全部版图|(?<![A-Za-z])close\s*all(?![A-Za-z])",
        re.I,
    ), _ANSWER_CLOSE),
    (re.compile(
        r"克隆当前面板|克隆面板|复制当前窗口|(?<![A-Za-z])clone\s*panel(?![A-Za-z])",
        re.I,
    ), _ANSWER_CLONE),
    (re.compile(
        r"把其他版图拉进来|拉入其他版图|(?<![A-Za-z])pull\s*in\s*other(?![A-Za-z])",
        re.I,
    ), _ANSWER_PULL),
    (re.compile(
        r"全部保存|保存所有|存所有打开的|所有打开的一起写盘|(?<![A-Za-z])save\s*all(?![A-Za-z])",
        re.I,
    ), _ANSWER_SAVE_ALL),
    (re.compile(
        r"管理软件包|管理插件包|(?<![A-Za-z])manage\s*packages(?![A-Za-z])",
        re.I,
    ), _ANSWER_PACKAGES),
    (re.compile(
        r"层不要花纹|显示时不要斜线|(?<![A-Za-z])show\s*layers\s*without\s*fill(?![A-Za-z])",
        re.I,
    ), _ANSWER_NO_STIPPLE),
    (re.compile(
        r"选中层跟着显示|点中哪层就显示|(?<![A-Za-z])visibility\s*follows\s*selection(?![A-Za-z])",
        re.I,
    ), _ANSWER_VIS_FOLLOWS),
    (re.compile(
        r"整张版图左右翻|整张版图上下翻|整图按角度转|整张版图缩放|整图挪开一段|(?<![A-Za-z])flip\s*horizontally(?![A-Za-z])|(?<![A-Za-z])rotation\s*by\s*angle(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYOUT_XFORM),
    (re.compile(
        r"把边吸过来|把最近的边吸|(?<![A-Za-z])tap(?![A-Za-z])",
        re.I,
    ), _ANSWER_TAP),
    (re.compile(
        r"选下一个图形|选中下一个|(?<![A-Za-z])select\s*next\s*item(?![A-Za-z])",
        re.I,
    ), _ANSWER_SELECT_NEXT),
    (re.compile(
        r"层列表反选|(?<![A-Za-z])invert\s*selection(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_INVERT),
    (re.compile(
        r"显示反一反|(?<![A-Za-z])toggle\s*visibility(?![A-Za-z])",
        re.I,
    ), _ANSWER_LAYER_TOGGLE),
    (re.compile(
        r"层条目改名|层列表这一行改名",
        re.I,
    ), _ANSWER_LAYER_RENAME),
    (re.compile(
        r"只看当前窗口里有没有图形|(?<![A-Za-z])test\s*for\s*shapes\s*in\s*view(?![A-Za-z])",
        re.I,
    ), _ANSWER_SHAPES_IN_VIEW),
    (re.compile(
        r"退出程序|退出\s*klayout|(?<![A-Za-z])exit(?![A-Za-z])",
        re.I,
    ), _ANSWER_EXIT),
    (re.compile(
        r"入门提示|显示所有提示|(?<![A-Za-z])show\s*all\s*tips(?![A-Za-z])|(?<![A-Za-z])assistant(?![A-Za-z])",
        re.I,
    ), _ANSWER_TIPS),
    (re.compile(
        r"其他格式导进当前|导进当前这张图|(?<![A-Za-z])other\s*files\s*into\s*current(?![A-Za-z])",
        re.I,
    ), _ANSWER_IMPORT_CURRENT),
    (re.compile(
        r"只能横平竖直|只能正交|(?<![A-Za-z])angle\s*constraints(?![A-Za-z])|(?<![A-Za-z])manhattan(?![A-Za-z])",
        re.I,
    ), _ANSWER_ANGLE),
    (re.compile(
        r"每个实例单独一份|各自一份",
        re.I,
    ), _ANSWER_VARIANTS),
    (re.compile(
        r"按框裁|裁出版图|裁成新单元|(?<![A-Za-z])clip\s*tool(?![A-Za-z])",
        re.I,
    ), _ANSWER_CLIP_TOOL),
    (re.compile(
        r"把选中排成阵列|选中实例排成阵列|(?<![A-Za-z])make\s*array(?![A-Za-z])",
        re.I,
    ), _ANSWER_MAKE_ARRAY),
    (re.compile(
        r"清掉所有底图|底图移到最前|底图怎么放到最前|底图不显示|(?<![A-Za-z])clear\s*all\s*images(?![A-Za-z])|(?<![A-Za-z])show\s*images(?![A-Za-z])",
        re.I,
    ), _ANSWER_IMAGE_STACK),
    (re.compile(
        r"选中后复制|选中剪切掉|选中粘回去",
        re.I,
    ), _ANSWER_CANVAS_COPY),
    (re.compile(
        r"怎么吸到别的图形|挪的时候吸到格点",
        re.I,
    ), _ANSWER_SNAP_OBJECTS),
    (re.compile(
        r"复制时问带不带内容|复制实例带不带",
        re.I,
    ), _ANSWER_COPY_MODE),
    (re.compile(
        r"挪的时候还看见图|拖动时还显示图形",
        re.I,
    ), _ANSWER_MOVE_SHAPES),
    (re.compile(
        r"文字默认多大|文字字号|标注怎么对齐",
        re.I,
    ), _ANSWER_TEXT_OPT),
    (re.compile(
        r"路径默认多宽|路径端头|路径线宽",
        re.I,
    ), _ANSWER_PATH_OPT),
    (re.compile(
        r"阵列的行距|阵列的列距|实例先勾镜像",
        re.I,
    ), _ANSWER_INST_OPT),
    (re.compile(
        r"层的线宽|顶点打上叉|方块对角叉",
        re.I,
    ), _ANSWER_LAYER_STYLE),
    (re.compile(
        r"层闪一下|层交替闪|花纹跟着滚",
        re.I,
    ), _ANSWER_LAYER_ANIM),
    (re.compile(
        r"参数单元的参数在哪填",
        re.I,
    ), _ANSWER_PCELL_OPT),
)

_REFUSE = (
    (re.compile(r"画(个|一个)?圆|转成圆|basic\.circle|insert_pcell", re.I), _ANSWER_CIRCLE),
    (re.compile(r"(写|插|加|做)(个)?(文字|文本)|文字上(掩模|板)|insert_text", re.I), _ANSWER_TEXT),
    (re.compile(r"拆(开|掉)?阵列|打散阵列|resolve\s*arrays|只改(阵列里)?(的)?(一颗|一个)(?!顶点|角)", re.I), _ANSWER_AREF),
    (re.compile(r"新建(一个)?(cell|单元)|创建单元|做成(一个)?单元|cell\.create|make\s*cell", re.I), "本助手不开放 cell.create。把选中做成新单元请自己用 Edit → Selection → Make Cell。已有单元用 insert_instance。"),
    (re.compile(r"改(数据库单位|dbu)|把 dbu", re.I), _ANSWER_DBU),
    (re.compile(r"flatten|打平", re.I), "本助手不开放 flatten。层次要留着；重复结构用 instance，不要打平再复制多边形。"),
    (re.compile(r"(把|将)?.{0,8}(?:图层|[0-9]+/[0-9]+|层(?!次)).{0,8}(做)?阵列", re.I), _ANSWER_ARRAY),
    (re.compile(r"帮我点(一下)?(工具栏|box)|点一下工具栏", re.I), _ANSWER_TOOLBAR),
    (re.compile(r"画路径|画一条路径|走线|insert_path", re.I), _ANSWER_PATH),
    (re.compile(r"exec\.python|跑宏|跑脚本|执行脚本|执行宏", re.I), _ANSWER_MACRO),
)

_QUESTION = re.compile(r"怎么|如何|为什么|为何|什么意思|是不是|会不会|吗\b|？|\?")


@dataclass(frozen=True)
class CraftHit:
    kind: str
    spoken: str
    rule: str = ""


def _capsule_like(text: str) -> bool:
    blob = (text or "").strip()
    if not blob:
        return False
    try:
        from job_card import ACCEPT_LAST_CHIP, CAPSULE_MAP, SAVE_CHIP, SEE_CHIP, parse_typed_place, resolve_capsule
    except Exception:
        return False
    if blob in (ACCEPT_LAST_CHIP, SAVE_CHIP, SEE_CHIP) or resolve_capsule(blob) or parse_typed_place(blob):
        return True
    try:
        from klink_bridge import parse_industrial_brief, parse_typed_polygon
    except Exception:
        parse_industrial_brief = None
        parse_typed_polygon = None
    if parse_typed_polygon and parse_typed_polygon(blob):
        return True
    brief = parse_industrial_brief(blob) if parse_industrial_brief else None
    if brief and brief.get("ok"):
        return True
    for name in CAPSULE_MAP:
        if len(name) >= 4 and name in blob:
            return True
    return False


def format_craft(user_text: str = "") -> str:
    lines = [CORE]
    blob = user_text or ""
    extra = 0
    for pattern, line in _EXTRAS:
        if extra >= 2:
            break
        if pattern.search(blob):
            lines.append(line)
            extra += 1
    text = "\n".join(lines)
    if len(text) > CRAFT_MAX_CHARS:
        return text[: CRAFT_MAX_CHARS - 1] + "…"
    return text


def dispatch(user_text: str) -> Optional[CraftHit]:
    original = (user_text or "").strip()
    blob = " ".join(original.split())
    if not blob:
        return None
    try:
        from klink_bridge import parse_industrial_brief
    except Exception:
        parse_industrial_brief = None
    brief = parse_industrial_brief(original) if parse_industrial_brief else None
    if brief and not brief.get("ok"):
        return CraftHit("refuse", str(brief.get("spoken") or "整套没有写入。"), "industrial")
    if _capsule_like(blob) or _capsule_like(original):
        return None
    for pattern, spoken in _REFUSE:
        if pattern.search(blob):
            return CraftHit("refuse", spoken, "refuse")
    if _QUESTION.search(blob) or blob.startswith("心得"):
        for pattern, spoken in _HOWTO:
            if pattern.search(blob):
                return CraftHit("howto", spoken, "howto")
    for pattern, spoken in _HOWTO:
        if pattern.search(blob) and not re.search(r"画(?!面|布)|(?<!缩)放(?!大)|插入|保存|平移", blob):
            return CraftHit("howto", spoken, "howto")
    return None


def guard_submit(args: Optional[dict], user_text: str = "") -> tuple[Optional[dict], Optional[str]]:
    """Return (patched_args, abort_spoken). Either may be None."""
    raw = dict(args or {})
    purpose = str(raw.get("purpose") or "")
    intent = str(raw.get("intent") or "")
    blob = " ".join((user_text or purpose).split())
    if intent in ("inspect", "chat", "undo"):
        return None, None
    for pattern, spoken in _REFUSE:
        if pattern.search(blob) or pattern.search(purpose):
            return None, spoken
    if intent == "draw" and re.search(r"阵列|复刻|拷贝单元|insert_instance", purpose):
        return None, _ANSWER_INSTANCE
    return None, None
