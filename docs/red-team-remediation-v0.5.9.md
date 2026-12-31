# Agent Channel for KLayout · v0.5.9 八轮红队 4 组剩余问题全量根治报告

[返回项目首页](../README.md) · [v0.5.8 七轮整改](red-team-remediation-v0.5.8.md) · [v0.5.7 六轮整改](red-team-remediation-v0.5.7.md) · [v0.5.6 第六轮独立红队复验](red-team-retest-v0.5.6.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **封版版本**：`v0.5.9`（`grain 0.5.9`）  
> **整改目标**：在保持 `0` 个 P0 的前提下，针对第八轮独立红队复验（受测提交 `91001ba`）指出的 **4 组问题（P1×3 + P2×1）**做根因级闭环整改：彻底根治跨单元（`TOP ↔ ALT`）DRC 报告与修复坐标混用、建立精确 KLayout `pya.Path` 端部延伸/平头折线与多实例逆变换归属判别、封堵全部重做回执异常分支的步数/提示不一致，以及补齐未定位违例簇下界、Markdown 导出与异常摘要校验（此前全部十三份历史复验与整改文档保持原样未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Layout` `TOP ↔ ALT` 切单元跨两轮复验、原生 `pya.Path` 平头折线与 `end_ext` 延伸 + `pya.ICplxTrans` 多实例归属判别、以及原生 `pya.Manager` 重做异常回执与读回超时对账）。

---

## 一、第八轮 4 组重点问题根因与闭环对照

| 优先级 | 第八轮发现的问题域 | 根因剖析与 v0.5.9 根治实现 | 改动文件 | 复验结果 |
|---|---|---|---|---|
| **P1** | **切换单元后可能引用其他单元的 DRC 报告和修复坐标**（实测切回 `TOP` 后连续两轮仍返回 `ALT` 违规坐标，偏移 12 µm） | **根因**：`drc_run` 之前未在执行前同步 `layout.info` 实时活动单元，导致轮内切单元或外部切单元后 `drc_cache` 将 `ALT` 的报告误挂在过期 `TOP` 单元键与 `H(TOP)` 指纹下；单槽缓存亦导致切回旧单元时反复命中跨单元报告。<br>**根治**：①`drc_run` 执行前立即 `ctx.refresh_layout_meta()`，优先按 `.lyrdb <top-cell>` → `drc.run.audited_cell` → 实时 `active_cell` 绑定 `report["cell"]`；②`harness.py` 将 `drc_cache[project_id]` 升级为**严格按单元隔离的 `by_cell[cell_name]` 映射**，在轮首、工具调用前及工具返回后强制同步实时活动单元并校对 `cached_cell == live_cell == rep_cell`（取消空单元跳过），写入/撤回时按文档清空全部单元槽；③`drc_repair.py` 新增 `_ensure_report_matches_live_cell()` 在 `drc_repair_plan`、`drc_apply_fix` 与 `drc_batch_auto_fix` 入口做双保险校验，并在自动复跑 DRC 后校验实际审计单元与当前活动单元一致（拦截硬编码其他单元的 standalone 脚本） | `harness.py`、`tools/verify.py`、`tools/drc_repair.py`、`acp_server.py` | 单测覆盖轮内切 `TOP→ALT→TOP` 连续两轮（零 12 µm 偏移）、回切 `ALT`、跨单元 `drc_apply_fix` 与 standalone 异单元拦截 + **KLayout `0.30.13` 原生 `TOP`/`ALT` `space_check` 实机通过** |
| **P1** | **路径端部延伸、平头折线及多实例归属误判** | **根因**：①旧版 `path` 用胶囊模型 `_point_to_seg_dist <= w/2`，导致平头折线（`bgn_ext=0, end_ext=0`）在端头虚增 `w/2` 圆形外凸，同时漏判 `end_ext > w/2` 的延伸路径；②多实例检查用宽松 `0.5 µm` 容差且只看外包 AABB，误把近邻无关实例、镂空 L 形/框形包装实例和异层实例一并归责。<br>**根治**：①新增 `_path_to_segment_polys_um()` 与 `_build_path_segment_polys()`，将 `pya.Path` 精确分解为逐段斜接/平头多边形；支持显式 `bgn_ext/end_ext/round` 字段，并在 KLink 0.7.0 省略延伸字段时**直接从真实 `bbox_dbu` 精确反推 `bgn_ext`/`end_ext`**（平头端零外凸、延伸端精准命中、`round=True` 半圆端帽精确裁角）；②新增 `_find_participating_instances()`，将实例容差收紧至 `max(2*dbu, 5 nm)`，过滤 `child_shapes_by_layer` 异层实例，按 KLayout `pya.ICplxTrans` 精确逆变换（含旋转/镜像/缩放及 O(1) 大阵列定位）切入子单元核实真实金属图形并递归穿透 `TOP → WRAP → LEAF` 多层嵌套，同时区分**单子单元内部违例**与**多子实例间布局违例** | `tools/drc_repair.py` | 单测覆盖平头折线、无字段 `bbox_dbu` 延伸反推、圆头端帽、4 实例（300 nm 旁观/镂空 L 框/异层/镜像真实子单元）、多层嵌套、双实例间违例与 100×100 阵列定位 + **KLayout `0.30.13` 原生 `pya.Path`/`pya.ICplxTrans` 实机通过** |
| **P1** | **重做回执异常时，实际净撤销步数与核实提示不一致** | **根因**：①`execute_verified_edit_steps()` 曾将空字典 `{}` 等异常回执误放行为 `done=1`；②`_auto_redo_and_reply()` 丢回执对账遗漏 `redo_status == "noop"`，且仅对 `timeout` 走 `unknown` 分支，导致 `ConnectionError`/`noop`/异常回执及 `redo_ok=True` 但重做后读图超时或栈顶不符时，误报自相矛盾的「实际净撤回 0 步，画布已发生变动」；③多步撤回缺少逐中间态 `chain_hashes` 对账。<br>**根治**：①`verify.py` 新增 `_classify_edit_step_receipt()`，将空 `{}`、非 dict、`ok=false`、缺字段回执显式标为 `status="error", receipt_anomalous=True`（绝不放行 `done=1`）；②`acp_server.py` 在 `use_step_chain` 记录每步 `step_chain_hashes`，将 `_auto_redo_and_reply()` 重构为完备三分支状态机：**任何重做异常（`timeout`/`error`/`partial`/`noop`/畸形回执）经实时画布+栈顶核实恢复原状即对账 `undone=0, restoredViaRedo=True`**；仅当实时哈希唯一命中 `chain_hashes[m]`（`1 <= m <= popped_n`）才报精确 `undone=m, undoneConfirmed=True`；其余全部场景（含重做成功但读图超时或栈顶不符）一律诚实报 `undoneConfirmed=False, canvasState="unknown"`（净撤回步数未知），彻底消灭自相矛盾提示 | `tools/verify.py`、`acp_server.py` | 单测覆盖空 `{}`/`None`/`ok:false` 拒收、`ConnectionError`/畸形 `{}`/`noop` 恢复对账、重做成功+读图超时、重做成功+栈顶不符、报错+读图超时、以及 2 步撤回 1/2 重做精确对账 + **KLayout `0.30.13` 原生 `pya.Manager` 实机通过** |
| **P2** | **违规簇下限失真、Markdown 导出及异常摘要误判** | ①`parse_lyrdb_xml()` 与 `parse_klink_rdb_summary()` 统计真实几何定位条数 `located_items`：当 `total_violations > 0` 且 `located_items < total_violations`（存在无几何违例项或明细截断）时，`drc_run` 自动置 `clusters_is_lower_bound=True` 并标注「至少 M 个违例簇」；②`render_transcript_markdown()` 修复 `drc_clusters` 导出：`rule_id` 缺失时回退 `categories`/`primary_kind`（消灭空 ``规则 `` ``），同时尊重 `clustersIsLowerBound`、未定位下界与超过 8 簇的「当前列出前 K 个」提示；③`parse_lyrdb_xml()` 拦截缺少 `<categories>/<cells>/<items>` 的空骨架 `<report-database/>`；`parse_klink_rdb_summary()` 移除子分类键提前 `break`（支持 `sub_categories: []` 与 `children` 共存），新增 `errors`（复数）、`incomplete`/`partial`/`timed_out`、异常 `status`、非布尔标志位、非法 `multiplicity` 以及 `rdb_num_items=0` 与显式 `subcategories_checked=false` 冲突拦截 | `tools/rdb_parser.py`、`tools/verify.py`、`session_store.py` | 单测覆盖 5 违例仅 2 条带几何下界、30 簇与下界 Markdown 导出、空骨架 XML、多键子分类节点与 10 类异常摘要样本全拦截 |

---

## 二、验证结论汇总

1. **自动化单元测试**：**170 / 170 全部通过**（含原 120 项 + 八轮累计新增 50 项红队对抗与不变量回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **KLayout `0.30.13` 原生实机复核（`EXIT=0`）**：
   - **原生 `pya.Layout` `TOP ↔ ALT` 跨单元复验**：在真实 `pya.Region.space_check(30)` 上，首轮从 `TOP` 切到 `ALT` 执行 `drc_run`（违规在 `x = 12.00 µm`），随后切回 `TOP` 连续两轮直接调用 `drc_repair_plan`，两轮均精确返回 `TOP` 自身坐标 `x = 0.00..0.02 µm`（零 12 µm 偏移）。
   - **原生 `pya.Path` 与 `pya.ICplxTrans` 多实例复验**：按真实 KLink 0.7.0 字段格式序列化原生平头折线 `pya.Path(..., 0, 0, False)` 与延伸路径 `pya.Path(..., 0, 2000, False)`，并在 `TOP` 中同时实例化镂空 L 框 `DECOY_WRAP`、异层 `DECOY_M1` 与镜像平移的 `SUB_TARGET`——平头折线不误掩护子单元且仅精准点名 `SUB_TARGET`；插入延伸路径后无需额外字段即可反推延伸并识别为顶层参与图形。
   - **原生 `pya.Manager` 重做异常回执复验**：在真实 `mgr.redo()` 后注入 `ConnectionError` 成功对账为 `undone=0, restoredViaRedo=True, receiptLostReconciled=True`；在重做返回成功但后续 `shape.query` 超时时诚实返回 `undoneConfirmed=False, canvasState="unknown"`（零自相矛盾提示）。
   - 前七轮全部原生验证项继续 100% 通过。
