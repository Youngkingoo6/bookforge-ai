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

新建项目的本地预览可运行 `node frontend/scripts/check-import.mjs`。对照编辑器的只读复验使用 `node frontend/scripts/check-review.mjs`，默认访问本机 18088 上既有的两份 566 页教材项目，拦截所有非 GET 的 API 调用。复验按 [当前交接](../CURRENT_HANDOFF.md) 中的两份教材目录与页内锚点断言。可用 `BOOKFORGE_REVIEW_JOB` 和 `BOOKFORGE_INDEXED_JOB` 指定相应项目的副本。截图写入 `.cache/workbench/review-editor/`。完整的 `check:ui` 会创建、修改、导出并删除一个测试项目，建议用独立的开发数据库、队列和数据目录。

## 本机 Compose 部署

```bash
scripts/deploy_local.sh
docker compose --env-file bookforge-data/compose.env ps
curl -fsS http://127.0.0.1:18088/api/health
```

工作台默认只在本机的 `http://127.0.0.1:18088/` 提供访问。 需要局域网访问时，在 `bookforge-data/compose.env` 设置 `BOOKFORGE_LAN_IP` 为电脑的局域网 IPv4 地址，再运行部署脚本。它会加入 `compose.lan.yaml`，同一个端口同时绑定本机和该局域网地址。当前书架地址为 `http://192.168.0.102:18088/?shelf=1`。标准模式由独立 Nginx 网关提供前端与 API。PostgreSQL、Redis、API 和 Celery 使用 Compose 内网。首次部署时将生成数据库密码并保存在 `bookforge-data/compose.env`。初次部署前可用 `BOOKFORGE_PORT` 设定端口，或修改已生成配置中的端口字段。不要重生成已关联数据库卷的密码。

工作台的 `/data/jobs` 挂载到仓库下的 `bookforge-data/jobs/`。可直接打开 `<项目 ID>/advanced-ocr.json` 查看 Advanced 合并结果，或查看 `advanced-ocr-batches/` 下的批次 JSON。已有项目首次切换时，部署脚本在作业空闲后暂停工作台，复制并核对文件内容和硬链接，再启用挂载。原命名卷保留切换前的项目快照。后续写入保存在宿主机目录。

### 热重载

```bash
scripts/deploy_local.sh --hot-reload
```

启用后继续访问原工作台地址。保存 `frontend/src/` 下的文件时，浏览器自动更新。保存 `workbench/` 或 `bookforge/` 下的 Python 文件时，API 重载，工作进程完成手上的任务后加载新代码。预览会随浏览器刷新，已经导出的 EPUB 在重新导出后应用代码变更。依赖或容器配置变动时重新运行部署脚本。热重载设置在本机持续生效，运行 `scripts/deploy_local.sh --no-hot-reload` 可恢复静态服务。

点击工作台顶栏的「设置」会在新标签页打开设置菜单，可在「系统配置」和「排版设置」之间切换，也可直接访问 `/?settings=system` 或 `/?settings=layout`。在「排版设置」可以调整同行和同列的交叠阈值、分栏衔接、对齐优先级、共享左边界、首行缩进、正文和表格样式及页面间距。同行和同列阈值填负数可允许小间隙。首行缩进可以沿用原图、关闭自动缩进或设置固定值，已有的手动样式优先。保存后，打开或刷新项目预览即可应用新排版。要恢复默认值，先点击「恢复默认值」再保存。已发布的项目可点「重新导出」，同一修订会根据保存的设置生成 EPUB 和 AZW3。

「页面间距」可分别设置上下内边距（默认 5%）和左右内边距（默认 2%）。旧设置中单独保存的页面内边距沿用为上下值。项目导出区的「书籍作者」按原书署名填写，点导出时保存到该项目，并写入 EPUB 和 AZW3 的作者元数据。已识别的原书封面作为书库封面嵌入。

「下次转换 · 目录识别」提供目录表格纠正开关、目录栏边界容差和表格线长度阈值，默认启用、2.5% 和 65%。这组设置在生成 BookIR 时应用。保存后对已有项目执行「重新识别」可用新规则生成修订，符合条件的已有 OCR 批次会复用。

