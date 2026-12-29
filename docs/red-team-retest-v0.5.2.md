# Agent Channel for KLayout · v0.5.2 独立复验

[项目首页](../README.md) · [v0.5.1 基线](red-team-review-v0.5.1.md) · [v0.5.2 整改说明](red-team-remediation-v0.5.2.md) · [逐组结论](#逐组结论) · [待复核场景](#待复核场景) · [原生几何结果](#原生几何结果) · [测试口径](#测试口径)

> **受测版本**　[`459c4ba`](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/459c4bab8062045f2b081b90ecc92e597e9e4b8c)（v0.5.2）。对照版本为 v0.5.1（`2eefb71`）。本页记录独立复验结果，后续提交需另验。

**建议在独立副本上继续有人值守的试用。** 保存切签、备份失败、连通性和四组布线样例均达到预期。对于自动修复和交付签核，仍需独立核对撤回对象、版图修订和完整 DRC 报告。依据本轮结果，暂不建议将 12 组问题全部标记为已关闭。

| 测试集 | 通过 | 仍需解释或修复 | 如何解读 |
|---|---:|---:|---|
| v0.5.2 仓库测试 | 141 | 0 | 本地编译和测试通过。该提交的 [CI 12](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52508777643) 和 [CI 13](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52508777782) 也已通过 |
| 原始 73 项验收，未修改 | 69 | 4 | 4 项在模拟侧栏缺少新版依赖时中断，未执行到产品断言 |
| 新版接口与补充情景 | 17 | 8 | 25 项单列，含撤回接口适配、对照和追加验收。8 个未通过用例涉及下表 6 组 |

v0.5.1 的 41 个未通过用例中，**38 个在 v0.5.2 转为通过**，其余 3 个因旧测试环境不兼容中断。原先通过的 32 项中有 31 项继续通过，另 1 项也在同一位置中断。测试集之间有覆盖重叠，不能相加计算总通过率。

## 逐组结论

编号沿用项目的 [12 组整改表](red-team-remediation-v0.5.2.md)。**样例通过**表示在本次输入和回执下达到预期。**仍需复核**表示原场景已有改善，另有同组用例未过。

| 组 | 功能 | 结果 | 关键证据 |
|---:|---|---|---|
| 1 | 多轮撤回与步数 | 仍需复核 | 旧卡、零步、空栈及带不同标签的手工编辑均正确处理。缺少事务标签时仍可能误撤 |
| 2 | 整轮验证状态 | 仍需复核 | 没有新写入时，交换 DRC 与网格检查的顺序不再改变结论。插入一次无关写入后仍可能显示通过 |
| 3 | 保存与备份 | 样例通过 | 确认期间由 A 切到 B，未请求保存 B。模拟备份失败时普通保存和洁净导出均停止 |
| 4 | 工艺层映射 | 样例通过 | `draw_shapes` 将 M1 映射到 11/0，拒绝拼写错误的别名，未落到 1/0 |
| 5 | DRC 证据与回滚 | 仍需复核 | 缺失报告与摘要、截断 XML、撤销超时均按预期处理。空摘要对象仍被认作零违例 |
| 6 | 流片前体检 | 样例通过 | 查询超时、单元列表截断、图形抽样未覆盖完整输入时，不再报完整通过 |
| 7 | DRC 缓存与修复 | 仍需复核 | 未改图跨轮可取回计划，改图后下一轮会复查。同一轮改图后直接请求计划仍使用旧结果 |
| 8 | 几何自检和参数化绘制 | 样例通过 | XOR 不相等、相隔 100 µm 的矩形、平移及阵列范围、护环放不下过孔均得到正确处理 |
| 9 | 直接坐标扇出 | 仍需复核 | 四个原始几何样例全部达到预期。写后回读为空或仅返回同数量的无关图形时仍显示通过 |
| 10 | 网络连通性 | 样例通过 | 1 nm、20 nm 断口都被识别。截断查询给出未确定结果 |
| 11 | 文档与长期记忆 | 仍需复核 | 存储层与工艺记忆原测通过，同一侧栏切换两个未保存文档仍可能共用记录 |
| 12 | 安全访问与窗口识别 | 样例通过 | 配置非本地模型时，模拟主对话接口未被调用。标题相同的其他窗口未被选中 |

## 待复核场景

### 1. 撤回需要可识别的栈顶事务

在模拟宿主上依次写入 A、B 两轮，再插入一笔手工修改。带不同事务标签时，点击 B 会收到 `blocked_manual_edit`，没有弹出手工修改。旧卡 A 也会被侧栏拦截。最新卡、空栈、明确返回零步的对照符合预期。

让宿主仅报告可否撤销、重做，不提供 `undo_label`，手工修改被弹出，B 却标为已撤回，并写入一次负面学习反馈。此处模拟的是标签缺失的兼容情况，未在真实 GUI 中测定出现频率。

**验收建议**　无法核实栈顶事务归属时暂停自动撤回，保留手工确认选项。仅在事务归属与完成步数都核实后更新卡片和学习记录。

源码见 [harness.py 792–801](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/harness.py#L792-L801)、[acp_server.py 700–739](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/acp_server.py#L700-L739)、[dock.py 1474–1518](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_channel/dock.py#L1474-L1518)。

### 2. 新写入后，未解决的 DRC 需要保留待复查状态

在 3/0 层构造 20 nm 的间距，使用 30 nm 的合成最小间距规则。两次写入都远离断口。KLayout 原生读盘后，两次均测得 1 条违例。

| 同一轮中的操作顺序 | 最终状态 |
|---|---|
| 写入 → DRC 检出 1 条 → 网格检查通过 | `failed`，符合预期 |
| 写入 → DRC 检出 1 条 → 远处再写入 → 网格检查通过 | **`passed`，只剩几何检查结果** |
| 写入 → DRC 检出 1 条 → 远处再写入 → 复跑 DRC → 网格检查通过 | `failed`，符合预期 |

新写入后会清空原有验证类别。建议把已失效但尚需复查的类别记作“待复查”。网格通过可以单独展示，整轮结论应等原有未决项得到相应复查后再出。

源码见 [harness.py 121–146](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/harness.py#L121-L146)、[harness.py 698–713](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/harness.py#L698-L713)。

### 5. 空的 DRC 摘要缺少零违例证据

在没有报告文件时，宿主完全不提供摘要会触发失败，明确提供总数 0 和 1 时也各自返回正确结果。若只提供空的 `rdb_summary` 对象，插件仍显示“DRC 检查通过（0 违例）”。这里模拟了不完整回执，未判断真实宿主产生这种回执的概率。

**验收建议**　只有可核对的总数或完整报告才能支持零违例结论。空摘要应返回未完成或失败。

源码见 [verify.py 329–362](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/tools/verify.py#L329-L362)、[rdb_parser.py 337–354](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/tools/rdb_parser.py#L337-L354)、[rdb_parser.py 392–400](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/tools/rdb_parser.py#L392-L400)。

### 7. 同一轮内的修复计划可能使用改图前的结果

先检查出 1 条间距违例，再用一个矩形填合断口。原生几何对照显示，两块区域合为一块，间距违例从 1 变为 0。模拟宿主在重新检查时返回明确的零计数。

| 请求计划的时机 | DRC 调用次数 | 是否返回原违例的修复候选 |
|---|---:|---|
| 未改图，下一轮请求 | 1 | 是，符合预期 |
| 填合后，下一轮请求 | 2 | 否，符合预期 |
| 填合后，同一轮直接请求 | 1 | **是，仍给出旧候选** |
| 填合后显式复查，再请求 | 2 | 否，符合预期 |

这里只观察修复计划，没有把候选操作写回版图。建议让同轮上下文和跨轮缓存共同检查版图修订，在生成候选前使过期结果失效。

源码见 [harness.py 329–345](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/harness.py#L329-L345)、[harness.py 698–734](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/harness.py#L698-L734)、[drc_repair.py 455–466](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/tools/drc_repair.py#L455-L466)。

### 9. 写后回读还需要确认图形身份

平行对照下发两条走线。模拟宿主回读两条目标路径时显示通过。回读为空时，子项为 `checked=false`，总状态仍为 `passed`。若回读两块位置无关的矩形，子项反而返回 `verified=true`。未观察到真实文件写入失败，本例仅检验回执判定。

**验收建议**　分开展示“规划几何通过”和“写入后已核实”。回读无法确认时标为未完成。结合实际图层、路径轮廓、线宽和目标位置复验，避免仅依据图形总数判定。

源码见 [route.py 1076–1096](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/tools/route.py#L1076-L1096)。

### 11. 同一侧栏切换未保存文档仍可能读到前一份记录

两个独立创建的 `SessionStore` 已能正确分离。进一步模拟一个客户端连接两个未保存视图，通过侧栏状态采集、上下文同步、服务端重新绑定的实际方法做对照。

| 场景 | 观察 |
|---|---|
| 两份不同的已保存文档 | 记录分离 |
| 同一份未保存文档切换单元 | 保留本文件记录 |
| 两份未保存文档，模拟客户端传入不同的 `docId` | 记录分离 |
| 两份未保存文档，单元名不同 | 共发送 2 次同步，未携带文档 ID，沿用同一项目记录 |
| 两份未保存文档，单元名相同 | 共发送 1 次同步，第二个视图仍读到第一份记录 |

**验收建议**　为每个打开的未保存文档分配稳定标识，并在切签检测、上下文同步和项目绑定时沿用。切换单元应保留当前文档的记录，切换文档应切换记录。

源码见 [dock.py 940–951](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_channel/dock.py#L940-L951)、[acp_client.py 302–317](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_channel/acp_client.py#L302-L317)、[acp_server.py 199–203](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/acp_server.py#L199-L203)、[session_store.py 128–136](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/plugin/python/agent_core/session_store.py#L128-L136)。

## 原生几何结果

使用与基线相同的 `fanout_bundle` 直接坐标输入。线宽 2 µm、指定间距 3 µm、数据库单位 1 nm。捕获插件实际发送的写入请求，在 KLayout 0.30.13 批处理中重建路径，写入合成 GDS 后重新读取并测量。拒绝的计划不参与重建。

| 场景 | v0.5.1 | v0.5.2 |
|---|---|---|
| 平行对照 | 两条 100 µm 走线 | 两条仍各长 100 µm，异网交集 0 |
| 交换终点 | 异网重叠 44 µm²，显示通过 | 写入前拒绝，未提交图形 |
| 指定禁布区 | 侵入禁布区 40 µm² | 绕行后路径长 118 µm，交集 0，最小间距 3 µm |
| 三条等长目标 140 µm | 中线短 40 µm，显示通过 | 写入前拒绝，未提交图形 |

绕障对照在 3 µm 门槛下为 0 处间距违例，门槛提高到 3.001 µm 时检出 3 处。连通性对照中，0 nm 接触判导通，1、20、200 nm 断口均判开路。20 nm 断口改变拾取位置仍为开路，查询截断时返回 `connected=null` 和 `incomplete`。

## 测试口径

| v0.5.1 原始验收组 | v0.5.2 通过 | 测试环境中断 |
|---|---:|---:|
| 保存、DRC、连通、体检及其他交付验收 | 25 | 0 |
| 历史兼容、撤销步数和回执 | 11 | 1 |
| 旧轮卡片与撤回目标 | 0 | 3 |
| 检查顺序与跨轮修复 | 5 | 0 |
| 几何和布线 | 14 | 0 |
| 会话、工艺和学习记录 | 14 | 0 |

原包先校验文件摘要，再逐组原样运行。4 项中断都发生在旧测试单独加载侧栏方法、缺少 `_pya_layout_path` 时。新版接口对照补齐文档路径、轮次、事务标签和回调。25 项补测中，撤回 5/6 通过，切换文档 3/5 通过，DRC 与写后回读 9/14 通过。

本次使用 Windows、Python 3.12.10、pytest 8.3.0、klayout-klink 0.7.0、Pillow 11.3.0 和 KLayout 0.30.13。插件代码实际运行，模型、部分控件、通信与宿主回执使用模拟对象。原生批处理独立核对了合成几何。未连接客户工程、真实云模型或晶圆厂规则库，未进行完整 GUI 端到端复验。本页仅描述上述版本与样例。

[返回项目首页](../README.md) · [查看该版本新增的 21 项仓库回归测试](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/459c4bab8062045f2b081b90ecc92e597e9e4b8c/tests/test_v5_2_redteam_fixes.py)
