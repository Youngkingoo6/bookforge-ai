import { type FormEvent, useEffect, useRef, useState } from 'react'
import { FileText, FolderOpen, Upload, X } from 'lucide-react'
import type { Job, ScanMode, ScanModes } from './main'
import { DeviceStatus, useDevices } from './Devices'
import { LocalPdf, useLocalPdf } from './LocalPdf'
import { fullRange, PageRangePicker, selection, type PageRange } from './PageRange'

const MIB = 1024 * 1024
const limitLabel = (n:number) => n % 1024 === 0 ? n/1024 + ' GiB' : n + ' MiB'

function send(form: FormData, progress: (n:number) => void): Promise<Job> {
  return new Promise((resolve,reject) => {
    const request = new XMLHttpRequest()
    request.open('POST','/api/jobs')
    request.setRequestHeader('X-BookForge-Client','local')
    request.responseType = 'json'
    request.upload.onprogress = e => {
      if (e.lengthComputable) progress(Math.floor(100 * e.loaded / e.total))
    }
    request.upload.onload = () => progress(100)
    request.onerror = () => reject(new Error('连接中断，请先检查项目列表，确认是否已收到文件。'))
    request.onload = () => {
      if (request.status === 202 && request.response?.id) resolve(request.response)
      else reject(new Error(typeof request.response?.detail === 'string' ? request.response.detail :
        request.status === 413 ? '上传文件超过服务上限。' : '上传失败，请检查文件和转换范围。'))
    }
    request.send(form)
  })
}

export function ScanModeField({available}: {available: ScanModes}) {
  const devices = useDevices()
  const [mode,setMode] = useState<ScanMode>(available.advanced ? 'advanced' : 'basic')
  return <>
    <label>识别模式<select name="mode" value={mode} onChange={e => setMode(e.target.value as ScanMode)}>
      <option value="advanced" disabled={!available.advanced}>Advanced（GPU）{!available.advanced && ' · 不可用'}</option>
      <option value="basic" disabled={!available.basic}>Basic（CPU）{!available.basic && ' · 不可用'}</option>
    </select></label>
    <DeviceStatus devices={devices} mode={mode}/>
  </>
}

