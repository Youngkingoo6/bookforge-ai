import { useEffect, useRef, useState } from 'react'
import { Braces, Filter, X } from 'lucide-react'
import type { Page } from './review'
import type { Region } from './regions'
import './data.css'

function JsonDialog({page, job, revision, ocr, close}: {
  page: Page; job: string; revision: string; ocr: boolean; close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [raw, setRaw] = useState<unknown>(undefined)
  const [error,setError] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    if (!ocr) return
    const ctrl = new AbortController()
    fetch('/api/jobs/' + job + '/pages/' + page.number + '/ocr',{signal:ctrl.signal, cache:'no-store'})
      .then(async response => {
        if (!response.ok) throw new Error()
        const result = await response.json()
        if (result.revision !== revision || result.page !== page.number) throw new Error()
        setRaw(result.raw)
      }).catch(() => { if (!ctrl.signal.aborted) setError('无法核对当前页原始文件，请关闭后重试。') })
    return () => ctrl.abort()
  },[job,ocr,page.number,revision])
  return <dialog ref={dialog} className="json-dialog" onClose={close} aria-label="本页 JSON">
    <header><div><strong>{ocr ? 'OCR 原始 JSON' : '结构数据 JSON'}</strong>
      <small>PDF 第 {page.number} 页 · 版本 {revision.slice(0,8)} · 只读</small></div>
      <button className="icon-button" type="button" aria-label="关闭 JSON" onClick={close}><X size={18}/></button></header>
    {error ? <p role="alert">{error}</p> : ocr && raw === undefined ? <p role="status">正在核对原始文件…</p> :
      ocr && raw === null ? <p>未找到与当前修订匹配的原始文件。可在「OCR 原文」查看修订中保留的识别记录。</p> :
        <pre tabIndex={0}>{JSON.stringify(ocr ? raw : page,null,2)}</pre>}
  </dialog>
}

export function ReviewData({page, job, revision, ocr, regions, issuesOnly, filter, selected, hovered, hover, select}: {
  page: Page; job: string; revision: string; ocr: boolean; regions: Region[]; issuesOnly: boolean
  filter: (on:boolean) => void; selected:string; hovered:string; hover: (id:string) => void; select: (id:string) => void
}) {
  const [json, setJson] = useState(false)
  const first = page.proposals[0]
  const issues = ocr ? page.ocr_issues.length : page.review_blocks.length
  const origin = first && ({mineru:'MinerU', marker:'Marker', paddleocr:'PaddleOCR'}[first.engine] ?? first.engine)
  const count = ocr ? page.proposals.length : page.blocks.length + page.omissions.length
  const items = new Map<string, Region[]>()
  for (const r of regions) {
    const list = items.get(r.id) ?? []
    list.push(r)
    items.set(r.id,list)
  }
  return <section className="data-view" aria-label={ocr ? 'OCR 识别记录' : '页面结构数据'}>
    <div className="data-tools">
      <strong>{ocr ? (first ? origin + ' ' + first.version : 'OCR') : 'BookIR'} · {count} 项</strong>
      <button type="button" aria-label="仅看异常区域" aria-pressed={issuesOnly} onClick={() => filter(!issuesOnly)}>
        <Filter size={13}/>异常 {issues}</button>
      <button type="button" aria-label="本页 JSON" onClick={() => setJson(true)}><Braces size={15}/>JSON</button>
    </div>
    <p className="data-note">{ocr ? '按识别顺序显示模型原文，保留原始标记。' :
      page.excluded ? '已从电子书删除，以下为留存的页面结构。' : '按 EPUB 阅读顺序显示当前修订，末尾列出省略区域。'} 坐标单位为 pt。</p>
    {!items.size && <p className="data-empty">{issuesOnly ? '本页没有符合条件的异常区域。' :
      ocr ? '当前修订没有保留此页的 OCR 识别记录。' : '本页没有内容区域。'}</p>}
    {[...items].map(([id,list]) => {
      const r = list[0]
      const candidate = ocr && r.order ? page.proposals[r.order-1] : null
      const block = !ocr ? page.blocks.find(b => b.id === id) : null
      return <article key={id} data-region-id={id} data-group={r.group} className={
        'data-item' + (selected === id ? ' picked' : '') + (hovered === id ? ' hover' : '')}
        onPointerEnter={e => {if (e.pointerType === 'mouse') hover(id)}} onPointerLeave={() => hover('')}
        onClick={() => {if (window.getSelection()?.type !== 'Range') select(id)}}>
        <button type="button" aria-pressed={selected === id} onFocus={() => hover(id)} onBlur={() => hover('')}
          onClick={e => {e.stopPropagation(); select(id)}}>
          <b>{r.order ?? '−'}</b><span>{r.detail}</span>
          {candidate?.confidence != null && <small>置信度 {(100 * candidate.confidence).toFixed(1)}%</small>}
        </button>
        {r.text ? <p>{r.text}</p> : candidate && <small>无文字内容</small>}
        <div className="data-coordinates">
          {block && <span>{block.id} · {block.kind} · {block.asset ? '保留原图' : block.cells ? '结构表格' : '文字重排'}</span>}
          {list.map(({source},i) => <code key={i}>P{source.page} [{source.bbox.map(v => +v.toFixed(2)).join(', ')}]</code>)}
        </div>
      </article>
    })}
    {json && <JsonDialog page={page} job={job} revision={revision} ocr={ocr} close={() => setJson(false)}/>}
  </section>
}
