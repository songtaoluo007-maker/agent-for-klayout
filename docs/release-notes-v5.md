# KLayout Vertical Agent v5.0（grain 0.5.0）版本更新说明

> **版本定位**：**工艺真知 · 意图布线 · DRC 坐标级自动修复与视觉批评闭环**  
> **适用宿主**：KLayout 0.28+ 编辑模式（实机验证 `0.30.13`）+ `klink 0.7.0` + 系统 Python 3.12  
> **核心目标**：在不重复造轮子、不破坏前缀 KV-Cache、不牺牲安全底线的前提下，打通从**真实工艺文件解析（`.lyp/.lyt/.drc`）→ 避障/多层/等长自动布线 → `.lyrdb` 坐标级 DRC 自动修复与局部验证回溯 → 隔离层双模型视觉巡检**的完整版图工程闭环，并全面经过 KLayout `0.30.13` 真机实操打磨与回归验收。

---

## 一、v4 → v5 核心能力跃迁一览

| 维度 | v4（`0.4.0`） | v5（`0.5.0`） |
|---|---|---|
| **工艺与层定义认知** | 仅靠 `dbu` + 图层号自动指纹，需设计师口述层名与规则 | **真实工艺自动感知（`tech_ingest`）**：自动融合 KLayout 活窗口图层与工程根/白名单工艺子目录（`tech/pdk/drc/rules/lyp` 等）的 `.lyt/.lyp/.drc`，自动命名工艺档，构建兼容 `klink.process_stack.StackSpec` 的档案并写入 `Tech` 域记忆，后续工具直接支持 `M1`/`VIA1` 等物理层名 |
| **布线与扇出能力** | 仅支持基础矩形/路径与静态总线绘制 | **意图驱动统一布线层（`route_auto` + `port_anchor_manage`）**：直接编排本机 `klink.routing` 引擎群，支持单层避障、走廊锚点、**从 KLayout 选区一键提取端口（`mark_ports_from_selection`）**、多端 Steiner 树、多层过孔跨障与**严格无交叉河道等长扇出（`max_skew = 0.002 µm`）**，附带碰撞/重叠后验审计 |
| **DRC 检出与加速** | `drc_run` 仅做基础脚本执行（存在漏传 `$output_rdb` 假阳性暗坑） | **根治 `$output_rdb` 假阳性 + 原生局部 `clip()` 加速**：强制落盘 `.lyrdb`、显式拦截 Ruby 异常；零依赖 XML 解析器同时支持对称（`\|`）与非对称（`/`）`edge-pair`、欧氏实测距离与单位法向量；支持 `clip_bbox_um` 局部高速复查并在时间线展示 **DRC 违例簇交互卡** |
| **DRC 自动修错** | 依赖人工看报错坐标或 LLM 盲猜改图 | **DRC-Aid / EvoDRC 风格有界修复闭环（`drc_repair_plan` + `drc_apply_fix`）**：确定性生成 2–4 个网格吸附合法候选动作；线宽/包边采用**原位单矩形净替换**不叠补丁；内置 **Cell-First 子单元层次保护**；局部复跑 DRC 未净收敛自动 `edit.undo` 回滚并防循环；成功经验沉淀进 `Tech` 域记忆 |
| **视觉巡检与隐私** | 仅支持原图全层截图，存在多图层色盲与下采样模糊 | **混合神经符号双模型视觉批评家（`visual_inspect`）**：临时独显关键 2–4 层（保活 `.lyp` `-1/-1` 分组头、`try...finally` 100% 恢复原开关）+ 本地 Pillow 叠加 `A1–D4` Set-of-Mark 网格、右下角微米视口坐标与图层色卡图例；抽屉动态列出多模态模型（过滤纯文本），**安全模式仅允许本机回环 Ollama/VLM 且不外传截图** |
| **工具表与领域技能** | 29 个工具、3 套内置领域技能 | **35 个注册垂直工具**（通过 `llm_exposed` 去重收口，向主模型精简暴露 **34** 个、`klink_mcp.py` 导出 **29** 个 MCP 工具）+ 新增 **`display_panel`** 显示面板垂直技能包 |

---

## 二、总体架构与工程闭环

