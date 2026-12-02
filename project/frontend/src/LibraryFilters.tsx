import { useState } from 'react'
import type { Obj, Tag, Taxonomy } from './types'
import { label } from './utils'

type Filters = Record<string, string>
const fields = [['domain', '研究领域'], ['task', '研究任务'], ['method', '研究方法']] as const

function TagPicker({ title, tags, value, onChange }: { title: string; tags: Tag[]; value: string; onChange: (value: string) => void }) {
  const [search, setSearch] = useState('')
  const selected = value.split(',').filter(Boolean)
  const options = tags.filter(t => !search || `${t.name} ${t.id} ${t.definition || ''}`.toLowerCase().includes(search.toLowerCase()))
  return <details className="library-tag-picker"><summary><strong>{title}</strong><span>{selected.length ? `已选 ${selected.length} 项` : '不限'}</span></summary><div>
    <input type="search" aria-label={`查找${title}标签`} placeholder="查找标签" value={search} onChange={e => setSearch(e.target.value)} />
    <div className="library-tag-options">{options.map(tag => <label className="checkbox-line" key={tag.id} title={tag.definition}><input type="checkbox" checked={selected.includes(tag.id)} onChange={() => onChange((selected.includes(tag.id) ? selected.filter(id => id !== tag.id) : [...selected, tag.id]).join(','))} />{tag.name}</label>)}{!options.length && <p className="small-muted">没有匹配的标签</p>}</div>
    {selected.length > 0 && <button type="button" className="text-button" onClick={() => onChange('')}>清空此组</button>}
  </div></details>
}

export default function LibraryFilters({ filters, taxonomy, facets, views, busy, onApply, onClose, onSave }: { filters: Filters; taxonomy: Taxonomy; facets: Obj; views: Obj[]; busy: boolean; onApply: (filters: Filters) => void; onClose: () => void; onSave: (name: string, filters: Filters) => Promise<boolean> }) {
  const [draft, setDraft] = useState<Filters>({ ...filters })
  const [name, setName] = useState('')
  const [message, setMessage] = useState('')
  const set = (key: string, value: string) => setDraft(current => ({ ...current, [key]: value }))
  const select = (key: string, title: string, values: { value: string; name?: string }[]) => {
    const choices = draft[key] && !values.some(v => v.value === draft[key]) ? [{ value: draft[key] }, ...values] : values
    return <label className="field">{title}<select aria-label={title} value={draft[key] || ''} onChange={e => set(key, e.target.value)}><option value="">不限</option>{choices.map(v => <option key={v.value} value={v.value}>{v.name || v.value}</option>)}</select></label>
  }
  return <section id="library-filter-panel" className="library-filter-panel filters" aria-label="论文筛选">
    <header><div><h2>筛选论文</h2><p>先按粗读标签挑方向，其他条件按需展开。同组标签可多选。</p></div><button type="button" className="text-button" onClick={onClose}>收起筛选</button></header>
    <form onSubmit={e => { e.preventDefault(); onApply(draft) }}>
      <div className="library-tag-pickers">{fields.map(([axis, title]) => <TagPicker key={axis} title={title} tags={taxonomy[axis]} value={draft[axis] || ''} onChange={value => set(axis, value)} />)}</div>
      <div className="library-common-filters">{select('source', '论文来源', (facets.sources || []).map((v: Obj) => ({ value: v.value, name: ({ uploaded: '我上传的', arxiv: 'arXiv', github: 'GitHub' } as Obj)[v.value] || v.value })))}{select('year', '发表年份', facets.years || [])}{select('reading_status', '阅读状态', ['unread', 'read', 'favorite', 'later', 'irrelevant'].map(value => ({ value, name: label(value) })))}</div>
      <details className="library-more-filters"><summary>更多条件：会议、资源与能力</summary><div className="library-common-filters">
        {select('venue', '发表会议', facets.venues || [])}
        <label className="field">论文类别<input value={draft.track || ''} onChange={e => set('track', e.target.value)} placeholder="如 main、Findings、workshop" /></label>
        {select('openness', '资源开放情况', ['available', 'partial', 'promised', 'unavailable', 'unknown'].map(value => ({ value, name: label(value) })))}
        <label className="field">输入模态<input value={draft.input || ''} onChange={e => set('input', e.target.value)} placeholder="如 video、audio" /></label><label className="field">输出模态<input value={draft.output || ''} onChange={e => set('output', e.target.value)} placeholder="如 text、audio" /></label>
        {select('duplex', '全双工范围', Object.entries({ audio_only: '纯语音全双工', audio_visual: '音视频全双工', action_concurrent: '行动与交互同时进行', system_orchestrated: '系统协调并行', command_interrupt_only: '仅支持命令打断', not_demonstrated: '尚未展示', unknown: '尚未核验' }).map(([value, name]) => ({ value, name })))}
        <label className="field">需要具备的能力<select value={draft.capability?.split(':')[0] || ''} onChange={e => set('capability', e.target.value ? `${e.target.value}:demonstrated` : '')}><option value="">不限</option>{Object.entries({ continuous_input: '持续接收输入', streaming_output: '流式输出', receives_during_output: '输出时接收新信息', modifies_response: '依据新信息修改回应' }).map(([id, title]) => <option key={id} value={id}>{title}</option>)}</select></label>
        {draft.capability && select('capability', '能力证据', ['demonstrated', 'claimed', 'unknown', 'absent'].map(status => ({ value: `${draft.capability.split(':')[0]}:${status}`, name: label(status) })))}
      </div><label className="checkbox-line"><input type="checkbox" checked={draft.runtime_av_only === 'true'} onChange={e => set('runtime_av_only', e.target.checked ? 'true' : '')} />推理时只需要音视频输入</label></details>
      <details className="library-saved-filters"><summary>常用筛选组合</summary>{views.length > 0 && <label className="field">使用已保存条件<select defaultValue="" onChange={e => { const view = views[Number(e.target.value)]; if (view) setDraft({ ...view.filters, trash: filters.trash || '' }) }}><option value="" disabled>选择一组常用条件</option>{views.map((v, i) => <option value={i} key={i}>{v.name}</option>)}</select></label>}<div className="library-save-row"><input aria-label="筛选组合名称" value={name} onChange={e => setName(e.target.value)} maxLength={60} placeholder="给当前条件起个名字" /><button type="button" className="button small" disabled={busy || !name.trim()} onClick={async () => { if (await onSave(name.trim(), draft)) { setName(''); setMessage('常用条件已保存。') } }}>保存组合</button></div>{message && <p role="status" className="small-muted">{message}</p>}</details>
      <footer><button className="text-button" type="button" onClick={() => { setDraft({ q: filters.q || '', trash: filters.trash || '' }); setMessage('') }}>清空条件</button><button className="button primary" type="submit">应用筛选</button></footer>
    </form>
  </section>
}
