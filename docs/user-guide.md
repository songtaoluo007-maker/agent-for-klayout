# Agent Channel 使用文档（grain 0.2.1）

给每天开 KLayout 的版图师用。人留在画布上，右侧对话栏发中文；查图、缩放、高亮、写入都走已装的 klink，**写入必须在侧栏点允许**。插件不是模型，也不替代 MCP。grain 0.2.1 **不改** `SYSTEM` 字符串。不要把仓库里的 `00_new.gds` 当客户验收。冻结的 0.2.0 针仍可用 `switch-agent-grain.ps1 v2` 回切。

## 1. 安装

**可以独立安装。** 这是 salt 插件：不改 KLayout C++、不替换 `klayout_app.exe`、不上 salt 商店。另一台机器拷**整个仓库**（不要只拷 `plugin/`），跑 `install.ps1` 即可。对话里换 Agent 见 [switch-agent.md](switch-agent.md)。

### 独立安装前提条件

必须先有：

| 项 | 要求 |
|---|---|
| 操作系统 | 能跑 KLayout 编辑模式。本机是 Windows；`install.ps1` 用 `mklink /J`，需要能在 `%USERPROFILE%\KLayout\salt\` 建目录联接 |
| KLayout | **0.28 及以上**，编辑模式 `-e`。本机验证 0.30.13。Windows 一般是 `klayout_app.exe`，Linux/macOS 或旧安装可能是 `klayout`。低于 0.28 仍会开侧栏，只在控制台警告 |
| klink | salt 插件 **0.7.0**，TCP `127.0.0.1:8765` 已起来 |
| Python | 系统 **Python 3.12** + `klink` 客户端包（ACP 子进程用，不是 KLayout 自带的 3.11） |
| 安装源 | 整仓。GitLab 可通后从 `hk-llm/t4-research-projects/agent-for-klayout` 克隆；不通就整仓拷贝。不是 salt 商店 |

模型按需，至少备一种：

| 后端 | 前提 |
|---|---|
| DeepSeek（默认） | 那台机器自己的 `DEEPSEEK_API_KEY` 或 `%USERPROFILE%\KLayout\agent_channel\config.json` 的 `api_key`，能访问 `https://api.deepseek.com`。不要拷别人的密钥、不要写进仓库 |
| 本地 stub | 无额外前提。无密钥或没网时用它 |
| 千问 | Ollama 已 `serve`，模型 `qwen2.5vl:3b`。此卡必须 CPU `num_gpu=0`（插件已固定） |
| Antigravity | 本机 `agy.exe`，已 `agy acp --login` |

不要的：客户 PDK、改 `klayout_app.exe`、把本机 `config.json` 连密钥一起拷走。

