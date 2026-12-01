import { useEffect, useState } from 'react'
import { api } from './api'
import type { Obj } from './types'
import { fmtDate } from './utils'
import TaskFiles from './TaskFiles'
import LoadingState from './LoadingState'
import EmptyState from './EmptyState'

export default function CoarseDownloads() {
  const [data, setData] = useState<Obj | null>(null)
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  useEffect(() => { const timer = setTimeout(() => { setQuery(search.trim()); setPage(1) }, 250); return () => clearTimeout(timer) }, [search])
  useEffect(() => {
    let live = true, pending = false
    const load = async () => { if (pending) return; pending = true; try {
      const result = await api(`/briefing-files?q=${encodeURIComponent(query)}&page=${page}&page_size=20`)
      if (live) { setData(result); setError('') }
    } catch (e) { if (live) setError((e as Error).message) } finally { pending = false } }
    load(); const timer = setInterval(load, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [query, page])
  const total = data?.total || 0
  return <section className="coarse-downloads" aria-label="粗读文件"><label className="field document-search"><span className="sr-only">搜索粗读文件</span><input aria-label="搜索粗读文件" placeholder="搜索日期或报告类型" value={search} onChange={event => setSearch(event.target.value)} /></label>{error && <p className="error-text" role="alert">{error}</p>}{!data ? <LoadingState>加载中…</LoadingState> : !data.items.length ? <EmptyState title={query ? '没有匹配的文件' : '暂无粗读文件'} action={!query && <a className="button small" href="#today">新增任务</a>} /> : <div className="today-task-list">{data.items.map((task: Obj) => <article className="today-task-row" key={task.report_revision}><div className="today-task-name"><strong>{task.kind === 'historical' ? `历史回查 · ${task.history_days} 天` : '每日汇报'}</strong><div className="task-row-meta"><time>{fmtDate(task.created_at, true)}</time><span>{task.reviewed_count} 篇</span></div></div><TaskFiles task={task} onError={setError} /></article>)}</div>}{total > 20 && <div className="task-pagination"><button className="button small" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button><span>{page} / {Math.ceil(total / 20)}</span><button className="button small" disabled={page * 20 >= total} onClick={() => setPage(page + 1)}>下一页</button></div>}</section>
}
