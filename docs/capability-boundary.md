# KLayout Vertical Agent 能力边界（v5.1 · grain 0.5.1）

## 做得到（垂直画图、工艺感知、路由与验证闭环）

- **在 KLayout 窗口内实时流式对话**：端到端逐 Token SSE 流式输出思考过程与完整 Markdown（支持表格、代码块、列表），思考完成后自动折叠计时，支持秒级优雅中断。
- **需求理解与结构化澄清**：欠约束需求先摸清当前版图现状，再通过侧栏 `ask_user` 选项卡片给出推荐默认值，绝不盲猜客户 PDK。
- **真实工艺自动感知（`.lyp` / `.lyt` / `.drc`）**：
  - 打开版图时自动融合 KLayout 实时图层表与工程根/白名单工艺子目录（`tech`/`pdk`/`drc`/`rules`/`lyp` 等，严格排除 `Downloads`/`Desktop` 杂项）的 `.lyt`/`.lyp`/`.drc` 文件（`tech_inspect` 或抽屉按钮可随时手动复扫），自动命名工艺档并将物理层名（如 `M1`、`VIA1`）、颜色与显式字面量 DRC 规则同步至 `Tech` 域记忆，后续绘版、布线与 DRC 可直接使用物理层名。
  - 动态 Ruby 循环/宏规则诚实计入 `dynamic_unparsed_count`，绝不猜测数值。
- **玻璃盒三域自进化记忆 & 团队工艺共享包（Global / Tech-PDK / Project-GDS）**：
  - 跨工艺硬隔离（按 `dbu` + 图层指纹建档），支持显式口述、撤回纠偏、画布手改观察与 DRC 成功经验异步沉淀；提供 4 标签页记忆抽屉管理术语、工艺档案、专属 Markdown 技能与本地硬盘数据（支持不含密钥的 `.zip` 导出/导入与一键涉密清痕）。
  - 支持单一工艺 **团队工艺包导出/幂等导入（Team Tech Pack）** 与工程根 `.klayout-agent/` 只读基线自动加载，组长配好一次工艺规范与技能即可全组共享（绝不含密钥与个人对话）。
- **外部团队一键部署、环境体检与脱敏排障**：
  - Windows `install.ps1`（默认安全复制安装、支持 `-CreateShortcut` 生成 `-e` 桌面快捷方式）与 Linux/macOS `install.sh` 一键完成依赖安装与自检；侧栏内置 **「诊断」** 6 项红绿灯体检及 **「导出脱敏排障包 (.zip)」**（严格剥离密钥、对话原文与版图坐标）。
- **全量 KLayout 版图建模与确定性绘制**（基于本机 `klink 0.7.0`）：
  - 层次化建模：`cell_manage`（建/改名/删单元，贯彻 Cell-First）。
  - 精确批量绘版：`draw_shapes`（box / polygon / path / text 原子事务批写，自动按 `dbu` 吸附网格）。
  - 确定性参数化原语引擎：`draw_parametric`（焊盘阵、护环+过孔阵、居中过孔阵、对准标/角标、蛇形线、锥形 Taper、叉指 IDT、并行总线、正多边形，支持一键封装为独立子单元并实例化）。
  - 纯数学异形坐标计算：`geometry_compute`（零 I/O AST 白名单沙箱）。
  - 标准参数单元与掩模固化：`place_pcell`（`Basic` 库 `CIRCLE/DONUT/ARC/TEXT/ROUND_PATH` 等，支持一键 `convert_to_static` 固化上掩模）。
  - 实例复用与阵列：`place_instance`（单颗/阵列/旋转/镜像），保留防手画冒充已有焊盘护栏。
  - 图层布尔、选区就地改图、外部 IP 合并与原生虚拟金属填充：`geometry_boolean`（AND/OR/XOR/NOT）、`edit_modify`（平移/旋转/换层/删除/`cell_flatten`，支持 `use_selection=true` 直接修改画布当前框选对象）、`fill_region`（调用 KLayout 原生 Fill Utility 执行 Dummy Fill 与区域平铺，支持 `auto_tile` 自动建填充单元与 `exclude_layers` 自动避让）、`layout_import`（`inspect` 无污染检视外部 `.gds`/`.oas` 文件、`merge` 单步可撤合并导入并支持冲突策略与图层重映射）；全套参数化原语、建造、验证与观测工具均支持直接使用工艺物理层名（如 `M1`、`VIA1`、`M2`、`PASSIV`），`view_navigate` 支持按工艺层序自动推导示意 2.5D 层叠预览与多 GDS 标签页查询/切换。
- **意图驱动避障 / 多层 / 等长自动布线**：
  - `port_anchor_manage` 一体化管理端口、锚点与标尺：批量原子标注端口（`port.mark_many`）、从 KLayout 当前选区自动提取内侧边端口（`mark_ports_from_selection`）、添加必经走廊/转向区约束（`anchor.mark`）、自动量取可见层最近边间隙（`annotation.measure`）及标尺增删查。
  - `route_auto` 统一编排 `klink.routing` 引擎群，支持 `obstacle_avoid`（曼哈顿/45°/任意角 + `damped` 软避让）、`fanout_bundle`（并行扇出 + 可选等长绕线，无 `gdsfactory` 时自动降级为**严格无交叉河道路由 + 独占半间距多折等长曼哈顿束线**）、`steiner` 多端树、`global_channel` 通道均衡以及 `multilayer_via` 跨层绕障，并强制执行碰撞与重叠后验审计。
