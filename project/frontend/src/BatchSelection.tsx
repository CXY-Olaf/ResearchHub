import type { ReactNode } from 'react'

export function BatchToggle({ active, disabled, onClick }: { active: boolean; disabled?: boolean; onClick: () => void }) {
  return <button className="button small" aria-pressed={active} disabled={disabled} onClick={onClick}>{active ? '完成选择' : '批量选择'}</button>
}

export function SelectAllButton({ disabled, onClick }: { disabled?: boolean; onClick: () => void }) {
  return <button className="button small" disabled={disabled} title="选中当前筛选结果的所有分页" onClick={onClick}>全选全部</button>
}

export default function BatchSelection({ ids, selected, onChange, onSelectAll, busy, children }: {
  ids: string[]; selected: string[]; onChange: (ids: string[]) => void; onSelectAll: () => void; busy?: boolean; children?: ReactNode;
}) {
  const all = ids.length > 0 && ids.every(id => selected.includes(id))
  return <div className="management-toolbar selection-toolbar batch-selection" aria-label="批量选择工具栏">
    <label className="checkbox-line"><input type="checkbox" aria-label="全选本页" checked={all} disabled={busy || !ids.length} ref={el => { if (el) el.indeterminate = !all && ids.some(id => selected.includes(id)) }} onChange={() => onChange(all ? selected.filter(id => !ids.includes(id)) : [...new Set([...selected, ...ids])])} />全选本页</label>
    <SelectAllButton disabled={busy} onClick={onSelectAll} />
    <span>已选 {selected.length} 项</span>
    {children}
    {selected.length > 0 && <button className="text-button" disabled={busy} onClick={() => onChange([])}>取消选择</button>}
  </div>
}
