import { useState } from 'react'
import type { Obj, Taxonomy } from './types'
import HelpHint from './HelpHint'

type CountItem = { value: string; count: number }
type LabeledItem = CountItem & { label: string }
type CategoryAxis = 'domain' | 'task' | 'method'
const axes: CategoryAxis[] = ['domain', 'task', 'method']
const titles: Record<CategoryAxis, string> = { domain: '研究领域', task: '研究任务', method: '研究方法' }

function countItems(value: unknown): CountItem[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is CountItem => Boolean(item) && typeof item.value === 'string' && typeof item.count === 'number' && item.count > 0)
}

function CategoryChip({ label, count, active, onClick }: { label: string; count: number; active: boolean; onClick: () => void }) {
  return <button type="button" className={`library-category-chip ${active ? 'active' : ''}`} aria-pressed={active} onClick={onClick}>
    <span>{label}</span><span className="library-category-count">{count}</span>
  </button>
}

export default function LibraryCategories({ taxonomy, facets, filters, total, onSelect, onClear, onUntagged }: {
  taxonomy: Taxonomy
  facets: Obj
  filters: Record<string, string>
  total: number
  onSelect: (axis: string, value: string) => void
  onClear: (axis: string) => void
  onUntagged: () => void
}) {
  const [axis, setAxis] = useState<CategoryAxis>(() => axes.find(key => filters[key]) || 'domain')
  const [expanded, setExpanded] = useState(false)
  const hasTags = axes.some(axis => countItems(facets.tags?.[axis]).length > 0)
  if (!hasTags && !facets.total) return null
  const active = (axis: string, value: string) => (filters[axis] || '').split(',').filter(Boolean).includes(value)
  const name = (axis: CategoryAxis, id: string) => taxonomy[axis]?.find(tag => tag.id === id)?.name || id
  const items: LabeledItem[] = countItems(facets.tags?.[axis]).map(item => ({ ...item, label: name(axis, item.value) }))
  // Keep selected tags visible even when they fall beyond the collapsed list.
  const visible = expanded ? items : items.filter((item, index) => index < 8 || active(axis, item.value))
  const hidden = items.length - visible.length
  const toggle = (id: string) => {
    const selected = (filters[axis] || '').split(',').filter(Boolean)
    const next = selected.includes(id) ? selected.filter(value => value !== id) : [...selected, id]
    if (next.length) onSelect(axis, next.join(',')); else onClear(axis)
  }
  const untagged = typeof facets.untagged === 'number' ? facets.untagged : 0
  return <section className="library-categories" aria-labelledby="library-categories-title">
    <header>
      <div className="library-category-heading"><h2 id="library-categories-title">粗读标签</h2><HelpHint label="粗读标签">这里使用论文粗读时保存的标签，人工修改优先。同类可多选，不同类可以组合筛选。数字为{filters.trash === 'true' ? '回收站' : '整个论文库'}中带有该标签的篇数，一篇论文可能有多个标签。来源和会议可在“筛选论文”中选择。</HelpHint></div>
      <button type="button" className={`text-button library-untagged ${filters.untagged === 'true' ? 'active' : ''}`} aria-pressed={filters.untagged === 'true'} onClick={onUntagged}>{filters.untagged === 'true' ? '返回全部标签' : `未标注 · ${untagged}`}</button>
    </header>
    <div className="library-category-axes" role="group" aria-label="标签类型">
      {axes.map(key => <button type="button" key={key} aria-pressed={axis === key} className={axis === key ? 'active' : ''} onClick={() => { setAxis(key); setExpanded(false) }}>{titles[key]}{filters[key] && <span className="library-axis-selected">{filters[key].split(',').filter(Boolean).length}</span>}</button>)}
    </div>
    <div className="library-category-chips" aria-label={titles[axis]}>
      {visible.map(item => <CategoryChip key={axis + ':' + item.value} label={item.label} count={item.count} active={active(axis, item.value)} onClick={() => toggle(item.value)} />)}
      {!items.length && <span className="small-muted">{total ? '尚无此类标签' : '论文库暂无标签'}</span>}
      {(hidden > 0 || expanded) && <button type="button" className="text-button library-category-more" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>{expanded ? '收起' : `展开其余 ${hidden} 个`}</button>}
    </div>
  </section>
}
