# Agent Channel for KLayout (v4 · grain 0.4.0)

[![CI](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml/badge.svg)](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![KLayout 0.28+](https://img.shields.io/badge/KLayout-0.28%2B-F59E0B.svg)](https://www.klayout.de/)
[![Grain 0.4.0](https://img.shields.io/badge/Salt%20Grain-0.4.0-16A34A.svg)](plugin/grain.xml)

嵌入 **KLayout** 侧栏的**垂直领域个性化自进化版图设计 Agent**。设计师留在画布上，用自然中文描述版图需求；Agent 遵循资深 IC / 光子 / MEMS 版图设计师工作流，自主完成**摸底 → 规划/澄清 → 层次化参数绘版 → 几何/视觉/DRC 闭环自检 → 一键定位与撤回**，并在日常使用中通过**玻璃盒三域记忆与后台反思机制**持续吸收设计师的习惯术语、工艺避坑经验与专属设计模板。

---

## v4 核心升级亮点（玻璃盒 · 三域自进化个性化）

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

在仓库根目录执行安装联接：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

> **快速阅读与图文文档**：
> - **v4.0 图文更新说明（新功能实机截图详解）**：[docs/release-notes-v4.md](docs/release-notes-v4.md)
> - **新手零基础图文安装指南（红框箭头标注）**：[docs/install-guide.md](docs/install-guide.md)
> - 可直接转发同事的 Word 安装指南：[docs/KLayout安装klink和Agent_v3使用指南.docx](docs/KLayout安装klink和Agent_v3使用指南.docx)
> - v3 白盒 + 黑盒测试报告：[docs/test-report-v3-20261207.md](docs/test-report-v3-20261207.md)

---

## 仓库目录结构（v4）

```text
plugin/
├── grain.xml                       # Salt 插件清单 (0.4.0)
├── pymacros/agent_channel.lym      # KLayout autorun 入口与热重载
└── python/
    ├── agent_core/                 # 垂直 Agent 运行时内核 (系统 Python 3.12)
    │   ├── acp_server.py           # 多线程 ACP stdio 服务 + 后台反思线程 + memory/* RPC
    │   ├── harness.py              # 单一自主 ReAct 主环 + 写前预览审批 + Checkpoint + 记忆挂钩
    │   ├── context_engine.py       # 静态 L0 前缀缓存 + <workspace_context> + <personalized_memory>
    │   ├── events.py               # 强类型流式事件（含记忆溯源/学习提案/技能沉淀事件）
    │   ├── session_store.py        # 按 GDS 哈希隔离的会话日志
    │   ├── memory/                 # v4 玻璃盒三域自进化记忆子系统
    │   │   ├── schema.py           # MemoryEntry / EpisodeRecord / SkillProposal 与脱敏契约
    │   │   ├── tech_fingerprint.py # 工艺指纹 (dbu + 图层 Jaccard) 与 GDS 结构指纹
    │   │   ├── index.py            # 零依赖 SQLite FTS5 + BM25 + RRF + SQL 硬域隔离索引
    │   │   ├── store.py            # 三域明文存储、四态生命周期、无密钥导出/导入、一键清痕
    │   │   ├── diff_observer.py    # 轮间画布手改轻量 Diff 观察器（零顶点泄露）
    │   │   └── reflector.py        # 异步 Sleep-Time Reflector 与工作流技能自动蒸馏器
    │   ├── providers/              # 真 SSE 流式 Provider (DeepSeek/OpenAI-Compat, Ollama)
    │   ├── knowledge/              # 资深版图师 8 条铁律 + 内置/全局/工艺/工程渐进式 Skill
    │   └── tools/                  # 声明式工具注册表 (observe / build / parametric / compute / verify / meta)
    ├── agent_channel/              # KLayout GUI 侧栏客户端 (KLayout Python 3.11)
    │   ├── acp_client.py           # 支持优雅取消、ask_user、checkpoint、memory/* RPC
    │   ├── backends.py             # 模型后端管理
    │   ├── dock.py                 # 精简主面板装配
    │   └── ui/                     # 模块化 UI (theme / markdown / timeline / composer / memory_drawer)
    ├── klink_bridge.py             # klink TCP 客户端与多窗口端口绑定
    ├── klink_mcp.py                # 动态导出的统一 KLayout MCP 服务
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
| **Letta — Sleep-Time Compute** | https://arxiv.org/abs/2504.13171 | v4 后台异步 Post-Turn / Sleep-Time Reflector 架构：推理主循环只做毫秒级低延迟检索，经验提炼与整理延后至轮后异步执行，零 TTFT 延迟。 |
| **ACE — Agentic Context Engineering** | https://arxiv.org/abs/2510.04618 | v4 结构化增量记忆条目与效用计数（`helpful_count` / `harmful_count` 自动衰减），避免整段总结式重写导致的上下文坍塌。 |
| **PRELUDE / CIPHER** | https://arxiv.org/abs/2404.15269 | v4 隐式人工纠偏学习：从设计师撤回重画及画布手动换层/平移 Diff 推断个性化偏好。 |
| **Zep / Graphiti (Bi-Temporal Memory)** | https://arxiv.org/abs/2501.13956 | v4 双时态非破坏覆盖（`valid_from` / `valid_until` / `superseded_by`），工艺规则变更时不静默冲突或丢失历史。 |
| **SQLite FTS5 & BM25** | https://www.sqlite.org/fts5.html | v4 零额外依赖的纯本机混合检索引擎，支持中英混合分词、精确图层号检索与 RRF 融合排序。 |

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
