# Agent Channel 能力边界（grain 0.2.1）

这是画图 / 放置 / 复刻的边界，不是全芯片设计师，也不是 PDK 编译器。grain 0.2.1 不改 `SYSTEM`。回退：`loop_mode=v1` 或关配方模式。热路径由控制环 `insert_instance` + 一批 `insert_boxes`，精确匹配胶囊可 0 轮模型且不跑配方提炼。Inspect/chat 作业卡不写入 `layout_cards.json`，也不占 12 张上限。空状态只放查询版图 / 看全图 / 读工程；写入配方打完整胶囊名。文档里的「查询当前版图 / 读一下当前工程源码 / 适应全图 / 画一个方块 / 画方块 / 当前选中了什么 / 高亮当前视口 / 缩放到当前选中 / 撤销一下 / 撤销一次 / 撤销两个 / 撤销三步 / 撤销上一步 / 全部撤销 / 都撤」以及短标签「放置单元 / 西侧再放一排 / 北侧再放一排 / 南侧再放一排 / 东侧再放一排」按精确别名 0 轮模型；打字「验收刚才」同样重放快照。精确「保存版图」0 轮模型，写入仍 ASK，默认不存盘。精确「当前画布里是什么」先截图许可再 1 轮描述，带尾巴的画布问句仍进模型。点名「把 单元 按现有 N µm 列距放到左侧/西/北/南/东/右侧空地」0 轮放置，现场列距对不上就中止。传统版图师心得编进 `plugin/python/craft.py`（检索注入 + 0 轮问答 + 提交护栏），链接见 README「参考资料」。复刻选中必须先有子实例选中（阵列或 1×1）。draw 不查实例表；无 coupon 的画方块自检不跑 origin/pitch/aux。四向再放一排走 `west_gap` / `north_gap` / `south_gap` / `east_gap`。当前选中 / 高亮视口 / 缩放到选中走只读 inspect 胶囊，撤销走 klink `edit.undo`，都不进空状态芯片。自检报告不列出跳过项。「验收刚才」重放上一轮写入快照。不开放 `insert_many`。

## 做得到

- 在 KLayout 窗口内中文对话（ACP 客户端侧栏）。
- **独立安装**：salt 包 + `install.ps1`，不改 KLayout C++。前提（KLayout 0.28+、klink 0.7.0、Python 3.12、整仓、那台机器自己的密钥）见 `docs/user-guide.md` §1。
- 换 Agent 子进程：点侧栏模型药丸。说明见 `docs/switch-agent.md`。配方模式只切换 v2/v1 循环，不是换 Agent。
- 读当前版图摘要：单元名、图层号、文件名、dbu、视口 µm、实例查询、图形范围摘要。**不把多边形点列送进模型上下文。**
- 视口截图作辅助视觉（需允许；安全访问拒绝）。
- 缩放、高亮覆盖层（高亮约 12 秒，不写 GDS）。
- 经允许后：`insert_box` / `insert_polygon` / `insert_instance` / `transform_*` / `undo`。
- 拷已有单元做阵列（例如 `ESD_CT_Pad_33` 的 `array`）。
- 读当前 GDS 工程根内的说明/README/脚本（只读沙箱）。
- 允许后 Bing 搜索（只回标题和链接）。
- 按 GDS 隔离的本机记忆；「我是谁」能记住本机事实。
- 传统心得问答（Edit in place、阵列是单元不是层、文字不上掩模、AREF 不能改一颗、OASIS/GDS、层次 Levels 看起来阵列没了、工具栏是鼠标模式、网格/捕捉、另存为只说明 File → Save As、布尔/XOR/换层/Partial/DRC/Path、胀缩/清层/倒角/查找/填充/全选/属性/清尺子、文字显示/单元框/下钻/书签/鸟瞰/截图存文件/重新加载/快捷键/追网、上一视图/当顶层/藏单元/加底图/标记/工艺包/导入/宏、鼠标缩放/窗口转向/叠图/层花纹/合并选中/原地复制、空层/无效层/恢复会话/单元库/图形浏览器/读入选项、日志/写出选项/层分组/层分页/新建一层/单元列表/2.5d/LVS 只说明菜单）：0 轮模型，直接说明，不编客户规则。

## 做不到 / 明确禁止

| 项 | 说明 |
|---|---|
| 发明客户 PDK / 设计规则 | 没有书面规则就不编间距、层用途、DRC |
| `exec.python` / 任意终端 | Agent 工具表里没有；klink 的 exec 只给本机热加载用，不给模型 |
| 改 KLayout C++ / 当鼠标工具 | 侧栏是 `QDockWidget`，不是 `pya.Plugin` |
| 重写 klink | 只 RPC 已装 0.7.0 |
| 默认存盘 | 除非用户说「保存版图」 |
| 新建 cell / 插文本 / 圆 PCell / 拆阵列 | 永不暴露 `cell.create`、`shape.insert_text`、`insert_many`、`insert_pcell`、flatten；不能点 Resolve Arrays；画圆/印字/把层拿去阵列会说明传统做法后拒绝 |
| 把 `00_new.gds` 当客户签收 | 仓库样例不是验收标准 |
| 点工具栏或画布 Qt 控件 | 不能替你点 Select/Move |
| 把画面或坐标打进 JSONL | 截图 data_url 和 `points_dbu` 会剥离 |
| 安全访问下出网或送画面 | 拒绝 |
| 无规格的整片 tape-out | 拒绝编一层完整工艺；可做有规格的小 coupon |
| 多 Agent 编排 / ACP v2 | 初版不做 |
| 密钥进仓库 | `config.json` 与 grain 分离 |

## 权限矩阵（摘要）

写入类（画矩形/多边形、放置单元、平移、存盘）在三种模式下都是 **ASK**。

| 工具带 | 完全本地访问 | 审批访问 | 安全访问 |
|---|---|---|---|
| 查图 / 读工程 | AUTO | ASK | ASK |
| 缩放 / 高亮 / 选中 / 撤销 | AUTO | ASK | ASK |
| 视口截图 | ASK | ASK | DENY |
| 上网 | ASK | ASK | DENY |
| 写入 GDS / 存盘 | ASK | ASK | ASK |

## 已知限制

- 视口截图只覆盖**当前窗口看到的范围**，不是全芯片。先看全图再描述。
- 千问 3B 仍可能在只有单元名时编建议；DeepSeek 走 function calling，不靠关键词拦截。
- 同层框线转角重叠不是客户规则；本机不把它写成 PDK。
- GitLab `http://10.120.105.214:3699/hk-llm/t4-research-projects/agent-for-klayout` 需登录后才能推。本机仓库可先整仓拷贝安装。
