# KLayout Vertical Agent v4 架构说明（grain 0.4.0）

## 1. 核心命题

在 KLayout 窗口内提供一个**真正懂版图工程的垂直领域 Agent**：
- **人机同屏**：对话、参数澄清、画布预览审批与一键回滚全部紧贴画布发生；
- **进程隔离**：KLayout 内部 Python 3.11 仅负责 Qt 侧栏与 ACP 客户端；推理、流式解析、参数化几何引擎运行在独立系统 Python 3.12 子进程中；
- **版图解耦**：所有版图读写经由本机已安装的 `klink 0.7.0` TCP RPC（多窗口自动隔离端口），绝不魔改 KLayout C++，也不开放 `exec.python`。

## 2. 分层架构

```text
KLayout GUI (Python 3.11)
  ├── agent_channel/dock.py + ui/{theme,markdown,timeline,composer,memory_drawer}.py
  └── agent_channel/acp_client.py   ← QProcess stdio JSON-RPC (支持优雅 session/cancel + memory/* RPC)
        │
        ▼
KLayout Agent Runtime (系统 Python 3.12 · agent_core/)
  ├── acp_server.py                 ← 独立 stdin 读线程 + Turn 工作线程 + 后台异步 Reflector 线程
  ├── harness.py                    ← 单一自主 ReAct 主环 + 写前预览审批 + TurnCheckpoint + 记忆与手改 Diff 挂钩
  ├── context_engine.py             ← 静态 L0 前缀缓存 + <workspace_context> + <personalized_memory> + L1/L2 压缩
  ├── memory/                       ← v4 玻璃盒三域自进化记忆子系统
  │     ├── schema.py / store.py    ← Global / Tech-PDK / Project-GDS 三域明文 JSON/MD + 四态生命周期 + 导出/清痕
  │     ├── tech_fingerprint.py     ← dbu + 图层 Jaccard 工艺自动建档 + GDS 移动/改名结构指纹
  │     ├── index.py                ← 零依赖 SQLite FTS5 + BM25 + RRF + SQL 硬域隔离检索
  │     ├── diff_observer.py        ← 轮间画布手改轻量 Diff 观察器（零顶点泄露）
  │     └── reflector.py            ← Sleep-Time Reflector + Ephemeral 防污染护栏 + 技能自动蒸馏器
  ├── providers/{openai_compat,ollama}.py  ← 真 SSE 流式 (reasoning + content + tool_calls)
  ├── knowledge/{designer_tenets,klayout_tips,skills}.py
  └── tools/
        ├── registry.py             ← 统一声明式注册表 (同步导出至 klink_mcp.py)
        ├── observe.py              ← layout_inspect / cell_tree / region_occupancy / view_screenshot ...
        ├── build.py                ← cell_manage / draw_shapes / place_instance / place_pcell / boolean / edit_modify
        ├── parametric.py           ← 9 类确定性网格对齐参数化版图原语 (pad/guard_ring/via/mark/meander/taper/idt/bus/ngon)
        ├── compute.py              ← AST 严格白名单纯数学坐标计算器 (零 I/O)
        ├── verify.py               ← layout_verify / drc_run / view_highlight / history_undo_redo / save_layout
        └── meta.py                 ← update_plan / ask_user / lookup_klayout_tip / load_domain_skill
        │
        ▼ TCP 127.0.0.1:8765+ (按窗口独立绑定)
klink 0.7.0 (KLayout 内部版图内核)
```

## 3. 流式输出与交互协议

在兼容 ACP v1 `session/update` 通知的基础上，v3 引入结构化实时事件流：

| 事件 / RPC | 方向 | 作用 |
|---|---|---|
| `agent_thought_chunk` / `thought_done` | Agent → UI | 逐 Token 流式展示思考过程，结束后自动折叠并显示耗时 |
| `agent_message_chunk` | Agent → UI | 逐 Token 流式渲染完整 Markdown（支持表格、代码块、列表、引用） |
| `plan_update` | Agent → UI | 实时更新多步画图施工清单（`pending` / `in_progress` / `done` / `failed`） |
| `tool_call` / `tool_call_update` | Agent → UI | 连续只读工具自动按 `groupId` 聚合折叠，写图工具独立行，点击展开参数与结果 |
| `session/request_permission` | Agent ↔ UI | 写前自动在画布琥珀色高亮预览 `preview_bbox_um`，提供「允许本次 / 本轮同类均允许 / 拒绝」 |
| `session/ask_user` | Agent ↔ UI | 需求欠约束时弹出结构化参数确认卡，避免盲猜客户 PDK |
| `turn_checkpoint` | Agent → UI | 改图回合结束展示验证状态徽章及一键「定位查看」「撤回本轮 (N步)」 |
| `session/cancel` | UI → Agent | 读线程立即置位 `cancel_event` 中止 SSE 与工具循环，不杀子进程 |
| `session/revert_turn` / `session/focus_bbox` / `session/selection_peek` | UI ↔ Agent | 支持一键原子撤回、画布聚焦与实时选中对象徽章 |
| `memory_used` / `memory_proposal` / `skill_proposal` / `moved_project_notice` | Agent → UI | 展示记忆溯源条、非阻塞学习确认条、工作流技能自动沉淀提示与改名版图记忆继承提示 |
| `memory/*` (`list`/`confirm`/`upsert`/`set_state`/`delete`/`rename_tech`/`save_skill`/`settings`/`clear_paste`/`purge`/`export`/`import`/`migrate_project`) | UI ↔ Agent | 玻璃盒记忆与本地存储治理抽屉全功能 RPC |

## 4. 权限矩阵与安全底线

| 风险级别 | 代表工具 | 完全本地访问 | 审批访问 | 安全访问 |
|---|---|---|---|---|
| `meta` | `update_plan` / `ask_user` / `lookup_klayout_tip` / `geometry_compute` | AUTO | AUTO | AUTO |
| `read` / `view` | `layout_inspect` / `cell_tree` / `region_occupancy` / `view_navigate` / `drc_run` | AUTO | ASK（支持本轮同类均允许） | ASK |
| `mutate` | `cell_manage` / `draw_shapes` / `draw_parametric` / `place_instance` / `place_pcell` / `geometry_boolean` | AUTO | 画布高亮预览 + ASK（支持本轮同类均允许） | ASK |
| `destructive` / `persist` | `edit_modify`（删除）/ `save_layout` | AUTO | 每次强制 ASK（不支持跳过确认） | 每次强制 ASK |
| `external` | `view_screenshot` / `web_search` | AUTO | ASK | **DENY** |
