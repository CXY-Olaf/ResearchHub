import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'

export default function ConfirmAction({ title, children, busy, onCancel, onConfirm, confirmLabel = '确认删除', tone = 'danger' }: { title: string; children: React.ReactNode; busy: boolean; onCancel: () => void; onConfirm: () => void; confirmLabel?: string; tone?: 'danger' | 'primary' }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    dialog.current?.showModal()
    return () => { previous?.focus() }
  }, [])
  return createPortal(<dialog ref={dialog} className="confirm-dialog" aria-labelledby="confirm-action-title" aria-describedby="confirm-action-description" aria-busy={busy} onCancel={event => { event.preventDefault(); if (!busy) onCancel() }}>
    <h2 id="confirm-action-title">{title}</h2><div id="confirm-action-description" className="confirm-description">{children}</div>
    <div className="inline-actions"><button autoFocus className="button" disabled={busy} onClick={onCancel}>取消</button><button className={`button ${tone}`} disabled={busy} onClick={onConfirm}>{busy ? '处理中…' : confirmLabel}</button></div>
  </dialog>, document.body)
}
