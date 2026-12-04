# BookForge AI

本地 PDF 教材转换和复核工作台。上传 PDF 后，逐页对照来源、调整阅读顺序或选用原图保真，再导出通过 EPUBCheck 校验的 EPUB3。Kindle 用 Calibre 本地转换的 AZW3，经 USB 导入。

接手已有项目先读[当前交接](CURRENT_HANDOFF.md)和[阶段验收](docs/ACCEPTANCE.md)。当前交接列出教材项目、待复核页、代码入口及工作台状态核对命令。

首次部署时在仓库根目录运行 `scripts/deploy_local.sh`，打开 [本机工作台](http://127.0.0.1:18088/)。Compose 使用独立 Nginx 网关、API、Celery、PostgreSQL 和 Redis。启动、模型准备及验收命令见 [运行手册](docs/OPERATIONS.md)。

- [基准 PDF](output/pdf/benchmark.pdf) 含 24 页 OpenStax 教材和 2 页原创受控样本。
- [EPUB3 样本](output/bookforge-phase1.epub) 含目录、源页导航、可重排测试页，以及用于保真的整页和局部图像。校验记录见 [EPUBCheck 输出](evidence/epubcheck.txt)。
- [第一阶段实测报告](docs/PHASE1_REPORT.md) 记录硬件、质量、性能、兼容性和选型。
- [全书转换标准](docs/CONVERSION_STANDARD.md) 规定文字重排、装饰省略和原图保真。
- [需求](docs/PRD.md)、[架构](docs/ARCHITECTURE.md)、[BookIR](docs/BOOKIR_SPEC.md)、[计划](docs/DEVELOPMENT_PLAN.md) 和 [运行手册](docs/OPERATIONS.md) 提供开发约束及复现命令。

要复现第一阶段基准，在仓库根目录运行 `scripts/reproduce.sh`。需要 `uv`、Java、Calibre、`curl`、`unzip` 和 GNU `time`。脚本准备固定版本的样本和依赖，再生成和校验 EPUB3，并用 Calibre 做 AZW3 往返检查。

教材来源为 Samuel J. Ling、Jeff Sanny 与 William Moebs 的 *University Physics Volume 1*，© 2018 Rice University，CC BY 4.0。原始 PDF 版本为 UP1-2016-002(05/18)-MJ，选取原始 PDF 物理页 17–32、53–60，保留图注和贡献者说明，在每个摘录页保留下载归属。书页正文在本次基准中进行了文本和渲染比对。两页原创样本用于可重复的精确比对。 [OpenStax 源版及授权](https://d3bxy9euw4e147.cloudfront.net/oscms-prodcms/media/documents/UniversityPhysicsVolume1-LR.pdf#page=4) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
