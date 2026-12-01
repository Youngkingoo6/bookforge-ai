# 当前交接

2026-12-01，北京时间。当前阶段为技术可行性验证。阶段材料已整理，整体验收等待 V100 实际模型推理和 Kindle 人工结果。

## 已完成

- 初始化项目规则、README、产品需求、总体架构、BookIR、分期计划、验收与运维文档。
- 双卡可见，GPU 0 和 GPU 1 已各自在临时 Docker 容器执行 `sm_70` CUDA 探针。采样时单卡剩余 607/803 MiB，已有模型服务保持运行。
- 提交 26 页基准 PDF、BookIR 草案生成脚本和最小 EPUB3。确认关键中文、原始 JPEG、SVG、普通表以及公式和合并表回退。
- EPUBCheck 5.4.0 零错误、零警告。Calibre 往返检查通过。MinerU Basic 与 Marker Fast 都完成 CPU 基准。依赖已分环境冻结，权重文件 SHA-256 已记录。Marker 默认 Surya/vLLM GPU 路线架构门槛高于 V100。
- 当前采用 PyMuPDF 原生提取和来源索引为底座。模型输出进入待验证的解析候选，整页或局部图用于保真。
- 原始会话分享链接仅返回标题及分享元数据。本阶段以用户提供的项目总指令为准。

## 已知问题和下一步

1. 有单卡可用窗口时，验证 MinerU ONNX/WebGPU Basic 与可用的 Marker GPU 替代路线，记录权重、执行后端、精度、峰值显存和失败类型。保留现有服务。
2. 使用 [运行手册](docs/OPERATIONS.md#kindle-人工验收) 验证 Kindle Previewer、Send to Kindle 和目标实机，再补齐验收。
3. 核对 [实测报告](docs/PHASE1_REPORT.md) 与 [验收](docs/ACCEPTANCE.md)，关闭第一阶段门槛后再开展转换核心阶段。当前真实教材页以整页保真为主。

```bash
cd /home/ubuntu/Work/bookforge-ai
scripts/reproduce.sh
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
git status --short --branch
```
