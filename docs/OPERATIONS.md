# 运行与复现

## 独立转换核心

```bash
uv venv --python 3.14.5 .venv-core
uv pip sync --python .venv-core/bin/python requirements-core.lock
.venv-core/bin/python -m bookforge input.pdf --workspace bookforge-data/example \
  --rights '提供者有权处理此文档' --language zh-Hans --kindle \
  --epubcheck .tools/epubcheck-5.4.0/epubcheck.jar
.venv-core/bin/python -m unittest discover -s tests -p test_core.py -v
```

初次准备基准和 EPUBCheck 时执行下文的 `scripts/reproduce.sh`。核心验收需额外执行 `scripts/run_model_cpu.sh mineru` 生成基准解析结果。转换命令可接受 `--mineru`、`--marker`、`--paddleocr` 本地解析输出。处理目录保存原始 PDF、各版 BookIR、质量报告、EPUBCheck 证据和通过校验的导出。

## 本地工作台开发与验证

```bash
uv venv --python 3.14.5 .venv-workbench
uv pip sync --python .venv-workbench/bin/python requirements-workbench.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv-workbench/bin/uvicorn workbench.api:app --host 127.0.0.1 --port 18086
```

工作台默认连接本机 15483 的开发 PostgreSQL 和 16383 的开发 Redis。另一个终端使用相同数据目录运行 `.venv-workbench/bin/celery -A workbench.worker:QUEUE worker --concurrency 1`。可使用 `BOOKFORGE_DATABASE`、`BOOKFORGE_BROKER` 和 `BOOKFORGE_DATA` 指定独立环境。设置 `BOOKFORGE_MINERU_BIN` 和 `MINERU_HOME` 并准备本地权重后，可直接从 PDF 启动 MinerU CPU 任务。

准备第一阶段的模型测试输出后，执行 `python3 scripts/check_workbench.py` 与 `npm --prefix frontend run check:ui`。自定义浏览器用 `BOOKFORGE_CHROME`，自定义 API 地址用 `--base` 和 `BOOKFORGE_URL`。

## 第一阶段基准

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

在已创建 MinerU Python 环境和缓存模型的本机，运行 `scripts/run_mineru_v100.sh 0` 复测物理 GPU 0。脚本使用已锁摘要的 CUDA 容器，限定 CUDA 和 Vulkan 可见设备，校验容器内两套接口均只见一张卡，离线解析 26 页。命令输出结果目录，目录内包含日志、原始解析包、两卡每 250 ms 的显存及利用率采样和挂载库哈希。默认 CPU 亲和范围是 20–23，可设 `BOOKFORGE_CPUSET` 调整。使用 `.venv/bin/python scripts/check_models.py --mineru <结果目录>/mineru-result.zip` 比较受控真值。

## Kindle 人工验收

1. 在本机运行 `scripts/reproduce.sh` 生成经 EPUBCheck 校验的 EPUB3 和本地转换的 AZW3。通过 USB 把 `output/bookforge-phase1.azw3` 复制到 Kindle 的 `documents` 目录，核对文件 SHA-256 后安全弹出设备。在 Kindle 图书馆打开样本，记录型号和固件。 [样本校验值](../evidence/sample-sha256.txt)
2. 检查 9 条目录标题和跳转。用目录定位 **Controlled mechanics worksheet**（源 PDF 第 25 页），核对中文、折线图、表格 9 个单元格、分式和合并表截图。调大字号确认正文能重排。
3. 检查 **Scanned observation sheet**（源 PDF 第 26 页）和一张教材整页图，确认页面完整且文字可辨认。扫描页的字号保持原样。记录导入、打开及各项通过或失败，失败项附标题和截图。 [Calibre 往返证据](../evidence/delivery.json)

## CPU 模型试跑

```bash
taskset -c 24-27 scripts/run_model_cpu.sh marker
MINERU_MODEL_SOURCE=huggingface taskset -c 20-23 scripts/run_model_cpu.sh mineru
sha256sum -c evidence/model-weights.sha256
.venv/bin/python scripts/check_models.py
```

按当前主机可用的逻辑 CPU 调整 `taskset` 范围。脚本使用两个独立的 Python 锁文件，原始模型结果和日志写到 `.cache/`。首次运行需要下载权重。复用已经下载的权重时，Marker 可设 `HF_HUB_OFFLINE=1`，MinerU 可设 `MINERU_MODEL_SOURCE=local`。模型资源及权重快照见 [模型证据](../evidence/model-observations.json)。
