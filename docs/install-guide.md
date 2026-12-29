# KLayout 安装 klink 和 Agent v5.1，并填上接口（外部团队图文指南）

> 这份指南给**还没装过的同事与外部试用团队**，从一台干净的 KLayout 开始。  
> **v5.1 快捷捷径**：Windows 用户解压仓库后可直接执行一条命令完成依赖（`klayout-klink` + `pillow`）、插件复制安装与编辑模式桌面快捷方式创建：
> ```powershell
> powershell -ExecutionPolicy Bypass -File .\install.ps1 -CreateShortcut
> ```
> Linux / macOS 工作站可执行 `./install.sh`。下面保留完整分步图文说明供核对界面与配置大模型接口。

要让 Agent 看图、规划并修改版图，需要先装 **klink**。它是 KLayout 里的一个轻量控制插件：Agent 不直接篡改 GDS 文件，而是把每一步操作交给 klink，由 klink 在你当前打开的 KLayout 画布上以可撤销事务执行。没装 klink 的话，右侧 Agent 栏虽然能打开，但无法与画布联动。**装 klink 不需要密钥。**

装好侧栏后，还需要填入你自己的大模型接口。**API 密钥只保存在你这台电脑本机的 `config.json` 中，不会写入仓库，也请不要发到群里或截屏泄露。**

安装全程不会修改 KLayout 本体：klink 与 Agent 都只挂载在你的用户目录 `%USERPROFILE%\KLayout\salt\` 下。

---

## 动手之前

- 电脑上已经装好 **KLayout（建议 0.28+，本指南基于 0.30.13）**。请用**编辑模式**打开（平时能画图改图的那种，快捷方式或命令行带 `-e`）。
- 需要 **Python 3.10 或更新版本**（建议 3.12）。安装 Python 时勾选 `Add python.exe to PATH`；装完后把已打开的 PowerShell 关掉重开，才能识别 `python`。
- Agent 仓库文件夹从第 4 步的地址下载，**保留整个文件夹**（同时包含 `plugin` 和 `install.ps1`），不要只拷走 `plugin`。klink 通过 pip 安装，不用手动拷。

---

## 第 1 步  先看没装时长什么样

用编辑模式打开 KLayout。看工具栏上 `(Default)` 的右边，再看窗口右侧区域：

![未安装插件的干净 KLayout 界面](install-guide/step01_clean_klayout.png)

红框两处都是空的：工具栏到 `(Default)` 为止，没有 `K` 加四位数字，没有 `SEND`，也没有 `Agent` 按钮；窗口右边也没有 Agent 侧栏。左边的 `Cells`、`Layers` 是 KLayout 自带的，不用管。

---

## 第 2 步  安装 klink

刚才的 KLayout 先不用关，到第 3 步再重开。按键盘上的 `Windows` 键，输入 `powershell` 回车，打开黑底终端窗口。

在里面依次输入下面两行（一行输完按一次回车）：

```powershell
python -m pip install klayout-klink
klink plugin install
```

![PowerShell 安装 klink](install-guide/step02_install_klink.png)

- 第一行看到 `Successfully installed klayout-klink-0.7.0`（或 `Requirement already satisfied` 表示已装过）即通过。
- 第二行看到 `Installed klink plugin 0.7.0 into ...\KLayout\salt\klink_plugin` 即装好（图里用户名仅为示例，你的电脑会显示你自己的用户名）。后续提示里的 `doctor` 命令不用跑。
- 如果第二行提示找不到 `klink`：把当前 PowerShell 窗口关掉，重新打开一个 PowerShell，只重跑 `klink plugin install` 即可。

---

## 第 3 步  重开 KLayout，确认 klink 已经在跑

关掉 KLayout，用**编辑模式（`-e`）**重新打开。看工具栏 `(Default)` 的右边：

![确认工具栏出现 K8765 与 SEND](install-guide/step03_klink_running.png)

红框里出现 **`K` 加四位数字**（单开通常为 `K8765`，多开窗口会自动顺延为 `K8766` 等）和 **`SEND`**，说明 klink 已经在正常监听。旁边的 `GFTGT`、`REC` 是 klink 自带按钮，这里不用点。`Agent` 按钮要到第 7 步才会出现。

---

## 第 4 步  下载并打开整个 Agent 文件夹

在浏览器中打开本项目 GitHub 仓库地址：

`https://github.com/songtaoluo007-maker/agent-for-klayout`

