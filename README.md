# Agent Channel for KLayout

KLayout 内置对话栏（ACP 客户端）。版图师留在画布上，用中文让 AI 辅助查询或指示版图；工具调用必须在侧栏点允许后，才交给已安装的 **klink** 执行。

这不是一个模型，也不是 MCP 的替代品。MCP 仍可给外面的 Agent 用。本插件换的是宿主：对话和授权发生在 KLayout 里。

## 本机要求

独立安装前提（必须）：

- KLayout **0.28 及以上**编辑模式（本机验证 0.30.13；Windows 一般是 `klayout_app.exe`，也认 PATH 上的 `klayout`）。低于 0.28 只警告不拒绝
- klink 0.7.0 salt 插件（`127.0.0.1:8765`）
- 系统 Python 3.12 + `klink` 客户端包（stub / MCP 子进程用，不是 KLayout 自带 3.11）
- 整仓拷贝或克隆后跑 `install.ps1`（不要只拷 `plugin/`）

模型至少备一种：

- 默认：DeepSeek 中国开放 API（`https://api.deepseek.com`，模型 `deepseek-flash`）。密钥只放用户环境 `DEEPSEEK_API_KEY`、`%USERPROFILE%\KLayout\agent_channel\config.json` 的 `api_key`，或 Windows 凭据「DeepSeek API Key」，不要写进仓库或 `grain.xml`
- 可选：本机 `agy`（Antigravity ACP）
- 可选：本机 Ollama `qwen2.5vl:3b`（`127.0.0.1:11434`，此卡必须 `num_gpu=0` 走 CPU）
- 无密钥：侧栏选本地 stub

对话里换 Agent（模型药丸，不是配方模式）见 [`docs/switch-agent.md`](docs/switch-agent.md)。独立安装步骤见 [`docs/user-guide.md`](docs/user-guide.md) §1。

## 安装

在仓库根目录：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

会把 `plugin\` 结到 `%USERPROFILE%\KLayout\salt\agent_for_klayout`。然后用**编辑模式**打开 KLayout：

```powershell
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

**Layers** / **Layer Toolbox** 会放到左边（和 Cells 一列，图层与工具箱是两个标签）。右侧整列是 **Agent**。工具栏有 **Agent** 按钮。可以随时把面板拖回去。

## 初版怎么试

1. 打开 KLayout 后侧栏会自动接通默认「DeepSeek」。空状态只有三句：查询版图 / 看全图 / 读工程。写入配方请直接打中文全名（例如「按现有阵列再往西放一排」「按现有阵列再往北放一排」），不在空状态摊一排胶囊。选中、高亮、缩放到选中、撤销打「当前选中了什么 / 高亮当前视口 / 缩放到选中 / 撤销」，同样不进空状态芯片。开聊或恢复对话后收起。对话气泡是圆角软底（用户右侧浅灰卡、AI 左侧白卡），不是直角色块。输入框左下角是 **+ 导入文件**、模型（点开是和输入框一样的白底圆角：左边选模型，有思考能力的右边再选强度）、权限。DeepSeek 思考强度按官方 `reasoning_effort` 的 none/low/high/max 发给接口。输入框支持 **Ctrl+V** 粘贴图片或文件（也可拖入），和 **+** 导入一样；图片会随本轮发给模型。GDS/可执行文件仍不导入。点 **+ 添加接口** 可接入其它 OpenAI 兼容 API，密钥只写本机 `config.json`。**完全本地访问**下查图 / 看全图 / 高亮 / 读工程直接执行，不用点允许；截图和上网仍要确认。审批模式下工具仍要点 **允许**。**画矩形 / 画多边形 / 放置单元 / 平移**会在点 **允许** 后写入当前打开的版图（klink `shape.insert_box` / `insert_polygon` / `instance.insert` / `shape.transform`），可撤销，默认不存盘。DeepSeek 全程自己选工具（查单元、查实例、视口、写入），不再靠关键词拦截。复刻优先拷已有单元，不要用几个大矩形冒充焊盘。不发明客户 PDK，不开放 `exec.python`。对话区输出完跟到最新气泡，不回到顶部。导入的是说明/源码文本，会随下一句发给模型；不跑终端、不读多边形坐标、不导入 GDS。视口截图只作辅助。「新对话」清掉本图聊天记录，姓名等事实仍留在 `memory.json`。
2. 无网或无密钥时可改选「本地 stub」。本机已装 Ollama 时，选「千问 本地」→ 连接。普通闲聊走 `qwen2.5vl:3b`（CPU，可能要几十秒）。「读一下当前工程源码 / 查询当前版图 / 当前选中了什么 / 看全图 / 缩放到选中 / 高亮当前视口 / 撤销 / 搜索 …」按当前权限分级执行。搜索走本机代理 `127.0.0.1:7897` 访问 Bing，只回标题和链接。完整在线模型可改选「Antigravity」（agy）。
3. 打开一张版图，输入「查询当前版图」→ 点 **允许这次** → 看到单元名和图层数，没有多边形坐标。
4. 输入「高亮当前视口」→ 允许后画布出现临时框，不写进 GDS。

「agy acp」需要本机已登录 Antigravity。插件会在 `session/new` 里把 `klink_mcp.py` 交给 agy。

千问路径不把模型嵌进 KLayout：侧栏仍是 ACP 客户端，子进程 `qwen_acp.py` 调 `http://127.0.0.1:11434/api/chat`。Ollama 没开时，侧栏会写明连不上，不会卡死 GUI。

## 仓库布局

