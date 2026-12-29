# KLayout Vertical Agent v5.1 架构说明（grain 0.5.1）

## 1. 核心命题

在 KLayout 窗口内提供一个**真正懂版图工程、能读工艺、会避障等长布线且具备 DRC 自动修错与视觉巡检闭环的垂直领域 Agent**：
- **人机同屏**：对话、参数澄清、画布预览审批、DRC 违例簇定位修复与一键回滚全部紧贴画布发生；
- **进程隔离**：KLayout 内部 Python 3.11 仅负责 Qt 侧栏与 ACP 客户端；推理、流式解析、工艺解析、路由编排与参数化几何引擎运行在独立系统 Python 3.12 子进程中；
- **版图解耦**：所有版图读写经由本机已安装的 `klink 0.7.0` TCP RPC（多窗口自动隔离端口）与 `klink.routing` / `klink.process_stack` 成熟引擎，绝不魔改 KLayout C++，也不开放 `exec.python`。

## 2. 分层架构

```text
KLayout GUI (Python 3.11)
  ├── agent_channel/dock.py + ui/{theme,markdown,timeline,composer,memory_drawer,doctor_dialog}.py
  │     └── 6 项一键环境体检 & 脱敏排障包 / 时间线 DRC 违例簇交互卡 (#drcClusterCard) / 记忆溯源条 / 团队工艺包
  ├── agent_channel/backends.py     ← 模型配置 + 动态 Vision Critic 多模态列表 (自动过滤纯文本模型)
  └── agent_channel/acp_client.py   ← QProcess stdio JSON-RPC (session/cancel + memory/* + diagnostics/* + 零硬编码代理)
        │
        ▼
KLayout Agent Runtime (系统 Python 3.12 · agent_core/)
  ├── acp_server.py                 ← 独立 stdin 读线程 + Turn 工作线程 + 后台异步 Reflector + Vision Critic + diagnostics/*
  ├── diagnostics.py                ← 6 项环境体检 Doctor + 严格脱敏排障包导出 (零密钥/零顶点/零用户名)
  ├── harness.py                    ← 单一自主 ReAct 主环 + 自动工艺与团队基线感知 + 写前预览审批 + TurnCheckpoint + 手改 Diff
  ├── context_engine.py             ← 静态 L0 前缀缓存 + <workspace_context>(含工艺/团队基线/富选区摘要) + <personalized_memory>
  ├── events.py                     ← 强类型流式事件 (含 drc_clusters / memory_used / memory_proposal / skill_proposal)
  ├── memory/                       ← v4/v5 玻璃盒三域自进化记忆子系统 (扩展 Tech 域 tech_ingest.json + 团队工艺共享包)
  │     ├── schema.py / store.py    ← Global / Tech-PDK / Project-GDS 三域明文 + 团队工艺包导出/幂等导入 + .klayout-agent 基线
  │     ├── tech_fingerprint.py     ← dbu + 图层 Jaccard 工艺自动建档 + GDS 移动/改名结构指纹
  │     ├── index.py                ← 零依赖 SQLite FTS5 + BM25 + RRF + SQL 硬域隔离检索
  │     ├── diff_observer.py        ← 轮间画布手改轻量 Diff 观察器（零顶点泄露）
  │     └── reflector.py            ← Sleep-Time Reflector + Ephemeral 防污染护栏 + 技能自动蒸馏器
  ├── providers/{openai_compat,ollama}.py  ← 真 SSE 流式 (reasoning + content + tool_calls)
  ├── knowledge/
  │     ├── designer_tenets.py / klayout_tips.py / skills.py  ← 8 条铁律 + 4 套垂直技能 (含 display_panel)
  │     └── tech_ingest.py          ← .lyp/.lyt/.drc 零依赖解析 + 工艺子目录/全局扫描 + StackSpec 统一建模
  └── tools/                        ← 41 个注册垂直工具 (向 LLM 精简暴露 40 个; klink_mcp.py 动态导出 35 个)
        ├── registry.py             ← 统一声明式注册表 (支持 llm_exposed / mcp_exposed 分层导出 + resolve_layer_spec)
        ├── observe.py              ← layout_inspect / tech_inspect / selection_get(富选区映射) / view_navigate(2.5D+多标签页) / cell_tree / region_occupancy ...
        ├── build.py                ← cell_manage / draw_shapes / place_instance / place_pcell / boolean / edit_modify(use_selection+cell_flatten) / fill_region / layout_import
        ├── parametric.py           ← 9 类确定性网格对齐参数化版图原语 (全支持物理层名: pad/guard_ring/via/mark/meander/taper/idt/bus/ngon)
        ├── compute.py              ← AST 严格白名单纯数学坐标计算器 (零 I/O)
        ├── route.py                ← port_anchor_manage (含 mark_ports_from_selection/标尺/量距) + route_auto (编排 klink.routing + 无交叉河道等长降级)
        ├── connectivity.py         ← net_trace (精确 2D 跨层导体+过孔连通 BFS / 开路断口定位 / 防 L 型折线误短 / 画布高亮)
        ├── verify.py               ← layout_verify / drc_run ($output_rdb + clip() + 单文件自动发现) / lvs_run (原生 SPICE/网表 LVS) / view_highlight / undo / save(自动备份+洁净导出)
        ├── audit.py                ← tapeout_audit (流片前 6 项工程计分板) + layout_diff (双单元精确 cell_xor / 外部 GDS 无污染结构比对)
        ├── rdb_parser.py           ← 零依赖 .lyrdb XML 解析 (对称 `|` 与非对称 `/` edge-pair / 法向量 / EvoDRC 空间聚簇)
        ├── drc_repair.py           ← drc_repair_plan (有界修复菜单 + 子单元保护) + drc_apply_fix (原位净替换 + 局部复查 + 自动回滚)
        ├── vision_critic.py        ← visual_inspect (隔离层保活 -1/-1 分组头 + A1-D4 网格标尺图例 + 独立视觉模型路由)
        └── meta.py                 ← update_plan / ask_user / lookup_klayout_tip / load_domain_skill
        │
        ▼ TCP 127.0.0.1:8765+ (按窗口独立绑定)
klink 0.7.0 (KLayout 内部版图内核 + klink.routing / klink.process_stack)
```

