# Agent Channel for KLayout · v0.5.8 七轮红队不变量级总清扫封版报告（Final RC）

[返回项目首页](../README.md) · [v0.5.7 六轮整改](red-team-remediation-v0.5.7.md) · [v0.5.6 第六轮独立红队复验](red-team-retest-v0.5.6.md) · [v0.5.5 第五轮独立复验](red-team-retest-v0.5.5.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **封版版本**：`v0.5.8`（`grain 0.5.8` · Release Candidate）  
> **整改目标**：在 P0 已全面清零的基础上，围绕第七轮独立红队指出的 **4 组剩余问题（P1×3 + P2×1）**，不再逐条打补丁，而是对全片/局部 DRC 缓存状态机、2D 精确多边形/孔洞/路径层次归属、撤回/重做回执丢失实时对账、以及超过 24 簇计数与异常摘要解析做**不变量级全覆盖审计与收口**（此前全部十二份历史复验与整改文档保持原样未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Polygon` 凹角 L 形层次归属、`pya.Manager` 重做丢回执实时对账、以及原生 Qt `MainWindow` 30 违例簇卡片渲染验证）。

---

## 一、4 组不变量级总清扫对照

| 优先级 | 第七轮发现的问题域 | v0.5.8 不变量级根治 | 改动文件 | 复验结果 |
|---|---|---|---|---|
| **P1** | **手工改图后追加局部 DRC，修复计划仍可能沿用旧坐标** | 确立单一缓存状态机不变量：**仅当 `ctx.last_drc_report` 被全新的全片 DRC 报告对象替换时**，才将当前实时 `(geom_hash, edit_sig, revision)` 写入 `drc_cache`；局部 `clip_bbox_um`、`code` 中显式 Ruby `clip(...)`、失败的 `drc_run`、已回滚的 `drc_apply_fix` 与复用缓存的 `drc_repair_plan` **均绝不重戳旧报告指纹**。若手工改图后再跑局部/失败 DRC，当场核验并清空过期全片报告，确保同轮与跨轮 `drc_repair_plan` 自动重跑全片 DRC 获取新坐标；`drc_apply_fix` 在仅做局部复核或免复核写图后同样立即失效全片缓存 | `harness.py`、`tools/verify.py`、`tools/drc_repair.py` | 单测覆盖手工移位+`clip_bbox_um`、显式 `clip(...)`、失败 `drc_run` 同轮/跨轮全刷新 |
| **P1** | **同层无关图形及 L 形图形仍可能干扰子单元违规归属** | 废弃宽松 AABB 与 50 nm 容差，新增纯 Python **精确 2D 几何归属判定**（`_shape_touches_box_exact`、`_point_in_polygon_with_holes`、`_seg_to_seg_dist`、`_shape_participates_in_violation`），容差收紧至 `2 * dbu`（2 nm）：精确排除凹角 L/U 形多边形、带孔环形多边形（`holes_dbu`）、折线路径（`path`）、近邻非违例同层矩形（如 30 nm 旁观图形）、仅碰 `edge-pair` 端点的角接触图形，以及当 `cluster["layers"]` 为空时从 `ctx.last_drc_code` 提取 `input(L, D)` 过滤异层直属图形；同步覆盖 `drc_repair_plan`、`drc_batch_auto_fix` 与候选菜单筛选 | `tools/drc_repair.py`、`tools/rdb_parser.py` | 单测覆盖 L 形、带孔环、折线、30 nm 旁观、角接触、异层及真实平级对照 + **KLayout `0.30.13` 原生 `pya.Polygon` L 形实机通过** |
| **P1** | **重做成功但回执丢失时，实际净撤回步数与提示不一致等** | 在 `_auto_redo_and_reply()` 与 `use_step_chain`/单步撤回中引入**回执丢失实时对账状态机**：①无论 `edit.redo` 是否超时/报错，一律执行实时画布与 `edit.status` 回读——若已无损恢复至点击前状态（`chk_hash == pre_rev_hash` 且栈顶一致），诚实对账返回 `blocked_transaction_mismatch`、`undone=0`、`restoredViaRedo=True`、`receiptLostReconciled=True`；②若回读证实重做未生效（`chk_hash == pre_redo_hash`），报精确 `undone` 与 `undoneConfirmed=True`；若超时且无法确认中间态，绝不编造步数而是明确报 `canvasState="unknown", undoneConfirmed=False`；③`edit.undo` 丢回执时同样回读对账真实已完成步数，若发现丢回执的撤回已弹出错误事务，当场触发自动 `edit.redo` 恢复 | `acp_server.py`、`dock.py` | 单测覆盖重做丢回执、重做前超时、双重超时、两步撤回丢回执与错弹丢回执自恢复 + **KLayout `0.30.13` 原生 `pya.Manager` 实机通过** |
| **P2** | **超过 24 个违规簇时总数显示失真，以及异常摘要误判** | ①新增 `cluster_violations_with_meta()` 返回真实 `total_clusters` 与 `clusters_truncated`（不再因 `max_clusters=24` 截断丢失 30+ 簇真实总数），全链路透传 `total_clusters` 与 `clusters_is_lower_bound` 至 `drc_run` 回执/摘要、`make_drc_clusters`、`dock.py`、Qt 卡片标题与 Markdown 导出；②`parse_lyrdb_xml()` 校验根节点必须为 `report-database`；`parse_klink_rdb_summary()` 全量审查所有总数字段（移除提前 `break` 防止冲突字段漏检），严格拒绝非 list 的 `categories`/`items`/`children`、非 dict 明细、显式 `ok=false`/`status="error"`/`exception`、0 违例下的任何截断标记以及显式 `subcategories_checked=false` | `tools/rdb_parser.py`、`tools/verify.py`、`events.py`、`dock.py`、`ui/timeline.py`、`session_store.py` | 单测覆盖 30 簇全链路 + 16 项异常摘要样本 + **KLayout `0.30.13` 原生 Qt 30 簇卡片实机验证** |

---

## 二、验证结论汇总

1. **自动化单元测试**：**166 / 166 全部通过**（含原 120 项 + 七轮累计新增 46 项红队对抗与不变量回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - **原生 `pya.Polygon` L 形层次归属实机**：`TOP` 放置凹角 L 形 `3/0` 多边形包住 `SUB_IN_POCKET` 内的 20 nm 间距违例，`drc_repair_plan` 返回 0 个顶层候选并准确提示切入 `SUB_IN_POCKET`。
   - **原生 `pya.Manager` 重做丢回执对账实机**：删 A 重画 A 后点 B，在真实 `mgr.redo()` 执行完毕后注入 `TimeoutError` 丢失回执，服务端经实时画布与栈顶回读准确对账为 `blocked_transaction_mismatch`、`undone=0`、`restoredViaRedo=True`、`receiptLostReconciled=True`，真实 `pya.Layout` 中 A 与 B 均完好保留。
   - **原生 Qt `MainWindow` 30 违例簇卡片实机**：渲染标题实测为 `⚠  DRC 检出 30 项违例（共 30 个违例簇，当前展示前 8 个）`（未截断为 24）。
   - 前六轮全部原生验证项继续 100% 通过。
