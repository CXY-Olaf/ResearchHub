import type { ReactNode } from 'react'
import HelpHint from './HelpHint'

export default function EmptyState({ title, description, action, help, helpLabel, className = '' }: { title: string; description?: ReactNode; action?: ReactNode; help?: ReactNode; helpLabel?: string; className?: string }) {
  return <div className={`empty empty-state ${className}`}><div className="empty-state-heading"><h2>{title}</h2>{help && <HelpHint label={helpLabel || title}>{help}</HelpHint>}</div>{description && <p>{description}</p>}{action && <div className="empty-state-actions">{action}</div>}</div>
}
