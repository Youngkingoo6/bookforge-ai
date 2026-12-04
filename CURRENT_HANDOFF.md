# BookForge AI 当前交接

2026-12-04 北京时间。本地工作台已跑通 PDF → OCR → 带来源的 BookIR → 对照复核 → EPUBCheck → EPUB / Kindle AZW3。四阶段基准已验收。接手单本教材时，先核对项目 ID、原 PDF 物理页和当前修订，同一本书在工作台里有多个项目。[阶段验收](docs/ACCEPTANCE.md) · [转换与保真标准](docs/CONVERSION_STANDARD.md)

## 从这里继续

| 工作内容 | 当前项目或入口 | 最近核对的结果 |
| --- | --- | --- |
| 教材图组、双栏目录 | [第 16 页起的对照工作台](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=16) | 项目 `9f01b1be`，修订 `24cef6fb`，选第 11–30 页。第 16–17 页保留文字与连线，第 18–26 页目录宽屏并排、窄屏先左后右。 |
| 双卡 OCR 分批 | [分批与重试测试](tests/test_parallel_scan.py) · [运行手册](docs/OPERATIONS.md) | 新 Advanced 作业按部署卡数分批，默认每批最多 16 页。两张 V100 实测第 11–30 页各领 10 页，按原页序合并。截图对应的旧项目 `52f98e9b` 以 16 + 4 完成，修订 `c9097f8b`。 |
| 范围转换、页脚 | [第 10 页预览](http://127.0.0.1:18088/?job=e4a7eb48-d39b-4674-bf09-7b5391b26a69&page=10) | 项目 `e4a7eb48`，修订 `9e37be97`。BookIR 保存原书 566 页中的第 1–10 页，按原 PDF 页号定位。 |

**教材待复核**　项目 `9f01b1be` 第 18 页块 `p18-3` 把「经济学十大原理」识别成「经济壮大原理」。第 25 页块 `p25-1` 把左栏开头四条目录识别为表格，目前按原图保留。两处已在当前修订读回，可从工作台对照原页。[第 18 页](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=18) · [第 25 页](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=25)

## 接手时核对现场

转换核心、工作台、双卡调度、测试和本交接文档均随 `main` 分支提交。在本机仓库根目录运行以下命令可核对当前版本和现场。交接时工作台启用了热重载，两张 V100 各绑定一个 worker，健康接口正常，5 个项目均待复核。

```bash
cd /home/ubuntu/Work/bookforge-ai
git log -1 --oneline
git status --short --branch
git diff --stat
curl -fsS http://127.0.0.1:18088/api/health
curl -fsS 'http://127.0.0.1:18088/api/jobs?page=1&page_size=10' | python3 -m json.tool
docker ps --filter label=com.docker.compose.project=bookforge --format '{{.Names}} {{.Status}}'
```

## 按问题找代码和数据

| 要查什么 | 从哪里开始 |
| --- | --- |
| GPU 绑定、任务领取、已保存与正在提取的页数 | [部署时选卡](scripts/configure_gpu_workers.py) → [分批、检查点、重试](workbench/worker.py) → [日志进度](workbench/progress.py) → [API](workbench/api.py) |
| OCR 区域、图组、阅读顺序、原 PDF 页号 | [提取与来源](bookforge/extract.py) · [扫描版布局](bookforge/scan_layout.py) · [BookIR 规范](docs/BOOKIR_SPEC.md) |
| 修订、预览、正式导出 | [修订与导出入口](bookforge/convert.py) · [人工复核](bookforge/review.py) · [EPUB 排版](bookforge/epub.py) · [前端](frontend/src/main.tsx) |
| 本机项目文件 | `bookforge-data/jobs/<完整项目 ID>/`。原文在 `input.pdf`，Advanced 批次在 `advanced-ocr-batches/`，合并结果在 `advanced-ocr.json`，各版 BookIR 在 `revisions/`。当前修订指针由工作台 API 返回。 |
| 验证证据 | 仓库的 [evidence](evidence/) 保存阶段验收。本机 `.cache/workbench/guide-ocr/` 保存图组复验，`.cache/workbench/toc-flow/` 保存目录、浏览器与全书对照日志。项目文件和这些缓存仅在本机。 |

## 最近验证与后续维护

- 本次交接在当前工作树重跑 `.venv-workbench/bin/python -m unittest discover -s tests -q`，52 项通过。
- 提取器 25、导出器 37 的已有全书复验覆盖 566 页，仅第 18–26 页 XHTML 变化，EPUBCheck 零错误、零警告。390 和 1440 px 浏览器验证及完整输出见本机 `.cache/workbench/toc-flow/`。正式版与原方案的差距见[架构对照](docs/ARCHITECTURE.md#与原始分享方案的对照)。
- 后续交接在本页更新当前修订、待复核项和验证结果。逐次实验、旧修订与复现细节写入[交接历史](HANDOFF_HISTORY.md)。部署、浏览器验证与 Kindle 实机操作见[运行手册](docs/OPERATIONS.md)。
