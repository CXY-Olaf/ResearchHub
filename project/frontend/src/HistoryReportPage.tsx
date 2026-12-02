import { useEffect, useState } from 'react'
import { api } from './api'
import type { Report, Taxonomy } from './types'
import { fmtDate } from './utils'
import LoadingState from './LoadingState'
import ReportView from './ReportView'
import ReportActions from './ReportActions'

export default function HistoryReportPage({ id, taxonomy, version, busy, run }: {
  id: string; taxonomy: Taxonomy; version: number; busy: boolean;
  run: (f: () => Promise<any>, success?: string) => Promise<any>;
}) {
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { let live = true; setReport(null); setError(''); api<Report>(`/history-reports/${encodeURIComponent(id)}`).then(value => { if (live) setReport(value) }).catch(e => { if (live) setError(e.message) }); return () => { live = false } }, [id, version])
  return <div className="briefing-page"><div className="briefing-topline"><a href={`#tasks?job=${encodeURIComponent(id)}`}>← 返回任务</a></div>{error ? <p role="alert" className="error-text">{error}</p> : report ? <article className="daily-briefing"><header className="briefing-cover"><div className="briefing-kicker"><time>{fmtDate(report.created_at, true)}</time></div><h1>{report.report_kind === 'import' ? '上传论文粗读' : '历史回查 PDF'}</h1><p className="briefing-subtitle">{report.report_kind !== 'import' && `${report.history_days} 天`}<span>{report.reviewed_count ?? report.reviewed_items?.length ?? 0} 篇</span></p><ReportActions report={report} busy={busy} run={run} archive onDeleted={() => { window.location.hash = 'tasks' }} /></header><details className="report-paper-details"><summary>论文列表</summary><ReportView report={report} taxonomy={taxonomy} /></details></article> : <LoadingState>加载中…</LoadingState>}</div>
}
