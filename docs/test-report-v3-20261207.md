# 测试报告 · Agent Channel v3 (grain 0.3.0) · 2026-12-07

- **测试对象**：`agent-for-klayout` v3（`agent_core` 垂直版图 Agent 内核 + `agent_channel` 模块化流式侧栏 + `klink 0.7.0` + 统一 MCP 导出）
- **测试环境**：Windows 11，KLayout `0.30.13` 编辑模式（`-e`，内嵌 Python `3.11.6`），系统 Python `3.12.10`，实测版图 `Test_Panel_20250603_AI.gds`（活动单元 `00_Panel`，`dbu=0.01 µm`，70 层，119 单元，**磁盘文件未改动未存盘**）
- **总结论**：**白盒测试全部通过（70/70 pytest + 13/13 KLayout 3.11 导入 + 安全审计零缺陷），实机黑盒端到端测试全部通过（14/14 场景 PASS），具备向团队交接发布条件。**

---

## 一、白盒测试（静态、单元、安全与宿主兼容）

| 测试类别 | 检查项与执行命令 | 结果 |
|---|---|---|
| **字节码编译** | `python -m compileall -q plugin/python` | **PASS**（0 错误） |
| **自动化单测与集成回归** | `python -m pytest tests -v`（覆盖真 SSE 流式、协作取消、前缀缓存、Interleaved Thinking、9 类参数原语、AST 数学沙箱安全、领域 Skills、动作级高风险门禁、实时版图/端口同步、通用目录隐私过滤、响应式 Markdown、pya Enter 键发送、MCP 动态导出等） | **PASS**（`70 passed in 0.93s`） |
| **KLayout 嵌入式 Python 兼容** | KLayout `0.30.13`（Python `3.11.6`）批处理全量导入 `agent_channel` / `ui` / `host_compat` / `access_policy` 等 13 个宿主侧模块 | **PASS**（`13/13 ALL_OK`） |
| **密钥与仓库卫生审计** | 正则全仓扫描所有 `git ls-files` 跟踪文本文件（API Key / Token / 私钥） | **PASS**（0 处泄露） |
| **工具边界审计** | 检查 `build_default_registry()`（29 工具）与 `klink_mcp.TOOLS`（23 工具）是否暴露 `exec.python` 或终端执行 | **PASS**（0 违规暴露） |
| **插件清单校验** | 解析 `plugin/grain.xml` | **PASS**（`name=agent_for_klayout`，`version=0.3.0`） |
| **无密钥新用户容错** | 清空 `AGENT_CHANNEL_HOME` 并禁用环境变量与本机凭据，模拟首次安装用户发消息 | **PASS**（正常握手并返回中文引导，无崩溃无堆栈泄露） |

---

## 二、黑盒测试（实机 KLayout 0.30.13 + klink 0.7.0 端到端验证）

| 编号 | 测试场景 | 实测输出摘要 | 结果 |
|---|---|---|---|
| **BB-01a** | 实时版图摸底 `layout_inspect` | 准确识别 `Test_Panel_20250603_AI.gds`、`00_Panel`、`dbu=0.01 µm`、70 层（15 ms） | **PASS** |
| **BB-01b** | 单元层次树 `cell_tree` | 查出全部 119 个单元及嵌套层次（16 ms） | **PASS** |
| **BB-01c** | 空闲区避让分析 `region_occupancy` | 计算出东侧安全空地 `[68154.0, 80469.7, 68754.0, 80869.7] µm`（30 ms） | **PASS** |
| **BB-02a** | 参数化焊盘阵 + Cell-First 封装 `draw_parametric(pad_array)` | 生成 1×4 焊盘阵并封装为子单元 `_BB_V3_PAD_ARRAY`，3 步可撤 | **PASS** |
| **BB-02b** | 参数化护环含过孔 `draw_parametric(guard_ring)` | 生成 74 图形护环（含过孔阵）并封装为 `_BB_V3_GUARD_RING`，3 步可撤 | **PASS** |
| **BB-02c** | 零 I/O AST 数学计算器 `geometry_compute` | 安全计算八边形坐标并网格吸附（0 ms）；静态拦截 `import`/dunder/`open` | **PASS** |
| **BB-02d** | 批量原子写图 `draw_shapes` | 在 `00_Panel` `74/0` 原子写入计算多边形（1 步可撤） | **PASS** |
| **BB-02e** | 标准 PCell + 静态固化 `place_pcell(CIRCLE, convert_to_static=True)` | 放置 `Basic.CIRCLE` 并一键固化为静态掩模多边形 | **PASS** |
| **BB-02f** | 图层布尔运算 `geometry_boolean` | 执行 `74/0 OR 73/0` 成功 | **PASS** |
| **BB-03a** | 几何与防撞自检 `layout_verify(on_grid, clearance)` | 3 项几何与间距自检全部通过（0 ms） | **PASS** |
| **BB-03b** | 视觉巡检闭环 `view_navigate(zoom_box)` + `view_screenshot` | 自动聚焦新绘区域并回传 `800×794 px` 视口截图供多模态核验 | **PASS** |
| **BB-03c** | 原生 KLayout DRC 检查 `drc_run(quick_rules)` | 运行 `74/0` 最小线宽 `5.0 µm` 规则检查，0 违例通过 | **PASS** |
| **BB-04** | 通用目录隐私过滤 `project_read(list_only=True)` | `Downloads` 目录下返回 `[]`，完全隔离无关个人文件与敏感凭据 | **PASS** |
| **BB-05** | 一键撤回与不覆盖原盘 `edit.undo` + 磁盘 mtime 校验 | 6/6 与 3/3 步精确撤销，临时测试单元清零，磁盘 GDS mtime **100% 未变化** | **PASS** |

---

## 三、交互与前端专项回归（实机验证）

- 输入框占位提示词获焦立即隐藏、失焦为空时浅灰恢复；`Enter` 立即发送、`Shift+Enter` 换行、`Ctrl+V` 粘贴图片/文件。
- 模型/权限浮层改为原生 `Qt.Popup`，点击任意空白处或按 `Esc` 立即收起。
- 操作建议卡（`AskUserCard`）与时间线气泡消除 `QFrame` 边框串联，多行选项卡完整换行不截断。
- 侧栏采用视口锁宽 `_ResponsiveScrollArea` + Markdown 软折行 + 缩放防抖重排，窄栏下表格与长代码串不溢出裁切。
