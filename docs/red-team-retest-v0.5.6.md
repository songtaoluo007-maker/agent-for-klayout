# Agent Channel for KLayout · v0.5.6 第六轮独立红队复验

[项目首页](../README.md) · [本轮整改说明](red-team-remediation-v0.5.6.md) · [第五轮独立复验](red-team-retest-v0.5.5.md) · [复验结果](#复验结果) · [撤回与恢复](#撤回与恢复) · [修复计划](#修复计划) · [计数与显示](#计数与显示) · [历史与范围](#历史与范围)

> **受测版本**　[v0.5.6 · `a6ab702`](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/a6ab7025c0723147a506de1687b4e739ff07118f)　对照版本为 v0.5.5（`bb53b48`）。使用独立源码副本、合成版图和私有 KLayout 进程。下列结果只适用于受测提交。

**第五轮未通过的 15 项，在接入新版所需的宿主接口后均达到原验收预期。** 上轮穿插手工编辑的场景已能在撤回前停下。删除并重画导致事务顺序变化时，系统能自动重做，恢复点击前的图形。原生层次版图的缓存刷新和父子分类计数下限也已核实。

**本轮新增 122 项检查，110 项符合预期。优先处理写入前读取画布超时后的误撤。** 测试在写 B 前模拟一次读取超时。B 写完后，在真实窗口删除 A，再通过 KLink 用相同事务名原位重画 A。点击 B 卡时，系统移除了重画的 A，留下 B，却把 B 标为已核实撤回。相同操作在读取正常时能恢复原状。该超时由测试注入，未测量实际发生频率。

### 试用建议

- **读图、撤回或自动重做出现超时后**，先核对画布和撤销栈。部分失败提示没有准确反映已执行的总步数。核对前避免连续点击同一张卡。
- **在同一轮设计规则检查（DRC）与请求修复计划之间手工改过图时**，显式重跑 DRC。仅再问一次修复计划可能继续看到旧候选。
- **父子单元混放或实例很多时**，先在完整报告中定位违规所属单元。看到顶层修复候选，也应先确认相关图形确实位于顶层。

## 复验结果

| 检查范围 | 符合预期 / 总数 | 观察 |
|---|---:|---|
| v0.5.6 仓库测试 | **157 / 157** | 本地编译通过。受测提交的 [CI 24](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52661114954) 和 [CI 25](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52661115265) 通过 |
| 第五轮原始判断 | **78 / 82** | 撤回 14/17，多步编辑 10/11，层次缓存 24/24，计数 30/30。原生宏在临时副本中仅更新版本检查 |
| 第五轮补齐宿主接口后 | **81 / 82** | 为旧撤回适配器接入真实 `edit.redo`，3 项恢复通过。余下 1 项是保守拦截，未误删图形 |
| 第六轮新增检查 | **110 / 122** | 撤回与超时 20/23，层次版图 53/55，手工改图时机 10/12，计数与显示 27/32 |
| 独立 Qt 显示对照 | 单列 | 原生报告有 12 个分离的违规簇，卡片显示 8 个，标题未说明只展示了部分簇 |

第五轮的两行是同一组用例的两种运行条件。接入重做接口后，上轮未通过的撤回 4 项、多步编辑 3 项、层次缓存 3 项和计数 5 项全部达到预期。

**余下的 1 项是上轮通过的 `manual_then_undo`。** Agent 写入 A，用户插入手工图形后立即撤掉它，Agent 再写入 B。新版检测到中间的编辑历史，返回 `blocked_interleaved_edit`、撤销 0 步，A、B 和此前图形全部保留。原断言要求正常撤回，故仍记作未通过。

## 撤回与恢复

**17 个无故障注入的原生场景均符合预期。** 使用真实 Qt 卡片、KLink 0.7.0 编辑接口及逐步图形读回。所有询问是否强制执行的对话框均选择“否”。

| 操作 | 实际画布和回执 |
|---|---|
| 在同一轮的两次写入之间手工加图形，再点击撤回 | `blocked_interleaved_edit`，0 步，本轮两次写入、手工图形和上一轮图形均保留 |
| A、B 写完后删除 A 并原位重画，再点击 B | 先撤销 1 步，发现归属不符，自动重做 1 步。A、B 均保留，`blocked_transaction_mismatch`，`restoredViaRedo=true`，净撤回 0 步 |
| 两步或三步事务顺序变化后请求撤回 | 自动重做已经弹出的 2 步或 3 步。逐图形核对恢复成功，卡片未误标，未调用负反馈 |
| 无干扰的单步、多步、跨图层和不同数据类型 | 按预期撤回相应图形，其他轮次保留 |

### 六个模拟超时场景

超时由测试在指定的一次宿主调用**执行前**注入。实际图形写入、撤销、重做均在 KLayout 原生窗口中进行。撤回前读图失败、撤回后读图失败及多步中途读取栈状态失败这 3 项符合预期。另 3 项如下。

| 注入时机 | 实际结果 | 建议验收 |
|---|---|---|
| **写 B 之前**的 `shape.query` 超时 | B 无写前快照、有写后快照。删 A 再原位重画后，点 B 实际撤掉 A。返回 `completed` 和 `stackVerified=true`，误标 B 并调用 B 的负反馈接口 | 缺少必要的写前证据时暂停自动撤回，核对成功前不标记轮次、不写反馈 |
| 两步撤回的第二次 `edit.undo` 超时 | 第一步已经执行。服务端累计 `undone=1`、`requested=2`，侧栏只写“已确认 0/1 步” | 同时报告整轮已完成 1/2 和当前步骤失败，避免重复撤回 |
| 发现错位后 `edit.redo` 超时 | `recovery_failed`、`restoredViaRedo=false`，实际少一个图形。提示先称已恢复原状、净撤回 0 步，又称净变动 1 步 | 重做和读回均核实后才显示已恢复。失败时只显示一致的净变动与核对提示 |

代码见 [harness.py L733–745](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/harness.py#L733-L745)、[harness.py L788–806](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/harness.py#L788-L806)、[acp_server.py L963–975](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/acp_server.py#L963-L975)、[acp_server.py L985–1046](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/acp_server.py#L985-L1046)、[acp_server.py L1091–1136](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/acp_server.py#L1091-L1136)、[dock.py L1620–1627](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_channel/dock.py#L1620-L1627)。

## 修复计划

### 层次版图中的违规归属

在 11 个版图场景中，**44 个缓存检查全部通过，11 个候选归属检查通过 9 个**。场景覆盖扁平版图、旋转、镜像、多级实例和连续补缝、撤销、重做。44 次实际 DRC 的递归几何、原生报告和 KLink 计数一致。以下两组中，`TOP` 自身违规为 0，`SUB` 有 1 处违规，系统仍给出 3 个 `TOP` 候选。

| 场景 | 观察 | 对照 |
|---|---|---|
| 同层无关图形落在查询窗口内 | 子单元间隙在 x=1.00–1.02 µm。顶层无关矩形在 x=4–5 µm，落入约 −7 至 9.02 µm 的查询范围。查到一个直接图形后，未再核对实例归属 | 将无关图形改至其他图层，或移至 x=12–13 µm，均提示进入 `SUB` |
| 直接实例共 101 个，目标排在第 101 位 | 归属查询只取回前 100 个，并返回 `truncated=true`。未命中目标后仍生成顶层候选 | 相同几何仅改变插入顺序，目标在本机枚举为第 94 位时，正确提示进入 `SUB` |

建议验证顶层图形是否与违规几何直接相关，并在实例结果截断时继续查询或暂停给出候选。两组只查看计划，未应用任何修复。代码见 [drc_repair.py L417–452](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/drc_repair.py#L417-L452)、[drc_repair.py L477–515](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/drc_repair.py#L477-L515)。

### 同一轮内手工改图

用 30 nm 间距规则检查 20 nm 间隙。12 组时序中 10 组符合预期。每组在首次请求、下一轮和显式重检后各看一次计划，按整组计数。唯一出现不一致的时机是**本轮已取得 DRC 结果，用户手工改变了被检查的几何，随后同一轮继续请求计划**。

| 手工操作 | 当前违规数 | 同轮请求 | 下一轮再问 | 显式重检后 |
|---|---:|---|---|---|
| 填平间隙 | 1 → 0 | 3 个旧候选 | 仍为 3 个 | 0 个 |
| 撤销补缝 | 0 → 1 | 0 个，提示先检查 | 仍为 0 个 | 恢复 3 个 |

两种方向在前两次请求时均未触发新 DRC。第二行属于提示重检，未声称画布干净。把同样的手工操作放在轮次之间，或在本轮计划之前明确复查，结果都正确。

当前实现会在轮次开始时比对画布，但生成计划后又把旧报告与当时的画布状态一起保存。建议在使用报告生成候选前重新确认报告对应的修订，只在重新检查后更新报告对应的版图状态。代码见 [harness.py L344–375](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/harness.py#L344-L375)、[harness.py L872–894](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/harness.py#L872-L894)、[drc_repair.py L455–472](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/drc_repair.py#L455-L472)。

## 计数与显示

**6 份原生报告各走 3 条读取路径，18/18 符合预期。** 表内为工具回执。`full` 指 KLink 的明细 JSON，仍可能只覆盖顶层分类。

| 报告结构 | 完整本地 XML | 只有 KLink `summary` 或 `full` 时 |
|---|---:|---|
| 空父分类 | 0 | 未核实 |
| 仅子分类有 1 条 | 1 | 未核实 |
| 父子分类各 1 条 | 2 | 至少 1 条 |
| 多分支 | 8 | 至少 3 条 |
| 202 条并触发明细截断 | 202 | 至少 201 条，`full` 保留 200 条明细 |
| 12 个分离条目 | 12 | 至少 12 条 |

正数摘要缺少子分类证据时，工具回执给出 `count_is_lower_bound=true`、`count_complete=false`，检查仍为失败。上轮父子各一条的计数问题已在工具回执中修正。

**独立 Qt 对照。** 12 对矩形各有一处间距违规。原生测量、DRC 报告、KLink 和供模型读取的工具回执均计 12 条，工具摘要为 12 个簇。事件只发送前 8 个，卡片标题显示“12 项违例（聚为 8 个可定位违例簇）”。违规总数没有丢失，建议同时注明簇总数和当前展示数。见 [verify.py L412–446](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/verify.py#L412-L446)、[events.py L229–252](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/events.py#L229-L252)、[timeline.py L716–723](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_channel/ui/timeline.py#L716-L723)。

**另有 14 项合成 JSON，9 项符合预期。** 以下 5 项使用扩展或异常字段组合，未在本机标准 KLink 输出中观察到。

- 带定位数据的下限回执中，工具提示“至少 1 项”，Qt 卡片仅显示“1 项”。建议将下限标记一并传给卡片。
- 2 个分类节点缺少自身 `count` 但声明了空 `children` 的样本，以及 2 个仅在分类或子节点携带 `error`、`items_error` 的样本，均显示 0 违规通过。建议递归校验各节点的错误与计数，缺少证据时标为未核实。见 [rdb_parser.py L370–381](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/rdb_parser.py#L370-L381)、[rdb_parser.py L429–487](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/rdb_parser.py#L429-L487)、[rdb_parser.py L521–542](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a6ab7025c0723147a506de1687b4e739ff07118f/plugin/python/agent_core/tools/rdb_parser.py#L521-L542)。

## 历史与范围

历史测试保留原始断言。原生宏在临时副本中更新版本检查，补接新版宿主接口的结果另列。各组有重叠，不相加计算通过率。

| 历史验收集 | 原脚本结果 | 对照与解释 |
|---|---:|---|
| 第一轮 | 68/73 | 4 个旧模拟函数不接收 `turn_id`，另 1 个旧断言要求空回读时通过 |
| 第二轮 | 24/25 | 扁平版图的模拟器未实现实例查询，未改图也触发复查。补充空实例列表后原断言通过 |
| 第三轮 | 25/29 | 2 个缓存复用用例补充空实例列表后通过。另 2 个旧断言仍要求强制撤回返回 `completed` |
| 第四轮 | 32/45 | 撤回 2/10，缓存 11/11，计数 19/24。使用第五轮的确认规则对照撤回为 6/10，再补接真实宿主接口后为 10/10。5 项旧计数断言与未核实状态不同 |
| 第四轮双文档联测 | 原脚本中断 | 旧适配器无实例查询，撤回补缝时被拦截。接入真实接口后 18 步流程的 7 个判断点均通过 |
| 第五轮 | 78/82 | 旧模拟器未接入 `edit.redo`，三项需要自动重做的场景未能恢复。补接后 81/82，剩余一项保守拦截见上文 |

原生回归还覆盖同名未保存标签页、Qt 按钮（此项模拟成功回执）、平行与绕障走线的内存及 GDS 回读、交换端点和等长不足拒绝写入、单层接触及 1 nm 和 20 nm 断口。上述对照均符合预期。

环境为 Windows、Python 3.12.10、pytest 8.3.0、Pillow 11.3.0、KLayout 0.30.13 和 KLink 0.7.0。模型使用脚本替身，消息进程内转发。测试固定了工具调用和用户操作的顺序，未覆盖线上模型、远程通信时延、客户图纸或工艺厂签核。

本轮复跑前五轮验收集，未逐一重跑首轮基线的 100 个历史提交。历史资料见 [V1 至 v0.5.1 基线](red-team-review-v0.5.1.md)、[v0.5.2 整改](red-team-remediation-v0.5.2.md)与[复验](red-team-retest-v0.5.2.md)、[v0.5.3 整改](red-team-remediation-v0.5.3.md)与[复验](red-team-retest-v0.5.3.md)、[v0.5.4 整改](red-team-remediation-v0.5.4.md)与[复验](red-team-retest-v0.5.4.md)、[v0.5.5 整改](red-team-remediation-v0.5.5.md)与[复验](red-team-retest-v0.5.5.md)。
