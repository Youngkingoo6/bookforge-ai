import { useLayoutEffect, useMemo, useState } from 'react'
import { FileText, GalleryVertical, Maximize, Minus, MoveHorizontal, Plus, Scan, X } from 'lucide-react'
import type { PageSummary, Source } from './review'
import { groups, type Region } from './regions'
import { pageGap, zoomPercent, type PageViews, type Zoom } from './useReviewPages'

const zoomSteps = [25, 33, 50, 67, 75, 90, 100, 110, 125, 150, 175, 200, 250, 300]
// Prefer the left margin, then the right. Narrow gutters get a compact
// number so a two-column page remains readable at small scales.
function badgePlacement(regions: Region[], scale: number, pageWidth: number) {
  return regions.map(region => {
    const [x, y, right] = region.source.bbox
    let before = x * scale
    let after = (pageWidth - right) * scale
    for (const {source: {bbox: [x0, y0, x1, y1]}} of regions) {
      if (y1 <= y || (y0 - y) * scale >= 15) continue
      if (x1 <= x) before = Math.min(before, (x - x1) * scale)
      if (x0 >= right) after = Math.min(after, (x0 - right) * scale)
    }
    const needed = (region.order ?? 0) >= 10 ? 22 : 19
    if (before >= needed) return ''
    if (after >= needed) return ' after-number'
    return before < 3 ? ' inset-number' : ' compact-number'
  })
}

function regionStyle([x0, y0, x1, y1]: Source['bbox'], { width, height }: PageSummary) {
  return { left: `${x0 / width * 100}%`, top: `${y0 / height * 100}%`,
    width: `${(x1 - x0) / width * 100}%`, height: `${(y1 - y0) / height * 100}%` }
}

function coordinates(source: Source) {
  return source.bbox.map(n => Math.round(n * 10) / 10).join(', ') + ' pt'
}

function PageImage({job, number, detail}: { job:string; number:number; detail:boolean }) {
  const [failed, setFailed] = useState(false)
  return <>
    <img src={`/api/jobs/${job}/pages/${number}/original${detail ? '?size=detail' : ''}`}
      alt={`原始 PDF 第 ${number} 页`} draggable={false} decoding="async"
      onError={() => setFailed(true)} onLoad={() => setFailed(false)} />
    {failed && <p role="alert">原文加载失败，请重新打开此页。</p>}
  </>
}

