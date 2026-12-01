# 当前交接

2026-12-01，北京时间。第一阶段本地技术验收已完成，整体验收等待用户的目标 Kindle 实机结果。

## 已完成

- 初始化项目规则、README、产品需求、总体架构、BookIR、分期计划、验收与运维文档。
- 双卡可见，GPU 0 和 GPU 1 已各自在临时 Docker 容器执行 `sm_70` CUDA 探针。Qwen 服务经用户授权已停止，GPU 0 成功在单卡隔离容器上运行 MinerU 26 页完整基准。 [GPU 运行记录](evidence/mineru-v100.txt)
- 提交 26 页基准 PDF、BookIR 草案生成脚本和最小 EPUB3。确认关键中文、原始 JPEG、SVG、普通表以及公式和合并表回退。
- EPUBCheck 5.4.0 零错误、零警告。Calibre 往返检查通过。MinerU Basic 与 Marker Fast 都完成 CPU 基准。依赖已分环境冻结，权重文件 SHA-256 已记录。Marker 默认 Surya/vLLM GPU 路线架构门槛高于 V100。
- 修复基准 PDF 中 7 条教材书签的不换行空格编码。PDF、BookIR、EPUB 和 Calibre 往返已核对 9 条目录标题与目标页，基准 26 页正文和渲染像素与修复前一致。 [书签比对](evidence/bookmark-fix.txt)
- 当前采用 PyMuPDF 原生提取和来源索引为底座。模型输出进入待验证的解析候选，整页或局部图用于保真。
- Qwen 停机前验证了文本、扫描图和表格接口。受控分式大小写不准确，公式采用 MinerU 的专用识别候选，并保留原图回退。 [Qwen 测试记录](evidence/llama-api-smoke.json)
- 原始会话分享链接仅返回标题及分享元数据。本阶段以用户提供的项目总指令为准。

## 已知问题和下一步

1. 用户使用 [修复版 EPUB](output/bookforge-phase1.epub) 经 Send to Kindle 做 [目标设备验收](docs/OPERATIONS.md#kindle-人工验收)，回传设备、固件和结果。
2. 核对 [实测报告](docs/PHASE1_REPORT.md) 与 [验收](docs/ACCEPTANCE.md)，关闭第一阶段门槛后再开展转换核心阶段。当前真实教材页以整页保真为主，Marker 仅启用已验证的 CPU 备用路径。

```bash
cd /home/ubuntu/Work/bookforge-ai
scripts/reproduce.sh
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
scripts/run_mineru_v100.sh 0
git status --short --branch
```
