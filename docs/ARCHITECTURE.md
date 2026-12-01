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
- 每个 GPU worker 独立配置设备与并发，容量以单卡可用显存核算。同类解析可跨卡分配互相独立的任务。
- Compose 工作台以独立 Nginx 网关在本机环回端口提供前端和 API。PostgreSQL、Redis、API 与 Celery 使用内部网络和独立卷。作业默认使用单一 CPU worker，模型权重来自本机缓存。
- BookIR 保存原文区域和机器候选。工作台允许复核阅读顺序与整页图像回退，保留修订历史。EPUBCheck 通过后才发布 EPUB3 与可选 AZW3，Kindle 从 USB 导入。
