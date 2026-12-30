# Agent Channel for KLayout · v0.5.7 六轮红队高压边界闭环报告

[返回项目首页](../README.md) · [v0.5.6 第六轮独立红队复验](red-team-retest-v0.5.6.md) · [v0.5.6 五轮整改](red-team-remediation-v0.5.6.md) · [v0.5.5 第五轮独立复验](red-team-retest-v0.5.5.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **闭环版本**：`v0.5.7`（`grain 0.5.7`）  
> **对照依据**：独立红队第六轮复验报告 [docs/red-team-retest-v0.5.6.md](red-team-retest-v0.5.6.md)（`bdaecd2`，此前全部十一份历史复验与整改文档完整保留未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Manager` 写前超时、`pya.CellInstArray` 101 实例 + 同层无关图形层次归属、以及真实 `MainWindow` Qt DRC 违例卡片渲染验证）。

---

## 一、六轮复验 5 组问题（12 项未达预期 + Qt 卡片簇数显示）逐项根治对照

第六轮独立复验确认第五轮全部 **15 项**核心整改均已达标（接入真实重做接口后五轮 81/82、无故障原生撤回恢复 17/17、层次缓存 44/44、原生报告计数 18/18 全部通过）；并在新增 122 项高压故障注入与边界检查中暴露出 **5 组精细边界问题**。v0.5.7 逐项根治：

| 优先级 | 六轮复验问题 | v0.5.7 根因修复 | 改动文件 | 复验结果 |
|---|---|---|---|---|
| **P0（1 项）** | **写入前读取画布超时后的组合误撤**：写 B 前 `shape.query` 超时导致 B 缺少 `pre_geom_hash`、仅有 `post_geom_hash`；随后删 A 原位同名重画 A，点 B 跳过前态核验误撤重画的 A 并返回 `completed` / `stackVerified=true` 且触发负反馈 | ①`capture_cell_geometry_fingerprint()` 在 `shape.query` 异常时显式标注 `error=True`，`harness.py` 在每条 `write_steps` 记录 `pre_geom_available`/`pre_geom_error`/`post_geom_error`；②`_handle_revert_turn()` 在弹栈前检查 `missing_pre_evidence`：只要宿主具备几何指纹能力（或写前发生读图异常）且任意写步缺少有效 `pre_geom_hash`，立即 **fail-closed** 返回 `blocked_unverified_stack`（`undone=0, requiresConfirm=True, stackVerified=False, turnReverted=False`），绝不误删、不误标、不记负反馈（强制确认后亦保持 `forced_unverified`）；③同步精细化轮内连续性判断，令「轮内手画 M 后立即撤销 M 再写 B」（`manual_then_undo`）保持干净连续栈 `[A, B]` 可正常撤回 | `tools/verify.py`、`harness.py`、`acp_server.py` | 单测覆盖写前超时+删重画、强制确认及 `manual_then_undo` 对照 + **KLayout `0.30.13` 原生 `pya.Manager` 实机通过** |
| **P1（2 项）** | **部分撤回与自动重做失败提示自相矛盾**：①两步撤回第 2 次 `edit.undo` 超时，已撤 1/2 步却只提示“已确认 0/1 步”；②发现错位后 `edit.redo` 超时，`recovery_failed` 提示前半句称“已恢复原状、净撤回 0 步”，后半句又写“净变动 1 步” | ①多步链中断时统一构造整轮级报错（同时汇报累计 `已累计完成 1/2 步` 与当前步骤超时详情，并置 `force_attempted=True`），`dock.py` 补充防遗漏进度前缀；②`_auto_redo_and_reply()` 仅接收原因文本，**只有在 `edit.redo` 与重做后画布几何回读双双确认通过后**才输出“已自动重做并经画布读回核实恢复原状（净撤回 0 步）”；失败时只输出唯一一致的“尝试自动重做恢复失败…实际净撤回 N 步”告警，零自相矛盾 | `acp_server.py`、`dock.py` | 单测逐字校验两条失败提示与真实画布步数完全一致 |
| **P1（2 项）** | **同一轮 DRC 后手工改图，旧候选延续到同轮及下一轮**：同轮 `drc_run` 后手工填缝（`1→0`）或手工撤销（`0→1`），再调 `drc_repair_plan` 未复查；且 `harness.py` 用新画布指纹覆盖旧报告缓存，导致下一轮仍沿用旧候选 | ①将缓存鲜活校验抽为 `_check_drc_cache_fresh()`，除轮初外在**同轮调用 `drc_repair_plan` / `drc_apply_fix` 前**立即重查实时几何与栈状态，变化时当场清空旧报告触发自动复检（`1→0` 与 `0→1` 双向即时刷新）；②仅当 `drc_run`/`drc_apply_fix` 或 `drc_repair_plan` 确实产生了新报告对象时才更新 `drc_cache` 的几何/栈快照，绝不再用新画布给旧报告盖新戳 | `harness.py` | 单测验证 `1→0` 与 `0→1` 同轮刷新 + 下轮延续全过 |
| **P1（2 项）** | **两类层次版图场景仍把子单元违规归到顶层**：①`TOP` 同层无关矩形落入 ±8 µm 查询窗导致跳过子实例检查；②`TOP` 含 101 个直接实例且目标排第 101 位，`limit=100` 截断未命中后仍给顶层候选 | ①将顶层参与判定收紧为**实际接触/重叠违例几何 `bbox_um`（±0.05 µm，排除文字与异层图形）的直属图形**，`context_window_um` 内的无关图形不再屏蔽 `SUB` 检查；②对 `instance.query` 传入 KLink 0.7.0 原生空间过滤 `bbox_um`（违例框 ±0.5 µm）与 `limit=5000`（一次命中第 101 位乃至更多实例），且若仍返回 `truncated=true` 则直接 fail-closed 暂停生成顶层候选（批量修复 `drc_batch_auto_fix` 同步加固） | `tools/drc_repair.py`、`tools/verify.py` | 单测覆盖同层无关图形、101 实例与 `truncated=true` + **KLayout `0.30.13` 原生 101 个 `pya.CellInstArray` 实机通过** |
| **P2（5+1 项）** | **合成摘要节点级遗漏与 Qt 卡片展示缺信息**：①2 例节点缺自身 `count` 但有 `children: []` 及 2 例节点/子项携带 `error`/`items_error` 放行 0 违规；②1 例带定位明细的下限回执 Qt 卡片仅显示“1 项”未标下限；③12 个分离违例簇仅显示前 8 个但标题未注明总数 12 | ①`parse_klink_rdb_summary()` 递归校验每个分类节点、后代及明细项的 `error`/`items_error`/`categories_error`，并强制要求每个分类节点声明自身有效整数 `count`（即使含 `children: []`）；②`make_drc_clusters()`、`verify.py`、`dock.py`、`timeline.py`、`session_store.py` 全链路透传 `totalClusters`、`shownClusters`、`countIsLowerBound` 与 `unverifiedSubcategories`，Qt 卡片标题如实展示「`至少 1 项违例（总数待核实）`」与「`共 12 个违例簇，当前展示前 8 个`」 | `tools/rdb_parser.py`、`events.py`、`tools/verify.py`、`dock.py`、`ui/timeline.py`、`session_store.py` | 单测全过 + **KLayout `0.30.13` 原生 Qt `MainWindow` 卡片标题实机核实通过** |

---

## 二、验证结论汇总

1. **自动化单元测试**：**162 / 162 全部通过**（含原 120 项 + 六轮累计新增 42 项红队对抗回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - **原生 `pya.Manager` 写前超时组合攻防**：写 B 前注入 `shape.query` 超时，删 A 原位同名重画 A 后点 B，返回 `blocked_unverified_stack`（`undone=0, stackVerified=False, turnReverted=False`），真实 `pya.Layout` 中 A 与 B 均完好保留。
   - **原生 `pya.Layout` 同层无关图形 + 101 个 `pya.CellInstArray` 实机**：`TOP` 放入 `x=4..5 µm` 同层矩形与 100 个干扰实例 + 第 101 个 `SUB_TARGET`，`drc_repair_plan` 返回 0 个顶层候选并准确指出 `SUB_TARGET`。
   - **原生 Qt `MainWindow` 违例簇卡片渲染实机**：12 违例 12 簇（展示 8 簇）标题实测为 `⚠  DRC 检出 12 项违例（共 12 个违例簇，当前展示前 8 个）`；下限 1 违例卡片标题实测为 `⚠  DRC 检出至少 1 项违例（总数待核实，聚为 1 个可定位违例簇）`。
   - 前五轮全部原生验证项继续 100% 通过。
