# 当前交接

2026-12-01，北京时间。第一至第三阶段均已验收通过，第四阶段的部署和自动化验收已完成。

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
- 转换核心已覆盖来源索引、阅读顺序、可核对的保真回退、不可变修订以及经 EPUBCheck 校验的出版流程。工作台已验证 PDF 上传、原文与区域复核、调整顺序和导出，以及 Celery 中断恢复。 [工作台实测](evidence/workbench-validation.json)
- 本机 Compose 工作台地址为 [127.0.0.1:18088](http://127.0.0.1:18088/)。网关独立运行，PostgreSQL、Redis、API 和 Celery 位于内部网络。MinerU 使用缓存权重在 CPU 上运行。
- 部署版工作进程被强制终止后恢复了同一作业，返回 26 页。全部服务重启后，同一修订与原 AZW3 仍可下载。基准导出的 EPUBCheck 为零错误、零警告。 [部署实测](evidence/deployment-validation.json)

## 已知问题和下一步

第四阶段的 [部署版 AZW3](output/workbench-release/BookForge-Workbench-Acceptance.azw3) 已通过 USB 复制到 Kindle 并读回核对 SHA-256。设备已安全卸载，待确认实机阅读结果。部署基准有 22 页采用整页图保真，图片内文字字号保持原有版式。标注有来源的回退原因见 [质量报告](output/workbench-release/quality.json)。实机收到确认后，将型号、固件和各项实际结果写入证据，再关闭项目验收。 [验收](docs/ACCEPTANCE.md) · [复验步骤](docs/OPERATIONS.md#kindle-人工验收)

```bash
cd /home/ubuntu/Work/bookforge-ai
scripts/reproduce.sh
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
scripts/run_mineru_v100.sh 0
git status --short --branch
scripts/deploy_local.sh
curl -fsS http://127.0.0.1:18088/api/health
python3 scripts/check_release.py
```
