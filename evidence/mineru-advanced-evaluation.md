# MinerU Advanced 教材样页评估

2026-12-02，北京时间。在独立目录抽取同一份教材的 PDF 第 293、299、308、340、343、362 页。对比 MinerU 4.2.3 的 Basic、Standard 和 Advanced 原始解析结果，以及各自经当前 BookForge 规则导出的 EPUB。

## 运行结果

使用物理 GPU 0 的 Tesla V100-SXM2 16 GB（`sm_70`）。每次只向容器开放这一张卡，绑定相同四个 CPU 核心，使用本机权重、隔离网络和相同 `--ocr-mode ocr`。ONNX 日志确认 WebGPU 提供程序，Standard 和 Advanced 日志确认 llama.cpp 的 GPU 运行策略。VLM 使用 MinerU 4.2.3 指定的 MinerU2.5-Pro-2605-1.2B Q8_0 GGUF 和多模态投影权重，两份文件均通过上游 SHA-256 校验。 [MinerU 权重说明](https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/model_source.md)

| 模式 | 6 页总耗时 | GPU 0 峰值显存占用 | 样本 EPUBCheck |
| --- | ---: | ---: | --- |
| Basic | 10.20 秒 | 2,474 MiB | 零错误、零警告 |
| Standard | 31.48 秒 | 3,292 MiB | 零错误、零警告 |
| Advanced | 48.32 秒 | 3,286 MiB | 零错误、零警告 |

计时包含容器启动和模型加载，显存每 250 毫秒采样。每个模式运行一次。另用同样四核在宿主机跑了一次 Basic CPU，耗时 10.19 秒。该六页样本的时间和排版结果适用于这次对比。

## 逐页核对

| 原 PDF 页 | Advanced 识别结果 | 当前 BookForge 导出 |
| --- | --- | --- |
| 293 | 修正正文一处「收人」。把原页辅助编号 258 带进「累退税」释义。Basic 和 Standard 的释义里都无该编号。 | 三条边注均到页末。Advanced 的「累退税」释义仍含 258。 |
| 299 | 10 个关键概念分别识别成独立文字块。Basic 和 Standard 将概念连成三个块。 | Advanced 的概要和复习题有双栏，关键概念未保持原书三栏。Basic 和 Standard 的三栏仍把同栏概念连写。 |
| 308 | 识别出表 14-1、图 14-2、表题和图文说明。Basic 和 Standard 的对应表块、图块缺这些题注。 | Advanced 的表号、表题作为文字输出。表格图裁切范围仍以数据区为主，图 14-2 仍拆分输出。 |
| 340 | 4 个关键概念分别识别成独立文字块，并把正文「进人」识别为「进入」。 | 与第 299 页相同，Advanced 的关键概念未保持原书三栏。 |
| 343 | 正确识别总成本、边际成本和需求的三个公式。另给部分正文变量加了行内 LaTeX 标记。 | 当前转换规则产生 4 个局部原图回退。Basic 有 2 个，Standard 有 3 个。 |
| 362 | 把「电影票」段末的续句排到漫画前。Basic 和 Standard 在漫画后才放续句。 | 续句顺序改善，仍是独立段落，漫画和图注仍需成组处理。 |

这次对比支持将 Advanced 用作难页的候选来源。它改善了编号题注、关键词分行和一处绕图阅读顺序。辅助编号、三栏恢复和公式文字回退仍需按原页核验。全书默认模式目前采用已验收的 Basic。 [正文排版和图表标准](../docs/CONVERSION_STANDARD.md)

原始运行日志、显存 CSV、两份模型的校验记录命令、六页样本、解析 ZIP、逐块 JSON 和样本 EPUB 位于本机 `.cache/workbench/mineru-advanced-20261202/`。在仓库根目录运行 `bash .cache/workbench/mineru-advanced-20261202/run-tier.sh basic`，再分别运行 `standard`、`advanced`。结果由同目录的 `inspect-tier.py` 转成 EPUB 并核验。
