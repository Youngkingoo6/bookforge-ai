import { useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { tookRegionJump, type PageSummary } from './review'

export type Zoom = 'width' | 'page' | number
type Size = { width: number; height: number }
export const pageGap = 36
const pixelsPerPoint = 96 / 72

export function zoomPercent(scale: number) {
  return Math.round(scale / pixelsPerPoint * 100)
}

// PDF dimensions are known up front. EPUB heights depend on reflow. Keep measurements
// when a page leaves the window so returning to it doesn't move the scrollbar.
function arrange(pages: PageSummary[], size: Size, zoom: Zoom, heights?: Map<number, number>) {
  let width = size.width
  let height = 0
  const sheets = pages.map((page, i) => {
    const scale = typeof zoom === 'number' ? pixelsPerPoint * zoom / 100 : zoom === 'width'
      ? size.width / page.width : Math.min(size.width / page.width, size.height / page.height)
    const w = heights ? size.width : page.width * scale
    const h = heights ? Math.max(size.height, heights.get(page.number) ?? 0) : page.height * scale
    const top = i ? height + pageGap : Math.max(0, (size.height - h) / 2)
    width = Math.max(width, w)
    height = top + h
    return {page, index:i, top, width:w, height:h, scale}
  })
  height += Math.max(0, (size.height - sheets.at(-1)!.height) / 2)
  function at(y: number) {
    let lo = 0, hi = sheets.length - 1
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      const sheet = sheets[mid]
      if (y < sheet.top + sheet.height + pageGap / 2) hi = mid
      else lo = mid + 1
    }
    return lo
  }
  return {sheets, width, height, at, size}
}

type Stack = ReturnType<typeof arrange>
type Sheet = Stack['sheets'][number]
type Anchor = { sheet: Sheet; top: number; x: number; y: number }
type Side = 'original' | 'preview'

function useViewport(enabled: boolean) {
  const viewport = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState<Size>({width:0, height:0})
  useLayoutEffect(() => {
    if (!enabled) return
    const observer = new ResizeObserver(([{contentRect: {width, height}}]) => {
      if (width && height) setSize(previous => previous.width === width && previous.height === height
        ? previous : {width, height})
    })
    observer.observe(viewport.current!)
    return () => observer.disconnect()
  }, [enabled])
  return {viewport, size}
}

function offset(fraction: number, length: number, viewport: number) {
  if (length <= viewport) return (length - viewport) / 2
  return Math.max(0, Math.min(length - viewport, fraction * length - viewport / 2))
}

function read(pane: HTMLElement, stack: Stack): Anchor {
  const center = pane.scrollTop + stack.size.height / 2
  const sheet = stack.sheets[stack.at(center)]
  return {sheet, top:pane.scrollTop, y:(center - sheet.top) / sheet.height,
    x:(pane.scrollLeft + stack.size.width / 2 - (stack.width - sheet.width) / 2) / sheet.width}
}

// Align page transitions at the middle of the gap. A direct jump or a clicked
// passage gives us a more precise pair of reading positions inside that page.
type Alignment = { number: number; original: number; preview: number }
function interval(stack: Stack, sheet: Sheet) {
  const half = (stack.size.height + pageGap) / 2
  return [Math.max(0, sheet.top - half),
    Math.min(stack.height - stack.size.height, sheet.top + sheet.height + pageGap - half)]
}

function matchScroll(from: Stack, to: Stack, point: Anchor, side: Side, align: Alignment | null) {
  const sheet = point.sheet
  const other = to.sheets[sheet.index]
  let [lo, hi] = interval(from, sheet)
  let [start, end] = interval(to, other)
  if (align?.number === sheet.page.number) {
    const a = sheet.top + align[side]
    const b = other.top + align[side === 'original' ? 'preview' : 'original']
    if (a > lo && a < hi && b > start && b < end) {
      if (point.top < a) { hi = a; end = b }
      else { lo = a; start = b }
    }
  }
  return start + (end - start) * Math.max(0, Math.min(1, (point.top - lo) / Math.max(1, hi - lo)))
}

