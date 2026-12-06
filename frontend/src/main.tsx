import { type FormEvent, type ReactNode, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { createRoot } from 'react-dom/client'
import { ArrowLeft, BookOpen, CheckCircle2, ChevronLeft, ChevronRight,
  Clock3, Download, FileText, FileUp, Library, ListTree, Plus, ScanLine, ShieldCheck, SlidersHorizontal, Trash2, Upload, X } from 'lucide-react'
import { KindleTransfer } from './KindleTransfer'
import { Bookshelf } from './Bookshelf'
import { ProjectDownload } from './ProjectDownload'
import './styles.css'

type Job = {
  id: string; title: string; author?: string; parser: string; status: string; action: string; pages: number | null;
  error: string | null; revision: string | null; downloads: string[];
  page_ranges?: [number, number][] | null;
  scan_mode?: ScanMode | null; scan_progress?: { completed: number; total: number };
  task_progress?: { stage: string; elapsed_seconds?: number; batch?: ScanBatch; batches?: ScanBatch[] };
}
type ScanBatch = { first: number; last: number; extracted?: number; gpu?: string; stage?: string }
type ScanMode = 'basic' | 'advanced'
type ScanModes = Record<ScanMode, boolean>
type ProjectPage = { jobs: Job[]; total: number; page: number;
  stats: { total: number; processing: number; review: number } }
type Source = { page: number; bbox: [number, number, number, number] }
type Proposal = { engine: string; kind: string; text: string; source: Source }
type Block = { id: string; kind: string; text: string | null; cells: string[][] | null;
  sources: Source[]; asset: { sha256: string; media_type: string } | null; reason: string | null; label: string | null }
type Page = { number: number; width: number; height: number; blocks: Block[]; note_groups: string[][]; margin_numbers: string[];
  proposals: Proposal[] }
type PageSummary = { number: number; width: number; height: number; fallback: boolean; excluded: boolean }
type Book = { revision: string; parent_revision: string | null; pages: PageSummary[];
  outline: OutlineEntry[] }
type OutlineEntry = { title: string; level: number; source: Source; target: string }
type EpubSource = { revision: string; xhtml: string; css: string }
type SettingsField = { title: string; description: string; group: string } & (
  { type: 'integer' | 'number'; unit: '%' | '行' | 'em' | '倍' | '页' | '秒' | 'MiB' | '字符'; minimum: number; maximum?: number } |
  { type: 'string'; enum: string[]; labels: Record<string, string> })
type SettingsValues = Record<string, number | string>
type SettingsConfig = { values: SettingsValues; defaults: SettingsValues; fields: Record<string, SettingsField> }
type SettingsSection = 'system' | 'layout'
type EditorMode = 'preview' | 'source'
type Change = { id: string; page: number; block: string | null; mode: string; title: string; content: string; previous: string; created_at: number }
type ReviewHistory = { revision: string; changes: Change[] }
type TextDraft = { block: string; text: string; original: string; revision: string }

const statuses: Record<string, string> = {
  queued: '排队中', running: '处理中', review: '待复核', ready: '已导出', failed: '处理失败',
}
const labels: Record<string, string> = {
  'book.epub': '下载 EPUB3', 'book.azw3': '下载 Kindle AZW3', 'epubcheck.txt': '校验报告',
}
const actionNames: Record<string, string> = {
  prepare: '解析', review: '保存复核', undo: '撤回修订', export: '导出',
}
const parserNames: Record<string, string> = { ocr: '扫描版 OCR' }
const scanModeNames: Record<ScanMode, string> = { advanced: 'Advanced（GPU）', basic: 'Basic（CPU）' }
const processingStages: Record<string, string> = {
  queued: '等待处理', starting: '加载模型', layout: '分析版面', extracting: '提取内容',
  recognizing: '识别文字和图表', saving_batch: '整理识别结果', preparing_preview: '生成 EPUB 预览',
  exporting: '导出和校验电子书', processing: '处理中',
}
const MIB = 1024 * 1024
const SETTINGS_LABELS: Record<SettingsSection, string> = { system: '系统配置', layout: '排版设置' }

function settingsSection(value: string | null): SettingsSection | null {
  return value === 'system' || value === 'layout' ? value : null
}

function settingsUrl(section: SettingsSection | null) {
  const url = new URL(location.href)
  if (section) url.searchParams.set('settings', section)
  else url.searchParams.delete('settings')
  return url
}

function uploadSize(mib: number) {
  return mib % 1024 === 0 ? `${mib / 1024} GiB` : `${mib} MiB`
}

function pageRangeLabel(ranges: NonNullable<Job['page_ranges']>) {
  return ranges.map(([first, last]) => first === last ? String(first) : `${first}–${last}`).join('、')
}

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers)
  if (options?.method && options.method !== 'GET') headers.set('X-BookForge-Client', 'local')
  const response = await fetch('/api' + path, { ...options, headers })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw Object.assign(new Error(typeof body?.detail === 'string' ? body.detail : '操作失败，请检查输入或稍后重试。'),
      { status: response.status })
  }
  return response.json() as Promise<T>
}

function post<T>(path: string, data?: object) {
  return api<T>(path, { method: 'POST', body: data ? JSON.stringify(data) : undefined,
    headers: data ? { 'Content-Type': 'application/json' } : undefined })
}

function regionStyle([x0, y0, x1, y1]: Source['bbox'], { width, height }: PageSummary) {
  return { left: `${x0 / width * 100}%`, top: `${y0 / height * 100}%`,
    width: `${(x1 - x0) / width * 100}%`, height: `${(y1 - y0) / height * 100}%` }
}

function selectedLine(element: HTMLElement, original: string) {
  const doc = element.ownerDocument
  const selection = doc.getSelection()
  const anchor = selection?.focusNode
  if (!selection?.modify || !anchor || !element.contains(anchor) || element.textContent !== original) return null
  const offset = selection.focusOffset
  const saved = selection.getRangeAt(0).cloneRange()
  const boundary = (direction: 'backward' | 'forward') => {
    selection.collapse(anchor, offset)
    selection.modify('move', direction, 'lineboundary')
    const endpoint = selection.focusNode
    if (!endpoint || !element.contains(endpoint)) return null
    const prefix = doc.createRange()
    prefix.selectNodeContents(element)
    prefix.setEnd(endpoint, selection.focusOffset)
    return Array.from(prefix.toString()).length
  }
  try {
    const start = boundary('backward')
    const end = boundary('forward')
    if (start === null || end === null || start >= end) return null
    return { start, end }
  } finally {
    selection.removeAllRanges()
    selection.addRange(saved)
  }
}

function IconButton({ label, children, onClick, disabled }: {
  label: string; children: ReactNode; onClick: () => void; disabled?: boolean
}) {
  return <button type="button" className="icon-button" aria-label={label} title={label}
    onClick={onClick} disabled={disabled}>{children}</button>
}

function Status({ value }: { value: string }) {
  return <span className={`status status-${value}`}><i />{statuses[value] ?? value}</span>
}

