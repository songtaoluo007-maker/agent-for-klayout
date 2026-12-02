# Agent Channel for KLayout

KLayout 内置对话栏（ACP 客户端）。版图师留在画布上，用中文让 AI 辅助查询或指示版图；工具调用必须在侧栏点允许后，才交给已安装的 **klink** 执行。

这不是一个模型，也不是 MCP 的替代品。MCP 仍可给外面的 Agent 用。本插件换的是宿主：对话和授权发生在 KLayout 里。

## 本机要求

- KLayout 0.30.13（`klayout_app.exe`）
- klink 0.7.0 salt 插件（`127.0.0.1:8765`）
- 系统 Python 3.12 + `klink` 客户端包（stub / MCP 子进程用）
- 可选：本机 `agy`（Antigravity ACP）

## 安装

在仓库根目录：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

会把 `plugin\` 结到 `%USERPROFILE%\KLayout\salt\agent_for_klayout`。然后用**编辑模式**打开 KLayout：

```powershell
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

右侧应出现 **Agent Channel**。工具栏有 **Agent** 按钮。

## 初版怎么试

1. 后端选「本地 stub（离线初版）」→ 连接。
2. 输入「你好」→ 侧栏应有中文回复。
3. 打开一张版图，输入「查询当前版图」→ 点 **允许这次** → 看到单元名和图层数，没有多边形坐标。
4. 输入「高亮当前视口」→ 允许后画布出现临时框，不写进 GDS。

「agy acp」需要本机已登录 Antigravity。插件会在 `session/new` 里把 `klink_mcp.py` 交给 agy。

## 仓库布局

```
plugin/          salt 插件（autorun .lym + QDockWidget ACP 客户端）
plugin/python/stub_acp.py    离线 ACP Agent
plugin/python/klink_mcp.py   给 agy 用的 klink MCP（只暴露 hello/info/zoom/highlight）
docs/architecture.md
docs/agent-channel-concept.html
```

## 边界

- 不改 KLayout C++。
- 不把 `pya.Plugin` 当成聊天窗。
- 不重写 klink。
- 初版不删除图形、不跑任意 `exec`、不发明客户 PDK。
- 老师的 GitLab `http://10.120.105.214:3699/hk-llm/t4-research-projects/agent-for-klayout` 可通后再推。
