# Agent Channel for KLayout · v0.5.10 九轮独立红队审核全量闭环封版报告

[返回项目首页](../README.md) · [v0.5.9 八轮整改](red-team-remediation-v0.5.9.md) · [v0.5.8 七轮整改](red-team-remediation-v0.5.8.md) · [v0.5.7 六轮整改](red-team-remediation-v0.5.7.md) · [V1–v0.5.1 基线报告](red-team-review-v0.5.1.md)

> **封版版本**：`v0.5.10`（`grain 0.5.10`）  
> **整改目标**：针对第九轮独立红队白盒+黑盒审核（受测提交 `c467147`）发现的全部 **5 项问题（P1×1、P2×2、P3×2）**做一次性根因清零：彻底堵死多实例归属在子查询异常/深层层次/未核实重叠实例下的顶层放行回归、解耦「KLayout 活动视图单元」与「显式子单元修复目标 `args['cell']`」、将锐角回折路径（`>90°`）与椭圆圆头端帽（`bgn_ext != hw`）对齐至 KLayout C++ `db::Path::polygon()` 逐像素零误差，并补齐子分类节点非布尔标志拦截与零簇下界 Markdown 表述（此前全部十四份历史复验与整改文档保持原样未动）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（8 类原生 `pya.Path.polygon()` 共 57,185 个采样点 **0 假金属 / 0 漏判金属** + 4 组独立模拟攻击全绿 + 全量实机套件 `EXIT=0`）。

---

## 一、第九轮 5 项审核问题根因与闭环对照

