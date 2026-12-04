"""Persistent workbench limits and defaults for new jobs."""

from pydantic import BaseModel, ConfigDict, Field


MIB = 1024 * 1024
MAX_JOB_TIMEOUT_SECONDS = 24 * 3600


def _number(default, title, description, group, unit, *, maximum):
    return Field(default, title=title, description=description, ge=1, le=maximum,
                 json_schema_extra={"group": group, "unit": unit})


class SystemSettings(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    advanced_batch_pages: int = _number(
        16, "Advanced 每批页数上限", "多张 GPU 按所选页数均分批次，每批最多处理此页数。",
        "OCR 与任务", "页", maximum=1000)
    basic_batch_pages: int = _number(
        48, "Basic 每批页数", "新建 Basic 作业采用的 OCR 批次大小。",
        "OCR 与任务", "页", maximum=1000)
    ocr_batch_timeout_seconds: int = _number(
        1200, "单批 OCR 超时", "单次识别一个批次允许的最长时间。",
        "OCR 与任务", "秒", maximum=MAX_JOB_TIMEOUT_SECONDS)
    advanced_job_timeout_seconds: int = _number(
        14400, "Advanced 任务超时", "Advanced 整个识别作业的最长运行时间。",
        "OCR 与任务", "秒", maximum=MAX_JOB_TIMEOUT_SECONDS)
    job_timeout_seconds: int = _number(
        1800, "常规任务超时", "Basic 识别、导入解析结果、复核和导出的最长运行时间。",
        "OCR 与任务", "秒", maximum=MAX_JOB_TIMEOUT_SECONDS)
    pdf_upload_mib: int = _number(
        1024, "PDF 上传上限", "单个 PDF 文件可上传的最大大小。",
        "上传与编辑", "MiB", maximum=16384)
    parser_upload_mib: int = _number(
        128, "模型结果上传上限", "单个模型结果文件可上传的最大大小。",
        "上传与编辑", "MiB", maximum=16384)
    text_correction_chars: int = _number(
        30000, "文字修正上限", "在 EPUB 预览中修正单个内容块时允许的最大字符数。",
        "上传与编辑", "字符", maximum=2000000)
    gateway_request_mib: int = _number(
        1153, "网关请求大小上限", "整个 API 请求体的最大大小，包括同时上传的文件和表单内容。",
        "上传与编辑", "MiB", maximum=32768)


SYSTEM = SystemSettings()
