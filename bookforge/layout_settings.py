"""Layout defaults, validation, and form descriptions shared by the workbench."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def _rule(default, title, description, group, unit, *, minimum=0, maximum=None):
    return Field(default, title=title, description=description, ge=minimum, le=maximum,
                 json_schema_extra={"group": group, "unit": unit})


def _choice(default, title, description, group, labels):
    return Field(default, title=title, description=description,
                 json_schema_extra={"group": group, "labels": labels})


# Original-image measurements used to infer an indent before writing BookIR.
SCAN_INDENT_MIN_WIDTH = .28
SCAN_INDENT_MIN_HEIGHT = 25
SCAN_INDENT_DPI = 102
SCAN_INDENT_INK_THRESHOLD = 113
SCAN_INDENT_MIN_INK_PIXELS = 3
SCAN_INDENT_MIN_RUN_HEIGHT = 3
SCAN_INDENT_MIN_LINE_HEIGHT = 5
SCAN_INDENT_MIN_SHIFT = .45
SCAN_INDENT_MAX_SHIFT = 3.1
SCAN_INDENT_EM_FACTOR = .86


class LayoutSettings(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False, validate_default=True)

    row_overlap: float = _rule(
        0.0, "同行纵向交叠", "纵向交叠须超过此比例，占原页高度。负值允许两块之间有小间隙。",
        "行列与对齐", "%", minimum=-1, maximum=1)
    column_overlap: float = _rule(
        0.0, "同列横向交叠", "横向交叠须超过此比例，占原页宽度。负值允许两块之间有小间隙。",
        "行列与对齐", "%", minimum=-1, maximum=1)
    column_continuation_gap: float = _rule(
        .045, "分栏衔接间距", "上下两排延续相同栏位时，允许的最大纵向间距，占原页高度。",
        "行列与对齐", "%", maximum=1)
    alignment_priority: Literal["space_between_first", "wide_row_first", "margins_only"] = _choice(
        "space_between_first", "对齐优先级", "前两种顺序都以左右留白判断兜底。",
        "行列与对齐", {"space_between_first": "两端对齐 → 宽行靠左 → 左右留白",
                     "wide_row_first": "宽行靠左 → 两端对齐 → 左右留白", "margins_only": "只按左右留白"})
    row_end_gap: float = _rule(
        .50, "两端对齐间距", "任意相邻两列的间距超过此比例时，整行两端对齐，占原页宽度。",
        "行列与对齐", "%", maximum=1)
    wide_row_threshold: float = _rule(
        .95, "宽行左对齐阈值", "整行跨度超过此比例时靠左，占原页宽度。",
        "行列与对齐", "%", maximum=1)
    center_margin_difference: float = _rule(
        .05, "居中留白差", "左右留白之差在此比例内时居中，否则靠向留白较小的一侧，占原页宽度。",
        "行列与对齐", "%", maximum=1)
    prose_columns: Literal["responsive", "source"] = _choice(
        "responsive", "双栏正文与习题", "双栏长文在宽屏等宽并排，在窄屏先读完左栏，再读右栏。",
        "行列与对齐", {"responsive": "窄屏顺序阅读", "source": "并排显示"})
    concept_columns: Literal["source", "single"] = _choice(
        "source", "三栏关键概念", "按原页栏位排列术语，栏内可自动换行。",
        "行列与对齐", {"source": "按原页分三栏", "single": "按栏序单列阅读"})
    footer_alignment: Literal["right", "geometry"] = _choice(
        "right", "页脚对齐", "识别为页脚的整行向右对齐，与页脚同排的页码一起移动。",
        "行列与对齐", {"right": "右对齐", "geometry": "按通用对齐规则"})
    footer_placement: Literal["bottom", "flow"] = _choice(
        "bottom", "印刷页脚位置", "短页利用剩余高度将页脚排在页底；长页随内容延长。",
        "行列与对齐", {"bottom": "贴齐页底", "flow": "紧接内容"})
    footer_number_position: Literal["last", "source"] = _choice(
        "last", "页脚页码位置", "选择将同排的印刷页码放到页脚文字之后，或沿用原 PDF 的顺序。",
        "行列与对齐", {"last": "页脚文字之后", "source": "原 PDF 顺序"})
    footer_region_start: float = _rule(
        .85, "页脚区域起点", "从原页顶部量起，用于核对 OCR 标出的页脚和印刷页码。",
        "行列与对齐", "%", maximum=1)

    note_position: Literal["before_footer", "after_footer"] = _choice(
        "before_footer", "注释位置", "边注和原页脚注统一放在本页正文之后。",
        "页末注释", {"before_footer": "印刷页脚之前", "after_footer": "印刷页脚之后"})
    numeric_margin_notes: Literal["omit", "keep"] = _choice(
        "omit", "数字边注（含星号）", "处理整条为数字或数字后带一个星号的独立边注，包括 OCR 转义的星号。与术语粘连后拆出的数字，与正文或编号小节标题同行的边码，以及位于正式页码上方、更靠纸边的独立边码，也使用此设置。包括 OCR 当作普通文字读出的栏目图标旁的边码。",
        "页末注释", {"omit": "删除", "keep": "保留"})
    note_font_size: float = _rule(
        .82, "注释字号", "相对于正文字号，边注、脚注和插图说明共用此比例。",
        "页末注释", "%", minimum=.5, maximum=.99)
    note_flow: Literal["one_per_line", "continuous"] = _choice(
        "one_per_line", "注释排列", "同一条的术语与释义接排。OCR 将未完释义拆成多框时，同栏紧接的续行并入该条。",
        "页末注释", {"one_per_line": "每条另起一行", "continuous": "多条连续排"})
    note_wrap: Literal["auto", "preserve_breaks"] = _choice(
        "auto", "条内换行", "根据可用宽度自动换行，也可同时保留原文中的换行。",
        "页末注释", {"auto": "自动换行", "preserve_breaks": "保留原文换行并自动折行"})

    section_icon_display_height: float = _rule(
        2.0, "栏目标志显示高度上限", "按正文字号等比缩小已识别的栏目标志。保存后应用于预览和导出。",
        "插图与图注", "em", minimum=.5, maximum=6)
    figure_caption_detection: Literal["automatic", "linked"] = _choice(
        "automatic", "图注识别", "识别同栏图片下方的 OCR 图注，或连续排在图下的说明和图片来源。已关联的图注始终保留。",
        "插图与图注", {"automatic": "自动识别", "linked": "仅使用已明确关联的图注"})
    captioned_image_size: Literal["source", "intrinsic", "fit"] = _choice(
        "source", "插图与二维码尺寸", "带图注的插图、独立插图和二维码共用此设置。默认按原 PDF 图框宽度显示，栏宽不足时等比缩小。",
        "插图与图注", {"source": "按原 PDF 尺寸", "intrinsic": "按原图像素", "fit": "适应栏宽"})
    tall_survey_panels: Literal["responsive", "reading_width", "columns"] = _choice(
        "responsive", "高幅专家调查图", "与正文并排、占原页高度至少一半的调查图，宽屏按原页栏宽并排，窄屏单栏显示。",
        "插图与图注", {"responsive": "宽屏双栏、窄屏单栏", "reading_width": "独占阅读行", "columns": "沿用原栏位"})

    shared_left_tolerance: float = _rule(
        .005, "共享左边界误差", "连续文字行的最左与最右起始位置之差，占原页宽度。",
        "连续文字行", "%", maximum=1)
    shared_left_row_gap: float = _rule(
        .01, "连续文字行间距", "判断文字行是否连续时，允许的最大纵向间距，占原页高度。",
        "连续文字行", "%", maximum=1)
    shared_left_min_rows: int = _rule(
        3, "最少连续行数", "满足相邻间距和左边界条件的最少文字行数。",
        "连续文字行", "行", minimum=1)
    shared_left_min_anchors: int = _rule(
        2, "最少已靠左行数", "同组中至少有这么多行已经靠左，居中行才沿用左边界。",
        "连续文字行", "行", minimum=1)

    indent_mode: Literal["source", "none", "fixed"] = _choice(
        "source", "首行缩进方式", "沿用从原图识别的缩进、关闭自动缩进，或为普通文字段设定固定值。",
        "首行缩进", {"source": "沿用原图识别的缩进", "none": "关闭自动缩进", "fixed": "使用固定缩进"})
    fixed_indent: float = _rule(
        2.0, "固定缩进", "选择固定缩进时使用。已有手动样式和文字自带的行首空白优先。",
        "首行缩进", "em", maximum=4)

    body_font_family: Literal["serif", "sans-serif", "monospace"] = _choice(
        "serif", "正文字体", "用阅读设备上对应类别的字体。", "正文与表格",
        {"serif": "衬线", "sans-serif": "无衬线", "monospace": "等宽"})
    body_font_size: float = _rule(
        1.0, "正文字号", "相对于工作台预览或阅读器的基础字号。", "正文与表格", "em", minimum=.5, maximum=3)
    body_line_height: float = _rule(
        1.45, "正文行高", "同一段文字内的行高，相对于正文字号。", "正文与表格", "倍", minimum=1, maximum=4)
    heading_font_size: float = _rule(
        1.2, "标题字号", "相对于正文字号。", "正文与表格", "em", minimum=.5, maximum=4)
    heading_line_height: float = _rule(
        1.25, "标题行高", "相对于标题字号。", "正文与表格", "倍", minimum=1, maximum=4)
    table_width: float = _rule(
        1.0, "表格宽度", "结构化表格占所在容器宽度的比例。", "正文与表格", "%", minimum=.1, maximum=1)
    table_layout: Literal["fixed", "auto"] = _choice(
        "fixed", "表格列宽", "应用于可以重排的表格。", "正文与表格", {"fixed": "固定列宽", "auto": "按内容分配"})
    table_cell_padding: float = _rule(
        .3, "单元格内边距", "结构化表格中单元格四边的内边距。", "正文与表格", "em", maximum=4)

    page_padding: float = _rule(
        .05, "页面上下内边距", "页面顶部、底部各自留出的空间，占内容容器宽度。",
        "页面间距", "%", maximum=.49)
    page_padding_horizontal: float = _rule(
        .02, "页面左右内边距", "页面左侧、右侧各自留出的空间，占内容容器宽度。",
        "页面间距", "%", maximum=.49)
    column_gap: float = _rule(
        1.0, "列间距", "同一行不同列之间的样式间距。",
        "页面间距", "em")
    row_gap: float = _rule(
        .6, "行间距", "相邻两排之间的样式间距。",
        "页面间距", "em")
    item_gap: float = _rule(
        .35, "列内间距", "同一列内相邻两个内容块之间的样式间距。",
        "页面间距", "em")

    unreadable_region: Literal["omit_solid", "keep_all"] = _choice(
        "omit_solid", "未识别文字的区域", "OCR 返回 No text、图中无可辨认文字的识别说明、空结果或不可靠转录时，按原 PDF 的识别框保留原图。"
        "默认只省略像素颜色完全一致的区域。",
        "下次转换 · OCR 原图回退", {"omit_solid": "保留原图，省略纯色块", "keep_all": "保留原图，包括纯色块"})

    section_icon_recovery: Literal["enabled", "disabled"] = _choice(
        "enabled", "栏目标志保留原图", "转换时按来源框的大小、间距、同行位置与原图像素，保留栏目标题左侧的近方形图标。",
        "下次转换 · 栏目标志", {"enabled": "保留标志原图", "disabled": "沿用 OCR 结果"})
    section_icon_gap: float = _rule(
        .04, "标志与栏目名最大间距", "标志与右侧栏目名须在同一行。间距按原页宽度计算。",
        "下次转换 · 栏目标志", "%", maximum=1)
    section_icon_width: float = _rule(
        .12, "标志最大宽度", "候选图标宽度占原页宽度的上限。", "下次转换 · 栏目标志", "%", maximum=1)
    section_icon_height: float = _rule(
        .08, "标志最大高度", "候选图标高度占原页高度的上限。", "下次转换 · 栏目标志", "%", maximum=1)

    native_row_overlap: float = _rule(
        .0043, "原生文字纵向交叠", "提取原生文字时，左右块纵向交叠须超过此比例，占原页高度。",
        "下次转换 · 原生 PDF 阅读顺序", "%", maximum=1)
    native_column_gutter: float = _rule(
        .016, "原生分栏最小间距", "提取原生文字时，左右栏间距须超过此比例，占原页宽度。",
        "下次转换 · 原生 PDF 阅读顺序", "%", maximum=1)
    native_paragraph_line_offset: float = _rule(
        .003, "原生段内换行距离", "同一原生文字块上下行顶部的距离须超过此比例，占原页高度。",
        "下次转换 · 原生 PDF 阅读顺序", "%", maximum=1)

    directory_table_recovery: Literal["enabled", "disabled"] = _choice(
        "enabled", "目录表格纠正", "启用后，把符合目录结构的 OCR 表格还原为目录文字。保存后在下次转换时应用。",
        "下次转换 · 目录识别", {"enabled": "启用", "disabled": "关闭"})
    directory_table_edge_tolerance: float = _rule(
        .025, "目录栏边界容差", "候选区域与同栏目录条目的左右边界各允许相差多少，占原页宽度。",
        "下次转换 · 目录识别", "%", maximum=1)
    directory_table_rule_span: float = _rule(
        .65, "表格线长度阈值", "横线占区域宽度、竖线占区域高度达到此比例时保留表格原图。数值越小，越容易判定为表格。",
        "下次转换 · 目录识别", "%", minimum=.01, maximum=1)

    def grouping_values(self):
        return self.model_dump(include={"row_overlap", "column_overlap", "column_continuation_gap", "footer_region_start"})

    def extraction_values(self):
        return self.model_dump(include={
            "unreadable_region", "native_row_overlap", "native_column_gutter", "native_paragraph_line_offset",
            "section_icon_recovery", "section_icon_gap", "section_icon_width", "section_icon_height",
            "directory_table_recovery", "directory_table_edge_tolerance", "directory_table_rule_span",
        })


LAYOUT = LayoutSettings()