「下次转换 · 原生 PDF 阅读顺序」设置在下次从 PDF 提取原生文字、生成 BookIR 时应用。同行、同列、对齐、首行缩进的显示方式和正文样式直接应用于已有 BookIR 的预览和重新导出。

「页脚对齐」默认让识别为页脚的整行靠右。「页脚页码位置」默认把同排页码放在页脚文字之后，也可选择原 PDF 顺序。「页脚区域起点」的默认值为原页高度的 85%，用于核对 OCR 标出的页脚和页码。页脚也可选择跟随通用对齐规则。

默认值、字段说明和取值校验都定义在 [layout_settings.py](../bookforge/layout_settings.py)。界面保存的改动写入 `bookforge-data/jobs/layout-settings.json`。任务排队时保存当时的设置，重试沿用该任务的设置。设置值参与导出缓存计算。

「系统配置」可调整 Basic 和 Advanced 的 OCR 批次大小、单批和整任务超时、PDF 与模型结果的单文件限额、预览文字修正上限及网关请求大小上限。默认 PDF 为 1 GiB，模型结果为 128 MiB，文字修正为 30,000 个字符，请求体为 1,153 MiB。网关流式转发，由工作台入口统一限制整个请求体，包括表单内容。上传由 API 暂存，处理目录保留原 PDF。保存后，上传和文字修正限额对后续请求生效。新作业和手动重试使用新批次与超时，已排队或运行中的作业使用当时的设置。系统配置保存到 `bookforge-data/jobs/system-settings.json`，默认值定义在 [system_settings.py](../workbench/system_settings.py)。

项目首页支持按书名和状态组合筛选，结果按每页 10、20 或 50 个项目分页。勾选行或「全选本页」后可翻页继续选择。切换书名或状态筛选时清除选择。单个或批量删除已结束的项目需要确认。确认后项目从工作台移除，后台清理工作台内的 PDF 副本、修订和导出文件。

新建项目可在「扫描版 OCR」下选择「Advanced（GPU）」或「Basic（CPU）」。本机 GPU 模式可用时默认 Advanced。已上传的项目可从「OCR 重新识别」选择模式。Advanced 默认每批最多 16 页，多卡按所选页数均分批次，例如两张卡扫描第 11–30 页时各领 10 页。批次遇到未选页会断开。每批完成后保存检查点，Basic 默认每批 48 页。工作台显示已识别页数，重试复用模式、源文件和页码范围一致的完整批次。正文 OCR 区域带有原始页码与坐标。识别出的图片、曲线图、复杂表格和无法可靠转成文字的区域使用原图裁切。

项目列表显示当前处理步骤和已保存页数。项目详情还显示已用时、每张 GPU 正在处理的页码及其已提取页数。每个批次独立保存，完成顺序可以不同。

在原项目点击「OCR 重新识别」会先生成本次识别结果，然后按原 PDF 物理页恢复校订。仍有有效修正的页，整页沿用已确认的文字、图像、顺序、注释、样式和排除状态；其余页采用本次 OCR。选定页范围和原文件哈希须一致。已校订目录指向被重新分块的段落时，按同一页的来源区域查找，无法唯一匹配就落到该页页首。再次重扫仍保留原有修正的撤销入口。当前保存的排版设置继续用于预览和下一次导出。重新上传同一 PDF 会创建独立项目。

创建项目 API 的表单参数 `mode` 和重新识别 API 的 JSON 字段 `mode` 接受 `advanced` 或 `basic`。省略时选择本机可用的默认模式。明确选择 Advanced 时需要已配置的 GPU。工作台也支持上传 MinerU、Marker 或 PaddleOCR 的已有结果。

「新建项目」支持选择或拖入本地 PDF，读取文件大小、总页数和封面。PDF.js 在本机按需读取预览数据，翻页和缩放不会提交文件。预览资源随工作台本地构建，更新依赖后需执行 `npm --prefix frontend ci` 和 `npm --prefix frontend run build`。点「开始解析」后才上传，上传百分比来自浏览器实际发送的请求字节。发送完成后还需服务端校验 PDF 和页码。

