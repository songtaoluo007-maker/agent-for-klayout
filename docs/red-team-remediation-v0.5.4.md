# Agent Channel for KLayout · v0.5.4 三轮红队组合边界闭环报告

[返回项目首页](../README.md) · [v0.5.3 第三轮独立红队复验](red-team-retest-v0.5.3.md) · [v0.5.3 二轮整改说明](red-team-remediation-v0.5.3.md) · [v0.5.2 独立复验](red-team-retest-v0.5.2.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **闭环版本**：`v0.5.4`（`grain 0.5.4`）  
> **对照依据**：独立红队第三轮复验报告 [docs/red-team-retest-v0.5.3.md](red-team-retest-v0.5.3.md)（`0c74d46`，历史原文与之前全部四份红队/整改文档均保持零改动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（真实双未保存标签页 + 原生 `pya.Region.space_check` / `pya.Manager` / Qt GUI）。

---

## 一、三轮复验 3 项待跟进问题逐项根治对照

v0.5.3 已令二轮 6 组整改原场景全部通过；第三轮新增 29 项跨特性组合对抗测试中，发现最后 **3 项微边界问题**（外加旧提取夹具缺 `_resolve_unsaved_doc_id` 兼容问题）。v0.5.4 逐项根治如下：

| 序号 | 三轮复验问题 | v0.5.4 根因修复 | 改动文件 | 复验结果 |
|---:|---|---|---|---|
| **1（优先）** | 未保存双文档 A/B（同为 `TOP`）共享 `drc_cache["unsaved"]`：切到 0 违规的 B 出现 A 的修复候选，B 跑完 DRC 切回 A 后 A 的候选消失 | `AgentHarness` 跨轮 `revisions` 与 `drc_cache` 键由 `normalize_layout_path()` 改为唯一文档标识 **`self.store.project_id`**，并同时校验活动单元名 `cell`；A/B 双向切换彻底隔离 | `agent_core/harness.py` | 单测 + **KLayout `0.30.13` 真实双未保存标签页原生 `Region.space_check(30)`（A=1 vs B=0）双向切换实机通过** |
| **2** | 宿主省略 `undo_label` 时用户点击手工强制撤回，弹出手工编辑后服务端与侧栏仍把 B 标为已撤回并可能重新启用 A | 区分「撤销了几步」与「是否核实归属」：当 `force=True` 且 `stackVerified=False` 时，服务端返回 `status="forced_unverified", turnReverted=False`，**不将 `tracked_entry["reverted"]` 置真**，也不记负面学习反馈；侧栏仅如实回报实际弹出步数，保留 B 未撤回待核对状态，**不重新启用 A** | `agent_core/acp_server.py`、`agent_channel/dock.py` | 单测通过（强撤后 B 保持 `reverted=False`，再点 A 仍被 `blocked_not_latest` 拦截） |
| **3** | 非标准异常 DRC 摘要 `{"categories":[{"name":"Space"}]}`（分类缺 `count`）与 `{"total_items":0.5}`（小数截断）被误判为 0 违规 | `parse_klink_rdb_summary()` 新增严格非负整数校验 `_parse_strict_nonneg_int()`，直接拒绝小数（`0.5` / `"0.5"`）、`NaN`/负数、布尔值，以及缺少有效 `count` 的分类项（即使同时附带 `total_items: 0` 也 fail-closed） | `agent_core/tools/rdb_parser.py` | 单测 6 组对照全通过（`0` 通过、`1` 报违规、空/小数/缺 `count` 全拦截） |
| **附** | 旧测试夹具仅提取 `_pya_canvas_state` 单函数时缺少 `_resolve_unsaved_doc_id` | `_pya_canvas_state()` 内置安全回退，独立调用时也能直接按 `id(cv.layout())` / `id(view)` 生成稳定 `doc_id` | `agent_channel/dock.py` | 单测 + 原生实机通过 |

---

## 二、验证结论汇总

1. **自动化单元测试**：**150 / 150 全部通过**（含原 120 项 + 首轮红队 21 项 + 二轮红队 6 项 + 三轮组合边界 3 项，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - 双未保存标签页（同 `TOP`，`3/0` 层 A 有 20 nm 缝隙、B 为整块矩形）：原生 `Region.space_check(30)` 实测 `A=1 / B=0`；按红队 4 步双向切签顺序验证，切到 B 返回 0 个来自 A 的候选，B 跑完 0 违规后切回 A 完整恢复 A 的 `C01` 修复候选。
   - `fanout_bundle` 四组原生 `pya.Region` + 写后真实 `shape.query` 回读、原生 `pya.Manager` 撤销栈、`net_trace` 1 nm / 20 nm 断口与 Qt GUI 冒烟全部继续通过。
