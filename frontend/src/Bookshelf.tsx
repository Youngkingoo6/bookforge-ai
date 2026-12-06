import {ChevronLeft, ChevronRight, Library, ListTree, BookOpen, Minus, Plus} from 'lucide-react'
import {useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {ProjectDownload} from './ProjectDownload'

type PublishedBook = {
  id: string; title: string; author: string; updated_at: number; downloads: string[]
}
type Outline = {title: string; page: number; target: string; level: number}
type Edition = {edition: string; pages: number[]; outline: Outline[]; css: string}
type Location = {index: number; start: number | 'last'; target?: string}
type Metrics = {stride: number; count: number}

const PAGE_SIZE = 12
const shelfUrl = '/?shelf=1'
const readerUrl = (id: string) => shelfUrl + '&book=' + encodeURIComponent(id)
const apiRoot = (id: string) => '/api/jobs/' + encodeURIComponent(id)

async function readJson<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {signal, cache: 'no-store'})
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(body?.detail ?? '无法读取已导出的书籍。')
  }
  return response.json()
}

function DownloadBook({book}: {book: PublishedBook}) {
  return <ProjectDownload id={book.id} title={book.title}
    format={book.downloads.includes('book.azw3') ? 'azw3' : 'epub'} />
}

function Cover({book}: {book: PublishedBook}) {
  const [missing, setMissing] = useState(false)
  return <div className="shelf-cover">
    {missing ? <div className="shelf-cover-placeholder"><BookOpen size={36} aria-hidden /></div> :
      <img loading="lazy" src={apiRoot(book.id) + '/reader/cover?v=' + book.updated_at} alt=""
        onError={() => setMissing(true)} />}
  </div>
}

function ShelfIndex() {
  const [result, setResult] = useState<{jobs: PublishedBook[]; total: number; page: number} | null>(null)
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  useEffect(() => {
    const request = new AbortController()
    readJson<{jobs: PublishedBook[]; total: number; page: number}>(
      `/api/jobs?status=ready&page=${page}&page_size=${PAGE_SIZE}`, request.signal)
      .then(setResult).catch(problem => { if (!request.signal.aborted) setError(problem.message) })
    return () => request.abort()
  }, [page])

  const books = result?.jobs.filter(job => job.downloads.includes('book.epub')) ?? []
  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / PAGE_SIZE))
  return <>
    <header className="shelf-top"><a className="brand" href="/"><BookOpen size={20} />BookForge</a>
      <h1>书架</h1><a className="button secondary" href="/">返回工作台</a></header>
    <main className="shelf-list">
      {error ? <p role="alert">{error}</p> : !result ? <p role="status">正在加载书架…</p> :
        books.length === 0 ? <p>导出 EPUB 后，书籍会显示在这里。</p> :
        <ul className="shelf-books">{books.map(book => <li key={book.id} className="shelf-card">
          <a className="shelf-book-link" href={readerUrl(book.id)} aria-label={`阅读 ${book.title}`}>
            <Cover key={book.updated_at} book={book} />
            <h2>{book.title}</h2>
          </a>
          {book.author && <p>{book.author}</p>}
          <div className="shelf-card-actions">
            <a className="button primary" href={readerUrl(book.id)} aria-label={`打开 ${book.title}`}>阅读</a>
            <DownloadBook book={book} />
          </div>
        </li>)}</ul>}
      {totalPages > 1 && result && <nav className="shelf-pagination" aria-label="书架分页">
        <button className="button secondary" disabled={result.page <= 1} onClick={() => setPage(result.page - 1)}>上一页</button>
        <span>{result.page} / {totalPages}</span>
        <button className="button secondary" disabled={result.page >= totalPages} onClick={() => setPage(result.page + 1)}>下一页</button>
      </nav>}
    </main>
  </>
}

const pagingCss = `
html, body { height: 100%; margin: 0; overflow: hidden; }
#reader-viewport { position:absolute; inset: 12px clamp(12px, 4vw, 40px); overflow:hidden; }
#reader-columns { width:100%; height:100%; column-count:1; column-gap:48px; column-fill:auto;
  overflow-wrap:anywhere; }
#reader-columns .page-layout { display:block; min-height:0; padding:0 .55em; }
#reader-columns [data-footer-start] { margin-top:.6em; padding-top:0; }
#reader-columns .survey-pair { display:block; }
#reader-columns .page-band { display:block; }
#reader-columns .page-band[data-align="center"] { text-align:center; }
#reader-columns .page-band[data-align="right"] { text-align:right; }
#reader-columns .concept-columns { display:grid; break-inside:avoid; }
#reader-columns [data-footer-start], #reader-columns .page-band:has(img.section-icon) { display:flex; break-inside:avoid; }
#reader-columns .with-picture > .picture-lane { width:auto!important; }
#reader-columns .page-item img { max-width:100%; max-height:82vh; object-fit:contain; }
#reader-columns figure, #reader-columns table { break-inside:avoid; }
#reader-columns h1 { break-after:avoid; }
#reader-columns p { orphans:2; widows:2; }
`