「扫描版 OCR」可选 Advanced（GPU）或 Basic（CPU）。每次打开新建或重扫弹窗，工作台都会查询识别进程。GPU 以宿主机卡号显示设备名、可用显存和实际负载。队列计数只统计本工作台，其他进程也可能占用显卡。设备未响应时请按界面提示核对。已有的 MinerU、Marker 和 PaddleOCR 结果仍可导入。

可以使用双端滑块、起止页、全部或前 10 页选取范围。选择「多段页码」后可填写「转换页码范围」，例如 `2-3,9`，按 PDF 物理页码选中第 2、3、9 页。留空转换全书。OCR、进度、BookIR 页面记录、预览和 EPUB 都以所选页为范围，完整源 PDF 随项目保留。重试和重新识别沿用创建时的范围，工作台仍显示原 PDF 页码。在原项目点击「OCR 重新识别」会先生成本次识别结果，然后按原 PDF 物理页恢复校订。仍有有效修正的页，整页沿用已确认的文字、图像、顺序、注释、样式和排除状态；其余页采用本次 OCR。选定页范围和原文件哈希须一致。已校订目录指向被重新分块的段落时，按同一页的来源区域查找，无法唯一匹配就落到该页页首。再次重扫仍保留原有修正的撤销入口。当前保存的排版设置继续用于预览和下一次导出。重新上传同一 PDF 会创建独立项目。

创建项目 API 的表单参数为 `page_range`。

识别期间，项目列表和详情页区分已保存的页数与正在提取的页数。OCR 提取百分比统计已保存页和当前批次已报告提取的页。提取到 100% 后还可能需要整理识别结果、生成预览。仅在本轮已运行至少 5 秒且新处理至少 2 页时估算剩余 OCR 时间。历史缓存可计入完成页数，估速时排除本轮开始之前的缓存。排队、排版与导出不计入剩余 OCR 时间。

详情页显示任务是否已送入队列、其他运行中任务数量、更早入队的任务数和主进程响应状态。重投和多进程调度可能改变实际开始顺序。工作台仅展示确认的信息，显存占用本身不能证明等待原因。

原文对照编辑器按 PDF 物理页显示原文和 EPUB 预览。桌面上两栏并排显示，窄屏上可用「导航」打开浮动目录，手机上原文和预览上下排列。

- 默认开启「连续」和「联动定位」。在原文或 EPUB 预览上使用滚轮、触控板或拖动滚动条都可跨页，另一栏跟随当前 PDF 页码和页内阅读进度。两边的字号与排版不同，精确核对时可点击段落或原文区域。关掉「联动定位」可在同一页内分别滚动，跨页仍共用当前页码。
- 阅览区中央的页面决定当前页，目录、缩略图和地址随之更新。原文只加载附近页面，EPUB 预览只加载当前页和前后各一页。分段项目按已选页顺序浏览，已删除页在对照预览中显示恢复提示。OCR 原文、源码和结构数据只显示当前页。
- 点原文工具栏的「连续」可让两栏切回单页。两种模式均可输入 PDF 页码按 Enter，或使用上一页、下一页。文字修正或源码草稿未保存时，连续翻页暂时停用，保存或取消后恢复。
- 「导航」可收起或展开侧栏。「目录」支持折叠章节、按标题或 PDF 页码搜索、跳转到对应内容块。书中有标题但目录没有对应条目时，会补充显示「本页标题」，仅用于本页定位，不改动导出目录。
- 「缩略图」按需加载当前可见范围和邻近行。可筛选待复核、已修正、含原图、有省略区域、已删除的页面。待复核指存在识别歧义或自动整页回退。已修正按当前修订有效的人工记录计算。筛选仅影响侧栏列表。
- 原文栏支持放大、缩小、适应宽度和适应整页。点击缩放百分比恢复 100%。「版式标注」用颜色区分区域，编号按对应 EPUB 内容块的实际阅读顺序生成。同一内容块的多个来源区域共用编号，省略区域用虚线和减号标记。点击任一区域后可在原文栏底部展开「详情」，核对页码、来源坐标、内容或省略原因。
- 「联动定位」开启时，悬停高亮两边的相应区域，单击原文定位到预览，单击预览定位到原文。手机编辑时保持输入位置，点「定位原文」可切回 PDF 区域。有未保存的文字或源码修改时，须先保存或取消才能切换页面。
- 「OCR 原文」按模型顺序列出当前修订保存的识别记录，保留原始文字和未读出文字的标记。点「异常」可只看应有文字但识别为空或模型报告无文字的区域。缩略图筛选中的「OCR 异常」对应这些原始问题。正常无文字的图形不计入。
- 「结构数据」显示当前版本的内容块、类型、重排或保图方式、来源页码和坐标。这里的「异常」对应仍需复核的识别歧义及自动整页回退。此前经人工处理的原始异常可能已消除。两个视图均为只读，筛选同步影响左侧标注，可点击任一侧定位。
- 「JSON」查看整页数据。「OCR 原文」会核对原始文件与当前页、当前修订里记录的模型输出，匹配才显示原始页 JSON。无法核对时仍可查看修订内的识别记录。「结构数据」展示经当前排版设置处理的页面结构，坐标单位为 PDF 点。
- 项目页右上角的「导出电子书」可填写作者并发起导出。发布后入口显示「下载与导出」，可取回现有文件、打开 EPUBCheck 报告或重新导出。

