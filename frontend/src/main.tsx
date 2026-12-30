import { type FormEvent, type ReactNode, useCallback, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { createRoot } from 'react-dom/client'
import { ArrowLeft, BookOpen, CheckCircle2, ChevronLeft, ChevronRight,
  Clock3, Download, FileText, Library, Link2, ListTree, PanelLeft, Plus, ScanLine, ShieldCheck, SlidersHorizontal, Trash2, X } from 'lucide-react'
import { KindleTransfer } from './KindleTransfer'
import { EpubConverter, converterUrl } from './EpubConverter'
import { Bookshelf } from './Bookshelf'
import { ScanModeField, UploadForm } from './UploadForm'
import { ProjectDownload } from './ProjectDownload'
import { ReviewNavigation } from './ReviewNavigation'
import { TaskProgress } from './TaskProgress'
import { ReviewData } from './ReviewData'
import { pageRegions, type Region, type EditorMode } from './regions'
import { SourcePanel } from './SourcePanel'
import { pageGap, useReviewPages, type PageViews, type Zoom } from './useReviewPages'
import { revealRegion, type Page, type PageSummary, type Block, type Book } from './review'
import './styles.css'
import './review.css'
import './upload.css'

export type Job = {
  id: string; title: string; author?: string; parser: string; status: string; action: string; pages: number | null;
  error: string | null; revision: string | null; downloads: string[];
  page_ranges?: [number, number][] | null;
  scan_mode?: ScanMode | null; scan_progress?: { completed: number; total: number; remaining_seconds?: number | null };
  task_progress?: { stage: string; elapsed_seconds?: number; batch?: ScanBatch; batches?: ScanBatch[]
    queued_seconds?: number; earlier_jobs?: number; running_jobs?: number; pending_dispatch?: boolean };
}
type ScanBatch = { first: number; last: number; extracted?: number; gpu?: string; stage?: string }
export type ScanMode = 'basic' | 'advanced'
export type ScanModes = Record<ScanMode, boolean>
type ProjectPage = { jobs: Job[]; total: number; page: number;
  stats: { total: number; processing: number; review: number } }
type EpubSource = { revision: string; xhtml: string; css: string }
type SettingsField = { title: string; description: string; group: string } & (
  { type: 'integer' | 'number'; unit: '%' | '行' | 'em' | '倍' | '页' | '秒' | 'MiB' | '字符'; minimum: number; maximum?: number } |
  { type: 'string'; enum: string[]; labels: Record<string, string> })
type SettingsValues = Record<string, number | string>
type SettingsConfig = { values: SettingsValues; defaults: SettingsValues; fields: Record<string, SettingsField> }
type SettingsSection = 'system' | 'layout'
type Change = { id: string; page: number; block: string | null; mode: string; title: string; content: string; previous: string; created_at: number }
type ReviewHistory = { revision: string; changes: Change[] }
type TextDraft = { block: string; text: string; original: string; revision: string }

const statuses: Record<string, string> = {
  queued: '排队中', running: '处理中', review: '待复核', ready: '已导出', failed: '处理失败',
}
const labels: Record<string, string> = {
  'book.epub': '下载 EPUB3', 'book.azw3': '下载 Kindle AZW3', 'epubcheck.txt': '校验报告',
}
const parserNames: Record<string, string> = { ocr: '扫描版 OCR' }
const scanModeNames: Record<ScanMode, string> = { advanced: 'Advanced（GPU）', basic: 'Basic（CPU）' }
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
    <div className="project-heading">
      <div><h1 id="project-title">电子书项目</h1>
        <p>从 PDF 开始，复核内容并生成可阅读的电子书。</p></div>
      <a className="button secondary" href={converterUrl}><BookOpen size={17}/>EPUB 转 AZW3</a>
    </div>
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
[data-review-linked] { outline: 2px solid #5d8d7c; background: #f0f7f3; }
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

function EbookPreview({ active, source, job, fontSize, page, onSelect, onDismiss, selected, correctedBlocks, reviewControls, draft, onEdit, busy,
  outlineTarget, onOutlineJump, hovered, onHover }: {
  hovered: string; onHover: (id: string) => void
  active: boolean; source: EpubSource; job: string; fontSize: number; page: number;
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
  const hoverBlock = useEffectEvent(onHover)
  useLayoutEffect(() => {
    const block = hovered && frameDocument?.getElementById(hovered)
    if (!block) return
    block.dataset.reviewLinked = ''
    return () => { delete block.dataset.reviewLinked }
  }, [frameDocument, hovered, bodyVersion])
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
      revealRegion(block)
      finishOutlineJump()
    })
    return () => cancelAnimationFrame(frame)
  }, [frameDocument, outlineTarget, bodyVersion])

  useLayoutEffect(() => {
    if (!frameDocument || !active) return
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
      if (!(event.target as Element | null)?.closest?.('.source-panel, .editor-toolbar, .review-navigation, dialog')) dismissSelection()
    }
    const pointAt = (event: PointerEvent) => {
      if (event.pointerType === 'mouse') hoverBlock(closestBlock(event.target)?.id ?? '')
    }
    const leave = () => hoverBlock('')
    frameDocument.addEventListener('pointerover', pointAt)
    frameDocument.addEventListener('pointerleave', leave)
    frameDocument.addEventListener('click', click)
    frameDocument.addEventListener('keydown', keydown)
    document.addEventListener('click', outsideClick)
    document.addEventListener('keydown', dismissOnEscape)
    return () => {
      frameDocument.removeEventListener('pointerover', pointAt)
      frameDocument.removeEventListener('pointerleave', leave)
      frameDocument.removeEventListener('click', click)
      frameDocument.removeEventListener('keydown', keydown)
      document.removeEventListener('click', outsideClick)
      document.removeEventListener('keydown', dismissOnEscape)
      for (const block of blocks) {
        block.removeAttribute('tabindex')
        delete block.dataset.reviewBlock
      }
    }
  }, [frameDocument, selector, bodyVersion, active])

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
  return <><iframe className={active ? 'ebook-reader' : 'ebook-neighbor'} inert={!active} title={`EPUB 流式内容 · 第 ${page} 页`}
    sandbox="allow-same-origin" referrerPolicy="no-referrer" srcDoc={srcDoc} onLoad={event => {
      appliedSource.current = initialSource
      setFrameDocument(event.currentTarget.contentDocument)
    }} />
    {reviewHost && reviewControls && createPortal(reviewControls, reviewHost)}
  </>
}

