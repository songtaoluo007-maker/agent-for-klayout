# Agent Channel for KLayout · v0.5.3 二轮红队边界缺陷闭环报告

[返回项目首页](../README.md) · [v0.5.2 独立红队复验](red-team-retest-v0.5.2.md) · [v0.5.2 首轮整改说明](red-team-remediation-v0.5.2.md) · [v0.5.1 基线红队报告](red-team-review-v0.5.1.md)

> **闭环版本**：`v0.5.3`（`grain 0.5.3`）  
> **对照依据**：独立红队二轮复验报告 [docs/red-team-retest-v0.5.2.md](red-team-retest-v0.5.2.md)（`4da5c6a`，历史原文完整保留未修改）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（真实多标签未保存版图 + 原生 `pya.Region` / `pya.Manager` / Qt GUI）。

---

## 一、二轮复验 6 组待复核项逐项闭环表

v0.5.2 首轮整改已将原始 73 项验收中的全部可执行项归零（69 通过，0 失败，另 4 项为旧测试夹具未注入 `_pya_layout_path` 中断），且 6 组达到样例通过；二轮独立复验在新增 25 项高强度对抗测试中发现了 **6 组剩余边界漏洞**。v0.5.3 对这 6 组边界及旧夹具兼容性实施全量根治：

| 组号 | 二轮复验暴露的边界场景 | v0.5.3 根因修复 | 改动文件 | 复验结果 |
|---:|---|---|---|---|
| **1** | 宿主省略 `undo_label` 时跳过栈顶归属校验，自动弹出手工编辑并记录负面学习反馈；旧测试夹具独立加载 `_revert_checkpoint` 时缺少 `_pya_layout_path` | `_handle_revert_turn()` 在 `edit.status` 缺失或未返回 `undo_label`（或检查点缺少 `expectedUndoLabel`）且非 `force=True` 时，**直接暂停自动撤回**（`status="blocked_unverified_stack", requiresConfirm=True, undone=0`），零 `edit.undo`、零负面学习记录；侧栏弹出手工确认框，用户明确确认后才传 `force=True` 且仍不写未核实负面反馈；`_revert_checkpoint()` 安全回退检查 `globals()` 避免旧夹具中断 | `acp_server.py`、`acp_client.py`、`dock.py` | 单测通过（含未核实暂停 + 显式 `force`） |
| **2** | 同轮 `写入 → DRC(1 违例) → 远处新写入 → 网格检查通过` 时，新写入清空了 `verify_by_category`，导致整轮显示 `passed` | 新写入不再清空未决失败/警告类别：仅作废旧 `passed` 项，将未决项转为 `status="needs_recheck"`（保留 `prior_status` 与 `stale=True`），使整轮结论保持 `incomplete`（绝不报 `passed`），同时独立展示 `geometry: passed`，直至原有未决类别被复查关闭 | `harness.py` | 单测 4 组完整顺序矩阵通过 |
| **5** | 宿主返回空摘要对象 `rdb_summary: {}`（或无总数的 `{"categories": []}`）仍被解析为 0 违例通过 | `parse_klink_rdb_summary()` 强制要求存在明确的非负整数违例总数键（`total_items`/`total_violations`/`total`/`count`）或非空分类/明细；空字典 `{}` 或缺少总数的空结构直接返回 `ok=False`，`drc_run` fail-closed（`verify_status="failed"`） | `tools/rdb_parser.py` | 单测通过（空 `{}` 与无总数均拦截，明确 `0` 通过） |
| **7** | 同轮内 `DRC(1 违例) → 填合断口 → 同轮直接请求 drc_repair_plan` 未清空 `ctx.last_drc_report`，仍返回改图前旧候选 | `harness.py` 在同轮任意写操作（除 `drc_apply_fix`）递增修订号时**立即清空 `ctx.last_drc_report = None`** 并标旧会话缓存（保留 `last_drc_code`），使同轮与跨轮紧随其后的 `drc_repair_plan` 均自动复跑最新 DRC，填合后返回 0 违例无旧候选 | `harness.py`、`tools/drc_repair.py` | 同轮 + 跨轮 4 轮连续单测全通过 |
| **9** | `fanout_bundle` 写后回读为空时总状态仍报 `passed`；回读返回相同数量的无关矩形时反而报 `verified=True` | 新增 `_verify_post_write_routes()` 将**规划几何通过 (`planning_verified`)** 与**写后回读核实 (`post_write_readback`)** 彻底分离：逐条 1 对 1 核对目标图层、路径顶点（含反向）、线宽与四边包围框（多折线拒绝用普通矩形顶替）；空回读返回 `status="unverified", verify_status="incomplete"`，无关图形返回 `status="mismatch", verified=False, verify_status="failed"` | `tools/route.py` | 单测（精确/空回读/无关矩形三情景）+ **KLayout `0.30.13` 原生 `verified` 实机通过** |
| **11** | 同一侧栏切换两份未保存文档（尤其单元名同为 `TOP` 时）未携带稳定 `docId`，沿用前一份项目记录 | `_pya_canvas_state()` 新增 `_resolve_unsaved_doc_id(view, cv)` 按真实 `cv.layout()` / `view` 派生稳定 `doc_id`（同未保存文档切单元 `TOP→SUB` 保持不变，切换另一未保存标签即使同为 `TOP` 也立即变化），并全链路接入 `_last_canvas_sig`、侧栏切签时间线隔离、`AcpClient`（`session/new` / `sync_context` / `prompt` / `revert_turn`）与 `SessionStore(..., doc_id=...)` | `dock.py`、`acp_client.py`、`acp_server.py` | 单测 + **KLayout `0.30.13` 真实双未保存标签页（同 `TOP` + 切 `SUB`）实机通过** |

---

## 二、验证结果汇总

1. **自动化单元测试**：`147 / 147` 全部通过（含原有 120 项 + 首轮红队回归 21 项 + 二轮对抗边界回归 6 项，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 实机原生验证（`EXIT=0`）**：
   - `fanout_bundle` 四组原生 `pya.Region`：`STRAIGHT` 与 `KEEPOUT` 均为 `0.0 µm²` 重叠、`0` 处 3 µm 间距违例、且写后真实 `shape.query` 回读 `readback_status="verified"`；`SWAPPED` 与 `LENGTH` 均提交前 fail-closed 写入 `0` 条图形。
   - 真实多标签未保存文档隔离：`mw.create_layout(1)` 创建两份均名为 `TOP` 的未保存版图，Tab A 切单元 `TOP → SUB` 保持 `doc_id_a` 恒定，切至 Tab B 生成独立 `doc_id_b` 且零串台，切回 Tab A 精准恢复原对话记录。
   - 原生 `pya.Manager` 撤销栈、`net_trace` 1 nm / 20 nm 断口、以及真实 Qt GUI（过期卡禁点 + 异插件 `Agent` 停靠窗隔离）全部通过。
