# Agent Channel for KLayout · v0.5.4 第四轮独立红队复验

[项目首页](../README.md) · [本轮整改说明](red-team-remediation-v0.5.4.md) · [上轮独立复验](red-team-retest-v0.5.3.md) · [测试结果](#测试结果) · [撤回对象](#撤回对象) · [修复计划](#修复计划) · [报告计数](#报告计数) · [复验边界](#复验边界)

> **受测版本**　[v0.5.4 · `c8f7b7c`](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9)　对照版本为 v0.5.3（`344e114`）。复验使用独立源码副本、合成版图和独立 KLayout 进程，未改动受测代码。

**上轮三项问题的原场景均已通过。建议优先处理同名撤销事务，暂缓在重要版图上连续使用侧栏撤回。** 原生窗口中，A、B 两轮各画一个矩形。先用 KLayout 撤销 B，再点侧栏的 B 卡，剩余的 A 也被撤销了，界面却显示 B 已核实撤回。

当前试用建议如下。

- 已用 KLayout 原生撤销、重做，或在侧栏外继续编辑时，先核对画布和撤销栈，避免重复点击旧卡。强制撤回后同样要先核对实际变动。
- 手工编辑或撤回后，在当前单元重新运行设计规则检查（DRC），再查看修复计划。几何已经恢复时，旧计划仍可能给出候选。
- 规则含父子分类时，优先核对完整 `.lyrdb` 报告。仅有 KLink 摘要时，本轮有一条子分类违规未被计入。

## 测试结果

| 复验集 | 符合预期 / 总数 | 结果说明 |
|---|---:|---|
| v0.5.4 仓库测试 | **150 / 150** | 本机通过。受测提交的 [CI 18](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52646032338) 与 [CI 19](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52646032548) 均通过 |
| v0.5.1 原始验收 | **68 / 73** | 与 v0.5.3 相同。4 个旧撤回模拟函数不接收 `turn_id`，1 个布线用例仍要求空回读时通过 |
| v0.5.2 补测 | **25 / 25** | 原有 4 个未保存文档用例恢复通过。无需向旧测试注入新版文档标识函数 |
| v0.5.3 组合测试 | **27 / 29** | 文档、改图和摘要 21/21，撤回 6/8。两项强制撤回旧断言仍要求 `completed` |
| 本轮新增检查 | **37 / 45** | 撤回 7/10，修复计划 9/11，报告计数 21/24。未达预期的 8 个观察点按下面三组分析 |
| 双文档写入与撤回联测 | **5 / 7** | 一个独立的 18 步流程，7 个判断点。撤回后两个方向都未自动刷新。与上行有重叠，单列 |

前面三套历史验收的 Python 文件均按原样运行。原生布线、连通性脚本在临时副本中只更新版本检查，原生事务重放使用本轮实际采集的步数。各套测试相互覆盖，不合计通过率。**旧断言失败和错误撤销分开评估。**

### 上轮问题逐项复核

| 上轮场景 | v0.5.4 实测 | 结论 |
|---|---|---|
| 同名未保存文档共用 DRC 报告 | 两个 `TOP` 分别有 1 和 0 处违规。A 检查后切 B 请求计划，B 得到 0 个候选。B 检查后切回 A，恢复 `C01` 的 3 个候选 | 原场景通过 |
| 标签缺失，强制撤回后误标 B | 首次自动撤回暂停。确认后弹出 1 步，返回 `forced_unverified`、`stackVerified=false`、`turnReverted=false`。B 未标为已撤回，A 仍禁用，未调用负反馈 | 按新版回执通过 |
| 分类缺少计数、小数截成零 | 只有分类名却无 `count`、`total_items=0.5` 两种输入均被拒绝。整数 0 与 1 正确区分 | 原场景通过 |

上轮未过的 5 个组合用例中，4 个原样转为通过。其余 1 个与上轮已通过的另 1 个都因新状态值中断。原生复验分别让栈顶是手工编辑和 B 自身，两次都只报告撤销步数，保留归属待核对。旧测试的 `Undo alignment` 仅比较实际移除项与被标记卡片，在这两种场景下为假符合新版语义。

## 撤回对象

**优先级最高。事务描述重复时，侧栏可能撤掉另一笔编辑。** 在同一 `TOP` 的 `3/0` 层，依次于横坐标 0 µm、10 µm 画两个独立矩形 A、B。KLink 0.7.0 为两轮都返回 `klink: insert 1 mixed shapes on TOP`。复验按真实矩形位置核对移除对象。

| 操作顺序 | 点击 B 前 | 实际移除 | 错误结果 |
|---|---|---|---|
| 在 KLayout 主窗口先撤销 B，再点击 B 卡 | 只剩 A | **A** | 画布清空，B 卡显示已核实撤回 |
| 在 B 之后另经 KLink 在 20 µm 处写入同标签的 C，再点击 B 卡 | A、B、C | **C** | B 仍在画布，B 卡被标记为已撤回 |
| 标签缺失时确认强制撤回 B，标签恢复后重试 B | 只剩 A | **A** | 第一次保留待核对状态，重试时归属误判 |

上述三次错撤均发生在**标签可读**的那次点击。系统未再询问，返回 `stackVerified=true` 和 `turnReverted=true`，前后端均标记 B，启用 A，并调用针对 B 的负反馈接口。测试记录了接口调用，没有持久化学习数据。正常按 B、A 顺序撤回，以及先在主窗口撤销再重做 B 的对照均通过。

**建议验收**　为每轮关联可验证的独立事务标识，或核对可复现的写入前后几何状态。仅凭相同描述无法确认归属时，暂停撤回并提示核对。复跑表内三种顺序，要求保留其他矩形，且不误标卡片、不触发错误反馈。

代码见 [harness.py L816–825](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/harness.py#L816-L825)、[acp_server.py L733–751](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/acp_server.py#L733-L751)、[acp_server.py L782–809](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/acp_server.py#L782-L809)、[dock.py L1553–1577](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_channel/dock.py#L1553-L1577)。

## 修复计划

**跨文档隔离已生效，同一文档内的部分改图仍会沿用旧报告。** 使用 1 nm 数据库精度，在 `3/0` 层构造 20 nm 间隙，最小间距规则为 30 nm。独立的 `pya.Region.space_check(30)` 给出当前几何结果，进程内 KLink 执行实际 DRC 规则并生成报告。

| 变化 | 实际违规数 | 立即请求计划 | 显式重跑 DRC 后 |
|---|---:|---|---|
| 在宿主中手工填平间隙 | 1 → 0 | 仍给出 3 个旧候选 | 0 个 |
| 检查为 0 后，在宿主中撤销补缝 | 0 → 1 | 0 个，提示先运行 DRC | 恢复 3 个 |
| Agent 在 A 补缝并检查，再经 `session/revert_turn` 撤回 | 0 → 1 | 0 个，提示先运行 DRC | 恢复 3 个 |
| Agent 在 B 新增产生间隙的矩形并检查，再经同一接口撤回 | 1 → 0 | 仍给出 3 个旧候选 | 0 个 |

四次请求均未调用新的 `drc.run`。两次提示重检属于保守处理，未宣称版图干净。两次给出旧候选则会让设计者看到已经消失的违规位置。复验只获取候选，未执行 `drc_apply_fix`。

两次 Agent 撤回都返回已核实且实际撤销 1 步。撤回前后缓存修订号均为 1。对照中，直接由 Agent 画图补缝后再请求计划，修订号从 0 升到 1，并自动复查一次。切换 `TOP` 与 `CLEAN`、显式把规则从 30 nm 改为 10 nm 再恢复也符合预期。

**建议验收**　把宿主编辑、撤销、重做及服务端撤回都纳入修订跟踪。无法核实报告仍对应当前几何时，先复查或明确要求重检，停止展示旧候选。上表两种变化方向应分别复测。

代码见 [harness.py L331–349](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/harness.py#L331-L349)、[harness.py L702–712](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/harness.py#L702-L712)、[harness.py L750–758](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/harness.py#L750-L758)、[acp_server.py L782–824](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/acp_server.py#L782-L824)、[drc_repair.py L455–470](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/tools/drc_repair.py#L455-L470)。

## 报告计数

**完整本地报告可用时，本轮 4 组计数均正确。** 另外两类情况需要区分数据来源。

| 输入和读取方式 | 观测 | 适用范围 |
|---|---|---|
| 原生报告中 `Metal` 的子分类 `Spacing` 含 1 个条目 | KLayout 重读 `num_items()=1`。插件读本地 XML 也得到 1。只提供 KLink `summary` 或 `full` 的 JSON 时均显示通过、0 违规 | 使用真实 KLink 0.7.0 读取函数，模拟仅返回 JSON 的传输条件。两种返回值在本例中都与空报告一致 |
| 摘要同时携带分类遍历错误、总数 0 和空分类 | 仍显示通过、0 违规 | 按 KLink 错误分支构造的合成回执，未在正常宿主中触发此异常 |

第一项在宿主生成 JSON 时已丢失子分类信息。这里的 `full` 是 KLink 返回的明细 JSON，完整 `.lyrdb` 仍保存着条目。平级 0、1、201 项在三种读取方式下均计数正确，201 项的 `full` 明细截到 200 条，总数仍为 201。

**建议验收**　宿主递归统计子分类并与报告总数交叉核对。插件优先读取完整报告，摘要有明确错误时停止判定通过。用相同父分类的空报告和含 1 个子项的报告做成对测试，确保缺少可靠证据时不会把两者一并报为零。

代码见 [verify.py L329–354](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/tools/verify.py#L329-L354)、[rdb_parser.py L355–380](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/tools/rdb_parser.py#L355-L380)、[rdb_parser.py L423–437](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/tools/rdb_parser.py#L423-L437)、[verify.py L403–410](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/c8f7b7cdb5f0d8a19fb651c3ea19edf777f945a9/plugin/python/agent_core/tools/verify.py#L403-L410)。宿主侧对应本机 `klayout-klink 0.7.0` 的 `klink_server/methods/drc_m.py` 第 53–142 行。

## 复验边界

- **运行环境**　Windows，Python 3.12.10，pytest 8.3.0，Pillow 11.3.0，KLayout 0.30.13，KLink 0.7.0。每组原生实测使用独立进程和临时配置，未加载用户版图。
- **原生对照**　平行与绕障走线分别写入 2 条和 1 条，内存及 GDS 重读均核实通过，交叠 0 µm²、3 µm 间距违规 0 处。交换端点和等长余量不足均在写入前拒绝。单层接触、1 nm 和 20 nm 间隙共 9 次连通性检查均符合预期。双标签聊天记录、Qt 过期按钮和同名窗口隔离也通过。
- **替代环节**　使用脚本模型和进程内消息转发。Qt 撤回实测调用真实按钮和 KLink 编辑接口，缺标签及确认框由测试控制。未验证线上模型、远程 RPC 时序或工艺厂签核。
- **历史范围**　复跑前面三轮验收集，未逐个重跑全部历史提交。按版本查阅 [V1 至 v0.5.1 历史基线](red-team-review-v0.5.1.md)、[v0.5.2 整改](red-team-remediation-v0.5.2.md)、[v0.5.2 复验](red-team-retest-v0.5.2.md)、[v0.5.3 整改](red-team-remediation-v0.5.3.md) 与 [v0.5.3 复验](red-team-retest-v0.5.3.md)。