## 3. 流式输出与交互协议

在兼容 ACP v1 `session/update` 通知的基础上，v3–v5 提供完整结构化实时事件流：

| 事件 / RPC | 方向 | 作用 |
|---|---|---|
| `agent_thought_chunk` / `thought_done` | Agent → UI | 逐 Token 流式展示思考过程，结束后自动折叠并显示耗时 |
| `agent_message_chunk` | Agent → UI | 逐 Token 流式渲染完整 Markdown（支持表格、代码块、列表、引用，防中文行内代码占位符截断） |
| `plan_update` | Agent → UI | 实时更新多步画图施工清单（`pending` / `in_progress` / `done` / `failed`） |
| `tool_call` / `tool_call_update` | Agent → UI | 连续只读工具自动按 `groupId` 聚合折叠，写图工具独立行，点击展开参数与结果 |
| `drc_clusters` | Agent → UI | 全片 `drc_run` 检出违例时推送空间违例簇，在时间线渲染交互式定位/一键修复卡 |
| `session/request_permission` | Agent ↔ UI | 写前自动在画布琥珀色高亮预览 `preview_bbox_um`，提供「允许本次 / 本轮同类均允许 / 拒绝」 |
| `session/ask_user` | Agent ↔ UI | 需求欠约束时弹出结构化参数确认卡，避免盲猜客户 PDK |
| `turn_checkpoint` | Agent → UI | 改图回合结束展示验证状态徽章及一键「定位查看」「撤回本轮 (N步)」 |
| `session/cancel` | UI → Agent | 读线程立即置位 `cancel_event` 中止 SSE 与工具循环，不杀子进程 |
| `session/revert_turn` / `session/focus_bbox` / `session/selection_peek` | UI ↔ Agent | 支持一键原子撤回、画布聚焦（含 DRC 违例簇定位）与实时选中对象徽章 |
| `memory_used` / `memory_proposal` / `skill_proposal` / `moved_project_notice` | Agent → UI | 展示记忆溯源条、非阻塞学习确认条、工作流技能自动沉淀提示与改名版图记忆继承提示 |
| `memory/*` (`list`/`confirm`/`upsert`/`set_state`/`delete`/`rename_tech`/`rescan_tech`/`export_team_pack`/`import_team_pack`/`save_skill`/`settings`/`clear_paste`/`purge`/`export`/`import`/`migrate_project`) | UI ↔ Agent | 玻璃盒记忆、工艺文件复扫、团队工艺共享包与本地存储治理抽屉全功能 RPC |
| `diagnostics/doctor` / `diagnostics/export_bundle` | UI ↔ Agent | 6 项一键环境体检（安全模式零外网探测）与严格脱敏故障排障包导出 |

## 4. 权限矩阵与安全底线

| 风险级别 | 代表工具 | 完全本地访问 | 审批访问 | 安全访问 |
|---|---|---|---|---|
| `meta` | `update_plan` / `ask_user` / `lookup_klayout_tip` / `geometry_compute` | AUTO | AUTO | AUTO |
| `read` / `view` | `layout_inspect` / `tech_inspect` / `selection_get` / `net_trace` / `lvs_run` / `tapeout_audit` / `layout_diff` / `layout_import`(inspect) / `cell_tree` / `region_occupancy` / `view_navigate` / `drc_run` / `drc_repair_plan` / `port_anchor_manage`(读/量距) | AUTO | ASK（支持本轮同类均允许） | ASK |
| `mutate` | `cell_manage` / `draw_shapes` / `draw_parametric` / `place_instance` / `place_pcell` / `geometry_boolean` / `fill_region` / `layout_import`(merge) / `port_anchor_manage`(标端口/锚点/标尺) / `route_auto` / `drc_apply_fix` | AUTO | 画布高亮预览 + ASK（支持本轮同类均允许） | ASK |
| `destructive` / `persist` | `edit_modify`（删除）/ `save_layout` | AUTO | 每次强制 ASK（不支持跳过确认） | 每次强制 ASK |
| `external` | `view_screenshot` / `web_search` | AUTO | ASK | **DENY** |
| `vision_critic` | `visual_inspect` | AUTO（按配置的视觉路由执行） | ASK | **仅允许本机回环 Ollama/VLM**（禁止外网出站，且绝不向云端主模型回传 `image_data_url`） |