- **流片前全面体检、ECO 差异对比、DRC 自动修复、原生 LVS、开短路追踪与双模型视觉巡检**：
  - `tapeout_audit` 一键执行 6 项只读流片前体检（保留标记层泄露、动态 PCell 代理固化、空/多顶层单元卫生、整数 DBU 制造网格对齐、逐层真实金属密度计分板及可选 Golden XOR），`layout_diff` 支持同版图双单元精确 `cell_xor` 洋红高亮与外部参考 `.gds/.oas` 无污染结构比对；侧栏输入 `/` 即可唤起快捷工程命令面板（`/audit`、`/drc`、`/lvs`、`/net`、`/fill`、`/diff`、`/25d`、`/doctor`、`/export` 等），并支持独立命令行 Doctor（`diagnostics.py`）与 `.klayout-agent/` 团队工程规范一键初始化。
  - `selection_get` 实时解析画布选中图形的物理层名、类型与联合外框，支撑“框选 + 自然语言就地改图”；`net_trace` 沿导体层与过孔栈做精确 2D 几何连通 BFS（精准排除 L 型折线误短），验证起止点导通、定位开路断口间隙与短路风险并高亮整网；`lvs_run` 调用 KLayout 原生 `lvs.run` 提取器件网表并与外部 SPICE 文件或结构化参考网表进行严格拓扑对比（默认打开 KLayout LVS 浏览器支持交叉探针，侧栏支持直接导入 `.lyp/.lyt/.drc/.sp/.spice/.cir/.cdl` 附件）。
  - `region_occupancy` 自动计算已有版图占用范围与四向碰撞安全候选空地；`layout_verify` 校验制造网格对齐、防撞间隙、层密度与 `cell_xor`。
  - `drc_run` 强制落盘 `.lyrdb`（支持 `clip_bbox_um` 局部区域加速检查）并解析对称/非对称 `edge-pair` 间距、法向量与空间违例簇，在时间线推送交互式 **DRC 违例簇卡片**（一键定位画布 / 触发修复）。
  - `drc_repair_plan` + `drc_apply_fix` 针对间距/线宽/包边/最小面积生成 2–4 个有界网格对齐候选动作（线宽/包边采用**原位单矩形净替换**不留重叠补丁，尊重 `frozen_cells` / `frozen_layers` 并内置 **Cell-First 子单元层次保护**），改后默认走局部 `clip` 窗口同口径复跑 DRC，未净收敛自动 `edit.undo` 回滚并防循环重试。
  - `visual_inspect` 临时隔离关键 2–4 层（保活 `.lyp` `-1/-1` 分组头、`try...finally` 100% 恢复原图层开关），本地叠加 `A1–D4` 网格、右下角微米视口坐标条与自适应层色图例，并支持动态配置独立 `Vision Critic` 路由审查断口/错位/遮挡/对称性（精确尺寸始终由 KLayout C++ 引擎裁决）。
- **可扩展垂直领域 Skill**：内置 `ic_analog_teg`、`silicon_photonics`、`mems_nanodevice`、`display_panel` 四大领域规范，并自动发现工程/工艺/全局自定义技能。
- **画布预览审批与一键回滚**：审批模式下写图前自动在画布琥珀色高亮预览范围；每轮改图提供一键**「定位查看」**与**「撤回本轮 (N步)」**。

## 坚守的底线（明确禁止）

| 底线项 | 强制策略 |
|---|---|
| 任意代码执行与系统终端 | 永不开放 `exec.python`、cmd/PowerShell 或外部任意脚本执行；`geometry_compute` 严格限制在无 `import`、无 I/O、无双下划线属性的纯数学 AST 白名单内。 |
| 编造客户 PDK / 工艺规则 | 严禁虚构最小线宽/间距、层定义、过孔层或密度规范；`.drc` 动态规则不静态猜测，`multilayer_via` 缺层直接拒绝并向设计师确认。 |
| 未经授权自动存盘 | 默认所有写入仅在内存画布中且可一键撤销；除非用户明确说保存/导出，绝不调用 `save_layout`。 |
| 破坏性操作绕过确认 | 审批模式下，删除操作（`cell_manage(delete)`、`edit_modify(delete_*)`）与写盘操作（`save_layout`）均为高风险确认，**永不被「本轮同类均允许」跳过**。 |
| 隐私与安全模式零外泄 | API 密钥仅存本机环境/凭据/`config.json`，永不入仓且导出记忆包自动剔除；截图 `data_url` 与原始 `points_dbu` 点列永不落盘 `session.jsonl`；安全模式下彻底拒绝外发截图与云端反思，仅允许本机回环 Ollama 视觉批评家离线巡检（且不向云端主模型回传图片）。 |
| 宿主与内核解耦 | 不改 KLayout C++，不在 GUI 线程跑推理，不重写 `klink`。 |
