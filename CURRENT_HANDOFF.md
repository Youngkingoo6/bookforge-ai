# 当前交接

2026-12-01，北京时间。第一阶段与第二阶段验收通过，当前进入第三阶段本地工作台。

## 已完成

- 初始化项目规则、README、产品需求、总体架构、BookIR、分期计划、验收与运维文档。
- 双卡可见，GPU 0 和 GPU 1 已各自在临时 Docker 容器执行 `sm_70` CUDA 探针。Qwen 服务经用户授权已停止，GPU 0 成功在单卡隔离容器上运行 MinerU 26 页完整基准。 [GPU 运行记录](evidence/mineru-v100.txt)
- 提交 26 页基准 PDF、BookIR 草案生成脚本和最小 EPUB3。确认关键中文、原始 JPEG、SVG、普通表以及公式和合并表回退。
- EPUBCheck 5.4.0 零错误、零警告。Calibre 往返检查通过。MinerU Basic 与 Marker Fast 都完成 CPU 基准。依赖已分环境冻结，权重文件 SHA-256 已记录。Marker 默认 Surya/vLLM GPU 路线架构门槛高于 V100。
- 修复基准 PDF 中 7 条教材书签的不换行空格编码。PDF、BookIR、EPUB 和 Calibre 往返已核对 9 条目录标题与目标页，基准 26 页正文和渲染像素与修复前一致。 [书签比对](evidence/bookmark-fix.txt)
- 修复版 AZW3 经 USB 复制后校验 SHA-256，并通过 Kindle Paperwhite（第 10 代，固件 5.18.1.1.1）实机测试。目录、第 2 章整页图、练习页字号重排和图表公式、扫描页可读性均已确认。 [实机记录](evidence/kindle-usb.md)
- 当前采用 PyMuPDF 原生提取和来源索引为底座。模型输出进入待验证的解析候选，整页或局部图用于保真。
- Qwen 停机前验证了文本、扫描图和表格接口。受控分式大小写不准确，公式采用 MinerU 的专用识别候选，并保留原图回退。 [Qwen 测试记录](evidence/llama-api-smoke.json)
- 原始会话分享链接仅返回标题及分享元数据。本阶段以用户提供的项目总指令为准。

## 已知问题和下一步

转换核心已实现 BookIR 1.0、来源区域、解析候选、保真回退、按哈希恢复和 EPUBCheck 发布门槛，五项核心验收用例通过。本地工作台将提供上传、作业恢复、对照复核与下载。Kindle 交付采用本地转换和 USB 导入。扫描页图片内文字保持原排版，Marker 仅启用 CPU 备用路径。 [实测报告](docs/PHASE1_REPORT.md) · [验收](docs/ACCEPTANCE.md)

```bash
cd /home/ubuntu/Work/bookforge-ai
scripts/reproduce.sh
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
scripts/run_mineru_v100.sh 0
git status --short --branch
```
