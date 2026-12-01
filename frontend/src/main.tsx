import { type FormEvent, type ReactNode, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, BookOpen, CheckCircle2, ChevronLeft, ChevronRight,
  Download, FileText, FileUp, Library, ListTree, Plus, ScanLine, ShieldCheck, Upload, X } from 'lucide-react'
import './styles.css'

type Job = {
  id: string; title: string; parser: string; status: string; action: string; pages: number | null;
  error: string | null; revision: string | null; downloads: string[];
}
type Source = { page: number; bbox: [number, number, number, number] }
type Block = { id: string; kind: string; text: string | null; cells: string[][] | null;
  sources: Source[]; asset: { sha256: string; media_type: string } | null; reason: string | null }
type Page = { number: number; width: number; height: number; blocks: Block[];
  proposals: { engine: string; kind: string; text: string; source: Source }[] }
type Book = { revision: string; pages: { number: number; fallback: boolean }[];
  outline: { title: string; level: number; source: Source; target: string }[] }

const statuses: Record<string, string> = {
  queued: '排队中', running: '处理中', review: '待复核', ready: '已导出', failed: '处理失败',
}
const kinds: Record<string, string> = {
  heading: '标题', text: '正文', formula: '公式', table: '表格', image: '图片', vector: '矢量图', page: '整页原图',
}
const labels: Record<string, string> = {
  'book.epub': '下载 EPUB3', 'book.azw3': '下载 Kindle AZW3', 'epubcheck.txt': '校验报告',
}
const actionNames: Record<string, string> = { prepare: '解析', review: '保存复核', export: '导出' }

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers)
  if (options?.method && options.method !== 'GET') headers.set('X-BookForge-Client', 'local')
  const response = await fetch('/api' + path, { ...options, headers })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : '操作失败，请检查输入或稍后重试。')
  }
  return response.json() as Promise<T>
}

function post<T>(path: string, data?: object) {
  return api<T>(path, { method: 'POST', body: data ? JSON.stringify(data) : undefined,
    headers: data ? { 'Content-Type': 'application/json' } : undefined })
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

function UploadForm({ dialog, onCreate, mineru }: {
  dialog: React.RefObject<HTMLDialogElement | null>; onCreate: (job: Job) => void; mineru: boolean
}) {
  const [file, setFile] = useState<File | null>(null)
  const [parser, setParser] = useState('native')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) { setError('请选择一个 PDF 文件。'); return }
    const element = event.currentTarget
    const form = new FormData(element)
    form.set('pdf_file', file)
    setBusy(true)
    setError('')
    try {
      const job = await api<Job>('/jobs', { method: 'POST', body: form })
      onCreate(job)
      element.reset()
      setFile(null)
      setParser('native')
      dialog.current?.close()
    } catch (problem) { setError((problem as Error).message) }
    finally { setBusy(false) }
  }
  return <dialog ref={dialog} className="upload-dialog" onCancel={event => { if (busy) event.preventDefault() }}>
    <form onSubmit={submit}>
      <div className="dialog-heading"><div><h2>新建转换</h2><p>选择本地 PDF，生成可以逐页复核的版本。</p></div>
        <IconButton label="关闭" onClick={() => dialog.current?.close()} disabled={busy}><X size={19} /></IconButton>
      </div>
      <label className="drop-zone" onDragOver={event => event.preventDefault()}
        onDrop={event => { event.preventDefault(); setFile(event.dataTransfer.files[0] ?? null) }}>
        <FileUp size={27} aria-hidden />
        <strong>{file?.name ?? '选择 PDF，或拖到此处'}</strong>
        <span>单个文件最大 128 MiB</span>
        <input type="file" accept=".pdf,application/pdf" aria-label="PDF 文件"
          onChange={event => setFile(event.currentTarget.files?.[0] ?? null)} />
      </label>
      <div className="field-pair">
        <label>书名<input name="title" maxLength={300} placeholder="留空使用文件名" /></label>
        <label>主要语言<select name="language"><option value="en">英语</option><option value="zh-Hans">简体中文</option>
          <option value="zh-Hant">繁体中文</option><option value="ja">日语</option><option value="de">德语</option>
          <option value="fr">法语</option><option value="es">西班牙语</option></select></label>
      </div>
      <label>内容使用依据<input name="rights" required maxLength={500} placeholder="例如：本人原创，或采用 CC BY 4.0 授权" /></label>
      <label>文档解析<select name="parser" value={parser} onChange={event => setParser(event.target.value)}>
        <option value="native">原生 PDF 提取</option><option value="mineru">MinerU</option>
        <option value="marker">Marker 结果导入</option><option value="paddleocr">PaddleOCR 结果导入</option>
      </select></label>
      {parser !== 'native' && <label>{parser === 'mineru' && mineru ? '模型结果（选填）' : '模型结果文件'}
        <input name="parser_file" type="file" accept={parser === 'mineru' ? '.json,.zip' : '.json'}
          required={parser !== 'mineru' || !mineru} /></label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions"><button type="button" className="button secondary" disabled={busy}
        onClick={() => dialog.current?.close()}>取消</button>
        <button type="submit" className="button primary" disabled={busy}><Upload size={16} />
          {busy ? '正在上传…' : '开始解析'}</button></div>
    </form>
  </dialog>
}

