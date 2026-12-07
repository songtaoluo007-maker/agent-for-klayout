# Agent Channel for KLayout (v3 · grain 0.3.0)

[![CI](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml/badge.svg)](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![KLayout 0.28+](https://img.shields.io/badge/KLayout-0.28%2B-F59E0B.svg)](https://www.klayout.de/)
[![Grain 0.3.0](https://img.shields.io/badge/Salt%20Grain-0.3.0-16A34A.svg)](plugin/grain.xml)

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

> **新手零基础图文安装指南（红框箭头标注）**：
> - 在线阅读：[docs/install-guide.md](docs/install-guide.md)
> - 可直接转发同事的 Word 版：[docs/KLayout安装klink和Agent_v3使用指南.docx](docs/KLayout安装klink和Agent_v3使用指南.docx)
> - v3 白盒 + 黑盒测试报告：[docs/test-report-v3-20261207.md](docs/test-report-v3-20261207.md)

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
- 非独立工程目录（如 `Downloads` / `Desktop` / 杂项目录）自动启用严格过滤，仅读取版图伴生文件，拒绝读取无关个人文件或敏感凭据。

更多文档：[架构设计](docs/architecture.md) · [能力与安全边界](docs/capability-boundary.md) · [变更日志](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md) · [MIT 许可证](LICENSE)。

---

## 参考资料与架构致谢

v3 架构综合吸收了业界顶尖开源 AI Agent 工程实践、KLayout/EDA 垂直自动化项目，以及传统人类资深版图设计师的核心工作流心法：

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

### 2. KLayout / EDA 垂直 AI Agent 与参数化生态

| 参考项目 | 链接 | 本项目实际借鉴与落地 |
|---|---|---|
| **klayout-klink** | https://github.com/klinkdev2026/klayout-klink | 本项目直接对接的 KLayout 实时 RPC 内核（Geometry-first 端口/锚点/占用查询、原子事务写入、PCell、布尔、DRC、视觉截图与撤销栈）。 |
| **klayout-tools (`klt`)** | https://github.com/2AMLogic/klayout-tools | JSON-first 双通道工具返回（给模型的紧凑结构化 JSON + 给 UI 的简洁摘要）、将 DRC/几何检查作为一等闭环验证工具、统一工具表导出 MCP。 |
| **KlayoutClaw** | https://github.com/caidish/KlayoutClaw | 面向微纳器件/版图的多模态 Agent 思路：将程序化几何生成与视口截图视觉核对结合，形成「绘制 → 缩放巡检 → 纠偏」闭环。 |
| **gdsfactory** | https://github.com/gdsfactory/gdsfactory | 组件化与确定性参数化原语思想：LLM 负责设计规划与参数决策，Python 参数化引擎（`draw_parametric` + `geometry_compute`）负责网格对齐与高精度坐标生成。 |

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
