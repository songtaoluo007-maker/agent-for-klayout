# Agent Channel for KLayout · V1–V5.1 红队复核报告

[返回项目首页](../README.md) · [多轮操作](#多轮操作) · [几何复核](#几何复核) · [八组问题的版本追踪](#八组问题的版本追踪) · [早期版本](#早期版本) · [测试范围](#测试范围) · [逐提交结果](#逐提交结果)

> **审查基线**　v0.5.1（[2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f)）。本页记录截至该提交的结果，后续版本需要重新验证。文中的处置建议供试用和发布评审参考。

**建议先在可丢弃的版图副本上试用。** 在撤回对象、检查结果和布线几何得到验证前，建议暂缓把这一版用于无人值守改图、自动修复或流片签核。退回 V4 仍会遇到前两类问题。

| 使用场景 | 本次观察 | 试用时怎么做 |
|---|---|---|
| 撤回之前的改动 | 点击 A 轮卡片可能撤掉 B 轮或后来的手工编辑 | 先核对撤销栈顶，保留独立副本 |
| 检查与修复 | 仍有 1 条 DRC 违例时，整轮可能显示通过。下一轮还可能取不到违例簇 | 修复前重新运行设计规则检查（DRC），交付前核对完整报告 |
| 跨工程记忆 | 两个中文工艺名在样例中共用档案，旧规则也可能与新规则一起被召回 | 每次写入前核对工艺、层号和单位 |
| 直接坐标扇出 | 不同网络重叠 44 µm²、走线进入禁布区 40 µm² 的两个样例均显示通过 | 独立检查实际金属轮廓、禁布区与长度 |
| 保存和导出 | 确认期间切换文件，或备份失败后，仍可能发出写入请求 | 用独立目标文件另存，重新打开核对 |

**怎样理解测试数字**　v0.5.1 仓库原有的 120 项测试均通过。另做 73 项定向验收，32 项通过，41 项未通过。多种参数可以触发同一个问题，部分断言采用更保守的验收标准。这些数字不能用作独立缺陷数或现场故障率。

本次复核覆盖 GitHub 上 6 个分支、4 个标签可达的 100 个不同提交，包括 96 个主线历史提交和 4 个测试分支独有提交。每份有代码的快照都运行了仓库原测及适用的补测。文中区分了模拟宿主响应、插件实际下发的请求，以及 KLayout 原生批处理的测量结果。未在客户工程或完整 GUI 中操作。

## 多轮操作

### 1. 旧卡片可能撤回后续改动

在同一文档中依次完成 A、B 两轮编辑，每轮各写入一笔事务。两个检查点的“撤回本轮”都可用。在相同初始状态下分别点击后，客户端传出的参数相同，只有 `steps=1`。服务端调用当前撤销栈，侧栏却直接把被点击的卡标成已撤回。从 V3 首次提交 [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) 到 V5.1 的 19 个快照中，模拟宿主测试都复现了这一行为。下表对照独立的原生撤销实验。

| 按时间顺序写入 | 选择的卡片 | 卡片显示已撤回 | 原生撤销后移除的图形 | 结论 |
|---|---|---|---|---|
| A、B | B | B | B | 对照符合预期 |
| A、B | A | A | B | A 仍在，B 消失 |
| A、B、手工编辑 | B | B | 手工编辑 | B 仍在，手工编辑消失 |

证据分两段。先提取原始侧栏和客户端方法，将请求交给该版真实 Python 服务端，模拟控件、传输和宿主栈。再用 KLayout 0.30.13 的 `Manager` 在新建版图逐笔提交矩形，重放同样的一步撤销，逐层检查剩余图形。原生测试独立验证了栈的行为。未启动完整 GUI 交互，未对用户文件执行撤销。

V3 到 V5.1 另有两个独立的回执问题。模拟 KLink 0.7.0 的 `before/after` 响应，请求两步而可用步数为 0 或 1 时，工具对撤销与重做都报两步。即使服务端明确回传 `undone=0`、`ok=true`，侧栏也会用请求步数填回零值。V4 起还可能记录一次负面学习反馈。V1 后期与 V2 的连续撤销助手能区分 0、1、2 步。

**修复验收**　把文档标识、写入轮次和事务范围绑定。无法证明目标仍在栈顶时禁用旧卡，列出将受影响的后续更改。零步、部分完成、超时须分开显示。只有核实完成后才能更新卡片与相应轮次的学习记录。

依据见 [timeline.py 648–652](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/ui/timeline.py#L648-L652)、[dock.py 1474–1490](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/dock.py#L1474-L1490)、[acp_client.py 275–280](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/acp_client.py#L275-L280)、[acp_server.py 632–648](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/acp_server.py#L632-L648)、[verify.py 401–421](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L401-L421)。早期对照见 [a2ecf84 · klink_bridge.py 558–581](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a2ecf847c6868638f12f45028e42567826172ee7/plugin/python/klink_bridge.py#L558-L581)。

### 2. 后一次检查覆盖了仍未解决的违例

用同一份合成版图、同一个绘制请求、相同的 1 条间距违例，交换两项检查的先后。两次检查之间没有修图。

| 顺序 | DRC 明细 | 本轮最终状态 |
|---|---:|---|
| 绘制 → 网格检查 → DRC | 1 条违例 | 未通过 |
| 绘制 → DRC → 网格检查 | 1 条违例 | **通过** |

V3 至 V5.1 的模拟检查均复现了这一行为。每个有验证状态的工具都会重写整轮状态，界面读取这个值。V4 起学习记录也引用该字段。即使 DRC 返回了完整结果，也会发生覆盖。V3、V4 使用一条违例的宿主摘要，V5、V5.1 使用原生生成的报告作为模拟宿主输入。

**修复验收**　按文档版本、规则集和检查类别保留结果。未解决的失败不能被另一类检查清掉。后续写入要使旧结果失效，必须由同范围复查关闭对应问题。将上述两种顺序都纳入回归。

依据见 [2f90577 · harness.py 362–368](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2f905779b56823ff88988e5b3a33d828362de3e2/plugin/python/agent_core/harness.py#L362-L368)、[harness.py 543–560](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L543-L560)、[harness.py 621–636](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L621-L636)、[harness.py 679–684](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L679-L684)、[timeline.py 599–625](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/ui/timeline.py#L599-L625)。

### 3. 新一轮无法直接取用上一轮的 DRC 结果

分别在 V5、V5.1 上使用同一份文档和同一个 `AgentHarness` 连续调用两轮。第一轮检查得到 1 个违例簇。同轮紧接着请求修复计划能得到候选。新一轮只请求计划，工具回复“当前会话没有缓存的 DRC 违例簇”。新一轮先复跑 DRC，再请求计划则恢复。每次 `run_turn` 新建工具上下文，卡片和聊天记录仍可见，结构化结果没有随之保留。

修复按钮会发起新提示。真实模型有可能主动复查或传入明确的簇，本测试无法推断每次点击都会失败。建议按钮自动核对文档、当前修订、规则和范围。一旦变化或缓存缺失，先获得新报告并展示变更，再允许提出修复计划。

依据见 [harness.py 185–193](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L185-L193)、[registry.py 98–100](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/registry.py#L98-L100)、[drc_repair.py 455–459](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/drc_repair.py#L455-L459)、[drc_repair.py 643–649](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/drc_repair.py#L643-L649)、[dock.py 1332–1337](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/dock.py#L1332-L1337)。

### 4. 工艺与历史记录影响后续操作

- **不同文档**　V1 后期开始，已命名文件切到空路径仍绑定旧工程。[548d7f6](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/548d7f6050366e569ee61f3579be855d23ee4f35) 修复了显式空路径的重新绑定。另测两个都没有文件名的文档，在同一用户下第二个会读到第一个的聊天记录，从 V3 到 V5.1 均可复现。应给每个未保存文档独立 ID。见 [548d7f6 · acp_server.py 134–142](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/548d7f6050366e569ee61f3579be855d23ee4f35/plugin/python/agent_core/acp_server.py#L134-L142)、[session_store.py 34–57](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/session_store.py#L34-L57)。
- **不同工艺**　V4 首次引入三域记忆的 [26526e5](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/26526e56447bb60cbaffeb9ee2e5ec5ac6551266) 到 V5.1，工艺甲和工艺乙分别指定 0.001、0.01 µm 的 DBU，层表为 11/0、74/0。两者 ID 都是 `tech_custom`，乙能检索到甲的规则。拉丁字母名称对照正确。工艺显示名和稳定标识应分离，旧档案发现冲突先暂停引用。见 [tech_fingerprint.py 48–50](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/tech_fingerprint.py#L48-L50)、[tech_fingerprint.py 106–114](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/tech_fingerprint.py#L106-L114)。
- **更新同一工艺的规则**　先说以后焊盘一律放 11/0，随后改为 74/0。两条都被确认且同时被召回。固定标题的术语更新对照只保留新规则。此处验证到检索层，未观察到真实模型按旧规则落图。应按工艺、对象和属性识别替代关系。见 [reflector.py 133–152](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/reflector.py#L133-L152)、[store.py 390–401](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/store.py#L390-L401)。
- **历史完整性和反馈**　201 条写入轨迹标记末轮撤回后只剩 200 条，200 条对照完整。影响 `episodes.jsonl`，未观察到 GDS 丢失。模拟目录占用时清理仍返回成功。成功、失败、成功的组合，以及两次未验证操作，均可能形成“成功复用 2 次”的技能提案，尚需用户采纳。建议按轮次追加撤回事件，核对清理结果，只统计连续且验证成功的流程。见 [store.py 717–731](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/store.py#L717-L731)、[store.py 826–859](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/store.py#L826-L859)、[reflector.py 256–279](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/memory/reflector.py#L256-L279)。

## 几何复核

V5、V5.1 的 `route_auto` 在 `fanout_bundle` 直接传入坐标对的分支产生了完全相同的四组写入请求。每条线宽 2 µm，指定间距 3 µm。将请求按 1 nm 数据库单位、零端部延伸重建成 KLayout 路径，按路径分别构造区域，在合并前测交集。四组在插件内均为 `passed`。

| 合成 GDS 顶层 | 情景 | 原生复核 |
|---|---|---|
| STRAIGHT | 平行对照 | 两条各长 100 µm，无交叠 |
| SWAPPED | 两个不同网络交换终点 | 中心线共用 20 µm，计入拐角后的金属交集 **44 µm²** |
| KEEPOUT | 2/0 为指定障碍层 | 走线与障碍交集 **40 µm²**，插件报零碰撞 |
| LENGTH | 三条要求等长 140 µm | 实测 **140、100、140 µm**，中线短 40 µm |

合成版图使用 1/0 作为走线层，2/0 作为障碍层。异网身份来自输入的两对端点，GDS 同层形状不单独保存网络标签。禁布样例中提供了障碍查询的模拟返回，实际调用序列仅有概况、确保图层和提交图形。上述结果只覆盖这一分支，其他路由后端需另验。见 [3c4070a · route.py 725–752](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/3c4070a8c1011ea4d20f71569b26eae1e32242d3/plugin/python/agent_core/tools/route.py#L725-L752)、[route.py 804–843](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/route.py#L804-L843)。

<details>
<summary>展开查看四组几何对照的输入参数</summary>

所有坐标均以 µm 为单位。每条线的起点纵坐标为 0，终点纵坐标为 100。测试使用空白合成版图，未加载真实工艺规则。

| 对照 | 起点横坐标 → 终点横坐标 | 附加条件 |
|---|---|---|
| STRAIGHT | 0 → 0，20 → 20 | 两个网络 |
| SWAPPED | 0 → 20，20 → 0 | 两个网络，中心线在 y = 50 处重叠 |
| KEEPOUT | 0 → 0 | 障碍矩形的两个角为 (−5, 40) 和 (5, 60) |
| LENGTH | 0 → 0，8 → 8，16 → 16 | 要求等长，目标为 140 µm |

</details>

**修复验收**　提交前读取障碍，使用实际线宽检查异网相交、间距、禁布区和长度误差。约束无法满足时给出未满足项。写后独立重读几何复查。四个样例中只允许平行对照按原请求通过，其余必须重新规划或明确报告失败。

另有四类问题最早在 V3 就能复现，V5.1 仍可复现。

| 情景 | 实测 | 修复方向 |
|---|---|---|
| XOR 明确返回不相等、1 个差异层 | 旧 `layout_verify` 显示全过，V5.1 新 `layout_diff` 能识别 | 两入口共用响应解析和总状态。[verify.py 105–128](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L105-L128) |
| 子单元平移和三列阵列 | 父图坐标 (100, 50) 的预览仍在原点。三列最右端应为 45 µm，预览和返回值均为 5 µm | 预览和结果都按父坐标及完整阵列算包围框。[parametric.py 594–666](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/parametric.py#L594-L666) |
| 双层护环要求 2 µm 过孔 | 环宽 4 µm 对照能放孔，宽 1 µm 时只生成 8 个金属矩形、零过孔，仍报成功 | 检查实际孔数和可容纳性。[parametric.py 224–258](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/parametric.py#L224-L258) |
| 两矩形一轴投影相接，另一轴隔 100 µm | 最小间隙报 0，错误拒绝 5 µm 门槛 | 确定距离口径，修正两轴计算。[verify.py 25–34](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L25-L34) |

## 八组问题的版本追踪

“最早”均指本次拿到的版本、依赖和输入中最早能复现的提交。功能还没有引入时不作通过判断。这八组来自 v0.5.1 首轮的 25 项验收，已计入 73 项补测。

| 问题 | 最早可复现 | v0.5.1 的表现和处理建议 |
|---|---|---|
| DRC 缺少证据仍报零 | V3 [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) | V5 起已能处理显式 exception。报告与摘要均缺失，或 XML 截断时，仍可报零，修复复查也受影响。必须核实报告完整性。[2f90577 · verify.py 185–202](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2f905779b56823ff88988e5b3a33d828362de3e2/plugin/python/agent_core/tools/verify.py#L185-L202)、[verify.py 280–312](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L280-L312) |
| 自动修复的撤销超时仍报已回滚 | V5 [3c4070a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/3c4070a8c1011ea4d20f71569b26eae1e32242d3) | 仍可复现。超时后应将状态标为未知，核实几何再继续。[drc_repair.py 937–965](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/drc_repair.py#L937-L965) |
| 确认卡显示 A，切换后请求保存 B | V3 [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) | 模拟宿主记录到了对 B 的保存请求。测试未写入用户文件。执行前重新核对文档身份和目标。[harness.py 479–495](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L479-L495)、[verify.py 447–462](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L447-L462) |
| 覆盖前备份失败仍请求写入 | V5.1 [2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f) | 新增备份功能。普通保存与洁净导出均有该行为，备份失败应中止或另存。[verify.py 424–479](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/verify.py#L424-L479) |
| “安全访问”和主对话离线 | V3 [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) | 使用非本地配置时，模拟的主对话模型接口仍被调用一次。测试没有发出 HTTP 请求，未验证实际数据传输。需离线的团队应另设可验证的本地模型限制。[acp_server.py 712–730](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/acp_server.py#L712-L730)、[harness.py 384–390](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/harness.py#L384-L390) |
| 图层别名识别错误 | V5 [3c4070a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/3c4070a8c1011ea4d20f71569b26eae1e32242d3) | V5.1 已修复有效 M1 到 11/0 的映射。拼写有误的 M1_typo 仍落到 1/0。未知层应停止写入。[registry.py 180–226](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/registry.py#L180-L226)、[build.py 179–191](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/build.py#L179-L191) |
| 连通性判断 | V5.1 [2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f) | 1 nm 断口被判导通，20 nm 断口只移动起点就改变结论。查询截断又可能误报开路。应分开拾取容差与实际接触。[connectivity.py 462–486](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/connectivity.py#L462-L486)、[connectivity.py 500–540](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/connectivity.py#L500-L540) |
| 流片体检关键输入缺失仍全过 | V5.1 [2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f) | 超时、未查到第 2,001 个单元、抽样未覆盖离网格图形，均报 5 项通过。应区分完整检查、抽检与未完成。[audit.py 95–100](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/audit.py#L95-L100)、[audit.py 200–239](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/audit.py#L200-L239)、[audit.py 362–384](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_core/tools/audit.py#L362-L384) |

## 早期版本

**V1**　[2290ab3](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2290ab38ebeb8ac194d580725e35924a732e4310) 对脱离主窗的侧栏识别失败，[1a9b735](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1a9b7359a4fc0927a9cb472c21366460208172c6) 的模拟控件对照已恢复。[65c1728](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/65c17282782dccaa0ac3ae2aa47712648d0ba482) 起，另一插件标题为 Agent 时也被选中，V5.1 仍可复现。这里只验证了控件识别，没有测试对其他窗口的实际影响。见 [dock.py 1951–1967](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/2eefb7116caf72e760a049fe2a132d4bd7d37d8f/plugin/python/agent_channel/dock.py#L1951-L1967)。

**V2 的 74 次提交**　从 [dd99539](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/dd99539aff00c621402f66435fcce25b22f4a482) 引入作业卡起算，到 [a2ecf84](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/a2ecf847c6868638f12f45028e42567826172ee7) 为止。V2 末版仓库原测 252 项全过，额外 15 项有 6 项未过，含前述标题和空路径问题以及下面四项。[2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) 移除了旧版 `job_card.py` 和 `layout_check.py`。四项在新架构下不适用，不能据此证明新流程已满足等价要求。

| 首次在现成测试夹具下观察到 | 对照和结果 | 旧版依据 |
|---|---|---|
| [fb68972](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/fb68972a32bfb90aa20bb7d6d0489d94aa8e93ff) | 主实例插入正常，辅助矩形写入模拟超时。同一次回复既出现“工具失败”又出现“自检通过” | [a2ecf84 · deepseek_acp.py 2100–2146](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a2ecf847c6868638f12f45028e42567826172ee7/plugin/python/deepseek_acp.py#L2100-L2146) |
| [07c8682](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/07c86826cc839f4ce1faeb86b49d92c2aaa5df5e) | 两个同名阵列，选择 8 列正确，选择 4 列仍下发 8 列 | [a2ecf84 · job_card.py 1128–1154](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a2ecf847c6868638f12f45028e42567826172ee7/plugin/python/job_card.py#L1128-L1154) |
| [533157c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/533157c55d7de76c61b7944ad06765c4e350169e) | “验收刚才”读取空快照，绘制不会通过，放置却报通过 | [a2ecf84 · layout_check.py 70–103](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a2ecf847c6868638f12f45028e42567826172ee7/plugin/python/layout_check.py#L70-L103) |
| [ea1ebcd](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/ea1ebcda3e129b4c831ba07b83891c70cdc5122d) | 指定单元排在第 200 位可放置，排在第 201 位就误报库中没有 | [a2ecf84 · deepseek_acp.py 1987–2016](https://github.com/songtaoluo007-maker/agent-for-klayout/blob/a2ecf847c6868638f12f45028e42567826172ee7/plugin/python/deepseek_acp.py#L1987-L2016) |

**测试变更**　[f2bcc39](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f2bcc39de73866786ec864fc77f765281293d857) 到 [811abb4](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/811abb44af2c9e86dd0bce90150b969f1bd63a24) 的 14 个快照原测连续未全过，连同两端相邻提交复跑后逐用例一致。涉及工具数 21/22、绘图工具集合及导出名、流程轮数、默认循环变更后的模拟模型预期。[b5fd60c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b5fd60cce3472523c3e275eccee089937bfd3d42) 仅调整三个测试文件，更新工具契约并让旧测试显式选 V1，恢复 132 项全过。这些失败不能全部计作产品缺陷。V3 初版改用新架构，原测由 252 项变为 61 项，历史功能需要单列迁移验收。

**分支与 CI**　V3 分支末端 [dfcd03a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/dfcd03a0997631eb9396792ea7a08fbdf3441d8d) 与 v0.3.0 标签 [2d03e1a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2d03e1a1bcfe376f1b64bca6864aea471e46e901) 的插件目录相同。标签在本机 70 项通过，远端 [CI #1](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/47767719577) 失败，一个 Linux 3.12 任务出现两项端口断言和一项缺少 klink。[2348bc0](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2348bc09aaa2e9d07f3db4b438556e7d233dbb27) 随后为 CI 安装该依赖。[CI #2](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/47768145868) 和 [CI #3](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/49210013474) 取消。V4 的 [CI #4](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/49210521792)、[CI #5](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/49210522240) 通过。[PR 1](https://github.com/songtaoluo007-maker/agent-for-klayout/pull/1) 从 V4 分出，[0bf192f](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/0bf192fbbfd0de5b8dc419b8326d10ea71655b75) 至 [e419686](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e4196869347d24b59b15e23d9cbd63da521efab8) 的 4 个提交只涉及 tests 下的 4 个文件，增加超时和提前退出等覆盖。分支末端 83 项通过，[CI #6](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/49788030318) 通过，未并入本次主线。V5 的 [CI #7](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/50968516930)、[CI #8](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/50968517144) 和 V5.1 的 [#9](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52434475547)、[#10](https://github.com/songtaoluo007-maker/agent-for-klayout/actions/runs/52434475851) 通过。

## 测试范围

| 代表快照 | 仓库原测通过 / 未过 | 补测通过 / 未过 / 跳过 |
|---|---:|---:|
| 初版 [2290ab3](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2290ab38ebeb8ac194d580725e35924a732e4310) | 3 / 0 | 1 / 1 / 5 |
| V1 后期 [266fc0e](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/266fc0e2db117c6ca12bc1e5e76350d0e9b44960) | 60 / 0 | 5 / 2 / 0 |
| V2 首个 0.2.0 [6a6d7c8](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/6a6d7c8acdf7221b49090c5d7dc46adb5c2bf380) | 127 / 5 | 5 / 2 / 0 |
| V2 末版 [a2ecf84](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/a2ecf847c6868638f12f45028e42567826172ee7) | 252 / 0 | 9 / 6 / 0 |
| V3 初版 [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) | 61 / 0 | 14 / 21 / 38 |
| v0.3.0 [2d03e1a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2d03e1a1bcfe376f1b64bca6864aea471e46e901) | 70 / 0 | 15 / 20 / 38 |
| v0.4.0 [abdd81b](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/abdd81bf644f12ba42d61fde962428b9ebe631e9) | 81 / 0 | 21 / 26 / 26 |
| PR 1 [e419686](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e4196869347d24b59b15e23d9cbd63da521efab8) | 83 / 0 | 21 / 26 / 26 |
| v0.5.0 [3c4070a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/3c4070a8c1011ea4d20f71569b26eae1e32242d3) | 91 / 0 | 26 / 34 / 13 |
| v0.5.1 [2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f) | **120 / 0** | **32 / 41 / 0** |

99 个带测试的提交中，85 个仓库原测全过，14 个有失败。84 个历史快照的工程文件测试写死本机样例路径，只在测试收集阶段将 PANEL 和 GDS 指向临时合成目录，保留原断言。V1、V2 的补测按存在的旧入口收集，V3 以后为 12 项历史兼容测试加 61 项功能测试。早期不收集和明确跳过的用例都不计失败。不同快照不能按失败数量直接比较质量。

V5.1 的首轮 25 项补测中有 10 项通过、15 项未通过。扩展的 48 项中有 22 项通过、26 项未通过，涵盖历史兼容、几何、记忆、检查顺序、跨轮修复和撤回定位。

| v0.5.1 补测分组 | 通过 | 未通过 |
|---|---:|---:|
| 首轮交付验收 | 10 | 15 |
| 历史兼容及撤销回执 | 5 | 7 |
| 撤回目标 | 1 | 2 |
| 检查顺序及跨轮修复 | 3 | 2 |
| 几何、参数化绘制和布线 | 6 | 8 |
| 会话、工艺和学习记录 | 7 | 7 |
| **合计** | **32** | **41** |

环境为 Windows、Python 3.12.10、pytest 8.3.0、klayout-klink 0.7.0、Pillow 11.3.0、KLayout 0.30.13。不同年代统一使用本次依赖组合。实际运行本地仓库代码，模型、KLink 回执和部分 UI 使用替身，原生几何、间距规则及撤销栈单独复核。未用客户工程、真实晶圆厂规则或云端模型，未进行完整 GUI 端到端验证。

### 建议的发布复验

- 在一次性副本中分别撤回最新轮、历史轮和人工插入后的轮次。核对目标、剩余几何、已撤步数和卡片状态。
- 交换网格检查和 DRC 的顺序，保留未解决的违例。换轮后确认能重新取得与当前文档、规则及修订匹配的报告。
- 确认时切换文档、模拟备份失败并检查写入请求。目标改变或备份失败时停止覆盖。
- 用完整的网络、障碍和工艺规则独立复核布线与等长约束。报告缺失、截断或超时应明确显示未完成。

## 逐提交结果

按 Git 反向拓扑顺序编号。每行的原测数字依次为通过、未通过，补测数字依次为通过、未通过、跳过。带 † 的原测在收集时将固定的本机样例路径指向临时合成工程。V2 从引入作业卡时算起，部分提交的插件版本仍为 0.1.26。PR 1 单独列出。

<details>
<summary>初始记录及 V1 · 第 1–7 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 1 | 仅 README | — | — | — |
| 2 | [2290ab3](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2290ab38ebeb8ac194d580725e35924a732e4310) | 0.1.0 | 3 / 0 | 1 / 1 / 5 |
| 3 | [1a9b735](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1a9b7359a4fc0927a9cb472c21366460208172c6) | 0.1.0 | 3 / 0 | 2 / 0 / 5 |
| 4 | [65c1728](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/65c17282782dccaa0ac3ae2aa47712648d0ba482) | 0.1.0 | 3 / 0 | 1 / 1 / 5 |
| 5 | [f46168d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f46168d633677dc62e2064060accdf6ecfc68401) | 0.1.0 | 3 / 0 | 1 / 1 / 5 |
| 6 | [266fc0e](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/266fc0e2db117c6ca12bc1e5e76350d0e9b44960) | 0.1.26 | 60 / 0 † | 5 / 2 / 0 |
| 7 | [d3d78a4](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/d3d78a4df8cab52dafc15545d59891d836264772) | 0.1.26 | 60 / 0 † | 5 / 2 / 0 |

</details>

<details>
<summary>V2 作业卡与默认循环 · 第 8–29 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 8 | [dd99539](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/dd99539aff00c621402f66435fcce25b22f4a482) | 0.1.26 | 67 / 0 † | 5 / 2 / 0 |
| 9 | [7e29d41](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/7e29d419fd4a2bde5c27bda9baf91b1329c55400) | 0.1.26 | 69 / 0 † | 5 / 2 / 0 |
| 10 | [54b5418](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/54b54186f635b8534eee69af68821a2d59cd0a5e) | 0.1.26 | 74 / 0 † | 5 / 2 / 0 |
| 11 | [9eac06a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/9eac06a17c244aa975fdcea16d14cb3c8ce9de6f) | 0.1.26 | 77 / 0 † | 5 / 2 / 0 |
| 12 | [b93a419](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b93a419f4f7ea9ec174ecaaef84c33320a24b916) | 0.1.26 | 88 / 0 † | 5 / 2 / 0 |
| 13 | [e93522a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e93522ad951e54b87cfb8bb322ca313834b68ba7) | 0.1.26 | 89 / 0 † | 5 / 2 / 0 |
| 14 | [f2bcc39](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f2bcc39de73866786ec864fc77f765281293d857) | 0.1.26 | 94 / 3 † | 5 / 2 / 0 |
| 15 | [d28da53](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/d28da53b7d972642946a1c89ac1327ddcd2c1433) | 0.1.26 | 94 / 3 † | 5 / 2 / 0 |
| 16 | [c3cfdef](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/c3cfdef3cd91c24e2c38b24df6e20da3912bff18) | 0.1.26 | 101 / 3 † | 5 / 2 / 0 |
| 17 | [5b05035](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/5b050355bf7ceb390f4ae0c9c1fdaac5710045e6) | 0.1.26 | 102 / 3 † | 5 / 2 / 0 |
| 18 | [107a122](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/107a12274a5e005e7a3d0120060f6f313ff066c7) | 0.1.26 | 108 / 4 † | 5 / 2 / 0 |
| 19 | [a21d2cc](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/a21d2ccd277c815116bb8b3a70d67f0850225314) | 0.1.26 | 109 / 4 † | 5 / 2 / 0 |
| 20 | [e797fce](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e797fcea09b98852495a9443467e84a43c2dcf26) | 0.1.26 | 110 / 4 † | 5 / 2 / 0 |
| 21 | [b3d3132](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b3d313273827c30e554fdc7e1d45d5b51d5e78d6) | 0.1.26 | 111 / 4 † | 5 / 2 / 0 |
| 22 | [326f853](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/326f853bd5e053443e7c72155c9acdf0fd6ac87d) | 0.1.26 | 112 / 4 † | 5 / 2 / 0 |
| 23 | [6002e90](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/6002e90405b32d8988025c1ed4c57be20dca3de0) | 0.1.26 | 112 / 4 † | 5 / 2 / 0 |
| 24 | [5bad21d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/5bad21d061b10e624be6bcf22cf208ff65e9283a) | 0.1.26 | 121 / 5 † | 5 / 2 / 0 |
| 25 | [68b74b4](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/68b74b4ffbd89732184eaac61111cfeccc215a0c) | 0.1.26 | 122 / 5 † | 5 / 2 / 0 |
| 26 | [6a6d7c8](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/6a6d7c8acdf7221b49090c5d7dc46adb5c2bf380) | 0.2.0 | 127 / 5 † | 5 / 2 / 0 |
| 27 | [811abb4](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/811abb44af2c9e86dd0bce90150b969f1bd63a24) | 0.2.0 | 127 / 5 † | 5 / 2 / 0 |
| 28 | [b5fd60c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b5fd60cce3472523c3e275eccee089937bfd3d42) | 0.2.0 | 132 / 0 † | 5 / 2 / 0 |
| 29 | [e67aadf](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e67aadf7ab5b1f6edf9c2845d2e0b9258d06a8cd) | 0.2.1 | 140 / 0 † | 5 / 2 / 0 |

</details>

<details>
<summary>V2 快捷操作与验收 · 第 30–50 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 30 | [1bc4dad](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1bc4dadd6020057b9375bfc04d6536f22869d8cd) | 0.2.1 | 140 / 0 † | 5 / 2 / 0 |
| 31 | [fb68972](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/fb68972a32bfb90aa20bb7d6d0489d94aa8e93ff) | 0.2.1 | 152 / 0 † | 6 / 3 / 6 |
| 32 | [07c8682](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/07c86826cc839f4ce1faeb86b49d92c2aaa5df5e) | 0.2.1 | 157 / 0 † | 7 / 4 / 4 |
| 33 | [87ae745](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/87ae7456ae1f7d870d5658b73f91a2c76d334066) | 0.2.1 | 161 / 0 † | 7 / 4 / 4 |
| 34 | [07b752d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/07b752d7c1a48a6b981a050ab8409aee4183261c) | 0.2.1 | 161 / 0 † | 7 / 4 / 4 |
| 35 | [53cc814](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/53cc814787f60fb0fb57d25b50798b71bad92be9) | 0.2.1 | 173 / 0 † | 7 / 4 / 4 |
| 36 | [9d7ce85](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/9d7ce85b066f61ba634c2fabcbfe53c68c45d7a0) | 0.2.1 | 173 / 0 † | 7 / 4 / 4 |
| 37 | [8c89710](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/8c89710a742c5abb8bce19ba2fd4398951de5a32) | 0.2.1 | 179 / 0 † | 7 / 4 / 4 |
| 38 | [533157c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/533157c55d7de76c61b7944ad06765c4e350169e) | 0.2.1 | 182 / 0 † | 8 / 5 / 2 |
| 39 | [39af657](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/39af657587f4ee5089b6c72a0e225bd7e4cd4c80) | 0.2.1 | 183 / 0 † | 8 / 5 / 2 |
| 40 | [c0f80a6](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/c0f80a6d24d4d79d27b95c63b924c9774c737d5b) | 0.2.1 | 184 / 0 † | 8 / 5 / 2 |
| 41 | [96c9efc](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/96c9efc0162022bdc17a2adf6b82a723b1080834) | 0.2.1 | 185 / 0 † | 8 / 5 / 2 |
| 42 | [cbf489d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/cbf489dc932410b23d8d05c8a9c13ddfb0e8e63f) | 0.2.1 | 185 / 0 † | 8 / 5 / 2 |
| 43 | [aca825c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/aca825cdecb1a2747d3a5ca018560e63b1a0b43a) | 0.2.1 | 195 / 0 † | 8 / 5 / 2 |
| 44 | [922777f](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/922777f081613e784d7af383db87fe5d5c0e216c) | 0.2.1 | 198 / 0 † | 8 / 5 / 2 |
| 45 | [8beb0be](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/8beb0be33cfd78f82fd5821da2721188d7e55333) | 0.2.1 | 203 / 0 † | 8 / 5 / 2 |
| 46 | [5683a08](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/5683a0822905c7faa490487e915c62087c3106e2) | 0.2.1 | 203 / 0 † | 8 / 5 / 2 |
| 47 | [b053010](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b0530107f68be4e364ac4b629d8bc1770fad08bc) | 0.2.1 | 204 / 0 † | 8 / 5 / 2 |
| 48 | [f759e8b](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f759e8bda826620627fceb21134a18273808e6a4) | 0.2.1 | 206 / 0 † | 8 / 5 / 2 |
| 49 | [f705251](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f705251e0cd8eb0e37f52bdd11bc1cc6021e9cd2) | 0.2.1 | 211 / 0 † | 8 / 5 / 2 |
| 50 | [ea1ebcd](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/ea1ebcda3e129b4c831ba07b83891c70cdc5122d) | 0.2.1 | 215 / 0 † | 9 / 6 / 0 |

</details>

<details>
<summary>V2 后续迭代 · 第 51–81 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 51 | [0542032](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/05420327222ef57aaa0a3ce76067e6265a0abb71) | 0.2.1 | 218 / 0 † | 9 / 6 / 0 |
| 52 | [c77a16b](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/c77a16bb241dd8be9d769d117a02ffa90fb22911) | 0.2.1 | 220 / 0 † | 9 / 6 / 0 |
| 53 | [1ce580d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1ce580d823e37a49a1f8ea03067f6c9a1953005a) | 0.2.1 | 221 / 0 † | 9 / 6 / 0 |
| 54 | [80995bd](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/80995bd4d8e2879053f44fbc093fe9502b781886) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 55 | [8afbbc8](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/8afbbc8eb4be7a2518081c53a929c905be39be73) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 56 | [7eab656](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/7eab65679cb451f46529f2dac2d8fa8fcd48e7f1) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 57 | [9aad9a2](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/9aad9a228ce2dafd3d2b991884961dcb765f8b81) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 58 | [18c0ad6](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/18c0ad63d55365d46f7c54126c2dc3d67457138a) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 59 | [04a8b38](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/04a8b382362e74d04ce01d6fce8933039f970df0) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 60 | [cf6e685](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/cf6e685bafea90e56c05c7969075926371a8738c) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 61 | [fd5ddec](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/fd5ddec50438d9a5ccd089757bf2fff5cb955871) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 62 | [ec7d47d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/ec7d47db81506d7d6e1faf5b4175f7083600ee23) | 0.2.1 | 222 / 0 † | 9 / 6 / 0 |
| 63 | [db86730](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/db867309db0f787493363f8daf09d21250858a47) | 0.2.1 | 223 / 0 † | 9 / 6 / 0 |
| 64 | [e76e330](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e76e33078b45c608a21f385908fa3470d351ac4f) | 0.2.1 | 224 / 0 † | 9 / 6 / 0 |
| 65 | [1237e01](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1237e0166d914459e7191b33f5bae438a529dde5) | 0.2.1 | 225 / 0 † | 9 / 6 / 0 |
| 66 | [0f27187](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/0f27187293b979c84cb3d85db58307d6673f7fcb) | 0.2.1 | 226 / 0 † | 9 / 6 / 0 |
| 67 | [b8b5e61](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b8b5e618c05ca23b43badd351f666f08c5591dbc) | 0.2.1 | 227 / 0 † | 9 / 6 / 0 |
| 68 | [5d63736](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/5d637364a91aa12df5e3991734d5841712378d86) | 0.2.1 | 228 / 0 † | 9 / 6 / 0 |
| 69 | [d968979](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/d96897950c1e4056dc28baf4df68ab415be4a4b4) | 0.2.1 | 229 / 0 † | 9 / 6 / 0 |
| 70 | [080d34d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/080d34da41eeb48160927a68566cd63542d8d659) | 0.2.1 | 230 / 0 † | 9 / 6 / 0 |
| 71 | [b232d99](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/b232d99657c3ab3aa0ffd9f06bfaad1a8d3181a2) | 0.2.1 | 231 / 0 † | 9 / 6 / 0 |
| 72 | [3b6155d](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/3b6155db75e9f4a6237be7e4963f5926784f5ca2) | 0.2.1 | 232 / 0 † | 9 / 6 / 0 |
| 73 | [835bc9e](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/835bc9e4d55ffa0a1c3a9851d79387ced084395c) | 0.2.1 | 233 / 0 † | 9 / 6 / 0 |
| 74 | [1bd00b7](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/1bd00b733e1eda5cb89c6d4c8288cb1ef4608324) | 0.2.1 | 234 / 0 † | 9 / 6 / 0 |
| 75 | [9b5ab7e](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/9b5ab7e3973349fe95a02dcd510482b47e3cd433) | 0.2.1 | 235 / 0 † | 9 / 6 / 0 |
| 76 | [c52141c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/c52141c50cb2b060fb6516d1fab640f79a0603f5) | 0.2.1 | 236 / 0 † | 9 / 6 / 0 |
| 77 | [089ec79](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/089ec79fee53ba64ef7bb4f7790ac62ab2f19735) | 0.2.1 | 237 / 0 † | 9 / 6 / 0 |
| 78 | [7d3187c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/7d3187c75ead857a688c7174c7a7ec81923d8c5f) | 0.2.1 | 238 / 0 † | 9 / 6 / 0 |
| 79 | [d1cc16a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/d1cc16aa651d387906ad1432026062202c962f65) | 0.2.1 | 245 / 0 † | 9 / 6 / 0 |
| 80 | [0888f31](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/0888f31197b829693506b5b74a8c1681ba0ca453) | 0.2.1 | 245 / 0 † | 9 / 6 / 0 |
| 81 | [a2ecf84](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/a2ecf847c6868638f12f45028e42567826172ee7) | 0.2.1 | 252 / 0 † | 9 / 6 / 0 |

</details>

<details>
<summary>V3 与 V4 · 第 82–94 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 82 | [2f90577](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2f905779b56823ff88988e5b3a33d828362de3e2) | 0.3.0 | 61 / 0 † | 14 / 21 / 38 |
| 83 | [f961c89](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f961c8948ce744383e69cc33289eac62686ce5a8) | 0.3.0 | 63 / 0 † | 14 / 21 / 38 |
| 84 | [548d7f6](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/548d7f6050366e569ee61f3579be855d23ee4f35) | 0.3.0 | 68 / 0 † | 15 / 20 / 38 |
| 85 | [aaadb3e](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/aaadb3e265d554430d185b4f877bae02312b01e6) | 0.3.0 | 68 / 0 † | 15 / 20 / 38 |
| 86 | [2c19f8c](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2c19f8cf0cb925a189941e2c034bb1643a7b3668) | 0.3.0 | 69 / 0 † | 15 / 20 / 38 |
| 87 | [2ef5bab](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2ef5bab546564660815a31bd437ffbdaea140657) | 0.3.0 | 70 / 0 † | 15 / 20 / 38 |
| 88 | [dfcd03a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/dfcd03a0997631eb9396792ea7a08fbdf3441d8d) | 0.3.0 | 70 / 0 † | 15 / 20 / 38 |
| 89 | [9f014f8](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/9f014f8323e2ec4a9a232781c9b0c851605527d5) | 0.3.0 | 70 / 0 † | 15 / 20 / 38 |
| 90 | [2d03e1a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2d03e1a1bcfe376f1b64bca6864aea471e46e901) | 0.3.0 | 70 / 0 | 15 / 20 / 38 |
| 91 | [2348bc0](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2348bc09aaa2e9d07f3db4b438556e7d233dbb27) | 0.3.0 | 70 / 0 | 15 / 20 / 38 |
| 92 | [26526e5](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/26526e56447bb60cbaffeb9ee2e5ec5ac6551266) | 0.4.0 | 81 / 0 | 21 / 26 / 26 |
| 93 | [286e430](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/286e430ff199371f63df88dc9e84d501ecadc81f) | 0.4.0 | 81 / 0 | 21 / 26 / 26 |
| 94 | [abdd81b](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/abdd81bf644f12ba42d61fde962428b9ebe631e9) | 0.4.0 | 81 / 0 | 21 / 26 / 26 |

</details>

<details>
<summary>PR 1 测试分支 · 第 95–98 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 95 | [0bf192f](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/0bf192fbbfd0de5b8dc419b8326d10ea71655b75) | 0.4.0 | 81 / 0 | 21 / 26 / 26 |
| 96 | [2b1e3f6](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2b1e3f6ce80fb956ebaa499e3042557162038bdc) | 0.4.0 | 83 / 0 | 21 / 26 / 26 |
| 97 | [f3dca63](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/f3dca634aded4f73583233e3157a8093d1a906d3) | 0.4.0 | 83 / 0 | 21 / 26 / 26 |
| 98 | [e419686](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/e4196869347d24b59b15e23d9cbd63da521efab8) | 0.4.0 | 83 / 0 | 21 / 26 / 26 |

</details>

<details>
<summary>V5 与 V5.1 · 第 99–100 项</summary>

| 序号 | 提交 | 插件版本 | 原测 | 补测 |
|---:|---|---|---:|---:|
| 99 | [3c4070a](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/3c4070a8c1011ea4d20f71569b26eae1e32242d3) | 0.5.0 | 91 / 0 | 26 / 34 / 13 |
| 100 | [2eefb71](https://github.com/songtaoluo007-maker/agent-for-klayout/commit/2eefb7116caf72e760a049fe2a132d4bd7d37d8f) | 0.5.1 | 120 / 0 | 32 / 41 / 0 |

</details>

[返回项目首页](../README.md) · [能力与安全边界](capability-boundary.md) · [V3 测试报告](test-report-v3-20261207.md) · [V4 更新说明](release-notes-v4.md) · [V5 更新说明](release-notes-v5.md)
