/// <reference types="vite/client" />
import { useEffect, useRef, useState } from 'react'
import type { PDFDocumentProxy, PDFDocumentLoadingTask, RenderTask } from 'pdfjs-dist'
import { ChevronLeft, ChevronRight, FileUp, Maximize, Minus, Plus } from 'lucide-react'

// Lazy loading and per-range reads keep a large textbook off the network
// and avoid making an extra full-file ArrayBuffer on the main thread.
export function useLocalPdf(file: File | null) {
  const [source, setSource] = useState<{file: File; doc?: PDFDocumentProxy; error?: string} | null>(null)
  useEffect(() => {
    if (!file) { setSource(null); return }
    const input = file
    let disposed = false
    let task: PDFDocumentLoadingTask | undefined
    async function load() {
      const pdf = await import('pdfjs-dist')
      if (disposed) return
      pdf.GlobalWorkerOptions.workerSrc = import.meta.env.DEV
        ? '/node_modules/pdfjs-dist/build/pdf.worker.min.mjs' : '/pdfjs/pdf.worker.js'
      const assets = import.meta.env.DEV ? '/node_modules/pdfjs-dist/' : '/pdfjs/'
      class FileRanges extends pdf.PDFDataRangeTransport {
        requestDataRange(start: number, end: number) {
          input.slice(start, end).arrayBuffer().then(bytes => {
            if (!disposed) this.onDataRange(start, new Uint8Array(bytes))
          }).catch(() => {
            if (!disposed) setSource({file: input, error:'无法读取本地文件，请重新选择 PDF。'})
          })
        }
      }
      task = pdf.getDocument({
        range: new FileRanges(input.size, null), rangeChunkSize: 256 * 1024,
        disableAutoFetch: true, disableStream: true, cMapUrl: assets + 'cmaps/',
        standardFontDataUrl: assets + 'standard_fonts/', wasmUrl: assets + 'wasm/', iccUrl: assets + 'iccs/',
      })
      const doc = await task.promise
      const permissions = await doc.getPermissions()
      if (disposed) return
      if (permissions !== null) setSource({file: input, error:'不支持加密或限制复制的 PDF。'})
      else setSource({file: input, doc})
    }
    load().catch(error => {
      if (!disposed) setSource({file:input, error: error.name === 'PasswordException'
        ? '不支持加密或限制复制的 PDF。' : '无法打开 PDF，请检查文件格式和完整性。'})
    })
    return () => { disposed = true; void task?.destroy().catch(() => {}) }
  }, [file])
  return source?.file === file ? source : null
}

function Paper({doc, number, scale, onZoom}: {doc: PDFDocumentProxy; number: number; scale: number; onZoom: (n: number) => void}) {
  const viewer = useRef<HTMLDivElement>(null)
  const surface = useRef<HTMLCanvasElement>(null)
  const [rendering, setRendering] = useState(true)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const pane = viewer.current!
    const canvas = surface.current!
    let request: RenderTask | undefined
    let frame = 0
    let disposed = false
    setFailed(false)
    setRendering(true)
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        request?.cancel()
        void draw()
      })
    })
    let generation = 0
    async function draw() {
      const version = ++generation
      try {
        const page = await doc.getPage(number)
        if (disposed || version !== generation || !pane.clientWidth) return
        const base = page.getViewport({scale: 96 / 72})
        const zoom = scale || Math.min((pane.clientWidth - 34) / base.width, (pane.clientHeight - 34) / base.height)
        const viewport = page.getViewport({scale: Math.max(.01, zoom) * 96 / 72})
        const ratio = Math.min(window.devicePixelRatio || 1, 2, 4096 / Math.max(viewport.width, viewport.height),
          Math.sqrt(9_000_000 / (viewport.width * viewport.height)))
        canvas.width = Math.ceil(viewport.width * ratio)
        canvas.height = Math.ceil(viewport.height * ratio)
        canvas.style.width = viewport.width + 'px'
        canvas.style.height = viewport.height + 'px'
        onZoom(zoom)
        pane.scrollLeft = (pane.scrollWidth - pane.clientWidth) / 2
        pane.scrollTop = 0
        request = page.render({canvas, viewport, transform:[ratio, 0, 0, ratio, 0, 0]})
        await request.promise
        if (!disposed && version === generation) {
          setRendering(false)
          setFailed(false)
          page.cleanup()
        }
      } catch (error) {
        if (!disposed && version === generation && (error as Error).name !== 'RenderingCancelledException') {
          setRendering(false)
          setFailed(true)
        }
      }
    }
    observer.observe(pane)
    return () => { disposed = true; observer.disconnect(); cancelAnimationFrame(frame); request?.cancel() }
  }, [doc, number, scale, onZoom])
  return <div className="local-canvas" ref={viewer}>
    <canvas ref={surface} aria-label={'PDF 第 ' + number + ' 页预览'} style={{visibility:rendering || failed ? 'hidden' : 'visible'}}/>
    {rendering && <span role="status">正在绘制第 {number} 页…</span>}
    {failed && <span role="alert">此页无法预览，请切换页面。</span>}
  </div>
}

export function LocalPdf({doc, number, go, selected, pending, error}: {
  doc?: PDFDocumentProxy; number: number; go: (n: number) => void; selected: boolean; pending: boolean; error?: string
}) {
  const [zoom, setZoom] = useState(0)
  const [actual, setActual] = useState(1)
  if (!doc) return <section className="preview-empty" aria-label="PDF 预览">
    <FileUp size={40} strokeWidth={1.35}/>
    {error ? <strong role="alert">{error}</strong> : pending ? <strong role="status">正在读取 PDF…</strong> :
      <><strong>将 PDF 拖到这里</strong><span>可先预览并选页，再开始上传</span>
        <label className="button secondary" htmlFor="project-pdf">选择本地文件</label></>}
  </section>
  function commit(control: HTMLInputElement) {
    const n = Number(control.value)
    if (Number.isInteger(n) && n >= 1 && n <= doc!.numPages) go(n)
    else control.value = String(number)
  }
  return <section className="local-preview" aria-label="PDF 预览">
    <div className="local-view-tools">
      <div>
        <button type="button" aria-label="预览上一页" disabled={number <= 1} onClick={() => go(number - 1)}><ChevronLeft/></button>
        <input aria-label="预览页码" key={number} defaultValue={number} inputMode="numeric"
          onBlur={e => commit(e.currentTarget)} onKeyDown={e => { if (e.key === 'Enter') {e.preventDefault(); commit(e.currentTarget)} }}/>
        <span>/ {doc.numPages}</span>
        <button type="button" aria-label="预览下一页" disabled={number >= doc.numPages} onClick={() => go(number + 1)}><ChevronRight/></button>
      </div>
      <div>
        <button type="button" aria-label="缩小预览" disabled={actual <= .25} onClick={() => setZoom(Math.max(.25, actual - .25))}><Minus/></button>
        <button type="button" className="local-fit" aria-label="恢复预览原始大小" onClick={() => setZoom(1)}>{Math.round(actual * 100) + '%'}</button>
        <button type="button" aria-label="放大预览" disabled={actual >= 3} onClick={() => setZoom(Math.min(3, actual + .25))}><Plus/></button>
        <button type="button" aria-pressed={!zoom} aria-label="预览适应整页" onClick={() => setZoom(0)}><Maximize/></button>
      </div>
    </div>
    <Paper doc={doc} number={number} scale={zoom} onZoom={setActual}/>
    <div className="local-summary" data-selected={selected}>第 {number} 页 · {selected ? '已选中' : '未选中'}</div>
  </section>
}
