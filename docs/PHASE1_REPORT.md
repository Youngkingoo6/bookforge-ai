# 第一阶段技术可行性实测报告

测试日期为 2026-12-01（北京时间）。基准一共 26 页，包含 24 页有明确开放授权的大学物理教材和 2 页原创受控样本。样本覆盖原生文本、双列、中文、原始 JPEG、矢量路径、分式、普通及合并单元格表格、跨页表片段和纯图扫描页。

## 硬件与执行环境

| 项目 | 本次实测 |
| --- | --- |
| 宿主机 | Ubuntu 24.04.5 LTS，Ryzen 9 9950X，32 逻辑核，操作系统报告 60 GiB 内存 |
| GPU | 2 × Tesla V100-SXM2-16GB，均为计算能力 7.0 |
| NVIDIA 驱动与 CUDA | 驱动 580.178.04，`nvidia-smi` 报告驱动支持 CUDA 13.0，`nvcc` 工具链为 12.9.86 |
| Docker GPU | Compose 2.40.3，NVIDIA Container Toolkit 1.20.2，固定 CUDA 12.9.1 镜像容器可见两卡，每卡单独成功执行 `sm_70` CUDA 内核 |
| 可用显存 | 采样时 GPU 0 剩 607 MiB，GPU 1 剩 803 MiB。两卡主要由既有 `llama-server` 占用 |

GPU 基础设施通过。初测期间 Qwen 占用两张卡，随后经用户授权停止，单卡空闲显存恢复到约 15.8 GiB。MinerU 实测仅绑定物理 GPU 0，站点与 Nginx 配置保持原样。 [原始硬件记录](../evidence/hardware.txt) · [模型 GPU 运行记录](../evidence/mineru-v100.txt)

## 内容与保真

| 项目 | 测试结果 |
| --- | --- |
| 教材摘录 | 24/24 页原生文本逐字符与固定上游版一致。逐页 72 DPI RGB 渲染，除底部 18 pt 归属区域外像素一致 |
| 文字与阅读顺序 | 受控页标题和三段中英文文字全匹配，双列按人工真值顺序导出。整页真实教材的通用段落顺序仍需人工真值 |
| 位图 | 基线记录 35 个图片出现位置，写出 19 个可提取原图或掩模文件。受控 JPEG 与写入 PDF 前的 JPEG 字节一致 |
| 矢量 | 记录 147 条底层绘图路径，受控图的两条折线路径输出到 SVG。真实教材复合图形的区域归组和独立矢量导出待验证 |
| 公式 | 受控分式使用 216 DPI 原区域 PNG，确保分子、分母和横线齐全 |
| 表格 | 6 个 PyMuPDF 表格候选。受控普通表 9/9 单元格精确，合并表检测到合并占位并导出局部 PNG |
| 章节与覆盖 | 源 PDF 的 7 个所选书签和 2 个样本书签在 PDF、BookIR、EPUB 中逐条核对标题与目标页，Calibre 往返保留全部 9 条。原来误显示为欧元符号的空格已恢复为原始不换行空格，26 页正文文本和渲染像素逐页匹配修复前的样本。 [书签比对](../evidence/bookmark-fix.txt) |
| 扫描 | 原生文本层 0 字符。EPUB 保留扫描原页图，OCR 结果单独评估 |

基线统计是检测到的对象和候选数量。当前对照集只有受控页有逐项人工真值。EPUB 用 25 张整页图保存 24 页教材和扫描样本，用一页 XHTML 展示真实文字、原始 JPEG、SVG、语义表和两个局部回退。整页图在独立交付检查中与源 PDF 重渲染出的资源逐字节匹配。页面大小与正文可选中性仍需实机检查。 [提取统计](../evidence/baseline.json) · [交付核查](../evidence/delivery.json) · [可重排样页预览](../evidence/worksheet-preview.png)

## 性能

同一 26 页基准在上述主机本地测试。PyMuPDF 的三次重复运行含提取、渲染、封装和文件写入。模型测试各绑定四个逻辑 CPU，耗时按 GNU time 的进程墙钟与峰值 RSS 记录。

| 路径 | 墙钟 | 峰值 RSS |
| --- | ---: | ---: |
| PyMuPDF 原生提取与 EPUB 封装，3 次 | 2.21–2.29 s，中位数 2.23 s | 118–120 MiB |
| Marker 2.2.1 / Indra ONNX CPU，初次含权重下载 | 57.11 s | 1,067 MiB |
| Marker 2.2.1 / Indra ONNX CPU，权重缓存且 HF 离线 | 11.49 s | 1,019 MiB |
| MinerU 4.2.3 Basic / ONNX CPU，初次含权重下载 | 229.87 s | 4,840 MiB |
| MinerU 4.2.3 Basic / ONNX CPU，完全复用本地权重 | 53.77 s | 4,511 MiB |
| Calibre 9.19.0 EPUB → AZW3 | 0.35 s | 144 MiB |

模型路径的工作量与原生提取不同。样本只代表本次页数、版式、并发和参数。 [基线重复测量](../evidence/baseline-repeats.json) · [模型运行记录](../evidence/model-runs.txt) · [Calibre 记录](../evidence/calibre.txt)

