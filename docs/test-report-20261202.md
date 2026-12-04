# 测试报告 · Agent Channel 0.1.26 · 2026-12-02

测试对象：KLayout 内置 Agent Channel（ACP 侧栏 + DeepSeek 子进程 + klink 0.7.0）。  
测试环境：Windows，KLayout 0.30.13 编辑模式，打开 `klayout-panel\samples\00_new.gds`（未把本次写入存盘）。  
结论：**回归通过，TEG 几何验收通过。** 不是客户 PDK 签核，也不把 `00_new.gds` 标成已验收。

## 1. 测试策略

按功能类软件测试，不是工艺签核：

1. 单元 / 回归：仓库 `pytest`
2. 权限：本地 / 审批 / 安全 决策矩阵
3. 现场集成：grain、后端、字体、写入门闩
4. 产品验收：TEG-ESD-CT-PITCH-A 对作业单
5. 负面：不存盘、不新建 cell/层、工具表无 `exec.python`

## 2. 回归

```
cd C:\Users\Administrator\Documents\agent-for-klayout
python -m pytest tests -q
```

**60 passed**（约 2.3 s）。覆盖：ACP 握手、权限、绘制/撤销、记忆隔离、工程沙箱、DeepSeek payload/effort/token 底栏、千问 fake、Bing 解析、klink MCP 列表。

## 3. 现场集成

| 项 | 结果 |
|---|---|
| grain | 0.1.26 |
| 后端 | DeepSeek，session `sess_ds_6dcf32562c391791` |
| 权限模式 | 完全本地访问 |
| 字体 | Microsoft YaHei UI 16 px |
| `info` 本地 | AUTO |
| `see` / `web` 本地 | ASK |
| `instance_write` 本地 | ASK |
| 工具表含 exec.python | 否 |
| `00_new.gds` mtime | 2026-11-23 20:30:26（本次未存盘） |
| 顶层单元数 | 仍 19，无新 cell |
| 图层 | 仍 8 层 |

## 4. TEG 几何验收（31/31 PASS）

作业单 [out/teg_esd_ct_pitch.txt](../out/teg_esd_ct_pitch.txt)，报告 [out/teg_accept_report.json](../out/teg_accept_report.json)。

| 检查 | 实测 |
|---|---|
| child | `ESD_CT_Pad_33` 一次 `insert_instance` array |
| origin | (−4500.00, −693.88) µm |
| 阵列 | na=1, nb=4, b=(190, 0) µm |
| DUT bbox | [−4503.65, −673.33, −3732.65, −304.93] |
| 外框 / 三角标 / 570 µm 尺 | 8 个 2/0 矩形，与作业单一致 |
| 相对现图最左间隙 | 外框 183.76 µm（≥100） |
| 未 flatten、未新层、未 save | 通过 |

已知非故障：SE 角标相对框 20 µm（SW/NW 为 8 µm），来自作业单算术，Agent 未改坐标。

## 5. 证据截图

- [out/teg-accept-viewport.png](../out/teg-accept-viewport.png) coupon 视口
- [out/teg-accept-window-coupon.png](../out/teg-accept-window-coupon.png) 整窗
- [out/teg-accept-window-context.png](../out/teg-accept-window-context.png) 相对原 pad 行在西侧空地
- [out/teg-accept-dock-coupon.png](../out/teg-accept-dock-coupon.png) 交作业原文
