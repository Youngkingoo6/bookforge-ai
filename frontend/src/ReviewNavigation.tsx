import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, Grid2X2, ListTree, Search, X } from 'lucide-react'
import type { Book, OutlineEntry, Page, PageSummary } from './review'

const filters = {
  all: '全部页面', needs_review: '待复核', ocr_issues: 'OCR 异常', corrected: '已修正', has_image: '含原图', omitted: '有省略区域', excluded: '已删除',
}
type Filter = keyof typeof filters

function makeTree(entries: OutlineEntry[]) {
  const ancestors: number[] = []
  return entries.map((entry, index) => {
    while (ancestors.length && entries[ancestors[ancestors.length - 1]].level >= entry.level) ancestors.pop()
    const node = { ...entry, index, parents: [...ancestors], branch: entries[index + 1]?.level > entry.level }
    ancestors.push(index)
    return node
  })
}

function Outline({book, page, number, target, disabled, jump}: {
  book: Book; page: Page | null; number: number; target: string; disabled: boolean
  jump: (number: number, target: string) => void
}) {
  const [search, setSearch] = useState('')
  const list = useRef<HTMLDivElement>(null)
  const entries = useMemo(() => {
    const included = new Set(book.pages.filter(p => !p.excluded).map(p => p.number))
    return makeTree(book.outline.filter(e => included.has(e.source.page)))
  }, [book])
  const [collapsed, setCollapsed] = useState<Set<number>>(() =>
    new Set(entries.filter(entry => entry.branch && entry.level >= 2).map(entry => entry.index)))
  const here = entries.filter(e => e.source.page === number)
  const local = page && !page.excluded ? page.blocks.filter(b => b.kind === 'heading' && b.text &&
    !here.some(e => e.target === b.id)) : []
  const activeLocal = local.find(b => b.id === target) ?? (!here.length ? local[0] : null)
  const active = here.find(e => e.target === target) ?? here[0] ??
    entries.filter(e => e.source.page < number).at(-1)
  const query = search.trim().toLowerCase()
  const branches = entries.filter(e => e.branch)
  const visible = entries.filter(e => query ? e.title.toLowerCase().includes(query) || String(e.source.page) === query :
    !e.parents.some(id => collapsed.has(id)))

  useLayoutEffect(() => {
    if (!active) return
    setCollapsed(old => old.size && active.parents.some(id => old.has(id)) ?
      new Set([...old].filter(id => !active.parents.includes(id))) : old)
  }, [active])
  useLayoutEffect(() => {
    const box = list.current
    if (!box || query) return
    const item = box.querySelector<HTMLElement>('[aria-current]')
    if (!item) return
    const y = item.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop
    if (y < box.scrollTop || y + item.offsetHeight > box.scrollTop + box.clientHeight) {
      box.scrollTop = y - box.clientHeight / 3
    }
  }, [active, activeLocal, collapsed, query])

  return <>
    <div className="nav-search">
      <label><Search size={15}/><input type="search" placeholder="搜索目录" aria-label="搜索目录" value={search}
        onChange={e => setSearch(e.target.value)} /></label>
      {branches.length > 0 && !query && <button className="icon-button" type="button"
        aria-label={collapsed.size ? '展开全部章节' : '折叠全部章节'} title={collapsed.size ? '展开全部章节' : '折叠全部章节'}
        onClick={() => setCollapsed(collapsed.size ? new Set() : new Set(branches.map(e => e.index)))}>
        {collapsed.size ? <ChevronsUpDown size={16}/> : <ChevronsDownUp size={16}/>}</button>}
    </div>
    <div className="nav-scroll" ref={list}>
      {!visible.length && <p>{query ? '未找到对应章节' : '本书暂无可用目录'}</p>}
      <ul className="chapter-list">
        {visible.map(entry => {
          const closed = collapsed.has(entry.index)
          return <li key={entry.index} style={{paddingLeft: query ? 0 : Math.min(entry.parents.length, 4) * 11}}
            className={entry.branch ? 'branch' : ''}>
            {!query && entry.branch && <button type="button" className="branch-toggle"
              aria-label={(closed ? '展开' : '收起') + entry.title} aria-expanded={!closed}
              onClick={() => {
                const next = new Set(collapsed)
                if (closed) next.delete(entry.index)
                else next.add(entry.index)
                setCollapsed(next)
              }}>{closed ? <ChevronRight size={14}/> : <ChevronDown size={14}/>}</button>}
            <button type="button" title={entry.title} disabled={disabled} className="chapter-link"
              aria-current={active === entry && (!activeLocal || query) ? 'location' : undefined}
              onClick={() => jump(entry.source.page, entry.target)}>
              <span>{entry.title}</span><small>{entry.source.page}</small>
            </button>
          </li>
        })}
      </ul>
      {!query && local.length > 0 && <section className="page-headings">
        <h3>本页标题 <small>第 {number} 页</small></h3>
        {local.map(b => <button type="button" key={b.id} disabled={disabled} title={b.text ?? ''}
          aria-current={b === activeLocal ? 'location' : undefined} onClick={() => jump(number, b.id)}>{b.text}</button>)}
      </section>}
    </div>
  </>
}

