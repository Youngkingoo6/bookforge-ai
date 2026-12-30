import { useEffect, useState } from 'react'
import { Cpu, Microchip } from 'lucide-react'

type Card = {index: number; name?: string; used_mib?: number; free_mib?: number; total_mib?: number; utilization?: number}
export type Devices = {
  primary: boolean; expected_gpus: number; gpus: Card[]
  queued: number; running: number; basic: boolean; advanced: boolean
}

export function useDevices() {
  const [devices, setDevices] = useState<Devices | null>()
  useEffect(() => {
    const ctrl = new AbortController()
    let timer: number
    async function poll() {
      try {
        const response = await fetch('/api/devices', {signal:ctrl.signal, cache:'no-store'})
        if (!response.ok) throw new Error()
        const data = await response.json()
        if (!ctrl.signal.aborted) setDevices(data)
      } catch {
        if (!ctrl.signal.aborted) setDevices(null)
      }
      if (!ctrl.signal.aborted) timer = window.setTimeout(poll, 6000)
    }
    void poll()
    return () => { ctrl.abort(); clearTimeout(timer) }
  }, [])
  return devices
}

export function DeviceStatus({devices, mode, running}: {running?: boolean; devices: Devices | undefined | null; mode: 'advanced' | 'basic'}) {
  const gpu = mode === 'advanced'
  if (!devices) return <div className="device-status" role="status">
    {devices === null ? '暂时无法读取设备状态' : '正在检查设备…'}
  </div>
  return <section className="device-status" aria-label="设备状态">
    <div className="device-title">{gpu ? <Microchip size={15}/> : <Cpu size={15}/>}
      <strong>{gpu ? 'GPU · Vulkan' : 'CPU · ONNX'}</strong>
      <span>{!devices[mode] ? '模型未配置' : !devices.primary ? (running ? '正在刷新设备状态' : '主进程暂未响应') :
        devices.running || devices.queued ? devices.running + ' 个运行中 · ' + devices.queued + ' 个排队' : '工作台队列空闲'}</span>
    </div>
    {gpu && devices.gpus.map(card => <div key={card.index} className="device-detail">
      <span>GPU {card.index} · {card.name || '未读到设备详情'}</span>
      {card.free_mib != null && <span title={'已用 ' + card.used_mib + ' MiB / ' + card.total_mib + ' MiB'}>
        可用 {(card.free_mib / 1024).toFixed(1)} GiB{card.utilization != null && ' · 负载 ' + card.utilization + '%'}</span>}
    </div>)}
    {gpu && devices.expected_gpus > devices.gpus.length && <span>已响应 {devices.gpus.length} / {devices.expected_gpus} 个 GPU 进程</span>}
  </section>
}
