# Agent Channel for KLayout · v0.5.2 红队问题全量整改与复验报告

[返回项目首页](../README.md) · [基线红队报告 (v0.5.1)](red-team-review-v0.5.1.md) · [完整更新日志](../CHANGELOG.md)

> **整改版本**：`v0.5.2`（`grain 0.5.2`）  
> **对照基线**：`v0.5.1`（`2eefb71`）及独立红队复核报告 [docs/red-team-review-v0.5.1.md](red-team-review-v0.5.1.md)（历史报告原文完整保留，未做修改）。  
> **实机复验环境**：Windows · Python 3.12.10 · pytest 8.3.0 · `klayout-klink 0.7.0` · Pillow 11.3.0 · **KLayout `0.30.13`**（原生 `pya.Region` / `pya.Manager` / Qt GUI 实机运行）。

---

## 一、总览结论

针对 v0.5.1 红队复核报告中暴露的 **全部 12 组问题**，v0.5.2 按 `P0（数据安全/撤回/状态诚实）→ P1（几何/布线/连通/跨轮闭环）→ P2（记忆隔离/安全边界/控件归属）` 三波完成根因修复，并通过两层独立验证：

1. **自动化回归测试**：仓库原有 120 项测试 + 新增 21 项红队定向回归测试（[tests/test_v5_2_redteam_fixes.py](../tests/test_v5_2_redteam_fixes.py)）= **141 / 141 全部通过（0 失败）**。
2. **KLayout `0.30.13` 原生内核 + Qt GUI 实机复核**：在真实 `klayout_app.exe -e` 进程中直接调用 KLayout 原生 `pya.Region`、`pya.Manager`、`pya.Layout` 与 `QDockWidget` / `TurnCheckpoint` 控件，全部 4 大类原生验证 **100% 通过（`EXIT=0`）**。

---

## 二、12 组红队问题逐项整改对照表

| 编号 | 优先级 | v0.5.1 红队基线现象 | v0.5.2 根因修复与变更文件 | 复验结果 |
|---:|:---:|---|---|---|
| 1 | **P0** | 点击旧轮 A 卡片可能误撤新轮 B 或后续手工编辑；KLink 0/1/2 步回执失真；侧栏 `undone or steps` 把 0 步覆写成请求步数 | `events.py`、`acp_server.py`、`acp_client.py`、`dock.py`、`ui/timeline.py`、`tools/verify.py`：检查点强绑定 `(turn_id, layout_path, undo_steps, undo_top_label)`；非栈顶旧卡禁点并提示 `stale_reason`；撤回前核对活动文档与实时 `edit.status` 栈顶标签（拦截 `blocked_not_latest` / `blocked_manual_edit` / `blocked_layout_mismatch`）；按 KLink 0.7.0 `before`/`after` 精确区分 `completed` / `partial` / `noop` / `timeout`；移除 `or steps` 假值回填 | 单测 + **KLayout 原生 `pya.Manager` 实机通过** |
| 2 | **P0** | `绘制 → DRC(1 违例) → layout_verify(通过)` 会把整轮覆盖成 `passed` | `harness.py`、`events.py`：改为按检查类别分桶保存 `verify_by_category`（`drc`/`geometry`/`audit`/`lvs`/`route`/`connectivity`/`vision`），按严格严重度合并（`failed > incomplete > warning > passed > none`）；后续写入自动使旧类别失效，必须同类复查才能关闭违例 | 单测双向顺序回归通过 |
| 3 | **P0** | 确认保存 A 期间切换至 B 仍发出保存请求；覆盖前备份失败仍继续覆写 | `harness.py`、`tools/verify.py`：`RISK_PERSIST` 在用户点击允许后重新查询 `layout.info` 并核对文档身份，切换即中止零写入；`_backup_existing_layout()` 失败立即中止普通覆盖保存与洁净导出 | 单测通过（0 写入） |
| 4 | **P0** | 未知图层别名 `M1_typo` 静默落入 `1/0` 并写入版图 | `tools/registry.py`、`tools/build.py`、`tools/route.py`、`tools/parametric.py`、`tools/verify.py`、`tools/audit.py`、`tools/connectivity.py`：`resolve_layer_spec(..., strict=True)` 严格拒绝无法识别的别名与非法负层号 | 全工具族单测通过（0 写入） |
| 5 | **P0** | DRC 无 `.lyrdb` 且无 `rdb_summary` 或 XML 截断仍报 0 违例；修复回滚超时仍报已回滚 | `tools/verify.py`、`tools/drc_repair.py`：`drc_run` 缺失证据或 XML 损坏一律 fail-closed（`ok=False, verify_status="failed"`）；`drc_apply_fix` 复查恶化/失败后走校验撤销，若撤销超时或部分完成则如实回报 `rolled_back=False, canvas_state="unknown"`、清空缓存并立即中止批量修复 | 单测通过 |
| 6 | **P0** | `tapeout_audit` 遇 RPC 超时、超过 2,000 单元截断或 `shape.query` 抽样仍报全过 | `tools/audit.py`：逐项跟踪 RPC 异常、`cell.list` 总数截断（`total > len(cells)`）与 `shape.query` 截断，顶部及分项诚实返回 `status="incomplete"` 与 `coverage="sampled" \| "incomplete"` | 单测三情景全通过 |
| 7 | **P1** | 新一轮无法取用上一轮的 DRC 违例簇缓存 | `harness.py`、`acp_server.py`、`tools/drc_repair.py`：在会话级 `session_state` 按 `(layout_path, revision)` 持久化 DRC 报告与脚本；未改图跨轮直接复用，改图使 revision 递增后自动复跑 DRC 再给修复计划 | 4 轮连续单测通过 |
| 8 | **P1** | `layout_verify` 漏判 KLink `cell_xor` `equal=False`；`_aabb_gap` 对 X 相接 Y 相距 100 µm 报 0；`draw_parametric` 子单元平移与阵列包围框未展开；双层护环塞不下 2 µm 过孔仍报成功 | `tools/verify.py`、`tools/parametric.py`：修正 `_aabb_gap` 为精确欧氏分离距离 `hypot(max(0, dx), max(0, dy))`；对齐 `geometry.cell_xor` 的 `equal` / `layers_differing` / `diff` 失败判定；新增 `_expand_placed_bbox()` 同时更新预览和返回包围框；`gen_guard_ring` 显式请求 `via_layer` 但 0 孔可放时直接报错 | 单测通过 |
| 9 | **P1** | `route_auto(fanout_bundle)` 直接坐标模式：`SWAPPED` 异网重叠 44 µm²、`KEEPOUT` 侵入禁布区 40 µm²、`LENGTH` 中线短 40 µm 均报 `passed` | `tools/route.py`：提交前查询 `obstacle_layers`、主动以 `width/2 + spacing_um` 余量绕避禁布区、用精确含线宽与拐角矩形执行 `verify_bundle_geometry()`（交叉/重叠/间距/禁布/等长全验），约束不满足时在写版图前 fail-closed，写后执行独立 `shape.query` 重读核验 | 单测 + **KLayout 原生 `pya.Region` 实机通过**（详见第三节） |
| 10 | **P1** | `net_trace` 把 1 nm 断口判导通、20 nm 断口移动起点即改变结论、图层截断误报开路 | `tools/connectivity.py`：物理接触容差 `tolerance_um` 默认严格 `0.0`（不桥接任何断口），与起点拾取容差 `pick_tolerance_um=0.05`（精确命中优先，绝不顺带拉入邻近断口图形）完全解耦；查询截断且未连通时如实返回 `connected=None, inconclusive=True, verify_status="incomplete"` | 单测 + **KLayout 原生实机 1 nm / 20 nm 断口通过** |
| 11 | **P2** | 未保存文档共用同一 `project_id`；中文工艺名 `工艺甲`/`工艺乙` 同落 `tech_custom`；同工艺改规旧规未失效；201 条轨迹撤回被截断为 200；目录占用清痕报成功；`成功→失败→成功` 或未验证操作触发技能提案 | `session_store.py`、`memory/tech_fingerprint.py`、`memory/store.py`、`memory/reflector.py`、`ui/memory_drawer.py`：每个未保存文档独立 `doc_id`；非 ASCII 工艺名附稳定 SHA-256 哈希后缀；同域语义键自动将旧规标为 `superseded`；`episodes.jsonl` 严格追加 `turn_undone` 事件（0 截断）；清痕/清缓存核实磁盘删除失败报 `ok=False`；技能提炼要求连续 `>= 2` 次 `verify_status == "passed"` | 全套单测通过 |
| 12 | **P2** | `secure` 模式不拦截主模型发往外网云端 API；`_find_docks()` 误选其他插件标题为 `Agent` 的停靠窗 | `harness.py`、`dock.py`：`access_mode == "secure"` 在调用 `provider.stream_turn()` 前强制校验主模型端点必须是本机 loopback（`127.0.0.1`/`localhost`/`::1`），否则零外发直接拦截（`blocked_secure_mode`）；`_find_docks()` 仅认 `objectName == "agent_for_klayout_channel"` 或 `AgentChannelWidget` 实例 | 单测 + **KLayout Qt MainWindow 实机通过** |

