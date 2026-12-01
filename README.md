# BookForge AI

为本地 PDF 教材转换设计的可追溯 EPUB3 制作系统。当前交付第一阶段技术原型、26 页基准和验证证据。

- [基准 PDF](output/pdf/benchmark.pdf) 含 24 页 OpenStax 教材和 2 页原创受控样本。
- [EPUB3 样本](output/bookforge-phase1.epub) 含目录、源页导航、可重排测试页，以及用于保真的整页和局部图像。校验记录见 [EPUBCheck 输出](evidence/epubcheck.txt)。
- [第一阶段实测报告](docs/PHASE1_REPORT.md) 记录硬件、质量、性能、兼容性和选型。
- [验收](docs/ACCEPTANCE.md) 与 [交接](CURRENT_HANDOFF.md) 提供阶段状态。
- [需求](docs/PRD.md)、[架构](docs/ARCHITECTURE.md)、[BookIR](docs/BOOKIR_SPEC.md)、[计划](docs/DEVELOPMENT_PLAN.md) 和 [运行手册](docs/OPERATIONS.md) 提供开发约束及复现命令。

在仓库根目录运行 `scripts/reproduce.sh`。需要 `uv`、Java、Calibre、`curl`、`unzip` 和 GNU `time`。脚本先准备固定版本的样本和依赖，再生成、校验 EPUB3，并用 Calibre 做 AZW3 往返检查。

教材来源为 Samuel J. Ling、Jeff Sanny 与 William Moebs 的 *University Physics Volume 1*，© 2018 Rice University，CC BY 4.0。原始 PDF 版本为 UP1-2016-002(05/18)-MJ，选取原始 PDF 物理页 17–32、53–60，保留图注和贡献者说明，在每个摘录页保留下载归属。书页正文在本次基准中进行了文本和渲染比对。两页原创样本用于可重复的精确比对。 [OpenStax 源版及授权](https://d3bxy9euw4e147.cloudfront.net/oscms-prodcms/media/documents/UniversityPhysicsVolume1-LR.pdf#page=4) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
