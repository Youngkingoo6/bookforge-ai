import {useEffect, useRef, useState} from 'react'
import {Download} from 'lucide-react'

type Transfer =
  | {state: 'active'; received: number; total?: number}
  | {state: 'complete' | 'error'; message: string}

export function ProjectDownload({id, title, format = 'azw3'}: {id: string; title: string; format?: 'azw3' | 'epub'}) {
  const label = format === 'azw3' ? '下载 Kindle 版' : '下载 EPUB'
  const request = useRef<XMLHttpRequest | null>(null)
  const [transfer, setTransfer] = useState<Transfer | null>(null)
  const active = transfer?.state === 'active' ? transfer : null
  const percent = active?.total ? Math.min(99, Math.floor(100 * active.received / active.total)) : undefined

  useEffect(() => () => {
    const pending = request.current
    if (pending) {
      pending.onload = null
      pending.onerror = null
      pending.onprogress = null
      pending.abort()
    }
  }, [])

  function download() {
    if (request.current) return
    const xhr = new XMLHttpRequest()
    request.current = xhr
    setTransfer({state: 'active', received: 0})

    const fail = (message: string) => {
      request.current = null
      setTransfer({state: 'error', message})
    }
    xhr.open('GET', `/api/jobs/${encodeURIComponent(id)}/download/book.${format}`)
    xhr.setRequestHeader('Cache-Control', 'no-cache')
    xhr.responseType = 'blob'
    xhr.onprogress = event => setTransfer({
      state: 'active', received: event.loaded, total: event.lengthComputable ? event.total : undefined,
    })
    xhr.onerror = () => fail('连接中断，请重试。')
    xhr.onload = () => {
      if (xhr.status !== 200 || !xhr.response?.size) {
        fail(xhr.status === 404 ? '该版本暂不可下载，请重新导出。' : '下载失败，请重试。')
        return
      }
      const file = URL.createObjectURL(xhr.response)
      const link = document.createElement('a')
      link.href = file
      link.download = (title.replace(/[<>:"/\\|?*\x00-\x1f]/g, '-').trim().slice(0, 100) || 'BookForge') + '.' + format
      document.body.append(link)
      link.click()
      link.remove()
      // Let the browser start saving before releasing the downloaded blob.
      window.setTimeout(() => URL.revokeObjectURL(file), 60_000)
      request.current = null
      setTransfer({state: 'complete', message: '接收完成，已交给浏览器保存。'})
    }
    xhr.send()
  }

  return <div className="project-download">
    <button type="button" className="button secondary project-download-button"
      aria-label={`${label} ${title}`} title={label} disabled={!!active} onClick={download}>
      <Download size={16} aria-hidden />
      <span>{active ? '下载中' : label}</span>
    </button>
    {active && <div className="project-download-progress">
      <progress aria-label={`${title}下载进度`} max={100} value={percent} />
      <span>{percent !== undefined ? `${percent}%` : active.received ? `${(active.received / 1048576).toFixed(1)} MB` : '正在连接'}</span>
    </div>}
    {transfer && transfer.state !== 'active' &&
      <small className={transfer.state === 'error' ? 'project-download-error' : ''} role="status">{transfer.message}</small>}
  </div>
}
