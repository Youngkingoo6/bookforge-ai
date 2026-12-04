# BookForge AI 当前交接

2026-12-04 北京时间。本地工作台已跑通 PDF → OCR → 带来源的 BookIR → 对照复核 → EPUBCheck → EPUB / Kindle AZW3。四阶段基准已验收。接手单本教材时，先核对项目 ID、原 PDF 物理页和当前修订，同一本书在工作台里有多个项目。[阶段验收](docs/ACCEPTANCE.md) · [转换与保真标准](docs/CONVERSION_STANDARD.md)

## 从这里继续

| 工作内容 | 当前项目或入口 | 最近核对的结果 |
| --- | --- | --- |
| 教材图组、双栏目录 | [第 16 页起的对照工作台](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=16) | 项目 `9f01b1be`，修订 `662ffd23`，选第 11–30 页。第 16–17 页保留文字与连线，第 18–26 页目录宽屏并排、窄屏先左后右。第 25 页左栏开头四项已经恢复为可重排目录。 |
| 双卡 OCR 分批 | [分批与重试测试](tests/test_parallel_scan.py) · [运行手册](docs/OPERATIONS.md) | 新 Advanced 作业按部署卡数分批，默认每批最多 16 页。两张 V100 实测第 11–30 页各领 10 页，按原页序合并。截图对应的旧项目 `52f98e9b` 当时以 16 + 4 完成，本次交接读回其当前修订为 `03d7951c`。 |
| 范围转换、页脚 | [第 10 页预览](http://127.0.0.1:18088/?job=e4a7eb48-d39b-4674-bf09-7b5391b26a69&page=10) | 项目 `e4a7eb48`，修订 `02f62a1f`。保留原 PDF 第 1–10 页。提取器 28 按原图核对列表标记。第 10 页新增纠正 17 个行首中点，21 项统一为 `•`。与父修订 `9e37be97` 的十页 XHTML 逐页比对，仅这 17 个字符变化，EPUBCheck 零错误零警告。 |

**教材待复核**　项目 `9f01b1be` 第 18 页块 `p18-3` 把「经济学十大原理」识别成「经济壮大原理」。可从工作台对照原页。[第 18 页](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=18)

## 栏目标志

导出器 44 为已标记的栏目标志设置独立的显示高度上限，默认 2 em，可在「排版设置 → 插图与图注」调整。第 37 页 `p37-1` 的裁切图为 108 × 107 像素。在 390 和 1440 像素窗口中均显示约 26 × 26 像素，「参考资料」四字在一行内与图标居中对齐。预览与 EPUB 已核对，原裁切资源逐字节一致，EPUBCheck 零错误、零警告。[第 37 页预览](http://127.0.0.1:18088/?job=085eabd8-86a7-468d-af79-fbcd454caf55&page=37)

提取器 30 在[排版设置](http://127.0.0.1:18088/?settings=layout)的「下次转换 · 栏目标志」提供保留原图开关，以及同行间距、图标宽度和高度上限。默认启用，适用于被读成 NEWS 的新闻摘录、案例研究标志和「参考资料」旁被读成「图」的页眉标志。任务排队时保存设置，重新转换以应用变更。

项目 `085eabd8` 复用第 31–35、36–40 页两个 Advanced 批次更新到 `cf40df5c`。与原修订 `c70020fd` 逐块比对，只有 `p37-1` 从文字变为源图标，`p37-2` 仍为可选文字「参考资料」。在 390 和 1440 像素窗口核对了设置值与图标，EPUBCheck 零错误零警告。[第 37 页](http://127.0.0.1:18088/?job=085eabd8-86a7-468d-af79-fbcd454caf55&page=37)

## 插图与图注

导出器 43 将同一尺寸规则扩展到独立位图、矢量插图和二维码，沿用已保存的尺寸选项。设置入口为「排版设置 → 插图与图注 → 插图与二维码尺寸」。在 1440 和 390 像素窗口抽查，项目 `085eabd8` 第 34、40 页答题二维码图块宽度均约 91 px，项目 `e4a7eb48` 第 6 页作者照片分别约 297 和 275 px。两个项目共 20 页预览与 EPUB 的 XHTML、CSS 一致，导出图像与修订资源字节相同。对两处答题码和第 4 页两个码使用 ZXing 直接解码，原资源和两种窗口截图均只有第 4 页 `p4-20` 成功。[第 34 页二维码](http://127.0.0.1:18088/?job=085eabd8-86a7-468d-af79-fbcd454caf55&page=34) · [第 6 页独立插图](http://127.0.0.1:18088/?job=e4a7eb48-d39b-4674-bf09-7b5391b26a69&page=6)

[排版设置](http://127.0.0.1:18088/?settings=layout) 的「插图与图注」默认自动识别。图下说明和来源使用注释字号。导出器 42 默认按原 PDF 图框宽度显示图片，窄于图框时等比缩小，原资源仍随 EPUB 打包。也可选择「按原图像素」或「适应栏宽」。已有任务刷新预览或重新导出即可应用。

项目 `085eabd8` 修订 `c70020fd` 的第 32、35、37、38 页共 4 张插图和 8 段图注。在 1440 和 390 像素窗口中，第 32 页图片从 345 × 233 调整为约 184 × 124 像素，其余三张宽度依次为 120、128、172 像素。图注均为 10.66 px。将阅读框收窄至 160 像素时，第 32 页图片等比缩到内容区的 128 像素宽，无需横向滚动。十页预览与 EPUB 的 XHTML、CSS 一致，EPUBCheck 零错误零警告。[第 32 页预览](http://127.0.0.1:18088/?job=085eabd8-86a7-468d-af79-fbcd454caf55&page=32)

## 页末注释

项目 `085eabd8` 第 31–40 页复用 Advanced 检查点更新到修订 `c70020fd`。提取器 29 支持同一 OCR 块内冒号后换行的释义。第 39 页「产权」「市场失灵」「外部性」「市场势力」均进入页末注释区。与旧修订 `72e929d6` 比对，新增三处边注标记，各块文字和来源一致。[第 39 页](http://127.0.0.1:18088/?job=085eabd8-86a7-468d-af79-fbcd454caf55&page=39)

在[排版设置](http://127.0.0.1:18088/?settings=layout)的「页末注释」分组可保存注释位置、字号、排列、条内换行及「数字边注（含星号）」处理方式。独立数字边码及其带一个尾随星号的形式默认删除，第 29 页的 `1\*`、2 和第 30 页的 3 可用于复验，两页印刷页码分别为 003 和 004。已有书籍刷新预览即可应用，重新导出会使用保存的规则。

工作台预览和 EPUB 共用页末注释排版。边注和脚注以正文字号的 82% 排在正文后、页脚前。每条另起一行，同一条内术语紧接释义并自动换行。第 29 页两组术语及释义、原脚注各自成行。已在该教材修订中删除右页边的 `1\*`（块 `p29-15`），可从修正记录撤销；页末编者注和印刷页码 `003` 已核对。浏览器复验运行 `node .cache/workbench/page-end-notes/check-layout.mjs`，覆盖 390 和 1440 px 的第 15、29、30 页。566 页快照共 98 页有注释、145 组，逐页核对块 ID 和分组顺序，EPUBCheck 零错误零警告，55 项自动化测试通过。[第 29 页](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=29)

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

- 本次交接在当前工作树重跑 `.venv-workbench/bin/python -m unittest discover -s tests`，53 项通过。
- 提取器 25、导出器 37 的已有全书复验覆盖 566 页，仅第 18–26 页 XHTML 变化，EPUBCheck 零错误、零警告。390 和 1440 px 浏览器验证及完整输出见本机 `.cache/workbench/toc-flow/`。正式版与原方案的差距见[架构对照](docs/ARCHITECTURE.md#与原始分享方案的对照)。
- 提取器 26 在生成 BookIR 时，根据既有目录栏、条目和页码两列、邻近页码顺序和原图表格线核对 OCR 表格候选。第 25 页四项保留来源转为文字，宽窄屏都可编辑且页码在左栏末端对齐。活动项目复用原 OCR 批次，人工修正记录为空。566 页对照仅 `p25-1` 变化，EPUBCheck 零错误、零警告。在仓库根目录运行 `PYTHONPATH=. .venv-workbench/bin/python .cache/workbench/toc-table/check-live.py` 可对照修订和预览，完整全书验收结果见 `.cache/workbench/toc-table/full-verified.log`。[第 25 页](http://127.0.0.1:18088/?job=9f01b1be-ab2b-45c2-b6b6-e7ad22e782e0&page=25)
- 后续交接在本页更新当前修订、待复核项和验证结果。逐次实验、旧修订与复现细节写入[交接历史](HANDOFF_HISTORY.md)。部署、浏览器验证与 Kindle 实机操作见[运行手册](docs/OPERATIONS.md)。