拷整仓后，在仓库根：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
& "$env:APPDATA\KLayout\klayout_app.exe" -e
```

`install.ps1` 把 `plugin\` 结到 `%USERPROFILE%\KLayout\salt\agent_for_klayout`。Linux/macOS 把最后一行换成 `klayout -e`。

打开后：Cells / Layers / Layer Toolbox 在左；右侧整列是 **Agent**。工具栏有 Agent 按钮。面板可拖回。密钥只写那台机器自己的 `config.json`。

## 2. 第一次上手

1. 用编辑模式打开一张 GDS（本机样例是 `00_new.gds`）。
2. 侧栏自动接通 **DeepSeek V4.1 Flash**。无密钥时改「本地 stub」。
3. 空状态只有三句：查询版图 / 看全图 / 读工程。不在空状态摊一排写入配方。写入请直接打完整胶囊名（按已有单元放置 / 按现有阵列再放一排 / 按现有阵列再往西放一排 / 按现有阵列再往北放一排 / 按现有阵列再往南放一排 / 按现有阵列再往东放一排 / 复刻选中 / 画个方块 / 验收刚才）。选中、高亮、缩放到选中和撤销同样打字，不进空状态芯片。v2 **精确匹配**时不再问模型填卡：查询/看全图/读工程/当前选中/高亮视口/缩放到选中（以及「查询当前版图」「读一下当前工程源码」「适应全图」「当前选中了什么」「高亮当前视口」「缩放到当前选中」等别名）直接跑对应只读工具；「撤销 / 撤销两个 / 全部撤销」直接走 klink 撤销，不进模型，侧栏不说「已收下作业卡」，inspect/chat 作业卡不写入 `layout_cards.json`、不注入【本图作业卡】，旧 inspect/chat 卡不占 12 张上限；「按现有阵列再放一排」带 coupon 框往西侧空隙写，「按现有阵列再往西/北/南/东放一排」同样 1×4+coupon 往对应方向空隙写，「按已有单元放置」只放 1×4 阵列到西侧；「复刻选中」先读当前选中的子实例（阵列或单个）拷到西侧，没选中则停下；「画个方块」按视口中心 10µm 写入，不查实例表，自检只查未存盘 / 单元层数 / 是否写下矩形。预读取只回一行 parent/child/origin。带尾巴的句子仍走模型。精确匹配成功后不再跑配方提炼。**验收刚才不进模型**，重放上一轮写入自检快照（不是对着空版图再评一次）；没有快照时侧栏说「没有上一张作业卡可验收」。
4. 权限药丸旁边是 **配方模式**：开 = `loop_mode=v2`（内置 DeepSeek 默认开），关 = `loop_mode=v1` 扁平 21 工具循环。千问 / stub / agy / 自定义 OpenAI 兼容接口默认关，除非你打开配方模式。
5. **完全本地访问**下：查图、看全图、高亮、选中、读工程、撤销会直接跑；**视口截图、上网、所有写入**仍要点允许。
6. 审批访问：每次工具都出允许/拒绝卡。
7. 安全访问：拒绝出网和把画面送出本机。

输入框：Enter 发送，Shift+Enter 换行。支持 Ctrl+V / 拖入 /「+」导入图片或文本（GDS 和可执行文件拒绝）。点模型药丸打开双栏：左选后端，右选思考强度（关/低/高/最强，对应 DeepSeek `reasoning_effort`）。「+ 添加接口」可接其它 OpenAI 兼容 Chat Completions，密钥只写本机。

## 3. 推荐说法

| 你想做的 | 可以说 |
|---|---|
| 认图 | 查询当前版图 |
| 看全图 | 看全图 / 适应全图 |
| 看选中 | 当前选中 / 当前选中了什么 |
| 缩放到选中 | 缩放到选中 / 缩放到当前选中 |
| 高亮视口 | 高亮视口 / 高亮当前视口 |
| 描述视口 | 当前画布里是什么（精确匹配：先截图许可，再 1 轮描述；带尾巴的句子仍进模型） |
| 画方块 | 画个方块 / 在当前视口中心画一个 10 微米的方块到 2/0 |
| 画多边形 | 画多边形 0,0 30,0 15,25 到 2/0（≥3 个 µm 顶点才 0 轮模型，仍要点允许；不要只说「画多边形」） |
| 拷已有单元 | 把 ESD_CT_Pad_33 按现有 190 µm 列距放到左侧空地（点名单元 + 列距才 0 轮模型；左侧/西侧/北侧/南侧/东侧/右侧空地都可以；列距必须和现场一致） |
| 西侧再放一排 | 按现有阵列再放一排 / 按现有阵列再往西放一排 |
| 往北再放一排 | 按现有阵列再往北放一排 |
| 往南再放一排 | 按现有阵列再往南放一排 |
| 往东再放一排 | 按现有阵列再往东放一排 |
| 复刻选中 | 先在画布选中子实例，再点「复刻选中」 |
| 验收刚才 | 验收刚才（不进模型，重放上一轮自检快照） |
| 撤销 | 撤销 / 撤销两个 / 全部撤销 |
| 存盘 | 保存版图（精确匹配 0 轮模型，仍要点允许；默认不存盘） |

空状态不放写入胶囊。西侧/北侧/南侧/东侧/放置/复刻请直接打完整胶囊名。选中、高亮、缩放到选中、撤销同样打字，不进空状态芯片。

复刻优先 `insert_instance` 拷已有单元，不要让它用几个大矩形冒充焊盘。

## 4. 写入与撤销

- 矩形 / 多边形 / 放置单元 / 平移：允许后写入**当前打开的版图**，默认可撤销，**默认不存盘**。
- 关掉 KLayout 且不保存，磁盘上的 GDS 不变。
- 本轮多个写入通常第一次允许后合并执行。
- v2 热路径：作业卡填好后控制环自己 `insert_instance`，已展开的辅助框再一次 `insert_boxes`（撤销 2 步）。精确匹配的写入胶囊可以 0 轮模型。不再让模型空转 Inspect，也不再连发 `insert_box`。带 ≥3 个显式顶点的「画多边形 …」走 `insert_polygon` 0 轮模型，不进作业卡、不用 `box_written`；只说「画多边形」仍进模型。「把 单元 按现有 N µm 列距放到左侧/北侧/南侧/东侧空地」点名 child 和方向，现场列距对不上就中止，不会改 pitch。手绘单个矩形仍走原来的工具；没有辅助框时不会冲掉模型给的 `bbox_um`。
- 不要发明客户 PDK。没有规格的「画完整项目」应被拒绝。

## 5. 记忆与新对话

记忆按「本机用户 + 当前 GDS 绝对路径」隔离，目录 `%USERPROFILE%\KLayout\agent_channel\projects\`。

- 「新对话」清空 `session.jsonl`（聊天），保留 `memory.json` 事实（例如姓名）。
- DeepSeek 官方上下文缓存不是持久记忆。

## 6. 对话里切换 Agent

完整步骤、各后端前提、以及「配方模式不是换 Agent」见 **[switch-agent.md](switch-agent.md)**。

侧栏输入框上的**模型药丸**是当前 Agent。点开双栏：左边换子进程（DeepSeek / stub / 千问 / Antigravity / 自定义），右边选思考强度。点选后重连 ACP 子进程；同一张 GDS 的记忆还在。无密钥选 **本地 stub**。

**配方模式不是换 Agent。** 它只改同一 DeepSeek 子进程的 `loop_mode`（v2 作业卡 / v1 扁平 21 工具）。

## 7. 回退到 v1

grain 0.2.1 内置 DeepSeek 默认走 v2 配方循环。要扁平 21 工具 loop：

- 关掉侧栏 **配方模式**（写入 `config.json` 的 `loop_mode=v1`），或
- 环境变量 `AGENT_CHANNEL_LOOP=v1`

不开放 `cell.create` / `insert_text` / `insert_many` / `exec.python`。连续多轮打到工具轮次上限时，侧栏会提示可关配方模式。