印刷页码与页眉、正文和图片共用整页的同行、同列判断。同行内容按原页左右留白整组靠左、居中或靠右。正文换行时，后续内容随页面向下排。

在「EPUB 预览」单击文字即可在原位置输入，并高亮对应的 PDF 原文。也可以按 Tab 移到内容块，按 Enter 开始原位编辑。拖选可复制文字。定位原文、保留原图、取消和保存放在同一组按钮中。「保留此块原图」可用同一区域的 PDF 裁切替换误识别的手写文字。保存和撤销均在当前预览中原位更新。「取消修正」会恢复原文并收起该组按钮。点击图片可定位原文。未改动文字时，点空白处或按 Esc 可收起操作条。

把光标放在要删的文字行，再点「删除此行」。按预览的实际换行删除，操作立即保存。修正记录显示被删除的文字，点「撤销此条」可恢复原位。整行是独立内容块时，可从该页的修正记录或全书索引撤销。

有单独修正记录的内容块旁显示绿色竖线。点击该块可在下方查看修正记录和撤销入口。撤销该块的最后一条记录时，竖线随记录一并消失。

对照区右上方的「修正记录」列出整本书尚未撤销的人工改动，最近的在前。自动 OCR、程序排版和全书批量处理计入转换版本和质量报告。点一条人工记录可跳到对应 PDF 页。文字修正会选中预览里的对应块，源码修改会打开该页源码，页级记录会定位到该页的记录。撤销后，该条记录从索引移除。

在「源码」中进入「编辑源码」，可修改文字块及内联样式，例如 `style="text-align:center; font-size:1.2em"`。保留页码锚点、块 ID 和图片引用可维持与原 PDF 的定位关系。「EPUB 预览」下方并列显示「用原图保留此页」和「删除此页」。删除页会将其从 EPUB 正文与导航排除，原 PDF 页仍显示在对照中，可单独恢复。保存修改、删页或恢复页会生成修订。每条修正记录显示在对应内容块、源码或页面旁，点击「撤销此条」会移除该条记录，并保留其他独立修改。流式 EPUB 的行尾随阅读设置重排。

部署脚本将已验证的本机 MinerU 缓存复制到模型卷。首次安装如需自动 MinerU 处理，可先执行阶段一的 `scripts/run_model_cpu.sh mineru` 准备缓存，再运行部署脚本。工作进程在内网中使用本地模型，默认走 CPU。部署现场核查可运行 `python3 scripts/check_workbench.py --base http://127.0.0.1:18088` 和 `BOOKFORGE_URL=http://127.0.0.1:18088 npm --prefix frontend run check:ui`。

Advanced 整书识别使用 llama.cpp。部署脚本从常规模型缓存中的 `MinerU2.5-Pro-2605-1.2B-GGUF` 子目录复制已验证的权重。也可以用 `BOOKFORGE_ADVANCED_MODEL_SEED` 指定包含权重和 `.mineru_complete` 的目录。查看 `/api/health` 的 `mineru_advanced_local` 确认模型可用。

