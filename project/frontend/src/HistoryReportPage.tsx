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
  return <div className="briefing-page"><div className="briefing-topline"><a href={`#tasks?job=${encodeURIComponent(id)}`}>← 返回本次回查任务</a></div>{error ? <p role="alert" className="error-text">{error}</p> : report ? <article className="daily-briefing"><header className="briefing-cover"><div className="briefing-kicker"><time>{fmtDate(report.created_at, true)}</time><span>独立回查结果</span></div><h1>历史回查粗读汇报</h1><p className="briefing-subtitle">回查 {report.history_days} 天<span>{report.reviewed_count ?? report.reviewed_items?.length ?? 0} 篇粗读</span>{report.window_start && <span>{fmtDate(report.window_start)} 至 {fmtDate(report.window_end)}</span>}</p><ReportActions report={report} busy={busy} run={run} archive onDeleted={() => { window.location.hash = 'tasks' }} /></header><ReportView report={report} taxonomy={taxonomy} /></article> : <LoadingState>正在读取本次回查结果…</LoadingState>}</div>
}
