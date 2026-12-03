# 架构设计

React、TypeScript、Vite 和 TailwindCSS 用于作业管理与对照复核。FastAPI 配合 SQLAlchemy 和 PostgreSQL 保存输入、作业、阶段、审阅版本及报告索引。Celery 使用 Redis 传递任务，PostgreSQL 通过事务保存作业事实与发布状态。本地文件目录存放内容寻址的原 PDF、模型输出、BookIR、图片和书籍。

转换链路为：

```mermaid
flowchart LR
  PDF[原始 PDF] --> Parse[PyMuPDF 原生提取]
  Parse --> Merge[来源对齐与覆盖检查]
  PDF --> Model[MinerU / PaddleOCR / Marker]
  Model --> Merge
  Merge --> IR[BookIR]
  IR --> Review[复核与回退]
  Review --> Build[XHTML 和 EPUB3 封装]
  Build --> Check[EPUBCheck]
  Check --> Publish[校验通过后发布]
```

- PyMuPDF 提供 PDF 几何、元数据、原生字形、对象提取及截图。适配器提交 OCR、布局和表格建议，统一在 BookIR 中对齐坐标。三种模型适配路线按验收结果启用。
- 提取与导出以输入哈希、版本和参数生成产物键，先写暂存再原子提交。PostgreSQL 保存待投递操作。Celery 后确认消息，工作进程使用每作业文件锁。API 调度循环发现失去工作进程的操作时可重投递，读取检查点和产物哈希以恢复。
- 部署时自动发现可用 V100，每张卡绑定一个并发为 1 的 worker。Advanced 整书扫描动态领取页批次，按批次加锁并校验来源。同一本书可多卡并行，合并和发布由主作业负责。
- Compose 工作台以独立 Nginx 网关在本机环回端口提供前端和 API。PostgreSQL、Redis、API 与 Celery 使用内部网络和独立卷。模型权重来自本机缓存。
- BookIR 保存原文区域和机器候选。工作台允许复核阅读顺序与整页图像回退，保留修订历史。EPUBCheck 通过后才发布 EPUB3 与可选 AZW3，Kindle 从 USB 导入。
- 全书 OCR 可选择 Advanced（GPU）或 Basic（CPU），按模式保存独立的批次检查点。电子书人工修正在 EPUB 预览或源码提交，由工作进程生成可追踪的修订。

## 与原始分享方案的对照

以下差异对应原方案第 7 至 10 节。 [原始分享方案](https://chatgpt.com/s/t_6b0eaa375c7481919357c4e764395968)

| 范围 | 现状 | 正式版缺口 |
| --- | --- | --- |
| 数据库 | PostgreSQL 的 `bookforge_jobs` 保存作业、文件哈希、修订指针和导出状态；页、章、内容块与资源关系存在 BookIR 文件中 | 书籍、源文件、内容块、任务步骤和事件、审核项等关系表及 Alembic 迁移 |
| REST API | `/api/jobs` 将文件上传和解析合成一次提交；作业可读取页面、原图、资源和 EPUB XHTML，可保存复核、重试与导出 | `/api/v1/books` 资源契约、独立源文件与解析入口、任务取消、可恢复 SSE、块级编辑与审核、独立质量检查和版本快照接口 |
| 业务模块 | PDF 原生提取与解析器候选、BookIR、多 GPU 批次识别、图表公式保真回退、目录导航、复核与导出已形成闭环 | 文件去重、完整书籍元数据、章级重排和合并、独立审核项、公式编辑与结构化恢复、版本比较和回滚 |

工作台由电子书项目首页和原文对照编辑器组成。编辑器使用同一份 EPUB 页面生成逻辑展示流式预览和只读 XHTML，审核视图支持查看目录、候选和来源区域，保存顺序或保留原图。
