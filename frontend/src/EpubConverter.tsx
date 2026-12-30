import {useEffect, useRef, useState} from 'react'
import {ArrowLeft, ArrowRight, BookOpen, CheckCircle2, Download, FileText, FileUp,
  LoaderCircle, LockKeyhole, RefreshCw, Tablet, X} from 'lucide-react'
import {KindleTransfer} from './KindleTransfer'
import './converter.css'

export const converterUrl = '/?tool=epub-to-azw3'
const endpoint = '/api/epub-conversions'
const stages = {
  queued: '正在等待本地转换',
  checking: '正在校验 EPUB',
  repairing: '正在核对目录链接并重新校验',
  converting: '正在生成 AZW3',
  ready: '转换完成',
  failed: '转换未完成',
}
type Conversion = {
  id: string; title: string; source_size: number; status: keyof typeof stages
  size?: number; expires?: number; report?: boolean; error?: string; repaired_links?: number
}

function fileSize(bytes: number) {
  return bytes < 1048576 ? Math.ceil(bytes / 1024) + ' KB' : (bytes / 1048576).toFixed(1) + ' MB'
}

export function EpubConverter() {
  const picker = useRef<HTMLInputElement>(null)
  const request = useRef<XMLHttpRequest | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [dragging, setDragging] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [id, setId] = useState(() => new URLSearchParams(location.search).get('task') ?? '')
  const [record, setRecord] = useState<Conversion | null>(null)
  const base = endpoint + '/' + encodeURIComponent(id)
  const status = record?.status
  const ready = status === 'ready'
  const repaired = ready && !!record?.repaired_links
  const done = ready || status === 'failed'
  const uploading = progress !== null

  useEffect(() => {
    document.title = 'EPUB 转 AZW3 · BookForge AI'
    return () => request.current?.abort()
  }, [])

  useEffect(() => {
    if (!id || done) return
    if (!/^[0-9a-f-]{36}$/.test(id)) { setError('转换链接无效，请重新选择 EPUB。'); return }
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await fetch(base, {signal:controller.signal, cache:'no-store'})
        const data = await response.json()
        if (controller.signal.aborted) return
        if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '无法读取转换记录。')
        setRecord(data)
        if (data.status !== 'ready' && data.status !== 'failed') timer = window.setTimeout(poll, 1000)
      } catch (problem) {
        if (!controller.signal.aborted) setError(problem instanceof Error && !(problem instanceof TypeError)
          ? problem.message : '无法连接本地服务，请重试。')
      }
    }
    void poll()
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [base, id, done, attempt])

  useEffect(() => {
    if (!record?.expires) return
    const timer = window.setTimeout(() => {
      setRecord(null)
      setAttempt(a => a+1)
    }, Math.max(1000, record.expires * 1000 - Date.now()))
    return () => window.clearTimeout(timer)
  }, [record?.expires])

  function reset() {
    history.replaceState({}, '', converterUrl)
    setId('')
    setRecord(null)
    setError('')
    setFile(null)
  }

  function choose(files: FileList | null) {
    setDragging(false)
    if (!files?.length || uploading || id) return
    const candidate = files[0]
    const message = files.length !== 1 ? '每次请选择一本电子书。' :
      !/\.epub$/i.test(candidate.name) ? '请选择 .epub 文件。' : !candidate.size ? '文件为空，请重新选择。' : ''
    setError(message)
    setFile(message ? null : candidate)
  }

  function convert() {
    if (!file || id || request.current) return
    const data = new FormData()
    data.append('epub_file', file)
    const xhr = new XMLHttpRequest()
    request.current = xhr
    setProgress(0)
    setError('')
    xhr.open('POST', endpoint)
    xhr.responseType = 'json'
    xhr.setRequestHeader('X-BookForge-Client', 'local')
    xhr.upload.onprogress = e => { if (e.lengthComputable) setProgress(Math.round(100 * e.loaded / e.total)) }
    xhr.onerror = () => setError('连接中断，请检查本地工作台后重试。')
    xhr.onloadend = () => { request.current = null; setProgress(null) }
    xhr.onload = () => {
      if (xhr.status !== 202 || !xhr.response?.id) {
        const message = xhr.response?.detail
        setError(typeof message === 'string' ? message : '上传未成功，请检查文件后重试。')
        return
      }
      const task: Conversion = xhr.response
      history.replaceState({}, '', converterUrl + '&task=' + task.id)
      setRecord(task)
      setId(task.id)
      setFile(null)
    }
    xhr.send(data)
  }

  return <div className="converter">
    <header className="topbar">
      <a className="brand" href="/" aria-label="BookForge 首页">
        <span className="brand-icon"><BookOpen size={21}/></span>
        <span>BookForge <span className="brand-ai">AI</span></span>
      </a>
      <a href="/" className="button secondary"><ArrowLeft size={16}/>返回项目</a>
    </header>
    <main>
      <h1>EPUB 转 AZW3</h1>
      <p>把已有的 EPUB 转为 Kindle 电子书，可下载或通过 USB 传到设备。</p>
      <section className="converter-card" aria-label="电子书转换">
        {!id && <>
          <input hidden ref={picker} type="file" accept=".epub,application/epub+zip" aria-label="选择 EPUB 文件"
            onChange={e => { choose(e.currentTarget.files); e.currentTarget.value = '' }} />
          <button type="button" disabled={uploading} className={'converter-drop' + (dragging ? ' dragging' : '')}
            onClick={() => picker.current?.click()}
            onDragOver={e => { e.preventDefault(); if (!uploading) setDragging(true) }}
            onDragLeave={() => setDragging(false)}
            onDrop={e => { e.preventDefault(); choose(e.dataTransfer.files) }}>
            <span className="converter-icon">{file ? <FileText/> : <FileUp/>}</span>
            <strong>{file ? file.name : '选择 EPUB 文件'}</strong>
            <span>{file ? fileSize(file.size) + (uploading ? '' : ' · 点击更换') : '或将一本未加密的 EPUB 拖到这里'}</span>
          </button>
          {uploading && <div className="converter-progress" role="status">
            <progress max="100" value={progress} aria-label="上传进度" />
            <span>{progress === 100 ? '正在检查文件…' : '上传中 ' + progress + '%'}</span>
          </div>}
        </>}
        {id && <div className="converter-result" role="status">
          <span className={'converter-icon' + (status === 'failed' || error ? ' failed' : '')}>
            {error || status === 'failed' ? <X/> : ready ? <CheckCircle2/> : <LoaderCircle className="converter-spin"/>}
          </span>
          <strong>{error ? '无法读取任务进度' : status ? stages[status] : '正在读取任务进度'}</strong>
          {record && <div className="converter-file">
            <span>{record.title}.{ready ? 'azw3' : 'epub'}</span>
            <span>{fileSize(record.size ?? record.source_size)}</span>
          </div>}
          {!done && !error && <span>可以保留此页面链接，稍后回来下载。</span>}
          {repaired && <span>已按原书导航修复 {record.repaired_links} 处目录链接，原文件未修改。</span>}
          {ready && record?.expires && <span>已通过 EPUBCheck 校验 · 可下载至 {new Date(record.expires * 1000)
            .toLocaleString('zh-CN', {month:'long', day:'numeric', hour:'2-digit', minute:'2-digit'})}</span>}
        </div>}
        {(error || record?.error) && <p className="error" role="alert">{error || record?.error}</p>}
        <div className="converter-actions">
          {!id && (uploading ?
            <button type="button" className="button secondary" onClick={() => request.current?.abort()}>取消上传</button> :
            <button type="button" className="button primary" disabled={!file} onClick={convert}>开始转换<ArrowRight size={17}/></button>)}
          {id && error && <button type="button" className="button secondary" onClick={() => {
            setError(''); setAttempt(a => a+1)
          }}><RefreshCw size={16}/>重试</button>}
          {ready && <>
            <a className="button primary" href={base + '/download/book.azw3'} download><Download size={17}/>下载 AZW3</a>
            <KindleTransfer base={base}/>
          </>}
          {id && (done || error) && <button type="button" className="button secondary" onClick={reset}>
            {ready ? '转换另一本' : '重新选择'}</button>}
          {record?.report && !repaired && <a className="converter-report" href={base + '/epubcheck.txt'} download>校验报告</a>}
        </div>
        {repaired && <div className="converter-reports">
          <a className="converter-report" href={base + '/download/repaired.epub'} download>下载修复后的 EPUB</a>
          <a className="converter-report" href={base + '/epubcheck.txt'} download>复检报告</a>
          <a className="converter-report" href={base + '/epubcheck.txt?original=true'} download>原始报告</a>
        </div>}
      </section>
      <div className="converter-info">
        <LockKeyhole size={16} aria-hidden/>
        <span>请使用有权转换的 EPUB。文件仅在本机处理，任务结束 24 小时后自动清理。</span>
      </div>
      {ready && <div className="converter-info"><Tablet size={16} aria-hidden/>
        <span>手动导入时，用数据线连接 Kindle，将 AZW3 复制到 documents 文件夹，再安全弹出设备。</span>
      </div>}
    </main>
  </div>
}