```mermaid
flowchart TD
    User["设计师自然语言 / 选区 / 标尺"] --> Harness["AgentHarness v5 (单一自主 ReAct 主环)"]

    subgraph P1["支柱一：真实工艺感知 (tech_ingest)"]
        LypLyt["XML 解析 (.lyp / .lyt / 活窗口层表)"]
        DrcParse["保守字面量抽取 (.drc / .lydrc)"]
        Stack["TechStackProfile (兼容 klink.process_stack.StackSpec)"]
        LypLyt --> Stack
        DrcParse --> Stack
    end

    subgraph P2["支柱二：意图驱动自动布线 (route.py)"]
        Ports["port_anchor_manage (选区提端口 / 走廊锚点 / 标尺量距)"]
        Router["route_auto (tapered / damped / steiner / multilayer / 无交叉等长河道)"]
        Audit["后验审计 (碰撞=0 / 重叠=0 / 长度偏差校验)"]
        Ports --> Router --> Audit
    end

    subgraph P3["支柱三：DRC 坐标级自动修复与视觉批评闭环"]
        DrcRun["drc_run (强制 $output_rdb 落盘 + clip() 局部窗口)"]
        Rdb["rdb_parser (.lyrdb XML 对称/非对称 edge-pair + 空间聚簇)"]
        Card["时间线 DRC 违例簇交互卡 (一键定位 / 自动修复)"]
        Repair["drc_repair_plan & drc_apply_fix (原位净替换 / 子单元保护 / 失败回滚)"]
        Vision["visual_inspect (隔离层保活分组头 + A1-D4 网格 + 独立 Vision Critic)"]
        DrcRun --> Rdb --> Card
        Rdb --> Repair --> DrcRun
        Vision --> Harness
    end

    Mem["v4.0 三域玻璃盒记忆 (Global / Tech / Project) + 异步 Reflector"]

    Harness <--> P1
    Harness <--> P2
    Harness <--> P3
    Stack -->|"自动建档与工艺命名"| Mem
    Repair -->|"收敛修复经验沉淀 (EvoDRC)"| Mem
    Mem -->|"按工艺指纹零串台召回"| Harness
```

---

## 三、核心新特性实机图文详解（KLayout `0.30.13` 真机实测）

### 1. 意图驱动避障布线、走廊锚点与隔离层视觉巡检（`route_auto` + `visual_inspect`）

不从零手写玩具布线器，而是通过 `port_anchor_manage` 与 `route_auto` 统一编排本机已安装的 `klink.routing` 成熟后端，并结合混合神经符号视觉预处理管线：

- **选区一键提端口 & 走廊约束**：在 KLayout 选中一组焊盘即可通过 `mark_ports_from_selection` 自动按朝向批量生成内侧端口；通过 `mark_anchor` 指定必经走廊点（如图中 `klink_anchor.A0`），用 `measure_gap` 自动调用 KLayout 原生标尺量取可见层最近边间隙（图中自动量测 `40 µm`）。
- **避障路由与后验审计**：强制传入障碍层（`obstacle_layers`）或由工艺栈自动补全同层/禁止区，执行完后逐组核查 `obstacle_hit_count` 与同层重叠，绝不静默返回穿墙线。
- **专治 VLM 看版图盲区的视觉预处理（`visual_inspect`）**：截图前自动隔离只显示本次相关的 2–4 层（并主动保活 `.lyp` `-1/-1` 虚拟分组头防黑屏，`try...finally` 确保 100% 还原用户原有图层开关），再由本地 Pillow 无损叠加 **Set-of-Mark `A1–D4` 网格**、**右下角微米视口坐标条（完全避让 KLayout 左下角原生比例尺）**、**自适应宽度的右上角层色图例**与目标高亮框。

![KLayout 实机避障布线与隔离层 A1-D4 网格视觉巡检](./release-notes-v5/01_route_obstacle_avoid.png)

---

### 2. 严格无交叉河道拓扑与等长扇出束线（`fanout_bundle` + `length_match`）

针对显示面板 Fanout、硅光阵列与高频差分/总线等长需求，`route_auto(strategy="fanout_bundle", length_match=True)` 优先对接 `klink` 内置的 `gdsfactory` 河道与 `path_length_match` 后端；**当外部团队本机未安装 `gdsfactory` 时，平滑降级至 v5.0 深度打磨的纯 Python 确定性河道等长引擎**：

