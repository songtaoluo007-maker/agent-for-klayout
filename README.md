# Agent Channel for KLayout (v3 · grain 0.3.0)

嵌入 **KLayout** 侧栏的**垂直领域版图设计 Agent**。设计师留在画布上，用自然中文描述版图需求；Agent 遵循资深 IC / 光子 / MEMS 版图设计师工作流，自主完成**摸底 → 规划/澄清 → 层次化参数绘版 → 几何/视觉/DRC 闭环自检 → 一键定位与撤回**。

---

## v3 核心升级亮点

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

在仓库根目录执行安装联接：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

---

## 仓库目录结构（v3）

```text
plugin/
├── grain.xml                       # Salt 插件清单 (0.3.0)
├── pymacros/agent_channel.lym      # KLayout autorun 入口与热重载
└── python/
    ├── agent_core/                 # 垂直 Agent 运行时内核 (系统 Python 3.12)
    │   ├── acp_server.py           # 多线程 ACP stdio 服务 + 优雅取消 + 一键撤回/定位
    │   ├── harness.py              # 单一自主 ReAct 主循环 + 写前画布预览 + Checkpoint
    │   ├── context_engine.py       # 静态 L0 前缀缓存 + 动态现场快照 + L1/L2 压缩
    │   ├── events.py               # 强类型流式事件与风险分级
    │   ├── session_store.py        # 按 GDS 哈希隔离的会话日志与记忆
    │   ├── providers/              # 真 SSE 流式 Provider (DeepSeek/OpenAI-Compat, Ollama)
    │   ├── knowledge/              # 资深版图师 8 条铁律 + 按需检索 KLayout 经验库
    │   └── tools/                  # 声明式工具注册表 (observe / build / parametric / compute / verify / meta)
    ├── agent_channel/              # KLayout GUI 侧栏客户端 (KLayout Python 3.11)
    │   ├── acp_client.py           # 支持优雅取消、ask_user、checkpoint RPC
    │   ├── backends.py             # 模型后端管理
    │   ├── dock.py                 # 精简主面板装配
    │   └── ui/                     # 模块化 UI (theme / markdown / timeline / composer)
    ├── klink_bridge.py             # klink TCP 客户端与多窗口端口绑定
    ├── klink_mcp.py                # 动态导出的统一 KLayout MCP 服务
    ├── access_policy.py            # 完全本地 / 审批访问 / 安全访问三级策略
    └── project_files.py            # 当前工程只读文本沙箱
```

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

更多架构设计细节见 [docs/architecture.md](docs/architecture.md)。