function Thumbnails({pages, job, number, disabled, filter, setFilter, jump}: {
  filter: Filter; setFilter: (value: Filter) => void
  pages: PageSummary[]; job: string; number: number; disabled: boolean; jump: (n: number) => void
}) {
  const list = useRef<HTMLDivElement>(null)
  const results = useMemo(() => pages.filter(p => filter === 'all' || p[filter]), [pages, filter])
  useLayoutEffect(() => {
    const box = list.current!
    const active = box.querySelector<HTMLElement>('[aria-current]')
    if (!active) { box.scrollTop = 0; return }
    if (active.offsetTop < box.scrollTop || active.offsetTop + active.offsetHeight > box.scrollTop + box.clientHeight) {
      box.scrollTop = active.offsetTop - (box.clientHeight - active.offsetHeight) / 2
    }
  }, [results, number])

  // A browser's default lazy-load margin can start dozens of PDF renders on
  // entry. Observe the actual scroll pane and request just one extra row.
  useEffect(() => {
    const box = list.current!
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const image = entry.target as HTMLImageElement
        if (entry.isIntersecting) {
          image.src = image.dataset.src!
          observer.unobserve(image)
        }
      }
    }, {root: box, rootMargin: '140px 0px'})
    box.querySelectorAll('img:not([src])').forEach(el => observer.observe(el))
    return () => observer.disconnect()
  }, [results, job])

  return <>
    <div className="thumbnail-tools">
      <select aria-label="筛选页面" value={filter} onChange={event => setFilter(event.target.value as Filter)}>
        {Object.entries(filters).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select><span>{results.length} 页</span>
    </div>
    <div className="nav-scroll" ref={list}>
      {!results.length && <p>没有符合条件的页面</p>}
      <div className="thumb-grid">
        {results.map(p => <button key={p.number} type="button" aria-label={`跳到 PDF 第 ${p.number} 页`}
          title={`第 ${p.number} 页${p.excluded ? ' · 已删除' : p.corrected ? ' · 已修正' : p.needs_review ? ' · 待复核' : ''}`}
          disabled={disabled} aria-current={p.number === number ? 'page' : undefined} onClick={() => jump(p.number)}>
          <span className="thumb-paper">
            <img alt="" decoding="async" data-src={`/api/jobs/${job}/pages/${p.number}/thumbnail`}
              onError={e => { e.currentTarget.alt = '缩略图加载失败' }} />
          </span>
          <span>{p.number}{p.excluded ? ' · 已删除' : p.corrected ? ' · 已修正' : p.needs_review ? ' · 待复核' : ''}</span>
        </button>)}
      </div>
    </div>
  </>
}

export const ReviewNavigation = memo(function ReviewNavigation({book, page, number, job, target, disabled, narrow, open, close, onJump}: {
  book: Book; page: Page | null; number: number; job: string; target: string; disabled: boolean; narrow: boolean; open: boolean
  close: () => void; onJump: (n: number, target?: string) => void
}) {
  const [view, setView] = useState<'outline' | 'thumbnails'>(book.outline.length ? 'outline' : 'thumbnails')
  const [filter, setFilter] = useState<Filter>('all')
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => { if (open && narrow) dialog.current?.showModal() }, [open, narrow])
  if (!open) return null
  function jump(n: number, target?: string) {
    if (disabled) return
    onJump(n, target)
    if (narrow) close()
  }
  const content = <>
    <div className="nav-tabs">
      <button type="button" aria-pressed={view === 'outline'} onClick={() => setView('outline')}><ListTree size={16}/>目录</button>
      <button type="button" aria-pressed={view === 'thumbnails'} onClick={() => setView('thumbnails')}><Grid2X2 size={15}/>缩略图</button>
      <button type="button" className="icon-button" aria-label="关闭导航栏" title="关闭导航栏" onClick={close}><X size={16}/></button>
    </div>
    {view === 'outline' ?
      <Outline book={book} number={number} page={page} target={target} disabled={disabled} jump={jump}/> :
      <Thumbnails job={job} pages={book.pages} number={number} disabled={disabled} filter={filter} setFilter={setFilter} jump={jump}/>}
  </>
  return narrow ? <dialog ref={dialog} className="review-navigation panel" aria-label="书籍导航" onClose={close}>{content}</dialog>
    : <aside className="review-navigation panel" aria-label="书籍导航">{content}</aside>
})