| # | 级别 | 第九轮审核发现的问题 | v0.5.10 根因修复实现 | 改动文件 | 复验结果 |
|---|---|---|---|---|---|
| 1 | **P1** | **子实例核验不出时放行顶层修复（Cell-First 回归：子单元查询超时、5 层以上深层次、重叠实例几何层名漂移均放行顶层候选）** | 在 `_find_participating_instances()` 确立**严格默认拒绝（Fail-Closed）不变量**：①递归调用子 `instance.query` 报错/超时（`serr is not None`）或截断（`strunc`）不再丢弃，立即置 `direct_uncertain=True` 保留为待核实参与者；②默认递归深度由 `4` 提升至 **`12`**（穿透真实芯片 `TOP→L1→…→LEAF` 深层次），且触及 `max_depth` 仍未在当前层核实全部违例边时一律置 `direct_uncertain=True` 拒绝放行；③仅当**至少一个重叠子实例被正面核实**（或标为 `uncertain`）时才允许剔除镂空框/异层诱饵；若顶层无直接参与扁平图形、存在 5 nm 内重叠子实例却 0 个通过核实（如层别名未映射），在根层自动保底保留重叠子实例（同时新增物理层名 `resolve_layer_spec` 归一），确保 `drc_repair_plan` 与 `drc_batch_auto_fix` 绝不在 `TOP` 盲打补丁 | `tools/drc_repair.py` | 模拟攻击 A（子查询超时）、B（6 层与 15 层深层次）、C（未映射层名重叠实例 + 异层诱饵）全部 `fail_closed=True, top_candidates=0`，批量修复 0 误写 |
| 2 | **P2** | **显式传 `cell="SUB"`（子单元）时，顶层 `TOP` 的 DRC 报告被误判为跨单元并丢弃** | 解耦「KLayout 当前活动视图单元（`view_cell = ctx.active_cell`）」与「请求修复目标单元（`args['cell']`）」：①`harness.py` 在 `drc_repair_plan` / `drc_apply_fix` 前一律按实时 `live_cell_now` 查 `by_cell` 桶（不再用 `exec_args['cell']` 查桶）；②`_ensure_report_matches_live_cell()` 仅用 `view_cell` 校验 `rep_cell` 是否发生视图切单元，仅当 `args['cell']` 指向 `layout.info['top_cells']` 中另一**独立顶层兄弟单元**（如 `ALT != TOP`）时才拦截；传子单元 `cell="SUB"`（含层次化 DRC 与批量修复逐簇下发 `cell`）完整保留 `TOP` 报告并在 `SUB` 生成/执行修复 | `tools/drc_repair.py`、`harness.py` | 模拟攻击 D、全链路 `AgentHarness` 跨轮 `cell="SUB"` 规划、批量自动修复 `SUB` 簇、以及兄弟顶层 `ALT` 拦截对照全部通过 |
| 3 | **P2** | **锐角回折路径（`>90°`）几何模型与 KLayout 原生多边形不一致** | 逆向对齐 KLayout C++ `db::Path::polygon()` 精确斜接/倒角定律：当转角 `<=90°`（`dot >= 0`）保持精确内外斜接；当锐角回折 `>90°`（`dot < 0`）时，外侧两段各沿切向精确延伸 `hw`（消除原 `1.4142*hw` 的 8 点越界假金属），内侧交于精确 `hw * tan(theta/2)`（仅在双端内缩和超过段长 `98%` 时等比防自交），并补齐连接内角与两侧外倒角顶点的精确倒角楔形三角 `[inner_corner, outer_end_i, outer_start_{i+1}]` | `tools/drc_repair.py` | KLayout `0.30.13` 原生 `acute_hairpin` 8,325 个采样点由 `8 假 / 55 漏` 降至 **`0 假金属 / 0 漏判金属`** |
| 4 | **P3** | **圆头路径在 `bgn_ext/end_ext != hw` 时按跑道形近似，与 KLayout 半椭圆端帽存在偏差** | `is_round=True` 时对齐 KLayout 原生外切 32 边形半椭圆生成法则（中心位于端点 `pts[0]` / `pts[-1]`，纵向半轴 `bgn_ext`/`end_ext`，横向半轴 `hw`，外切缩放因子 `1 / cos(pi / 32)`），统一输出精确凸多边形 | `tools/drc_repair.py` | KLayout `0.30.13` 原生 `round_ext_eq_hw` 与 `round_ext_gt_hw`（显式字段）共 8,443 个采样点均达 **`0 假金属 / 0 漏判金属`** |
| 5 | **P3** | **子分类节点非布尔截断标志未拦截；零定位簇时 Markdown 出现“至少 0 个违例簇”** | ①`parse_klink_rdb_summary()` 的 `_walk_cat()` 对所有子分类节点同步校验 `truncated`/`incomplete`/`partial`/`timed_out` 等标志必须为严格布尔值，并拦截子分类异常 `status`；②`render_transcript_markdown()` 在 `clustersIsLowerBound=True` 且 `totalClusters == 0` 时输出自然的 `违例簇数待定位` | `tools/rdb_parser.py`、`session_store.py` | 子节点 `"truncated": "yes"` / `"incomplete": 1` / `"status": "error"` 均严格拦截，Markdown 零簇下界表述自然准确 |

---

## 二、验证结论汇总

1. **自动化单元测试**：**173 / 173 全部通过**（新增 3 组第九轮专项回归测试，见 [tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）。
2. **第九轮红队攻击脚本原样复跑（100% 清零）**：
   - `opus_redteam_mock.py`：A（子查询超时）、B（5 层层次）、C（几何层名未核实重叠实例）全部 `fail_closed=True, top_candidates=0`；D（显式 `cell="SUB"`）`plan_ok=True, report_survived=True`。
   - `opus_redteam_native.py`（KLayout `0.30.13` 原生 `pya.Path.polygon()` 真值逐点比对）：8 类路径（`L90_flush`、`L90_ext`、`turn45`、`acute_hairpin`、`zigzag_ext`、`diag_ext`、`round_ext_eq_hw`、`round_ext_gt_hw`）完整属性下合计 **57,185 个采样点 0 假金属、0 漏判金属**。
3. **KLayout `0.30.13` 全量原生实机套件**：`EXIT=0, ok=true`，第一轮至第九轮全部原生几何、事务撤回/重做对账、双未保存文档隔离、跨单元隔离及 Qt 卡片检查 100% 通过。