```
plugin/          salt 插件（autorun .lym + QDockWidget ACP 客户端）
plugin/python/deepseek_acp.py  默认 DeepSeek ACP（开放 API + 本机记忆）
plugin/python/memory_store.py  按 GDS 隔离的 session.jsonl / memory.json
plugin/python/stub_acp.py      离线 ACP Agent
plugin/python/qwen_acp.py      本机千问 ACP（Ollama qwen2.5vl:3b / CPU）
plugin/python/project_files.py 当前 GDS 工程文本只读沙箱（不是终端）
plugin/python/access_policy.py 完全本地 / 审批 / 安全 三级授权
plugin/python/klink_mcp.py     给 agy 用的 klink MCP（只暴露 hello/info/zoom/highlight）
plugin/python/craft.py     版图师心得 skill（检索注入 + 0 轮问答 + 提交护栏）
plugin/python/aci.py       按阶段裁工具（SWE-agent 式 ACI）
docs/architecture.md
docs/user-guide.md          使用文档（含独立安装前提）
docs/klayout-usage-notes.md KLayout 人工使用心得
docs/switch-agent.md        对话里切换 Agent
docs/capability-boundary.md 能力边界
docs/agent-parameters.md    Agent 参数
docs/test-report-20261202.md 2026-12-02 测试报告
docs/agent-channel-concept.html
```

## 参考资料

老师要求：把 **KLayout 人工使用经验心得**、**GitHub 开源 Agent 相关架构** 的链接写进本 README。下面两份清单是传统版图师做法和公认最好的开源 Agent 架构，不是 klayout.de 手册目录，也不是本插件碰巧用的协议名。

**KLayout 传统人工心得**

实验室 / 洁净间 / 论坛里的人怎么用，不是官方 User Manual。本仓摘录：[docs/klayout-usage-notes.md](docs/klayout-usage-notes.md)。v2 把这些心得编进 `plugin/python/craft.py`，和 LangGraph 式状态机、SWE-agent 式 ACI 裁工具一起跑，不是只放链接。

- UCSB Nanofab 洁净间笔记（编辑模式、原点、dbu、圆/文字上掩模、cell 与 instance、OASIS、斜阵列先 Resolve）：<https://wiki.nanofab.ucsb.edu/wiki/KLayout_Design_Tips>
- Eric Le Brasseur 教程（先做 cell 再 Array Instance；层次 Level 1 改阵列，更深层次改的是子 cell）：<https://github.com/ericlebrasseur/klayout-tutorial>
- 知乎基本操作（Shift 多选、Array Instance 周期、层次调浅阵列「消失」）：<https://zhuanlan.zhihu.com/p/29967206972>
- 论坛：阵列的是单元不是层，Edit-In-Place 会改所有实例：<https://www.klayout.de/forum/discussion/2573/how-to-use-instance-array-command-for-different-layers>
- 论坛：默认 Edit in place，改实例要用 Select top level objects：<https://www.klayout.de/forum/discussion/1501/fundamental-cell-instance-edit>
- 论坛：改阵列里的一颗 → Resolve Arrays / Cell Variants：<https://www.klayout.de/forum/discussion/647/coding-to-manipulate-individual-objects-of-an-array>
- 论坛总入口：<https://www.klayout.de/forum/>
- 老师作业给出的源码仓（不是心得）：<https://github.com/klayout/klayout>

**公认最好的开源 Agent 架构**

2026 年社区对照生产编排、研究金标准和开源编码脚手架时，反复出现的是这几套，不是 ACP / DSH / MCP 本身：

- LangGraph（有状态图、检查点、人在环上；生产编排的默认选择）：<https://github.com/langchain-ai/langgraph>
- SWE-agent（Princeton / Stanford，NeurIPS 2024，Agent-Computer Interface）：<https://github.com/SWE-agent/SWE-agent>
- mini-SWE-agent（同一套 ACI 的约 100 行实现，维护者现在推荐从这个读架构）：<https://github.com/SWE-agent/mini-SWE-agent>
- OpenHands（开源编码 Agent 生产脚手架：事件环 + Docker 沙箱 + 工具冷凝）：<https://github.com/OpenHands/OpenHands>
- Claude Agent SDK（Agent 拿到一台计算机：Bash/Read/Edit、hooks、subagents；Claude Code 同源）：<https://github.com/anthropics/claude-agent-sdk-python>
- OpenAI Agents SDK（Agents / Handoffs / Guardrails / Sessions）：<https://github.com/openai/openai-agents-python>

**本插件实际走的协议（老师点名，不是上面那份架构清单）**

侧栏是 ACP 客户端，模型在子进程，版图走已装 klink。这是作业要求的拆法，用来对照本仓，不是「公认最好的 Agent 架构」。分层见 [docs/architecture.md](docs/architecture.md)。

- Agent Client Protocol：<https://github.com/agentclientprotocol/agent-client-protocol>
- DeepSeek Harness（老师：「类似的代理可以参考 DSH」）：<https://github.com/deepseek-ai/deepseek-harness>
- Model Context Protocol（klink 给外面 Agent 的互补路径）：<https://github.com/modelcontextprotocol/modelcontextprotocol>

## 边界

- 不改 KLayout C++。
- 不把 `pya.Plugin` 当成聊天窗。
- 不重写 klink。
- 初版不删除图形、不跑任意 `exec`、不发明客户 PDK。
- 老师的 GitLab `http://10.120.105.214:3699/hk-llm/t4-research-projects/agent-for-klayout` 可通后再推。
