# Agent Channel for KLayout · v0.5.5 第五轮独立红队复验

[项目首页](../README.md) · [本轮整改说明](red-team-remediation-v0.5.5.md) · [第四轮独立复验](red-team-retest-v0.5.4.md) · [测试结果](#测试结果) · [撤回对象](#撤回对象) · [层次版图](#层次版图) · [报告计数](#报告计数) · [范围与历史](#范围与历史)

> **受测版本**　[v0.5.5 · `bb53b48`](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/bb53b48d7f094f05e851b3be3e387098f526b84e)　对照版本为 v0.5.4（`c8f7b7c`）。本页只评价受测提交。所有改图均在独立 KLayout 进程的合成版图中完成。

**上轮三个问题的原场景均已有对应保护。仍需优先解决撤回时误删其他编辑的问题。** 在真实 KLayout 窗口中，Agent 同一轮先画 A，再画 B。两次写入之间插入一笔手工编辑 M。点击“撤回本轮”后，系统依次移除了 B 和 M，留下 A，却把整轮标为已核实撤回。

### 试用建议

- **撤回前核对编辑顺序。** 同一轮多次写入之间若有人手工改图，或画布曾被删除再重画，建议先在副本中逐步核对撤销记录。归属不明时取消强制撤回。
- **层次版图先确认违规所在单元。** 子单元编辑、撤销或重做后，在当前版图重新运行设计规则检查（DRC）。只在确认归属后处理修复候选。
- **需要精确总数时查看完整 `.lyrdb`。** 只有 KLink 摘要时，父子分类可能合计不足。看到正数已足以判失败，仍需核对完整条目。

## 测试结果

| 复验集 | 符合预期 / 总数 | 如何解读 |
|---|---:|---|
| v0.5.5 仓库测试 | **153 / 153** | 本机通过。受测提交的 [CI 21](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52655985633) 和 [CI 22](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52655985735) 均通过 |
| 第一轮原始验收 | **68 / 73** | 与上轮相同。4 个旧模拟函数不接受 `turn_id`，1 个用例仍要求空回读时通过 |
| 第二轮补测 | **25 / 25** | 旧文档同步、检查、读回和撤回用例均通过 |
| 第三轮组合测试 | **27 / 29** | 两个旧断言仍要求强制撤回返回 `completed`。实际返回 `forced_unverified`，保留待核对状态 |
| 第四轮原始检查 | **34 / 45** | 撤回 4/10、平级版图修复计划 11/11、计数 19/24。下表解释 11 个旧断言差异 |
| 第四轮双文档联测 | **7 / 7** | 18 步流程中两个方向的 Agent 撤回均递增修订号，下一次请求计划时自动复查 |
| 本轮新增检查 | **67 / 82** | 撤回与重试 13/17、单轮多步编辑 8/11、DRC 缓存 21/24、报告计数 25/30 |

历史测试保留原断言。在临时副本中仅调整原生脚本的版本检查，事务重放使用本次实际记录。以下新版对照另列，未回填旧成绩。测试集覆盖有重叠，不相加计算总通过率。

### 第四轮结果为什么发生变化

| 旧验收差异 | 实际观察 | 新版对照 |
|---|---|---|
| 2 项缺标签强制撤回 | 旧断言匹配“无法确认”，新版提示“无法核实”。均未把卡片标为已撤回 | 同时核对步数、按钮状态和反馈调用 |
| 2 项先在主窗口撤销 B 或另写同名 C | 自动撤回均先返回 `blocked_canvas_changed`、0 步。旧模拟确认框一律选择“是”，随后强制弹出栈顶 | 选择默认“否”后画布保持原样 |
| 2 项强制撤回后恢复标签再重试 | 首次强制后仍要求重新确认。旧脚本再次选择“是”，未按旧预期自动识别归属 | 拒绝第二次强制后保留现有图形，不记负反馈 |
| 5 项只有顶层零计数的摘要 | 空父分类和只含子项的报告分别走 `summary`、`full` 两种 JSON 路径，另有 1 个合成零分类。旧断言要求给出确定数字 | 五次均为 `incomplete`。原生对照确认 `unverified_subcategories=true`，未误判通过 |

用新回执、当前提示语和明确的确认选择重做原 10 个撤回流程，**10/10 符合预期**。对确认框选择“是”仍会实际执行栈顶撤销。第四轮的手工补缝、原生撤销，以及通过 `session/revert_turn` 恢复或消除间隙的平级版图场景也均已通过。

## 撤回对象

**新增 28 项中 21 项符合预期。7 项未达预期，分为以下三种情况。** 原生 Qt 按钮、KLink 写入与撤销、画布几何读回都参与了核对。负反馈接口仅记录调用，没有写入学习数据。

| 场景 | 预期与实际差异 | 证据范围 |
|---|---|---|
| 一轮内穿插其他编辑，3 项 | A → 手工 M → B 时实际撤掉 B、M。再多画 C 时撤掉 C、B、M。另一次在写入 B 前已从主窗口撤掉 A，点击整轮撤回又移除了本轮开始前的 KLink 图形 | 用脚本固定原生编辑和工具调用的先后顺序。三次都没有强制确认，均返回 `completed` 并标记整轮 |
| 画布相同、事务顺序已变，3 项 | A、B 写完后删除 A，再按原位置重画 A。点击 B 卡移除了重画的 A，B 仍在。跨层同位置、撤两步后按 B → A 顺序重画也复现 | 真实合成图形与事务。三次均返回 `stackVerified=true`，误标 B 并触发 B 的反馈调用 |
| 撤回时读取画布超时，1 项 | A、B 写完后先从主窗口撤销 B，撤回前模拟一次 `shape.query` 超时。点击 B 卡继续移除 A，并把 B 标为已核实撤回 | **故障模拟**。正常回读时，同一操作会暂停并请求确认 |

**因果判断。** 当前实现记录本轮结束时的画布、栈顶描述及累计步数，在撤回前做一次归属检查，再按步数逐个弹出。画布相同并不能证明事务顺序相同。第一步正确也不能证明其下每个事务都属于该轮。若已有写后快照但撤回前读取不可用，本次观察到系统沿用标签判断。

**建议验收。** 记录每次写入对应的宿主事务或可核对的前后状态。撤回前确认整个待撤区间连续且归属一致，无法确认时暂停。上表各例应保留其他编辑，按实际完成情况报告步数，禁止把未核实的操作归给 B。正常连续三轮、相同坐标跨层、主窗口撤销后重做及无干扰的多步撤回仍应可用。

代码见 [harness.py L712–721](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/harness.py#L712-L721)、[harness.py L860–880](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/harness.py#L860-L880)、[acp_server.py L720–733](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/acp_server.py#L720-L733)、[acp_server.py L801–869](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/acp_server.py#L801-L869)、[acp_server.py L878–914](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/acp_server.py#L878-L914)、[verify.py L619–676](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/verify.py#L619-L676)。确认框与回执见 [dock.py L1553–1598](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_channel/dock.py#L1553-L1598)。

## 层次版图

**平级 12/12，层次版图 9/12。** 两套版图使用相同规则，`3/0` 层有 20 nm 间隙，最小间距 30 nm。层次版图中 `TOP` 只放置一个 `SUB` 实例，金属全部在子单元内。测试保持父实例位置和外框不变，通过原生递归几何检查核对实际违规数。

| 38 步流程中的位置 | 当前实际违规 | 缓存违规 | 计划观察 |
|---|---:|---:|---|
| 第 22 步，补平 `SUB` 间隙 | 0 | 1 | 仍给 3 个旧候选 |
| 第 33 步，连续撤销后恢复间隙 | 1 | 0 | 给出 0 个候选并提示重检，未宣称检查通过 |
| 第 36 步，连续重做后间隙消失 | 0 | 1 | 再次给出 3 个旧候选 |

三次都没有调用新的 `drc.run`。流程中实际执行的 21 次 KLink DRC，其原生报告、JSON 计数和递归几何测量一致。显式重检均恢复正确计数。

**还有一个独立的修复位置对照。** 第 21 步，`TOP` 没有直接金属，违规来自 `SUB`，原处理器却返回 3 个顶层候选。本机 KLink 0.7.0 的 `instance.query` 要求 `parent`，插件传入 `cell`。实测返回 `KeyError('parent')`，调用处捕获异常，仍把几何读取记为完整。只在测试转发层把此次实例查询的参数名改为 `parent`，同一报告便返回 0 个顶层候选，并提示进入 `SUB`。该对照独立于 24 个缓存判断点，未应用任何候选。

**建议验收。** 对齐实例查询参数，实例读取失败时保留“证据不完整”状态。另应跟踪子单元内的实际变化，无法确认时先重检。参数对照只验证了候选归属，尚未证明只改参数就能解决缓存问题。

代码见 [verify.py L520–567](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/verify.py#L520-L567)、[harness.py L344–373](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/harness.py#L344-L373)、[harness.py L781–802](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/harness.py#L781-L802)、[drc_repair.py L455–499](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/drc_repair.py#L455-L499)。宿主接口对应本机 `klink_server/methods/instance_m.py` 第 1085–1109 行。

## 报告计数

**5 份原生报告各走 3 条读取路径，13/15 符合预期。** 以下 `full` 指 KLink 返回的明细 JSON。完整 XML 来自本地 `.lyrdb`，两者的覆盖范围不同。

| 报告内容 | KLayout 与本地 XML | 仅 KLink `summary` 或 `full` |
|---|---:|---|
| 空父分类 | 0 | 未核实 |
| 只有父分类的一条违规 | 1 | 1，检查失败 |
| 只有子分类的一条违规 | 1 | 未核实 |
| 只有更深层的一条违规 | 1 | 未核实 |
| 父子分类各一条违规 | **2** | **1，检查失败**，未提示总数可能不完整 |

最后一行的两份 JSON 与“只有父分类的一条违规”完全相同。插件正确提示有违规，无法从现有回执恢复缺失条目。建议宿主递归统计并提供总数校验。仅能确认部分正数时，界面可提示“至少 1 项，总数待核实”。

**另有 15 个合成回执，12 个符合预期。** 三种明确错误均被拒绝。以下三种扩展输入未在本机 KLink 正常输出中观察到，应与原生报告问题分开处理。

- 两个零计数分类中只有一个声明空的 `children`，另一个分支未知，仍判 0 违规通过。
- `subcategories_checked` 为文本 `"false"`，仍判 0 违规通过。
- 只有 `rdb_num_items=2` 和一个分类计数 1、缺少 `total_items` 时，界面只报 1。补入 `total_items=1` 后报告 2。

建议逐分支核对子分类覆盖，只接受明确的布尔确认，并在缺少主总数时同样核对原生报告总数。代码见 [rdb_parser.py L370–381](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/rdb_parser.py#L370-L381)、[rdb_parser.py L442–447](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/rdb_parser.py#L442-L447)、[rdb_parser.py L499–530](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/rdb_parser.py#L499-L530)、[verify.py L330–361](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/verify.py#L330-L361)、[verify.py L415–428](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/bb53b48d7f094f05e851b3be3e387098f526b84e/plugin/python/agent_core/tools/verify.py#L415-L428)。

## 范围与历史

- **环境**　Windows，Python 3.12.10，pytest 8.3.0，Pillow 11.3.0，KLayout 0.30.13，KLink 0.7.0。模型由脚本替代，消息进程内转发，确认选择由测试控制。没有使用客户图纸、远程模型或工艺厂规则。
- **原生回归**　平行和绕障路径在内存及 GDS 重读时均核实，交叠 0 µm²、3 µm 间距违规 0 处。交换端点和等长余量不足均拒绝写入。单层接触、1 nm 和 20 nm 断口共 9 次测量符合预期。同名未保存标签的记录恢复、Qt 过期按钮和同名窗口隔离均通过。
- **历史**　复跑前四轮验收集，未逐提交重跑 100 个历史版本。可追溯至 [历史基线](red-team-review-v0.5.1.md)、[v0.5.2 整改](red-team-remediation-v0.5.2.md)与[复验](red-team-retest-v0.5.2.md)、[v0.5.3 整改](red-team-remediation-v0.5.3.md)与[复验](red-team-retest-v0.5.3.md)、[v0.5.4 整改](red-team-remediation-v0.5.4.md)与[复验](red-team-retest-v0.5.4.md)。