type PagePreview = { source: EpubSource | null; error: string }

function PageContent({ pages, index, zoom, continuous, linked, onPage, job, revision, page, corrected,
  mode, issuesOnly, onEpubLoaded, children }: {
  pages: PageSummary[]; index: number; zoom: Zoom; continuous: boolean; linked: boolean; onPage: (n:number) => void
  page: Page | null; corrected: ReadonlySet<string>; mode: EditorMode; issuesOnly: boolean
  job: string; revision: string; onEpubLoaded: (source: EpubSource) => void
  children: (epub: EpubSource | null, error: string, regions: Region[], views: PageViews,
    previews: Map<number, PagePreview>) => ReactNode
}) {
  const summary = pages[index]
  const views = useReviewPages(pages, index, zoom, continuous, mode === 'preview', linked, onPage)
  const [loaded, setLoaded] = useState(() => new Map<number, PagePreview>())
  const neighbors = continuous && mode === 'preview'
  const finishLoad = useEffectEvent(onEpubLoaded)
  useEffect(() => {
    const nearby = neighbors ? [pages[index], pages[index+1], pages[index-1]] : [pages[index]]
    const wanted = nearby.filter(item => item && !item.excluded).map(item => item.number)
    const control = new AbortController()
    // Keep the live frame through a save. Drop distant documents and only
    // promote a neighbor if it belongs to the same revision.
    setLoaded(previous => new Map([...previous].filter(([number, result]) =>
      wanted.includes(number) && (number === summary.number || result.source?.revision === revision))))
    for (const number of wanted) {
      if (loaded.get(number)?.source?.revision === revision) continue
      const store = (result: PagePreview) => {
        if (control.signal.aborted) return
        setLoaded(previous => new Map(previous).set(number, result))
        if (number === summary.number && result.source) finishLoad(result.source)
      }
      api<EpubSource>(`/jobs/${job}/pages/${number}/epub-source`, { signal: control.signal })
        .then(source => store({source, error:''}))
        .catch(problem => store({source:null, error:problem.message}))
    }
    return () => control.abort()
  }, [pages, index, neighbors, job, revision])

  const result = summary.excluded ? null : loaded.get(summary.number)
  const epub = result?.source ?? null
  const current = epub?.revision === revision ? epub : null
  const regions = useMemo(() => page ? pageRegions(page, current?.xhtml ?? '', corrected, mode, issuesOnly) : [],
    [page, current, corrected, mode, issuesOnly])
  return <div className="comparison-page" id={`compare-page-${summary.number}`}>
    {children(mode === 'preview' ? epub : current, result?.error ?? '', regions, views, loaded)}
  </div>
}

