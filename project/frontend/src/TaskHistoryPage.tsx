import EmptyState from './EmptyState'
import HelpHint from './HelpHint'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, patch, post } from './api'
import ConfirmAction from './ConfirmAction'
import { elapsed, label } from './utils'

type RecordItem = {
  id: string; record_type: 'job' | 'manual'; record_date: string; kind: string; status: string;
  title: string; notes: string; revision: number; deleted_at: string | null; stage: string;
  created_at: string; started_at: string | null; finished_at: string | null; error: string | null;
  history_days?: number; report_revision?: string; reviewed_count?: number;
}
type Result = { items: RecordItem[]; total: number; today: string }
type Action = 'trash' | 'restore' | 'purge'
const kinds: Record<string, string> = { daily: '每日汇报', historical: '历史检索', reading: '重点精读', planning: '研究方案建议', document: '论文文档', manual: '手动记录' }
const active = (item: RecordItem) => ['queued', 'running'].includes(item.status)

function RecordEditor({ item, day, onClose, onSaved }: { item: RecordItem | null; day: string; onClose: () => void; onSaved: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [title, setTitle] = useState(item?.title || '')
  const [notes, setNotes] = useState(item?.notes || '')
  const [date, setDate] = useState(item?.record_date || day)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { const previous = document.activeElement as HTMLElement | null; dialog.current?.showModal(); return () => previous?.focus() }, [])
  const save = async () => {
    setBusy(true); setError('')
    try {
      const body = { title, notes, record_date: date }
      if (item) await patch(`/task-history/${item.id}`, { ...body, expected_revision: item.revision })
      else await post('/task-history', body)
      onSaved()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return createPortal(<dialog ref={dialog} className="confirm-dialog task-editor" aria-labelledby="record-editor-title" onCancel={e => { e.preventDefault(); if (!busy) onClose() }}>
    <form onSubmit={e => { e.preventDefault(); save() }}>
      <h2 id="record-editor-title">{item ? '编辑记录' : '添加手动记录'}</h2>
      <p className="small-muted">{item?.record_type === 'job' ? '修改名称和备注，便于查找。执行日期、状态和真实日志由程序记录。' : '记下排查过程、研究想法或操作说明，和任务记录一起整理。'}</p>
      <label className="field">记录名称<input autoFocus required maxLength={120} value={title} onChange={e => setTitle(e.target.value)} /></label>
      <label className="field">日期<input type="date" required value={date} disabled={item?.record_type === 'job'} onChange={e => setDate(e.target.value)} /></label>
      <label className="field">备注<textarea aria-label="备注" rows={7} maxLength={8000} value={notes} onChange={e => setNotes(e.target.value)} placeholder="例如：这次检索的目的、失败原因、后续需要做的事…" /></label>
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="inline-actions"><button type="button" className="button" disabled={busy} onClick={onClose}>取消</button><button type="submit" className="button primary" disabled={busy || !title.trim() || !date}>{busy ? '保存中…' : '保存记录'}</button></div>
    </form>
  </dialog>, document.body)
}

export default function TaskHistoryPage({ version, onInspect, onCancel, onRetry }: { version: number; onInspect: (id: string) => void; onCancel: (id: string) => void; onRetry: (id: string) => void }) {
  const [result, setResult] = useState<Result | null>(null)
  const [view, setView] = useState('all')
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [filters, setFilters] = useState(false)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(() => { try { const saved = Number(localStorage.getItem('task-history-page-size')); return [20, 50, 100].includes(saved) ? saved : 20 } catch { return 20 } })
  const [selected, setSelected] = useState<string[]>([])
  const [reload, setReload] = useState(0)
  const [editor, setEditor] = useState<RecordItem | null | undefined>(undefined)
  const [confirm, setConfirm] = useState<{ action: Action; ids: string[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const [message, setMessage] = useState('')
  const trash = view === 'trash'
  const parameters = new URLSearchParams({ q, kind, status: view === 'active' || view === 'finished' ? view : status, date_from: from, date_to: to, trash: String(trash) }).toString()
  useEffect(() => { const timer = setTimeout(() => setQ(search.trim()), 300); return () => clearTimeout(timer) }, [search])
  useEffect(() => { setPage(1); setSelected([]); setResult(null) }, [parameters])
  useEffect(() => {
    let live = true, loading = false
    const load = async () => {
      if (loading) return
      loading = true
      try {
        const data = await api<Result>(`/task-history?${parameters}&page=${page}&page_size=${size}`)
        if (live) {
          const last = Math.max(1, Math.ceil(data.total / size))
          if (page > last) setPage(last)
          else setResult(data)
          setLoadError('')
        }
      } catch (e) { if (live) setLoadError((e as Error).message) } finally { loading = false }
    }
    load(); const timer = setInterval(load, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [parameters, page, size, version, reload])
  const items = result?.items || []
  const eligible = items.filter(item => !active(item))
  const allPage = eligible.length > 0 && eligible.every(item => selected.includes(item.id))
  const toggle = (id: string) => setSelected(current => current.includes(id) ? current.filter(v => v !== id) : [...current, id])
  const ask = (action: Action, ids = selected) => { setActionError(''); setConfirm({ action, ids: [...ids] }) }
  const apply = async () => {
    if (!confirm) return
    setBusy(true); setActionError('')
    try {
      const response = await post('/task-history/batch', { ...confirm, confirmed: true })
      setMessage(`已${{ trash: '移入回收站', restore: '恢复', purge: '永久清理' }[confirm.action]} ${response.updated} 条记录。${response.cleanup_pending ? '部分临时日志文件将在后台继续清理。' : ''}`)
      setSelected([]); setConfirm(null); setReload(v => v + 1); onInspect('')
    } catch (e) { setActionError((e as Error).message) } finally { setBusy(false) }
  }
  const selectAll = async () => {
    setBusy(true); setActionError('')
    try {
      const response = await api<{ ids: string[]; skipped_active: number }>(`/task-history?${parameters}&selection=ids`)
      setSelected(response.ids)
      setMessage(`已选 ${response.ids.length} 条可整理记录${response.skipped_active ? `，已跳过 ${response.skipped_active} 条正在运行或排队的任务` : ''}。`)
    } catch (e) { setActionError((e as Error).message) } finally { setBusy(false) }
  }
  return <section className="task-history" aria-label="任务记录管理">
    <div className="section-title"><div className="section-heading"><h2>任务记录</h2><HelpHint label="整理任务记录">运行中的任务会继续执行，不参与清理。删除任务记录会保留论文、日报和生成的文档。选择记录后可批量整理。</HelpHint></div><button className="button small" disabled={busy || !result} onClick={() => { setActionError(''); setEditor(null) }}>添加手动记录</button></div>
    <div className="collection-views" aria-label="记录分类">{[['all', '全部记录'], ['active', '正在运行'], ['finished', '已结束'], ['trash', '任务回收站']].map(([key, title]) => <button key={key} className={view === key ? 'active' : ''} aria-pressed={view === key} onClick={() => { setView(key); setStatus('') }}>{title}</button>)}</div>
    <div className="task-search"><label className="field">查找记录<input type="search" placeholder="搜索名称、任务编号或备注" value={search} onChange={e => setSearch(e.target.value)} /></label><button className="button small" aria-expanded={filters} onClick={() => setFilters(v => !v)}>{filters ? '收起筛选' : '按日期、类型筛选'}</button></div>
    {filters && <div className="task-filters">
      <label className="field">开始日期<input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
      <label className="field">结束日期<input type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
      <label className="field">记录类型<select value={kind} onChange={e => setKind(e.target.value)}><option value="">全部类型</option>{Object.entries(kinds).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
      <label className="field">执行结果<select value={status} disabled={view === 'active' || view === 'finished'} onChange={e => setStatus(e.target.value)}><option value="">全部结果</option>{['completed', 'partial', 'failed', 'cancelled', 'note'].map(key => <option key={key} value={key}>{key === 'note' ? '手动记录' : label(key)}</option>)}</select></label>
      <button className="text-button" onClick={() => { setSearch(''); setQ(''); setKind(''); setStatus(''); setFrom(''); setTo('') }}>清除筛选</button>
    </div>}
    <div className="management-toolbar">
      <label className="checkbox-line"><input type="checkbox" aria-label="全选本页可整理记录" checked={allPage} disabled={!eligible.length || busy} onChange={() => setSelected(current => allPage ? current.filter(id => !eligible.some(item => item.id === id)) : [...new Set([...current, ...eligible.map(item => item.id)])])} />本页全选</label>
      <button className="text-button" disabled={busy || !result?.total} onClick={selectAll}>选择全部可整理记录</button>
      <span>{result ? `共 ${result.total} 条` : '读取中…'}</span>
      <label className="task-page-size">每页显示<select aria-label="每页显示" value={size} onChange={e => { const value = Number(e.target.value); setSize(value); setPage(1); setSelected([]); try { localStorage.setItem('task-history-page-size', String(value)) } catch { /* Storage can be unavailable. */ } }}>{[20, 50, 100].map(n => <option key={n} value={n}>{n} 条</option>)}</select></label>
    </div>
    {selected.length > 0 && <div className="bulk-actions"><strong>已选 {selected.length} 条</strong>{trash ? <><button className="button small" disabled={busy} onClick={() => ask('restore')}>恢复所选记录</button><button className="button small danger-text" disabled={busy} onClick={() => ask('purge')}>永久清理所选记录</button></> : <button className="button small danger-text" disabled={busy} onClick={() => ask('trash')}>删除所选记录</button>}<button className="text-button" disabled={busy} onClick={() => setSelected([])}>取消选择</button></div>}
    {message && <p className="small-muted" role="status">{message}</p>}
    {(loadError || (actionError && !confirm)) && <p className="error-text" role="alert">{loadError || actionError}</p>}
    {result && !items.length ? <EmptyState title={trash ? '任务回收站为空' : '没有找到记录'} description={trash ? '已删除的任务和手动记录会显示在这里，可恢复或永久清理。' : '可以调整筛选条件，或添加一条手动记录。'} /> : <div className="table-wrap"><table className="task-history-table"><thead><tr><th><span className="sr-only">选择</span></th><th>记录名称 / 日期</th><th>状态 / 阶段</th><th>耗时</th><th>操作</th></tr></thead><tbody>{items.map(item => <tr key={item.id} data-record-id={item.id}>
      <td><input type="checkbox" aria-label={`选择记录 ${item.title}`} disabled={active(item) || busy} checked={selected.includes(item.id)} onChange={() => toggle(item.id)} /></td>
      <td><strong>{item.title}</strong><small>{item.record_date} · {kinds[item.kind] || item.kind}{item.kind === 'historical' && item.history_days ? ` · 回查 ${item.history_days} 天` : ''}</small>{item.report_revision && <small>已保存粗读 {item.reviewed_count ?? 0} 篇</small>}{item.notes && <p className="task-note" title={item.notes}>{item.notes}</p>}</td>
      <td><span className={`badge badge-${item.status}`}>{item.status === 'note' ? '手动记录' : label(item.status)}</span><small>{label(item.stage)}</small>{item.error && <small className="error-text task-note" title={item.error}>{item.error}</small>}</td>
      <td>{item.record_type === 'manual' ? '—' : elapsed(item.started_at || item.created_at, item.finished_at || undefined)}</td>
      <td><div className="inline-actions">{trash ? <><button className="button small" disabled={busy} onClick={() => ask('restore', [item.id])}>恢复记录</button><button className="text-button danger-text" disabled={busy} onClick={() => ask('purge', [item.id])}>永久清理</button></> : <>
        {item.record_type === 'job' && <button className="button small" title={`任务编号：${item.id}`} onClick={() => onInspect(item.id)}>查看进度</button>}
        {item.report_revision && <a className="button small" href={item.kind === 'historical' ? `#history/${encodeURIComponent(item.id)}` : `#archive?date=${item.record_date}&revision=${encodeURIComponent(item.report_revision)}`}>查看粗读汇报</a>}
        <button className="text-button" onClick={() => setEditor(item)}>编辑记录</button>
        {active(item) ? <button className="text-button" onClick={() => onCancel(item.id)}>取消任务</button> : <button className="text-button danger-text" disabled={busy} onClick={() => ask('trash', [item.id])}>删除记录</button>}
        {!active(item) && item.record_type === 'job' && (['failed', 'cancelled'].includes(item.status) || (item.kind !== 'daily' && item.status === 'partial')) && <button className="text-button" onClick={() => onRetry(item.id)}>继续 / 重试</button>}
      </>}</div></td>
    </tr>)}</tbody></table></div>}
    {result && result.total > 0 && <div className="task-pagination"><button className="button small" disabled={page === 1} onClick={() => setPage(v => v - 1)}>上一页</button><span>第 {page} / {Math.max(1, Math.ceil(result.total / size))} 页</span><button className="button small" disabled={page * size >= result.total} onClick={() => setPage(v => v + 1)}>下一页</button></div>}
    {editor !== undefined && result && <RecordEditor item={editor} day={result.today} onClose={() => setEditor(undefined)} onSaved={() => { setEditor(undefined); setReload(v => v + 1); setMessage('记录已保存。') }} />}
    {confirm && <ConfirmAction title={`${{ trash: '删除', restore: '恢复', purge: '永久清理' }[confirm.action]} ${confirm.ids.length} 条记录？`} busy={busy} onCancel={() => setConfirm(null)} onConfirm={apply} confirmLabel={{ trash: '移入任务回收站', restore: '确认恢复', purge: '确认永久清理' }[confirm.action]}>
      <p>{confirm.action === 'purge' ? '将永久删除这些任务的执行日志和备注，无法恢复或重试；以后仍可重新发起任务。' : confirm.action === 'trash' ? '记录将移入任务回收站，可随时恢复。正在运行或排队的任务不能删除。' : '记录会重新显示在任务列表中。'}</p><p>论文、日报归档和已生成文档均保留。</p>{actionError && <p className="error-text" role="alert">{actionError}</p>}
    </ConfirmAction>}
  </section>
}