---

## 三、KLayout `0.30.13` 原生几何复核数据对比

按红队报告四组直接坐标 `fanout_bundle` 对照参数（线宽 `2 µm`、间距 `3 µm`、走线层 `1/0`、障碍层 `2/0`、`dbu=0.001 µm`），在真实 `klayout_app.exe -e` 内运行 `route_auto` 后直接用 KLayout 原生 `pya.Region` 测量交集面积与 `separation_check(..., 3000)`：

| 情景 | v0.5.1 原生实测 | v0.5.2 原生实测（KLayout 0.30.13 `pya.Region`） | 结论 |
|---|---|---|---|
| **STRAIGHT**（平行对照 `0→0, 20→20`） | 通过，2 条 100 µm，0 交叠 | `ok=true`，写入 2 条，异网交集 **`0.0 µm²`**，障碍交集 **`0.0 µm²`** | 对照通过 |
| **SWAPPED**（异网交换 `0→20, 20→0`） | 误报 `passed`，异网金属重叠 **44 µm²** | **`ok=false`（fail-closed）**，提交前拦截，版图写入 **`0` 条图形** | 已根治 |
| **KEEPOUT**（`2/0` 障碍 `[-5,40,5,60]`） | 误报 `passed`，与障碍重叠 **40 µm²** | **`ok=true`**，自动查询 `2/0` 并绕障重规划，障碍交集 **`0.0 µm²`**，`3.0 µm` 间距违例 **`0` 处** | 已根治 |
| **LENGTH**（三线紧密 8 µm 距等长 `140 µm`） | 误报 `passed`，中线仅 100 µm（短 40 µm） | **`ok=false`（fail-closed）**，明确回报等长缺口，版图写入 **`0` 条图形** | 已根治 |

---

## 四、测试边界声明

- 本次 141 项 `pytest` 回归与 KLayout `0.30.13` 原生 `pya.Region` / `pya.Manager` / Qt GUI 实机验证均在空白与合成版图、离线规则/替身模型上完成；未接入客户机密版图或晶圆厂加密 DRC/LVS 签核规则库。
- 面向外部团队交付流片前，仍应始终坚持使用晶圆厂官方 PDK/DRC/LVS 签核流程做最终复核。
