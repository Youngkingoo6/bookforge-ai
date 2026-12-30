import { DeviceStatus, useDevices, type Devices } from './Devices'
import type { Job } from './main'

const actionNames: Record<string, string> = {
  prepare: '解析', review: '保存复核', undo: '撤回修订', export: '导出',
}
const processingStages: Record<string, string> = {
  queued: '等待处理', starting: '加载模型', layout: '分析版面', extracting: '提取内容',
  recognizing: '识别文字和图表', saving_batch: '整理识别结果', preparing_preview: '生成 EPUB 预览',
  exporting: '导出和校验电子书', processing: '处理中',
}
function duration(seconds: number) {
  const minutes = Math.floor(seconds / 60)
  return (minutes ? minutes + ' 分 ' : '') + seconds % 60 + ' 秒'
}

function queueState(task: Job['task_progress'], devices: Devices | null | undefined) {
  if (task?.pending_dispatch) return '等待调度器将任务送入处理队列'
  if (task?.running_jobs || task?.earlier_jobs) return [
    task.running_jobs && ('有 ' + task.running_jobs + ' 个任务正在处理'),
    task.earlier_jobs && (task.earlier_jobs + ' 个任务更早入队'),
  ].filter(Boolean).join('，')
  if (devices && !devices.primary) return '任务已入队，主处理进程暂未响应'
  return '任务已入队，等待处理进程接收'
}

function LiveStatus({job}: {job:Job}) {
  const devices = useDevices()
  const task = job.task_progress
  return <>
    {job.status === 'queued' && <p className="queue-state" role="status">{queueState(task,devices)}
      {task?.queued_seconds != null && ' · 已等待 ' + duration(task.queued_seconds)}</p>}
    {job.scan_mode && job.scan_progress && <DeviceStatus devices={devices} mode={job.scan_mode} running={job.status === 'running'}/>}
  </>
}

export function TaskProgress({job, compact=false}: {job: Job; compact?: boolean}) {
  const task = job.task_progress
  const scan = job.scan_progress
  const queued = job.status === 'queued'
  const batches = queued ? [] : task?.batches ?? (task?.batch ? [task.batch] : [])
  const stage = task?.stage ?? (queued ? 'queued' : 'processing')
  const stageLabel = batches.length > 1 ? batches.length + ' 张 GPU 并行识别' : processingStages[stage] ?? '处理中'
  const extracted = batches.reduce((sum,batch) => sum + (batch.extracted ?? 0),0)
  const done = scan ? Math.min(scan.total,scan.completed + extracted) : 0
  const percent = scan && scan.total > 0 ? (100 * done / scan.total).toFixed(1) + '%' : ''
  const progress = scan && <>
    <progress aria-label="OCR 处理进度" max={scan.total} value={done} />
    <span>已保存 {scan.completed} / {scan.total} 页</span>
  </>
  if (compact) return <span className="task-progress task-progress-compact">
    <span className="task-stage">{stageLabel} {percent}</span>{progress}
    {queued && task?.queued_seconds != null && <span>已等待 {duration(task.queued_seconds)}</span>}
    {scan?.remaining_seconds != null && <span>OCR 剩余约 {duration(scan.remaining_seconds)}</span>}
  </span>
  const title = scan ? (job.scan_mode === 'advanced' ? 'Advanced（GPU）' : 'Basic（CPU）') : actionNames[job.action]
  const step = queued ? 1 : stage === 'starting' && !scan?.completed ? 2 : stage === 'preparing_preview' ? 4 : 3
  return <section className="process-details" aria-label="处理进度">
    <header><strong role="status">{title} · {stageLabel}</strong>
      {percent && <strong>OCR 提取 {percent}</strong>}</header>
    {scan && <ol className="process-steps">
      {['上传完成','排队','加载模型','识别','生成预览','待复核'].map((label,i) =>
        <li key={label} aria-current={i === step ? 'step' : undefined} className={i < step ? 'done' : ''}>{label}</li>)}
    </ol>}
    <div className="process-numbers">
      {progress || (!queued && <progress aria-label={title + '进度'}/>)}
      {task?.elapsed_seconds != null && <span>已用时 {duration(task.elapsed_seconds)}</span>}
      {scan && !queued && done < scan.total && <span>{scan.remaining_seconds != null ?
        'OCR 剩余约 ' + duration(scan.remaining_seconds) : '正在估算 OCR 耗时'}</span>}
    </div>
    {batches.length > 0 && <div className="process-batches">
      {batches.map(batch => <div key={batch.first}>
        <strong>{batch.gpu !== undefined ? 'GPU ' + batch.gpu : job.scan_mode === 'basic' ? 'CPU' : '本批'}</strong>
        <span>第 {batch.first}{batch.first !== batch.last && '–' + batch.last} 页</span>
        {batch.stage && <span>{processingStages[batch.stage]}</span>}
        {batch.extracted !== undefined && <span>本批已提取 {batch.extracted} / {batch.last - batch.first + 1} 页</span>}
      </div>)}
    </div>}
    {(queued || scan) && <LiveStatus key={job.status} job={job}/>}
  </section>
}