function App() {
  const dialog = useRef<HTMLDialogElement>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [active, setActive] = useState(() => new URLSearchParams(location.search).get('job') ?? '')
  const [book, setBook] = useState<Book | null>(null)
  const [page, setPage] = useState<Page | null>(null)
  const [pageNumber, setPageNumber] = useState(1)
  const [selected, setSelected] = useState('')
  const [order, setOrder] = useState<string[] | null>(null)
  const [view, setView] = useState<'blocks' | 'contents' | 'candidates'>('blocks')
  const [error, setError] = useState('')
  const [online, setOnline] = useState(false)
  const [mineru, setMineru] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)
  const job = jobs.find(item => item.id === active)
  const revision = job?.revision
  const busy = actionBusy || job?.status === 'queued' || job?.status === 'running'

  useEffect(() => {
    const control = new AbortController()
    async function poll() {
      try {
        setJobs(await api<Job[]>('/jobs', { signal: control.signal }))
        setOnline(true)
      } catch { if (!control.signal.aborted) setOnline(false) }
    }
    void poll()
    api<{ mineru_local: boolean }>('/health', { signal: control.signal })
      .then(result => setMineru(result.mineru_local)).catch(() => {})
    const timer = window.setInterval(poll, 1500)
    return () => { control.abort(); window.clearInterval(timer) }
  }, [])

  useEffect(() => {
    if (!active || !revision) return
    const control = new AbortController()
    api<Book>(`/jobs/${active}/book`, { signal: control.signal })
      .then(setBook).catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [active, revision])

  useEffect(() => {
    if (!active || !revision) return
    const control = new AbortController()
    api<Page>(`/jobs/${active}/pages/${pageNumber}`, { signal: control.signal })
      .then(result => { setPage(result); setOrder(null) })
      .catch(problem => { if (!control.signal.aborted) setError(problem.message) })
    return () => control.abort()
  }, [active, revision, pageNumber])

  function selectJob(identifier: string) {
    const url = new URL(location.href)
    if (identifier) url.searchParams.set('job', identifier)
    else url.searchParams.delete('job')
    history.replaceState({}, '', url)
    setActive(identifier)
    setPageNumber(1)
    setBook(null)
    setPage(null)
    setOrder(null)
    setSelected('')
    setError('')
  }

  function goTo(number: number, target = '') {
    if (number !== pageNumber) setPage(null)
    setPageNumber(number)
    setSelected(target)
    setOrder(null)
  }

  async function act(action: string, data?: object) {
    if (!job) return
    setActionBusy(true)
    setError('')
    try {
      const updated = await post<Job>(`/jobs/${job.id}/${action}`, data)
      setJobs(items => items.map(item => item.id === updated.id ? updated : item))
    } catch (problem) { setError((problem as Error).message) }
    finally { setActionBusy(false) }
  }

  const blocks = order && page ? order.map(id => page.blocks.find(block => block.id === id)!) : page?.blocks ?? []
  const focused = blocks.find(block => block.id === selected)
  const bounds = focused?.sources.filter(source => source.page === page?.number).map(source => source.bbox) ?? []
  function move(index: number, direction: number) {
    const next = blocks.map(block => block.id)
    const target = index + direction
    const [item] = next.splice(index, 1)
    next.splice(target, 0, item)
    setOrder(next)
    setSelected(item)
  }

  return <div className="workbench">
    <header className="topbar">
      <a className="brand" href="/" aria-label="BookForge 首页"><span className="brand-icon"><BookOpen size={21} /></span>
        <span>BookForge <span className="brand-ai">AI</span></span></a>
      <span className="app-label">电子书工作台</span>
      <div className="top-actions"><span className={`connection ${online ? '' : 'offline'}`} role="status"><i />
        {online ? '本地服务在线' : '正在连接本地服务'}</span>
        <button className="button primary" type="button" onClick={() => dialog.current?.showModal()}>
          <Plus size={17} />新建转换</button></div>
    </header>

    <main className="layout">
      <aside className="sidebar" aria-label="转换作业">
        <div className="sidebar-title"><Library size={18} /><h2>转换作业</h2><span>{jobs.length}</span></div>
        {jobs.length === 0 && <p className="sidebar-empty">上传 PDF 后，作业会显示在这里。</p>}
        <div className="job-list">{jobs.map(item => <button type="button" key={item.id}
          aria-current={active === item.id ? 'true' : undefined}
          className={`job-item ${active === item.id ? 'job-active' : ''}`} onClick={() => selectJob(item.id)}>
          <FileText size={18} aria-hidden /><span><strong>{item.title}</strong>
            <small>{item.pages ? `${item.pages} 页 · ` : ''}{item.parser === 'native' ? '原生提取' : item.parser}</small></span>
          <Status value={item.status} />
        </button>)}</div>
      </aside>

      {!job ? <section className="empty-stage">
        <div className="empty-symbol"><BookOpen size={39} strokeWidth={1.45} /><span><ScanLine size={19} /></span></div>
        <h1>从 PDF 制作电子书</h1><p>逐页核对内容与原文位置，再导出 EPUB3 或通过 USB 导入 Kindle 的 AZW3。</p>
        <button className="button primary" type="button" onClick={() => dialog.current?.showModal()}>
          <Plus size={18} />新建转换</button>
      </section> : <section className="main-stage">
        <div className="job-heading">
          <div className="job-name"><button className="mobile-back icon-button" onClick={() => selectJob('')}
            aria-label="返回作业列表"><ArrowLeft size={17} /></button><div><h1 title={job.title}>{job.title}</h1>
            <div className="job-meta"><Status value={job.status} />
              {job.pages && <span>{job.pages} 页</span>}{book && <span>版本 {book.revision.slice(0, 8)}</span>}</div></div></div>
          <div className="job-actions">
            {job.status === 'failed' && <button className="button secondary" onClick={() => void act('retry')}>重试</button>}
            {revision && job.status !== 'ready' && <button className="button primary"
              disabled={busy || !!order} onClick={() => void act('export', { revision, kindle: true })}>
              <Download size={16} />导出 EPUB 与 AZW3</button>}
            {job.downloads.filter(name => name === 'book.epub' || name === 'book.azw3').map(name =>
              <a key={name} className={`button ${name === 'book.epub' ? 'secondary' : 'primary'}`}
                href={`/api/jobs/${job.id}/download/${name}`}><Download size={16} />{labels[name]}</a>)}
          </div>
        </div>
        {(job.error || error) && <div className="notice-error" role="alert">{error || job.error}</div>}
        {busy && <div className="ongoing" role="status">{actionNames[job.action] ?? '处理'}正在进行，进度会自动更新。</div>}
        {revision && <div className="review-grid">
          <section className="panel source-panel" aria-label="原文预览">
            <div className="panel-header"><div><FileText size={17} /><h2>原文预览</h2></div>
              <div className="page-nav"><IconButton label="上一页" disabled={pageNumber <= 1}
                onClick={() => goTo(pageNumber - 1)}><ChevronLeft size={18} /></IconButton>
                <span>{pageNumber} / {job.pages ?? '—'}</span><IconButton label="下一页" disabled={pageNumber >= (job.pages ?? 1)}
                  onClick={() => goTo(pageNumber + 1)}><ChevronRight size={18} /></IconButton></div>
            </div>
            <div className="preview">
              {page ? <div className="sheet" style={{ aspectRatio: `${page.width}/${page.height}` }}>
                <img src={`/api/jobs/${job.id}/pages/${page.number}/original`} alt={`原始 PDF 第 ${page.number} 页`} />
                {bounds.map(([x0, y0, x1, y1], index) => <span key={index} className="region" aria-hidden
                  style={{ left: `${x0 / page.width * 100}%`, top: `${y0 / page.height * 100}%`,
                    width: `${(x1 - x0) / page.width * 100}%`, height: `${(y1 - y0) / page.height * 100}%` }} />)}
              </div> : <p role="status">正在加载页面…</p>}
            </div>
          </section>
          <section className="panel inspect-panel" aria-label="内容复核">
            <div className="panel-header"><div><ScanLine size={17} /><h2>内容复核</h2></div>
              {page?.blocks.some(block => block.kind === 'page') && <span className="subtle-status">整页保留</span>}</div>
            <nav className="tabs" aria-label="复核视图">
              {([['blocks', '内容块'], ['contents', '目录'], ['candidates', '解析候选']] as const).map(([key, name]) =>
                <button key={key} className={view === key ? 'tab-selected' : ''} type="button"
                  onClick={() => setView(key)} aria-pressed={view === key}>{name}</button>)}
            </nav>
            <div className="inspect-content">
              {view === 'contents' && (book?.outline.length ? <ul className="outline">{book.outline.map((entry, i) =>
                <li key={i} style={{ paddingInlineStart: Math.min(entry.level - 1, 4) * 12 }}>
                  <button type="button" onClick={() => { goTo(entry.source.page, entry.target); setView('blocks') }}>
                    <ListTree size={15} /><span>{entry.title}</span><small>{entry.source.page}</small></button></li>)}</ul>
                : <p className="muted">本书没有可提取的目录。</p>)}
              {view === 'candidates' && (page?.proposals.length ? page.proposals.map((item, i) =>
                <article className="candidate" key={i}><small>{item.engine} · {kinds[item.kind] ?? item.kind}</small>
                  {item.text && <p>{item.text}</p>}</article>) : <p className="muted">此页没有附带模型候选。</p>)}
              {view === 'blocks' && <>
                {blocks.map((block, index) => <article key={block.id} className={`block ${selected === block.id ? 'block-selected' : ''}`}>
                  <button type="button" className="block-select" aria-pressed={selected === block.id}
                    onClick={() => setSelected(block.id)}><span>{kinds[block.kind] ?? block.kind}</span>
                    <small>{block.sources[0].page} 页 · {index + 1}</small></button>
                  {block.text && <p>{block.text}</p>}{block.cells && <table><tbody>{block.cells.map((row, i) =>
                    <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody></table>}
                  {block.asset && <p className="muted">{block.kind === 'page' ? '保留原始页图' : '保留来源图像'}</p>}
                  {blocks.length > 1 && selected === block.id && <div className="move-controls">
                    <IconButton label="上移内容块" disabled={busy || index === 0} onClick={() => move(index, -1)}><ArrowUp size={16} /></IconButton>
                    <IconButton label="下移内容块" disabled={busy || index + 1 === blocks.length} onClick={() => move(index, 1)}><ArrowDown size={16} /></IconButton>
                  </div>}
                </article>)}
                {!page && <p className="muted">页面加载中。</p>}
              </>}
            </div>
            {view === 'blocks' && page && <div className="review-footer">
              {order ? <><button className="button secondary" disabled={busy} onClick={() => setOrder(null)}>取消调整</button>
                <button className="button primary" disabled={busy} onClick={() => void act('review',
                  { revision, page: pageNumber, order })}>保存顺序 <ArrowRight size={15} /></button></>
                : <button className="button secondary" disabled={busy || blocks.some(block => block.kind === 'page')}
                  onClick={() => void act('review', { revision, page: pageNumber, use_source_image: true })}>
                  <ShieldCheck size={17} />用原图保留此页</button>}
              {job.status === 'ready' && <a href={`/api/jobs/${job.id}/download/epubcheck.txt`} className="report-link">
                <CheckCircle2 size={16} />EPUBCheck 报告</a>}
            </div>}
          </section>
        </div>}
        {!revision && !busy && <section className="empty-stage compact"><FileText size={28} />
          <p>解析完成后可以逐页对照 PDF 来源。</p></section>}
      </section>}
    </main>
    <UploadForm dialog={dialog} mineru={mineru} onCreate={newJob => {
      setJobs(previous => [newJob, ...previous.filter(item => item.id !== newJob.id)])
      selectJob(newJob.id)
    }} />
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
