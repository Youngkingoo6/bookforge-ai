# Kindle USB 实机验收

## 第一阶段样书

2026-12-01，北京时间。用户在 Kindle Paperwhite（第 10 代）上操作，固件 5.18.1.1.1。通过 USB 导入经 Calibre 从修复版 EPUB 生成的 `bookforge-phase1.azw3`，复制后核对了 [样本 SHA-256](sample-sha256.txt)。

| 检查项 | 结果 |
| --- | --- |
| 打开与导航 | AZW3 可打开。照片显示可见教材目录标题无欧元符号，且可打开第 2 章和两个受控用例 |
| 教材整页图 | 第 2 章的章节标题、插图、图注和正文可见 |
| Controlled mechanics worksheet | 中文清晰，调大字号后标题和段落换行。可见折线图、完整分式、普通表格 9 个单元格及合并表截图 |
| Scanned observation sheet | 三行英文完整清晰。字号从 7 调至 13，图中文字大小保持不变，符合整页图回退设计 |

扫描页已确认可读。字号照片用于核对图片回退行为。设备型号和固件取自设备信息照片。

## 第四阶段部署版样书

2026-12-01，北京时间。部署版 **BookForge Workbench Acceptance** 由本机工作台发布。文件经 USB 写入 Kindle 的 `documents` 目录，读回字节与发布文件一致，SHA-256 为 `992f2f331020fb3ff2b7b1c836ba8fc866787c08147243fce955775c1e6b9218`。设备安全卸载后，用户在 Kindle 上复验并回复「三项通过」。设备型号和固件沿用第一阶段记录，本次实机复验单独记录用户确认的阅读结果。 [发布和 USB 传输记录](deployment-validation.json)

| 检查项 | 用户确认 |
| --- | --- |
| 目录与导航 | 样书可打开，目录可跳转到 **Chapter 2. Vectors** |
| Controlled mechanics worksheet | 调大字号后正文重新换行，中文、折线图、分式和两张表均清晰可读 |
| Scanned observation sheet | 三行英文完整清晰，图中文字保持原字号 |

实机验收采用本地 EPUB → AZW3 → USB 路径。没有使用 Amazon 同步。
