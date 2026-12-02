import CollectionToolbar from './CollectionToolbar'
import { useEffect, useRef, useState } from 'react'
import { api, patch, post } from './api'
import type { Obj } from './types'
import { fmtDate } from './utils'
import { parseRoute } from './utils'
import ConfirmAction from './ConfirmAction'
import HelpHint from './HelpHint'
import LoadingState from './LoadingState'
import EmptyState from './EmptyState'
import BatchSelection, { BatchToggle, SelectAllButton } from './BatchSelection'
import { readPageSize, savePageSize } from './library-preferences'
import ReadingWork from './ReadingWork'

const names: Record<string, string> = { coarse: '粗读', deep: '精读', uploaded: '导入' }
const routeKind = () => { const query = new URLSearchParams(parseRoute().query); const kind = query.get('kind') || (query.get('tab') === 'deep' ? 'deep' : ''); return ['coarse', 'deep', 'uploaded'].includes(kind) ? kind : '' }
const routeSearch = () => new URLSearchParams(parseRoute().query).get('q') || ''
const routeTrash = () => new URLSearchParams(parseRoute().query).get('trash') === 'true'

function Editor({ item, close, saved }: { item: Obj; close: () => void; saved: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [title, setTitle] = useState(item.title)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])
  const submit = async () => { setBusy(true); try { await patch(`/document-library/${item.id}`, { title, expected_revision: item.revision }); saved() } catch (e) { setError((e as Error).message) } finally { setBusy(false) } }
  return <dialog ref={dialog} className="confirm-dialog task-editor" onCancel={event => { event.preventDefault(); if (!busy) close() }}><form onSubmit={event => { event.preventDefault(); submit() }}><h2>编辑文档</h2><label className="field">名称<input aria-label="文档名称" autoFocus required maxLength={240} value={title} onChange={event => setTitle(event.target.value)} /></label>{error && <p className="error-text" role="alert">{error}</p>}<div className="inline-actions"><button className="button" type="button" disabled={busy} onClick={close}>取消</button><button className="button primary" disabled={busy || !title.trim()} type="submit">保存</button></div></form></dialog>
}

