import LoadingState from './LoadingState'
import { useEffect, useState } from 'react'
import { api, jobKey, post } from './api'
import type { Obj } from './types'
import { label, parseRoute } from './utils'
import DocumentResults from './DocumentResults'
import ReadingSelection from './ReadingSelection'
import HelpHint from './HelpHint'
import EmptyState from './EmptyState'
import CoarseDownloads from './CoarseDownloads'

const kinds = [['explanation', '中文解读'], ['translation', '论文译文'], ['slides', '汇报演示稿']]
const active = (status?: string) => ['queued', 'running'].includes(status || '')
type Group = { id: string; title: string; reading?: Obj; documents: Obj[] }

function DeepReadingDocuments() {
  const [data, setData] = useState<Obj>({ items: [], readings: [] })
  const [loading, setLoading] = useState(true)
  const [view, setView] = useState('all')
  const [search, setSearch] = useState('')
  const [paper, setPaper] = useState(() => new URLSearchParams(parseRoute().query).get('paper') || '')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [selection, setSelection] = useState<string[] | null>(null)
  useEffect(() => {
    const route = () => setPaper(new URLSearchParams(parseRoute().query).get('paper') || '')
    window.addEventListener('hashchange', route); return () => window.removeEventListener('hashchange', route)
  }, [])
  useEffect(() => {
    let live = true, pending = false
    const load = async () => {
      if (pending) return
      pending = true
      try { const result = await api('/documents'); if (live) { setData(result); setLoading(false) } }
      catch (e) { if (live) { setError((e as Error).message); setLoading(false) } }
      finally { pending = false }
    }
    load(); const timer = setInterval(load, 4000)
    return () => { live = false; clearInterval(timer) }
  }, [revision])
  useEffect(() => setPage(1), [view, search, paper])
  const groups = new Map<string, Group>()
  for (const reading of data.readings || []) groups.set(reading.paper_id, { id: reading.paper_id, title: reading.paper_title, reading, documents: [] })
  for (const item of data.items || []) {
    const group: Group = groups.get(item.paper_id) || { id: item.paper_id, title: item.paper_title || '历史论文', documents: [] }
    group.documents.push(item); groups.set(group.id, group)
  }
  const ready = (g: Group) => g.documents.some(d => d.downloads?.pdf)
  const processing = (g: Group) => active(g.reading?.status) || g.documents.some(d => active(d.job_status || d.status))
  const attention = (g: Group) => ['failed', 'partial', 'cancelled'].includes(g.reading?.status) || g.documents.some(d => d.error && !active(d.job_status || d.status))
  const all = [...groups.values()]
  const filtered = all.filter(g => (!paper || g.id === paper) && (!search.trim() || g.title.toLowerCase().includes(search.trim().toLowerCase())) && (view === 'all' || (view === 'ready' ? ready(g) : view === 'processing' ? processing(g) : attention(g))))
    .sort((a, b) => Number(processing(b)) - Number(processing(a)) || String(b.reading?.created_at || b.documents[0]?.created_at || '').localeCompare(String(a.reading?.created_at || a.documents[0]?.created_at || '')))
  const pages = Math.max(1, Math.ceil(filtered.length / 20))
  const current = Math.min(page, pages)
  const mutate = async (operation: () => Promise<any>, message: string) => {
    setBusy(true); setError(''); setNotice('')
    try { await operation(); setNotice(message); setRevision(v => v + 1) } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <section className="reading-documents-page">
    <div className="documents-toolbar"><div className="collection-views" aria-label="精读文件状态">{[['all', '全部'], ['processing', '处理中'], ['ready', '可下载'], ['attention', '需要处理']].map(([id, name]) => <button key={id} className={view === id ? 'active' : ''} aria-pressed={view === id} onClick={() => setView(id)}>{name}</button>)}</div>
    <label className="field document-search"><span className="sr-only">查找精读论文</span><input type="search" aria-label="查找精读论文" placeholder="输入论文名称" value={search} onChange={e => setSearch(e.target.value)} /></label></div>
    {paper && <button className="text-button" onClick={() => { setPaper(''); window.location.hash = 'documents?tab=deep' }}>全部精读文件</button>}
    {notice && <p className="small-muted" role="status">{notice}</p>}{error && <p className="error-text" role="alert">{error}</p>}
    {loading ? <LoadingState>加载中…</LoadingState> : !filtered.length && <EmptyState className="documents-empty" title={all.length ? '没有匹配的文件' : '暂无精读文件'} helpLabel="精读文件" help="在论文库选择精读并勾选需要的解读、译文或演示稿；粗读 PDF 在另一个标签中下载。" action={!all.length ? <a className="button small" href="#papers">论文库</a> : <button className="button small" onClick={() => { setSearch(''); setView('all'); setPaper(''); window.location.hash = 'documents?tab=deep' }}>清空筛选</button>} />}
    {filtered.slice((current - 1) * 20, current * 20).map(g => <article className="reading-paper-card" key={g.id} data-paper-id={g.id}>
      <header><div><h2><a href={`#paper/${encodeURIComponent(g.id)}`}>{g.title}</a></h2><p className="small-muted">{g.reading ? g.reading.status === 'completed' ? `精读完成${g.reading.reading_level === 'fulltext_partial' ? ' · 已提取的部分正文' : ''}` : `正文精读：${label(g.reading.status)}` : '已保存的历史文件'}</p></div><div className="inline-actions">
        {g.reading?.queue_id && active(g.reading.status) && <button className="text-button" disabled={busy} onClick={() => mutate(() => post(`/reading-queue/${g.reading!.queue_id}/cancel`), '已请求取消精读，完成的结果保留。')}>取消精读</button>}
        {g.reading && ['failed', 'partial', 'cancelled'].includes(g.reading.status) && <button className="button small" disabled={busy} onClick={() => setSelection([g.id])}>重试精读</button>}
        {g.reading?.job_id && <a className="text-button" href={`#tasks?job=${g.reading.job_id}`}>查看进度</a>}
      </div></header>
      {g.reading?.error && <p className="error-text">{g.reading.error}</p>}
      <div className="paper-output-grid">{kinds.map(([id, name]) => {
        const docs = g.documents.filter(d => d.kind === id).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
        const latest = docs[0]
        const downloadable = docs.find(d => d.downloads?.pdf)
        const main = downloadable || latest
        const extra = docs.filter(d => d.id !== main?.id)
        return <section className="paper-output" key={id} aria-label={name}>
          {main ? <><DocumentResults compact items={[main]} onChanged={() => setRevision(v => v + 1)} />{latest && latest !== main && <p className="small-muted">另有新版本：{label(latest.job_status || latest.status)}{latest.error ? ` · ${latest.error}` : ''}</p>}{extra.length > 0 && <details className="document-versions"><summary>其他版本与生成记录（{extra.length}）</summary><DocumentResults compact items={extra} onChanged={() => setRevision(v => v + 1)} /></details>}</> : <><h3>{name}</h3><p className="small-muted">{active(g.reading?.status) ? g.reading?.document_kinds?.includes(id) ? '精读成功后自动生成' : '本次未选择' : '尚未生成'}</p>{g.reading?.status === 'completed' && <button className="button small" disabled={busy} onClick={() => mutate(() => post(`/papers/${g.id}/documents/queue`, { kind: id, idempotency_key: jobKey() }), `${name}已加入生成队列。`)}>生成{name}</button>}</>}
        </section>
      })}</div>
    </article>)}
    {pages > 1 && <div className="task-pagination"><button className="button small" disabled={current === 1} onClick={() => setPage(current - 1)}>上一页</button><span>第 {current} / {pages} 页 · {filtered.length} 篇论文</span><button className="button small" disabled={current === pages} onClick={() => setPage(current + 1)}>下一页</button></div>}
    <p className="document-settings-link"><a href="#settings?tab=documents">文档样式设置</a></p>
    {selection && <ReadingSelection ids={selection} onClose={() => setSelection(null)} onSaved={() => { setSelection(null); setRevision(v => v + 1); setNotice('已重新加入精读队列。') }} />}
  </section>
}

export default function ReadingDocumentsPage() {
  const selected = () => { const query = new URLSearchParams(parseRoute().query); return query.get('tab') === 'deep' || query.has('paper') ? 'deep' : 'coarse' }
  const [tab, setTab] = useState(selected)
  useEffect(() => { const change = () => setTab(selected()); window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  return <section className="downloads-workspace"><header className="page-heading"><div className="documents-page-title"><h1>文档下载</h1><HelpHint label="文档下载">粗读 PDF 包括日报和每次独立回查的结果；精读文件包括解读、译文和汇报演示稿。清理任务日志不会删除已保存的文件，首次下载可能需要本机 LaTeX 排版。</HelpHint></div></header><nav className="library-tabs" aria-label="下载类型"><a href="#documents" aria-current={tab === 'coarse' ? 'page' : undefined}>粗读 PDF</a><a href="#documents?tab=deep" aria-current={tab === 'deep' ? 'page' : undefined}>精读文件</a></nav>{tab === 'coarse' ? <CoarseDownloads /> : <DeepReadingDocuments />}</section>
}