export function useReviewPages(pages: PageSummary[], index: number, zoom: Zoom, continuous: boolean,
  preview: boolean, linked: boolean, onPage: (number: number) => void) {
  const pdf = useViewport(true)
  const epub = useViewport(preview)
  const [heights, setHeights] = useState(() => new Map<number, number>())
  const [seeking, setSeeking] = useState<number | null>(null)
  const anchors = useRef<Partial<Record<Side, Anchor>>>({})
  const alignment = useRef<Alignment | null>(null)
  const leader = useRef<Side>('original')
  const active = pages[index].number
  const previousPage = useRef(active)
  const wasLinked = useRef(linked)
  const follow = useEffectEvent(onPage)
  // Reflow of adjacent pages must not cancel a pending scroll before the
  // page selector has caught up. Only debounce a change of destination.
  useLayoutEffect(() => {
    if (!continuous || seeking === null || seeking === active) return
    const timer = window.setTimeout(() => follow(seeking), 70)
    return () => window.clearTimeout(timer)
  }, [seeking, active, continuous])
  const single = continuous ? null : pages[index]
  const items = useMemo(() => single ? [single] : pages, [single, pages])
  const current = continuous ? index : 0
  const original = useMemo(() => pdf.size.width ? arrange(items, pdf.size, zoom) : null,
    [items, pdf.size, zoom])
  const book = useMemo(() => preview && epub.size.width ? arrange(items, epub.size, 'width', heights) : null,
    [items, epub.size, preview, heights])
  const sync = continuous && preview && linked

  // Observe the outside of each paper, including inline review controls, images
  // and revision history. Changes above the reader are compensated before paint.
  useLayoutEffect(() => {
    if (!preview || !epub.size.width) return
    const observer = new ResizeObserver(entries => {
      setHeights(previous => {
        let next = previous
        for (const {target, borderBoxSize} of entries) {
          const number = Number((target as HTMLElement).dataset.page)
          const height = borderBoxSize[0].blockSize
          if (!height || height === previous.get(number)) continue
          if (next === previous) next = new Map(previous)
          next.set(number, height)
        }
        return next
      })
    })
    for (const paper of epub.viewport.current!.querySelectorAll('.page-paper')) observer.observe(paper)
    return () => observer.disconnect()
  }, [preview, epub.size, items, current])

  useLayoutEffect(() => {
    if (!original) return
    const saved = anchors.current
    const panes = {original:pdf.viewport.current!, preview:epub.viewport.current}
    const stacks = {original, preview:book}
    const changed = previousPage.current !== active
    previousPage.current = active
    const jumping = changed && saved[leader.current]?.sheet.page.number !== active
    const oldPreview = saved.preview
    if (!book) { delete saved.preview; leader.current = 'original' }

    function restore(side: Side) {
      const pane = panes[side], stack = stacks[side]
      if (!pane || !stack) return
      const old = saved[side]
      const sheet = !changed && continuous && old && old.sheet.page.number !== active
        ? stack.sheets.find(s => s.page.number === old.sheet.page.number) ?? stack.sheets[current]
        : stack.sheets[current]
      if (old?.sheet === sheet) return
      const same = old?.sheet.page.number === sheet.page.number
      if (!same || old.sheet.top !== sheet.top || old.sheet.width !== sheet.width || old.sheet.height !== sheet.height) {
        // A page may straddle the viewport. Preserve its signed offset across
        // reflow above it, draft mode changes and a refresh of the revision.
        const top = same ? old.top - old.sheet.top : 0
        if (side === 'preview' && same && sync && saved.original && !changed && alignment.current &&
          old.sheet.height !== sheet.height && saved.original.sheet.page.number === sheet.page.number) {
          pane.scrollTop = matchScroll(stacks.original, stack, saved.original, 'original', alignment.current)
        } else if (same && (old.sheet.height === sheet.height || side === 'preview')) {
          const [start, end] = interval(stack, sheet)
          pane.scrollTop = Math.max(start, Math.min(end, sheet.top + top))
        } else {
          pane.scrollTop = sheet.top + offset(same ? old.y : 0, sheet.height, stack.size.height)
        }
        pane.scrollLeft = (stack.width - sheet.width) / 2 +
          offset(same ? old.x : .5, sheet.width, stack.size.width)
      }
      saved[side] = read(pane, stack)
    }
    restore('original')
    restore('preview')

    function alignHere() {
      const {original:a, preview:b} = saved
      alignment.current = sync && a && b && a.sheet.page.number === b.sheet.page.number
        ? {number:a.sheet.page.number, original:a.top - a.sheet.top, preview:b.top - b.sheet.top} : null
    }
    function mirror(side: Side) {
      if (!sync || !book) return
      const other = side === 'original' ? 'preview' : 'original'
      const target = panes[other]!, layout = stacks[other]!
      target.scrollTop = matchScroll(stacks[side]!, layout, saved[side]!, side, alignment.current)
      saved[other] = read(target, layout)
    }
    if (jumping || !book || !continuous || !oldPreview) alignHere()
    else if (linked && !wasLinked.current) mirror(leader.current)
    else if (linked && !alignment.current) alignHere()
    wasLinked.current = linked
    if (changed || !continuous) setSeeking(null)

    const track = (side: Side) => {
      const pane = panes[side]!, stack = stacks[side]!
      const previous = saved[side]
      const point = read(pane, stack)
      saved[side] = point
      // Read back the browser's actual (rounded, clamped) scroll position on
      // every write. Its delayed scroll event can never turn into a return trip.
      const located = tookRegionJump(pane)
      if (point.top === previous?.top) return
      leader.current = side
      if (located) alignHere()
      else mirror(side)
      const number = point.sheet.page.number
      setSeeking(number === active ? null : number)
    }
    const fromPdf = () => track('original')
    const fromEpub = () => track('preview')
    panes.original.addEventListener('scroll', fromPdf, {passive:true})
    if (book) panes.preview!.addEventListener('scroll', fromEpub, {passive:true})
    return () => {
      panes.original.removeEventListener('scroll', fromPdf)
      panes.preview?.removeEventListener('scroll', fromEpub)
    }
  }, [original, book, current, active, sync, continuous, linked])

  function windowFor(stack: Stack | null, view: ReturnType<typeof useViewport>) {
    const sheet = stack?.sheets[current]
    const visible = stack && sheet ? stack.sheets.slice(
      stack.at(sheet.top - view.size.height), stack.at(sheet.top + sheet.height + view.size.height) + 1,
    ) : []
    const destination = seeking && !visible.some(s => s.page.number === seeking) ? seeking : null
    return {...view, stack, sheet, visible, destination}
  }
  return {original:windowFor(original, pdf), preview:windowFor(book, epub)}
}
export type PageViews = ReturnType<typeof useReviewPages>