部署脚本自动检测已验收的 Tesla V100，跳过正在被其他服务用于计算的显卡。每个识别进程按 GPU UUID 和对应 DRM 节点绑定单卡。整本 Advanced 扫描由空闲进程领取尚待处理的批次，最后校验页码并按原顺序合并。只有一张可用卡时由它完成所有批次。需要在隔离测试中限定 GPU 0，可用 `BOOKFORGE_ADVANCED_GPU_INDEX=0 scripts/deploy_local.sh`。检测结果保存在 `bookforge-data/advanced-workers.compose.json`。

GPU 工作进程的生成配置会显式挂载对应显卡节点、DRM 节点和共享的 NVIDIA 控制节点。排查 Advanced 启动失败时，先看作业目录中 `advanced-ocr-batches/` 下对应页码的日志，再在各工作容器中执行 `nvidia-smi -L` 确认该进程可访问绑定卡。

复现工作容器恢复时，在隔离测试环境运行 `python3 scripts/check_release.py`。通过 API 看到该作业进入 `running` 后，使用下文带生成配置的 Compose 命令执行 `kill -s SIGKILL worker`，再执行 `up -d worker`。等待脚本完成后，记录报告里的作业 ID、修订和 AZW3 哈希。重启 Compose 后再次下载同一作业的 AZW3，并比较修订和哈希。批次互斥及页序可用 `.venv-workbench/bin/python -m unittest discover -s tests -p test_parallel_scan.py -v` 复验。

升级时重新运行部署脚本。手动查看各 GPU 进程或整体停机时，Compose 命令使用 `--env-file bookforge-data/compose.env -f compose.yaml -f bookforge-data/advanced-workers.compose.json`。启用热重载时追加 `-f compose.hot.yaml`，再接 `ps`、`logs` 或 `stop`。通过各 worker 内的 `nvidia-smi -L` 核对单卡可见性。原始 PDF、BookIR、导出和验证证据位于 `bookforge-data/jobs/`，数据库记录位于 `bookforge_jobs-db` 卷。备份前等待作业结束并停止网关、API 和所有 worker，再通过 `pg_dump` 导出 PostgreSQL，并归档 `bookforge-data/jobs/` 及 `bookforge-data/compose.env`。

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

## 独立转换 EPUB 到 AZW3

