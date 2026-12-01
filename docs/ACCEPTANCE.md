# 第一阶段验收

**结论：第一阶段通过。Kindle 实机验证采用本地 EPUB → AZW3 → USB 导入路径。**

| 项目 | 结果 | 证据或剩余条件 |
| --- | --- | --- |
| 宿主机与 Docker GPU | 通过 | 两张卡各自执行容器内 `sm_70` 内核，[硬件记录](../evidence/hardware.txt) |
| 20–30 页合法教材基准 | 通过 | 共 26 页，含 24 页有署名及授权来源的教材和 2 页原创真值 |
| 文字、图片、矢量、公式、表格 | 通过原型验证 | 受控真值、源区域回退和真实摘要数据见[实测报告](PHASE1_REPORT.md)，真实教材通用重排仍需验证 |
| 最小 EPUB3、目录与 EPUBCheck | 通过 | 页导航 26 个。9 条目录标题与目标页在 PDF、EPUB 和 Calibre 往返中均已核对，格式检查零错误、零警告。 [目录证据](../evidence/delivery.json) · [检查日志](../evidence/epubcheck.txt) |
| Calibre 转换 | 通过 | EPUB → AZW3 → EPUB，目录、原文、语义表和图片通过往返核查 |
| MinerU V100 模型推理 | 通过 | 单张 V100 隔离运行，Basic WebGPU 跑完 26 页，已记录 ONNX 提供程序、CPU 子模型及峰值显存。 [GPU 运行记录](../evidence/mineru-v100.txt) |
| Marker V100 兼容性 | 已判定 | 默认 Surya/vLLM 路径架构要求 7.5。Marker Fast CPU 通过基准，作为备用；V100 GPU 模式不启用 |
| Kindle 实机兼容性 | USB 路径通过 | Kindle Paperwhite（第 10 代），固件 5.18.1.1.1。目录和第 2 章显示正常，练习页字号调整触发正文重排，折线图、分式和两张表可读，扫描页三行英文均清晰。 [实机记录](../evidence/kindle-usb.md) |
| 性能、版本和交接 | 通过 | 已记录 CPU、单卡 WebGPU 运行证据、依赖版本、权重及运行库哈希 |

扫描页用整页图保留原始排版，字号菜单不改变图片里的文字。Send to Kindle 的 EPUB 云端转换尚未实测。
