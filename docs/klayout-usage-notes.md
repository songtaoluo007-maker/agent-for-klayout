# KLayout 人工使用心得（本机）

给每天开 KLayout 的人看，不是 PDK、不是客户规则。本机验证：Windows，KLayout **0.30.13**，可执行文件一般是 `klayout_app.exe`（没有单独的 `klayout.exe`）。

## 怎么开

- 要改图用**编辑模式**：`klayout_app.exe -e`，再打开 GDS。只看图可以不加 `-e`，但侧栏写入会失败。
- 本机样例是 `klayout-panel\samples\00_new.gds`，顶层单元 `00_new`，`dbu=0.001`（1 dbu = 1 nm）。不要把它当客户验收件。
- salt 插件装在 `%USERPROFILE%\KLayout\salt\`。Agent Channel 是结到本仓 `plugin\` 的目录联接，**不改 KLayout C++**。

## 窗口怎么摆

- 左边：Cells、Layers、Layer Toolbox。Layers 选层、开关显示、给 Toolbox 改颜色；**不改 GDS 内容**，也不是 Agent Channel。
- 中间：画布。Select / Move / Box 是鼠标模式，不是一句命令。Agent **不能去点工具栏按钮**。
- 右边：Agent Channel。对话和允许/拒绝发生在图旁边。

## 改图时容易踩的

- 写入走已装的 **klink 0.7.0**（`127.0.0.1:8765`），侧栏点允许之后才执行。不要重写 klink。
- 默认可撤销、**默认不存盘**。关掉 KLayout 且不保存，磁盘上的 GDS 不变。只有明确说「保存版图」才 `save_gds`。
- 本机样例常用层 `2/0` 画框；拷已有单元用 `insert_instance`（例如 `ESD_CT_Pad_33` 列距 190 µm），不要用几个大矩形冒充焊盘。
- 坐标以 µm 面对用户。不要把多边形点列默认送进模型。
- 不要发明客户 PDK，不要开放 `exec.python` / `cell.create` / `insert_text`。

## 官方文档

完整手册和 API 以 KLayout 官网为准，见仓库 README「参考资料」。
