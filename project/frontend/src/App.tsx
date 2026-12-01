import LoadingState from './LoadingState'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, patch, post, jobKey } from './api'
import type { HubStatus, Job, Obj, Report, Tag, Taxonomy, Work } from './types'
import { array, elapsed, fmtDate, isActive, label, parseRoute, safeUrl, textValue } from './utils'
import ModelConfigPage from './ModelConfigPage'
import { Today, Archive } from './BriefingPages'
import HelpPage from './HelpPage'
import Settings from './SettingsPage'
import { PaperDocuments } from './DocumentsPanel'
import PromptRunHistory from './PromptRunHistory'
import ConfirmAction from './ConfirmAction'
import { readPageSize, savePageSize } from './library-preferences'
import DesktopControls from './DesktopControls'
import TaskHistoryPage from './TaskHistoryPage'
import DocumentsPage from './ReadingDocumentsPage'
import ReadingSelection from './ReadingSelection'
import Library from './LibraryPage'
import EmptyState from './EmptyState'
import { sourceCoverageText } from './source-coverage'
import { coarseReportHref } from './coarse-review'
import HistoryReportPage from './HistoryReportPage'
import NewHistoryTask from './NewHistoryTask'
import TaskFiles from './TaskFiles'
import HelpHint from './HelpHint'

const emptyTaxonomy: Taxonomy = { domain: [], task: [], method: [] }
const nav = [{ id: 'today', name: '今日任务', icon: 'sun' }, { id: 'archive', name: '历史归档', icon: 'archive' }, { id: 'papers', name: '论文库', icon: 'book' }, { id: 'documents', name: '文档与下载', icon: 'file' }, { id: 'tasks', name: '任务与来源', icon: 'activity' }, { id: 'api', name: 'API 接口', icon: 'connection' }, { id: 'settings', name: '设置', icon: 'settings' }]
const axes = ['domain', 'task', 'method'] as const
const axisNames = { domain: '研究领域', task: '任务目标', method: '方法机制' }
const readStates = ['unread', 'read', 'favorite', 'later', 'irrelevant']
const capabilityNames: Obj = { continuous_input: '持续输入', streaming_output: '流式输出', receives_during_output: '输出时接收新证据', modifies_response: '依据新证据修改响应' }
const stages = ['检索', '合并与去重', '相关性筛选', '交叉分类', '来源核验', '生成汇报', '归档完成']
const stageNames: Obj = { search: '检索', collect: '检索', collection: '检索', retrieve: '检索', retrieval: '检索', dedup: '合并与去重', merge: '合并与去重', screen: '相关性筛选', screening: '相关性筛选', classify: '交叉分类', classification: '交叉分类', verify: '来源核验', verification: '来源核验', reading: '重点精读', deep_read: '重点精读', synthesize: '生成汇报', report: '生成汇报', archive: '归档完成', completed: '归档完成' }

function Icon({ name }: { name: string }) {
  const paths: Obj = { sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" /></>, archive: <><path d="M4 8h16v13H4zM3 3h18v5H3zM9 12h6" /></>, book: <><path d="M12 5v16M3 4c4-1 6 0 9 2 3-2 5-3 9-2v15c-4-1-6 0-9 2-3-2-5-3-9-2z" /></>, activity: <><path d="M3 12h4l3-8 4 16 3-8h4" /></>, settings: <><path d="M4 7h16M4 17h16" /><circle cx="9" cy="7" r="3" /><circle cx="16" cy="17" r="3" /></>, search: <><circle cx="10" cy="10" r="6" /><path d="m15 15 5 5" /></>, check: <path d="m5 12 4 4L19 6" />, file: <><path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h6" /></> }
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{name === 'connection' ? <><path d="m8 3 3 3-5 5-3-3m13 13-3-3 5-5 3 3M8 8l8 8M3 3l3 3m12 12 3 3" /><path d="m14 4 6 6M4 14l6 6" /></> : paths[name] || paths.file}</svg>
}
function Badge({ value, children }: { value?: string; children?: ReactNode }) { return <span className={`badge badge-${value || 'neutral'}`}>{children || label(value)}</span> }
function Empty({ title, children }: { title: string; children?: ReactNode }) { return <EmptyState title={title} description={children} /> }