function PreviewStack({ view, previews, onPage, children }: {
  view: PageViews['preview']; previews: Map<number, PagePreview>; onPage: (number:number) => void
  children: (item: PageSummary, active: boolean, result?: PagePreview) => ReactNode
}) {
  const {stack, sheet, visible, size} = view
  if (!stack) return null
  return <div className="ebook-stack" style={{height:stack.height}}>
    {visible.map(item => {
      const {number, excluded} = item.page
      const active = item === sheet
      return <div key={number} data-page={number} aria-current={active ? 'page' : undefined}
        className={`page-paper ${excluded ? 'deleted-page' : 'ebook-preview'}`}
        style={{top:item.top, minHeight:size.height}}
        onClick={active ? undefined : () => onPage(number)}>
        {item.index > 0 && <span className="source-page-number" style={{height:pageGap}} aria-hidden>第 {number} 页</span>}
        {children(item.page, active, previews.get(number))}
      </div>
    })}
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

function ExportDialog({job, disabled, onExport}: {
  job: Job; disabled: boolean; onExport: (author: string) => Promise<boolean | undefined>
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const published = job.downloads.filter(name => name === 'book.epub' || name === 'book.azw3')
  const [error, setError] = useState(false)
  return <>
    <button className="button primary export-trigger" type="button" aria-haspopup="dialog" onClick={() => {
      setError(false)
      dialog.current?.showModal()
    }}><Download size={16}/>{published.length ? '下载与导出' : '导出电子书'}</button>
    <dialog className="upload-dialog export-dialog" ref={dialog} aria-labelledby="export-title">
      <div className="dialog-heading">
        <div><h2 id="export-title">导出电子书</h2><p>{job.title}</p></div>
        <IconButton label="关闭导出" onClick={() => dialog.current?.close()}><X size={18}/></IconButton>
      </div>
      {published.length > 0 && <div className="published-files">
        {published.map(name => <a key={name} className="button secondary"
          href={`/api/jobs/${job.id}/download/${name}`}><Download size={16}/>{labels[name]}</a>)}
        {published.includes('book.azw3') && <KindleTransfer base={'/api/jobs/' + job.id}/>}
        {job.downloads.includes('epubcheck.txt') && <a href={`/api/jobs/${job.id}/download/epubcheck.txt`} className="report-link">
          <CheckCircle2 size={16}/>EPUBCheck 报告</a>}
      </div>}
      <form key={job.author} onSubmit={async event => {
        event.preventDefault()
        const author = String(new FormData(event.currentTarget).get('author') ?? '').trim()
        if (await onExport(author)) dialog.current?.close()
        else setError(true)
      }}>
        <label>书籍作者<input name="author" defaultValue={job.author ?? ''} maxLength={300}
          placeholder="按原书署名填写" disabled={disabled} /></label>
        {error && <p role="alert" className="error">提交失败，请关闭对话框查看错误信息。</p>}
        <button className="button primary" type="submit" disabled={disabled}><Download size={16}/>
          {job.status === 'ready' ? '重新导出' : '导出 EPUB 与 AZW3'}</button>
      </form>
    </dialog>
  </>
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
  const [uploadOpen, setUploadOpen] = useState(false)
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
  const [sidebarQuery] = useState(() => window.matchMedia('(max-width: 1120px)'))
  const [narrow, setNarrow] = useState(sidebarQuery.matches)
  const [navOpen, setNavOpen] = useState(!narrow)
  const closeNavigation = useCallback(() => setNavOpen(false), [])
  const [chapter, setChapter] = useState('')
  useEffect(() => {
    const resize = () => {
      setNarrow(sidebarQuery.matches)
      setNavOpen(!sidebarQuery.matches)
    }
    sidebarQuery.addEventListener('change', resize)
    return () => sidebarQuery.removeEventListener('change', resize)
  }, [sidebarQuery])
  const [outlineTarget, setOutlineTarget] = useState('')
  const [historyTarget, setHistoryTarget] = useState('')
  const [editorMode, setEditorMode] = useState<EditorMode>('preview')
  const [issuesOnly, setIssuesOnly] = useState(false)
  const [fontSize, setFontSize] = useState(13)
  const [zoom, setZoom] = useState<Zoom>('width')
  const [marks, setMarks] = useState(true)
  const [continuous, setContinuous] = useState(true)
  const [linked, setLinked] = useState(true)
  const [hovered, setHovered] = useState('')
  useEffect(() => { setHovered('') }, [active, pageNumber, editorMode, linked])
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
  const summary = book?.pages[pageIndex]
  const previousPage = pageIndex > 0 ? book?.pages[pageIndex - 1]?.number : undefined
  const nextPage = pageIndex >= 0 ? book?.pages[pageIndex + 1]?.number : undefined
  const page = pageResult?.job === active && pageResult.data.number === pageNumber
    ? pageResult.data : null
  const pageReady = !!page && pageResult?.revision === revision
  const busy = actionBusy || job?.status === 'queued' || job?.status === 'running'
  const availableModes = { basic: mineru, advanced: advancedAvailable }
  const inPreview = editorMode === 'preview'
  const dataView = editorMode === 'ocr' || editorMode === 'structure'
  const correctionDirty = !!correction && correction.text !== correction.original
  const hasDraft = !!sourceDraft || correctionDirty
  const multiPage = continuous && !hasDraft && !!book && book.pages.length > 1
  useEffect(() => {
    if (!hasDraft) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [hasDraft])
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
    setNavOpen(!narrow)
    setIssuesOnly(false)
    setContinuous(true)
    setChapter('')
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

  const goTo = useCallback((number: number, target = '', fromSource = false) => {
    if (hasDraft) return
    setChapter(target)
    if (!fromSource && number !== pageNumber && window.matchMedia('(max-width: 720px)').matches) window.scrollTo(0, 0)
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
  }, [hasDraft, pageNumber])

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
    if (block.kind === 'heading') setChapter(id)
    if (linked) {
      requestAnimationFrame(() => {
        if (editText) return locatePreviewSource(true)
        const target = document.querySelector<HTMLIFrameElement>('.ebook-reader')?.contentDocument?.getElementById(id)
        if (target) revealRegion(target)
      })
    }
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

  function locatePreviewSource(paneOnly = false) {
    const target = document.querySelector('.source-panel .source-region[aria-pressed="true"]')
    if (target) revealRegion(target, paneOnly)
  }

  function selectRegion(id: string, fromPdf: boolean) {
    setSelected(id)
    if (!linked) return
    if (!fromPdf) { requestAnimationFrame(() => locatePreviewSource()); return }
    const row = document.querySelector(`[data-region-id="${id}"]`)
    if (row) revealRegion(row)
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

  const navigateReview = useCallback((number: number, target?: string) => {
    if (hasDraft) return
    goTo(number, target)
    if (target) {
      setEditorMode('preview')
      setOutlineTarget(target)
    }
  }, [goTo, hasDraft])

  function followChapter(pane: HTMLDivElement) {
    const frame = pane.querySelector<HTMLIFrameElement>('.ebook-reader')
    if (!frame?.contentDocument || outlineTarget) return
    const headings = frame.contentDocument.querySelectorAll<HTMLElement>('h1[id],h2[id],h3[id],h4[id],h5[id],h6[id]')
    const limit = pane.getBoundingClientRect().top + pane.clientHeight * .35 - frame.getBoundingClientRect().top
    let current = ''
    for (const heading of headings) {
      if (heading.getBoundingClientRect().top <= limit) current = heading.id
    }
    setChapter(current)
  }

  const previewActions = selectedBlock && <>
    <button type="button" className="button secondary" onClick={() => locatePreviewSource()}>定位原文</button>
    {correctionActions(selectedBlock)}
    {correction?.block === selectedBlock.id &&
      <button type="button" className="button secondary" disabled={busy || correctionDirty || !pageReady}
        onMouseDown={event => event.preventDefault()}
        onClick={event => deleteSelectedLine(event.currentTarget)}>删除此行</button>}
    {noteIndex >= 0 &&
      <button type="button" className="button secondary" disabled={busy || correctionDirty || !pageReady}
        onClick={() => editSelectedNote('delete')}>删除此条注释</button>}
  </>

  return <div className={job && !settingsPage ? "workbench editor" : "workbench"}>
    <header className="topbar">
      <a className="brand" href="/" aria-label="BookForge 首页"><span className="brand-icon"><BookOpen size={21} /></span>
        <span>BookForge <span className="brand-ai">AI</span></span></a>
      {job && !settingsPage ? <div className="job-heading">
        <IconButton label="返回项目" disabled={hasDraft} onClick={() => selectJob('')}><ArrowLeft size={17}/></IconButton>
        <div className="job-name">
          <h1 title={job.title}>{job.title}</h1>
          <div className="job-meta">
            <Status value={job.status} />
            {job.page_ranges ? <span>转换范围 第 {pageRangeLabel(job.page_ranges)} 页</span> :
              job.pages && <span>{job.pages} 页</span>}
            {job.scan_mode && <span>{scanModeNames[job.scan_mode]}</span>}
            {book && <span>版本 {book.revision.slice(0, 8)}</span>}
          </div>
        </div>
      </div> : <span className="app-label">{settingsPage ? SETTINGS_LABELS[settingsPage] : '电子书项目'}</span>}
      <div className="top-actions"><span className={`connection ${online ? '' : 'offline'}`} role="status"><i />
        {online ? '本地服务在线' : '正在连接本地服务'}</span>
        {!settingsPage && <a className="button secondary shelf-trigger" href="/?shelf=1">
          <Library size={17} aria-hidden />书架</a>}
        {!settingsPage && <a className="button secondary settings-trigger" href={settingsUrl('system').href}
          target="_blank" rel="noopener" title="在新标签页打开设置"><SlidersHorizontal size={17} aria-hidden />设置</a>}
        {!settingsPage && job && revision && <ExportDialog key={job.id} job={job} disabled={busy || hasDraft}
          onExport={author => act('export', {revision, kindle: true, author})} />}
        {!settingsPage && !job && <button className="button primary" type="button" onClick={() => setUploadOpen(true)}>
          <Plus size={17} />新建项目</button>}</div>
    </header>

    <main className="layout">
      {settingsPage ? <SettingsPage key={settingsPage} section={settingsPage} onNavigate={navigateSettings}
        onSave={(section, values) => { if (section === 'system') setSystemLimits(values) }} /> :
      !job ? <ProjectDashboard openProject={project => selectJob(project.id, project)} /> : <section className="main-stage">
        {job.status === 'failed' && <div className="failed-actions">
          <button className="button secondary" onClick={() => void act('retry')}>重试</button>
          {!revision && (mineru || advancedAvailable) && <button className="button secondary" onClick={() => {
            setError('')
            setRescanOpen(true)
          }}>OCR 重新识别</button>}
        </div>}
        {rescanOpen && <RescanDialog available={availableModes} busy={busy} error={error} onClose={() => setRescanOpen(false)}
          onStart={mode => act('ocr', { mode })} />}
        {(job.error || error) && <div className="notice-error" role="alert">{error || job.error}</div>}
        {(job.status === 'queued' || job.status === 'running') && job.action !== 'review' && job.action !== 'undo' &&
          <div className={revision ? "ongoing" : "ongoing first-run"}>
            <TaskProgress job={job} />
            {job.parser === 'ocr' && job.action === 'prepare' && revision && <span>当前显示重新识别前的版本。</span>}
          </div>}
        {revision && <>
          <div className="editor-toolbar">
            <button type="button" className="nav-switch" aria-label="导航" aria-expanded={navOpen} disabled={!book}
              title={navOpen ? '收起目录与缩略图' : '展开目录与缩略图'} onClick={() => setNavOpen(!navOpen)}>
              <PanelLeft size={17}/>导航
            </button>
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
            {(inPreview || dataView) && <button type="button" className="link-switch" aria-label="联动定位" aria-pressed={linked}
              title={inPreview && multiPage ? '原文和 EPUB 双向同步滚动，悬停高亮，点击定位另一栏' : '悬停同步高亮，点击定位另一栏'} onClick={() => setLinked(!linked)}><Link2 size={15}/>联动定位</button>}
            <div className="page-tools">
              {inPreview && correctedBlocks.size > 0 && !page?.excluded && <span className="correction-key">已修正</span>}
              {(mineru || advancedAvailable) && <button type="button" disabled={busy || hasDraft}
                aria-label="OCR 重新识别" title="OCR 重新识别" onClick={() => { setError(''); setRescanOpen(true) }}>
                <ScanLine size={16}/><span>OCR 重新识别</span></button>}
              <button type="button" aria-label="修正记录" title="修正记录" disabled={hasDraft}
                onClick={() => setIndexOpen(true)}><Clock3 size={16}/><span>修正记录</span></button>
              <a href={settingsUrl('layout').href} target="_blank" rel="noopener" aria-label="排版设置" title="排版设置">
                <SlidersHorizontal size={16}/><span>排版设置</span></a>
            </div>
          </div>
          {indexOpen && <CorrectionIndex key={`${job.id}:${revision}`} job={job.id} revision={revision}
            onClose={() => setIndexOpen(false)} onSelect={goToChange} />}
          <div className="editor-workspace">
            {book && <ReviewNavigation key={job.id} book={book} page={page} job={job.id} number={pageNumber}
              open={navOpen} target={chapter} disabled={hasDraft} narrow={narrow} close={closeNavigation} onJump={navigateReview} />}
            {book && summary && <PageContent
              key={job.id} pages={book.pages} index={pageIndex} job={job.id} revision={revision}
              zoom={zoom} continuous={multiPage} linked={linked} onPage={number => goTo(number, '', true)}
              page={pageReady ? page : null} mode={editorMode} corrected={correctedBlocks} issuesOnly={issuesOnly}
              onEpubLoaded={finishPreviewSave}>
              {(epub, loadError, regions, views, previews) => <div className="review-grid">
                <SourcePanel pages={book.pages} index={pageIndex} onPage={number => goTo(number, '', true)}
                  view={views.original} continuous={multiPage} onContinuous={setContinuous}
                  dirty={hasDraft} job={job.id} regions={regions} selected={selected}
                  zoom={zoom} onZoom={setZoom} marks={marks} onMarks={setMarks} hovered={linked ? hovered : ''} onHover={setHovered}
                  onDismiss={() => { if (!hasDraft) clearPreviewSelection() }}
                  onSelect={(id, omitted) => {
                    if (dataView) selectRegion(id, true)
                    else if (!omitted) selectPreviewBlock(id, false)
                    else if (!hasDraft) { clearPreviewSelection(); setSelected(id) }
                  }} />
                <section className="panel inspect-panel" aria-label="电子书对照">
                  <div className="panel-header">
                    <h2 className="inspect-title" title="电子书"><BookOpen size={17}/><span className="sr-only">电子书 · 第 {summary.number} 页</span></h2>
                    <nav className="tabs editor-tabs" aria-label="编辑器视图">
                      {([['preview', 'EPUB 预览'], ['ocr','OCR 原文'], ['source', '源码'], ['structure','结构数据']] as const).map(([key, name]) =>
                        <button key={key} className={editorMode === key ? 'tab-selected' : ''} type="button"
                          onClick={() => {
                            if (key !== editorMode) {
                              document.querySelector('.inspect-panel .panel-body')?.scrollTo(0,0)
                              clearPreviewSelection()
                              setIssuesOnly(false)
                              setOutlineTarget('')
                            }
                            setEditorMode(key)
                          }} aria-pressed={editorMode === key}
                          disabled={key !== editorMode && hasDraft}>{name}</button>)}
                    </nav>
                    {editorMode === 'preview' && <div className="reader-toolbar">
                      <label>预览字号 <input aria-label="预览字号" type="range" min={10} max={30} value={fontSize}
                        onChange={event => setFontSize(Number(event.currentTarget.value))} /><output>{fontSize}</output></label>
                    </div>}
                  </div>
                  <div className={inPreview ? 'panel-body ebook-canvas' : 'panel-body'}
                    ref={inPreview ? views.preview.viewport : undefined} key={inPreview ? 'preview' : summary.number}
                    tabIndex={0} aria-label="电子书浏览区" onScroll={e => followChapter(e.currentTarget)}>
                    {dataView && (pageReady && page && (editorMode === 'ocr' || summary.excluded || epub) ?
                      <ReviewData key={editorMode} page={page} job={job.id} revision={revision} ocr={editorMode === 'ocr'}
                        regions={regions} issuesOnly={issuesOnly} filter={on => { setIssuesOnly(on); setSelected('') }}
                        hovered={linked ? hovered : ''} hover={setHovered} selected={selected} select={id => selectRegion(id, false)}/>
                      : <p className="muted" role="status">{loadError || '正在加载识别记录…'}</p>)}
                    {inPreview && <PreviewStack view={views.preview} previews={previews} onPage={number => goTo(number, '', true)}>
                      {(item, current, result) => item.excluded ? <>此页已从电子书删除。恢复后可继续编辑。
                        {current && historyAt()}</> : <>
                        {result?.source ? <EbookPreview active={current} source={result.source} job={job.id}
                          fontSize={fontSize} page={item.number}
                          onSelect={selectPreviewBlock} hovered={current && linked ? hovered : ''} onHover={setHovered}
                          selected={current ? selected : ''} draft={current ? correction : null} correctedBlocks={correctedBlocks} busy={busy}
                          outlineTarget={current && pageReady ? outlineTarget : ''} onOutlineJump={() => {
                            if (linked) locatePreviewSource(true)
                            setOutlineTarget('')
                          }}
                          onDismiss={() => { if (selected && !correctionDirty && !busy) clearPreviewSelection() }}
                          onEdit={(block, text) => setCorrection(draft => draft?.block === block ? { ...draft, text } : draft)}
                          reviewControls={current && selectedBlock && <aside aria-label="当前内容块审核">
                            {correction?.block === selectedBlock.id ? textCorrection(correction, previewActions) :
                              <div className="move-controls">{previewActions}</div>}
                            {historyAt('review', selectedBlock.id)}
                            {(error || job.error) && <p className="error" role="alert">{error || job.error}</p>}
                          </aside>} /> :
                          <p className="muted reader-loading" role="status">{result?.error || '正在加载 EPUB 预览…'}</p>}
                        {current && historyAt('review')}
                        {current && historyAt('page')}
                      </>}
                    </PreviewStack>}
                    {editorMode === 'source' && summary.excluded && <div className="page-paper deleted-page">此页已从电子书删除。恢复后可继续编辑。
                      {historyAt()}</div>}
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
                  {inPreview && views.preview.destination && <span className="source-destination">第 {views.preview.destination} 页</span>}
                  <div className="panel-actions">
                    {dataView ? <span>第 {summary.number} 页 · {editorMode === 'ocr' ? 'OCR 原文' : '页面结构'} · 只读</span> : <>
                    <span>{summary.excluded ? '已删除' : summary.fallback ? '整页原图' :
                      page && `${blocks.length} 个内容块${page.omissions?.length ? ' · ' + page.omissions.length + ' 处省略' : ''}`}</span>
                    {!summary.excluded && inPreview && <button type="button" className="button secondary page-include"
                      disabled={busy || !pageReady || hasDraft || summary.fallback}
                      onClick={() => void act('review', { revision, page: pageNumber, use_source_image: true })}>
                      <ShieldCheck size={15} />用原图保留此页</button>}
                    <button type="button" className="button secondary page-include" disabled={busy || hasDraft ||
                      (!summary.excluded && retainedPages <= 1)} onClick={() => {
                        if (!summary.excluded && !window.confirm(`将第 ${summary.number} 页从电子书中删除？原 PDF 页仍保留。`)) return
                        void act('review', { revision, page: summary.number, excluded: !summary.excluded })
                      }}>{summary.excluded ? '恢复此页' : '删除此页'}</button>
                    </>}
                  </div>
                </section>
              </div>}
            </PageContent>}
          </div>
          {!book && <p role="status">正在加载电子书…</p>}
        </>}
        {!revision && !busy && <section className="empty-stage compact"><FileText size={28} />
          <p>解析完成后可以逐页对照 PDF 来源。</p></section>}
      </section>}
    </main>
    {!settingsPage && uploadOpen && <UploadForm onClose={() => setUploadOpen(false)} available={availableModes} limits={systemLimits}
      onCreate={newJob => selectJob(newJob.id, newJob)} />}
  </div>
}

const route = new URLSearchParams(location.search)
createRoot(document.getElementById('root')!).render(
  route.has('shelf') ? <Bookshelf /> : route.get('tool') === 'epub-to-azw3' ? <EpubConverter /> : <App />)
