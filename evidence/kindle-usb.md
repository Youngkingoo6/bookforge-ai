# Kindle USB 实机验收

2026-12-01，北京时间。用户在 Kindle Paperwhite（第 10 代）上操作，固件 5.18.1.1.1。通过 USB 导入经 Calibre 从修复版 EPUB 生成的 `bookforge-phase1.azw3`，复制后核对了 [样本 SHA-256](sample-sha256.txt)。

| 检查项 | 结果 |
| --- | --- |
| 打开与导航 | AZW3 可打开。照片显示可见教材目录标题无欧元符号，且可打开第 2 章和两个受控用例 |
| 教材整页图 | 第 2 章的章节标题、插图、图注和正文可见 |
| Controlled mechanics worksheet | 中文清晰，调大字号后标题和段落换行。可见折线图、完整分式、普通表格 9 个单元格及合并表截图 |
| Scanned observation sheet | 三行英文完整清晰。字号从 7 调至 13，图中文字大小保持不变，符合整页图回退设计 |

扫描页已确认可读。字号照片用于核对图片回退行为。设备型号和固件取自设备信息照片。Send to Kindle 的 EPUB 云端转换尚未实测。
