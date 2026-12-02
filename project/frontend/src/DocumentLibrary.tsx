import { useEffect, useRef, useState } from 'react'
import { api, patch, post } from './api'
import type { Obj } from './types'
import { fmtDate } from './utils'
import { parseRoute } from './utils'
import ConfirmAction from './ConfirmAction'
import HelpHint from './HelpHint'
import LoadingState from './LoadingState'
import EmptyState from './EmptyState'

const names: Record<string, string> = { coarse: '粗读', deep: '精读', uploaded: '导入' }
const routeKind = () => { const query = new URLSearchParams(parseRoute().query); const kind = query.get('kind') || (query.get('tab') === 'deep' ? 'deep' : ''); return ['coarse', 'deep', 'uploaded'].includes(kind) ? kind : '' }

function Editor({ item, close, saved }: { item: Obj; close: () => void; saved: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [title, setTitle] = useState(item.title)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])
  const submit = async () => { setBusy(true); try { await patch(`/document-library/${item.id}`, { title, expected_revision: item.revision }); saved() } catch (e) { setError((e as Error).message) } finally { setBusy(false) } }
  return <dialog ref={dialog} className="confirm-dialog task-editor" onCancel={event => { event.preventDefault(); if (!busy) close() }}><form onSubmit={event => { event.preventDefault(); submit() }}><h2>重命名</h2><label className="field">名称<input aria-label="文档名称" autoFocus required maxLength={240} value={title} onChange={event => setTitle(event.target.value)} /></label>{error && <p className="error-text" role="alert">{error}</p>}<div className="inline-actions"><button className="button" type="button" disabled={busy} onClick={close}>取消</button><button className="button primary" disabled={busy || !title.trim()} type="submit">保存</button></div></form></dialog>
}

export default function DocumentLibrary() {
  const upload = useRef<HTMLInputElement>(null)
  const [data, setData] = useState<Obj | null>(null)
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState(routeKind)
  const [trash, setTrash] = useState(false)
  const [page, setPage] = useState(1)
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [editor, setEditor] = useState<Obj | null>(null)
  const [deleting, setDeleting] = useState<Obj | null>(null)
  useEffect(() => { const change = () => setKind(routeKind()); window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  useEffect(() => { const timer = setTimeout(() => { setQuery(search.trim()); setPage(1) }, 250); return () => clearTimeout(timer) }, [search])
  useEffect(() => { setPage(1) }, [kind, trash])
  useEffect(() => {
    let live = true, pending = false
    const load = async () => { if (pending) return; pending = true; try {
      const value = await api(`/document-library?q=${encodeURIComponent(query)}&kind=${kind}&trash=${trash}&page=${page}&page_size=20`)
      if (live) { const last = Math.max(1, Math.ceil(value.total / 20)); if (page > last) setPage(last); else setData(value); setError('') }
    } catch (e) { if (live) setError((e as Error).message) } finally { pending = false } }
    load(); const timer = setInterval(load, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [query, kind, trash, page, revision])
  const mutate = async (operation: () => Promise<any>) => { setBusy(true); setError(''); try { await operation(); setRevision(value => value + 1); return true } catch (e) { setError((e as Error).message); return false } finally { setBusy(false) } }
  const importFiles = async (files: FileList | null) => {
    if (!files) return
    const added = await mutate(async () => { for (const file of files) {
      if (file.size > 50 * 1024 * 1024) throw new Error('单个文件最多 50 MB。')
      const response = await fetch(`/api/document-library/upload?filename=${encodeURIComponent(file.name)}`, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file })
      if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || '导入失败。') }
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
  const remove = async () => { if (deleting && await mutate(() => api(`/document-library/${deleting.id}?permanent=${trash}`, { method: 'DELETE', body: JSON.stringify({ confirmed: true }) }))) setDeleting(null) }
  const total = data?.total || 0
  return <section className="document-library coarse-downloads" aria-label="文档库文件"><div className="documents-toolbar"><label className="field document-search"><span className="sr-only">搜索文档</span><input aria-label="搜索文档" placeholder="搜索文件名" value={search} onChange={event => setSearch(event.target.value)} /></label><select aria-label="文档类型" value={kind} onChange={event => setKind(event.target.value)}><option value="">全部类型</option><option value="coarse">粗读</option><option value="deep">精读</option><option value="uploaded">导入</option></select><button className={`button small ${trash ? 'active' : ''}`} onClick={() => setTrash(!trash)}>{trash ? '返回文档' : '回收站'}</button>{!trash && <><input ref={upload} type="file" hidden multiple accept=".pdf,.pptx,.ppt,.tex,.zip,.docx" onChange={event => importFiles(event.target.files)} /><button className="button primary small" disabled={busy} onClick={() => upload.current?.click()}>新增</button><HelpHint label="新增文档">上传本地 PDF、演示稿、Word、TeX 或源码包，每个文件最多 50 MB。</HelpHint></>}</div>{error && <p className="error-text" role="alert">{error}</p>}{!data ? <LoadingState>加载中…</LoadingState> : !data.items.length ? <EmptyState title={trash ? '回收站为空' : '暂无文档'} /> : <div className="today-task-list">{data.items.map((item: Obj) => <article className="today-task-row" key={item.id}><div className="today-task-name"><strong>{item.title}</strong><div className="task-row-meta"><span>{names[item.kind]}</span><time>{fmtDate(item.created_at, true)}</time></div></div><div className="task-record-actions">{trash ? <><button className="button small" disabled={busy} onClick={() => mutate(() => post(`/document-library/${item.id}/restore`))}>恢复</button><button className="text-button danger-text" disabled={busy} onClick={() => setDeleting(item)}>永久删除</button></> : <><button className="button primary small" disabled={busy} onClick={() => download(item)}>下载</button><details className="task-record-menu"><summary aria-label={`管理文档：${item.title}`}>···</summary><div className="task-menu-items"><button className="text-button" disabled={busy} onClick={() => setEditor(item)}>重命名</button><button className="text-button" disabled={busy} onClick={() => mutate(() => post(`/document-library/${item.id}/open-folder`))}>文件夹</button><button className="text-button danger-text" disabled={busy} onClick={() => setDeleting(item)}>删除</button></div></details></>}</div></article>)}</div>}{total > 20 && <div className="task-pagination"><button className="button small" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button><span>{page} / {Math.ceil(total / 20)}</span><button className="button small" disabled={page * 20 >= total} onClick={() => setPage(page + 1)}>下一页</button></div>}{editor && <Editor item={editor} close={() => setEditor(null)} saved={() => { setEditor(null); setRevision(value => value + 1) }} />}{deleting && <ConfirmAction title={trash ? '永久删除文档？' : '移入文档回收站？'} busy={busy} onCancel={() => setDeleting(null)} onConfirm={remove}><p>{trash ? '删除生成的文件副本或上传文件；原始论文与汇报记录保留。' : '文档可恢复，任务与论文保留。'}</p></ConfirmAction>}</section>
}
