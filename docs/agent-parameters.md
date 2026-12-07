# Agent 各项参数（grain 0.2.1）

密钥、记忆、自定义接口只在本机 `%USERPROFILE%\KLayout\agent_channel\`，不进 git。

## 宿主

| 参数 | 值 |
|---|---|
| salt 名 | `agent_for_klayout` |
| grain | **0.2.1** |
| 宿主 | KLayout 0.28+ 编辑模式（本机验证 0.30.13；低于 0.28 只警告不拒绝） |
| 侧栏 | `QDockWidget` ACP client |
| 协议 | ACP v1：`initialize` → `session/new` → `session/prompt` |
| 版图通道 | klink 0.7.0。第一扇 `127.0.0.1:8765`，再开一扇用下一个空端口；侧栏只连自己这扇 |
| 聊天气泡字体 | Microsoft YaHei UI，16 px（PreferAntialias + PreferNoHinting） |
| 等宽 | Cascadia Code |
| 输入框 | 约 60 px；Enter 发送 |

## 后端

| id | 显示名 | 进程 | 模型 / 说明 |
|---|---|---|---|
| `deepseek` | DeepSeek V4.1 Flash | `deepseek_acp.py` | API `deepseek-flash`，`https://api.deepseek.com/chat/completions` |
| `stub` | 本地 stub | `stub_acp.py` | 离线关键词 |
| `qwen` | 千问 qwen2.5vl:3b | `qwen_acp.py` | Ollama `http://127.0.0.1:11434`，`num_gpu=0`，`num_ctx=8192`，`temperature=0.3`，`num_predict=400` |
| `agy` | Antigravity | `agy acp --stdio` | 经 MCP 暴露只读 klink |
| `custom_*` | 用户添加 | 复用 `deepseek_acp.py` | OpenAI 兼容 Chat Completions |

出站 HTTP 走本机代理 `http://127.0.0.1:7897`（若已设）；`NO_PROXY=localhost,127.0.0.1`。

## DeepSeek 推理

| 侧栏 | `reasoning_effort` | `max_tokens` |
|---|---|---|
| 关 | 无（thinking disabled） | 800 |
| 低 | `low` | 1600 |
| 高 | `high` | 3200 |
| 最强 | `max` | 8000 |

- 请求超时：`DEEPSEEK_TIMEOUT` 默认 120 s
- 工具循环：v1 最多 **24** 轮；v2 热路径全局顶 **8** 轮。最多 **64** 次写入
- `loop_mode`：`AGENT_CHANNEL_LOOP` → `config.json` → 内置 DeepSeek 默认 **v2**，Qwen / stub / agy / `custom_*` 默认 **v1**。关配方模式或 `AGENT_CHANNEL_LOOP=v1` 回退扁平 21 工具。`SYSTEM` 零字节改动
- 本轮第一次写入允许后，后续插入合并执行
- 流式 `stream_options.include_usage=true`；回合底栏 `HH:MM · 用时 · N token`

## 工具表（DeepSeek）

`layout_info` `viewport` `screenshot` `selection_get` `zoom_fit` `zoom_selection` `zoom_box` `highlight_box` `cell_list` `instance_query` `shape_summary` `select_box` `insert_box` `insert_polygon` `insert_instance` `transform_shapes` `transform_instances` `undo` `save_gds` `read_project` `web_search`

写入 kind：`draw_box` `draw_polygon` `save_gds` `instance_write` `transform` → 永远 ASK。

撤销：中文数量；「全部撤销」上限 20；同名 undo 栈看 `has_undo`，不看前后快照相等。

## 记忆

| 项 | 值 |
|---|---|
| 根目录 | `%USERPROFILE%\KLayout\agent_channel` 或 `AGENT_CHANNEL_HOME` |
| 隔离键 | 用户 + GDS 绝对路径哈希 |
| 会话 | `session.jsonl` |
| 事实 | `memory.json` |
| 千问窗口 | 系统提示 + 最近 16 条 |

## 环境变量（调试，不要写密钥进仓库）

`AGENT_CHANNEL_PYTHON` `AGENT_CHANNEL_AGY` `AGENT_CHANNEL_EFFORT` `AGENT_CHANNEL_LOOP` `AGENT_CHANNEL_API_PROFILE` `AGENT_CHANNEL_FAKE_TOOLS` `AGENT_CHANNEL_DEEPSEEK_FAKE` `AGENT_CHANNEL_QWEN_FAKE` `AGENT_CHANNEL_WEB_FAKE` `DEEPSEEK_API_KEY` `DEEPSEEK_TIMEOUT`
