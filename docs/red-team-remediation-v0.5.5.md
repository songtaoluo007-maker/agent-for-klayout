# Agent Channel for KLayout · v0.5.5 四轮红队深层完整性闭环报告

[返回项目首页](../README.md) · [v0.5.4 第四轮独立红队复验](red-team-retest-v0.5.4.md) · [v0.5.4 三轮整改](red-team-remediation-v0.5.4.md) · [v0.5.3 独立复验](red-team-retest-v0.5.3.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **闭环版本**：`v0.5.5`（`grain 0.5.5`）  
> **对照依据**：独立红队第四轮复验报告 [docs/red-team-retest-v0.5.4.md](red-team-retest-v0.5.4.md)（`50a1dbe`，此前全部七份历史复验与整改文档完整保留未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Manager` 同名事务、`pya.Region`、`pya.ReportDatabase` 嵌套子分类与 Qt GUI）。

---

## 一、四轮复验 3 组核心问题逐项根治对照

v0.5.4 已令二轮补测达到 **25 / 25 全过**、三轮 3 项原场景全过；第四轮新增 45 项深度检查与 18 步跨功能联测暴露出 **3 组深层数据完整性与可信度问题**。v0.5.5 从底层根因一次性封堵：

| 序号 | 四轮复验问题 | v0.5.5 根因修复 | 改动文件 | 复验结果 |
|---:|---|---|---|---|
| **1（最高优先）** | **同名事务误撤**：A/B 两轮均带相同 KLink 描述 `klink: insert 1 mixed shapes on TOP`。①主窗口先撤 B 再点 B 误撤 A；②外部写同名 C 再点 B 误撤 C；③缺标签强撤 B 后恢复标签重试 B 误撤 A | 新增全层几何指纹 `capture_cell_geometry_fingerprint()`（对 `cell` 全部图层图形与子实例算规范化 SHA-256），写入每轮 `TurnCheckpoint` 与服务端栈项；`_handle_revert_turn()` 撤回前实时比对几何指纹 + `force_attempted` 锁 + `has_redo`/重名栈兜底，**三种错撤全部拦截 (`blocked_canvas_changed` / `blocked_unverified_stack`)**；同时正常顺序 `B→A` 及主窗口「先撤 B 再重做 B 后点 B」对照全部通过 | `tools/verify.py`、`events.py`、`harness.py`、`acp_server.py`、`dock.py` | 单测 5 情景全过 + **KLayout `0.30.13` 原生 `pya.Manager` 同名事务实机全过** |
| **2** | **DRC 缓存过期**：①宿主手工填缝（`1→0`）仍给旧候选；②宿主手工撤销补缝（`0→1`）未自动复查；③/④经 `session/revert_turn` 撤回（`0→1` 与 `1→0`）未递增修订号、仍沿用旧报告 | ①`session/revert_turn` 与 `history_undo_redo` 只要实际执行 `done > 0` 立即递增文档修订号并清空缓存报告（保留脚本）；②`drc_run` / `drc_apply_fix` / `drc_repair_plan` 同步缓存实时 `geom_hash` 与 `edit_sig`（`edit.status` 快照），每轮开局自动比对，任意宿主手工编辑/撤销/重做或 Agent 撤回均自动触发最新 DRC 复查 | `harness.py`、`acp_server.py` | 单测全部 4 行状态变化双向全过 |
| **3** | **DRC 摘要漏计与错误放行**：①KLink 0.7.0 `drc_m.py` 仅遍历顶层分类，`Metal → Spacing` 含 1 条违规的 JSON 摘要与空 `Metal` 完全一致；②摘要同时含 `error`/`items_error` 与 `total_items: 0` 仍判 0 违规 | ①`parse_klink_rdb_summary()` 遇任意 `error`/`items_error`/`categories_error` 立即 fail-closed（`verify_status="failed"`）；②支持递归累加 `sub_categories`/`children` 与 `rdb_num_items` 交叉核对；③无 `.lyrdb` XML 仅收 KLink 顶层 JSON 且存在 0 计数父分类（无子分类核对证明）时拒绝判 0 违规，诚实回报 `ok=False, verify_status="incomplete", unverified_subcategories=True`；有完整 `.lyrdb` XML 时精确区分空父分类 `0` 与子分类 `1` | `tools/rdb_parser.py`、`tools/verify.py` | 单测全过 + **KLayout `0.30.13` 原生 `pya.ReportDatabase` (`Metal -> Spacing`) 实机通过** |

---

## 二、验证结论汇总

1. **自动化单元测试**：**153 / 153 全部通过**（含原 120 项 + 四轮累计新增 33 项红队对抗回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - 同名事务 `pya.Manager` 实机：A (`x=0`) 与 B (`x=10`) 同名 `klink: insert 1 mixed shapes on TOP`；主窗口 `mgr.undo()` 撤 B 后点 B 被 `blocked_canvas_changed` 拦截（A 保持完好）；`mgr.redo()` 恢复 B 后点 B 正常撤 B 留 A；外部再写同名 C (`x=20`) 后点 B 被 `blocked_canvas_changed` 拦截（A/B/C 均完好）。
   - 原生 `pya.ReportDatabase` 实机：构建 `Metal -> Spacing` 含 1 条 `DEdgePair` 并落盘 `.lyrdb`，XML 完整解析准确报 `1` 违规；纯顶层 KLink JSON 摘要准确拒判 0 违规（`unverified_subcategories=True`）。
   - 双未保存标签页原生 `space_check` 隔离、`fanout_bundle` 四组原生 `pya.Region` + 写后回读、`net_trace` 断口及 Qt GUI 冒烟全部继续通过。