export function SourcePanel({ pages, index, job, regions, selected, onSelect, onDismiss, hovered, onHover,
  zoom, onZoom, marks, onMarks, dirty, onPage, view, continuous, onContinuous }: {
  view: PageViews['original']; continuous: boolean; onContinuous: (on: boolean) => void
  dirty: boolean; pages: PageSummary[]; index: number; onPage: (number: number) => void
  job: string; regions: Region[]; selected: string;
  onSelect: (id: string, omitted: boolean) => void; onDismiss: () => void;
  hovered: string; onHover: (id: string) => void; zoom: Zoom; onZoom: (zoom: Zoom) => void
  marks: boolean; onMarks: (value: boolean) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const summary = pages[index]
  const {viewport, stack, sheet, visible, destination} = view
  const current = regions.find(r => r.id === selected)
  const legend = [...new Set(regions.map(r => r.group))]
  const badges = useMemo(() => badgePlacement(regions, sheet?.scale ?? 1, summary.width), [regions, sheet, summary.width])
  const percent = sheet ? zoomPercent(sheet.scale) : 100
  const smaller = zoomSteps.filter(n => n < percent).pop()
  const larger = zoomSteps.find(n => n > percent)
  useLayoutEffect(() => { setExpanded(false) }, [selected, summary.number])
  return <section className="panel source-panel" aria-label={`第 ${summary.number} 页原文`}>
    <div className="panel-header">
      <div><FileText size={17} /><h2>原文<span> · 第 {summary.number} 页</span></h2></div>
      <div className="source-controls">
        <button type="button" title="缩小" aria-label="缩小" disabled={!smaller} onClick={() => smaller && onZoom(smaller)}><Minus /></button>
        <button type="button" className="zoom-value" title="恢复 100%" aria-label="恢复原始大小" onClick={() => onZoom(100)}>{percent}%</button>
        <button type="button" title="放大" aria-label="放大" disabled={!larger} onClick={() => larger && onZoom(larger)}><Plus /></button>
        <button type="button" title="适应宽度" aria-label="适应宽度" aria-pressed={zoom === 'width'} onClick={() => onZoom('width')}><MoveHorizontal /></button>
        <button type="button" title="适应整页" aria-label="适应整页" aria-pressed={zoom === 'page'} onClick={() => onZoom('page')}><Maximize /></button>
        <button type="button" className="continuous-toggle" aria-label="连续翻页" aria-pressed={continuous}
          disabled={dirty || pages.length < 2} title={dirty ? '保存或取消修改后可继续翻页' : '连续翻页 · 上下滚动浏览原文和 EPUB'}
          onClick={() => onContinuous(!continuous)}><GalleryVertical /><span>连续</span></button>
        <button type="button" className="show-marks" aria-pressed={marks && !!regions.length} disabled={!regions.length}
          onClick={() => { if (current?.group === 'omitted') onDismiss(); onMarks(!marks) }}><Scan />版式标注</button>
      </div>
    </div>
    <div ref={viewport} className="panel-body source-canvas" tabIndex={0} aria-label="原文浏览区">
      {stack && <div className="source-stack" style={{width:stack.width, height:stack.height}}>
        {visible.map(item => <div className="page-paper" key={item.page.number} data-page={item.page.number}
          aria-current={item === sheet ? 'page' : undefined}
          style={{width:item.width, height:item.height, top:item.top, left:(stack.width - item.width) / 2}}>
          {item !== stack.sheets[0] && <span className="source-page-number" style={{height:pageGap}} aria-hidden>第 {item.page.number} 页</span>}
          <div className={`sheet${marks ? ' annotated' : ''}`} onClick={item === sheet ? undefined : () => onPage(item.page.number)}>
            <PageImage job={job} number={item.page.number} detail={zoomPercent(item.scale) > 150} />
            {item === sheet && regions.map(({id, source, group, order, detail}, i) => {
              if (!order && !marks) return null
              const title = (order ? order + ' · ' : '') + detail + ' · ' + coordinates(source)
              return <button key={i} type="button" data-group={group} data-source-id={id}
                aria-label={order ? `定位内容块 ${order}` : detail} aria-description={title} title={title}
                aria-pressed={selected === id} className={`source-region${selected === id ? ' region' : ''}${hovered === id ? ' linked' : ''}`}
                onPointerEnter={event => { if (event.pointerType === 'mouse') onHover(id) }}
                onPointerLeave={() => onHover('')} onFocus={() => onHover(id)} onBlur={() => onHover('')}
                onClick={() => onSelect(id, !order)} onKeyDown={event => { if (event.key === 'Escape') onDismiss() }}
                style={regionStyle(source.bbox, summary)}>
                {marks && <span className={'order-badge' + badges[i]}
                  aria-hidden>{order ?? '−'}</span>}
              </button>
            })}
          </div>
        </div>)}
      </div>}
    </div>
    {destination && <span className="source-destination">第 {destination} 页</span>}
    <div className="source-key">
      {dirty && !current ? <span>第 {summary.number} 页 · 保存或取消修改后可翻页</span> :
        !marks || !regions.length ? <span>PDF 第 {summary.number} 页 · {Math.round(summary.width)} × {Math.round(summary.height)} pt</span> : current ? <>
        <button className="region-info" type="button" data-group={current.group} aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}>
          <i />{current.order && `#${current.order} `}{current.detail}
          {dirty && <small>保存或取消后可翻页</small>}<span>{expanded ? '收起' : '详情'}</span>
        </button>
        <button type="button" className="close-region" disabled={dirty} aria-label="取消区域选择" onClick={onDismiss}><X size={15}/></button>
        {expanded && <div className="region-meta">
          {regions.filter(r => r.id === current.id).map(({source}, i) =>
            <div key={i}>PDF 第 {source.page} 页 · {coordinates(source)}</div>)}
          {current.text && <p>{current.text}</p>}
        </div>}
      </> : legend.map(group => <span key={group} data-group={group}><i />{groups[group]}</span>)}
    </div>
  </section>
}