function Markdown({ text }: { text?: string }) { return <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: ({ children, href }) => <a href={safeUrl(href)} target="_blank" rel="noopener noreferrer">{children}</a> }}>{text || ''}</ReactMarkdown></div> }
function External({ href, children }: { href?: string; children: ReactNode }) { const url = safeUrl(href); return url ? <a href={url} target="_blank" rel="noopener noreferrer">{children}<span className="sr-only">（新标签页）</span></a> : null }
function Heading({ eyebrow, title, children }: { eyebrow: string; title: string; children?: ReactNode }) { return <header className="page-heading"><div>{eyebrow && <p className="eyebrow">{eyebrow}</p>}<h1>{title}</h1></div>{children}</header> }

function JobProgress({ job, onCancel, compact = false }: { job: Job; onCancel: (id: string) => void; compact?: boolean }) {
  const stage = stageNames[job.stage] || job.stage || '等待 worker'
  const incremental = job.checkpoint?.incremental ?? (job.kind === 'daily' && job.request?.refresh)
  const progressStages = incremental ? ['检查来源更新', '处理变化资料', '保存当天修订'] : job.kind === 'reading' ? ['等待处理', '重点精读', '精读结果保存'] : stages
  const idx = incremental ? (/完成|归档|保存|生成汇报/.test(stage) ? 2 : /检索|等待|queued/.test(stage) ? 0 : 1) : progressStages.indexOf(stage)
  if (compact) return <section className="job-progress compact-progress" aria-live="polite"><div><Badge value={job.status} /><strong>{stage}</strong><span className="muted">{elapsed(job.started_at || job.created_at, job.finished_at)}</span></div><a href={`#tasks?job=${encodeURIComponent(job.id)}`}>查看任务</a>{job.error && <p className="error-text">{job.error}</p>}</section>
  return <section className="job-progress" aria-label="任务进度" aria-live="polite">
    {job.kind === 'historical' && <p className="muted">{isActive(job) ? '正在执行历史回查' : '历史回查记录'}{job.checkpoint?.preferences?.history_days ? ` · 回查 ${job.checkpoint.preferences.history_days} 天` : ''}</p>}
    <div className="section-title"><div><Badge value={job.cancel_requested ? 'cancel_requested' : job.status} /> <strong>{stage}</strong><span className="muted"> · {elapsed(job.started_at || job.created_at, job.finished_at)}</span></div>{isActive(job) && <button className="button small quiet" disabled={Boolean(job.cancel_requested)} onClick={() => onCancel(job.id)}>{job.cancel_requested ? '等待安全停止' : '取消任务'}</button>}</div>
    {incremental && <p className="small-muted">增量检查：保留已有日报、精读和文档，只处理新增或变化的资料。</p>}
    <ol className="stages">{progressStages.map((s, i) => <li key={s} className={i < idx ? 'done' : i === idx ? 'current' : ''}>{i < idx ? <Icon name="check" /> : <span className="stage-dot" />}{s}</li>)}</ol>
    <div className="counts">{Object.entries(job.counts || {}).map(([k, v]) => <span key={k}>{label(k)} <strong>{textValue(v)}</strong></span>)}</div>
    {job.error && <p className="error-text">{job.error}</p>}
    <PromptRunHistory runs={job.prompt_runs || job.checkpoint?.prompt_runs} />
    {job.coarse_report && <a className="button small" href={coarseReportHref({ job_id: job.id, report_date: job.report_date, report_kind: job.kind })}>查看本次粗读汇报 · {job.coarse_report.reviewed_count} 篇</a>}
    <details className="job-log"><summary>查看真实任务日志 <span>{array(job.events).length} 条</span></summary><ol>{array<Obj>(job.events).map((e, i) => <li key={e.id || i}><time>{fmtDate(e.time || e.created_at, true)}</time><span>{e.message}</span>{e.data && Object.keys(e.data).length > 0 && <code>{JSON.stringify(e.data)}</code>}</li>)}</ol>{!array(job.events).length && <p className="muted">等待任务开始</p>}</details>
  </section>
}

