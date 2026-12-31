# Agent Channel for KLayout (v5.10 · grain 0.5.10)

[![CI](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml/badge.svg)](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![KLayout 0.28+](https://img.shields.io/badge/KLayout-0.28%2B-F59E0B.svg)](https://www.klayout.de/)
[![Grain 0.5.10](https://img.shields.io/badge/Salt%20Grain-0.5.10-16A34A.svg)](plugin/grain.xml)

嵌入 **KLayout** 侧栏的**垂直领域个性化自进化版图设计 Agent**。设计师留在画布上，用自然中文描述版图需求；Agent 遵循资深 IC / 光子 / MEMS / 显示面板版图设计师工作流，自主完成**真实工艺自动感知（`.lyp/.lyt/.drc`）→ 规划/澄清 → 层次化参数绘版与避障/等长自动布线 → `.lyrdb` 坐标级 DRC 自动修复与隔离层视觉巡检 → 一键定位与撤回**，并在日常使用中通过**玻璃盒三域记忆与后台反思机制**持续吸收设计师的习惯术语、工艺避坑经验与专属设计模板。

---

## v5.1 外部团队落地增强（一键安装 · 环境体检 · 团队工艺包 · 跨层开短路追踪）

1. **零门槛一键安装、跨平台与企业接口全兼容（`install.ps1` + `install.sh` + `openai_compat.py`）**
   - `install.ps1` 升级为完整一键安装器：自动校验 Python 3.10+、自动安装 `klayout-klink` 与 `pillow`、自动注册 `klink plugin install`、默认采用**安全复制安装**（避免外部同事清理 `Downloads` 目录导致软链失效；开发者可加 `-DevLink`）、支持 `-CreateShortcut` 一键生成带 `-e` 编辑参数的桌面快捷方式，并自动执行安装后自检；同时新增 Linux / macOS 工作站脚本 `install.sh` 与跨平台 `system_python()`（自动跳过 WindowsApps 假桩、Linux/macOS 优先 `python3`）。
   - **企业级接口与本地 Ollama 健壮性 & 完整接口管理**：彻底移除硬编码本地代理、支持内网无密钥 vLLM/LM Studio、尊重公有云 `deepseek-chat`/`deepseek-reasoner`、内置 HTTP `400` 严格兼容降级与 `429/5xx` 可中断重试；Ollama 释放原生 GPU 加速并支持 `404` 自动回退本机已装模型、宽容解析开源模型不规范 JSON；侧栏支持**跨重启记住上次所选模型**、弹窗内 **「测试连通」**、自定义接口 **「编辑 / 删除」**、多 GDS 切签对话自动隔离、覆写 GDS 自动安全备份（`.klayout_agent_backups/`）以及一键 **「导出本次对话报告 (.md)」**。
2. **侧栏「诊断（Doctor）」+ 离线命令行体检器 + 脱敏故障排障包 + `/` 快捷命令面板**
   - 顶部栏新增 **「诊断」** 入口（空对话页亦提供一键体检与配置接口入口），红绿灯即时检测 **KLayout `-e` 编辑模式 / `klink` 端口 / Python 与 Pillow / 主模型接口连通性与延迟 / 视觉巡检隐私策略 / 当前工艺文件**，附一键复制修复命令；安全模式下严格跳过外网探测。
   - 同时提供**脱离 KLayout 的独立命令行体检器**（`python plugin/python/agent_core/diagnostics.py --export-bundle support.zip`），即便同事打不开 KLayout 也可在终端体检并导出严格脱敏的排障包（自动剔除 `config.json`、API Key/Token、对话/记忆原文、本机用户名路径与版图顶点坐标）。
   - 输入框新增 **`↑`/`↓` 历史指令回溯**与输入 **`/` 实时弹出的工程快捷命令面板**（`/inspect`、`/audit`、`/drc`、`/lvs`、`/net`、`/fill`、`/diff`、`/25d`、`/doctor`、`/export`、`/new`），新同事零记忆门槛直达全套能力。
3. **团队级「工艺与规范共享包（Team Tech Pack）」+ 一键初始化工程 `.klayout-agent/` 基线**
   - 记忆抽屉 Tab 2 新增 **「导出团队工艺包 (.zip)」**、**「导入团队工艺包 (.zip)」** 与 **「初始化工程规范目录」**（亦支持终端 `--init-team-dir <工程根目录>`）：一键在 Git 仓库生成 `.klayout-agent/`（含 `team_rules.md`、`team_pack.json` 与示例技能，绝不含密钥与个人记录），全组同事打开版图即自动只读加载（严格跳过 `Downloads` / `Desktop` 杂项）。
4. **流片前 6 项体检（`tapeout_audit`）、ECO 差异对比（`layout_diff`）、外部库合并、Dummy Fill、原生 LVS、批量 DRC 与开短路追踪**
   - **流片前全面体检 & ECO 差异对比**：新增只读 **`tapeout_audit`**（一次完成 klink 保留标记层泄露、动态 PCell 代理、空/多顶层单元卫生、整数 DBU 制造网格、逐层真实密度计分板与可选 Golden XOR 检查）与只读 **`layout_diff`**（同版图双单元精确 `cell_xor` + 洋红高亮差异区，或无污染对比外部 Golden `.gds/.oas` 的层/单元/图形数量结构差异）。
   - **全工具物理层名 + 选区就地编辑 + `cell_flatten` + 多标签页切换**：包括 9 类 `draw_parametric` 参数化原语、`draw_shapes` / `place_pcell` / `geometry_boolean` / `edit_modify` / `fill_region` / `layout_import` / `layout_verify` / `tapeout_audit` / `layout_diff` / `save_layout(allowlist_layers)` / `lvs_run` 在内的全套工具全面支持直接使用工艺物理层名（如 `M1`、`VIA1`、`M2`、`PASSIV`）；`edit_modify` 支持 `use_selection=true` 就地改图与 `cell_flatten`；`view_navigate` 新增 `list_tabs` / `activate_tab`；侧栏支持 `.lyp/.lyt/.drc/.sp/.spice/.cir/.cdl` 直传。
   - **外部 IP/焊盘库安全合并（`layout_import`）、原生虚拟金属填充（`fill_region`）与 2.5D 自动层叠**：`layout_import` 支持无污染检视外部 `.gds`/`.oas` 与单步可撤合并导入（含冲突策略与图层重映射）；`fill_region` 封装 KLayout 原生 Fill Utility（含 `auto_tile`、`exclude_layers` 自动避让与行列向量防呆纠偏）；`view_navigate(action="show_25d")` 自动推导示意 2.5D 层叠（绝不虚构膜厚）。
   - **原生 LVS 网表对比（`lvs_run`）、批量安全 DRC 修复、开短路追踪 & 一键复制回复**：只读 **`lvs_run`** 接入 KLayout 原生 `lvs.run`（支持 SPICE/结构化网表与 LVS 浏览器交叉探针）；`drc_run` 自动选用单项目 `.drc` 文件，`drc_apply_fix(cluster_id="ALL")` 支持确定性批量修复（实机 `3 → 0`）；只读 **`net_trace`** 做精确 2D 跨层连通 BFS；每条 Agent 回复底部提供一键 **「复制」** 按钮。

## v5 核心升级亮点（真实工艺感知 · 意图路由 · DRC 自动修错 · 视觉批评闭环）

1. **真实工艺文件自动感知（`.lyp` / `.lyt` / `.drc`）+ `drc_run` 假阳性根治与局部 `clip()` 加速**
   - **修复 `drc_run` 暗坑 + 局部区域裁剪**：强制为每次 KLayout DRC 运行注入受控临时 `output_rdb` 路径与双参数 `report("...", $output_rdb)`，明确拦截 Ruby 执行异常（绝不静默返回 `0 违例`）；并支持 `clip_bbox_um` / `clip_pad_um` 注入原生 `clip(...)` 做高速局部窗口检查。
   - **零依赖 `.lyrdb` XML 解析、空间聚簇与时间线交互卡（`rdb_parser.py`）**：同时支持对称（`|`）与非对称（`/`，如 `enclosing` / `separation`）`edge-pair`、`polygon`、`box`、`edge`，计算精确欧氏间距、缺失余量 `deficit_um` 与单位法向量 `normal_vec`，借鉴 `EvoDRC` 将邻近违例聚类为有界 `RepairCluster` 并在对话时间线渲染 **DRC 违例交互卡**（支持单簇一键「定位」画布与「一键尝试自动修复」）。
   - **自动工艺解析（`tech_ingest.py` + `tech_inspect`）**：零依赖递归解析 KLayout `.lyp`（支持嵌套 `<group-members>`、`@1` 清洗与 `-1/-1` 分组头过滤）、`.lyt`（自动命名工艺档）、白名单工程工艺子目录（`tech/pdk/drc/rules/lyp` 等，严格排除 `Downloads`/`Desktop` 杂项）以及 `.drc` 显式字面量规则（动态 Ruby 循环诚实标注 `dynamic_unparsed_count`，绝不编造 PDK）；输出兼容 `klink.process_stack.StackSpec` 的 `TechStackProfile` 并持久化到 v4.0 `Tech` 域记忆，后续工具直接支持物理层名（如 `M1`、`VIA1`）。
2. **零重复造轮子的意图驱动自动布线（`port_anchor_manage` & `route_auto`）**
   - **`port_anchor_manage` 一体化端口/锚点/标尺管理**：整合批量原子端口打标（`port.mark_many`）、**从 KLayout 当前选区自动按朝向提取内侧端口（`mark_ports_from_selection`）**、走廊锚点（`anchor.mark`）、自动量距（`annotation.measure`）与标尺增删查（收口隐藏冗余旧工具 `port_anchor_mark`）。
   - 深度编排本机已安装的 `klink.routing` 成熟路由引擎群：`obstacle_avoid`（`tapered_hybrid` / `damped` 软避让）、`fanout_bundle`（优先 `gdsfactory` 束线 + `path_length_match`；无 `gdsfactory` 时自动降级至**严格无交叉河道拓扑 + 独占半间距多折等长曼哈顿束线**，实测 4 线扇出 `max_skew = 0.002 µm`）、`steiner`（多端树）、`global_channel`（走廊均衡）以及 `multilayer_via`（强制要求显式或工艺栈声明 `route/bridge/via` 三层，拒绝猜层）。
   - 每次布线自动执行障碍碰撞、同层重叠与未连通后验审计，绝不静默输出穿墙线。
3. **DRC-Aid / EvoDRC 风格「有界合法修复菜单 + 原位净替换 + 失败自动回溯」（`drc_repair_plan` & `drc_apply_fix`）**
   - 彻底告别让 LLM 盲猜坐标修 DRC：针对间距（`min_space`/`separation`）、线宽（`min_width`）、包边（`enclosure`）、最小面积（`min_area`）确定性生成 2–4 个网格吸附（`+1 dbu` 安全余量）的离散合法修复候选；`min_width` / `enclosure` 采用**原位单矩形净替换**（不堆叠双图形补丁），`min_space` 精确锁定最近邻图形，严格尊重冻结单元/图层并内置 **Cell-First 子单元层次保护**（拒绝在顶层硬补子单元内部违例）。
   - 执行修复后默认通过 `local_clip="auto"` 做同口径局部窗口复跑 DRC：若违例未严格净减少则自动调用 `edit.undo` 回滚（完整恢复上轮 DRC 报告）并加入防重入黑名单；验证收敛的修复经验自动汇入 v4.0 后台 Reflector 沉淀至 `Tech` 域记忆。
4. **混合神经符号双模型视觉批评家（`visual_inspect`）+ `display_panel` 技能包**
   - 截图前临时独显关键 2–4 个图层（主动保活 `.lyp` `-1/-1` 分组头防黑屏，`try...finally` 保证异常时也 100% 恢复原可见性），由本地 Pillow 叠加 **Set-of-Mark `A1–D4` 网格、右下角微米视口坐标条（避让 KLayout 原生比例尺）、违例/编辑高亮框与自适应层色图例**（零 GDS 改动）。
   - 支持在「记忆 → 硬盘与隐私治理」动态选择 `Vision Critic` 多模态路由（自动过滤纯文本模型，清晰区分 `本地离线 · 安全模式可用` 与 `需出网 · 安全模式禁用`）；**安全模式严格禁止外发截图，仅允许本机回环 Ollama/VLM 离线审查且不向云端主模型回传图片**。
   - 新增显示面板垂直技能 `display_panel`（覆盖 GOA / Fanout / FPC Bonding / 像素阵列工作流）。

## v4 既有升级亮点（玻璃盒 · 三域自进化个性化）

1. **三域强隔离玻璃盒记忆引擎（Global / Tech-PDK / Project-GDS）**
   - **全局域（Global）**：跨工程保留设计师的习惯叫法、命名风格、个人偏好与通用技能。
   - **工艺域（Tech/PDK）**：自动按 `dbu` + 图层集合指纹（Jaccard >= 0.75）或工程 `klayout_tech.json` 建档并支持用户自定义重命名，在 SQL 索引层和检索层实施**硬隔离**，在硅光、面板、CMOS 工艺之间切换时绝不串台。
   - **单图域（Project/GDS）**：仅对当前版图生效；内置结构指纹检测，GDS 改名或移动目录后自动提示一键继承记忆。
   - **零重型依赖毫秒级检索**：纯标准库 SQLite FTS5（中英双字 + 图层号 `74/0` 混合分词）+ BM25 + RRF + 效用加权 + 时间衰减；`memory_index.sqlite` 严格为派生缓存，删掉即可从明文 JSON/MD 无损重建。
   - **零 KV-Cache 破坏**：动态召回的 `<personalized_memory>` 紧跟 `<workspace_context>` 尾置注入，L0 静态 `SYSTEM_PROMPT` 保持 100% 字节稳定。
2. **后台异步反思（Sleep-Time Reflector）+ 画布手改观察 + 技能自动沉淀**
   - 显式口述指令（如「记住：我说的铝垫开窗就是 74/0 + 73/0 内缩 5µm」）立即确认；隐式信号（`ask_user` 参数选定、撤回重画纠偏、DRC 修复闭环、**两次对话间设计师在 KLayout 画布上的手动换层/平移微调**）在后台低优先级提取为 `candidate` 提案，不拖慢对话首字延迟。
   - 内置**一次性临时语防污染护栏**（过滤「这次先 / 临时 / 仅此一次」）、**双时态非破坏覆盖**（新规自动标记旧规 `superseded`）与**安全模式严格离线零出网**。
   - 当同一套复合绘版流程成功复用 `>= 2` 次，自动提议沉淀为声明式 Markdown 专属技能，立即可被 `load_domain_skill` 调用。
3. **玻璃盒前端交互与本地硬盘数据治理**
   - **记忆溯源条**：每轮参考个人/工艺经验时展示可折叠 `📎 参考了 N 条你的个人/工艺经验`，展开可单条一键「停用」。
   - **非阻塞学习提案条**：顶部轻提示 `[✓ 记住] [仅本图] [全局生效] [× 忽略]`，随时可无视，绝不打断画图。
   - **4 标签页「记忆与本地数据治理」抽屉**：一键管理话语与偏好、工艺与避坑、专属技能、以及本机硬盘空间统计、清理临时截图缓存（`paste/`）、**不含密钥的 `.zip` 备份/换机迁移**与**一键涉密清痕**。

## v3 既有核心底座

1. **自主垂直 Agent 内核（取代旧版 v2 刚性状态机与正则拦截）**
   - 静态 L0 System Prompt 编码**资深 KLayout 版图设计师 8 条铁律**（最大化 DeepSeek / OpenAI 前缀 KV-Cache 命中率），动态上下文尾置注入，内置 L1 工具结果折叠与 L2 长会话压缩。
   - **单一高自治主循环** + `update_plan` 实时施工计划 + `ask_user` 结构化参数澄清卡（欠约束时结合当前版图给出推荐选项，绝不编造客户 PDK）。
2. **充分释放 `klink 0.7.0` 全量版图能力 + 确定性参数化引擎**
   - 开放 Cell-First 层次建模（`cell_manage`）、批量混合绘制（`draw_shapes`：box/polygon/path/text 原子事务）、实例与阵列（`place_instance`）、标准 PCell 与一键静态固化（`place_pcell`：`BASIC.CIRCLE/DONUT/ARC/TEXT/ROUND_PATH`）、图层布尔（`geometry_boolean`）、平移/换层/删除（`edit_modify`）、空闲区碰撞分析（`region_occupancy`）、标尺与端口（`port_anchor_mark`）、几何防撞/密度/XOR 验证（`layout_verify`）、原生 KLayout DRC（`drc_run`）与视觉巡检（`view_screenshot`）。
   - 内置**确定性参数化版图原语引擎**（`draw_parametric`：焊盘阵列、带过孔/开口护环、居中过孔阵、对准标/角标、蛇形线、锥形 Taper、叉指 IDT、并行总线、正多边形），所有坐标按当前 `dbu` 自动吸附制造网格。
   - 内置**零 I/O AST 白名单纯数学坐标计算器**（`geometry_compute`），在绝不开放 `exec.python` 的前提下精确计算异形几何。
3. **端到端真流式输出与全新侧栏对话交互**
   - 真正逐 Token SSE 流式解析 `reasoning_content` + `content` + 增量 `tool_calls`，严格遵守 DeepSeek Interleaved Thinking 规范（轮内保留思考链，跨轮自动清理）。
   - 多线程 ACP 服务支持**优雅中断**（点停止按钮即时终止流与循环，不再粗暴杀子进程）。
   - 侧栏全面模块化重构：支持 **Markdown 表格与代码块**、思考完成自动折叠计时条、连续只读工具自动聚合抽屉、**写前画布琥珀色高亮预览审批卡**（支持「允许本次 / 本轮同类均允许 / 拒绝」）、实时画布选中对象徽章、以及每轮改图附带的**「定位查看」+「撤回本轮 (N步)」**交付卡。
4. **统一工具注册表同步导出 MCP**
   - `klink_mcp.py` 直接从 `agent_core.tools.registry` 动态生成 MCP 工具表，供外部 Agent（`agy` / Claude Code 等）无缝复用。

---

## 本机前提与安装

- **KLayout 0.28+** 编辑模式（本机验证 `0.30.13`：`klayout_app.exe -e`）
- **klink 0.7.0** salt 插件（自动按 KLayout 窗口绑定各自端口 `8765+`）
- **系统 Python 3.12** + `klink` 客户端包
- API 密钥（至少一项）：`DEEPSEEK_API_KEY`、本机 `%USERPROFILE%\KLayout\agent_channel\config.json`、Windows 凭据，或通过侧栏模型菜单 **「+ 添加 OpenAI 兼容接口」** 配置；亦支持本机 Ollama（`qwen2.5vl:3b`）或 `agy acp`。

在仓库根目录执行一键安装（自动校验 Python、安装 `klayout-klink` 与 `pillow`、注册 `klink` 插件并安全复制安装，可加 `-CreateShortcut` 生成带 `-e` 编辑参数的桌面快捷方式）：

```powershell
# Windows（默认安全复制安装，后续可放心清理原下载目录；开发者可用 -DevLink）
powershell -ExecutionPolicy Bypass -File .\install.ps1 -CreateShortcut
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

```bash
# Linux / macOS 工作站
chmod +x ./install.sh && ./install.sh
klayout -e
```

> **快速阅读与图文文档**：
> - **[v0.5.10 九轮独立红队审核 5 项问题全量闭环封版报告](docs/red-team-remediation-v0.5.10.md)** · 深层次/子查询超时/未核实重叠实例严格 Fail-Closed 防顶层误补、解耦活动视图与显式子单元 `cell="SUB"`、锐角回折与半椭圆圆头路径对齐 KLayout C++ 逐点零误差、子节点非布尔标志拦截，173 项单测 + KLayout 0.30.13 实机全过
> - **[v0.5.9 八轮红队 4 组剩余问题全量根治报告](docs/red-team-remediation-v0.5.9.md)** · 严格按单元隔离 DRC 缓存根治 `TOP ↔ ALT` 跨单元坐标混用、精确 `pya.Path` 平头/延伸与 `ICplxTrans` 多实例归属判别、全场景重做回执异常三态对账、未定位违例簇下界与 Markdown 导出/异常摘要补齐，170 项单测 + KLayout 0.30.13 实机全过
> - **[v0.5.8 七轮红队 4 组不变量级总清扫封版报告（RC）](docs/red-team-remediation-v0.5.8.md)** · 局部/失败 DRC 缓存状态机不变量、精确 2D 多边形/孔洞/路径/边对层次归属、撤回/重做回执丢失实时画布对账、超过 24 簇真实总数透传与全维度异常摘要校验，166 项单测 + KLayout 0.30.13 实机全过
> - **[v0.5.7 六轮红队 5 组高压边界问题闭环报告](docs/red-team-remediation-v0.5.7.md)** · 写前超时缺前态严格拦截、部分撤回与重做失败如实播报、同轮手工改图即时刷新 DRC 且不污染下轮、无关同层图形与 101 实例空间过滤/截断保护、节点级错误与 Qt 卡片下界/簇数如实展示，162 项单测 + KLayout 0.30.13 实机全过
> - **[v0.5.6 第六轮独立红队复验](docs/red-team-retest-v0.5.6.md)** · 复核第五轮 15 项未通过用例，记录 122 项新增检查，涵盖撤回恢复、层次版图、同轮改图与计数显示
> - **[v0.5.6 五轮红队 3 组高危问题闭环报告](docs/red-team-remediation-v0.5.6.md)** · 逐写步事务链拦截穿插手改与读回超时、撤后前态核验 + 自动重做恢复防御事务重排、递归层次指纹与 `instance.query(parent=...)` 对齐、父子违例下界标注与逐分支严格校验，157 项单测 + KLayout 0.30.13 实机全过
> - **[v0.5.5 第五轮独立红队复验](docs/red-team-retest-v0.5.5.md)** · 复跑前四轮验收，新增 82 项检查，记录多步撤回、层次版图 DRC 和子分类计数的复验结果
> - **[v0.5.5 四轮红队 3 组深层完整性缺陷闭环报告](docs/red-team-remediation-v0.5.5.md)** · 几何指纹根治同名事务误撤、手工改图/撤回双向刷新 DRC 缓存、拦截摘要错误与 KLink 0.7.0 子分类漏计，153 项单测 + KLayout 0.30.13 原生 `Manager`/`ReportDatabase` 实机全过
> - **[v0.5.4 第四轮独立红队复验](docs/red-team-retest-v0.5.4.md)** · 复核上轮 3 项整改，列出 45 项补测和原生联测，重点说明同名事务误撤、DRC 计划与报告计数
> - **[v0.5.4 三轮红队 3 项组合边界全闭环报告](docs/red-team-remediation-v0.5.4.md)** · 根治未保存双文档共用 DRC 缓存、未核实强撤卡片误标与异常小数/缺计数字段 DRC 摘要，150 项单测 + KLayout 0.30.13 双未保存标签页原生 `space_check` 实机全通过
> - **[v0.5.3 第三轮独立红队复验](docs/red-team-retest-v0.5.3.md)** · 复核上轮 6 组整改，记录 29 项补测、KLayout 原生验证及跨文档 DRC 等 3 项待跟进问题
> - **[v0.5.3 二轮红队 6 组边界缺陷全闭环报告](docs/red-team-remediation-v0.5.3.md)** · 针对 v0.5.2 独立复验指出的 6 组剩余边界场景逐项根治，147 项单测全通过 + KLayout 0.30.13 双未保存标签页与原生几何实机复验
> - **[v0.5.2 独立红队复验](docs/red-team-retest-v0.5.2.md)** · 对照 12 组整改，列出 73 项原验收、25 项补测、原生几何结果与待复核场景
> - **[v0.5.2 红队问题全量修复与原生复验报告](docs/red-team-remediation-v0.5.2.md)** · 针对 12 组红队缺陷的逐项闭环整改、141 项自动化回归与 KLayout 0.30.13 原生 `pya.Region`/`Manager`/Qt 实机复核
> - **[V1–V5.1 红队复核报告（历史基线）](docs/red-team-review-v0.5.1.md)** · 多轮撤回、DRC、工艺记忆、自动布线及 100 个提交的基线复核记录
> - **v5.0 图文更新说明（工艺感知 / 避障等长布线 / DRC 自动修错 / 视觉巡检实机截图）**：[docs/release-notes-v5.md](docs/release-notes-v5.md)
> - **v4.0 图文更新说明（玻璃盒三域自进化记忆实机截图详解）**：[docs/release-notes-v4.md](docs/release-notes-v4.md)
> - **新手零基础图文安装指南（红框箭头标注）**：[docs/install-guide.md](docs/install-guide.md)
> - 可直接转发同事的 Word 安装指南：[docs/KLayout安装klink和Agent_v3使用指南.docx](docs/KLayout安装klink和Agent_v3使用指南.docx)
> - v3 白盒 + 黑盒测试报告：[docs/test-report-v3-20261207.md](docs/test-report-v3-20261207.md)

---

## 仓库目录结构（v5.8）

```text
install.ps1 / install.sh            # Windows / Linux / macOS 一键安装与自检脚本
plugin/
├── grain.xml                       # Salt 插件清单 (0.5.8)
├── pymacros/agent_channel.lym      # KLayout autorun 入口与热重载
└── python/
    ├── agent_core/                 # 垂直 Agent 运行时内核 (系统 Python 3.12)
    │   ├── acp_server.py           # 多线程 ACP stdio 服务 + 后台反思 + Vision Critic 路由 + memory/* & diagnostics/* RPC
    │   ├── diagnostics.py          # 6 项环境体检 Doctor + 严格脱敏故障排障包导出
    │   ├── harness.py              # 单一自主 ReAct 主环 + 工艺与团队基线感知 + 写前预览审批 + Checkpoint
    │   ├── context_engine.py       # 静态 L0 前缀缓存 + <workspace_context> + <personalized_memory>
    │   ├── events.py               # 强类型流式事件（含 DRC 违例簇/记忆溯源/学习提案/技能沉淀事件）
    │   ├── session_store.py        # 按 GDS 哈希隔离的会话日志
    │   ├── memory/                 # v4/v5 玻璃盒三域自进化记忆子系统 (含工艺快照 + 团队工艺包共享)
    │   │   ├── schema.py           # MemoryEntry / EpisodeRecord / SkillProposal 与脱敏契约
    │   │   ├── tech_fingerprint.py # 工艺指纹 (dbu + 图层 Jaccard) 与 GDS 结构指纹
    │   │   ├── index.py            # 零依赖 SQLite FTS5 + BM25 + RRF + SQL 硬域隔离索引
    │   │   ├── store.py            # 三域明文存储、四态生命周期、团队工艺包、无密钥导出/导入、一键清痕
    │   │   ├── diff_observer.py    # 轮间画布手改轻量 Diff 观察器（零顶点泄露）
    │   │   └── reflector.py        # 异步 Sleep-Time Reflector 与工作流技能自动蒸馏器
    │   ├── providers/              # 真 SSE 流式 Provider (DeepSeek/OpenAI-Compat, Ollama)
    │   ├── knowledge/              # 8 条铁律 + 4 套内置技能 (含 display_panel) + .lyp/.lyt/.drc 自动解析 (tech_ingest)
    │   └── tools/                  # 41 个注册工具 (向 LLM 暴露 40 个: observe/build/fill_region/layout_import/parametric/compute/route/connectivity/verify/lvs_run/audit/rdb_parser/drc_repair/vision_critic/meta)
    ├── agent_channel/              # KLayout GUI 侧栏客户端 (KLayout Python 3.11)
    │   ├── acp_client.py           # 支持优雅取消、ask_user、checkpoint、memory/* & diagnostics/* RPC
    │   ├── backends.py             # 模型后端管理 + 动态 Vision Critic 视觉模型列表
    │   ├── dock.py                 # 精简主面板装配 (含 / 快捷命令面板、环境体检、DRC 违例簇卡片与一键复制)
    │   └── ui/                     # 模块化 UI (theme / markdown / timeline / composer / memory_drawer / doctor_dialog)
    ├── klink_bridge.py             # klink TCP 客户端与多窗口端口绑定
    ├── klink_mcp.py                # 动态导出的统一 KLayout MCP 服务 (35 个垂直工具)
    ├── access_policy.py            # 完全本地 / 审批访问 / 安全访问三级策略
    └── project_files.py            # 当前工程只读文本沙箱
```

---

## 本地记忆存储与清理硬盘注意事项

Agent 产生的所有个人记忆、工艺避坑经验与历史记录默认存放在**系统用户目录**下（不污染你的 GDS 工程目录）：

```text
%USERPROFILE%\KLayout\agent_channel\   （可通过环境变量 AGENT_CHANNEL_HOME 自定义到 D 盘等路径）
├── config.json              # 接口与模型配置（含本机 API Key，切勿分享给他人）
├── global/                  # 全局习惯词典与偏好（建议重装前导出备份）
├── skills/                  # 全局专属 Markdown 技能（建议重装前导出备份）
├── tech/<tech_id>/          # 按工艺指纹隔离的避坑经验与工艺技能（建议重装前导出备份）
├── projects/<gds_hash>/     # 单图对话记录与轨迹（可随时清理或通过「一键涉密清痕」清空）
├── paste/                   # 剪贴板粘贴图片临时缓存（可随时通过面板一键清理释放空间）
└── memory_index.sqlite      # 本地检索派生缓存（删掉后会自动无损重建）
```

> **提示**：清理 C 盘或换机前，打开侧栏右上角 **「记忆」→「硬盘与隐私治理」**，点击 **「导出个人记忆包 (.zip，不含密钥)」** 即可一键备份个人习惯、工艺经验与专属技能，系统会自动剔除 `config.json` 与所有密钥。

---

## 运行测试

```powershell
python -m compileall -q plugin/python
python -m pytest tests -v
```

---

## 安全与工程边界

- 不改 KLayout C++，不在 KLayout GUI 线程运行模型推理。
- 绝不开放 `exec.python` 或系统终端；密钥绝不写入仓库或 `grain.xml`。
- 默认可撤销、**默认不存盘**；仅在用户明确要求保存/导出时才执行 `save_layout`。
- 绝不凭空编造客户 PDK 工艺规则；删除与存盘在审批模式下强制人工确认。
- 非独立工程目录（如 `Downloads` / `Desktop` / 杂项目录）自动启用严格过滤，仅读取版图伴生文件，拒绝读取无关个人文件或敏感凭据。

更多文档：[架构设计](docs/architecture.md) · [能力与安全边界](docs/capability-boundary.md) · [变更日志](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md) · [MIT 许可证](LICENSE)。

---

## 参考资料与架构致谢

v3–v5 架构综合吸收了业界顶尖开源 AI Agent 工程实践、2024–2026 EDA/DRC 前沿研究、KLayout 生态项目，以及传统人类资深版图设计师的核心工作流心法：

### 1. 开源 Agent 架构、流式协议与推理规范

| 参考项目 / 文档 | 链接 | 本项目实际借鉴与落地 |
|---|---|---|
| **Anthropic — Building Effective Agents** | https://www.anthropic.com/engineering/building-effective-agents | 砍掉脆弱的硬编码状态机（`v2` JobCard / 正则拦截），回归「强模型 + 单一高杠杆自主主环 + 清晰工具契约」架构。 |
| **Claude Agent SDK (Python / TypeScript)** | https://github.com/anthropics/claude-agent-sdk-python | 固定静态 L0 System Prompt 以稳定前缀 KV-Cache、动态工作区上下文尾置注入、L1 工具结果折叠与 L2 上下文压缩、`update_plan` 进度外化与渐进式领域 Skill 加载。 |
| **OpenCode** | https://github.com/anomalyco/opencode | 模型无关（Model-Agnostic）的统一 Provider 抽象、原生 SSE 逐 Token 流式输出与可中断会话模型。 |
| **OpenHands (Software Agent SDK)** | https://github.com/All-Hands-AI/OpenHands | 强类型 Event Stream 与 Action/Observation 契约、按风险等级标注工具元数据（`read`/`view`/`mutate`/`destructive`/`persist`/`external`）并统一收口权限与审计。 |
| **ACP — Agent Client Protocol** | https://github.com/agentclientprotocol/agent-client-protocol | 宿主 UI（KLayout Qt 侧栏）与 Agent 运行时子进程解耦的标准 JSON-RPC stdio 协议，支持 `session/update`、`session/request_permission`、`session/cancel` 优雅中断与交互式问答卡。 |
| **AG-UI — Agent-User Interaction Protocol** | https://github.com/ag-ui-protocol/ag-ui | 面向人类协作的流式对话 UI 交互范式：可折叠思考耗时条、只读工具聚合抽屉、内联画布高亮预览审批卡与本轮 Checkpoint 一键回滚。 |
| **DeepSeek API — Thinking Mode** | https://api-docs.deepseek.com/guides/thinking_mode | 原生流式解析 `reasoning_content` + `content` + 增量 `tool_calls`，严格遵循 Interleaved Thinking（轮内保留思考链、跨轮自动剥离历史思考链）。 |
| **Model Context Protocol (MCP)** | https://modelcontextprotocol.io/ | `klink_mcp.py` 从同一声明式工具注册表自动导出 MCP 工具，供外部 Agent 客户端复用。 |
| **Letta — Sleep-Time Compute** | https://arxiv.org/abs/2504.13171 | v4 后台异步 Post-Turn / Sleep-Time Reflector 架构：推理主循环只做毫秒级低延迟检索，经验提炼与整理延后至轮后异步执行，零 TTFT 延迟。 |
| **ACE — Agentic Context Engineering** | https://arxiv.org/abs/2510.04618 | v4 结构化增量记忆条目与效用计数（`helpful_count` / `harmful_count` 自动衰减），避免整段总结式重写导致的上下文坍塌。 |
| **PRELUDE / CIPHER** | https://arxiv.org/abs/2404.15269 | v4 隐式人工纠偏学习：从设计师撤回重画及画布手动换层/平移 Diff 推断个性化偏好。 |
| **Zep / Graphiti (Bi-Temporal Memory)** | https://arxiv.org/abs/2501.13956 | v4 双时态非破坏覆盖（`valid_from` / `valid_until` / `superseded_by`），工艺规则变更时不静默冲突或丢失历史。 |
| **SQLite FTS5 & BM25** | https://www.sqlite.org/fts5.html | v4 零额外依赖的纯本机混合检索引擎，支持中英混合分词、精确图层号检索与 RRF 融合排序。 |

### 2. KLayout / EDA 垂直 AI Agent 与参数化生态

| 参考项目 | 链接 | 本项目实际借鉴与落地 |
|---|---|---|
| **klayout-klink** | https://github.com/klinkdev2026/klayout-klink | 本项目直接对接的 KLayout 实时 RPC 与路由内核（v5 进一步接入 `klink.process_stack.StackSpec`、`klink.routing` 避障/Steiner/通道/多层/gdsfactory 路由群、`port.mark_many`、`anchor.mark`、`annotation.measure` 与 `layer.set_visible`）。 |
| **klayout-tools (`klt`)** | https://github.com/2AMLogic/klayout-tools & https://klayout-tools.org/ | JSON-first 双通道工具返回、DRC/几何检查一等闭环工具、统一工具表导出 MCP 与分层渲染实践。 |
| **KlayoutClaw** | https://github.com/caidish/KlayoutClaw | 面向微纳器件/版图的多模态 Agent 思路：将程序化几何生成与隔离层视觉核对结合，形成「绘制 → 缩放巡检 → 纠偏」闭环。 |
| **gdsfactory / kfactory** | https://github.com/gdsfactory/gdsfactory & https://github.com/gdsfactory/kfactory | 组件化确定性参数原语与河道束线 / 等长绕线（`path_length_match`）架构参考，并支持无 `gdsfactory` 环境自动降级。 |
| **DRC-Aid (Purdue, 2026)** | https://arxiv.org/abs/2607.22761 | v5 有界离散修复菜单（Bounded Edit Menu）与验证在环自动回溯搜索（`drc_repair_plan` / `drc_apply_fix` + `edit.undo` 防循环黑名单），根治 LLM 裸猜坐标修 DRC。 |
| **EvoDRC (ASU & NVIDIA, 2026)** | https://arxiv.org/abs/2607.20019 | v5 `.lyrdb` 违例空间聚簇切片（`RepairCluster`）、冻结上下文（`frozen_cells` / `frozen_layers`）防误伤与验证通过修复经验的跨设计自演化沉淀。 |
| **AgentDRC (2026)** | —（2026 空间感知多智能体 DRC 修正工作） | 局部空间窗口过滤无关噪声与结构化局部验证闭环设计参考。 |
| **ChipVQA / ICLayout-Bench** | —（IC 版图多模态视觉基准研究） | 揭示 VLM 审版图的分辨率下采样盲、多层色盲与无欧氏量测精度坑点，驱动 v5 混合神经符号设计（精确量测归 KLayout C++，VLM 经隔离层 + A1–D4 网格与标尺预处理后仅审拓扑/视觉意图）。 |
| **PathFinder Negotiated Congestion Routing** | McMurchie & Ebeling (FPGA 1995) | `klink.routing` 底层拥塞协商与拆线重布思想的理论基础。 |

### 3. 传统人类资深 KLayout / IC / 光子 / MEMS 版图设计师经验与官方文档

我们将人类资深版图师的 6 步工作法（**摸底 → 规划/澄清 → Cell-First 层次架构 → 网格对齐参数绘制 → 碰撞/视觉/DRC 多维自检 → 可逆安全交付**）浓缩为 8 条核心铁律写入 [designer_tenets.py](plugin/python/agent_core/knowledge/designer_tenets.py) 与 [skills.py](plugin/python/agent_core/knowledge/skills.py)，核心工程规范参考如下：

- **KLayout 官方用户手册（编辑模式、网格吸附与层次管理）**：https://www.klayout.de/doc-qt5/manual/index.html
  - 对应实践：区分查看/编辑模式；动笔前确认 `dbu` 与制造网格且中途不改 `dbu`；通过层次显示深度控制大图性能；重复结构强制 **Cell-First**（独立子 Cell + 合理局部原点 + 实例/阵列复用）而非扁平复制。
- **KLayout PCell 编程与静态固化指南**：https://www.klayout.de/doc-qt5/programming/python.html & https://www.klayout.de/doc-qt5/about/basic_lib.html
  - 对应实践：圆、环、弧、倒角路径与掩模文字优先调用标准 `Basic` PCell 或确定性参数原语；流片/掩模交付前支持一键静态固化（`convert_to_static`），避免下游掩模工具不兼容动态 PCell。
- **KLayout DRC 规则引擎与层次化检查参考**：https://www.klayout.de/doc-qt5/about/drc_ref.html
  - 对应实践：优先使用层次化 `deep` 模式和局部区域快速检查，区分项目正式 `.drc` 规则集与临时快速线宽/间距检查，绝不凭空编造晶圆厂 PDK 规则。
- **KLayout 官方社区论坛（一线版图工程师实战问答）**：https://www.klayout.de/forum/
  - 对应实践：围绕 off-grid 报错排查、布尔运算（`Region` AND/OR/XOR/NOT）、护环/过孔阵列封装、图层映射（`.lyp`）与大版图避让规划的真实工程经验。
- **开源 PDK 版图与 KLayout DRC 实战参考（SkyWater SKY130 / GlobalFoundries GF180MCU）**：https://github.com/google/skywater-pdk & https://github.com/google/gf180mcu-pdk
  - 对应实践：模拟/TEG 测试结构（焊盘开窗、护环、过孔阵、金属密度）与硅光/MEMS 领域插件化技能包（[skills.py](plugin/python/agent_core/knowledge/skills.py)）的通用版图规范提炼。
