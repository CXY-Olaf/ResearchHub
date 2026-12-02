import LoadingState from './LoadingState'
import { useEffect, useState } from 'react'
import { api, patch, post } from './api'
import type { Obj, Taxonomy, Work } from './types'
import { label } from './utils'
import { readPageSize, savePageSize } from './library-preferences'
import ConfirmAction from './ConfirmAction'
import ReadingSelection from './ReadingSelection'
import CoarsePaperCard from './CoarsePaperCard'
import LibraryFilters from './LibraryFilters'
import LibraryCategories from './LibraryCategories'
import EmptyState from './EmptyState'
import PaperUpload from './PaperUpload'

type Filters = Record<string, string>
const accepted = ['q','domain','task','method','reading_status','source','venue','year','track','openness','input','output','duplex','runtime_av_only','capability','trash','untagged','page']
const parse = (query: string): Filters => Object.fromEntries([...new URLSearchParams(query)].filter(([key]) => accepted.includes(key)))
const axes = { domain: '领域', task: '任务', method: '方法' } as const
const names: Obj = { source: '来源', venue: '会议', year: '年份', track: '类别', reading_status: '阅读状态', openness: '资源', input: '输入', output: '输出', duplex: '全双工', runtime_av_only: '仅音视频推理', capability: '能力', untagged: '分类' }

