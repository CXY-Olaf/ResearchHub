import { useState } from 'react'
import { api, post } from './api'
import type { Report } from './types'
import ConfirmAction from './ConfirmAction'

export async function downloadReport(report: Report) {
  const historical = ['historical', 'import'].includes(report.report_kind)
  const response = await fetch(historical ? `/api/history-reports/${report.job_id}/export?format=pdf` : `/api/reports/${report.report_date}/export?format=pdf&revision=${encodeURIComponent(report.revision_id)}`)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : '粗读 PDF 暂时无法生成，请稍后重试。')
  }
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url; link.download = `${report.report_date}-${report.report_kind === 'import' ? '上传论文-' : historical ? `回查-${String(report.job_id).slice(-6)}-` : ''}粗读汇报.pdf`
  document.body.appendChild(link); link.click(); link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}

export default function ReportActions({ report, busy, run, onDeleted, archive = false }: { report: Report; busy: boolean; run: (f: () => Promise<any>, success?: string) => Promise<any>; onDeleted?: () => void; archive?: boolean }) {
  const [deleting, setDeleting] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const historical = ['historical', 'import'].includes(report.report_kind)
  const download = async () => { setDownloading(true); try { await run(() => downloadReport(report)) } finally { setDownloading(false) } }
  const remove = async () => {
    const value = await run(() => api(historical ? `/history-reports/${report.job_id}` : `/reports/${report.report_date}`, { method: 'DELETE', body: JSON.stringify({ confirmed: true }) }), historical ? '本次粗读结果已删除，其他任务结果保留。' : '当天归档已删除，论文和笔记保留。')
    setDeleting(false); if (value) onDeleted?.()
  }
  return <><div className="briefing-actions"><button className="button primary" disabled={busy || downloading} onClick={download}>{downloading ? '正在准备 PDF…' : '下载粗读 PDF'}</button>{!archive && !historical && <a className="button" href="#archive">查看历史归档</a>}{archive && <button className="button" disabled={busy} onClick={() => run(() => post(historical ? `/history-reports/${report.job_id}/open-folder` : `/reports/${report.report_date}/open-folder?revision=${encodeURIComponent(report.revision_id)}`), '已打开汇报所在文件夹。')}>打开文件夹</button>}
    {archive && <details className="briefing-manage"><summary aria-label="归档操作" title="归档操作">···</summary><button className="text-button danger-text" disabled={busy} onClick={() => setDeleting(true)}>{historical ? '删除本次粗读结果' : '删除当天归档'}</button></details>}</div>
    {deleting && <ConfirmAction title={historical ? '删除本次粗读结果？' : `删除 ${report.report_date} 的归档？`} busy={busy} onCancel={() => setDeleting(false)} onConfirm={remove}><p>{historical ? '只删除这次任务的汇报和文件，其他任务结果、论文和笔记保留。' : '当天汇报及其文件会被永久删除，论文库和研究笔记保留。'}</p></ConfirmAction>}
  </>
}
