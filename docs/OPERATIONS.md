# 运行与复现

在仓库根目录执行。阶段一以离线命令行运行，下载文件和环境位于仓库的 `.cache/`、`.tools/` 和 `.venv/`。

```bash
scripts/reproduce.sh
cat evidence/epubcheck.txt
cat evidence/delivery.json
sha256sum -c evidence/sample-sha256.txt
pdftoppm -f 25 -l 26 -r 90 -png output/pdf/benchmark.pdf .cache/page
```

脚本核对上游 PDF 与 EPUBCheck 分发包哈希，生成 benchmark PDF、草案 BookIR、EPUB3、AZW3 和日志。EPUB 暂存在 `output/.phase1-stage.*`，只有 EPUBCheck 零警告通过才移动到发布样本路径。通过 `evidence/sample-sha256.txt` 查验本次产物。EPUB 带生成时间，重复导出时文件哈希可变。

## Docker 和 V100 探针

```bash
nvidia-smi --query-gpu=index,name,compute_cap,driver_version,memory.total,memory.free --format=csv
nvcc -arch=sm_70 -o .tools/bookforge-sm70 scripts/sm70.cu
gpu=0
docker run --rm --network none --gpus "device=$gpu" \
  -e NVIDIA_DRIVER_CAPABILITIES=compute,utility \
  --mount "type=bind,src=$PWD/.tools/bookforge-sm70,dst=/probe,readonly" \
  nvidia/cuda@sha256:29e5e3425e2e0f5a4e97c9fb4695ba4887cd78210a43cf94c3bcafc6ab01c5e6 /probe
```

对物理 GPU 0 与 1 顺序执行。每次先检查空闲显存和运行任务。模型试跑需要独立使用有充足余量的单卡，记录显存、选用执行提供程序和是否发生 CPU 回退。MinerU 的 Vulkan/WebGPU 设备选择独立于 `CUDA_VISIBLE_DEVICES`，CPU 复测应显式配置 `model.onnx_device: cpu`。 [MinerU GPU 参数](https://opendatalab.github.io/MinerU/usage/advanced_cli_parameters/)

## Kindle 人工验收

1. Windows 或 macOS 的 Kindle Previewer 打开 `output/bookforge-phase1.epub`，记录 Previewer 版本、转换结果和警告。
2. 在 Kindle 电子墨水屏预览档检查目录和第 25 页，验证中文、矢量线条、9 个单元格、分数横线和合并表截图片。
3. 经个人 Send to Kindle 上传同一 EPUB，等待送达，在实机记录型号、固件、导航、适合屏幕时的教材图片和能否放大、可重排内容调整字号后的表现。
4. 如果验证 USB 路径，用生成的 AZW3 在支持 KF8 的目标设备查看相同用例，记录与 Amazon 投递路径的差异。Calibre 往返检查的跑分见 [证据](../evidence/delivery.json)。

[Kindle Previewer 官方帮助](https://kdp.amazon.com/en_US/help/topic/G202131170) · [Send to Kindle 官方说明](https://www.amazon.com/sendtokindle)

## CPU 模型试跑

```bash
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
sha256sum -c evidence/model-weights.sha256
.venv/bin/python scripts/check_models.py
```

按当前主机可用的逻辑 CPU 调整 `taskset` 范围。脚本使用两个独立的 Python 锁文件，原始模型结果和日志写到 `.cache/`。首次运行需要下载权重。复用已经下载的权重时，Marker 可设 `HF_HUB_OFFLINE=1`，MinerU 可设 `MINERU_MODEL_SOURCE=local`。模型资源及权重快照见 [模型证据](../evidence/model-observations.json)。