export default function LibraryPage({ taxonomy, query, run, busy, version }: { taxonomy: Taxonomy; query: string; run: (f: () => Promise<any>, success?: string) => Promise<any>; busy: boolean; version: number }) {
  const [filters, setFilters] = useState<Filters>(() => parse(query))
  const [search, setSearch] = useState(filters.q || '')
  const [data, setData] = useState<{ items: Work[]; total: number; page: number; page_size: number }>({ items: [], total: 0, page: 1, page_size: 20 })
  const [facets, setFacets] = useState<Obj>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [views, setViews] = useState<Obj[]>([])
  const [checked, setChecked] = useState<string[]>([])
  const [selectionMode, setSelectionMode] = useState(false)
  const [showFilters, setShowFilters] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [pageSize, setPageSize] = useState(readPageSize)
  const [deleting, setDeleting] = useState(false)
  const [purging, setPurging] = useState<string[] | null>(null)
  const [selecting, setSelecting] = useState(false)
  const [reading, setReading] = useState<string[] | null>(null)
  const trash = filters.trash === 'true'
  const chips = Object.entries(filters).filter(([key, value]) => value && !['q','trash','page'].includes(key) && !(key === 'reading_status' && ['favorite','later'].includes(value)))
  const scope = JSON.stringify(Object.entries(filters).filter(([key]) => key !== 'page').sort())
  const apply = (next: Filters) => { const params = new URLSearchParams(Object.entries(next).filter(([, value]) => Boolean(value))); window.location.hash = `papers?${params}`; setFilters(next) }
  const change = (key: string, value: string) => {
    const next = { ...filters, [key]: value, page: '1' }
    if (!['page', 'untagged'].includes(key)) next.untagged = ''
    apply(next)
  }
  const toggleUntagged = () => apply({ ...filters, untagged: filters.untagged === 'true' ? '' : 'true', domain: '', task: '', method: '', page: '1' })
  const clear = () => apply({ q: filters.q || '', trash: trash ? 'true' : '', ...(['favorite','later'].includes(filters.reading_status) ? { reading_status: filters.reading_status } : {}) })
  useEffect(() => { const next = parse(query); setFilters(current => JSON.stringify(current) === JSON.stringify(next) ? current : next); setSearch(next.q || '') }, [query])
  useEffect(() => setChecked([]), [scope])
  useEffect(() => { let live = true; api('/settings').then(value => { if (live) setViews(value.saved_views || []) }).catch(() => {}); return () => { live = false } }, [])
  useEffect(() => { let live = true; api(`/paper-filters?trash=${trash}`).then(value => { if (live) setFacets(value) }).catch(() => {}); return () => { live = false } }, [trash, version])
  useEffect(() => {
    let live = true; setLoading(true); setError('')
    api(`/papers?${new URLSearchParams({ ...filters, page_size: String(pageSize) })}`).then(result => {
      if (!live) return
      const last = Math.max(1, Math.ceil(result.total / result.page_size))
      if (result.page > last) apply({ ...filters, page: String(last) }); else setData(result)
    }).catch(e => { if (live) setError(e.message) }).finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [filters, version, pageSize])
  const manage = async (action: string, ids = checked) => {
    setError('')
    const result = await run(async () => { try { return await post('/papers/batch', { ids, action, confirmed: ['trash','purge'].includes(action) }) } catch (e) { setError((e as Error).message); throw e } }, action === 'trash' ? '已移至回收站，可恢复。' : action === 'restore' ? '论文已恢复。' : action === 'purge' ? '已永久删除。' : '阅读状态已更新。')
    if (result) { setChecked([]); setPurging(null); setDeleting(false) }
  }
  const selectAll = async () => {
    setSelecting(true); setError('')
    try { const result = await api(`/papers?${new URLSearchParams({ ...filters, selection: 'ids' })}`); setChecked(result.ids) } catch (e) { setError((e as Error).message) } finally { setSelecting(false) }
  }
  const clearTrash = async () => {
    setSelecting(true); setError('')
    try { const result = await api('/papers?trash=true&selection=ids'); if (result.ids.length) setPurging(result.ids); else setError('回收站已经是空的。') } catch (e) { setError((e as Error).message) } finally { setSelecting(false) }
  }
  const saveView = async (name: string, draft: Filters) => {
    const next = [...views.filter(v => v.name !== name), { name, filters: Object.fromEntries(Object.entries(draft).filter(([key, value]) => value && !['page','trash'].includes(key))) }]
    const result = await run(() => patch('/settings', { saved_views: next }), '常用筛选已保存。')
    if (result) setViews(next)
    return Boolean(result)
  }
  const tag = (axis: string, id: string) => {
    const current = (filters[axis] || '').split(',').filter(Boolean)
    change(axis, current.includes(id) ? current.join(',') : [...current, id].join(','))
    document.getElementById('library-search')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const chip = (key: string, value: string) => key === 'untagged' ? '未标注' : key in axes ? value.split(',').map(id => taxonomy[key as keyof typeof axes]?.find(t => t.id === id)?.name || id).join('、') : key === 'runtime_av_only' ? '是' : key === 'source' ? ({ uploaded: '我上传的', arxiv: 'arXiv', github: 'GitHub' } as Obj)[value] || value : label(value)
  const rowAction = (event: React.MouseEvent<HTMLButtonElement>, action: () => void) => { event.currentTarget.closest('details')?.removeAttribute('open'); action() }
  return <section className="library-page">
    <p className="library-intro">先看粗读介绍和标签，找到值得深入阅读的论文，再选择精读。</p>
    <div id="library-search" className="library-searchbar"><form className="search-form" onSubmit={e => { e.preventDefault(); change('q', search.trim()) }}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/></svg><input aria-label="搜索论文" placeholder="搜索论文标题或摘要" value={search} onChange={e => setSearch(e.target.value)} /><button className="button" type="submit">搜索</button></form><button className={`button library-filter-toggle ${showFilters || chips.length ? 'active' : ''}`} aria-expanded={showFilters} aria-controls="library-filter-panel" onClick={() => setShowFilters(value => !value)}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="16" cy="17" r="3"/></svg>筛选论文{chips.length > 0 && <span className="filter-count">{chips.length}</span>}</button><button className="button primary library-upload-button" disabled={busy} onClick={() => setUploading(true)}>上传 PDF</button></div>
    <LibraryCategories taxonomy={taxonomy} facets={facets} filters={filters} total={facets.total ?? data.total} onSelect={change} onClear={axis => change(axis, '')} onUntagged={toggleUntagged} />
    {showFilters && <LibraryFilters key={scope} filters={filters} taxonomy={taxonomy} facets={facets} views={views} busy={busy} onApply={draft => { apply({ ...draft, page: '1' }); setShowFilters(false) }} onClose={() => setShowFilters(false)} onSave={saveView} />}
    <div className="library-viewbar"><div className="collection-views" aria-label="论文视图">{[['','全部论文'],['uploaded','我上传的'],['favorite','收藏'],['later','稍后读']].map(([value, name]) => <button key={value} className={!trash && (filters.source === 'uploaded' && !filters.reading_status ? 'uploaded' : ['favorite','later'].includes(filters.reading_status) ? filters.reading_status : '') === value ? 'active' : ''} onClick={() => apply({ ...filters, source: value === 'uploaded' ? 'uploaded' : filters.source === 'uploaded' ? '' : filters.source || '', reading_status: value === 'uploaded' ? '' : value, trash: '', page: '1' })}>{name}</button>)}</div><button className={`library-trash-link ${trash ? 'active' : ''}`} onClick={() => apply({ trash: trash ? '' : 'true', page: '1' })}>回收站</button></div>
    {chips.length > 0 && <div className="filter-chips library-active-filters">{chips.map(([key, value]) => <button title="移除此筛选条件" key={key} onClick={() => change(key, '')}>{axes[key as keyof typeof axes] || names[key] || key}：{chip(key, value)}<span aria-hidden="true">×</span></button>)}<button className="text-button" onClick={clear}>清空筛选</button></div>}
    <div className="library-result-header"><span>{loading ? '正在整理列表…' : `${data.total} 篇${trash ? '回收站论文' : '论文'}`}{checked.length > 0 && <strong> · {checked.length} 篇已选</strong>}</span><div>{trash && <button className="text-button danger-text" disabled={busy || selecting || (data.total === 0 && chips.length === 0 && !filters.q)} onClick={clearTrash}>清空回收站</button>}<button className="button small" disabled={!data.total && !selectionMode} aria-pressed={selectionMode} onClick={() => { setSelectionMode(value => !value); setChecked([]) }}>{selectionMode ? '完成选择' : '批量选择'}</button></div></div>
    {selectionMode && <div className="management-toolbar selection-toolbar"><label className="checkbox-line"><input type="checkbox" aria-label="全选本页论文" checked={data.items.length > 0 && data.items.every(p => checked.includes(p.id))} ref={element => { if (element) element.indeterminate = data.items.some(p => checked.includes(p.id)) && !data.items.every(p => checked.includes(p.id)) }} onChange={e => setChecked(e.target.checked ? [...new Set([...checked, ...data.items.map(p => p.id)])] : checked.filter(id => !data.items.some(p => p.id === id)))} />本页全选</label><button className="text-button" disabled={selecting || loading || !data.total} onClick={selectAll}>{selecting ? '选择中…' : '选择全部结果'}</button><span>已选 {checked.length} 篇</span></div>}
    {checked.length > 0 && <div className="bulk-actions" aria-label="批量操作">{trash ? <><button className="button small" disabled={busy} onClick={() => manage('restore')}>恢复所选</button><button className="button small danger-text" disabled={busy} onClick={() => setPurging([...checked])}>永久删除所选</button></> : <><button className="button primary small" disabled={busy} onClick={() => setReading([...checked])}>精读所选论文</button><button className="button small" disabled={busy} onClick={() => manage('favorite')}>收藏</button><select aria-label="标记所选论文" value="" disabled={busy} onChange={e => { if (e.target.value) manage(e.target.value) }}><option value="">标记阅读状态</option>{[['later','稍后读'],['read','标记已读'],['unread','标记未读']].map(([value, name]) => <option value={value} key={value}>{name}</option>)}</select><button className="button small danger-text" disabled={busy} onClick={() => setDeleting(true)}>删除所选</button></>}<button className="text-button" onClick={() => setChecked([])}>取消选择</button></div>}
    {error && <p className="error-text" role="alert">{error}</p>}
    <section className="library-results" aria-label="论文列表"><h2 className="sr-only">论文列表</h2>{loading && !data.items.length ? <LoadingState>正在读取论文…</LoadingState> : !data.items.length ? <EmptyState title={trash && !chips.length && !filters.q ? '回收站是空的' : '没有匹配的论文'} description={trash ? '删除的论文会保留在这里，可恢复或永久删除。' : '可以调整关键词或筛选条件。'} action={(chips.length > 0 || filters.q) ? <button className="button small" onClick={clear}>清空筛选</button> : undefined} /> : data.items.map(p => <div className={`selectable-paper library-paper-card ${checked.includes(p.id) ? 'selected' : ''}`} key={p.id}>
      {selectionMode && <input type="checkbox" aria-label={`选择 ${p.title}`} checked={checked.includes(p.id)} onChange={e => setChecked(e.target.checked ? [...checked, p.id] : checked.filter(id => id !== p.id))} />}
      <div className="selectable-paper-content"><CoarsePaperCard paper={p} taxonomy={taxonomy} onTag={tag} /><footer className="paper-quick-actions"><span>{label(p.annotation?.reading_status || 'unread')}</span><div>{trash ? <><button className="button small" disabled={busy} onClick={() => manage('restore', [p.id])}>恢复</button><button className="text-button danger-text" disabled={busy} onClick={() => setPurging([p.id])}>永久删除</button></> : <><button className="button small" disabled={busy} onClick={() => setReading([p.id])}>选择精读</button><button className={`paper-star ${p.annotation?.reading_status === 'favorite' ? 'active' : ''}`} aria-label={p.annotation?.reading_status === 'favorite' ? '取消收藏论文' : '收藏论文'} title={p.annotation?.reading_status === 'favorite' ? '取消收藏' : '收藏'} disabled={busy} onClick={() => manage(p.annotation?.reading_status === 'favorite' ? 'unread' : 'favorite', [p.id])}><svg viewBox="0 0 24 24" fill={p.annotation?.reading_status === 'favorite' ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z"/></svg></button><details className="paper-more-menu"><summary title="更多操作" aria-label={`更多操作：${p.title}`}>⋯</summary><div><button disabled={busy} onClick={e => rowAction(e, () => manage('later', [p.id]))}>稍后读</button><button disabled={busy} onClick={e => rowAction(e, () => manage('read', [p.id]))}>标记已读</button><button disabled={busy} onClick={e => rowAction(e, () => manage('unread', [p.id]))}>标记未读</button><button className="danger-text" disabled={busy} onClick={e => rowAction(e, () => { setChecked([p.id]); setDeleting(true) })}>删除论文</button></div></details></>}</div></footer></div>
    </div>)}</section>
    <div className="pagination"><label className="page-size-choice">每页<select aria-label="每页展示数量" value={pageSize} onChange={e => { const value = Number(e.target.value); savePageSize(value); setPageSize(value); apply({ ...filters, page: '1' }) }}>{[20,50,100].map(value => <option key={value} value={value}>{value}</option>)}</select></label><span>第 {data.page} / {Math.max(1, Math.ceil(data.total / pageSize))} 页</span><button className="button small" disabled={data.page <= 1 || loading} onClick={() => change('page', String(data.page - 1))}>上一页</button><button className="button small" disabled={data.page * pageSize >= data.total || loading} onClick={() => change('page', String(data.page + 1))}>下一页</button></div>
    {uploading && <PaperUpload onClose={() => setUploading(false)} onUploaded={() => { apply({ source: 'uploaded' }); run(async () => ({})) }} />}
    {reading && <ReadingSelection ids={reading} onClose={() => setReading(null)} onSaved={result => { setReading(null); setChecked([]); run(async () => result); window.location.hash = 'documents?kind=deep' }} />}
    {deleting && <ConfirmAction title={`删除所选 ${checked.length} 篇论文？`} busy={busy} onCancel={() => setDeleting(false)} onConfirm={() => manage('trash')}><p>论文将移入回收站，可随时恢复。笔记和已有精读、文档保留。</p>{error && <p role="alert" className="error-text">{error}</p>}</ConfirmAction>}
    {purging && <ConfirmAction title={`永久删除 ${purging.length} 篇回收站论文？`} busy={busy} onCancel={() => setPurging(null)} onConfirm={() => manage('purge', purging)} confirmLabel="确认永久删除"><p>将永久删除所选论文，无法撤销。清空回收站会包含所有分页及筛选范围之外的论文；旧日报和已生成文档保留。</p>{error && <p role="alert" className="error-text">{error}</p>}</ConfirmAction>}
  </section>
}
