import CollectionToolbar from './CollectionToolbar'
import BatchSelection, { BatchToggle, SelectAllButton } from './BatchSelection'
import EmptyState from './EmptyState'
import HelpHint from './HelpHint'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, patch, post } from './api'
import ConfirmAction from './ConfirmAction'
import { elapsed, label, fmtDate } from './utils'
import TaskFiles from './TaskFiles'

type RecordItem = {
  id: string; record_type: 'job' | 'manual'; record_date: string; kind: string; status: string;
  title: string; notes: string; revision: number; deleted_at: string | null; stage: string;
  created_at: string; started_at: string | null; finished_at: string | null; error: string | null;
  history_days?: number; report_revision?: string; reviewed_count?: number;
}
type Result = { items: RecordItem[]; total: number; today: string }
type Action = 'trash' | 'restore' | 'purge'
const kinds: Record<string, string> = { import: '上传论文', daily: '每日汇报', historical: '历史回查', reading: '论文精读', planning: '研究方案', document: '文档生成', manual: '手动记录' }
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

export default function TaskHistoryPage({ version, onInspect, onCancel, onRetry, initialView = 'all' }: { version: number; onInspect: (id: string) => void; onCancel: (id: string) => void; onRetry: (id: string) => void; initialView?: 'all' | 'active' | 'finished' }) {
  const [result, setResult] = useState<Result | null>(null)
  const [view, setView] = useState<string>(initialView)
  useEffect(() => { setView(initialView) }, [initialView])
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [filters, setFilters] = useState(false)
  const [managing, setManaging] = useState(false)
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
  const toggle = (id: string) => setSelected(current => current.includes(id) ? current.filter(v => v !== id) : [...current, id])
  const ask = (action: Action, ids = selected) => { setActionError(''); setConfirm({ action, ids: [...ids] }) }
  const apply = async () => {
    if (!confirm) return
    setBusy(true); setActionError('')
    try {
      const response = await post('/task-history/batch', { ...confirm, confirmed: true })
      setMessage(`已${{ trash: '移入回收站', restore: '恢复', purge: '永久删除' }[confirm.action]} ${response.updated} 条记录。${response.cleanup_pending ? '部分临时日志文件将在后台继续清理。' : ''}`)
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
  const clearTrash = async () => {
    setBusy(true); setActionError('')
    try {
      const response = await api<{ ids: string[] }>('/task-history?trash=true&selection=ids')
      if (response.ids.length) ask('purge', response.ids)
      else setMessage('回收站为空。')
    } catch (e) { setActionError((e as Error).message) } finally { setBusy(false) }
  }
  return <section className="task-history" aria-label="任务记录管理">
    <div className="task-record-toolbar"><div className="collection-views" aria-label="记录分类">{[['all', '全部'], ['active', '进行中'], ['finished', '已结束'], ['trash', '回收站']].map(([key, title]) => <button key={key} className={view === key ? 'active' : ''} aria-pressed={view === key} onClick={() => { setView(key); setStatus('') }}>{title}</button>)}</div><div className="inline-actions"><HelpHint label="任务管理">使用批量选择可删除或恢复记录，论文与 PDF 保留。更多操作中可编辑记录和继续处理。</HelpHint></div></div>
    <CollectionToolbar label="搜索任务" value={search} onChange={setSearch}><button className={`button ${filters ? 'active' : ''}`} aria-expanded={filters} onClick={() => setFilters(value => !value)}>筛选</button>{!trash && <button className="button primary" disabled={busy || !result} onClick={() => { setActionError(''); setEditor(null) }}>新增</button>}{trash && <button className="button danger-text" disabled={busy || !result} onClick={clearTrash}>清空回收站</button>}<>{!managing && <SelectAllButton disabled={busy || !result?.total} onClick={() => { setManaging(true); selectAll() }} />}<BatchToggle active={managing} disabled={busy} onClick={() => { setManaging(!managing); setSelected([]) }} /></></CollectionToolbar>
    {filters && <div className="task-filters">
      <label className="field">开始日期<input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
      <label className="field">结束日期<input type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
      <label className="field">记录类型<select value={kind} onChange={e => setKind(e.target.value)}><option value="">全部类型</option>{Object.entries(kinds).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
      <label className="field">执行结果<select value={status} disabled={view === 'active' || view === 'finished'} onChange={e => setStatus(e.target.value)}><option value="">全部结果</option>{['completed', 'partial', 'failed', 'cancelled', 'note'].map(key => <option key={key} value={key}>{key === 'note' ? '手动记录' : label(key)}</option>)}</select></label>
      <button className="text-button" onClick={() => { setSearch(''); setQ(''); setKind(''); setStatus(''); setFrom(''); setTo('') }}>清除筛选</button>
    </div>}
    {managing && <BatchSelection ids={eligible.map(item => item.id)} selected={selected} onChange={setSelected} onSelectAll={selectAll} busy={busy} />}
    <div className="list-result-controls"><span>{result ? `共 ${result.total} 项` : '读取中…'}</span><label className="page-size-choice">每页<select aria-label="每页展示数量" value={size} onChange={e => { const value = Number(e.target.value); setSize(value); setPage(1); setSelected([]); try { localStorage.setItem('task-history-page-size', String(value)) } catch {} }}>{[20,50,100].map(n => <option key={n} value={n}>{n}</option>)}</select></label></div>
    {selected.length > 0 && <div className="bulk-actions"><strong>已选 {selected.length} 条</strong>{trash ? <><button className="button small" disabled={busy} onClick={() => ask('restore')}>恢复所选</button><button className="button small danger-text" disabled={busy} onClick={() => ask('purge')}>永久删除所选</button></> : <button className="button small danger-text" disabled={busy} onClick={() => ask('trash')}>删除所选</button>}<button className="text-button" disabled={busy} onClick={() => setSelected([])}>取消选择</button></div>}
    {message && <p className="small-muted" role="status">{message}</p>}
    {(loadError || (actionError && !confirm)) && <p className="error-text" role="alert">{loadError || actionError}</p>}
    {result && !items.length ? <EmptyState title={trash ? '回收站为空' : '暂无任务'} /> : <div className="table-wrap"><table className={`task-history-table compact-task-table ${managing ? 'is-managing' : ''}`}><thead><tr>{managing && <th><span className="sr-only">选择</span></th>}<th>任务</th><th>时间</th><th>文件</th></tr></thead><tbody>{items.map(item => <tr key={item.id} data-record-id={item.id}>
      {managing && <td><input type="checkbox" aria-label={`选择记录 ${item.title}`} disabled={active(item) || busy} checked={selected.includes(item.id)} onChange={() => toggle(item.id)} /></td>}
      <td><strong>{item.title.replace(/^\d{4}-\d{2}-\d{2} · /, '').replace(/^历史检索$/, '历史回查').replace(/^每日报告$/, '每日汇报')}{item.kind === 'historical' && item.history_days ? ` · ${item.history_days} 天` : ''}</strong><div className="task-row-meta">{item.reviewed_count ? <span>{item.reviewed_count} 篇</span> : null}{active(item) && <span className="task-running">{label(item.status)}</span>}{['partial','failed','cancelled'].includes(item.status) && <HelpHint label={label(item.status)}>{item.error || '仍有部分内容未完成，可从更多操作查看详情或继续任务。'}</HelpHint>}{item.notes && <HelpHint label="任务备注">{item.notes}</HelpHint>}</div></td>
      <td title={elapsed(item.started_at || item.created_at, item.finished_at || undefined)}><time>{fmtDate(item.created_at, true)}</time></td>
      <td><div className="task-record-actions">{trash ? <><button className="button small" disabled={busy} onClick={() => ask('restore', [item.id])}>恢复</button><button className="text-button danger-text" disabled={busy} onClick={() => ask('purge', [item.id])}>永久删除</button></> : <>
        <TaskFiles task={item} onError={setActionError} /><button className="button small" onClick={() => setEditor(item)}>编辑</button>
        {active(item) && <a className="button small" href={`#tasks?job=${encodeURIComponent(item.id)}`}>进度</a>}
        <details className="task-record-menu"><summary aria-label={`更多操作：${item.title}`}>···</summary><div className="task-menu-items">{active(item) && <button className="text-button" onClick={() => onInspect(item.id)}>进度</button>}
        {item.report_revision && <a className="text-button" href={['historical', 'import'].includes(item.kind) ? `#history/${encodeURIComponent(item.id)}` : `#archive?date=${item.record_date}&revision=${encodeURIComponent(item.report_revision)}`}>论文列表</a>}

        {active(item) ? <button className="text-button" onClick={() => onCancel(item.id)}>停止</button> : <button className="text-button danger-text" disabled={busy} onClick={() => ask('trash', [item.id])}>删除</button>}
        {!active(item) && item.record_type === 'job' && (['failed', 'cancelled'].includes(item.status) || (item.kind !== 'daily' && item.status === 'partial')) && <button className="text-button" onClick={() => onRetry(item.id)}>继续</button>}</div></details>
      </>}</div></td>
    </tr>)}</tbody></table></div>}
    {result && result.total > size && <div className="task-pagination"><button className="button small" disabled={page === 1} onClick={() => setPage(v => v - 1)}>上一页</button><span>{page} / {Math.ceil(result.total / size)}</span><button className="button small" disabled={page * size >= result.total} onClick={() => setPage(v => v + 1)}>下一页</button></div>}
    {editor !== undefined && result && <RecordEditor item={editor} day={result.today} onClose={() => setEditor(undefined)} onSaved={() => { setEditor(undefined); setReload(v => v + 1); setMessage('记录已保存。') }} />}
    {confirm && <ConfirmAction title={`${{ trash: '删除', restore: '恢复', purge: '永久删除' }[confirm.action]} ${confirm.ids.length} 条记录？`} busy={busy} onCancel={() => setConfirm(null)} onConfirm={apply} confirmLabel={{ trash: '移入任务回收站', restore: '确认恢复', purge: '确认永久删除' }[confirm.action]}>
      <p>{confirm.action === 'purge' ? '将永久删除这些任务的执行日志和备注，无法恢复或重试；以后仍可重新发起任务。' : confirm.action === 'trash' ? '记录将移入任务回收站，可随时恢复。正在运行或排队的任务不能删除。' : '记录会重新显示在任务列表中。'}</p><p>论文、日报归档和已生成文档均保留。</p>{actionError && <p className="error-text" role="alert">{actionError}</p>}
    </ConfirmAction>}
  </section>
}
