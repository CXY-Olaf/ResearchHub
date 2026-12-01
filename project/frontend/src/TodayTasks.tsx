import { useEffect, useState } from 'react'
import { api } from './api'
import type { HubStatus, Obj } from './types'
import { fmtDate, isActive, label } from './utils'
import HelpHint from './HelpHint'
import LoadingState from './LoadingState'
import TaskFiles from './TaskFiles'
import NewHistoryTask from './NewHistoryTask'

const names: Record<string, string> = { daily: '每日汇报', historical: '历史回查', reading: '论文精读', document: '文档生成', planning: '研究方案', manual: '手动记录' }
export default function TodayTasks({ status, version, busy, createJob, cancelJob, startHistory }: {
  status: HubStatus | null; version: number; busy: boolean;
  createJob: (kind?: string, refresh?: boolean) => any; cancelJob: (id: string) => void;
  startHistory: (days: number) => void;
}) {
  const [records, setRecords] = useState<Obj | null>(null)
  const [error, setError] = useState('')
  const [page, setPage] = useState(1)
  const day = status?.today
  useEffect(() => {
    if (!day) return
    let live = true, loading = false
    const load = async () => { if (loading) return; loading = true; try {
      const value = await api(`/task-history?date_from=${day}&date_to=${day}&page=${page}&page_size=20`)
      if (live) { setRecords(value); setError('') }
    } catch (e) { if (live) setError((e as Error).message) } finally { loading = false } }
    load(); const timer = setInterval(load, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [day, page, version, status?.active_job?.status])
  const active = Boolean(status?.active_job)
  const hasDaily = status?.latest_report?.report_date === day
  const total = records?.total || 0
  return <div className="today-workspace"><header className="page-heading"><div className="workspace-title"><h1>今日任务</h1><HelpHint label="今日任务">这里汇总今天的日报、历史回查、精读与文档任务。文件可以直接下载；历史回查按任务分别保存。更新日报只处理当天新增或变化的资料，保留已有粗读。</HelpHint><time>{day}</time></div><div className="workspace-actions"><a className="button" href="#archive">历史归档</a><NewHistoryTask start={startHistory} disabled={busy || active} /><button className="button primary" disabled={!status || busy || active} onClick={() => createJob('daily', Boolean(hasDaily))}>{hasDaily ? '更新日报' : '生成日报'}</button></div></header>
    {error && <p role="alert" className="error-text">{error}</p>}
    {!records ? <LoadingState>加载中…</LoadingState> : !records.items?.length ? <div className="workspace-empty">今天还没有任务</div> : <div className="today-task-list">{records.items.map((task: Obj) => <article className="today-task-row" key={task.id}><div className="task-kind-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d={task.kind === 'historical' ? 'M4 5v5h5M4 10a8 8 0 1 1 1 9M12 7v5l3 2' : 'M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h6'} /></svg></div><div className="today-task-name"><strong>{names[task.kind] || task.title}{task.kind === 'historical' && task.history_days ? ` · ${task.history_days} 天` : ''}</strong><div className="task-row-meta"><time>{fmtDate(task.created_at, true).split(' ').pop()}</time>{task.reviewed_count > 0 && <span>{task.reviewed_count} 篇</span>}{isActive(task) ? <span className="task-running">{task.cancel_requested ? '停止中' : label(task.status)}</span> : ['partial', 'failed', 'cancelled'].includes(task.status) && <HelpHint label={label(task.status)}>{task.error || '部分来源或粗读未完成。可以进入任务详情查看原因和继续操作。'}</HelpHint>}</div></div><div className="today-task-actions"><TaskFiles task={task} onError={setError} />{isActive(task) ? <><a className="button small" href={`#tasks?job=${encodeURIComponent(task.id)}`}>进度</a><button className="text-button" disabled={busy || task.cancel_requested} onClick={() => cancelJob(task.id)}>停止</button></> : <a className="text-button" aria-label={`查看${names[task.kind] || '任务'}详情`} href={`#tasks?job=${encodeURIComponent(task.id)}`}>···</a>}</div></article>)}</div>}
    {total > 20 && <div className="task-pagination"><button className="button small" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button><span>{page} / {Math.ceil(total / 20)}</span><button className="button small" disabled={page * 20 >= total} onClick={() => setPage(page + 1)}>下一页</button></div>}
  </div>
}
