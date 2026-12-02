# 初版架构（agent-for-klayout 0.1.0）

## 命题

给每天开 KLayout 的版图师一个**内置对话栏**。人还在画布上，AI 是侧栏助手；工具调用画在图旁边，人点允许才执行。不是把人请到 Grok / Codex / Claude 的对话框里，由外面的 Agent 接管工作流。

插件本身不是模型。做好以后仍然要接一个 Agent 后端（本机 `agy acp`、Codex、Grok，或离线 stub）。

## 分层

```
KLayout GUI
  salt 插件 agent_for_klayout
    QDockWidget「Agent Channel」  ← ACP client
        QProcess stdio JSON-RPC
            Agent 子进程（agy acp / stub_acp.py）
                MCP stdio（klink_mcp.py，agy 路径）
                    TCP 127.0.0.1:8765
                        已装 klink 0.7.0   ← 版图内核
```

| 层 | 技术 | 初版做什么 | 明确不做 |
|---|---|---|---|
| ① 宿主 | KLayout 0.30.13 + salt + autorun `.lym` + `pya.QDockWidget` | 右侧对话栏、允许/拒绝、工具栏 Agent 按钮 | 不改 KLayout C++；不用 `pya.Plugin`（那是画布鼠标工具） |
| ② 会话 | ACP v1 JSON-RPC stdio | `initialize` → `session/new` → `session/prompt`；渲染 `session/update` 与 `session/request_permission` | 不做多 Agent 编排、不做 ACP v2 |
| ③ 模型 | 子进程 | 默认离线 `stub_acp.py`；可选 `agy acp --stdio` | 不把 API key 写进插件；不在 pya 里跑推理 |
| ④ 版图 | klink 0.7.0 | hello / layout.info / view.zoom_fit / view.highlight | 不重写 klink；不默认把多边形坐标送进 prompt；不发明客户 PDK；不改 `00_new.gds` 原文件 |

## 为什么不是只做 MCP

MCP 已经能让外面的对话框驱动 klink。本仓库补的是**宿主**：对话发生在版图师正在用的窗口里，授权发生在图旁边，后端可换。两边互补：agy 仍可通过 MCP 调 klink。

## 端到端接受标准（初版）

1. 打开 KLayout 编辑模式后，右侧出现 Agent Channel。
2. 连接「本地 stub」，输入一句中文，侧栏出现 Agent 回复。
3. 输入「查询当前版图」或「高亮当前视口」，侧栏出现允许/拒绝；点允许后 klink 执行。
4. 「高亮」只画视口覆盖层，不写入 GDS；约 12 秒消失。
5. 点拒绝则版图不变。

## 本机后端

- `agy.exe acp --stdio` 已在 `%LOCALAPPDATA%\agy\bin\`。需要 Google 登录时，在终端跑 `agy acp --login`。
- 本机 PATH 上没有 `grok` / `codex`。Codex 以后用 `@agentclientprotocol/codex-acp` 换同一插座。
- GitLab `agent-for-klayout` 在 2026-12-02 探测为 HTTP 502，源码先落在本机仓库。