在页面右上角点绿色的 **Code（代码） → Download ZIP** 下载压缩包并解压（或直接执行 `git clone https://github.com/songtaoluo007-maker/agent-for-klayout.git`）。  
在资源管理器里打开解压后的根目录（通常叫 `agent-for-klayout-main` 或 `agent-for-klayout`），确保这一层**同时能看到 `plugin` 和 `install.ps1`**，不要点进 `plugin` 里面：

![打开包含 plugin 与 install.ps1 的仓库根目录](install-guide/step04_repo_folder.png)

`plugin` 留在原文件夹内不要单独拷走，下一步通过 `install.ps1` 自动联接到 KLayout 目录。

---

## 第 5 步  在当前文件夹里打开 PowerShell

点击资源管理器上方的**地址栏**（注意不要点最右边的搜索框），把里面的路径删掉，输入 `powershell` 后按回车：

![在资源管理器地址栏输入 powershell 回车](install-guide/step05_explorer_addressbar.png)

这样打开的 PowerShell 会自动停在当前仓库目录下，不会找不到安装脚本。

---

## 第 6 步  运行安装脚本

在第 5 步打开的 PowerShell 窗口里输入下面这一行并回车：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -CreateShortcut
```

> 说明：v5.1 起 `install.ps1` 会自动校验 Python 3.10+、自动补装 `klayout-klink` 与 `pillow`（供视觉巡检网格使用）、将 `plugin` **安全复制**到 `%USERPROFILE%\KLayout\salt\agent_for_klayout`（后续删掉原下载压缩包也不会掉插件；开发者如需软链模式可加 `-DevLink`，离线内网可加 `-SkipPip`），并自动在桌面生成带 `-e` 参数的 **「KLayout (编辑模式 - Agent)」** 快捷方式。

![运行 install.ps1 完成安装](install-guide/step06_run_install_ps1.png)

看到绿色 **`================ 安装完成 ================`**（旧版为 `linked ...`）即安装成功。

---

## 第 7 步  重开 KLayout，确认 v3 Agent 侧栏出现

关掉 KLayout，再次用**编辑模式（`-e`）**打开：

![重开 KLayout 出现 Agent 按钮与右侧 v3 侧栏](install-guide/step07_v3_agent_ready.png)

红框两处都已就位：
1. 工具栏最右侧多了 **`Agent`** 开关按钮（点击可随时显示或隐藏侧栏）；
2. 右侧整栏就是 **v3 垂直版图设计 Agent**：顶部显示连接状态、当前实时同步的版图与活动单元徽章（如 `未保存版图 · TOP` 或打开的 `xxx.gds · 00_Panel`），中间提供 4 个常用快捷入口，底部是支持 `Enter` 发送 / `Shift+Enter` 换行 / `Ctrl+V` 贴图的对话输入框。

> 刚装好、还没填接口密钥时，侧栏顶部可能显示未配置密钥或发消息时提示添加接口，这是正常的，接着完成第 8–10 步即可。

---

## 第 8 步  点底部的模型名称按钮

看输入框下面那一排控件，点击模型按钮（例如 `DeepSeek V4.1 Flash · 高 ▾`），**不要点最右边的蓝色「发送」**：

![点击输入框下方的模型名称按钮](install-guide/step08_click_model_pill.png)

---

## 第 9 步  点「+ 添加 OpenAI 兼容接口」

弹出的双栏菜单左边是模型列表，右边是思考强度（点任意空白处或按 `Esc` 均可随时收起菜单）。  
点击左下角的 **`+ 添加 OpenAI 兼容接口`**：

![在双栏模型菜单中点击添加自定义接口](install-guide/step09_model_picker_add_api.png)

---

## 第 10 步  填完四个空，点「保存并切换」

在弹出的窗口中填完四个输入框，然后点击右下角蓝色 **`保存并切换`**：

![填写自定义 OpenAI 兼容接口的四个字段并保存](install-guide/step10_add_api_dialog.png)

| 字段 | 填什么 |
|---|---|
| **显示名** | 起一个方便辨认的短名字，例如 `公司模型` 或 `DeepSeek` |
| **接口地址 (Base URL)** | OpenAI Chat Completions 兼容接口地址；如用 DeepSeek 官方填 `https://api.deepseek.com` |
| **模型名** | 接口提供方给出的模型 ID；如 DeepSeek 官方可填 `deepseek-flash` 或 `deepseek-chat` |
| **API 密钥** | 你自己的密钥（输入后自动显示为圆点，仅保存于本机 `%USERPROFILE%\KLayout\agent_channel\config.json`） |
| **启用思考强度** | 如果使用 DeepSeek 等支持思考链的模型就勾上；不确定可以先不勾，后续随时可改 |

