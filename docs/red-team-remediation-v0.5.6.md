# Agent Channel for KLayout · v0.5.6 五轮红队高危问题闭环报告

[返回项目首页](../README.md) · [v0.5.5 第五轮独立红队复验](red-team-retest-v0.5.5.md) · [v0.5.5 四轮整改](red-team-remediation-v0.5.5.md) · [v0.5.4 第四轮独立复验](red-team-retest-v0.5.4.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **闭环版本**：`v0.5.6`（`grain 0.5.6`）  
> **对照依据**：独立红队第五轮复验报告 [docs/red-team-retest-v0.5.5.md](red-team-retest-v0.5.5.md)（`89b7b12`，此前全部九份历史复验与整改文档完整保留未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Manager` 穿插手改/删后重画、`pya.CellInstArray` 层次版图 `TOP -> SUB` 与 `pya.ReportDatabase` 父子分类双违例实机验证）。

---

## 一、五轮复验 3 组核心问题（15 项未达预期）逐项根治对照

第五轮独立复验确认前四轮核心场景（含二轮补测 `25/25`、四轮双文档 18 步联测 `7/7`、新版撤回 `10/10` 及平级版图 DRC 缓存 `12/12`）均已稳定通过；同时在新增 82 项对抗检查中暴露出 **3 组深层工程边界（15 项未达预期）**。v0.5.6 逐项从架构层根治：

| 优先级 | 五轮复验问题（15 项） | v0.5.6 根因修复 | 改动文件 | 复验结果 |
|---|---|---|---|---|
| **P0（7 项）** | **撤回误删**：①一轮多步中穿插手工编辑（`A→M→B`、`A→M→B→C`）或写 B 前主窗口撤掉 A 后点整轮撤回误删手工/前序图形（3 项）；②画布最终图形相同但事务顺序改变（删 A 重画 A、跨层同位置删重画、撤两步后按 `B→A` 重画）点 B 误撤重画的 A 并误标 B 与触发负反馈（3 项）；③撤回前 `shape.query` 超时退回仅凭标签判断误撤 A（1 项） | ①`AgentHarness` 为每次写入建立**逐写步前后态事务链 `write_steps`**（记录每步 `pre_geom_hash` / `post_geom_hash` / `pre_edit_sig` / `post_edit_sig` / `undo_steps` / `post_undo_label`）并在每次后续写入前校验区间连续性；穿插手工改图或中途外部撤销直接置 `turn_contiguous=False`，`_handle_revert_turn()` 在弹栈前拦截（`blocked_interleaved_edit`, `undone=0`）；②正常验证路径改为**逐写步撤后前态核验 + 自动重做恢复**：每弹一步立即比对实时画布指纹与该步 `pre_geom_hash`，若不符（覆盖删重画、跨层重排、`B→A` 重排乃至写后毫秒级竞态）立即调用 `edit.redo` 无损恢复原画布，返回 `blocked_transaction_mismatch`（`undone=0, restoredViaRedo=True, stackVerified=False, turnReverted=False`），零图形丢失、不误标卡片、不触发负反馈（后续即使用户显式选强制确认也严格保持 `forced_unverified`）；③已有 `post_geom_hash` 时若撤回前 `shape.query` 失败/超时直接 **fail-closed** 返回 `blocked_unverified_stack`（`undone=0`），绝不退回盲信标签 | `events.py`、`harness.py`、`acp_server.py`、`dock.py`、`tools/verify.py` | 单测覆盖全部 7 项攻击 + 竞态 + 强制确认 + 正常多轮/跨层/撤重做/多步对照全过 + **KLayout `0.30.13` 原生 `pya.Manager` 实机全过** |
| **P1（3+1 项）** | **层次版图 DRC 缓存与实例查询参数错配**：①本机 KLink 0.7.0 `instance.query` 要求 `parent` 而插件误传 `cell`，触发 `KeyError('parent')` 且被捕获吞掉仍标 `complete=True`；②`shape.query` 仅查顶层 `TOP`，子单元 `SUB` 补缝/撤销/重做（保持 `SUB` 外框与实例不变）时 `TOP` 缓存未失效（第 22/33/36 步）；③第 21 步 `TOP` 无直接金属却返回 3 个顶层候选未拦入 `SUB` | ①对齐 `verify.py` 与 `drc_repair.py` 所有 `instance.query` 调用参数为 KLink 0.7.0 契约 **`"parent": cell`**；②`capture_cell_geometry_fingerprint()` 升级为**全层次递归 BFS 指纹**（遍历所有可达子单元，上限 `max_cells=64` 防环，逐单元哈希直属图形与子实例）；任意 `instance.query` 报错或截断均如实标记 `complete=False, instance_query_failed=True` 并在 `harness.py` 强制刷新 DRC；③`drc_repair.py` 在 `local_shapes` 为空且 `instance.query` 命中子实例时返回 0 个顶层候选并明确提示切入 `SUB`，`instance.query` 自身异常时亦 fail-closed 拒绝在顶层糊补丁 | `tools/verify.py`、`tools/drc_repair.py`、`harness.py` | 严格模拟 `KeyError('parent')` 单测全过（第 21/22/33/36 步与异常诚实态）+ **KLayout `0.30.13` 原生 `pya.CellInstArray` (`TOP -> SUB`) 实机全过** |
| **P1（5 项）** | **报告计数边界**：①父分类 `Metal` 与子分类 `Metal.Spacing` 各 1 条违规时，KLink 0.7.0 JSON（`summary` 与 `full`）均仅报 `1` 且未提示总数可能不完整（2 项）；②两个 0 计数分类仅一个声明 `children: []`、另一分支未知仍判 0 违规通过（1 项）；③`subcategories_checked: "false"` 文本被 `bool()` 误判为真而通过（1 项）；④仅含 `rdb_num_items=2` 与分类计数 `1`、缺 `total_items` 时只报 `1`（1 项） | ①`parse_klink_rdb_summary()` 仅接受严格 Python 布尔值 `is True` 确认 `subcategories_checked`/`recursive_categories`（拒绝 `"false"`）；②改为**递归逐分支覆盖校验**（要求每个声明分类及其下级均明确提供子分类列表，或具备 `rdb_num_items`/严格布尔确认）；③无条件用 `rdb_num_items > total` 向上校准总数（不依赖 `total_items` 是否出现）；④当纯 KLink JSON 返回正数（`>= 1`）但缺少完整 `.lyrdb` 与子分类核对证明时，保留 `verify_status="failed"` 并显式输出 `count_complete=False, count_is_lower_bound=True, unverified_subcategories=True` 及中文提示 **「检出至少 N 项违例（仅收到 KLink 顶层摘要，子分类未核实，总数待核实，请查看完整 .lyrdb）」** | `tools/rdb_parser.py`、`tools/verify.py` | 单测覆盖全部 5 项 + 对照全过 + **KLayout `0.30.13` 原生 `pya.ReportDatabase` 父子双违例实机验证（XML=`2`，JSON 下界=`至少 1 项`）** |

---

## 二、验证结论汇总

1. **自动化单元测试**：**157 / 157 全部通过**（含原 120 项 + 五轮累计新增 37 项红队对抗回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - **原生 `pya.Manager` 穿插手改与删后重画**：`A → Manual_M_Live → B` 中 `turn_contiguous=False`，点击撤回被 `blocked_interleaved_edit` 拦截（`undone=0`，3 个图形全部完好）；两轮写完 A、B 后删除 A 再按原坐标与同名事务重画 A，点击 B 触发撤后前态不符并自动 `edit.redo` 恢复原画布（`blocked_transaction_mismatch`, `undone=0`, `restoredViaRedo=True`，A 与 B 均保留）。
   - **原生层次版图 `TOP -> SUB`（`pya.CellInstArray` + `Region.space_check(30)`）**：`TOP` 无直接图形、违例在 `SUB` 内；`drc_repair_plan` 对齐 `instance.query(parent="TOP")` 返回 0 顶层候选并指向 `SUB`；在 `SUB` 内补缝、撤销、重做（保持 `SUB` 外框与 `TOP` 实例不变）均通过递归指纹失效缓存并自动触发新 `drc_run`。
   - **原生 `pya.ReportDatabase` 父子双违例**：向 `Metal` 与 `Metal.Spacing` 各插入 1 条违例并导出 `.lyrdb`，XML 完整读取精确为 `2`；对应 KLink 0.7.0 顶层 JSON 摘要诚实标注 `violations=1, count_is_lower_bound=True, unverified_subcategories=True`。
   - 前四轮原生验证项（`fanout_bundle` 四组 `pya.Region`、双未保存标签页隔离、同名事务防护、`net_trace` 断口及 Qt GUI 冒烟）全部继续通过。
