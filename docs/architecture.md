# 初版架构（agent-for-klayout 0.1.0）

## 命题

给每天开 KLayout 的版图师一个**内置对话栏**。人还在画布上，AI 是侧栏助手；工具调用画在图旁边。完全本地访问选定后直接执行；审批访问才点允许。不是把人请到 Grok / Codex / Claude 的对话框里，由外面的 Agent 接管工作流。

插件本身不是模型。做好以后仍然要接一个 Agent 后端（本机 `agy acp`、本机 Ollama 千问、Codex、Grok，或离线 stub）。

## 分层

```
KLayout GUI
  salt 插件 agent_for_klayout
    QDockWidget「Agent Channel」  ← ACP client
        QProcess stdio JSON-RPC
            Agent 子进程（deepseek_acp.py / qwen_acp.py / stub_acp.py / agy acp）
                MCP stdio（klink_mcp.py，agy 路径）
                    TCP 127.0.0.1:8765（再开一扇则下一个空端口）
                        已装 klink 0.7.0   ← 版图内核
```

| 层 | 技术 | 初版做什么 | 明确不做 |
|---|---|---|---|
| ① 宿主 | KLayout 0.28+（本机验证 0.30.13）+ salt + autorun `.lym` + `pya.QDockWidget` | 右侧对话栏、允许/拒绝、工具栏 Agent 按钮 | 不改 KLayout C++；不用 `pya.Plugin`（那是画布鼠标工具）；不把补丁号钉死 |
| ② 会话 | ACP v1 JSON-RPC stdio | `initialize` → `session/new` → `session/prompt`；渲染 `session/update` 与 `session/request_permission` | 不做多 Agent 编排、不做 ACP v2 |
| ③ 模型 | 子进程 | 默认 `deepseek_acp.py`（`deepseek-flash` + 本机 `session.jsonl`/`memory.json`，按 GDS 哈希隔离）；可选本机 `qwen_acp.py`（Ollama `qwen2.5vl:3b`，`num_gpu=0`）、离线 `stub_acp.py`、`agy acp --stdio` | 不把 API key 写进插件或 grain.xml；不在 pya 里跑推理；不把 DeepSeek 上下文缓存当成记忆 |
| ④ 版图 | klink 0.7.0 | hello / layout.info / view.screenshot（视口 PNG，只作辅助判断）/ selection.get / view.zoom_fit / view.zoom_box（选中并集）/ view.highlight / edit.undo | 不重写 klink；不默认把多边形坐标送进 prompt；截图不进 JSONL；不发明客户 PDK；不改 `00_new.gds` 原文件；不开放 `exec.python`；不跑任意终端 |
| ⑤ 工程文本 | 本机只读沙箱 `project_files` | 从当前 GDS 上溯工程根，ls/read 文本（说明、README、脚本、`.drc`） | 不读 GDS/OAS/截图字节；路径不能出工程根；不是 cmd/powershell |

垂直专家环（grain 0.2.1，不改 L0 `SYSTEM`）：传统版图师心得编进 `plugin/python/craft.py`，控制环按公认开源 Agent 架构拆开——LangGraph 式状态机（card → inspect → place → draw → check）、SWE-agent 式 ACI 按阶段裁工具、Claude 式 skill 检索注入。完全本地访问不再弹允许卡；审批访问的写入仍是人在环上 ASK。心得问答 0 轮模型；圆 / 文字 / 拆阵列 / 把层拿去阵列 在提交前拦住并说明。不是官网手册，不是客户 PDK。链接见 README「参考资料」。

## 为什么不是只做 MCP

MCP 已经能让外面的对话框驱动 klink。本仓库补的是**宿主**：对话发生在版图师正在用的窗口里，授权发生在图旁边，后端可换。两边互补：agy 仍可通过 MCP 调 klink。

## 端到端接受标准（初版）

1. 打开 KLayout 编辑模式后，右侧整列出现 Agent Channel。KLayout 自带的 Layers / Layer Toolbox 挪到左边（图层与工具箱标签页），不改图层功能、不改 GDS。
2. 打开后自动接通默认「DeepSeek」（或无密钥时改「本地 stub」）。空状态只显示查询版图 / 看全图 / 读工程；写入配方请打完整胶囊名，不在空状态摊一排按钮。开聊后收起。对话为圆角软卡（用户浅底、AI 白卡），不是直角色块。权限三级：完全本地访问 / 审批访问 / 安全访问。权限旁「配方模式」写同一 `loop_mode`。模型按钮点开为双栏：左选模型，有思考能力的右栏选关/低/高/最强（DeepSeek 官方 `reasoning_effort`）。「添加接口」写入本机 `custom_apis`，走 OpenAI 兼容 Chat Completions。打开后侧栏「思考过程」可展开/收起，不进模型下一轮上下文。杀子进程再接通，同一张 GDS 下「我是谁」仍应记得。「新对话」清空 `session.jsonl`，保留 `memory.json` 事实。
3. 点快捷句或输入「读一下当前工程源码」/「查询当前版图」/「当前画布里是什么」/「高亮当前视口」。审批模式下出现允许/拒绝；完全本地访问选定后查图、截图、搜索、复刻、画图、放置、存盘都直接执行，中途不再弹卡片。精确「当前画布里是什么」在完全本地下直接截图再描述，审批访问仍先出许可卡；带尾巴的画布问句（例如「你能告诉我当前画布里的是什么东西吗」）仍进模型，不当截图。认项目以工程文本为主，视口截图只作辅助，不把 data_url 送进侧栏或磁盘日志。安全访问拒绝出网和把画面送出本机。
4. 「高亮」只画视口覆盖层，约 12 秒消失。画矩形/多边形走 klink `shape.insert_*`，写入当前打开的版图，可撤销，默认不调用 `layout.save_file`。完全本地直接写；审批访问先点允许。不开放 `exec.python`。
5. 点拒绝则版图不变。

