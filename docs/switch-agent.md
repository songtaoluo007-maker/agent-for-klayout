# 对话里切换 Agent（grain 0.2.1）

侧栏输入框上的**模型药丸**就是当前 Agent。点开是和输入框一样的白底圆角双栏：左边换子进程，右边选思考强度。换的是 ACP 后端，不是换配方循环。

## 怎么换

1. 点输入框左下角的模型药丸。
2. **左边选后端**：DeepSeek V4.1 Flash / 本地 stub / 千问（Ollama `qwen2.5vl:3b`） / Antigravity（`agy acp --stdio`） / 已添加的自定义接口。
3. **右边选思考强度**（关 / 低 / 高 / 最强）。只有该后端支持思考时才出现。DeepSeek 对应官方 `reasoning_effort` none / low / high / max。
4. 点选后侧栏会杀掉当前 ACP 子进程并接通新的。状态变成「已连接 · \<显示名\>」。
5. 同一张 GDS 的 `memory.json`（姓名等事实）和 `session.jsonl`（聊天）还在。换 Agent 不会清记忆。
6. **+ 添加接口**：填显示名、`base_url`、model、api_key（可选是否支持思考）。只写入本机 `%USERPROFILE%\KLayout\agent_channel\config.json` 的 `custom_apis`，不进 grain、不进 git。

无密钥或没网：选 **本地 stub**。胶囊和允许/拒绝卡仍可用，不走在线模型。

## 各后端前提

| 药丸上的名字 | 子进程 | 这台机器还要有 |
|---|---|---|
| DeepSeek V4.1 Flash | `deepseek_acp.py` → `https://api.deepseek.com`，模型 `deepseek-flash` | 本机 `DEEPSEEK_API_KEY` 或 `config.json` 的 `api_key`，能出网 |
| 本地 stub | `stub_acp.py` | 无。离线也能开侧栏 |
| 千问 本地 | `qwen_acp.py` → `http://127.0.0.1:11434` | Ollama 已 `serve`，模型 `qwen2.5vl:3b`。此卡必须 `num_gpu=0`（插件已固定） |
| Antigravity | `agy acp --stdio` | `%LOCALAPPDATA%\agy\bin\agy.exe`，已 `agy acp --login` |
| 自定义接口 | 仍走 `deepseek_acp.py`，换 `base_url` / model | 该接口自己的密钥，只写本机 `config.json` |

侧栏是 ACP 客户端，模型不嵌进 KLayout。PATH 上没有 `grok` / `codex` 时药丸里不会出现这两项。

## 配方模式不是换 Agent

| 控件 | 换的是什么 | 不换什么 |
|---|---|---|
| 模型药丸 | Agent 子进程（DeepSeek / 千问 / stub / agy / 自定义） | `loop_mode` |
| 配方模式 | 同一 DeepSeek 子进程里的循环：开 = `loop_mode=v2` 作业卡，关 = `loop_mode=v1` 扁平 21 工具 | 后端进程 |

千问 / stub / agy / 自定义默认关配方（`v1`），除非你打开配方模式。回退扁平循环也可以设环境变量 `AGENT_CHANNEL_LOOP=v1`。

要整份 grain 回到冻结的 0.1.26，用仓库外脚本 `switch-agent-grain.ps1 v1`（会关 KLayout 再开样例 GDS）。那是换插件版本，不是对话里换 Agent。

## 独立安装时怎么验证

另一台机器装好插件后：开编辑模式 → 侧栏自动接 DeepSeek → 点药丸能看到上表几项 → 选 stub 能发「查询当前版图」。密钥不要从这台机器拷 `config.json`。