从工作台首页点击「EPUB 转 AZW3」，或打开[独立转换页](http://127.0.0.1:18088/?tool=epub-to-azw3)。选择或拖入一本有权转换、未加密的 EPUB，点「开始转换」。无需原 PDF、OCR 或新建项目。上传完成后可刷新，保留带 `task` 参数的地址便可回来查看进度。该地址可用于下载书籍，请妥善保管。

先用 EPUBCheck 校验上传的文件，零错误、零警告后用 Calibre 转为 AZW3。页面提供「下载 AZW3」「传到 Kindle」和校验报告。需要手动导入时，将下载的 AZW3 复制到 Kindle 的 `documents` 目录，或按下方说明使用 USB 导入包。格式转换可能改变换行和复杂图文排版。

如果 EPUBCheck 仅报告同一页的失效链接（`RSC-012`），工具会用原书 NCX 导航目录核对章节文件和链接文字。只有逐条确认目标唯一且指向同一章节开头时，才会在副本中移除失效的页内定位符，保留其他链接和正文。副本必须重新通过同样严格的校验。完成后可分别下载修复后的 EPUB、AZW3、原始报告与复检报告。无法确认目标、同时有其他错误或警告、复检失败时均不生成 AZW3。原文件始终保留。

独立任务由本地 API 进程串行处理，不占用 OCR 队列。文件保存在 `BOOKFORGE_DATA/.epub-conversions/<任务 ID>/`，不加入项目或书架。服务重启后会重试中断的校验和转换。任务结束 24 小时后链接失效，服务自动清理临时文件。原始文件仍在用户选取的位置。上传受网关请求上限约束，解压后最多 2 GiB、50000 个文件条目。含加密或版权保护标记的文件暂不支持。

本机验收可运行 `node frontend/scripts/check-converter.mjs`，默认使用仓库内已通过验收的 EPUB。在测试环境可通过 `BOOKFORGE_URL` 指定工作台地址，通过 `BOOKFORGE_CHECK_EPUB` 指定可用的 EPUB。复验目录修复时用 `BOOKFORGE_CHECK_REPAIRS` 指定预期修复的链接数。该测试会创建临时转换记录并下载 USB 包，不写入设备。

## 从工作台首页下载 Kindle 版

首页的项目列表中，仅已发布 AZW3 的项目显示「下载 Kindle 版」。下载过程中显示接收进度，收到完整文件后交由浏览器保存。文件名使用项目书名。

## 书架与分页阅读

工作台顶栏的「书架」打开已发布书籍列表。阅读使用发布版 EPUB 的正文、插图和目录。浏览器按阅读区宽高和字号计算每个原页包含的屏数，点击「上一页」或「下一页」时逐屏移动，跨到上一张原页时从最后一屏继续。也可以使用键盘左右方向键。阅读位置保存在当前浏览器。书架卡片和阅读页可直接下载 Kindle 版。仅发布 EPUB 的书可下载 EPUB。

Kindle 浏览器可以直接访问同一工作台的 `http://192.168.0.102:18088/api/k`。兼容书架的「阅读」直接打开第一页，「目录」单独打开章目列表。正文按原书页提供普通 HTML 翻页链接。书架可直接下载已发布的 AZW3。在工作台首页识别到 Kindle 浏览器时会跳转到兼容书架。

## Kindle 局域网阅读

用同一批正式导出的 BookForge AZW3 和 EPUB 启动只读阅读页。以下以本机局域网 IPv4 地址和当前教材为例。阅读设备与电脑接入同一局域网。

```bash
python3 scripts/serve_reader.py /path/to/book.azw3 --epub /path/to/book.epub --bind 192.168.0.102 --lan 192.168.0.0/24
```

在 Kindle 首页菜单打开浏览器，访问 `http://192.168.0.102:18089/`。目录保留原书的层级和跳转目标。默认用正式 EPUB 的正文和 CSS，与相同导出设置下的工作台预览共用排版。可点「Kindle 兼容排版」切到同一原 PDF 页的 AZW3 版。每个原 PDF 阅读页的顶部与底部都有「上一页」「目录」「下一页」。页面由服务端生成，使用普通 HTML 链接。省略 `--bind` 和 `--lan` 时在本机预览。需要切换书籍或导出修订时，以同一批导出的新 AZW3 和 EPUB 重启阅读页。 两种目录的首屏都有「下载 Kindle 版（AZW3）」。它提供同一份已发布 AZW3，下载完成后从 Kindle 图书馆打开。

## Kindle 人工验收

在项目页打开「下载与导出」，点击「传到 Kindle」。通过 USB 连接设备后，在支持目录写入的浏览器点击「选择 Kindle 磁盘并写入」，选择含有 `documents` 和 `system` 的根目录。完成提示出现后安全弹出。浏览器无法选取设备时，点击「下载 USB 导入包」，将包内 AZW3 和 JPG 分别复制到设备的 `documents` 和 `system/thumbnails`。工作台根据项目标识稳定命名书籍文件，再次传输同一项目会更新这份书籍。缩略图使用导出 AZW3 的书籍标识和文档类型命名。若设备稍后清掉了缩略图，再次执行传输可重新写入。

部署版验收先运行 `python3 scripts/check_release.py`。命令从工作台实际提交基准、运行 MinerU、校验 EPUB3、转换 AZW3，并把两个文件、检查日志和 SHA-256 清单写入 `output/workbench-release/`。需已准备基准 PDF、工作台本地模型和宿主机的 Calibre。

1. 将 `output/workbench-release/BookForge-Workbench-Acceptance.azw3` 通过 USB 复制到 Kindle 的 `documents` 目录。按 `release-check.json` 核对文件 SHA-256，安全弹出后在 Kindle 图书馆打开 **BookForge Workbench Acceptance**，记录型号和固件。复测第一阶段时改用 `output/bookforge-phase1.azw3`。 [第一阶段校验值](../evidence/sample-sha256.txt)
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