export default function DocumentLibrary() {
  const upload = useRef<HTMLInputElement>(null)
  const [data, setData] = useState<Obj | null>(null)
  const [search, setSearch] = useState(routeSearch)
  const [query, setQuery] = useState(routeSearch)
  const [kind, setKind] = useState(routeKind)
  const [trash, setTrash] = useState(routeTrash)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(readPageSize)
  const [revision, setRevision] = useState(0)
  const [workCount, setWorkCount] = useState(0)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [selecting, setSelecting] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [editor, setEditor] = useState<Obj | null>(null)
  const [confirm, setConfirm] = useState<{ action: 'trash' | 'purge'; ids: string[] } | null>(null)
  const parameters = new URLSearchParams({ q: query, kind, trash: String(trash) }).toString()
  const pending = busy || loading || search.trim() !== query
  useEffect(() => { const change = () => { if (parseRoute().page === 'documents') { setKind(routeKind()); setTrash(routeTrash()); setSearch(routeSearch()); setQuery(routeSearch()) } }; window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  useEffect(() => {
    if (parseRoute().page !== 'documents') return
    const params = new URLSearchParams()
    if (kind) params.set('kind', kind)
    if (query) params.set('q', query)
    if (trash) params.set('trash', 'true')
    window.history.replaceState(null, '', '#documents' + (params.size ? '?' + params.toString() : ''))
  }, [kind, query, trash])
  useEffect(() => { const timer = setTimeout(() => setQuery(search.trim()), 250); return () => clearTimeout(timer) }, [search])
  useEffect(() => { setPage(1); setSelected([]) }, [parameters])
  useEffect(() => {
    let live = true, pending = false
    setLoading(true)
    const load = async () => { if (pending) return; pending = true; try {
      const value = await api(`/document-library?${parameters}&page=${page}&page_size=${size}`)
      if (live) { const last = Math.max(1, Math.ceil(value.total / size)); if (page > last) setPage(last); else setData(value); setLoadError('') }
    } catch (e) { if (live) setLoadError((e as Error).message) } finally { pending = false; if (live) setLoading(false) } }
    load(); const timer = setInterval(load, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [parameters, page, size, revision])
  const mutate = async (operation: () => Promise<any>) => { setBusy(true); setError(''); try { await operation(); setRevision(value => value + 1); return true } catch (e) { setError((e as Error).message); return false } finally { setBusy(false) } }
  const act = async (action: 'trash' | 'restore' | 'purge', ids = selected) => {
    if (await mutate(() => post('/document-library/batch', { ids, action, confirmed: true }))) { setSelected([]); setConfirm(null) }
  }
  const selectAll = async (clearTrash = false) => {
    setBusy(true); setError('')
    try {
      const value = await api(`/document-library?${clearTrash ? 'trash=true' : parameters}&selection=ids`)
      if (clearTrash) { if (value.ids.length) setConfirm({ action: 'purge', ids: value.ids }) }
      else setSelected(value.ids)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const importFiles = async (files: FileList | null) => {
    if (!files) return
    const added = await mutate(async () => { for (const file of files) {
      if (file.size > 50 * 1024 * 1024) throw new Error('单个文件最多 50 MB。')
      await api(`/document-library/upload?filename=${encodeURIComponent(file.name)}`, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file }, 120000)
    } })
    if (added) { setKind('uploaded'); setTrash(false); setSearch(''); setQuery(''); setPage(1) }
    if (upload.current) upload.current.value = ''
  }
  const download = (item: Obj) => mutate(async () => {
    const response = await fetch(`/api/document-library/${item.id}/download`)
    if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || '下载失败。') }
    const url = URL.createObjectURL(await response.blob()); const link = document.createElement('a')
    link.href = url; link.download = item.title.toLowerCase().endsWith(item.extension) ? item.title : item.title + item.extension
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000)
  })
  const total = data?.total || 0
  return <section className="document-library coarse-downloads" aria-label="文档库文件">
    <CollectionToolbar label="搜索文档" placeholder="搜索文件名" value={search} onChange={setSearch}>
      <select aria-label="文档类型" value={kind} onChange={event => setKind(event.target.value)}><option value="">全部类型</option><option value="coarse">粗读</option><option value="deep">精读</option><option value="uploaded">导入</option></select>
      <button className={`button ${trash ? 'active' : ''}`} onClick={() => setTrash(!trash)}>{trash ? '返回文档' : '回收站'}</button>
      {!trash && <><input ref={upload} type="file" hidden multiple accept=".pdf,.pptx,.ppt,.tex,.zip,.docx" onChange={event => importFiles(event.target.files)} /><button className="button primary" disabled={busy} onClick={() => upload.current?.click()}>新增</button><HelpHint label="新增文档">上传本地 PDF、演示稿、Word、TeX 或源码包，每个文件最多 50 MB。</HelpHint></>}
      <>{!selecting && <SelectAllButton disabled={pending || !total} onClick={() => { setSelecting(true); selectAll() }} />}<BatchToggle active={selecting} disabled={pending || (!total && !selecting)} onClick={() => { setSelecting(!selecting); setSelected([]) }} /></>
    </CollectionToolbar>
    <div className="list-result-controls"><span>{total} 项文档</span><div className="inline-actions">{trash && <button className="text-button danger-text" disabled={pending || !total} onClick={() => selectAll(true)}>清空回收站</button>}</div></div>
    {selecting && <BatchSelection ids={(data?.items || []).map((item: Obj) => item.id)} selected={selected} onChange={setSelected} onSelectAll={() => selectAll()} busy={pending} />}
    {selected.length > 0 && <div className="bulk-actions">{trash ? <><button className="button small" disabled={busy} onClick={() => act('restore')}>恢复所选</button><button className="button small danger-text" disabled={busy} onClick={() => setConfirm({ action: 'purge', ids: [...selected] })}>永久删除所选</button></> : <button className="button small danger-text" disabled={busy} onClick={() => setConfirm({ action: 'trash', ids: [...selected] })}>删除所选</button>}</div>}
    {(error || loadError) && <p className="error-text" role="alert">{error || loadError}</p>}
    {!trash && (!kind || kind === 'deep') && <ReadingWork query={query} onCount={setWorkCount} onUpdated={() => setRevision(value => value + 1)} />}
    {!data ? <LoadingState>加载中…</LoadingState> : !data.items.length ? (trash || (kind && kind !== 'deep') || !workCount ? <EmptyState title={trash ? '回收站为空' : '暂无文档'} /> : null) : <div className="today-task-list">{data.items.map((item: Obj) => <article className="today-task-row" key={item.id}>
      {selecting && <input className="document-choice" type="checkbox" aria-label={`选择文档 ${item.title}`} disabled={busy} checked={selected.includes(item.id)} onChange={event => setSelected(current => event.target.checked ? [...current, item.id] : current.filter(id => id !== item.id))} />}
      <div className="today-task-name"><strong>{item.title}</strong><div className="task-row-meta"><span>{names[item.kind]}</span><time>{fmtDate(item.created_at, true)}</time></div></div>
      <div className="task-record-actions">{trash ? <><button className="button small" disabled={busy} onClick={() => act('restore', [item.id])}>恢复</button><button className="text-button danger-text" disabled={busy} onClick={() => setConfirm({ action: 'purge', ids: [item.id] })}>永久删除</button></> : <><button className="button primary small" disabled={busy} onClick={() => download(item)}>下载</button><button className="button small" disabled={busy} onClick={() => setEditor(item)}>编辑</button><details className="task-record-menu"><summary aria-label={`更多操作：${item.title}`}>···</summary><div className="task-menu-items"><button className="text-button" disabled={busy} onClick={() => mutate(() => post(`/document-library/${item.id}/open-folder`))}>文件夹</button><button className="text-button danger-text" disabled={busy} onClick={() => setConfirm({ action: 'trash', ids: [item.id] })}>删除</button></div></details></>}</div>
    </article>)}</div>}
    <div className="pagination"><label className="page-size-choice">每页<select aria-label="每页展示数量" value={size} onChange={e => { const value = Number(e.target.value); setSize(value); savePageSize(value); setPage(1) }}>{[20,50,100].map(value => <option key={value} value={value}>{value}</option>)}</select></label><span>第 {page} / {Math.max(1, Math.ceil(total / size))} 页</span><button className="button small" disabled={busy || page === 1} onClick={() => setPage(page - 1)}>上一页</button><button className="button small" disabled={busy || page * size >= total} onClick={() => setPage(page + 1)}>下一页</button></div>
    {editor && <Editor item={editor} close={() => setEditor(null)} saved={() => { setEditor(null); setRevision(value => value + 1) }} />}
    {confirm && <ConfirmAction title={`${confirm.action === 'purge' ? '永久删除' : '删除'}所选 ${confirm.ids.length} 项文档？`} busy={busy} onCancel={() => setConfirm(null)} onConfirm={() => act(confirm.action, confirm.ids)}><p>{confirm.action === 'purge' ? '将永久删除所选文档文件；原始论文与汇报记录保留。' : '文档移入回收站，可恢复。'}</p>{error && <p className="error-text" role="alert">{error}</p>}</ConfirmAction>}
  </section>
}
