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
- 每阶段以输入哈希、解析器版本和参数生成产物键，先写暂存再原子提交。队列重投递时校验已完成阶段的产物和状态，失效时从前一阶段重建。工作进程以租约占用作业，恢复时按提交记录判定回退点。
- 每个 GPU worker 独立配置设备与并发，容量以单卡可用显存核算。同类解析可跨卡分配互相独立的任务。
- Compose 计划使用内部网络和独立数据卷。后续通过已获授权的宿主机 Nginx 路由接入环回监听服务。
- 第一阶段已有离线脚本、基准、原型 BookIR 和 EPUB 封装。Web、队列、作业状态及服务部署属于后续阶段。
