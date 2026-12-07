# KLayout 人工使用心得

给每天开 KLayout 的人看：实验室 / 论坛 / 洁净间教程里的传统做法，不是官网手册，也不是客户 PDK。这些条目已编进 v2 控制环 `plugin/python/craft.py`（问答 0 轮模型，非法写入提交前拦住）。本机验证：Windows，KLayout **0.30.13**，可执行文件一般是 `klayout_app.exe`。

## 怎么开

默认经常是只读查看器，工具栏只有尺子和缩放。要改图必须进**编辑模式**：本机用 `klayout_app.exe -e`，或 Preferences → Editing mode → Use Editing Mode by default 后重启。

UCSB Nanofab 洁净间笔记（编辑模式、原点、dbu、圆、文字、单元与实例、OASIS、斜阵列）：<https://wiki.nanofab.ucsb.edu/wiki/KLayout_Design_Tips>

本机样例是 `klayout-panel\samples\00_new.gds`，顶层单元 `00_new`，`dbu=0.001`（1 dbu = 1 nm）。不要把它当客户验收件。画完以后不要改 Database Unit，多边形会按比例缩放。

打开后把原点轴显示出来（Preferences → Display → Background → Axis），否则 (0,0) 在画布上是隐形的。

salt 插件装在 `%USERPROFILE%\KLayout\salt\`。Agent Channel 是结到本仓 `plugin\` 的目录联接，**不改 KLayout C++**。

## 窗口怎么摆

- 左边：Cells、Layers、Layer Toolbox。Layers 选层、开关显示、给 Toolbox 改颜色；**不改 GDS 内容**，也不是 Agent Channel。
- 中间：画布。Select / Move / Box 是鼠标模式，不是一句命令。Agent **不能去点工具栏按钮**。
- 右边：Agent Channel。对话和允许/拒绝发生在图旁边。

图层颜色不进 GDS。要记住显示样式：File → Save Layer Properties（`.lyp`），或 File → Save Session。论坛老做法是让同名 `.lyp` 跟 GDS 一起自动加载。

论坛：打开版图时自动加载同伴 `.lyp`：<https://www.klayout.de/forum/discussion/102/application-note-automatically-load-a-companion-lyp-file>

## 单元、实例、阵列（最常踩）

不要靠复制粘贴铺一堆相同多边形。正确做法是：先做一个 **cell**，再在父 cell 里 **Instance** 它。阵列是对 **cell** 做 Array Instance，不是对某一层做阵列；改子 cell 里的图形，所有实例一起变。

Eric Le Brasseur 洁净间教程（先做 cell 再 Array Instance；层次 Level 1 改阵列属性，更深层次改的是子 cell 本身）：<https://github.com/ericlebrasseur/klayout-tutorial>

中文基本操作（Shift 多选不是 Ctrl；Array Instance 的周期必须大于 cell 尺寸且不要重叠；层次 Levels 调浅了阵列会看起来「没了」）：<https://zhuanlan.zhihu.com/p/29967206972>

论坛：阵列的是单元，不是层。往被阵列的 cell 里加图形，整排都会出现（Edit-In-Place）：<https://www.klayout.de/forum/discussion/2573/how-to-use-instance-array-command-for-different-layers>

默认经常是 **Edit in place**：点进去改的是子 cell 定义，不是这一颗实例的位置/旋转/阵列。要改实例本身：View → Select top level objects，或把层次降到能看见 cell 框再点。

论坛：选中实例却改到了 cell 定义：<https://www.klayout.de/forum/discussion/1501/fundamental-cell-instance-edit>

GDS 的阵列是一整块 AREF，不能单独改其中一颗。要动一颗：Edit → Selection → Resolve Arrays 拆成独立实例，或 Make Cell Variants 给这一路做副本。斜向（非正交）阵列送光罩前也要先 Resolve，很多掩模机不吃。

论坛：改阵列里的单个元素：<https://www.klayout.de/forum/discussion/647/coding-to-manipulate-individual-objects-of-an-array>

论坛总入口（版图师互相问的地方，不是手册目录）：<https://www.klayout.de/forum/>

## 圆、文字、文件

GDS 没有圆图元。方块 → Convert to PCell → BASIC.CIRCLE；送光罩前 Convert to Static Cell，否则有的掩模机吃不了 PCell。文字工具默认是注释，**只有多边形才上掩模**；要印字就 Convert to PCell → BASIC.TEXT。

OASIS 通常更小，还保留层名；有的机台（例如 Heidelberg MLA）仍只要 GDS，编辑用 OAS、导出前再转即可。从 AutoCAD 来的 DXF 经常单位错 1000 倍，先看 File → Reader Options → DXF。

## 网格、捕捉、另存为

显示网格：View → Show Grid。换一档：View → Grids，档位在 File → Setup → Application → Default Grids。画图时的格点在 Edit → Editor Options（F3）的 Editor grid：可关、跟全局网格、或单独指定。尺子吸到格点或吸到边/点：Edit → Ruler and annotations setup 里的 Snap to grid / Snap to edge。这只影响鼠标，不会把已经画好的图形吸到格点上。

另存为是 File → Save As，可以换路径或换成 GDS。Agent 只有你明确说「保存版图」才写回当前打开的文件，不会另存成新文件，也不会做格式转换。

层运算：Edit → Layer → Boolean Operations；同一层并起来用同菜单的 Merge。比较两张版图用 Tools → XOR Tool（几何差）或 Tools → Diff Tool（按单元和对象比）。Agent 不做布尔，也不会为了运算打平。

选中后换层：先在 Layers 里点目标层，再 Edit → Selection → Change Layer。只在同一张版图、同一个 cell 里搬。改整层的层号用 Edit → Layer → Edit Layer Specification。改一个顶点或一条边要点工具栏 Partial，不是整颗搬走。Path 是鼠标模式；Agent 没有画路径的工具，要多边形就给出至少 3 个 µm 顶点。

DRC 在 Tools → DRC，要自己写脚本。Agent 不跑 DRC，也没有客户规则，不会编间距或层用途。

整层胀缩：Edit → Layer → Size，正数胀、负数缩，单位是 µm。清掉一层里的图形用 Edit → Layer → Clear Layer；整层复制用 Copy Layer；删掉层条目用 Delete Layer。这和把显示关掉不是一回事。

倒圆角：选中后 Edit → Selection → Round Corners。把选中做成新单元：Edit → Selection → Make Cell。Agent 不开放 cell.create。按条件找图形：Edit → Search and Replace。填充：Edit → Utilities → Fill，用已有单元铺，不编密度规则。全选：Edit → Select All。选中后的面积和周长在 Edit → Properties。清掉尺子：选中后按 Delete，或 Edit → Clear All Rulers。尺子不进 GDS。

标注文字看不见：View → Show Texts，只影响显示。单元外框：View → Show Cell Frames。鸟瞰：View → Navigator。记下当前窗口：Bookmarks → Bookmark This View。带着父单元看子单元：Display → Descend，返回用 Display → Ascend；这不是去改子 cell。背景色和原点轴同一页：Preferences → Display → Background。画面存成图片：File → Screenshot。再开一个视图：File → Open in New Panel 或 File → New Panel。磁盘上的文件被改过：File → Reload，没存的改动会丢。快捷键：File → Setup → Application → Customize Menu。追网：Tools → Trace Net，要先有层间连接；Agent 不追网，也不编连接。

回到刚才的窗口：Display → Previous State，再向前是 Next State。这只退画面，不改版图。把某个单元单独当顶层：左边 Cells 里右键 Show As New Top（中键也可以），或 Display → Show As New Top。藏起一个单元：Cells 里右键 Hide，只影响看图。加底图或 SEM：Edit → Add Image，图片不进 GDS。检查标记：Tools → Marker Browser。本机工艺包：Tools → Technology Manager（.lyt），不是客户 PDK。Gerber、LEF、DEF：File → Import；GDS 用 File → Open。宏在 Macros → Macro Development。Agent 不跑宏，不开放 exec.python。

放大用右键拉框或滚轮。挪画面按住 Shift 再右键拖，不改图形。整个窗口转一下：Display → Global Transformation，只改看的方向。两个窗口一起动：View → Synchronized Views。两张图叠在同一个窗口：File → Open in Same Panel。所有层一起关：层列表右键 Hide All / Show All / Show Only Selected。层的斜线、点状在 Layer Toolbox 里改，不进 GDS，也不是铺填充。选中的几块并成一块：Edit → Selection → Merge Shapes。原地再来一份：Edit → Duplicate。按名字找单元：Display → Select Cell。输入坐标跳过去：Display → Goto Position。

尺子的颜色和样式在 Edit → Ruler and annotations setup，不改版图。空层会变灰，层列表右键 Hide Empty Layers 只是藏起来，不是 Clear Layer。层看得见但点不中：右键 Make invalid，改回来用 Make valid。打开上次的书签和层颜色：File → Restore Session（.lys），不是保存版图。单元库在左边 Cells 下面的 Library View。按列表翻图形或实例：Tools → Browse Shapes / Browse Instances。读入单位和层映射：File → Reader Options。

程序消息在 File → Log Viewer，不改版图。写出时的格式选项在 File → Writer Options，不是另存为，也不会自己存盘。左边 Cells 右键可以改列表：Flat Cell List 改成一列，Sorting 按名字或按面积排，Split Mode 把多张图的单元树并排；这不改层次。层列表右键 Tabs → New Tab 分成几套显示，Group / Ungroup 把层收成一组，Regroup Layer Entries 按版图或层号再分；都只改看图。在版图里新建一层用 Edit → Layer → New Layer；只加一条显示用 Insert Layer Entry。立体看用 Tools → 2.5d View，要自己写挤出脚本，不进 GDS。版图对原理图用 Tools → LVS，自己写脚本。Agent 不编高度、网表或规则。

选中的几块均匀排开：Edit → Selection → Distribute，不是对齐到网格。只胀缩选中的图形：Edit → Selection → Size Shapes；整层仍是 Edit → Layer → Size。把图形提进父单元：Edit → Selection → Move Up In Hierarchy，不是只看上层。画的时候和底下做运算是工具栏背景模式：Add、Merge、Erase、Mask、Diff，画完切回 Add，不是 Merge Shapes，也不是层运算。新开一张空版图：File → New Layout。最近开过的文件：File → Open Recent。打印：File → Print。截图进剪贴板：File → Screenshot to clipboard，存成文件仍是 Screenshot。统计和数据库单位：File → Layout Statistics、File → Layout Properties，画完不要改数据库单位。层列表这一行指向哪一层：右键 Select Source，不搬图形。层次加深、减一档、看全、只留顶层、只看框：Display 里的 Increment Hierarchy、Decrement Hierarchy、Full Hierarchy、Top Level Only、Box Only。面板被关掉：View → Cells、Libraries、Bookmarks、Layer Toolbox。

关掉当前这张图：File → Close。关掉打开的每一张：File → Close All，不是关层。当前窗口再复制一份：File → Clone Panel，不是 New Panel。把其他窗口的版图收进当前文件：File → Pull In Other Layout，不是叠着看。打开的文件一起存：File → Save All，不是精确的「保存版图」。单元库变了重读：File → Refresh Libraries，不是 Reload，也不打开 Library View。读入层颜色：File → Load Layer Properties，最近用过的在 Recent Layer Properties，存回去仍是 Save Layer Properties。最近的会话：File → Recent Sessions，指定打开 .lys 仍是 Restore Session。从列表挑一步：Edit → Undo by List，重做列表是 Redo by List；直接退回仍打「撤销」。安装软件包：Tools → Manage Packages，不是工艺，也不是宏。看图不要斜线：View → Show Layers Without Fill，不是铺填充。点中哪层就显示哪层：层列表右键 Visibility Follows Selection，不是 Show Only Selected。选择时只点最上面的对象：View → Select Top Level Objects，不是当顶层，也不是 Top Level Only。只对选中做运算：Edit → Selection 里的 Intersection - Others With First、Subtraction - Others From First、Separate - First into Inside/Outside Others；整层仍是 Boolean Operations。选中的面积和周长：Edit → Selection → Area and Perimeter，单个属性框仍是 Properties。整张版图一起翻、转、缩放或挪开：Edit → Layout 里的 Flip Horizontally、Flip Vertically、Rotate Clockwise、Rotate Counterclockwise、Rotation By Angle、Scale、Move By。只转看的方向仍是 Global Transformation。

把离鼠标最近的边或角吸过来：Edit → Selection → Tap，不是 Partial。粘贴或复制后还要拖位置：Edit → Paste Interactive、Duplicate Interactive；原地一份仍是 Duplicate。选中下一个图形：Edit → Select Next Item，加选是 Select Next Item too。书签存成文件、读回来、最近文件、整理、跳过去：Bookmarks 里的 Save Bookmarks、Load Bookmarks、Recent Bookmark Files、Manage Bookmarks、Goto Bookmark。记下当前窗口仍是 Bookmark This View。层列表反选：右键 Invert Selection，不是取消全选。选中行显示反过来：右键 Toggle Visibility。只改显示名：右键 Rename，不改层号。按当前窗口看空层：右键 Test For Shapes In View，整个文件的空层仍是 Hide Empty Layers。退出程序：File → Exit，不是 Close。入门提示：Help → Show All Tips，说明书是 Help → Assistant。别的格式导进当前图：File → Import → Other Files Into Current。画的时候只能横平竖直：Edit → Editor Options 里的 Angle Constraints，Manhattan / Diagonal / Any Angle，不是网格。每个实例各自一份：Edit → Selection → Make Cell Variants，不是拆阵列，也不是新建单元。选中的参数图形收成普通图形：Edit → Selection → Convert To Static Cell；整个单元仍是 Convert Cell To Static。多边形收成参数单元：Edit → Selection → Convert To PCell，画圆仍走 BASIC.CIRCLE。在单元树里复制单元：右键 Copy，Shallow copy 不带下层，Deep copy 连同下层。只复制层列表一行：右键 Copy，不搬图形，整层图形仍是 Copy Layer。某一类点不中：Edit → Select → Enable All 或 Disable All，不是取消全选。停掉正在进行的操作：Edit → Cancel 或 Esc，不是撤销。层全部重新显示：层列表右键 Show All。

按矩形把当前单元裁出去：Edit → Utilities → Clip Tool。可以填坐标、用某一层上的方块，或用尺子两端当角；裁完多出一个顶层单元，层次还留着，任意角度的实例裁不准。把已经选中的实例或图形排成阵列：Edit → Selection → Make Array，不是把整层拿去阵列。清掉底图：Edit → Images → Clear All Images；叠放顺序是 Image Stack，只隐藏是 View → Show Images，新加仍是 Add Image。画布上复制选中：Edit → Copy / Cut / Paste，不是单元树的 Copy，也不是 Copy Layer。鸟瞰窗口的 Options 里可以 Freeze。不带父单元钻进去是 Display → Descend Into，带着上下文仍是 Descend。

尺子按钮的下拉里有几种模板，也可以在 Edit → Ruler And Annotation Setup 的 Templates 页里改：折线 Multi-ruler、十字 Cross、沿着边 Measure edge、角度 Angle、半径 Radius，椭圆和方框只是标注。画的时候吸到别的图形，或挪的时候吸到格点，在 Edit → Editor Options（F3）→ Basic Editing → Snapping：Snap to other objects，以及 Snap to grid while moving。复制实例带不带里面的图形，在同一页 Hierarchical Features → Copy mode（Shallow / Deep / Ask），不是单元树右键的 Shallow copy。拖动时还看得到图形：Instance Display → Show shapes while moving。

文字工具打开后，Edit → Editor Options（F3）的 Text 页：字号是 Text size，对齐是 Alignment（横 Left / Center / Right，竖 Top / Center / Bottom）。字号和对齐写不进 OASIS，文字仍不上掩模。路径工具的 Path 页：线宽 Width，端头 Type 为 Flush、Square、Variable、Round，两端伸出是 Extensions 的 start 和 end。放实例的 Instance 页：Array Instance 里填 Rows、Columns、Row vector、Column vector；Mirror、Rotation angle、Scaling factor 是放下时的变换。这不是把已经选中的图形用 Make Array 排成阵列。

层边线粗细在 Style 面板：0px 不画边，1px 默认，2px 更粗。顶点打叉是 Marked，方块对角叉是 Styles 里的 Cross / No Cross。层闪或花纹滚动在 Animation 面板：Blink 和 /Blink。尺子吸多远在 Rulers And Annotations → Snapping 的 Snap range，单位 pixel。放参数单元时的参数在 Editor Options 的 PCell 页；普通单元写 Not a PCell。这些都不改 GDS。

给单元改名、删掉或换成另一个，用 Edit → Cell 里的 Rename Cell、Delete Cell、Replace Cell。改单元自己的原点用 Adjust Origin，不是画面坐标轴。转成普通单元用 Convert Cell To Static，整张图用 Edit → Convert All Cells To Static。当前单元在树的哪一条：Cells 右键 Where am I?。只另存选中的单元：同一处右键 Save Selected Cells As，不是保存整张版图。单元用户属性在 User Properties，不是图形的面积框。层列表排序用右键 Sort By。只删列表里的一行用 Delete Layer Entry，图形还在；清掉多余行用 Clean Up Layer Entries，把缺的层补进来用 Add Other Layer Entries。标记整片不显示时勾 View → Show Markers。缺引用的单元用 View → Show Unresolved References。鼠标指着就亮、坐标跟随和十字线在 View 菜单里。画面卡住用 Display → Redraw，只刷新窗口。面板拖乱了用 View → Restore Window，不是恢复会话。

## 本机 Agent 改图时另外容易踩的

- 写入走已装的 **klink 0.7.0**。第一扇窗口是 `127.0.0.1:8765`，再开一扇用下一个空端口；侧栏只连自己这扇窗口的端口。完全本地访问选定后直接执行；审批访问才在侧栏点允许。不要重写 klink。
- 默认可撤销、**默认不存盘**。关掉 KLayout 且不保存，磁盘上的 GDS 不变。只有明确说「保存版图」才 `save_gds`。
- 本机样例常用层 `2/0` 画框；拷已有单元用 `insert_instance`（例如 `ESD_CT_Pad_33` 列距 190 µm），不要用几个大矩形冒充焊盘。
- 坐标以 µm 面对用户。不要把多边形点列默认送进模型。要一次画很多个，用「按规格画」逐行写明层号和 µm；缺的不补。重复的焊盘写已有单元和阵列，不要拆成一堆矩形。
- 不要发明客户 PDK，不要开放 `exec.python` / `cell.create` / `insert_text`。
