import type { Block, Page, Source } from './review'

export const groups = {
  text: '正文', heading: '标题', image: '插图', math: '表格与公式', note: '注释', footer: '页脚',
  check: '待复核', omitted: '已省略', corrected: '已修正',
}
type Group = keyof typeof groups
const reasons: Record<string, string> = {
  decorative_color_block: '装饰色块', decorative_icon: '装饰图标', background_replaced_by_text: '底图已转为文字',
  blank_scan: '空白扫描页', review_note_removed: '校订时删除的注释', review_line_removed: '校订时删除的文字行',
  redundant_margin_number: '数字边注', outside_page_range: '转换范围外',
  ocr_region_needs_review: '识别结果有歧义，保留区域原图', ocr_no_recoverable_regions: '未能识别，保留整页',
  review_source_image: '人工保留整页原图', page_has_rotation_annotations_or_widgets: '页面有旋转、批注或表单',
  native_text_is_unreliable: 'PDF 文本不可靠', page_has_no_native_text: '没有可提取的 PDF 文字',
  unresolved_region_overlap: '区域重叠', region_splits_native_text: '区域切断文字', image_crosses_page_boundary: '插图超出页面',
  image_overlaps_other_content: '插图与其他内容重叠', vector_art_overlaps_other_content: '矢量图与其他内容重叠',
  native_blocks_overlap: '文字区域重叠', reading_order_is_uncertain: '无法确定阅读顺序',
  illustrated_cover_preserved: '封面原图', verified_source_region: '已核对原图', review_source_region: '人工保留原图',
  ocr_image_source_region: '插图原图', ocr_chart_source_region: '图表原图', ocr_connected_diagram_source_region: '组合图原图',
  ocr_table_source_region: '表格原图', ocr_formula_source_region: '公式原图',
  ocr_directory_entries_from_table: '目录文字', ocr_transcription_review: 'OCR 文字',
}

function groupOf(block: Block, notes: Set<string>): Group {
  if (block.annotation || notes.has(block.id)) return 'note'
  if (block.folio) return 'footer'
  if (block.kind === 'heading') return 'heading'
  if (block.kind === 'formula' || block.kind === 'table') return 'math'
  return block.kind === 'text' ? 'text' : 'image'
}

// Number the rendered reading order, including moved notes and footers. One number
// identifies one EPUB block even when it came from multiple PDF rectangles.
function sourceRegions(page: Page, xhtml: string, corrected: ReadonlySet<string>) {
  const notes = new Set(page.note_groups.flat())
  const blocks = new Map(page.blocks.map(block => [block.id, block]))
  const doc = xhtml ? new DOMParser().parseFromString(xhtml, 'application/xhtml+xml') : null
  const anchors = doc ? Array.from(doc.querySelectorAll('[id]'), el => el.id).filter(id => blocks.has(id)) : []
  if (page.excluded) anchors.push(...blocks.keys())
  const regions = anchors.flatMap((id, i) => {
    const block = blocks.get(id)!
    const kind = page.review_blocks.includes(id) ? 'check' : groupOf(block, notes)
    const group: Group = corrected.has(id) && kind !== 'check' ? 'corrected' : kind
    const type = block.caption_for ? '图注' : block.kind === 'formula' ? '公式' : block.kind === 'table' ? '表格' : groups[kind]
    const reason = block.reason && reasons[block.reason]
    const detail = [type, corrected.has(id) && '已修正', reason || (block.asset ? '原图保留' : '')].filter(Boolean).join(' · ')
    return block.sources.filter(source => source.page === page.number).map(source => ({
      id, source, group, order: i + 1, detail, text: block.text ?? block.label ?? block.cells?.map(c => c.join(' · ')).join('\n') ?? '',
    }))
  })
  return [...regions, ...(page.omissions ?? []).map(({source, reason}, i) => ({
    id: 'omitted-' + i, source, group: 'omitted' as const, order: null,
    detail: '已省略 · ' + (reasons[reason] ?? reason), text: '',
  }))]
}

export type Region = {
  id: string; source: Source; group: Group; order: number | null; detail: string; text: string
}
export type EditorMode = 'preview' | 'ocr' | 'source' | 'structure'

const rawKinds: Record<string, Group> = {
  header:'heading', paragraph_title:'heading', title:'heading', heading:'heading', footer:'footer', page_number:'footer',
  image:'image', chart:'image', figure:'image', table:'math', formula:'math', page_footnote:'note', aside_text:'note',
  footnotes:'note', captions:'note',
}

export function pageRegions(page: Page, xhtml: string, corrected: ReadonlySet<string>, mode: EditorMode, issuesOnly: boolean) {
  if (mode === 'source' || (mode === 'preview' && (page.excluded || !xhtml))) return []
  let regions: Region[]
  if (mode === 'ocr') {
    const errors = new Map(page.ocr_issues.map(o => [o.index,o.reason]))
    regions = page.proposals.map((p,index) => {
      const issue = errors.get(index)
      const group = issue ? 'check' : rawKinds[p.kind] ?? 'text'
      return {id:'ocr-' + index, order:index + 1, source:p.source, text:p.text, group,
        detail: [issue || groups[group],p.kind].join(' · ')}
    })
  } else {
    regions = sourceRegions(page, xhtml, corrected)
  }
  return issuesOnly && mode !== 'preview' ? regions.filter(r => r.group === 'check') : regions
}
