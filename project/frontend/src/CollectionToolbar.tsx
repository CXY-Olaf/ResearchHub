import type { ReactNode } from 'react'

export default function CollectionToolbar({ label, value, onChange, onSearch, placeholder, children }: {
  label: string; value: string; onChange: (value: string) => void; onSearch?: () => void; placeholder?: string; children?: ReactNode;
}) {
  return <div className="collection-toolbar" role="search" aria-label={`${label}工具栏`}>
    <label className="collection-search"><span className="sr-only">{label}</span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><circle cx="10" cy="10" r="6" /><path d="m15 15 5 5" /></svg><input type="search" aria-label={label} placeholder={placeholder || label} value={value} onChange={event => onChange(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); onSearch?.() } }} /></label>
    <div className="collection-toolbar-actions">{children}</div>
  </div>
}