export function UploadForm({onCreate, onClose, available, limits}: {
  onCreate: (job: Job) => void; onClose: () => void; available: ScanModes; limits: Record<string, string|number> | null
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  const [file, setFile] = useState<File | null>(null)
  const [choice, setChoice] = useState<string | null>(null)
  const [page, go] = useState(1)
  const [range, setRange] = useState<PageRange | null>(null)
  const [error, setError] = useState('')
  const [dragging, setDragging] = useState(false)
  const [percent, setPercent] = useState<number | null>(null)
  const busy = percent !== null
  const localScan = available.basic || available.advanced
  const parser = choice ?? (localScan ? 'ocr' : 'mineru')
  const pdfLimit = Number(limits?.pdf_upload_mib)
  const parserLimit = Number(limits?.parser_upload_mib)
  const requestLimit = Number(limits?.gateway_request_mib)
  const pdf = useLocalPdf(file)
  const count = pdf?.doc?.numPages || 0
  const current = range ?? fullRange(count)
  const selected = selection(current,count)
  const result = useRef<HTMLInputElement>(null)
  function choose(next?: File) {
    if (!next || busy) return
    setRange(null)
    go(1)
    if (result.current) result.current.value = ''
    const problem = !next.size || !(/\.pdf$/i.test(next.name) || next.type === 'application/pdf')
      ? '请选择非空的 PDF 文件。' : next.size > pdfLimit * MIB ? 'PDF 文件超过 ' + limitLabel(pdfLimit) : ''
    setError(problem)
    setFile(problem ? null : next)
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || busy || !count || selected.error) return
    const form = new FormData(event.currentTarget)
    const extra = result.current?.files?.[0]?.size || 0
    if (extra > parserLimit * MIB) { setError('模型结果文件超过 ' + limitLabel(parserLimit)); return }
    if (file.size + extra > requestLimit * MIB) { setError('上传文件合计超过网关请求上限 ' + limitLabel(requestLimit)); return }
    form.set('pdf_file',file)
    form.set('page_range',selected.value)
    setPercent(0)
    setError('')
    try {
      const job = await send(form,setPercent)
      onClose()
      onCreate(job)
    } catch (problem) {
      setError((problem as Error).message)
      setPercent(null)
    }
  }
  return <dialog ref={dialog} className="upload-dialog new-project" aria-labelledby="create-title"
    onCancel={event => { if (busy) event.preventDefault() }} onClose={onClose}>
    <form onSubmit={submit} onDragOver={event => {event.preventDefault(); if (!busy) setDragging(true)}}
      onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false) }}
      onDrop={event => {event.preventDefault(); setDragging(false); choose(event.dataTransfer.files[0])}}>
      <div className="dialog-heading"><div><h2 id="create-title">新建电子书项目</h2>
        <p>请选择有权处理的 PDF。开始解析前，文件仅在本机浏览器中预览。</p></div>
        <button type="button" aria-label="关闭" className="icon-button" disabled={busy} onClick={onClose}><X size={19}/></button>
      </div>
      <div className={'import-body' + (dragging ? ' drag-over' : '')}>
        <fieldset className="import-options" disabled={busy}>
          <label className="import-file">
            <FileText size={24} aria-hidden/>
            <span><strong title={file?.name}>{file?.name || '选择 PDF，或拖到此处'}</strong>
              {file ? <small>{(file.size/MIB).toFixed(2)} MiB{count > 0 && ' · ' + count + ' 页'}</small>
                : <small>{limits ? 'PDF 最大 ' + limitLabel(pdfLimit) : '支持本地 PDF'}</small>}</span>
            <FolderOpen size={17} aria-hidden/>
            <input id="project-pdf" type="file" aria-label="PDF 文件" accept=".pdf,application/pdf"
              onChange={e => {choose(e.currentTarget.files?.[0]); e.currentTarget.value = ''}}/>
          </label>
          <div className="field-pair">
            <label>书名<input name="title" maxLength={300} placeholder={file?.name.replace(/\.pdf$/i,'') || '留空使用文件名'}/></label>
            <label>主要语言<select name="language"><option value="en">英语</option><option value="zh-Hans">简体中文</option>
              <option value="zh-Hant">繁体中文</option><option value="ja">日语</option><option value="de">德语</option>
              <option value="fr">法语</option><option value="es">西班牙语</option></select></label>
          </div>
          <div className="import-modes">
            <label>文档解析<select name="parser" value={parser} onChange={e => {setChoice(e.target.value);setError('')}}>
              {localScan && <option value="ocr">扫描版 OCR</option>}
              <option value="mineru">MinerU 结果导入</option>
              <option value="marker">Marker 结果导入</option><option value="paddleocr">PaddleOCR 结果导入</option>
            </select></label>
            {parser === 'ocr' ? <ScanModeField available={available}/> :
              <label className="parser-file">模型结果文件{limits && ' · 最大 ' + limitLabel(parserLimit)}
                <input key={parser} ref={result} name="parser_file" type="file" required
                  accept={parser === 'mineru' ? '.json,.zip' : '.json'}/>
              </label>}
            {!localScan && <span className="range-hint">本机 OCR 暂不可用，请上传已有的模型结果文件。</span>}
          </div>
          {count > 0 && <PageRangePicker total={count} range={current} update={setRange} go={go}/>}
        </fieldset>
        <LocalPdf doc={pdf?.doc} number={page} go={go} error={pdf?.error} pending={!!file && !pdf}
          selected={selected.spans.some(([a,b]) => a <= page && page <= b)}/>
      </div>
      <footer>
        {error ? <div role="alert" className="error">{error}</div> : busy ? <div className="upload-progress" role="status">
          <span>{percent === 100 ? '上传完成，正在校验文件…' : '正在上传 ' + percent + '%'}</span>
          <progress max={100} value={percent} aria-label="上传进度"/></div> :
          <span className="muted">{count && !selected.error ? '本次转换 ' + selected.count + ' 页' : ''}</span>}
        <div className="dialog-actions">
          <button type="button" className="button secondary" disabled={busy} onClick={onClose}>取消</button>
          <button type="submit" className="button primary" disabled={busy || !count || !!selected.error}>
            <Upload size={16}/>{busy ? (percent === 100 ? '正在校验' : '正在上传') : '开始解析'}</button>
        </div>
      </footer>
    </form>
  </dialog>
}
