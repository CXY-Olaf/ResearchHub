import LoadingState from './LoadingState'
import { useEffect, useState } from 'react'
import { api, post } from './api'
import type { HubStatus, Report, Taxonomy } from './types'
import { isActive, parseRoute } from './utils'
import ReportView from './ReportView'
import ReportActions from './ReportActions'
import ConfirmAction from './ConfirmAction'
import HelpHint from './HelpHint'
import TodayTasks from './TodayTasks'

type Common = { taxonomy: Taxonomy; version: number; busy: boolean; run: (f: () => Promise<any>, success?: string) => Promise<any> }

function Briefing({ report, taxonomy, busy, run, archive = false, onDeleted }: Common & { report: Report; archive?: boolean; onDeleted?: () => void }) {
  const reviewedCount = Array.isArray(report.reviewed_items) ? report.reviewed_items.length : report.reviewed_count ?? report.summary?.reviewed_count ?? report.items?.length ?? 0
  return <article className="daily-briefing">
    <header className="briefing-cover"><div className="briefing-kicker"><time>{report.report_date}</time></div><h1>每日粗读 PDF</h1><p className="briefing-subtitle">{reviewedCount} 篇</p><ReportActions report={report} busy={busy} run={run} archive={archive} onDeleted={onDeleted} /></header>
    <details className="report-paper-details"><summary>论文列表</summary><ReportView report={report} taxonomy={taxonomy} /></details>
  </article>
}

export function Today({ status, version, busy, createJob, cancelJob, startHistory }: Common & { status: HubStatus | null; createJob: (kind?: string, refreshReport?: boolean) => any; cancelJob: (id: string) => void; startHistory: (days: number) => void }) {
  return <TodayTasks status={status} version={version} busy={busy} createJob={createJob} cancelJob={cancelJob} startHistory={startHistory} />
}

export function Archive({ taxonomy, version, busy, run }: Common) {
  const [items, setItems] = useState<Report[]>([])
  const [selected, setSelected] = useState(new URLSearchParams(parseRoute().query).get('date') || '')
  const [revision, setRevision] = useState(new URLSearchParams(parseRoute().query).get('revision') || '')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [managing, setManaging] = useState(false)
  const [checked, setChecked] = useState<string[]>([])
  const [deleting, setDeleting] = useState(false)
  useEffect(() => { const change = () => { const query = new URLSearchParams(parseRoute().query); setSelected(query.get('date') || ''); setRevision(query.get('revision') || '') }; window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  useEffect(() => { api('/reports').then(value => { setItems(value.items || []); setError('') }).catch(e => setError(e.message)).finally(() => setLoading(false)) }, [version])
  useEffect(() => {
    setReport(null); setError('')
    if (!selected) return
    let live = true
    api<Report>(`/reports/${selected}${revision ? `?revision=${encodeURIComponent(revision)}` : ''}`).then(value => { if (live) setReport(value) }).catch(e => { if (live) setError(e.message) })
    return () => { live = false }
  }, [selected, revision, version])
  const choose = (date: string) => { setSelected(date); window.location.hash = date ? `archive?date=${date}` : 'archive'; window.scrollTo({ top: 0 }) }
  const removed = () => { choose(''); setChecked([]) }
  const removeDates = async () => { const result = await run(() => post('/reports/batch-delete', { dates: checked, confirmed: true }), '所选归档已删除。'); setDeleting(false); if (result) setChecked([]) }
  const groups = new Map<string, Report[]>()
  items.forEach(item => { const month = item.report_date.slice(0, 7); groups.set(month, [...(groups.get(month) || []), item]) })
  return <div className="briefing-page">
    {selected ? <><div className="briefing-topline"><button className="text-button" onClick={() => choose('')}>← 返回历史归档</button><label className="briefing-date-select"><span className="sr-only">切换归档日期</span><input aria-label="切换归档日期" type="date" value={selected} onChange={e => choose(e.target.value)} /></label></div>{report ? <Briefing report={report} taxonomy={taxonomy} version={version} busy={busy} run={run} archive onDeleted={removed} /> : !error && <LoadingState>正在读取汇报…</LoadingState>}</> : <>
      <header className="page-heading"><div className="workspace-title"><h1>历史归档</h1><HelpHint label="历史归档">这里按日期保存每日报告。独立回查的 PDF 可在“任务与来源”找到；点击某一天才会进入具体文件。</HelpHint></div><label className="date-picker"><span className="sr-only">查找日期</span><input aria-label="按日期查找报告" type="date" onChange={e => choose(e.target.value)} /></label></header>
      <div className="archive-list-toolbar"><span>{items.length} 天汇报</span>{items.length > 0 && <button className="text-button" onClick={() => { setManaging(!managing); setChecked([]) }}>{managing ? '完成管理' : '管理归档'}</button>}</div>
      {managing && <div className="management-toolbar"><label className="checkbox-line"><input type="checkbox" aria-label="全选日期" checked={items.length > 0 && checked.length === items.length} onChange={e => setChecked(e.target.checked ? items.map(item => item.report_date) : [])} />全选日期</label><span>已选 {checked.length} 天</span><button className="button small danger-text" disabled={busy || !checked.length} onClick={() => setDeleting(true)}>删除所选归档</button></div>}
      {loading ? <LoadingState>加载中…</LoadingState> : !items.length ? <div className="empty"><h2>暂无归档</h2><a href="#today">今日任务</a></div> : [...groups].map(([month, days]) => <section className="briefing-archive-month" key={month}><h2>{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</h2>{days.map(item => <div className="briefing-archive-entry" key={item.report_date}>{managing && <input type="checkbox" aria-label={`选择 ${item.report_date}`} checked={checked.includes(item.report_date)} onChange={e => setChecked(e.target.checked ? [...checked, item.report_date] : checked.filter(date => date !== item.report_date))} />}<button className="briefing-archive-row" onClick={() => choose(item.report_date)}><span className="briefing-archive-day">{item.report_date.slice(8)}</span><span className="briefing-archive-title"><strong>每日粗读 PDF</strong><span>{item.reviewed_count ?? item.summary?.reviewed_count ?? item.recommendation_count ?? 0} 篇</span></span><span aria-hidden="true">→</span></button></div>)}</section>)}
    </>}{error && <p className="error-text" role="alert">{error}</p>}
    {deleting && <ConfirmAction title={`删除所选 ${checked.length} 天归档？`} busy={busy} onCancel={() => setDeleting(false)} onConfirm={removeDates}><p>汇报及其文件将被永久删除，论文库和研究笔记保留。</p></ConfirmAction>}
  </div>
}