- **单调无交叉河道分配（River Routing）**：依据源/目标端顺序单调分配错开转折横坐标，从几何拓扑上保证 0 线交叉。
- **独占半间距多折手风琴等长绕线**：每条待补偿走线仅在自身独占半间距走廊内生成多折曼哈顿蛇形补偿，不侵占相邻线间距。
- **KLayout `0.30.13` 实机验收**：4 线非均匀扇出实测最终线长完全收敛，最大长度偏差 **`max_skew = 0.002 µm`**，**0 交叉、0 重叠、0 DRC 违例**。

![KLayout 实机 4 线无交叉河道等长扇出（max_skew = 0.002 µm）](./release-notes-v5/02_fanout_length_match.png)

---

### 3. `.lyrdb` 坐标级 DRC 检出、时间线交互卡片与有界自动修复闭环

#### 3.1 根治假阳性 + 时间线 DRC 违例簇交互卡
v5.0 彻底修复了 `drc_run` 漏传 `$output_rdb` 可能导致违例静默漏报的暗坑，并通过零依赖 `rdb_parser.py` 同时精确解析 KLayout `.lyrdb` 的对称（`|`，如 `width`/`space`）与非对称（`/`，如 `enclosing`/`separation`）`edge-pair`，计算出精确欧氏实测值、缺失量 `deficit_um` 与单位法向量 `normal_vec`。

当全片 `drc_run` 检出违例时，画布自动红框高亮违例坐标，侧栏时间线同步渲染响应式 **DRC 违例簇交互卡片**：每个违例簇清晰列出规则 ID、图层与实测 `<` 要求值，提供紧凑 **「定位」** 按钮一键缩放居中聚焦画布，并提供主蓝色 **「一键尝试自动修复」** 入口。

![KLayout 侧栏时间线 DRC 违例簇交互卡片](./release-notes-v5/08_ui_drc_cluster_card.png)

#### 3.2 实机三组合违例全自动闭环修复对比（Before vs After）
摒弃“让 LLM 裸算坐标改图”，`drc_repair_plan` + `drc_apply_fix` 借鉴 `DRC-Aid` 与 `EvoDRC` 思想，在真实 KLayout `0.30.13` 组合违例场景（同时包含 `M1_S` 间距不足、`M1_W` 线宽不足、`V1_ENC` 过孔欠包边共 **3 处违例**）中完成端到端全自动闭环：

1. **原位单矩形净替换**：针对 `M1_W`（线宽不足）和 `V1_ENC`（过孔欠包边），先用 `shape.delete(dry_run=True)` 核验精确命中单个原矩形，再在双步事务内删旧补新，产出几何完全整洁的单一矩形，**绝不堆叠双层补丁或留出难看“耳朵”**；
2. **最近邻匹配 & Cell-First 子单元保护**：`M1_S`（间距不足）按 `_bbox_distance` 精确锁定最近邻两图形沿法向量推开；若违例位于子单元实例内部，严格拒绝在顶层硬打补丁；
3. **局部 `clip()` 高速复核 & 失败自动回滚**：每步修复默认按违例簇窗口注入 KLayout 原生 `clip(...)` 做前后同口径局部 DRC 复查（不拖慢大版图、不覆盖主 DRC 脚本）；若违例未严格净减少则自动 `edit.undo` 回滚并加入防循环黑名单。

实机结果：违例数 **`3 → 2 → 1 → 0`** 全部归零，修复后 M1 层最终图形数**严格为 4 块整洁单矩形**，且自动清除过期高亮！

**修复前（3 处组合违例：`M1_S` / `M1_W` / `V1_ENC`，画布红框标出）：**

![DRC 自动修复前：检出 M1_S / M1_W / V1_ENC 三处违例](./release-notes-v5/03_drc_before_repair.png)

**修复后（3 步闭环全部归零，M1 保持 4 块净单矩形，零重叠补丁）：**

![DRC 自动修复后：3→2→1→0 全部归零，原位单矩形净替换](./release-notes-v5/04_drc_after_repair.png)

---

### 4. 记忆抽屉升级：真实工艺自动感知与动态 Vision Critic 隐私路由