function TaskProgress({ job, compact = false }: { job: Job; compact?: boolean }) {
  const task = job.task_progress
  const scan = job.scan_progress
  const batches = task?.batches ?? (task?.batch ? [task.batch] : [])
  const stage = batches.length > 1 ? `${batches.length} 张 GPU 并行识别` :
    processingStages[task?.stage ?? (job.status === 'queued' ? 'queued' : 'processing')]
  const seconds = task?.elapsed_seconds
  const elapsed = seconds === undefined ? '' : seconds < 60 ? `${seconds} 秒` :
    `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
  const title = scan && job.scan_mode ? scanModeNames[job.scan_mode] : actionNames[job.action] ?? '处理'
  const extracted = batches.reduce((sum, batch) => sum + (batch.extracted ?? 0), 0)
  return <span className={`task-progress${compact ? ' task-progress-compact' : ''}`}>
    <span className="task-stage" role={compact ? undefined : 'status'}>
      {!compact && `${title} · `}{stage}
    </span>
    {scan ? <>
      <progress aria-label="OCR 处理进度" max={scan.total} value={scan.completed + extracted} />
      <span>已保存 {scan.completed} / {scan.total} 页</span>
    </> : job.status === 'running' && !compact && <progress aria-label={title + '进度'} />}
    {!compact && batches.map(batch => <span className="task-batch" key={batch.first}>
      {batch.gpu !== undefined && `GPU ${batch.gpu} · `}
      {batch.first === batch.last ? `第 ${batch.first} 页` : `第 ${batch.first}–${batch.last} 页`}
      {batches.length > 1 && batch.stage && ` · ${processingStages[batch.stage]}`}
      {batch.extracted !== undefined && ` · 本批已提取 ${batch.extracted} / ${batch.last - batch.first + 1} 页`}
    </span>)}
    {elapsed && !compact && <span className="task-elapsed">已用时 {elapsed}</span>}
  </span>
}

function ProjectDashboard({ openProject }: { openProject: (project: Job) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLElement>(null)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [refreshVersion, setRefreshVersion] = useState(0)
  const [matches, setMatches] = useState<{ request: string; data: ProjectPage } | null>(null)
  const [selected, setSelected] = useState(new Map<string, string>())
  const [pendingDelete, setPendingDelete] = useState<Map<string, string> | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  const [deleteError, setDeleteError] = useState('')
  const [filterError, setFilterError] = useState('')
  const filter = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (query.trim()) filter.set('q', query.trim())
  if (status) filter.set('status', status)
  const filterKey = filter.toString()
  const requestKey = `${refreshVersion}:${filterKey}`
  const result = matches?.request === requestKey ? matches.data : null
  const visible = result?.jobs
  const selectable = visible?.filter(job => job.status !== 'queued' && job.status !== 'running') ?? []
  const selectedHere = selectable.filter(job => selected.has(job.id)).length
  const allSelected = selectable.length > 0 && selectedHere === selectable.length
  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / pageSize))

  useEffect(() => {
    const control = new AbortController()
    let refreshing = false
    async function refresh() {
      if (refreshing) return
      refreshing = true
      try {
        const data = await api<ProjectPage>(`/jobs?${filterKey}`, { signal: control.signal })
        if (!control.signal.aborted) {
          const resolved = new URLSearchParams(filterKey)
          resolved.set('page', String(data.page))
          setMatches({ request: `${refreshVersion}:${resolved}`, data })
          if (data.page !== page) setPage(current => current === page ? data.page : current)
          setFilterError('')
        }
      } catch (problem) {
        if (!control.signal.aborted) setFilterError((problem as Error).message)
      } finally { refreshing = false }
    }
    const kickoff = window.setTimeout(refresh, 180)
    const timer = window.setInterval(refresh, 1500)
    return () => { control.abort(); window.clearTimeout(kickoff); window.clearInterval(timer) }
  }, [filterKey, refreshVersion])

  function resetFilters(nextQuery: string, nextStatus: string) {
    setQuery(nextQuery)
    setStatus(nextStatus)
    setPage(1)
    setSelected(new Map())
    setFilterError('')
  }

  function selectProjects(projects: Job[], checked: boolean) {
    setSelected(current => {
      const next = new Map(current)
      for (const project of projects) {
        if (checked) next.set(project.id, project.title)
        else next.delete(project.id)
      }
      return next
    })
  }

  function promptDelete(projects: Map<string, string>) {
    setPendingDelete(projects)
    setDeleteError('')
    dialog.current?.showModal()
  }

  async function confirmDelete() {
    if (!pendingDelete) return
    setDeleting(true)
    setDeleteError('')
    try {
      const ids = [...pendingDelete.keys()]
      if (ids.length === 1) await api(`/jobs/${ids[0]}`, { method: 'DELETE' })
      else await post('/jobs/batch-delete', { ids })
      setSelected(current => new Map([...current].filter(([id]) => !pendingDelete.has(id))))
      setNotice(ids.length === 1 ? `已移除「${pendingDelete.get(ids[0])}」。` : `已移除 ${ids.length} 个项目。`)
      setRefreshVersion(value => value + 1)
      dialog.current?.close()
      setPendingDelete(null)
      search.current?.focus()
    } catch (problem) { setDeleteError((problem as Error).message) }
    finally { setDeleting(false) }
  }

  const stats = [
    { name: '书籍项目', count: matches?.data.stats.total ?? '—', icon: Library },
    { name: '处理中', count: matches?.data.stats.processing ?? '—', icon: Clock3 },
    { name: '待审核', count: matches?.data.stats.review ?? '—', icon: ScanLine },
  ]
  const titles = pendingDelete ? [...pendingDelete.values()] : []
  return <section className="project-dashboard" aria-labelledby="project-title">
    <div className="project-heading"><h1 id="project-title">电子书项目</h1>
      <p>从 PDF 开始，复核内容并生成可阅读的电子书。</p></div>
    <dl className="project-stats">{stats.map(({ name, count, icon: Icon }) => <div key={name}>
      <dt><Icon size={18} aria-hidden />{name}</dt><dd>{count}</dd>
    </div>)}</dl>
    <section className="panel projects-panel" aria-labelledby="project-list-title" ref={list}>
      <div className="panel-header"><div><ListTree size={17} aria-hidden /><h2 id="project-list-title">项目列表</h2></div></div>
      <div className="project-filters">
        <label>搜索书名<input ref={search} type="search" value={query} maxLength={300} placeholder="输入书名关键词"
          onChange={event => resetFilters(event.currentTarget.value, status)} /></label>
        <label>项目状态<select value={status} onChange={event => resetFilters(query, event.currentTarget.value)}>
          <option value="">全部状态</option>
          {Object.entries(statuses).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        {(query.trim() || status) && <button className="button secondary" onClick={() => resetFilters('', '')}>
          清除筛选</button>}
      </div>
      {notice && <p className="project-notice" role="status">{notice}</p>}
      {filterError && <p className="projects-empty error" role="alert">{filterError}</p>}
      {!visible && !filterError && <p className="projects-empty" role="status">正在加载项目…</p>}
      {visible?.length === 0 && !filterError && <p className="projects-empty">
        {query.trim() || status ? '没有匹配的项目。' : '暂无项目。选择「新建项目」来上传 PDF。'}</p>}
      {result && visible?.length ? <>
        <div className="project-batch">
          <label><input type="checkbox" checked={allSelected} disabled={!selectable.length}
            ref={input => { if (input) input.indeterminate = selectedHere > 0 && !allSelected }}
            onChange={event => selectProjects(selectable, event.currentTarget.checked)} />全选本页</label>
          <span role="status">已选 {selected.size} 个项目</span>
          <button type="button" className="button secondary" disabled={!selected.size}
            onClick={() => setSelected(new Map())}>清除选择</button>
          <button type="button" className="button danger" disabled={!selected.size}
            onClick={() => promptDelete(new Map(selected))}><Trash2 size={16} aria-hidden />批量删除</button>
        </div>
        <ul className="project-list">{visible.map(job => <li key={job.id}>
          <label className="project-select"><input type="checkbox" aria-label={`选择项目 ${job.title}`}
            checked={selected.has(job.id)} disabled={job.status === 'running' || job.status === 'queued'}
            onChange={event => selectProjects([job], event.currentTarget.checked)} /></label>
          <button type="button" className="project-row" onClick={() => openProject(job)}>
            <span className="project-icon"><FileText size={19} aria-hidden /></span>
            <span className="project-name"><strong>{job.title}</strong><small>
              {job.page_ranges ? `第 ${pageRangeLabel(job.page_ranges)} 页 · ` : job.pages ? `${job.pages} 页 · ` : ''}
              {parserNames[job.parser] ?? job.parser}
            </small></span>
            <span className="project-progress"><Status value={job.status} />
              {(job.status === 'running' || job.status === 'queued') && <TaskProgress job={job} compact />}
            </span>
            <ChevronRight size={18} aria-hidden />
          </button>
          {job.status === 'ready' && job.downloads.includes('book.azw3') &&
            <ProjectDownload id={job.id} title={job.title} />}
          <IconButton label={`删除项目 ${job.title}`} disabled={job.status === 'running' || job.status === 'queued'}
            onClick={() => promptDelete(new Map([[job.id, job.title]]))}><Trash2 size={17} /></IconButton>
        </li>)}</ul>
        <nav className="project-pagination" aria-label="项目分页">
          <label>每页<select value={pageSize} onChange={event => { setPageSize(Number(event.currentTarget.value)); setPage(1) }}>
            {[10, 20, 50].map(size => <option key={size} value={size}>{size} 项</option>)}
          </select></label>
          <span>第 {page} / {totalPages} 页 · 共 {result.total} 项</span>
          <button type="button" className="button secondary" disabled={page <= 1} onClick={() => {
            setPage(page - 1); list.current?.scrollIntoView({ block: 'start' })
          }}>上一页</button>
          <button type="button" className="button secondary" disabled={page >= totalPages} onClick={() => {
            setPage(page + 1); list.current?.scrollIntoView({ block: 'start' })
          }}>下一页</button>
        </nav>
      </> : null}
    </section>
    <dialog ref={dialog} className="delete-dialog" aria-labelledby="delete-project-title"
      onCancel={event => { if (deleting) event.preventDefault() }}>
      <h2 id="delete-project-title">{titles.length > 1 ? `删除 ${titles.length} 个项目？` : '删除项目？'}</h2>
      <p>{titles.length === 1 ? `「${titles[0]}」在工作台内的` : '所选项目的'} PDF 副本、修订和导出文件将被永久删除。</p>
      {titles.length > 1 && <ul className="delete-titles">
        {titles.slice(0, 5).map((title, index) => <li key={index}>{title}</li>)}
        {titles.length > 5 && <li>另有 {titles.length - 5} 个项目</li>}
      </ul>}
      {deleteError && <p className="error" role="alert">{deleteError}</p>}
      <div className="dialog-actions">
        <button type="button" autoFocus className="button secondary" disabled={deleting} onClick={() => dialog.current?.close()}>
          取消</button>
        <button type="button" className="button danger" disabled={deleting} onClick={() => void confirmDelete()}>
          {deleting ? '正在删除…' : '确认删除'}</button>
      </div>
    </dialog>
  </section>
}

const previewReviewCss = `
[data-review-block] { cursor: pointer; }
[data-review-corrected] { box-shadow: -4px 0 0 #26734d; }
[data-review-block]:focus-visible, [data-review-block]:hover { outline: 1px dashed #287a64; outline-offset: 2px; }
[data-review-selected] { outline: 2px solid #287a64; outline-offset: 2px; background: #ebf5ee; }
[data-review-editing] { cursor: text; outline: 2px solid #287a64 !important; white-space: pre-wrap; min-height: 1em; }
[data-review-editing].toc-lines { display: block; }
.preview-review { font: 14px/1.45 system-ui, sans-serif; text-align: start; color: #192e29;
  margin: 9px 0; padding: 10px; border: 1px solid #9abcae; border-radius: 6px; background: #f2f8f3; overflow-wrap: anywhere; }
.preview-review:has([data-inline-actions]) { margin: 5px 0; padding: 0; border: 0; background: transparent; }
.preview-review *, .preview-review *::before, .preview-review *::after { box-sizing: border-box; }
.preview-review .move-controls, .preview-review li { display: flex; align-items: start; flex-wrap: wrap; gap: 6px; }
.preview-review .move-controls { margin-block: 6px; }
.preview-review button { font: inherit; padding: 3px 8px; min-height: 34px; max-width: 100%; border: 1px solid #9abcae;
  border-radius: 4px; color: #194c3e; background: #fff; cursor: pointer; }
.preview-review button.primary { color: #fff; background: #175447; border-color: #175447; }
.preview-review button:disabled { opacity: .55; cursor: default; }
.preview-review :focus-visible { outline: 2px solid #287a64; outline-offset: 2px; }
.preview-review h3, .preview-review ul { margin: 6px 0 0; padding: 0; font-size: inherit; }
.preview-review li { justify-content: space-between; padding-block: 6px; border-top: 1px solid #cfdfd6; }
.preview-review li:focus { outline: 2px solid #287a64; outline-offset: 2px; }
.preview-review li > div { flex: 1 1 130px; min-width: 0; }
.preview-review time { display: block; color: #53635d; font-size: .86em; }
.preview-review p { white-space: pre-wrap; }
.preview-review .error { color: #962436; }
`

function updatePreviewBody(document: Document, previous: string, next: string, selector: string,
  editing: { element: HTMLElement; originalText: string | null } | null) {
  const parser = new DOMParser()
  const original = parser.parseFromString(previous, 'text/html').body
  const revised = parser.parseFromString(next, 'text/html').body
  const outline = (body: HTMLElement) => {
    const copy = body.cloneNode(true) as HTMLElement
    for (const block of copy.querySelectorAll(selector)) block.replaceWith(body.ownerDocument.createComment(block.id))
    return copy
  }
  const oldBlocks = new Map(Array.from(original.querySelectorAll(selector), block => [block.id, block]))

  // Keep surrounding layout and live controls when the same blocks stay in place.
  if (!outline(original).isEqualNode(outline(revised))) {
    for (const name of document.body.getAttributeNames()) document.body.removeAttribute(name)
    for (const { name, value } of revised.attributes) document.body.setAttribute(name, value)
    document.body.replaceChildren(...Array.from(revised.childNodes, node => document.importNode(node, true)))
    return true
  }

  let replaced = false
  for (const block of revised.querySelectorAll(selector)) {
    const before = oldBlocks.get(block.id)
    const live = document.getElementById(block.id)
    if (!before || !live || before.isEqualNode(block)) continue

    if (before.tagName !== block.tagName || before.childElementCount || block.childElementCount) {
      live.replaceWith(document.importNode(block, true))
      replaced = true
      continue
    }
    for (const name of before.getAttributeNames()) {
      if (!block.hasAttribute(name)) live.removeAttribute(name)
    }
    for (const { name, value } of block.attributes) {
      if (before.getAttribute(name) !== value) live.setAttribute(name, value)
    }
    if (editing?.element === live) editing.originalText = block.textContent
    else if (before.textContent !== block.textContent) live.textContent = block.textContent
  }
  return replaced
}

function EbookPreview({ source, job, fontSize, page, onSelect, onDismiss, selected, correctedBlocks, reviewControls, draft, onEdit, busy,
  outlineTarget, onOutlineJump }: {
  source: EpubSource; job: string; fontSize: number; page: number;
  onSelect: (block: string) => boolean; onDismiss: () => void; selected: string; reviewControls: ReactNode;
  correctedBlocks: ReadonlySet<string>; draft: TextDraft | null; onEdit: (block: string, text: string) => void; busy: boolean
  outlineTarget: string; onOutlineJump: () => void
}) {
  const editCaret = useRef<number | null>(null)
  const editing = useRef<{ element: HTMLElement; originalText: string | null } | null>(null)
  const [initialSource] = useState(source)
  const appliedSource = useRef(initialSource)
  const [frameDocument, setFrameDocument] = useState<Document | null>(null)
  const [bodyVersion, setBodyVersion] = useState(0)
  const [reviewHost, setReviewHost] = useState<HTMLDivElement | null>(null)
  const selectBlock = useEffectEvent(onSelect)
  const dismissSelection = useEffectEvent(onDismiss)
  const changeText = useEffectEvent(onEdit)
  const readDraftText = useEffectEvent(() => draft?.text ?? '')
  const preventInputWhileSaving = useEffectEvent((event: Event) => { if (busy) event.preventDefault() })
  const finishOutlineJump = useEffectEvent(onOutlineJump)
  const editingBlock = draft?.block
  const selector = `[id^="p${page}-"]`
  const assets = `/api/jobs/${encodeURIComponent(job)}/assets/`
  useLayoutEffect(() => {
    const view = frameDocument?.defaultView
    const frame = view?.frameElement as HTMLIFrameElement | null
    if (!frameDocument || !view || !frame) return
    const body = frameDocument.body
    const footer = body.querySelector('.page-layout[data-footer-placement] > [data-footer-start]')
    const fit = () => {
      const style = view.getComputedStyle(body)
      // The parent can stretch the iframe beside the original PDF. Only its
      // intrinsic content height belongs in the iframe's requested size.
      const freeSpace = footer ? parseFloat(view.getComputedStyle(footer).marginTop) || 0 : 0
      const height = Math.ceil(body.getBoundingClientRect().height - freeSpace
        + parseFloat(style.marginTop) + parseFloat(style.marginBottom))
      frame.style.height = `${height}px`
    }
    const observer = new ResizeObserver(fit)
    observer.observe(body)
    if (footer) for (const band of footer.parentElement!.children) observer.observe(band)
    fit()
    return () => observer.disconnect()
  }, [frameDocument, bodyVersion, reviewHost])

  useLayoutEffect(() => {
    if (!frameDocument || appliedSource.current === source) return
    const previous = appliedSource.current
    const previousHtml = previous.xhtml.replaceAll('src="assets/', `src="${assets}`)
    const nextHtml = source.xhtml.replaceAll('src="assets/', `src="${assets}`)
    if (previousHtml !== nextHtml &&
      updatePreviewBody(frameDocument, previousHtml, nextHtml, selector, editing.current)) {
      setBodyVersion(version => version + 1)
    }
    if (previous.css !== source.css) frameDocument.getElementById('epub-shared-style')!.textContent = source.css
    appliedSource.current = source
  }, [frameDocument, source, selector, assets])

  useLayoutEffect(() => {
    if (frameDocument) frameDocument.documentElement.style.fontSize = `${fontSize}px`
  }, [frameDocument, fontSize])

  useLayoutEffect(() => {
    const block = frameDocument?.getElementById(outlineTarget)
    if (!block) return
    const frame = requestAnimationFrame(() => {
      block.scrollIntoView({ block: 'center', inline: 'nearest' })
      finishOutlineJump()
    })
    return () => cancelAnimationFrame(frame)
  }, [frameDocument, outlineTarget, bodyVersion])

  useLayoutEffect(() => {
    if (!frameDocument) return
    const blocks = frameDocument.querySelectorAll<HTMLElement>(selector)
    for (const block of blocks) {
      block.tabIndex = 0
      block.dataset.reviewBlock = ''
    }
    const closestBlock = (target: EventTarget | null) =>
      (target as Element | null)?.closest?.<HTMLElement>(selector)
    const click = (event: MouseEvent) => {
      if (event.defaultPrevented || frameDocument.getSelection()?.type === 'Range' ||
        (event.target as Element | null)?.closest?.('.preview-review')) return
      const block = closestBlock(event.target)
      if (!block) {
        dismissSelection()
        return
      }
      if (block.isContentEditable) return
      const caret = frameDocument.caretPositionFromPoint?.(event.clientX, event.clientY)
      const fallback = caret ? null : frameDocument.caretRangeFromPoint?.(event.clientX, event.clientY)
      const node = caret?.offsetNode ?? fallback?.startContainer
      editCaret.current = null
      if (node && block.contains(node)) {
        const prefix = frameDocument.createRange()
        prefix.selectNodeContents(block)
        prefix.setEnd(node, caret?.offset ?? fallback?.startOffset ?? 0)
        editCaret.current = prefix.toString().length
      }
      if (!selectBlock(block.id)) editCaret.current = null
    }
    const dismissOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) dismissSelection()
    }
    const keydown = (event: KeyboardEvent) => {
      dismissOnEscape(event)
      const block = closestBlock(event.target)
      if (block && !block.isContentEditable && event.target === block && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault()
        editCaret.current = null
        selectBlock(block.id)
      }
    }
    const outsideClick = (event: MouseEvent) => {
      if (!(event.target as Element | null)?.closest?.('.source-region, dialog')) dismissSelection()
    }
    frameDocument.addEventListener('click', click)
    frameDocument.addEventListener('keydown', keydown)
    document.addEventListener('click', outsideClick)
    document.addEventListener('keydown', dismissOnEscape)
    return () => {
      frameDocument.removeEventListener('click', click)
      frameDocument.removeEventListener('keydown', keydown)
      document.removeEventListener('click', outsideClick)
      document.removeEventListener('keydown', dismissOnEscape)
      for (const block of blocks) {
        block.removeAttribute('tabindex')
        delete block.dataset.reviewBlock
      }
    }
  }, [frameDocument, selector, bodyVersion])

  useLayoutEffect(() => {
    if (!frameDocument) return
    const marked = Array.from(correctedBlocks, id => frameDocument.getElementById(id))
      .filter((block): block is HTMLElement => block !== null)
    const descriptions = marked.map(block => block.getAttribute('aria-description'))
    marked.forEach((block, index) => {
      block.dataset.reviewCorrected = ''
      block.setAttribute('aria-description', [descriptions[index], '已修正'].filter(Boolean).join('。'))
    })
    return () => marked.forEach((block, index) => {
      delete block.dataset.reviewCorrected
      const description = descriptions[index]
      if (description === null) block.removeAttribute('aria-description')
      else block.setAttribute('aria-description', description)
    })
  }, [frameDocument, correctedBlocks, bodyVersion])

  useLayoutEffect(() => {
    const block = selected ? frameDocument?.getElementById(selected) : null
    if (!frameDocument || !block) {
      setReviewHost(null)
      return
    }
    const host = frameDocument.createElement('div')
    host.className = 'preview-review'
    block.dataset.reviewSelected = ''
    const anchor = block.closest('.page-band') ?? block
    anchor.after(host)
    setReviewHost(host)
    return () => {
      delete block.dataset.reviewSelected
      host.remove()
    }
  }, [frameDocument, selected, bodyVersion])

  useLayoutEffect(() => {
    const block = editingBlock ? frameDocument?.getElementById(editingBlock) : null
    if (!frameDocument || !block || !editingBlock) return
    const snapshot = { element: block, originalText: block.textContent }
    const children = block.childElementCount ? Array.from(block.childNodes) : null
    editing.current = snapshot
    const text = readDraftText()
    const attributes: Record<string, string> = { 'aria-label': '修正文字',
      contenteditable: 'plaintext-only', 'data-review-editing': '' }
    // Some EPUB headings use their explicit role as a CSS selector.
    if (!block.hasAttribute('role')) Object.assign(attributes, { role: 'textbox', 'aria-multiline': 'true' })
    const originalAttributes = Object.keys(attributes).map(name => [name, block.getAttribute(name)] as const)
    for (const [name, value] of Object.entries(attributes)) block.setAttribute(name, value)
    if (children || snapshot.originalText !== text) block.textContent = text
    const update = () => changeText(editingBlock, block.innerText)
    const preventDrop = (event: DragEvent) => event.preventDefault()
    block.addEventListener('beforeinput', preventInputWhileSaving)
    block.addEventListener('input', update)
    block.addEventListener('drop', preventDrop)
    block.focus({ preventScroll: true })
    const selection = frameDocument.getSelection()
    const textNode = block.firstChild
    if (selection && textNode?.nodeType === Node.TEXT_NODE) {
      selection.collapse(textNode, Math.min(editCaret.current ?? text.length, textNode.textContent?.length ?? 0))
    }
    editCaret.current = null
    return () => {
      block.removeEventListener('beforeinput', preventInputWhileSaving)
      block.removeEventListener('input', update)
      block.removeEventListener('drop', preventDrop)
      if (children) block.replaceChildren(...children)
      else block.textContent = snapshot.originalText
      editing.current = null
      for (const [name, value] of originalAttributes) {
        if (value === null) block.removeAttribute(name)
        else block.setAttribute(name, value)
      }
    }
  }, [frameDocument, editingBlock, bodyVersion])

  const policy = `default-src 'none'; img-src ${location.origin}; style-src 'unsafe-inline'`
  const srcDoc = initialSource.xhtml.replace('<link rel="stylesheet" href="book.css"/>',
    `<meta http-equiv="Content-Security-Policy" content="${policy}"><style id="epub-shared-style">${initialSource.css}</style><style>
    :root { overflow: hidden; }
    body { overflow-wrap: anywhere; display: flow-root; }
    ${previewReviewCss}</style>`)
    .replaceAll('src="assets/', `src="${assets}`)
  return <><iframe className="ebook-reader" title={`EPUB 流式内容 · 第 ${page} 页`}
    sandbox="allow-same-origin" referrerPolicy="no-referrer" srcDoc={srcDoc} onLoad={event => {
      appliedSource.current = initialSource
      setFrameDocument(event.currentTarget.contentDocument)
    }} />
    {reviewHost && reviewControls && createPortal(reviewControls, reviewHost)}
  </>
}

function PageContent({ summary, job, revision, onEpubLoaded, children }: {
  summary: PageSummary; job: string; revision: string
  onEpubLoaded: (source: EpubSource) => void
  children: (epub: EpubSource | null, error: string) => ReactNode
}) {
  const [epub, setEpub] = useState<EpubSource | null>(null)
  const [error, setError] = useState('')
  const finishLoad = useEffectEvent(onEpubLoaded)
  useEffect(() => {
    if (summary.excluded) return
    const control = new AbortController()
    setError('')
    api<EpubSource>(`/jobs/${job}/pages/${summary.number}/epub-source`, { signal: control.signal })
      .then(source => {
        if (control.signal.aborted) return
        setEpub(source)
        finishLoad(source)
      }).catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [summary.excluded, job, revision, summary.number])

  return <div className="comparison-page" id={`compare-page-${summary.number}`}>
    {children(epub, error)}
  </div>
}

function CorrectionHistory({ records, disabled, undo, target, onJump }: {
  records: Change[]; disabled: boolean; undo: (id: string) => void; target: string; onJump: () => void
}) {
  if (!records.length) return null
  return <section className="correction-history" aria-label="修正记录">
    <h3>修正记录</h3>
    <ul>{records.map(record => <li key={record.id} tabIndex={-1}
      ref={record.id === target ? node => {
        if (!node) return
        const frame = requestAnimationFrame(() => {
          node.scrollIntoView({ block: 'center', inline: 'nearest' })
          node.focus({ preventScroll: true })
          onJump()
        })
        return () => cancelAnimationFrame(frame)
      } : undefined}>
      <div><strong>{record.title}</strong>
        <time dateTime={new Date(record.created_at * 1000).toISOString()}>
          {new Date(record.created_at * 1000).toLocaleString('zh-CN', { hour12: false })}
        </time>
        {record.previous && <p>修改前：{record.previous}</p>}
        {record.content && <p>修改后：{record.content}</p>}
      </div>
      <button type="button" className="button secondary" disabled={disabled} onClick={() => undo(record.id)}>撤销此条</button>
    </li>)}</ul>
  </section>
}

function CorrectionIndex({ job, revision, onClose, onSelect }: {
  job: string; revision: string; onClose: () => void; onSelect: (change: Change) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [result, setResult] = useState<ReviewHistory | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    const control = new AbortController()
    api<ReviewHistory>(`/jobs/${job}/history`, { signal: control.signal }).then(history => {
      if (!control.signal.aborted) setResult(history)
    }).catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [job])
  return <dialog ref={dialog} className="history-dialog" aria-labelledby="history-index-title" onClose={onClose}>
    <header><h2 id="history-index-title">全书修正记录</h2>
      <IconButton label="关闭修正记录" onClick={() => dialog.current?.close()}><X size={18} /></IconButton></header>
    {error ? <p className="error" role="alert">{error}</p>
      : result?.revision !== revision ? <p role="status">正在加载修正记录…</p>
      : !result.changes.length ? <p>本书暂无修正记录。</p>
      : <ul className="history-index">{result.changes.map(change =>
        <li key={`${change.page}:${change.id}`}>
          <button type="button" onClick={() => {
            dialog.current?.close()
            onSelect(change)
          }}>
            <small>第 {change.page} 页</small><span><strong>{change.title}</strong>
              {(change.content || change.previous) &&
                <span className="history-summary">{change.content || change.previous}</span>}</span>
            <ChevronRight size={16} aria-hidden />
          </button>
        </li>)}</ul>}
  </dialog>
}

function BookOutline({ entries, onClose, onSelect }: {
  entries: OutlineEntry[]; onClose: () => void; onSelect: (entry: OutlineEntry) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} className="history-dialog" aria-labelledby="book-outline-title" onClose={onClose}>
    <header><h2 id="book-outline-title">目录</h2>
      <IconButton label="关闭目录" onClick={() => dialog.current?.close()}><X size={18} /></IconButton></header>
    {entries.length ? <ul className="outline">{entries.map((entry, index) =>
      <li key={index}><button type="button" style={{ paddingInlineStart: 8 + Math.min(entry.level - 1, 4) * 12 }}
        onClick={() => { dialog.current?.close(); onSelect(entry) }}>
        <span>{entry.title}</span><small>{entry.source.page}</small>
      </button></li>)}</ul> : <p>本书没有可提取的目录。</p>}
  </dialog>
}

function ScanModeField({ available }: { available: ScanModes }) {
  return <label>识别模式<select name="mode" defaultValue={available.advanced ? 'advanced' : 'basic'}>
    {(['advanced', 'basic'] as const).map(mode => <option key={mode} value={mode} disabled={!available[mode]}>
      {scanModeNames[mode]}{!available[mode] ? ' · 当前不可用' : ''}
    </option>)}
  </select></label>
}

function RescanDialog({ available, busy, error, onClose, onStart }: {
  available: ScanModes; busy: boolean; error: string
  onClose: () => void; onStart: (mode: ScanMode) => Promise<boolean | undefined>
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} className="upload-dialog" aria-labelledby="rescan-title"
    onClose={onClose} onCancel={event => { if (busy) event.preventDefault() }}>
    <form onSubmit={event => {
      event.preventDefault()
      const mode = new FormData(event.currentTarget).get('mode')
      if ((mode === 'basic' || mode === 'advanced') && available[mode]) {
        void onStart(mode).then(ok => { if (ok) dialog.current?.close() })
      }
    }}>
      <div className="dialog-heading"><div><h2 id="rescan-title">OCR 重新识别</h2>
        <p>重扫时保留已校订页的文字、图片和排版，其余页使用本次识别结果。</p></div>
        <IconButton label="关闭" disabled={busy} onClick={() => dialog.current?.close()}><X size={19} /></IconButton>
      </div>
      <ScanModeField available={available} />
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions">
        <button type="button" className="button secondary" disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
        <button type="submit" className="button primary" disabled={busy}>开始重新识别</button>
      </div>
    </form>
  </dialog>
}

function UploadForm({ dialog, onCreate, available, limits }: {
  dialog: React.RefObject<HTMLDialogElement | null>; onCreate: (job: Job) => void; available: ScanModes
  limits: SettingsValues | null
}) {
  const [file, setFile] = useState<File | null>(null)
  const [parserSelection, setParserSelection] = useState<string | null>(null)
  const localScan = available.basic || available.advanced
  const parser = parserSelection ?? (localScan ? 'ocr' : 'mineru')
  const [error, setError] = useState('')
  const [rangeError, setRangeError] = useState('')
  const [busy, setBusy] = useState(false)
  const pdfLimit = Number(limits?.pdf_upload_mib)
  const parserLimit = Number(limits?.parser_upload_mib)
  const requestLimit = Number(limits?.gateway_request_mib)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) { setError('请选择一个 PDF 文件。'); return }
    const element = event.currentTarget
    const form = new FormData(element)
    if (file.size > pdfLimit * MIB) {
      setError(`PDF 文件超过 ${uploadSize(pdfLimit)}。`)
      return
    }
    const result = form.get('parser_file')
    if (result instanceof File && result.size > parserLimit * MIB) {
      setError(`模型结果文件超过 ${uploadSize(parserLimit)}。`)
      return
    }
    if (file.size + (result instanceof File ? result.size : 0) > requestLimit * MIB) {
      setError(`上传文件合计超过网关请求上限 ${uploadSize(requestLimit)}。`)
      return
    }
    form.set('pdf_file', file)
    setBusy(true)
    setError('')
    setRangeError('')
    try {
      const job = await api<Job>('/jobs', { method: 'POST', body: form })
      onCreate(job)
      element.reset()
      setFile(null)
      setParserSelection(null)
      dialog.current?.close()
    } catch (problem) {
      const message = (problem as Error).message
      if (message.startsWith('转换页码')) {
        setRangeError(message)
        element.querySelector<HTMLInputElement>('input[name="page_range"]')?.focus()
      } else setError(message)
    }
    finally { setBusy(false) }
  }
  return <dialog ref={dialog} className="upload-dialog" onCancel={event => { if (busy) event.preventDefault() }}>
    <form onSubmit={submit}>
      <div className="dialog-heading"><div><h2>新建项目</h2><p>选择有权处理的本地 PDF，生成可以逐页复核的版本。</p></div>
        <IconButton label="关闭" onClick={() => dialog.current?.close()} disabled={busy}><X size={19} /></IconButton>
      </div>
      <label className="drop-zone" onDragOver={event => event.preventDefault()}
        onDrop={event => { event.preventDefault(); setFile(event.dataTransfer.files[0] ?? null) }}>
        <FileUp size={27} aria-hidden />
        <strong>{file?.name ?? '选择 PDF，或拖到此处'}</strong>
        {limits && <span>PDF 最大 {uploadSize(pdfLimit)}</span>}
        <input type="file" accept=".pdf,application/pdf" aria-label="PDF 文件"
          onChange={event => setFile(event.currentTarget.files?.[0] ?? null)} />
      </label>
      <div className="field-pair">
        <label>书名<input name="title" maxLength={300} placeholder="留空使用文件名" /></label>
        <label>主要语言<select name="language"><option value="en">英语</option><option value="zh-Hans">简体中文</option>
          <option value="zh-Hant">繁体中文</option><option value="ja">日语</option><option value="de">德语</option>
          <option value="fr">法语</option><option value="es">西班牙语</option></select></label>
      </div>
      <label>转换页码范围<input name="page_range" maxLength={200} aria-invalid={!!rangeError}
        aria-describedby={rangeError ? 'page-range-hint page-range-error' : 'page-range-hint'}
        onChange={() => setRangeError('')} />
        <span id="page-range-hint" className="range-hint">按 PDF 页码填写，例如 2-3,9。留空转换全书。</span>
        {rangeError && <span id="page-range-error" className="error" role="alert">{rangeError}</span>}
      </label>
      <label>文档解析<select name="parser" value={parser}
        aria-describedby={localScan ? undefined : 'local-ocr-hint'}
        onChange={event => setParserSelection(event.target.value)}>
        {localScan && <option value="ocr">扫描版 OCR · 正文转文字</option>}
        <option value="mineru">MinerU 结果导入</option>
        <option value="marker">Marker 结果导入</option><option value="paddleocr">PaddleOCR 结果导入</option>
      </select></label>
      {!localScan && <p id="local-ocr-hint" className="field-hint">本机 OCR 暂不可用，请上传已有的模型结果文件。</p>}
      {parser === 'ocr' ? <ScanModeField available={available} /> :
        <label>模型结果文件{limits && ` · 最大 ${uploadSize(parserLimit)}`}
          <input name="parser_file" type="file" accept={parser === 'mineru' ? '.json,.zip' : '.json'} required />
        </label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions"><button type="button" className="button secondary" disabled={busy}
        onClick={() => dialog.current?.close()}>取消</button>
        <button type="submit" className="button primary" disabled={busy}><Upload size={16} />
          {busy ? '正在上传…' : '开始解析'}</button></div>
    </form>
  </dialog>
}

function settingsPercent(value: number) {
  return Number((value * 100).toPrecision(15))
}

function settingsInputs(config: SettingsConfig, values: SettingsValues) {
  return Object.fromEntries(Object.entries(config.fields).map(([key, field]) => {
    const value = values[key]
    return [key, String(field.type !== 'string' && field.unit === '%' ? settingsPercent(Number(value)) : value)]
  }))
}

function SettingsInput({ name, field, value, onChange }: {
  name: string; field: SettingsField; value: string; onChange: (value: string) => void
}) {
  const id = `setting-${name}`
  return <div className="settings-field">
    <label htmlFor={id}>{field.title}</label>
    <div className="settings-input">{field.type === 'string' ?
      <select id={id} name={name} value={value} aria-describedby={`${id}-hint`}
        onChange={event => onChange(event.currentTarget.value)}>
        {field.enum.map(option => <option key={option} value={option}>{field.labels[option]}</option>)}
      </select> : <>
        <input id={id} name={name} type="number" required aria-describedby={`${id}-unit ${id}-hint`}
          min={field.unit === '%' ? settingsPercent(field.minimum) : field.minimum}
          max={field.maximum === undefined || field.unit !== '%' ? field.maximum : settingsPercent(field.maximum)}
          step={field.type === 'integer' ? 1 : 'any'} value={value}
          onChange={event => onChange(event.currentTarget.value)} />
        <span id={`${id}-unit`}>{field.unit}</span>
      </>}</div>
    <p id={`${id}-hint`}>{field.description}</p>
  </div>
}

function SettingsPage({ section, onNavigate, onSave }: {
  section: SettingsSection; onNavigate: (section: SettingsSection | null) => void
  onSave: (section: SettingsSection, values: SettingsValues) => void
}) {
  const heading = useRef<HTMLHeadingElement>(null)
  const [config, setConfig] = useState<SettingsConfig | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const endpoint = `/${section}-settings`
  const title = SETTINGS_LABELS[section]

  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
    const control = new AbortController()
    api<SettingsConfig>(endpoint, { signal: control.signal, cache: 'no-store' }).then(settings => {
      if (control.signal.aborted) return
      setConfig(settings)
      setValues(settingsInputs(settings, settings.values))
    }).catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [endpoint])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!config || saving) return
    setSaving(true)
    setSaved(false)
    setError('')
    const settings = Object.fromEntries(Object.entries(config.fields).map(([key, field]) => {
      if (field.type === 'string') return [key, values[key]]
      const value = Number(values[key])
      return [key, field.unit === '%' ? value / 100 : value]
    }))
    try {
      const result = await post<{ values: SettingsValues }>(endpoint, settings)
      setConfig({ ...config, values: result.values })
      setValues(settingsInputs(config, result.values))
      onSave(section, result.values)
      setSaved(true)
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : `${title}保存失败。`)
    } finally { setSaving(false) }
  }

  const fields = Object.entries(config?.fields ?? {})
  const groups = Array.from(new Set(fields.map(([, field]) => field.group)))
  return <section className="settings-page" aria-labelledby="settings-title">
    <button className="back-link" type="button" disabled={saving} onClick={() => onNavigate(null)}>
      <ArrowLeft size={16} aria-hidden />返回工作台</button>
    <nav className="tabs settings-nav" aria-label="设置菜单">
      {(['system', 'layout'] as const).map(item => <button key={item} type="button" disabled={saving}
        className={section === item ? 'tab-selected' : ''} aria-current={section === item ? 'page' : undefined}
        onClick={() => onNavigate(item)}>{SETTINGS_LABELS[item]}</button>)}
    </nav>
    <header className="settings-heading"><h1 ref={heading} id="settings-title" tabIndex={-1}>{title}</h1>
      <p>{section === 'system'
        ? '保存后，新作业和手动重试使用新配置。已排队或运行中的作业沿用原配置。'
        : '适用于工作台的所有书籍。保存后更新预览，已导出的文件可重新导出。'}</p></header>
    <form onSubmit={save} className="settings-form">
      {!config && !error && <p role="status">正在读取{title}…</p>}
      {config && <div className="settings-fields">
        {groups.map(group => <fieldset key={group} disabled={saving}>
          <legend>{group}</legend>
          <div className="settings-field-grid">
            {fields.filter(([, field]) => field.group === group).map(([key, field]) => <SettingsInput key={key}
              name={key} field={field} value={values[key] ?? ''}
              onChange={value => { setValues(current => ({ ...current, [key]: value })); setSaved(false) }} />)}
          </div>
        </fieldset>)}
      </div>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="settings-actions">
        <button type="button" className="button secondary" disabled={!config || saving}
          onClick={() => { if (config) { setValues(settingsInputs(config, config.defaults)); setSaved(false); setError('') } }}>恢复默认值</button>
        {saved && <span className="settings-saved" role="status"><CheckCircle2 size={17} aria-hidden />{title}已保存</span>}
        <button type="submit" className="button primary" disabled={!config || saving}>{saving ? '正在保存…' : '保存并应用'}</button>
      </div>
    </form>
  </section>
}

function App() {
  const dialog = useRef<HTMLDialogElement>(null)
  const pendingPreviewSave = useRef<TextDraft | null>(null)
  const [active, setActive] = useState(() => new URLSearchParams(location.search).get('job') ?? '')
  const [activeProject, setActiveProject] = useState<Job | null>(null)
  const [book, setBook] = useState<Book | null>(null)
  const [pageResult, setPageResult] = useState<{ job: string; data: Page; revision: string } | null>(null)
  const [pageNumber, setPageNumber] = useState(() => Math.max(1, Number.parseInt(new URLSearchParams(location.search).get('page') ?? '', 10) || 1))
  const [pageInput, setPageInput] = useState(String(pageNumber))
  const [selected, setSelected] = useState('')
  const [correction, setCorrection] = useState<TextDraft | null>(null)
  const [sourceDraft, setSourceDraft] = useState<{ page: number; revision: string; text: string } | null>(null)
  const [historyForPage, setHistoryForPage] = useState<{ job: string; page: number; history: ReviewHistory } | null>(null)
  const [indexOpen, setIndexOpen] = useState(false)
  const [outlineOpen, setOutlineOpen] = useState(false)
  const [outlineTarget, setOutlineTarget] = useState('')
  const [historyTarget, setHistoryTarget] = useState('')
  const [editorMode, setEditorMode] = useState<EditorMode>('preview')
  const [fontSize, setFontSize] = useState(13)
  const [error, setError] = useState('')
  const [online, setOnline] = useState(false)
  const [mineru, setMineru] = useState(false)
  const [advancedAvailable, setAdvancedAvailable] = useState(false)
  const [rescanOpen, setRescanOpen] = useState(false)
  const [settingsPage, setSettingsPage] = useState(() => settingsSection(new URLSearchParams(location.search).get('settings')))
  const [systemLimits, setSystemLimits] = useState<SettingsValues | null>(null)
  const [actionBusy, setActionBusy] = useState(false)
  const job = activeProject?.id === active ? activeProject : null
  const revision = job?.revision
  const firstSelectedPage = job?.page_ranges?.[0]?.[0] ?? 1
  const pageAvailable = !job?.page_ranges || job.page_ranges.some(([first, last]) => first <= pageNumber && pageNumber <= last)
  const pageIndex = book?.pages.findIndex(item => item.number === pageNumber) ?? -1
  const previousPage = pageIndex > 0 ? book?.pages[pageIndex - 1]?.number : undefined
  const nextPage = pageIndex >= 0 ? book?.pages[pageIndex + 1]?.number : undefined
  const page = pageResult?.job === active && pageResult.data.number === pageNumber
    ? pageResult.data : null
  const pageReady = !!page && pageResult?.revision === revision
  const busy = actionBusy || job?.status === 'queued' || job?.status === 'running'
  const availableModes = { basic: mineru, advanced: advancedAvailable }
  const inPreview = editorMode === 'preview'
  const correctionDirty = !!correction && correction.text !== correction.original
  const hasDraft = !!sourceDraft || correctionDirty
  const retainedPages = book?.pages.filter(page => !page.excluded).length ?? job?.pages ?? 0
  const pageHistory = historyForPage?.job === active && historyForPage.page === pageNumber
    ? historyForPage.history : null
  const changes = pageHistory?.changes ?? []
  const correctedBlocks = useMemo(() => new Set(pageHistory?.changes.flatMap(record =>
    record.mode === 'review' && record.block ? [record.block] : [])), [pageHistory])

  useEffect(() => {
    if (sourceDraft && sourceDraft.revision !== revision) setSourceDraft(null)
  }, [revision, sourceDraft])

  useEffect(() => {
    let control: AbortController | undefined
    function refreshLimits() {
      control?.abort()
      const current = new AbortController()
      control = current
      api<{ values: SettingsValues }>('/system-settings', { signal: current.signal, cache: 'no-store' }).then(result => {
        if (!current.signal.aborted) setSystemLimits(result.values)
      }).catch(() => {})
    }
    refreshLimits()
    window.addEventListener('focus', refreshLimits)
    return () => { control?.abort(); window.removeEventListener('focus', refreshLimits) }
  }, [settingsPage])

  useEffect(() => {
    const control = new AbortController()
    let polling = false
    async function readHealth() {
      const result = await api<{ mineru_local: boolean; mineru_advanced_local: boolean }>(
        '/health', { signal: control.signal })
      if (control.signal.aborted) return
      setMineru(result.mineru_local)
      setAdvancedAvailable(result.mineru_advanced_local)
      setOnline(true)
    }
    async function poll() {
      if (polling) return
      polling = true
      try {
        if (active) {
          const latest = await api<Job>(`/jobs/${active}`, { signal: control.signal })
          if (control.signal.aborted) return
          setActiveProject(latest)
          setOnline(true)
        } else {
          await readHealth()
        }
      } catch (problem) {
        if (control.signal.aborted) return
        if (active && (problem as { status?: number }).status === 404) {
          setActiveProject(null)
          await readHealth().catch(() => {})
        } else {
          setOnline(false)
        }
      }
      finally { polling = false }
    }
    void poll()
    if (active) void readHealth().catch(() => {})
    const timer = window.setInterval(poll, 1500)
    return () => { control.abort(); window.clearInterval(timer) }
  }, [active])

  useEffect(() => {
    if (!active || !revision) return
    const control = new AbortController()
    api<Book>(`/jobs/${active}/book`, { signal: control.signal })
      .then(setBook).catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [active, revision])

  useEffect(() => {
    if (pageAvailable) return
    const url = new URL(location.href)
    url.searchParams.set('page', String(firstSelectedPage))
    history.replaceState({}, '', url)
    setPageNumber(firstSelectedPage)
  }, [firstSelectedPage, pageAvailable])

  useEffect(() => {
    if (!active || !revision || !pageAvailable) return
    const control = new AbortController()
    api<Page>(`/jobs/${active}/pages/${pageNumber}`, { signal: control.signal })
      .then(result => {
        if (control.signal.aborted) return
        setPageResult({ job: active, data: result, revision })
      })
      .catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [active, revision, pageNumber, pageAvailable])

  useEffect(() => { setPageInput(String(pageNumber)) }, [pageNumber])

  useEffect(() => {
    if (!active || !revision || !pageAvailable) return
    const control = new AbortController()
    api<ReviewHistory>(`/jobs/${active}/pages/${pageNumber}/history`, { signal: control.signal })
      .then(history => {
        if (!control.signal.aborted) setHistoryForPage({ job: active, page: pageNumber, history })
      })
      .catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [active, revision, pageNumber, pageAvailable])

  useEffect(() => {
    const restoreProject = () => {
      const route = new URLSearchParams(location.search)
      setSettingsPage(settingsSection(route.get('settings')))
      const identifier = route.get('job') ?? ''
      if (identifier !== active) openProject(identifier)
      setPageNumber(Math.max(1, Number.parseInt(route.get('page') ?? '', 10) || 1))
    }
    window.addEventListener('popstate', restoreProject)
    return () => window.removeEventListener('popstate', restoreProject)
  }, [active])

  function navigateSettings(section: SettingsSection | null) {
    if (section === settingsPage) return
    history.pushState({}, '', settingsUrl(section))
    setSettingsPage(section)
    window.scrollTo(0, 0)
  }

  function openProject(identifier: string, project: Job | null = null) {
    pendingPreviewSave.current = null
    setActive(identifier)
    setActiveProject(project)
    setPageNumber(project?.page_ranges?.[0]?.[0] ?? 1)
    setBook(null)
    setPageResult(null)
    setCorrection(null)
    setSourceDraft(null)
    setIndexOpen(false)
    setOutlineOpen(false)
    setRescanOpen(false)
    setOutlineTarget('')
    setHistoryTarget('')
    setSelected('')
    setError('')
    setEditorMode('preview')
  }

  function selectJob(identifier: string, project: Job | null = null) {
    if (identifier === active) return
    const url = new URL(location.href)
    url.searchParams.delete('page')
    const firstPage = project?.page_ranges?.[0]?.[0] ?? 1
    if (firstPage !== 1) url.searchParams.set('page', String(firstPage))
    if (identifier) url.searchParams.set('job', identifier)
    else url.searchParams.delete('job')
    history.pushState({}, '', url)
    openProject(identifier, project)
  }

  function goTo(number: number, target = '') {
    if (hasDraft) return
    if (number !== pageNumber) document.querySelector('.editor-toolbar')?.scrollIntoView({ block: 'start' })
    if (number !== pageNumber) setPageResult(null)
    const url = new URL(location.href)
    if (number === 1) url.searchParams.delete('page')
    else url.searchParams.set('page', String(number))
    history.replaceState({}, '', url)
    setPageNumber(number)
    setSelected(target)
    setOutlineTarget('')
    setHistoryTarget('')
    setCorrection(null)
  }

  function goToChange(change: Change) {
    if (hasDraft) return
    const excluded = book?.pages.find(item => item.number === change.page)?.excluded
    goTo(change.page, excluded ? '' : change.block ?? '')
    setEditorMode(change.mode === 'source' && !excluded ? 'source' : 'preview')
    setHistoryTarget(change.id)
  }

  async function act(action: string, data?: object) {
    if (!job) return
    setActionBusy(true)
    setError('')
    try {
      const updated = await post<Job>(`/jobs/${job.id}/${action}`, data)
      setActiveProject(item => item?.id === updated.id ? updated : item)
      return true
    } catch (problem) { setError((problem as Error).message) }
    finally { setActionBusy(false) }
    return false
  }

  const blocks = page?.blocks ?? []
  const selectedBlock = blocks.find(block => block.id === selected)
  const noteGroups = page?.note_groups ?? []
  const noteIndex = noteGroups.findIndex(group => group.includes(selected))

  function selectPreviewBlock(id: string, editText = true) {
    const block = blocks.find(item => item.id === id)
    if (!block || !pageReady || !revision || busy || sourceDraft ||
      (correctionDirty && correction?.block !== id)) return false
    setSelected(id)
    if (correction?.block !== id) {
      const text = block.text
      setCorrection(editText && text !== null ? { block: id, text, original: text, revision } : null)
    }
    return true
  }
  function historyAt(mode?: string, block: string | null = null) {
    const records = changes.filter(record => !mode || record.mode === mode &&
      (record.block === block || (mode === 'review' && block === null && page &&
        !page.blocks.some(item => item.id === record.block))))
    return <CorrectionHistory records={records} disabled={busy || hasDraft || pageHistory?.revision !== revision}
      target={historyTarget} onJump={() => setHistoryTarget('')} undo={id => {
        void act('undo', { revision, page: pageNumber, change: id }).then(ok => { if (ok) setCorrection(null) })
      }} />
  }

  function textCorrection(draft: TextDraft, previewActions: ReactNode) {
    const saving = pendingPreviewSave.current === draft && (busy || draft.revision !== revision)
    const stale = draft.revision !== revision && !saving
    const limit = Number(systemLimits?.text_correction_chars)
    const tooLong = draft.text.length > limit && [...draft.text].length > limit
    const cannotSave = busy || !pageReady || draft.revision !== revision ||
      tooLong || !draft.text.trim() || !correctionDirty
    const save = () => {
      if (cannotSave) return
      pendingPreviewSave.current = draft
      void act('review', { revision: draft.revision, page: pageNumber,
        text_edit: { block: draft.block, text: draft.text } }).then(ok => {
        if (!ok && pendingPreviewSave.current === draft) pendingPreviewSave.current = null
      })
    }
    return <div data-inline-actions>
      {stale && <p className="error" role="alert">此页已更新，请取消后重新打开修正。</p>}
      {tooLong && <p className="error" role="alert">文字不能超过 {limit} 个字符。</p>}
      <div className="move-controls">
        {previewActions}
        <button type="button" className="button secondary" disabled={busy} onClick={event => {
          event.currentTarget.ownerDocument.getElementById(selected)?.focus({ preventScroll: true })
          clearPreviewSelection()
        }}>取消修正</button>
        <button type="button" className="button primary" onClick={save}
          disabled={cannotSave}>{saving ? '正在保存…' : '保存修正'}</button>
      </div>
    </div>
  }

  function correctionActions({ id, text }: Block) {
    if (text === null || !revision) return null
    return <>
      {!correction && <button type="button" className="button secondary" disabled={busy || hasDraft || !pageReady}
        onClick={() => setCorrection({ block: id, text, original: text, revision })}>修正错字</button>}
      <button type="button" className="button secondary" disabled={busy || hasDraft || !pageReady} onClick={() => {
        void act('review', { revision, page: pageNumber, source_crops: [{ block: id, label: '原文局部图像' }] })
          .then(ok => { if (ok) setCorrection(null) })
      }}>保留此块原图</button>
    </>
  }

  function locatePreviewSource() {
    document.querySelector('.source-panel .source-region[aria-pressed="true"]')
      ?.scrollIntoView({ block: 'center', inline: 'nearest' })
  }

  function clearPreviewSelection() {
    pendingPreviewSave.current = null
    setSelected('')
    setCorrection(null)
    setHistoryTarget('')
  }

  function finishPreviewSave(source: EpubSource) {
    const submitted = pendingPreviewSave.current
    if (!submitted || source.revision === submitted.revision) return
    pendingPreviewSave.current = null
    setCorrection(current => current === submitted ? null : current)
  }

  function editSelectedNote(action: 'up' | 'down' | 'delete') {
    void act('review', { revision, page: pageNumber, note_action: { block: selected, action } })
      .then(ok => { if (ok) {
        setCorrection(null)
        if (action === 'delete') setSelected('')
      } })
  }

  function deleteSelectedLine(button: HTMLButtonElement) {
    if (!correction || correctionDirty || busy || !pageReady || correction.revision !== revision) return
    const editor = button.ownerDocument.getElementById(correction.block)
    const range = editor && selectedLine(editor, correction.original)
    if (!range) {
      setError('请先在预览中点击要删除的文字行。')
      return
    }
    void act('review', { revision, page: pageNumber, line_delete: { block: correction.block, ...range } })
      .then(ok => { if (ok) clearPreviewSelection() })
  }

  const previewActions = selectedBlock && <>
    <button type="button" className="button secondary" onClick={locatePreviewSource}>定位原文</button>
    {correctionActions(selectedBlock)}
    {correction?.block === selectedBlock.id &&
      <button type="button" className="button secondary" disabled={busy || correctionDirty || !pageReady}
        onMouseDown={event => event.preventDefault()}
        onClick={event => deleteSelectedLine(event.currentTarget)}>删除此行</button>}
    {noteIndex >= 0 &&
      <button type="button" className="button secondary" disabled={busy || correctionDirty || !pageReady}
        onClick={() => editSelectedNote('delete')}>删除此条注释</button>}
  </>

  return <div className="workbench">
    <header className="topbar">
      <a className="brand" href="/" aria-label="BookForge 首页"><span className="brand-icon"><BookOpen size={21} /></span>
        <span>BookForge <span className="brand-ai">AI</span></span></a>
      <span className="app-label">{settingsPage ? SETTINGS_LABELS[settingsPage] : job ? '原文对照编辑器' : '电子书项目'}</span>
      <div className="top-actions"><span className={`connection ${online ? '' : 'offline'}`} role="status"><i />
        {online ? '本地服务在线' : '正在连接本地服务'}</span>
        {!settingsPage && <a className="button secondary shelf-trigger" href="/?shelf=1">
          <Library size={17} aria-hidden />书架</a>}
        {!settingsPage && <a className="button secondary settings-trigger" href={settingsUrl('system').href}
          target="_blank" rel="noopener" title="在新标签页打开设置"><SlidersHorizontal size={17} aria-hidden />设置</a>}
        {!settingsPage && !job && <button className="button primary" type="button" onClick={() => dialog.current?.showModal()}>
          <Plus size={17} />新建项目</button>}</div>
    </header>

    <main className="layout">
      {settingsPage ? <SettingsPage key={settingsPage} section={settingsPage} onNavigate={navigateSettings}
        onSave={(section, values) => { if (section === 'system') setSystemLimits(values) }} /> :
      !job ? <ProjectDashboard openProject={project => selectJob(project.id, project)} /> : <section className="main-stage">
        <button className="back-link" type="button" onClick={() => selectJob('')}>
          <ArrowLeft size={16} />返回项目</button>
        <div className="job-heading">
          <div className="job-name"><div><h1 title={job.title}>{job.title}</h1>
            <div className="job-meta"><Status value={job.status} />
              {job.page_ranges ? <span>转换范围 第 {pageRangeLabel(job.page_ranges)} 页</span> :
                job.pages && <span>{job.pages} 页</span>}{job.scan_mode && <span>{scanModeNames[job.scan_mode]}</span>}
              {book && <span>版本 {book.revision.slice(0, 8)}</span>}</div></div></div>
          <div className="job-actions">
            {job.status === 'failed' && <button className="button secondary" onClick={() => void act('retry')}>重试</button>}
            {(mineru || advancedAvailable) && (revision || job.status === 'failed') &&
              <button className="button secondary" disabled={busy || hasDraft} onClick={() => {
                setError('')
                setRescanOpen(true)
              }}>
                <ScanLine size={16} />OCR 重新识别</button>}
            {revision && <form className="export-book" key={JSON.stringify([job.id, job.author])} onSubmit={event => {
              event.preventDefault()
              const author = String(new FormData(event.currentTarget).get('author') ?? '').trim()
              void act('export', { revision, kindle: true, author })
            }}>
              <label>书籍作者<input name="author" defaultValue={job.author ?? ''} maxLength={300}
                placeholder="按原书署名填写" disabled={busy} /></label>
              <button className={`button ${job.status === 'ready' ? 'secondary' : 'primary'}`} type="submit"
                disabled={busy || hasDraft}><Download size={16} />{job.status === 'ready' ? '重新导出' : '导出 EPUB 与 AZW3'}</button>
            </form>}
            {job.downloads.filter(name => name === 'book.epub' || name === 'book.azw3').map(name =>
              <a key={name} className={`button ${name === 'book.epub' ? 'secondary' : 'primary'}`}
                href={`/api/jobs/${job.id}/download/${name}`}><Download size={16} />{labels[name]}</a>)}
            {job.downloads.includes('book.azw3') && <KindleTransfer key={job.id} job={job.id} />}
          </div>
        </div>
        {rescanOpen && <RescanDialog available={availableModes} busy={busy} error={error} onClose={() => setRescanOpen(false)}
          onStart={mode => act('ocr', { mode })} />}
        {(job.error || error) && <div className="notice-error" role="alert">{error || job.error}</div>}
        {(job.status === 'queued' || job.status === 'running') && job.action !== 'review' && job.action !== 'undo' &&
          <div className="ongoing">
            <TaskProgress job={job} />
            {job.parser === 'ocr' && job.action === 'prepare' && revision && <span>当前显示重新识别前的版本。</span>}
          </div>}
        {revision && <>
          <div className="editor-toolbar">
            <nav className="tabs editor-tabs" aria-label="编辑器视图">
              {([['preview', 'EPUB 预览'], ['source', '源码']] as const).map(([key, name]) =>
                <button key={key} className={editorMode === key ? 'tab-selected' : ''} type="button"
                  onClick={() => {
                    if (key !== editorMode) {
                      setCorrection(null)
                      setHistoryTarget('')
                    }
                    setEditorMode(key)
                  }} aria-pressed={editorMode === key}
                  disabled={key !== editorMode && correctionDirty}>{name}</button>)}
            </nav>
            {editorMode === 'preview' && <div className="reader-toolbar">
              <label>预览字号 <input aria-label="预览字号" type="range" min={10} max={30} value={fontSize}
                onChange={event => setFontSize(Number(event.currentTarget.value))} /><output>{fontSize}</output></label>
            </div>}
              <div className="page-nav"><IconButton label="上一页" disabled={hasDraft || previousPage === undefined}
                onClick={() => { if (previousPage !== undefined) goTo(previousPage) }}><ChevronLeft size={18} /></IconButton>
                <form className="page-jump" onSubmit={event => {
                  event.preventDefault()
                  const number = Number(pageInput)
                  if (book?.pages.some(item => item.number === number)) goTo(number)
                  else setPageInput(String(pageNumber))
                }}>
                  <input aria-label="跳转到 PDF 页码" inputMode="numeric" value={pageInput} disabled={hasDraft}
                    onChange={event => setPageInput(event.currentTarget.value)} />
                  <span> / {job.pages ?? '—'}</span>
                </form><IconButton label="下一页" disabled={hasDraft || nextPage === undefined}
                  onClick={() => { if (nextPage !== undefined) goTo(nextPage) }}><ChevronRight size={18} /></IconButton></div>
          </div>
          {book && <div className="page-tools">
            {inPreview && correctedBlocks.size > 0 &&
              book.pages.some(item => item.number === pageNumber && !item.excluded) &&
              <span className="correction-key">已修正</span>}
            <button type="button" className="button secondary history-open" disabled={hasDraft}
              onClick={() => setIndexOpen(true)}><Clock3 size={15} aria-hidden />修正记录</button>
            <button type="button" className="button secondary history-open" disabled={hasDraft}
              onClick={() => setOutlineOpen(true)}><ListTree size={15} aria-hidden />目录</button>
          </div>}
          {indexOpen && <CorrectionIndex key={`${job.id}:${revision}`} job={job.id} revision={revision}
            onClose={() => setIndexOpen(false)} onSelect={goToChange} />}
          {outlineOpen && book && <BookOutline
            entries={book.outline.filter(entry => book.pages.some(item => item.number === entry.source.page && !item.excluded))}
            onClose={() => setOutlineOpen(false)} onSelect={entry => {
              goTo(entry.source.page, entry.target)
              setEditorMode('preview')
              setOutlineTarget(entry.target)
            }} />}
          {book?.pages.filter(summary => summary.number === pageNumber).map(summary => <PageContent
            key={`${job.id}:${summary.number}`} summary={summary} job={job.id} revision={revision}
            onEpubLoaded={finishPreviewSave}>
            {(epub, loadError) => <>
          <div className="review-grid">
          <section className="panel source-panel" aria-label={`第 ${summary.number} 页原文`}>
            <div className="panel-header"><div><FileText size={17} /><h2>原文 · 第 {summary.number} 页</h2></div></div>
            <div className="panel-body">
              <div className="page-paper">
              <div className="sheet" style={{ aspectRatio: `${summary.width}/${summary.height}` }}>
                <img src={`/api/jobs/${job.id}/pages/${summary.number}/original`} alt={`原始 PDF 第 ${summary.number} 页`} />
                {!summary.excluded && editorMode !== 'source' && blocks.flatMap((block, blockIndex) => block.sources
                  .filter(source => source.page === summary.number).map(({ bbox }, index) =>
                    <button key={`${block.id}-${index}`} type="button" aria-label={`定位内容块 ${blockIndex + 1}`}
                      aria-pressed={selected === block.id}
                      className={`source-region ${selected === block.id ? 'region' : ''}`}
                      onClick={() => {
                        if (!selectPreviewBlock(block.id, false)) return
                        document.querySelector<HTMLIFrameElement>('.ebook-reader')?.contentDocument
                          ?.getElementById(block.id)?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
                      }}
                      style={regionStyle(bbox, summary)} />))}
              </div>
              </div>
            </div>
          </section>
          <section className="panel inspect-panel" aria-label="电子书对照">
            <div className="panel-header"><div><BookOpen size={17} /><h2>电子书 · 第 {summary.number} 页</h2></div>
              <div className="panel-actions">
              {!summary.excluded && inPreview && <button type="button" className="button secondary page-include"
                disabled={busy || !pageReady || hasDraft || summary.fallback}
                onClick={() => void act('review', { revision, page: pageNumber, use_source_image: true })}>
                <ShieldCheck size={15} />用原图保留此页</button>}
              <button type="button" className="button secondary page-include" disabled={busy || hasDraft ||
                (!summary.excluded && retainedPages <= 1)} onClick={() => {
                  if (!summary.excluded && !window.confirm(`将第 ${summary.number} 页从电子书中删除？原 PDF 页仍保留。`)) return
                  void act('review', { revision, page: summary.number, excluded: !summary.excluded })
                }}>{summary.excluded ? '恢复此页' : '删除此页'}</button>
              </div>
            </div>
            <div className="panel-body">
            {summary.excluded && <div className="page-paper deleted-page">此页已从电子书删除。恢复后可继续编辑。
              {historyAt()}</div>}
            {!summary.excluded && editorMode === 'preview' && <div className="page-paper ebook-preview">
              {epub ? <EbookPreview source={epub} job={job.id} fontSize={fontSize} page={summary.number}
                onSelect={selectPreviewBlock} selected={selected} draft={correction} correctedBlocks={correctedBlocks} busy={busy}
                outlineTarget={outlineTarget} onOutlineJump={() => setOutlineTarget('')}
                onDismiss={() => { if (selected && !correctionDirty && !busy) clearPreviewSelection() }}
                onEdit={(block, text) => setCorrection(draft => draft?.block === block ? { ...draft, text } : draft)}
                reviewControls={selectedBlock && <aside aria-label="当前内容块审核">
                  {correction?.block === selectedBlock.id ? textCorrection(correction, previewActions) :
                    <div className="move-controls">{previewActions}</div>}
                  {historyAt('review', selectedBlock.id)}
                  {(error || job.error) && <p className="error" role="alert">{error || job.error}</p>}
                </aside>} /> :
                <p className="muted reader-loading" role="status">{loadError || '正在加载 EPUB 预览…'}</p>}
              {epub && loadError && <p className="error" role="alert">{loadError}</p>}
              {historyAt('review')}
              {historyAt('page')}
            </div>}
            {!summary.excluded && editorMode === 'source' && <div className="page-paper source-code">
              {sourceDraft?.page === summary.number ? <form className="source-editor" onSubmit={event => {
                event.preventDefault()
                void act('review', { revision, page: summary.number, page_source: sourceDraft.text })
              }}>
                <label>第 {summary.number} 页 XHTML<textarea value={sourceDraft.text} spellCheck={false} rows={20}
                  onChange={event => setSourceDraft({ ...sourceDraft, text: event.currentTarget.value })} /></label>
                <p className="muted">可编辑文字和内联样式，例如 <code>style="text-align:center"</code>。</p>
                {(error || job.error) && <p className="error" role="alert">{error || job.error}</p>}
                <div className="move-controls">
                  <button type="button" className="button secondary" disabled={busy} onClick={() => setSourceDraft(null)}>取消编辑</button>
                  <button type="submit" className="button primary" disabled={busy || !sourceDraft.text.trim()}>保存源码</button>
                </div>
              </form> : epub ? <>
                <button className="button secondary" disabled={busy || hasDraft || epub.revision !== revision} onClick={() => {
                  setSourceDraft({ page: summary.number, revision, text: epub.xhtml })
                }}>编辑源码</button>
                <pre aria-label="EPUB XHTML 源码"><code>{epub.xhtml}</code></pre>
              </> :
                <p className="muted" role="status">{loadError || '正在加载 XHTML 源码…'}</p>}
              {historyAt('source')}
              {historyAt('page')}
            </div>}
            </div>
          </section>
          </div>
          {!summary.excluded && inPreview && job.status === 'ready' && <div className="review-footer">
              <a href={`/api/jobs/${job.id}/download/epubcheck.txt`} className="report-link">
                <CheckCircle2 size={16} />EPUBCheck 报告</a>
          </div>}
          </>}
          </PageContent>)}
          {!book && <p role="status">正在加载电子书…</p>}
        </>}
        {!revision && !busy && <section className="empty-stage compact"><FileText size={28} />
          <p>解析完成后可以逐页对照 PDF 来源。</p></section>}
      </section>}
    </main>
    {!settingsPage && <UploadForm dialog={dialog} available={availableModes} limits={systemLimits}
      onCreate={newJob => selectJob(newJob.id, newJob)} />}
  </div>
}

createRoot(document.getElementById('root')!).render(new URLSearchParams(location.search).has('shelf') ? <Bookshelf /> : <App />)