function iframeContent(xhtml: string, edition: Edition, id: string, font: number) {
  const original = new DOMParser().parseFromString(xhtml, 'text/html')
  const assets = `${apiRoot(id)}/reader/assets/`
  for (const image of original.querySelectorAll('img[src^="assets/"]')) {
    image.setAttribute('src', assets + image.getAttribute('src')!.slice(7) + '?edition=' + encodeURIComponent(edition.edition))
  }
  return `<!doctype html><html lang="zh-Hans" style="font-size:${font}px"><head><meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${location.origin}; style-src 'unsafe-inline'">
  <style>${edition.css}\n${pagingCss}</style></head><body><div id="reader-viewport">
  <main id="reader-columns">${original.body.innerHTML}</main></div></body></html>`
}

function initialLocation(id: string, edition: Edition): Location {
  try {
    const stored = JSON.parse(localStorage.getItem('bookforge-reading-' + id) ?? 'null')
    const index = stored?.edition === edition.edition ? edition.pages.indexOf(stored.page) : -1
    if (index >= 0 && Number.isInteger(stored.screen)) return {index, start: Math.max(0, stored.screen)}
  } catch { /* Reading is still available without browser storage. */ }
  return {index: 0, start: 0}
}

function Reader({book, edition}: {book: PublishedBook; edition: Edition}) {
  const [position, go] = useState(() => initialLocation(book.id, edition))
  const [font, setFont] = useState(17)
  const [page, setPage] = useState<{number: number; xhtml: string} | null>(null)
  const [failure, setFailure] = useState('')
  const [retry, setRetry] = useState(0)
  const [frame, setFrame] = useState<{document: Document; key: string} | null>(null)
  const [screen, setScreen] = useState({index: 0, count: 1})
  const [outlineOpen, showOutline] = useState(false)
  const outlineDialog = useRef<HTMLDialogElement>(null)
  const activeColumn = useRef(0)
  const metrics = useRef<Metrics>({stride: 0, count: 1})
  const number = edition.pages[position.index]
  const frameKey = `${position.index}:${number}:${retry}`
  const frameDocument = frame?.key === frameKey ? frame.document : null
  const documentReady = frameDocument !== null && page?.number === number

  useEffect(() => {
    const request = new AbortController()
    readJson<{xhtml: string}>(`${apiRoot(book.id)}/reader/pages/${number}?edition=${edition.edition}`, request.signal)
      .then(data => { setPage({number, xhtml: data.xhtml}); setFailure('') })
      .catch(problem => { if (!request.signal.aborted) setFailure(problem.message) })
    return () => request.abort()
  }, [book.id, edition.edition, number, retry])

  function place(view: HTMLElement, column: number) {
    const index = Math.max(0, Math.min(metrics.current.count - 1, column))
    view.scrollLeft = index * metrics.current.stride
    activeColumn.current = index
    setScreen({index, count: metrics.current.count})
    try {
      localStorage.setItem('bookforge-reading-' + book.id, JSON.stringify({edition: edition.edition, page: number, screen: index}))
    } catch { /* Reading is still available without browser storage. */ }
  }

  const resize = useEffectEvent((doc: Document, first: boolean) => {
    const view = doc.getElementById('reader-viewport')!
    const columns = doc.getElementById('reader-columns')!
    if (!view.clientWidth) return
    const gap = parseFloat(doc.defaultView!.getComputedStyle(columns).columnGap)
    const stride = view.clientWidth + gap
    const count = Math.max(1, Math.ceil((view.scrollWidth - view.clientWidth - 1) / stride) + 1)
    metrics.current = {stride, count}
    const target = first && position.target ? doc.getElementById(position.target) : null
    const column = target ? Math.floor((target.getBoundingClientRect().left - view.getBoundingClientRect().left + view.scrollLeft + 1) / stride)
      : !first ? activeColumn.current : position.start === 'last' ? count - 1 : position.start
    place(view, column)
  })

  useLayoutEffect(() => {
    if (!frameDocument) return
    const view = frameDocument.getElementById('reader-viewport')
    if (!view) return
    resize(frameDocument, true)
    const observer = new ResizeObserver(() => resize(frameDocument, false))
    observer.observe(view)
    return () => observer.disconnect()
  }, [frameDocument])

  useLayoutEffect(() => {
    if (!frameDocument) return
    frameDocument.documentElement.style.fontSize = `${font}px`
    resize(frameDocument, false)
  }, [frameDocument, font])

  function turn(direction: -1 | 1) {
    if (!documentReady) return
    const column = activeColumn.current + direction
    if (column >= 0 && column < metrics.current.count) {
      place(frameDocument.getElementById('reader-viewport')!, column)
      return
    }
    const index = position.index + direction
    if (edition.pages[index] !== undefined) {
      setFrame(null)
      setFailure('')
      go({index, start: direction === -1 ? 'last' : 0})
    }
  }

  const readerKey = useEffectEvent((event: KeyboardEvent) => {
    if (outlineOpen || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
    if (event.target instanceof HTMLElement && event.target.closest('input, textarea, select, [contenteditable], dialog')) return
    const direction = ['ArrowRight', 'PageDown'].includes(event.key) ? 1 :
      ['ArrowLeft', 'PageUp'].includes(event.key) ? -1 : 0
    if (direction) { event.preventDefault(); turn(direction) }
  })
  useEffect(() => {
    const listener = (event: KeyboardEvent) => readerKey(event)
    window.addEventListener('keydown', listener)
    frameDocument?.addEventListener('keydown', listener)
    return () => {
      window.removeEventListener('keydown', listener)
      frameDocument?.removeEventListener('keydown', listener)
    }
  }, [frameDocument])

  function jump(entry: Outline) {
    const index = edition.pages.indexOf(entry.page)
    if (index === position.index && frameDocument) {
      const target = frameDocument.getElementById(entry.target)
      const view = frameDocument.getElementById('reader-viewport')!
      const column = target ? Math.floor((target.getBoundingClientRect().left - view.getBoundingClientRect().left + view.scrollLeft + 1) / metrics.current.stride) : 0
      place(view, column)
    } else if (index >= 0) {
      setFrame(null)
      setFailure('')
      go({index, start: 0, target: entry.target})
    }
    outlineDialog.current?.close()
  }

  const initialFont = useRef(font)
  const content = useMemo(() => page ? iframeContent(page.xhtml, edition, book.id, initialFont.current) : "",
                          [page, edition, book.id])
  return <main className="shelf-reader">
    <header className="shelf-top reader-top">
      <a className="button secondary" href={shelfUrl}><Library size={16} aria-hidden />书架</a>
      <h1 title={book.title}>{book.title}</h1>
      <DownloadBook book={book} />
    </header>
    <div className="reader-paper">
      {!documentReady && <div className="reader-message" role={failure ? 'alert' : 'status'}>
        {failure || '正在载入阅读页…'}
        {failure && <button className="button secondary" type="button" onClick={() => {setFailure(''); setRetry(n => n + 1)}}>重试</button>}
      </div>}
      {page?.number === number && !failure &&
        <iframe key={frameKey} title={`阅读内容，原书第 ${number} 页`} sandbox="allow-same-origin"
          referrerPolicy="no-referrer" srcDoc={content}
          onLoad={event => {
            const doc = event.currentTarget.contentDocument
            if (doc?.getElementById('reader-viewport')) setFrame({document: doc, key: frameKey})
          }} />}
    </div>
    <footer className="reader-controls">
      <div className="reader-customize">
        <button className="button secondary" type="button" onClick={() => {showOutline(true); outlineDialog.current?.showModal()}}><ListTree size={16} aria-hidden />目录</button>
        <button className="button secondary" type="button" aria-label="减小字号" disabled={font <= 13} onClick={() => setFont(n => n - 1)}><Minus size={16} /></button>
        <button className="button secondary" type="button" aria-label="增大字号" disabled={font >= 29} onClick={() => setFont(n => n + 1)}><Plus size={16} /></button>
      </div>
      <nav className="reader-next" aria-label="阅读翻页">
        <button className="button secondary" type="button" disabled={!documentReady || (!position.index && !screen.index)} onClick={() => turn(-1)}><ChevronLeft size={16} aria-hidden />上一页</button>
        <span role="status">{documentReady ? `原书第 ${number} 页 · ${screen.index + 1}/${screen.count} 屏` : `原书第 ${number} 页`}</span>
        <button className="button primary" type="button" disabled={!documentReady || (position.index === edition.pages.length - 1 && screen.index === screen.count - 1)} onClick={() => turn(1)}>下一页<ChevronRight size={16} aria-hidden /></button>
      </nav>
    </footer>
    <dialog className="shelf-outline" aria-labelledby="shelf-outline-title" ref={outlineDialog} onClose={() => showOutline(false)}>
      <div className="shelf-outline-header"><h2 id="shelf-outline-title">目录</h2><button className="button secondary" type="button" onClick={() => outlineDialog.current?.close()}>关闭</button></div>
      <ol>{edition.outline.map((entry, index) => <li key={index}>
        <button type="button" onClick={() => jump(entry)} style={{paddingInlineStart: `${Math.min(entry.level, 6) * .55}em`}}>
          <span>{entry.title}</span><small>{entry.page}</small>
        </button>
      </li>)}</ol>
    </dialog>
  </main>
}

function ReadBook({id}: {id: string}) {
  const [data, setData] = useState<{book: PublishedBook; edition: Edition} | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const request = new AbortController()
    Promise.all([readJson<PublishedBook>(apiRoot(id), request.signal),
                 readJson<Edition>(apiRoot(id) + '/reader', request.signal)])
      .then(([book, edition]) => setData({book, edition}))
      .catch(problem => { if (!request.signal.aborted) setError(problem.message) })
    return () => request.abort()
  }, [id])
  if (data) return <Reader book={data.book} edition={data.edition} />
  return <main className="shelf-list"><a className="button secondary" href={shelfUrl}>返回书架</a>
    <p role={error ? 'alert' : 'status'}>{error || '正在打开电子书…'}</p></main>
}

export function Bookshelf() {
  const id = new URLSearchParams(location.search).get('book')
  return id ? <ReadBook id={id} /> : <ShelfIndex />
}
