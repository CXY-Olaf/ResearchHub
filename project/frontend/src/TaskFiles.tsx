import { useState } from 'react'
import type { Obj, Report } from './types'
import { post } from './api'
import { downloadReport } from './ReportActions'
import HelpHint from './HelpHint'

export function taskReport(task: Obj): Report {
  return { report_date: task.record_date || task.report_date, revision_id: task.report_revision,
    job_id: task.id, report_kind: ['historical', 'import'].includes(task.kind) ? task.kind : 'daily' }
}

export default function TaskFiles({ task, onError }: { task: Obj; onError: (message: string) => void }) {
  const [working, setWorking] = useState(false)
  const perform = async (folder = false) => {
    if (working) return
    setWorking(true); onError('')
    try {
      const report = taskReport(task)
      if (folder) await post(['historical', 'import'].includes(task.kind) ? `/history-reports/${task.id}/open-folder` : `/reports/${report.report_date}/open-folder?revision=${encodeURIComponent(report.revision_id)}`)
      else await downloadReport(report)
    } catch (error) { onError((error as Error).message) } finally { setWorking(false) }
  }
  if (['reading', 'document'].includes(task.kind)) return <a className="button small" href={`#documents?kind=deep${task.paper_title ? '&q=' + encodeURIComponent(task.paper_title) : ''}`}>文件</a>
  if (!task.report_revision || !task.reviewed_count) return task.report_revision ? <HelpHint label="PDF 尚不可用">这次任务尚无完成的粗读。可在任务进度中重试。</HelpHint> : null
  return <div className="task-file-actions"><button className="button small primary" disabled={working} onClick={() => perform()}>{working ? '准备中…' : '下载 PDF'}</button><button className="icon-button task-folder-button" title="打开文件夹" aria-label="打开文件夹" disabled={working} onClick={() => perform(true)}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M3 7V5h6l2 2h10v13H3z" /></svg></button></div>
}