## 本机后端

- 默认 DeepSeek：`https://api.deepseek.com`，模型名 `deepseek-flash`（不要写已退役的 `deepseek-chat`）。密钥只从 `DEEPSEEK_API_KEY`、`%USERPROFILE%\KLayout\agent_channel\config.json` 或 Windows 凭据读取。记忆目录 `%USERPROFILE%\KLayout\agent_channel\projects\<user+GDS路径哈希>\`。官方上下文硬盘缓存只对从第 0 token 起完全相同的前缀降价，几小时到几天会清，不能当持久记忆。
- `agy.exe acp --stdio` 已在 `%LOCALAPPDATA%\agy\bin\`。需要 Google 登录时，在终端跑 `agy acp --login`。
- 本机 Ollama：`%LOCALAPPDATA%\Programs\Ollama\ollama.exe`，API `http://127.0.0.1:11434`，对话模型 `qwen2.5vl:3b`。此卡 GPU 推理会炸（CUDA invalid kernel），`qwen_acp.py` 固定 `options.num_gpu=0`。`ollama list` 不会把 `serve` 留着。
- 千问上网：允许后用 Bing（优先 `http://127.0.0.1:7897` 代理），只回标题和链接。完整在线模型走侧栏「Antigravity」。
- 本机 PATH 上没有 `grok` / `codex`。Codex 以后用 `@agentclientprotocol/codex-acp` 换同一插座。
- GitLab `agent-for-klayout` 在 2026-12-02 探测为 HTTP 502，源码先落在本机仓库。

## grain 0.2.1 与 loop_mode

插件可独立安装：前提与步骤见 `docs/user-guide.md` §1；对话切换 Agent 见 `docs/switch-agent.md`（模型药丸换子进程，配方模式只换 v2/v1 循环）。内置 DeepSeek profile（`profile=="deepseek"`）默认 `loop_mode=v2`。Qwen / stub / agy / 自定义 OpenAI 兼容后端默认 `v1`，除非用户打开配方模式。优先级：`AGENT_CHANNEL_LOOP` → `config.json` 的 `loop_mode` → 上述默认。回退扁平 21 工具：`AGENT_CHANNEL_LOOP=v1` 或关掉配方模式。grain 0.2.1 **不改** `SYSTEM`，不暴露 `cell.create` / `insert_text`，不把 `00_new.gds` 当客户验收。v2 热路径在作业卡 `validate_ready` 之后跳过 Inspect complete；Place/Draw 由控制环注入卡上坐标（1× `insert_instance` + 1× `insert_boxes`，undo 2 步），不再让模型连发 `insert_box`。用户原文精确匹配胶囊名时跳过 `submit_job_card` complete：Inspect 胶囊直接跑只读工具，不说「已收下作业卡」，inspect/chat 作业卡不落盘、不注入【本图作业卡】、不占 12 张上限；空状态不摊写入胶囊；西侧放置/复刻选中由现场选阵列或当前选中后写入（单个子实例也可），「按现有阵列再往西/北/南/东放一排」分别走 `west_gap` / `north_gap` / `south_gap` / `east_gap`，「当前选中」「高亮视口」「缩放到选中」及别名走只读 inspect 胶囊，「撤销 / 撤销一下 / 撤销一次 / 撤销两个 / 撤销三步 / 撤销上一步 / 全部撤销 / 都撤」走 0 轮 undo（都不进空状态芯片），成功后不再跑配方提炼。draw 预读取不跑 `instance.query`；预读取回复只留一行 parent/child/origin；无 coupon 的画方块自检只跑 `no_save` / `cell_count` / `layer_count` / `box_written`。自检报告不列出跳过项。「验收刚才」重放 `last_check.json` 快照，不对空 `LayoutSnapshot` 再评。精确「保存版图」走 `save_gds`，0 轮模型，仍 ASK。精确「当前画布里是什么」先截图许可再 1 轮描述，带尾巴的画布问句仍进模型。点名「把 单元 按现有 N µm 列距放到左侧/西/北/南/东/右侧空地」0 轮放置，现场列距必须匹配。`craft.py` 把传统心得注入为额外 system（L0 不动）；心得问答与圆/文字/拆阵列拒绝 0 轮模型。