单卡 WebGPU 完成两次 26 页全量试跑，含容器启动的墙钟时间分别为 49.50 s 和 48.98 s。GPU 0 以 250 ms 采样的显存峰值为 3,331/3,332 MiB，相对运行前均增加 3,324 MiB。GPU 1 全程保持 7 MiB、利用率 0%。 [单卡性能和运行库哈希](../evidence/mineru-v100.txt)

## 兼容性与版本

- Marker 2.2.1 的 `fast` 模式完成全部 26 页 CPU 解析。受控文字 4/4、扫描文字 3/3、简单表 9/9，公式丢失分母，合并表标题被分离，原 JPEG 和 SVG 未作为这页的独立图输出。作为备用解析、OCR 候选及失败交叉复核路径保留。
- 已装入的 Marker 2.2.1 依赖 Surya 0.24.0。其默认 NVIDIA 配置使用 vLLM 0.25.1 和 BF16。vLLM 0.25.1 的官方最低计算能力是 7.5，V100 为 7.0，因此淘汰该默认 GPU 组合。自定义旧版 vLLM 或其他引擎仍需证明能加载当前 Surya 权重和完整推理。 [Marker 模式文档](https://github.com/datalab-to/marker) · [vLLM 0.25.1 要求](https://docs.vllm.ai/en/v0.25.1/getting_started/installation/gpu/#requirements)
- MinerU 4.2.3 Basic 完成全部 26 页 CPU 解析。受控文字 4/4、扫描文字 3/3、简单表 9/9，分式 LaTeX 与合并表头均匹配。它把受控矢量图裁成 JPEG，并漏掉同页的原始嵌入 JPEG。上述结构准确性支持将它用作结构候选，原始图像仍从 PDF 获取。 [模型核查](../evidence/model-observations.json)
- MinerU 4.2.3 Basic 在单张 V100 上通过 Vulkan/WebGPU 跑完 26 页。布局、OCR 检测与识别、公式、表格分割使用 WebGPU 优先的 ONNX 会话，表格分类和 SLANet Plus 按当前配置在 CPU 运行。受控内容评分和 CPU 路线一致。运行环境使用 ONNX Runtime 1.32.0 和 WebGPU EP 0.6.0。上游 Standard 使用的 vLLM 0.21.0 官方最低计算能力为 7.5，因此实际通过的 GPU 路线为 Basic WebGPU。 [模型 GPU 运行记录](../evidence/mineru-v100.txt) · [MinerU GPU 参数](https://opendatalab.github.io/MinerU/usage/advanced_cli_parameters/) · [vLLM 0.21.0 要求](https://docs.vllm.ai/en/v0.21.0/getting_started/installation/gpu/#requirements)
- 基线锁定 Python 3.14.5、PyMuPDF 1.27.2.3、Pillow 12.2.0、Java 21.0.13.1、EPUBCheck 5.4.0 和 Calibre 9.19.0。两个模型 CPU 环境分别冻结 Python 包依赖，Indra 权重快照为 `a04fa100e778192aa54d040a983983c6d3ee4ce5`，MinerU ONNX 模型库快照为 `de70e917d417d8bdee7b985f9431d52b35efcd23`。独立 PaddleOCR 适配器及其 GPU 环境待验证。MinerU 本次通过 ONNX 使用 PP-OCR 权重。 [CPU 权重文件校验](../evidence/model-weights.sha256)
- PyMuPDF 的分发许可需按 AGPL 或商业授权选定。Indra 权重有独立的 Datalab OpenRAIL-M 条款。 [PyMuPDF 许可](https://pymupdf.readthedocs.io/en/2.1/about.html#license-and-copyright) · [Indra 模型卡](https://huggingface.co/datalab-to/indra-ocr)

## Kindle

EPUBCheck 5.4.0 为零错误、零警告。Calibre 成功生成 AZW3，经 AZW3 → EPUB 回读后保留 9 条目录、4 段受控原文、9 个表格单元格、原图、SVG、两个 PNG 局部回退和 25 张整页图。Linux 下另用 Chrome 检查了受控 XHTML。当前设备验收走 Send to Kindle 实际转换和目标 Kindle 实机阅读，由用户操作。 [EPUBCheck 日志](../evidence/epubcheck.txt) · [往返证据](../evidence/delivery.json) · [Send to Kindle](https://www.amazon.com/sendtokindle)

## 选型

采用 PyMuPDF 作为来源坐标、原生文字、图像和矢量对象的主通道。MinerU Basic 单卡 WebGPU 是结构候选，Marker Fast 是扫描 OCR 的 CPU 备用路线。原文定位和覆盖检查通过后才采用模型结果。复杂公式、表格和阅读顺序无法确认时保留局部原图，区域也无法定位时使用整页回退并报告。EPUB3 由 BookIR 渲染并经过 EPUBCheck 零警告门槛。Calibre 用于本地格式转换证据。第一阶段等待 Kindle 实机结果后关闭。
