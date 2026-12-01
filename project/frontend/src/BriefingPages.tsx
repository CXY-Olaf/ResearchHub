import LoadingState from './LoadingState'
import { useEffect, useState } from 'react'
import { api, post } from './api'
import type { HubStatus, Report, Taxonomy } from './types'
import { isActive, parseRoute } from './utils'
import ReportView from './ReportView'
import ReportActions from './ReportActions'
import ConfirmAction from './ConfirmAction'

type Common = { taxonomy: Taxonomy; version: number; busy: boolean; run: (f: () => Promise<any>, success?: string) => Promise<any> }

function Briefing({ report, taxonomy, busy, run, archive = false, onDeleted }: Common & { report: Report; archive?: boolean; onDeleted?: () => void }) {
  const reviewedCount = Array.isArray(report.reviewed_items) ? report.reviewed_items.length : report.reviewed_count ?? report.summary?.reviewed_count ?? report.items?.length ?? 0
  return <article className="daily-briefing">
    <header className="briefing-cover"><div className="briefing-kicker"><time>{report.report_date}</time><span className="archived-indicator">已归档</span></div><h1>{archive ? '粗读汇报' : '今日汇报'}</h1><p className="briefing-subtitle">{reviewedCount} 篇粗读<span>{report.items?.length || 0} 篇优先推荐</span><span>新增 {report.summary?.new_papers || 0} 篇</span>{report.summary?.updates > 0 && <span>更新 {report.summary.updates} 项</span>}</p><ReportActions report={report} busy={busy} run={run} archive={archive} onDeleted={onDeleted} /></header>
    {!archive && reviewedCount === 0 && !report.selection?.pending_review_count && <div className="coarse-review-repair"><p>可从论文库恢复已有中文介绍与标签的粗读记录；不会自动调用 AI 补写。</p><button className="button small" disabled={busy} onClick={() => run(() => post(`/reports/${report.report_date}/reconcile-library`), '已恢复可用的粗读记录，原归档仍保留。')}>补齐论文库粗读</button></div>}
    <ReportView report={report} taxonomy={taxonomy} />
  </article>
}

export function Today({ status, taxonomy, version, busy, run, createJob, cancelJob }: Common & { status: HubStatus | null; createJob: (kind?: string, refreshReport?: boolean) => any; cancelJob: (id: string) => void }) {
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const date = status?.today
  const active = status?.active_job
  useEffect(() => {
    if (!date) return
    let live = true
    api<Report>(`/reports/${date}`).then(value => { if (live) { setReport(value); setError('') } }).catch(e => { if (live) { if (/404|尚无|不存在/i.test(e.message)) { setReport(null); setError('') } else setError(e.message) } }).finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [date, status?.latest_report?.revision_id, active?.status, version])
  return <div className="briefing-page">
    {report && <div className="briefing-topline"><span>每日研究简报</span><button className="text-button" title="保留已有汇报，只分析新增或变化的资料" disabled={busy || isActive(active)} onClick={() => createJob('daily', true)}>检查新增 <span aria-hidden="true">↻</span></button></div>}
    {error && <p className="error-text" role="alert">{error}</p>}
    {isActive(active) && active && <div className="briefing-progress" role="status"><span>{active.kind === 'daily' ? '正在整理今日资料…' : active.kind === 'historical' ? '正在补检历史论文…' : '有任务正在运行'}</span><a href={`#tasks?job=${encodeURIComponent(active.id)}`}>查看进度</a><button className="text-button" disabled={busy || active.cancel_requested} onClick={() => cancelJob(active.id)}>{active.cancel_requested ? '正在停止' : '停止'}</button></div>}
    {report ? <Briefing report={report} taxonomy={taxonomy} version={version} busy={busy} run={run} /> : loading ? <LoadingState>正在读取今日汇报…</LoadingState> : <section className="briefing-start"><time>{date}</time><h1>今日汇报</h1><p>收集相关论文，整理简介与分类，保存为今天的粗读汇报。</p><button className="button primary" disabled={!status || busy || isActive(active)} onClick={() => createJob()}>生成今日汇报</button>{status?.model && !status.model.configured && <p><a href="#api">配置 AI 接口</a></p>}{status?.latest_report && <a className="briefing-previous" href={`#archive?date=${status.latest_report.report_date}`}>阅读上次汇报 · {status.latest_report.report_date} →</a>}</section>}
  </div>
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
      <header className="page-heading"><div><h1>历史归档</h1><p className="small-muted">按日期回看每天的论文与粗读介绍。</p></div><label className="date-picker">查找日期<input aria-label="按日期查找报告" type="date" onChange={e => choose(e.target.value)} /></label></header>
      <div className="archive-list-toolbar"><span>{items.length} 天汇报</span>{items.length > 0 && <button className="text-button" onClick={() => { setManaging(!managing); setChecked([]) }}>{managing ? '完成管理' : '管理归档'}</button>}</div>
      {managing && <div className="management-toolbar"><label className="checkbox-line"><input type="checkbox" aria-label="全选日期" checked={items.length > 0 && checked.length === items.length} onChange={e => setChecked(e.target.checked ? items.map(item => item.report_date) : [])} />全选日期</label><span>已选 {checked.length} 天</span><button className="button small danger-text" disabled={busy || !checked.length} onClick={() => setDeleting(true)}>删除所选归档</button></div>}
      {loading ? <LoadingState>正在读取归档…</LoadingState> : !items.length ? <div className="empty"><h2>还没有归档</h2><p>今日汇报完成后会自动保存在这里。</p><a href="#today">前往今日汇报</a></div> : [...groups].map(([month, days]) => <section className="briefing-archive-month" key={month}><h2>{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</h2>{days.map(item => <div className="briefing-archive-entry" key={item.report_date}>{managing && <input type="checkbox" aria-label={`选择 ${item.report_date}`} checked={checked.includes(item.report_date)} onChange={e => setChecked(e.target.checked ? [...checked, item.report_date] : checked.filter(date => date !== item.report_date))} />}<button className="briefing-archive-row" onClick={() => choose(item.report_date)}><span className="briefing-archive-day">{item.report_date.slice(8)}</span><span className="briefing-archive-title"><strong>每日粗读汇报</strong><span>{item.reviewed_count ?? item.summary?.reviewed_count ?? item.recommendation_count ?? 0} 篇粗读 · {item.recommendation_count ?? 0} 篇优先推荐 · 新增 {item.summary?.new_papers || 0} 篇{item.summary?.updates > 0 ? ` · 更新 ${item.summary.updates} 项` : ''}</span></span><span className="archived-indicator">已归档</span><span aria-hidden="true">→</span></button></div>)}</section>)}
    </>}{error && <p className="error-text" role="alert">{error}</p>}
    {deleting && <ConfirmAction title={`删除所选 ${checked.length} 天归档？`} busy={busy} onCancel={() => setDeleting(false)} onConfirm={removeDates}><p>汇报及其文件将被永久删除，论文库和研究笔记保留。</p></ConfirmAction>}
  </div>
}