点「保存并切换」后，侧栏顶部会变成绿点 **`● 已连接 · 你的模型名`**，现在就可以在 KLayout 中打开任意 `.gds` 版图开始自然语言对话与自主画图了！

---

## 首次体验与团队协作小贴士（v5.1 新能力）

- **第一步先点顶部「诊断」做 6 项一键体检**：
  - 自动检查 KLayout `-e` 编辑模式、`klink` 端口、Python/Pillow 依赖、大模型接口连通性与延迟、视觉巡检隐私策略及当前工艺文件；任何红灯项都会直接给出中文原因和一键复制修复命令。
  - 若试用中遇到异常，点诊断弹窗底部的 **「导出脱敏排障包 (.zip)」**（自动剔除 API Key、对话原文、用户名路径与版图坐标），发给维护团队即可快速定位。
- **组长配好一次，全组导入「团队工艺包」**：
  - 打开顶部 **「记忆」→「工艺与避坑」**，点击 **「扫描 .lyp/.drc」** 即可自动识别工程的工艺层表与规则；
  - 点 **「导出团队工艺包 (.zip)」** 发给同事，同事点击 **「导入团队工艺包 (.zip)」** 即可一键获得全组共用的层定义、避坑规范与工艺技能（绝不泄露密钥与个人记录）。
- **三种权限模式**（点击模型按钮右侧的权限胶囊切换，点空白处可收起）：
  - **`审批访问`（推荐首次使用）**：每次画图写入前，先在 KLayout 画布上用琥珀色框高亮预览拟写区域，弹出确认卡点击「允许本次 / 本轮同类均允许 / 拒绝」后才落笔。
  - **`完全本地访问`**：整轮自主完成「工艺感知 → 规划 → 建子单元参数化绘制/避障布线 → DRC 修复/开短路追踪/隔离层视觉巡检」，全程免中途弹窗。
  - **`安全访问`**：禁止出网搜索与外发视口截图，仅允许本机回环 Ollama 多模态离线审图，所有操作严格留在本地。
- **可逆、不覆盘**：所有写图改动默认只发生在 KLayout 内存画布中，**绝不擅自覆盖磁盘原 GDS**；每轮改图完成后底部会自动生成交付卡，支持一键 **`定位查看`** 与 **`撤回本轮 (N步)`**。
- **框选就地微操 & 参考文档导入**：在 KLayout 画布用鼠标框选图形后可直接对 Agent 说「把选中的焊盘提取成端口」或「检查这段连线通不通」；也可点击输入框左下角 **`+`** 或按 **`Ctrl+V`** 粘贴参考图。

---

## 常见问题排查

- **工具栏没有 `K8765` 和 `SEND`**  
  先核对第 2 步是否同时看到 `Successfully installed` 与 `Installed klink plugin`，并确认 KLayout 是以**编辑模式（`-e`）**重新打开的。如仍未出现，请把 PowerShell 完整输出发给维护者。
- **右侧没有出现 Agent 侧栏**  
  先确认第 6 步输出中出现了 `linked ... -> ...\plugin`，且 KLayout 已完全关闭并用编辑模式（`-e`）重开；如果工具栏有 `Agent` 按钮但右侧收起了，点一下工具栏上的 `Agent` 按钮即可展开。
