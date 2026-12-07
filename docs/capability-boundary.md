# KLayout Vertical Agent 能力边界（v3 · grain 0.3.0）

## 做得到（垂直画图与工程闭环）

- **在 KLayout 窗口内实时流式对话**：端到端逐 Token SSE 流式输出思考过程与完整 Markdown（支持表格、代码块、列表），思考完成后自动折叠计时，支持秒级优雅中断。
- **需求理解与结构化澄清**：欠约束需求先摸清当前版图现状，再通过侧栏 `ask_user` 选项卡片给出推荐默认值，绝不盲猜客户 PDK。
- **多步施工计划与聚合时间线**：复杂画图任务通过 `update_plan` 实时更新施工进度，连续只读探测工具自动聚合折叠，点击任意工具均可展开检查参数与返回值。
- **全量 KLayout 版图建模与绘制**（基于本机 `klink 0.7.0`）：
  - 层次化建模：`cell_manage`（建/改名/删单元，贯彻 Cell-First）。
  - 精确批量绘版：`draw_shapes`（box / polygon / path / text 原子事务批写，自动按 `dbu` 吸附网格）。
  - 确定性参数化原语引擎：`draw_parametric`（焊盘阵、护环+过孔阵、居中过孔阵、对准标/角标、蛇形线、锥形 Taper、叉指 IDT、并行总线、正多边形，支持一键封装为独立子单元并实例化）。
  - 纯数学异形坐标计算：`geometry_compute`（零 I/O AST 白名单沙箱）。
  - 标准参数单元与掩模固化：`place_pcell`（`Basic` 库 `CIRCLE/DONUT/ARC/TEXT/ROUND_PATH` 等，支持一键 `convert_to_static` 固化上掩模）。
  - 实例复用与阵列：`place_instance`（单颗/阵列/旋转/镜像），保留防手画冒充已有焊盘护栏。
  - 图层布尔、变换与修改：`geometry_boolean`（AND/OR/XOR/NOT）、`edit_modify`（平移/旋转/换层/删除）、`port_anchor_mark`（端口与标尺）。
- **空间避让与闭环自检**：
  - `region_occupancy` 自动计算已有版图占用范围与四向碰撞安全候选空地。
  - `layout_verify` 校验制造网格对齐、防撞间隙、层密度与 `cell_xor`。
  - `drc_run` 调用 KLayout 原生 DRC 引擎运行工程 `.drc` 文件或用户明确给出的线宽/间距/包边规则。
  - `view_navigate` + `view_screenshot` 聚焦区域视觉巡检，发现缺陷可自主撤回修正。
- **可扩展垂直领域 Skill 与工程工艺配置**：内置 `ic_analog_teg`、`silicon_photonics`、`mems_nanodevice` 规范，并自动发现工程根目录的 `klayout_tech.json` / `.klayout-agent/skills/*.md` 按需加载。
- **画布预览审批与一键回滚**：审批模式下写图前自动在画布琥珀色高亮预览范围；每轮改图提供一键**「定位查看」**与**「撤回本轮 (N步)」**。

## 坚守的底线（明确禁止）

| 底线项 | 强制策略 |
|---|---|
| 任意代码执行与系统终端 | 永不开放 `exec.python`、cmd/PowerShell 或外部任意脚本执行；`geometry_compute` 严格限制在无 `import`、无 I/O、无双下划线属性的纯数学 AST 白名单内。 |
| 编造客户 PDK / 工艺规则 | 严禁虚构最小线宽/间距、层定义或密度规范；缺失关键工艺参数时必须向设计师确认或读取项目自带文档/`.drc`/`klayout_tech.json`。 |
| 未经授权自动存盘 | 默认所有写入仅在内存画布中且可一键撤销；除非用户明确说保存/导出，绝不调用 `save_layout`。 |
| 破坏性操作绕过确认 | 审批模式下，删除操作（`cell_manage(delete)`、`edit_modify(delete_*)`）与写盘操作（`save_layout`）均为高风险确认，**永不被「本轮同类均允许」跳过**。 |
| 隐私与敏感信息隔离 | API 密钥仅存本机环境/凭据/`config.json`，永不入仓；截图 `data_url` 与原始 `points_dbu` 点列永不写入磁盘 `session.jsonl`；安全模式下彻底拒绝出网与外发截图。 |
| 宿主与内核解耦 | 不改 KLayout C++，不在 GUI 线程跑推理，不重写 `klink`。 |