function PaperRow({ paper, taxonomy }: { paper: Work; taxonomy: Taxonomy }) {
  const names = axes.flatMap(a => array<string>(paper.tags?.[a]).map(id => taxonomy[a]?.find(t => t.id === id)?.name || id))
  return <article className="paper-row">
    <div className="paper-meta"><span>{paper.venue || paper.source || '来源待核验'}</span><span>{label(paper.venue_status || 'unknown')}</span><span>首发 {fmtDate(paper.published)}</span>{(paper.event_type || paper.event) && !['unchanged', 'new_paper'].includes(paper.event_type || paper.event) && <Badge value={paper.event_type || paper.event} />}</div>
    <h3><a href={`#paper/${encodeURIComponent(paper.id)}`}>{paper.title}</a></h3>
    {paper.title_zh && <p>{paper.title_zh}</p>}
    <p className="paper-reason">{paper.relevance?.reason || paper.relevance_reason || '相关性待进一步核验。'}</p>
    <div className="tag-line">{names.slice(0, 3).map(n => <span key={n} className="tag">{n}</span>)}<span className="reading-level">{label(paper.reading_level || 'metadata_only')}</span></div>
  </article>
}

function Coverage({ items }: { items?: Obj[] }) {
  if (!array(items).length) return <p className="muted">暂无来源检查记录</p>
  return <div className="table-wrap"><table><thead><tr><th>来源</th><th>状态</th><th>获取</th><th>范围</th><th>时间</th></tr></thead><tbody>{array<Obj>(items).map((c, i) => { const info = sourceCoverageText(c); return <tr key={`${c.source}-${c.query}-${i}`}><td><strong>{c.source}</strong>{info.query && <small>{info.query}</small>}</td><td><Badge value={c.status} />{(info.message || info.continuation) && <HelpHint label={`${c.source}检索`}>{info.message}{info.continuation && <><br />{info.continuation}</>}</HelpHint>}</td><td>{c.count ?? '—'}</td><td>{info.range}</td><td className="nowrap">{fmtDate(c.checked_at, true)}</td></tr> })}</tbody></table></div>
}

