import {useRef, useState} from 'react'
import {Usb} from 'lucide-react'

type PickerWindow = Window & {
  showDirectoryPicker?: (options: {id: string; mode: 'readwrite'}) => Promise<FileSystemDirectoryHandle>
}
type Transfer = {filename: string; edition: string; thumbnail: {name: string; jpeg: string} | null}

async function checkedFetch(url: string) {
  const response = await fetch(url, {cache: 'no-store'})
  if (!response.ok) {
    const detail = await response.json().catch(() => null)
    throw new Error(detail?.detail ?? '读取导出文件失败，请重试。')
  }
  return response
}

export function KindleTransfer({job}: {job: string}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const picker = (window as PickerWindow).showDirectoryPicker
  const base = '/api/jobs/' + job
  const endpoint = base + '/kindle-usb'

  async function transfer() {
    if (!picker || busy) return
    setBusy(true)
    setStatus('')
    try {
      const root = await picker.call(window, {id: 'bookforge-kindle', mode: 'readwrite'})
      let documents: FileSystemDirectoryHandle
      let system: FileSystemDirectoryHandle
      try {
        documents = await root.getDirectoryHandle('documents')
        system = await root.getDirectoryHandle('system')
      } catch (error) {
        if (error instanceof DOMException && error.name === 'NotFoundError') {
          throw new Error('请选择包含 documents 和 system 的 Kindle 磁盘根目录。')
        }
        throw error
      }
      setStatus('正在读取已导出的书籍…')
      const plan: Transfer = await (await checkedFetch(endpoint)).json()
      const book = await checkedFetch(base + '/download/book.azw3?edition=' + encodeURIComponent(plan.edition))
      if (!book.body) throw new Error('书籍下载中断，请重试。')
      // Finish the thumbnail before publishing the book to the reader's indexer.
      if (plan.thumbnail) {
        setStatus('正在写入封面缩略图…')
        const folder = await system.getDirectoryHandle('thumbnails', {create: true})
        const cover = await folder.getFileHandle(plan.thumbnail.name, {create: true})
        const jpeg = Uint8Array.from(atob(plan.thumbnail.jpeg), c => c.charCodeAt(0))
        await new Blob([jpeg]).stream().pipeTo(await cover.createWritable())
      }
      setStatus('正在写入书籍，请保持 USB 连接…')
      const target = await documents.getFileHandle(plan.filename, {create: true})
      await book.body.pipeTo(await target.createWritable())
      setStatus(plan.thumbnail ? '书籍和封面缩略图已写入，可以安全弹出 Kindle。'
        : '书籍已写入，可以安全弹出 Kindle。这份导出没有可用的封面缩略图。')
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') setStatus('已取消选择。')
      else if (err instanceof DOMException) setStatus('无法写入所选磁盘。请检查 USB 连接和写入权限，或下载 USB 导入包。')
      else setStatus(err instanceof Error ? err.message : '传输失败，请重试。')
    } finally {
      setBusy(false)
    }
  }

  return <><button className="button secondary" type="button" onClick={() => {
    setStatus('')
    dialog.current?.showModal()
  }}><Usb size={16} />传到 Kindle</button>
    <dialog className="upload-dialog" ref={dialog} aria-labelledby="kindle-transfer-title"
      onCancel={e => { if (busy) e.preventDefault() }}>
      <form method="dialog">
        <h2 id="kindle-transfer-title">通过 USB 传到 Kindle</h2>
        {picker && <><p>用 USB 数据线连接 Kindle，选择 Kindle 磁盘根目录。再次传输会更新本项目通过工作台写入的书籍。</p>
          <button className="button primary" type="button" disabled={busy} onClick={() => void transfer()}>选择 Kindle 磁盘并写入</button></>}
        <p>下载 USB 导入包后，可将书籍复制到 Kindle 的 documents 文件夹，封面缩略图复制到 system/thumbnails 文件夹。</p>
        <a className="button secondary" href={endpoint + '?archive=true'} download>下载 USB 导入包</a>
        <p role="status" aria-live="polite">{status}</p>
        <div className="dialog-actions"><button type="submit" className="button secondary" disabled={busy}>关闭</button></div>
      </form>
    </dialog></>
}
