import { useState } from 'react'

type Span = [number, number]
export type PageRange = {first: string; last: string; custom: string | null}
export const fullRange = (count: number): PageRange => ({first: '1', last: String(count), custom: null})

// Mirror _parse_page_ranges, including Chinese punctuation and overlapping ranges.
export function selection(range: PageRange, total: number) {
  const spans: Span[] = []
  const raw = range.custom ?? (range.first + '-' + range.last)
  const value = raw.trim() || ('1-' + total)
  let error = ''
  for (const part of value.split(/[,，、]/)) {
    const match = /^\s*(\d+)(?:\s*[-–—]\s*(\d+))?\s*$/.exec(part)
    if (!match) { error = '转换页码格式有误，请输入如 2-5,9'; break }
    const start = Number(match[1])
    const end = Number(match[2] ?? match[1])
    if (start > end) { error = '转换页码的起始页不能大于结束页'; break }
    if (start < 1 || end > total) { error = '转换页码须在 1 到 ' + total + ' 之间'; break }
    spans.push([start,end])
  }
  const merged: Span[] = []
  if (!error) for (const [a,b] of spans.sort(([a],[b]) => a-b)) {
    const prev = merged.at(-1)
    if (prev && a <= prev[1]+1) prev[1] = Math.max(prev[1], b)
    else merged.push([a,b])
  }
  const count = merged.reduce((n,[a,b]) => n+b-a+1,0)
  return {count, error, spans:merged, value: count === total ? '' : raw}
}

export function PageRangePicker({range, total, update, go}: {
  range: PageRange; total: number; update: (range: PageRange) => void; go: (n: number) => void
}) {
  const {count, error, spans} = selection(range,total)
  const custom = range.custom !== null
  const [handle, setHandle] = useState('first')
  const first = Math.min(total,Math.max(1,Number(range.first) || 1))
  const last = Math.min(total,Math.max(1,Number(range.last) || total))
  const position = (n: number) => (n - 1) * 100 / Math.max(total - 1,1) + '%'
  function change(key:'first' | 'last', value:string, slider = false) {
    const n = slider ? (key === 'first' ? Math.min(Number(value),last) : Math.max(Number(value),first)) : Number(value)
    update({...range,[key]: slider ? String(n) : value})
    if (n >= 1 && n <= total && Number.isInteger(n)) go(n)
  }
  return <fieldset className="page-picker">
    <legend>转换范围</legend>
    <output aria-live="polite">{error ? '请检查页码' : '已选 ' + count + ' / ' + total + ' 页'}</output>
    <div className="range-presets">
      <button type="button" aria-pressed={!custom && count === total} onClick={() => {update(fullRange(total)); go(1)}}>全部</button>
      <button type="button" aria-pressed={!custom && first === 1 && last === 10 && count < total}
        onClick={() => {update({...fullRange(total),last:String(Math.min(10,total))}); go(1)}}>前 10 页</button>
      <button type="button" aria-pressed={custom} onClick={() => {
        if (custom) {
          const span = spans[0] ?? [1,total]
          update({first:String(span[0]),last:String(span[1]),custom:null})
          go(span[0])
        } else update({...range,custom: error || count === total ? '' : range.first + '-' + range.last})
      }}>{custom ? '返回连续选页' : '多段页码'}</button>
    </div>
    {custom ? <label>转换页码范围
      <input value={range.custom!} aria-label="转换页码范围" maxLength={200} aria-invalid={!!error}
        placeholder="例如 2-3,9,15-20" onChange={e => {
          const next = {...range,custom:e.target.value}
          update(next)
          const [span] = selection(next,total).spans
          if (span) go(span[0])
        }}/>
      <span className="range-hint">按 PDF 页码填写，重叠页只计一次。留空转换全书。</span>
    </label> : <>
      <div className="page-extents">{(['first','last'] as const).map(key =>
        <label key={key}>{key === 'first' ? '起始页' : '结束页'}
          <input type="number" min={1} max={total} value={range[key]} aria-invalid={!!error}
            onChange={e => change(key,e.target.value)}/>
        </label>)}</div>
      <div className="range-rail">
        <div><span style={{left:position(first), right:total === 1 ? 0 : 'calc(100% - ' + position(last) + ')'}}/></div>
        {(['first','last'] as const).map(key => <input key={key} type="range" min={1} max={total}
          aria-label={key === 'first' ? '调整起始页' : '调整结束页'} value={key === 'first' ? first : last}
          style={{zIndex: (first === last ? (first === 1 ? key === 'last' : key === 'first') : handle === key) ? 2 : 1}}
          onFocus={() => setHandle(key)} onChange={e => change(key,e.target.value,true)} />)}
      </div>
    </>}
    {error && <span role="alert" className="error">{error}</span>}
  </fieldset>
}