export default function App() {
  const [route, setRoute] = useState(parseRoute)
  const navigationSection = ['settings','papers'].includes(route.page) ? new URLSearchParams(route.query).get('tab') || '' : ''
  useEffect(() => { window.scrollTo({ top: 0 }); if (window.innerWidth <= 720) document.querySelector('.sidebar nav a.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }) }, [route.page, route.id, navigationSection])
  const [status, setStatus] = useState<HubStatus | null>(null)
  const [taxonomy, setTaxonomy] = useState<Taxonomy>(emptyTaxonomy)
  const [networkError, setNetworkError] = useState('')
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [version, setVersion] = useState(0)
  const [desktopAction, setDesktopAction] = useState<'restart' | 'quit' | null>(null)
  const posting = useRef(false)
  useEffect(() => { const change = () => { setRoute(parseRoute()); setActionError(''); setNotice('') }; window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  const refresh = useCallback(async () => { try { setStatus(await api<HubStatus>('/status')); setNetworkError('') } catch (e) { setNetworkError((e as Error).message) } }, [])
  useEffect(() => { if (desktopAction) return; refresh(); api<Taxonomy>('/taxonomy').then(t => setTaxonomy({ ...emptyTaxonomy, ...t })).catch(e => setActionError(e.message)); const timer = setInterval(refresh, 2500); return () => clearInterval(timer) }, [refresh, desktopAction])
  const run = useCallback(async (operation: () => Promise<any>, success?: string) => {
    if (posting.current) return
    posting.current = true; setBusy(true); setActionError(''); setNotice('')
    try { const result = await operation(); if (success) setNotice(success); setVersion(v => v + 1); await refresh(); return result } catch (e) { setActionError((e as Error).message) } finally { posting.current = false; setBusy(false) }
  }, [refresh])
  const createJob = (kind = 'daily', refreshReport = false, paperId?: string, historyDays?: number) => run(async () => {
    const r = paperId ? await post(`/papers/${encodeURIComponent(paperId)}/read`, { idempotency_key: jobKey() }) : await post('/jobs', { report_date: status?.today, idempotency_key: jobKey(), refresh: refreshReport, kind, ...(historyDays ? { history_days: historyDays } : {}) })
    if (r.reused) setNotice(r.report ? '已打开当天已有汇报。' : '已有相同任务，继续查看进度。')
    if (kind === 'daily') window.location.hash = 'today'
    else if (r.job_id) { localStorage.setItem('research.lastJob', r.job_id); window.location.hash = `tasks?job=${encodeURIComponent(r.job_id)}` }
    return r
  })
  const cancelJob = (id: string) => run(() => post(`/jobs/${id}/cancel`), '已请求取消。')
  const retryJob = (id: string) => run(async () => { const result = await post(`/jobs/${id}/retry`); if (result.id) window.location.hash = `tasks?job=${encodeURIComponent(result.id)}`; return result }, '任务已排队。')
  useEffect(() => { if (route.page === 'papers' && new URLSearchParams(route.query).get('tab') === 'tasks') { const job = new URLSearchParams(route.query).get('job'); window.location.replace('#tasks' + (job ? `?job=${encodeURIComponent(job)}` : '')) } }, [route.page, route.query])
  const common = { taxonomy, version, run, busy }
  return <div className="app-shell"><a className="skip-link" href="#main-content" onClick={e => { e.preventDefault(); document.getElementById('main-content')?.focus() }}>跳到主要内容</a>
    <aside className="sidebar">
      <a className="brand" href="#today"><span className="brand-mark"><span /><span /><span /></span><span>研究工作台<span className="brand-sub">ResearchHub</span></span></a>
      <nav aria-label="主导航">{nav.map(n => <a key={n.id} className={route.page === n.id || (route.page === 'paper' && n.id === 'papers') ? 'active' : ''} aria-current={route.page === n.id || (route.page === 'paper' && n.id === 'papers') ? 'page' : undefined} href={`#${n.id}`}><Icon name={n.icon} />{n.name}</a>)}</nav>
      <div className="sidebar-bottom"><div className="sidebar-utilities">
        <a className="utility-icon" href="#help" aria-label="使用帮助" title="使用帮助"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M9 9a3 3 0 0 1 6 0c0 2-3 2-3 4M12 16v1" /></svg></a>
        <DesktopControls activeTask={Boolean(status?.active_job)} onPending={setDesktopAction} />
      </div><div className="connection"><span className={networkError ? 'dot offline' : 'dot'} />{networkError ? '连接中断' : status ? '本地服务已连接' : '正在连接'}</div></div>
    </aside>
    <main id="main-content" tabIndex={-1}><div className="topbar"><span>研究工作台</span><span>{status?.today || '读取日期中'}</span></div>
      {!desktopAction && <div className="content">
        {networkError && <div className="banner error" role="alert">{networkError}<button onClick={refresh}>重新连接</button></div>}
        {actionError && <div className="banner error" role="alert">{actionError}<button aria-label="关闭错误" onClick={() => setActionError('')}>关闭</button></div>}
        {notice && <div className="banner success" role="status">{notice}<button aria-label="关闭提示" onClick={() => setNotice('')}>关闭</button></div>}
        {status?.active_job && !['today', 'tasks'].includes(route.page) && <JobProgress job={status.active_job as Job} onCancel={cancelJob} compact />}
        {route.page === 'today' && <Today status={status} {...common} createJob={createJob} cancelJob={cancelJob} startHistory={days => createJob('historical', true, undefined, days)} />}
        {route.page === 'archive' && <Archive {...common} />}
        {route.page === 'history' && <HistoryReportPage {...common} id={decodeURIComponent(route.id)} />}
        {route.page === 'documents' && <DocumentsPage />}
        {route.page === 'papers' && <PaperWorkspace {...common} query={route.query} cancelJob={cancelJob} retryJob={retryJob} />}
        {route.page === 'paper' && <PaperDetail {...common} id={decodeURIComponent(route.id)} createJob={createJob} />}
        {route.page === 'tasks' && <><Heading eyebrow="" title="任务与来源" /><Tasks version={version} cancelJob={cancelJob} retryJob={retryJob} activeJob={status?.active_job as Job | undefined} startHistory={days => createJob('historical', true, undefined, days)} busy={busy} /></>}
        {route.page === 'help' && <HelpPage />}
        {route.page === 'api' && <ModelConfigPage version={version} run={run} busy={busy} />}
        {route.page === 'settings' && <Settings {...common} query={route.query} createJob={createJob} />}
        {!['today', 'archive', 'history', 'documents', 'papers', 'paper', 'tasks', 'api', 'settings', 'help'].includes(route.page) && <Empty title="页面不存在"><a href="#today">返回今日汇报</a></Empty>}
      </div>}<footer>资料保存在本机</footer>
    </main>
  </div>
}

type Common = { taxonomy: Taxonomy; version: number; run: (f: () => Promise<any>, success?: string) => Promise<any>; busy: boolean }
type Filters = Record<string, string>
function PaperWorkspace({ query, cancelJob, retryJob, ...common }: Common & { query: string; cancelJob: (id: string) => void; retryJob: (id: string) => void }) {
  const taskTab = new URLSearchParams(query).get('tab') === 'tasks'
  return <><Heading eyebrow="" title="论文库" /><nav className="library-tabs" role="tablist" aria-label="论文库内容"><a role="tab" aria-selected={!taskTab} href="#papers">论文</a><a role="tab" aria-selected={taskTab} href="#papers?tab=tasks">任务与来源</a></nav><div role="tabpanel">{taskTab ? <Tasks version={common.version} cancelJob={cancelJob} retryJob={retryJob} /> : <Library {...common} query={query} />}</div></>
}

function PaperDetail({ id, taxonomy, run, busy, version, createJob }: Common & { id: string; createJob: (kind?: string, refreshReport?: boolean, paperId?: string) => any }) {
  const [readingSelection, setReadingSelection] = useState(false)
  const [paper, setPaper] = useState<Work | null>(null)
  const [error, setError] = useState('')
  const [notes, setNotes] = useState('')
  const [readingStatus, setReadingStatus] = useState('unread')
  const [manualTags, setManualTags] = useState<Record<string, string[]>>({})
  const [editingTags, setEditingTags] = useState(false)
  useEffect(() => { let live = true; setPaper(null); setError(''); api<Work>(`/papers/${encodeURIComponent(id)}`).then(p => { if (live) { setPaper(p); setNotes(p.annotation?.notes || ''); setReadingStatus(p.annotation?.reading_status || 'unread'); setManualTags({ ...(p.tags || {}), ...(p.annotation?.manual_tags || {}) }) } }).catch(e => { if (live) setError(e.message) }); return () => { live = false } }, [id, version])
  const save = async (includeTags = false) => { const p = await run(() => patch(`/papers/${encodeURIComponent(id)}/annotation`, { notes, reading_status: readingStatus, ...(includeTags ? { manual_tags: manualTags } : {}) }), '论文标记与笔记已保存。'); if (p) { setPaper(p); setEditingTags(false) } }
  const toggle = (axis: string, tag: string) => setManualTags(current => ({ ...current, [axis]: (current[axis] || []).includes(tag) ? current[axis].filter(v => v !== tag) : [...(current[axis] || []), tag] }))
  if (error) return <><Heading eyebrow="" title="论文详情" /><p className="error-text" role="alert">{error}</p><a href="#papers">返回论文库</a></>
  if (!paper) return <LoadingState>正在读取论文、版本与证据…</LoadingState>
  const resourceNames: Obj = { inference_code: '推理代码', training_code: '训练代码', weights: '模型权重', dataset: '数据集', evaluation_code: '评测代码', demo: '演示', license: '许可证' }
  const resources = Array.isArray(paper.resources) ? paper.resources : Object.entries(paper.resources || {}).map(([kind, r]) => ({ kind, ...(typeof r === 'object' && r ? r : { status: r }) }))
  return <><div className="breadcrumb"><a href="#papers">论文库</a><span>/</span><span>论文与证据</span></div><header className="paper-header"><div className="paper-meta"><span>{paper.venue || paper.source}</span><Badge value={paper.venue_status || 'unknown'} /><Badge value={paper.reading_level || 'metadata_only'} /></div><h1>{paper.title}</h1>{paper.title_zh && <p>{paper.title_zh}</p>}<p className="authors">{array(paper.authors).map(a => typeof a === 'string' ? a : textValue(a.name)).join(' · ')}</p><div className="paper-links"><External href={paper.url}>论文原文</External><External href={paper.pdf_url}>PDF</External><External href={paper.repository_url || paper.github_url}>代码仓库</External><button className="button primary small" disabled={busy} onClick={() => setReadingSelection(true)}>选择精读</button></div></header>
    {readingSelection && <ReadingSelection ids={[id]} onClose={() => setReadingSelection(false)} onSaved={result => { setReadingSelection(false); run(async () => result); window.location.hash = 'documents' }} />}
    <PaperDocuments paperId={id} /><div className="detail-layout"><div className="detail-main"><section className="detail-section"><h2>为什么相关</h2><p>{paper.relevance?.reason || '尚无相关性解释。'}</p><div className="metadata-grid"><div><span>首次发表</span>{fmtDate(paper.published, true)}</div><div><span>最新修订</span>{fmtDate(paper.updated, true)}</div><div><span>首次发现</span>{fmtDate(paper.first_seen_at, true)}</div><div><span>原文版本</span>{paper.version ? `第 ${String(paper.version).replace(/^v/, '')} 版` : '来源未提供'}</div></div>{axes.map(axis => <div className="axis-row" key={axis}><strong>{axisNames[axis]}</strong><div>{array<string>(paper.tags?.[axis]).map(tag => <span key={tag} className="tag" title={taxonomy[axis].find(t => t.id === tag)?.definition}>{taxonomy[axis].find(t => t.id === tag)?.name || tag}</span>)}{!array(paper.tags?.[axis]).length && <span className="muted">尚未分类</span>}</div></div>)}</section>
      {paper.coarse_review?.report_date && <section className="detail-section"><h2>粗读记录</h2><p>{paper.ai_suggestions?.screen?.overview}</p><a href={coarseReportHref(paper.coarse_review)}>查看 {paper.coarse_review.report_date} 的来源粗读汇报 ↗</a></section>}
      <section className="detail-section"><h2>论文摘要</h2><p className="abstract">{paper.abstract || '尚未取得摘要。'}</p></section>
      <section className="detail-section"><h2>全文精读</h2>{array<Obj>(paper.readings).length ? array<Obj>(paper.readings).map((r, i) => <details key={r.id || i} open={i === 0}><summary>{fmtDate(r.created_at, true)} <Badge value={r.status} /> <Badge value={r.reading_level} /></summary>{r.markdown && <Markdown text={r.markdown} />}{r.error && <p className="error-text">{r.error}</p>}{array<string>(r.gaps).length > 0 && <><h3>阅读缺口</h3><ul>{array<string>(r.gaps).map((g, k) => <li key={k}>{g}</li>)}</ul></>}{r.coverage && <details><summary>实际阅读覆盖</summary><pre>{JSON.stringify(r.coverage, null, 2)}</pre></details>}<p className="small-muted">分析版本 {r.id} · 模型 {r.model || '未调用'}</p></details>) : <p className="muted">暂无精读</p>}</section>
      {paper.ai_suggestions?.verify?.text && <section className="detail-section"><h2>AI 证据解读与疑点</h2><p>{paper.ai_suggestions.verify.text}</p><p className="small-muted">根据已收集资料解释，具体主张仍需核验。</p>{paper.ai_suggestions.verify.quote && <blockquote>{paper.ai_suggestions.verify.quote}</blockquote>}</section>}
        <section className="detail-section"><h2>来源证据</h2>{array<Obj>(paper.evidence).length ? <ol className="evidence-list">{array<Obj>(paper.evidence).map((e, i) => <li key={e.id || i} id={`evidence-${e.id}`}><div><strong>{e.locator || e.section || e.source_type || `证据 ${i + 1}`}</strong><Badge value={e.verified ? 'success' : e.status || 'unknown'} /></div><p>{e.claim || e.description || e.excerpt}</p>{e.excerpt && e.claim && <blockquote>{e.excerpt}</blockquote>}<External href={e.source_url || e.url}>原始来源</External><span className="small-muted"> {fmtDate(e.retrieved_at || e.checked_at, true)} · {e.id}</span></li>)}</ol> : <p className="muted">暂无证据记录</p>}</section>
      <section className="detail-section"><h2>能力与运行条件</h2>{Object.keys(paper.capabilities || {}).length > 0 ? <dl className="capability-list">{Object.entries(paper.capabilities).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{typeof value === 'string' ? label(value) : textValue(value)}</dd></div>)}</dl> : <p className="muted">尚未核验</p>}</section>
      <section className="detail-section"><details><summary>版本与来源标识</summary><p className="small-muted">原文版本由发布平台提供；“本次检查未发现更新”表示与上次收集的内容相同。</p><pre>{JSON.stringify({ arxiv_id: paper.arxiv_id, doi: paper.doi, source_ids: paper.source_ids, versions: paper.versions }, null, 2)}</pre></details></section>
    </div><aside className="detail-side"><section className="annotation-box"><h2>我的阅读记录</h2><label className="field">阅读状态<select value={readingStatus} onChange={e => setReadingStatus(e.target.value)}>{readStates.map(s => <option key={s} value={s}>{label(s)}</option>)}</select></label><label className="field">研究笔记<textarea rows={9} value={notes} onChange={e => setNotes(e.target.value)} placeholder="研究启发、待核验的问题、下一步实验…" /></label><button className="button primary" disabled={busy} onClick={() => save()}>保存笔记与标记</button></section><section className="resource-box"><h2>资源核验</h2>{resources.length > 0 ? resources.map((r: Obj, i: number) => <div className="resource-row" key={r.kind || i}><strong>{resourceNames[r.kind || r.type] || r.kind || r.type || '资源'}</strong><Badge value={r.status || 'unknown'} />{(r.url || r.source_url) && <External href={r.url || r.source_url}>核验来源</External>}{r.reason && <small>{r.reason}</small>}</div>) : <p className="muted">尚无资源文件核验记录。</p>}</section></aside></div>
    <section className="detail-section manual-tags"><div className="section-title"><h2>人工分类修正</h2><button className="button small" onClick={() => setEditingTags(v => !v)}>{editingTags ? '收起编辑' : '编辑分类'}</button></div>{editingTags && <><div className="manual-axes">{axes.map(axis => <fieldset key={axis}><legend>{axisNames[axis]}</legend>{taxonomy[axis].map((t: Tag) => <label className="checkbox-line" key={t.id} title={t.definition}><input type="checkbox" checked={array<string>(manualTags[axis]).includes(t.id)} onChange={() => toggle(axis, t.id)} />{t.name}</label>)}</fieldset>)}</div><button className="button primary" disabled={busy} onClick={() => save(true)}>保存人工分类</button></>}</section>
  </>
}

function Tasks({ version, cancelJob, retryJob, activeJob, startHistory, busy }: { version: number; cancelJob: (id: string) => void; retryJob: (id: string) => void; activeJob?: Job; startHistory?: (days: number) => void; busy?: boolean }) {
  const [view, setView] = useState(new URLSearchParams(parseRoute().query).get('view') === 'sources' ? 'sources' : 'records')
  const [sources, setSources] = useState<Obj>({ items: [], registry: {} })
  const [error, setError] = useState('')
  const [selected, setSelected] = useState('')
  const [detail, setDetail] = useState<Job | null>(null)
  const [detailError, setDetailError] = useState('')
  useEffect(() => {
    const inspect = () => { const query = new URLSearchParams(parseRoute().query); setView(query.get('view') === 'sources' ? 'sources' : 'records'); setDetail(null); setSelected(query.get('job') || activeJob?.id || '') }
    inspect(); window.addEventListener('hashchange', inspect)
    return () => window.removeEventListener('hashchange', inspect)
  }, [])
  useEffect(() => { if (detail || detailError) document.getElementById('task-inspection')?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }, [detail?.id, detailError])
  useEffect(() => {
    if (view !== 'sources') return
    let live = true
    const load = async () => { try { const s = await api('/sources'); if (live) { setSources(s); setError('') } } catch (e) { if (live) setError((e as Error).message) } }
    load(); const timer = setInterval(load, 5000); return () => { live = false; clearInterval(timer) }
  }, [version, view])
  useEffect(() => { setDetailError(''); if (!selected) { setDetail(null); return }; let live = true; const load = () => api<Job>(`/jobs/${encodeURIComponent(selected)}`).then(j => { if (live) { setDetail(j); setDetailError('') } }).catch(e => { if (live) { setDetail(null); setDetailError(e.message) } }); load(); const timer = setInterval(load, 2500); return () => { live = false; clearInterval(timer) } }, [selected, version])
  return <><div className="workspace-switcher"><nav className="library-tabs" aria-label="任务与来源视图"><a href="#tasks" aria-current={view === 'records' ? 'page' : undefined}>任务</a><a href="#tasks?view=sources" aria-current={view === 'sources' ? 'page' : undefined}>来源</a></nav>{startHistory && <NewHistoryTask start={startHistory} disabled={busy || Boolean(activeJob)} />}</div>{error && view === 'sources' && <p className="error-text" role="alert">{error}</p>}
    {view === 'records' ? <><TaskHistoryPage version={version} onInspect={id => { setDetail(null); setSelected(id); window.location.hash = id ? `tasks?job=${encodeURIComponent(id)}` : 'tasks' }} onCancel={cancelJob} onRetry={retryJob} />
    {(detail || detailError) && <section id="task-inspection" aria-label="已选任务详情"><div className="section-title"><h2>任务详情</h2><button className="text-button" onClick={() => { setSelected(''); window.location.hash = 'tasks' }}>收起</button></div>{detailError && <p className="error-text" role="alert">{detailError}</p>}{detail && (isActive(detail) ? <JobProgress job={detail} onCancel={cancelJob} /> : <><TaskFiles task={{ ...detail, record_date: detail.report_date, report_revision: detail.coarse_report?.revision_id, reviewed_count: detail.coarse_report?.reviewed_count }} onError={setDetailError} /><details className="task-run-details"><summary>运行详情</summary><JobProgress job={detail} onCancel={cancelJob} /></details></>)}</section>}</> : <section className="sources-section"><div className="section-heading"><h2>来源</h2><HelpHint label="来源检查">这里只显示检索范围和读取进度，不代表最终入库数量。待续表示尚未读完，下一次继续；网站验证失败不等于没有论文。详细说明见使用帮助。</HelpHint></div><Coverage items={sources.items} /></section>}
  </>
}
