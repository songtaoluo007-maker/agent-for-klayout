# Agent Channel for KLayout · v0.5.3 第三轮独立红队复验

[项目首页](../README.md) · [v0.5.3 整改说明](red-team-remediation-v0.5.3.md) · [v0.5.2 独立复验](red-team-retest-v0.5.2.md) · [v0.5.2 整改说明](red-team-remediation-v0.5.2.md) · [V1 至 v0.5.1 历史基线](red-team-review-v0.5.1.md)

> **受测版本**　[v0.5.3 · `344e114`](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/344e114721238cfb9d2721197f260897fc2d323c)　对照版本为 v0.5.2（`459c4ba`）。以下结论仅适用于受测提交。

**上轮 6 组问题的原场景均已达到预期。建议优先修复未保存文档之间共用 DRC 报告的问题。** 两份版图的聊天记录能独立恢复，但切到没有间距违规的 B 后，仍出现了 A 的 3 个修复候选。检查 B 再回到 A，A 的候选又消失了。本次只生成计划，未执行修复。

在修正之前，建议切换未保存版图后，先在当前文档重跑设计规则检查（DRC），核对单元和违规位置，再决定是否应用修复。若撤销栈无法确认操作归属，优先取消强制撤回。

[测试结果](#测试结果) · [上轮六组整改](#上轮六组整改) · [三项待跟进问题](#三项待跟进问题) · [原生验证](#原生验证) · [复验边界](#复验边界)

## 测试结果

| 测试集 | 通过 / 总数 | 如何解读 |
|---|---:|---|
| v0.5.3 仓库测试 | **147 / 147** | 本地通过。受测提交的 [CI 15](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52529133614) 和 [CI 16](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52529133809) 均通过 |
| v0.5.1 原始验收 | **68 / 73** | 原样运行。4 个旧撤回模拟接口中断，1 个空回读用例沿用了旧的通过条件 |
| v0.5.2 补测 | **21 / 25** | 原样运行。4 个未保存文档用例缺少新版辅助函数 |
| 本轮新增组合测试 | **24 / 29** | 切签与 DRC 4/6，改图与复查 6/6，摘要判断 7/9，撤回 7/8。5 个未通过用例对应下文 3 项问题 |
| 单独适配旧文档测试 | **5 / 5** | 只补入新辅助函数，保留旧断言。含 1 个有路径的对照，未计入新增 29 项 |

**上轮未通过的 8 项如何变化**　6 项原样通过，另 2 项未保存文档测试在补齐依赖后通过，并由原生标签页验证。上轮已通过的另外 2 项也受同一依赖影响。各测试集有重叠，原始计数与适配结果分别保留。

- **撤回接口**　旧模拟函数不接受 `turn_id`，4 项都在调用处中断。新版接口下另测最新卡、过期卡、手工编辑和零步回执。不能把旧接口中断计为产品断言通过。见 [dock.py L1602–1609](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_channel/dock.py#L1602-L1609)。
- **布线回读**　旧平行线模拟器记录写入，但查询始终返回空列表。旧断言要求 `passed`，新版给出 `incomplete` 和 `unverified`。下方另用真实图形验证了路径。见 [route.py L1298–1324](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/route.py#L1298-L1324)。
- **文档切换**　旧测试只提取单个函数，漏载 `_resolve_unsaved_doc_id`，导致读取未保存画布时提前失败。见 [dock.py L93–169](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_channel/dock.py#L93-L169)。

## 上轮六组整改

组号沿用 [12 组整改表](red-team-remediation-v0.5.2.md)。表中结论针对上轮具体场景，新增组合另行记录。

| 组 | 原场景 | 本轮观察 |
|---:|---|---|
| 1 | 撤销栈缺少事务标签 | 自动撤回暂停，默认取消。拒绝后撤销 0 步，未记负面反馈。强制确认后的归属见问题二 |
| 2 | DRC 失败后又写入，再做网格检查 | 一次或连续两次写入后，几何可单独通过，DRC 保留 `needs_recheck`，整轮显示 `incomplete`。复查仍有违规时整轮失败 |
| 5 | 空摘要误报零违规 | `{}` 和无总数的空分类均未通过。明确的整数 0 通过，1 不通过。其他异常输入见问题三 |
| 7 | 同一轮改图后沿用旧违规 | 填平 20 nm 缝隙后，在同轮或下一轮请求修复，都重新检查，违规由 1 变 0，旧候选消失 |
| 9 | 空回读或无关图形被认作写入成功 | 空回读显示未核实，无关图形判为不匹配。真实平行与绕障路径回读均核实通过 |
| 11 | 同名未保存文档共用聊天记录 | A 内切换 `TOP → SUB → TOP` 时标识稳定。B 也名为 `TOP`，切回各自文档时侧栏及后端记录匹配。DRC 缓存另见问题一 |

## 三项待跟进问题

### 一　未保存文档共用 DRC 报告

**优先处理。** 在同一个侧栏创建两份未保存的 `TOP`。A 在 `3/0` 层有两个矩形，相距 20 nm，规则要求至少 30 nm。B 用一整个矩形填满同样的范围。KLayout 原生 `Region.space_check` 分别量出 1 处和 0 处违规。两个文档标识、两个项目标识均彼此不同。

| 顺序 | 操作 | 实际结果 | 正确的文档归属应表现为 |
|---:|---|---|---|
| 1 | A 运行 DRC | 1 处违规 | A 可以据此生成计划 |
| 2 | 切到 B，直接请求修复计划 | **3 个候选**，未对 B 调用 DRC | 请求先检查 B，或自动检查 B 后给出 0 个候选 |
| 3 | B 运行 DRC | 0 处违规 | 只更新 B 的结果 |
| 4 | 切回 A，再请求计划 | **0 个候选**，未复查 A | 恢复 A 的有效结果或复查 A，仍应识别原违规 |

在独立的服务端模拟对照中，使用不同文件路径后，B 收到 0 个候选，切回 A 恢复 3 个。只在 A 连续操作也能复用报告。原生窗口复测用了真实标签页、文档同步和几何，DRC 服务由本地适配器提供测量值和合成报告。**观察到的是计划归属错误，未验证错误写入。**

**原因与验收**　空路径统一归为 `unsaved`。跨轮缓存和修订号都以路径为键，未把已区分的文档标识带入。建议用稳定的文档身份区分报告、脚本、修订号与修复历史，并在复用前比对当前单元、规则和版图修订。按上表双向切换，B 无来自 A 的候选，A 恢复正确结果后再关闭此项。

代码见 [session_store.py L35–43](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/session_store.py#L35-L43)、[harness.py L331–347](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/harness.py#L331-L347)、[harness.py L748–755](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/harness.py#L748-L755)、[drc_repair.py L455–470](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/drc_repair.py#L455-L470)。

### 二　强制撤回后，卡片仍可能标错操作

**只在用户明确确认后复现。** 模拟撤销栈依次包含 A、B、手工编辑。宿主没有给出事务标签，点击 B 时自动撤回先暂停。选择取消时三项都保留。选择强制执行后，实际弹出手工编辑，A、B 都还在。服务端返回 `stackVerified=false`，也没有写负面反馈，但服务端记录和侧栏均已把 B 标为撤回，侧栏文字为“已核实撤回本轮 1 步版图改动（手工确认强行执行）”。

原生 `pya.Manager` 按记录的步数重放，确认移除的是手工编辑。对话框与宿主回执使用模拟对象。该结果没有表明正常自动撤回会跳过确认。

**建议验收**　把“撤销了几步”和“这些步骤属于哪一轮”分开。归属未核实时只报告实际步数，保留 B 的待核对状态，避免自动重新启用更早的卡片。核实归属后才更新轮次记录。

代码见 [acp_server.py L733–780](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/acp_server.py#L733-L780)、[acp_server.py L782–808](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/acp_server.py#L782-L808)、[dock.py L1543–1563](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_channel/dock.py#L1543-L1563)。

### 三　仅有异常摘要时仍可能显示零违规

**限于离线构造的非标准回执。** 未取得非空 `.lyrdb` 时，以下两种摘要都显示“DRC 检查通过（0 违例）”。

| 输入 | 被算成零的原因 |
|---|---|
| `{"categories":[{"name":"Space"}]}` | 分类存在但缺少计数，缺失值按 0 累加 |
| `{"total_items":0.5}` | 转为整数时小数被截断 |

本机 KLink 0.7.0 的正常摘要会提供整数总数和分类计数。本次未观察到该版本正常输出上述两种数据。建议仅在有明确非负整数总数或可核算的完整计数时判定零违规，证据不足时提示重新检查。验收时保留整数 0、正数、空对象及这两组异常值作为对照。

代码见 [verify.py L329–354](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/verify.py#L329-L354)、[rdb_parser.py L345–388](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/rdb_parser.py#L345-L388)、[verify.py L403–410](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/verify.py#L403-L410)。

## 原生验证

Windows 上使用 KLayout 0.30.13，版图精度为 1 nm。布线和连通性调用进程内的 KLink 0.7.0 图形接口。

| 检查 | 结果 |
|---|---|
| `STRAIGHT` 平行走线 | 写入 2 条，中心线各 100 µm。内存和 GDS 重读均核实通过，异网交叠 0 µm²，3 µm 间距违规 0 处 |
| `KEEPOUT` 绕障 | 写入 1 条，中心线 118 µm。内存和 GDS 重读均核实通过，障碍交叠 0 µm²。3 µm 下 0 处违规，阈值增至 3.001 µm 时 3 处 |
| `SWAPPED` 与 `LENGTH` | 交换端点、等长余量不足两组均在写入前拒绝，读盘各 0 条 |
| `net_trace` | 单层矩形每组取 3 个起点。接触的 3 次均导通，1 nm 和 20 nm 间隙的 6 次均开路，测得间隙与原图一致 |
| 原生标签页与 Qt 侧栏 | 同名文档的 8 步切换和记录核对通过。另一插件同名 `Agent` 窗口保留。过期 A 卡点击发出 0 个请求，可用的 B 卡发出 1 个，成功回执由模拟器提供 |
| 撤销栈 | 7 组事务重放中，6 组卡片与实际移除项一致，1 组出现问题二。另测零步回执，卡片没有标为已撤回 |

布线宽度均为 2 µm，逐点核对路径和线宽。每端另有 1 µm 延伸，因此计入端部的路径长度分别是 102、102 和 120 µm。写后回读实现见 [route.py L309–410](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/344e114721238cfb9d2721197f260897fc2d323c/plugin/python/agent_core/tools/route.py#L309-L410)。

## 复验边界

- 本机 Python 3.12.10、pytest 8.3.0、Pillow 11.3.0。原生窗口使用 KLayout 内嵌 Python 3.11.6，独立配置目录和合成版图。
- 模型使用脚本替身。文档切换经实际侧栏与会话存储，组合测试另经服务端消息处理。未连接线上模型，未使用客户版图或工艺厂规则包。
- 本轮复跑了前两轮验收集。V1 到 v0.5.1 的 100 个历史提交见[基线报告](red-team-review-v0.5.1.md)。原生验证与自动化测试互有覆盖，未合并计算通过率。以上结论不替代流片签核。