#### 4.1 Tab 2「工艺与避坑」：自动发现工程工艺文件与 `.lyt` 自动命名
在严格保持 v3/v4 对 `Downloads` / `Desktop` / 杂项目录零越权过滤底线的前提下，对独立工程目录支持自动发现根目录与白名单工艺子目录（`tech` / `pdk` / `drc` / `rules` / `lyp` 等）的 `.lyt` / `.lyp` / `.drc` 文件及 KLayout 全局工艺目录：

- 从 `.lyt` 自动提取并命名当前工艺档（如图中自动识别为 **`V5LiveDemoTech (4 层 · dbu=0.001)`**）；
- 解析 `.lyp` 递归分组与物理层名（自动过滤 `-1/-1` 虚拟分组头），保守抽取 `.drc` 显式字面量规则（动态 Ruby 循环诚实计入未解析计数，绝不胡猜数值）；
- 提供 **「重新扫描 .lyp / .drc 工艺文件」** 按钮，随时一键刷新层表与规则卡片。

![记忆抽屉 Tab 2：自动解析 demo_tech.lyt / demo_tech.lyp / drc/demo_rules.drc 工艺摘要](./release-notes-v5/05_ui_drawer_tech_tab.png)

#### 4.2 Tab 4「硬盘与隐私治理」：动态 Vision Critic 多模态配置与安全模式硬隔离
抽屉新增 **「视觉巡检批评家（Vision Critic）」** 独立配置栏，动态汇总本机 Ollama 与用户已配置的 OpenAI 兼容多模态接口，并**自动过滤纯文本模型**（如 `deepseek-chat` / `deepseek-reasoner`），避免误配报错：

- 下拉列表明确标注每个候选的隐私边界：**`本地离线 · 安全模式可用`** vs **`需出网 · 安全模式禁用`**；
- 支持「主推理走高性价比文本模型（如 DeepSeek），视觉巡检走独立本地 Ollama `qwen2.5vl`」的双模型混编；
- **安全模式铁律**：当权限处于 `安全访问` 时，云端视觉模型被硬性拦截，仅允许访问本机回环（`127.0.0.1` / `localhost`）视觉服务，且 `image_data_url` 不会回传给云端主模型，确保涉密版图截图零外泄。

![记忆抽屉 Tab 4：硬盘空间治理与动态 Vision Critic 多模态配置](./release-notes-v5/06_ui_drawer_storage_tab.png)

---

## 四、实机体验打磨与全量质量验收汇总

本次 v5.0 并非仅凭离线单测交付，而是在真实 **KLayout `0.30.13 -e` + `klink 0.7.0`** 环境下以一线设计师视角完整走通全流程，现场捕获并彻底修复了 **16 项真机兼容与算法边界问题**（包括 `klink` 真实 RPC 参数对齐、`.lyrdb` 非对称 `/` `edge-pair` 法向修正、`.lyp` `-1/-1` 分组头独显保活、`markdown.py` 中文行内代码占位符防截断、无交叉河道等长绕线、原位净替换与局部 `clip()` DRC 等）。

| 验收维度 | 实测结果 |
|---|---|
| **静态编译检查** (`python -m compileall -q plugin/python`) | **0 错误，全部通过** |
| **全量自动化测试** (`pytest -q tests`) | **91 / 91 全部通过**（覆盖 v3/v4/v5 核心、工艺解析、避障/等长布线、局部 `clip()` DRC、原位替换、子单元保护、跨工艺零串台、安全模式防外泄与 Qt QSS 静态守门） |
| **KLayout `0.30.13` 真机全链路实操** | **100% 实机通过**（避障绕障 + 选区提端口 + 4 线 `0.002 µm` 等长扇出 + 3 违例组合 DRC 闭环归零 + 4 净矩形验收 + 隔离层视觉预处理 + 记忆抽屉与时间线交互卡片） |
| **工具表与 MCP 一致性** | 注册 **35** 个垂直工具 / 向主模型精简暴露 **34** 个（隐藏冗余旧 `port_anchor_mark`）/ `klink_mcp.py` v0.5.0 动态导出 **29** 个 MCP 工具 |
| **工程与安全底线** | 零 `exec.python`/终端执行、零编造 PDK 数值、默认零自动存盘、安全模式零外网发图与零云端反思、仓库零密钥残留 |
