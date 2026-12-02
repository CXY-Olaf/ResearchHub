import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'

export default function HelpHint({ label, children }: { label: string; children: ReactNode }) {
  const id = useId()
  const button = useRef<HTMLButtonElement>(null)
  const tooltip = useRef<HTMLSpanElement>(null)
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState({ left: 16, top: 0 })
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const show = () => { if (closeTimer.current) clearTimeout(closeTimer.current); setOpen(true) }
  const leave = () => { if (document.activeElement === button.current) return; closeTimer.current = setTimeout(() => setOpen(false), 120) }
  useEffect(() => () => { if (closeTimer.current) clearTimeout(closeTimer.current) }, [])
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => { const target = e.target as Node; if (!button.current?.contains(target) && !tooltip.current?.contains(target)) setOpen(false) }
    const dismiss = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', outside, true); document.addEventListener('keydown', dismiss)
    return () => { document.removeEventListener('pointerdown', outside, true); document.removeEventListener('keydown', dismiss) }
  }, [open])
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      if (!button.current || !tooltip.current) return
      const anchor = button.current.getBoundingClientRect()
      const box = tooltip.current.getBoundingClientRect()
      const left = Math.max(16, Math.min(anchor.left - 12, window.innerWidth - box.width - 16))
      const top = anchor.bottom + box.height + 16 <= window.innerHeight ? anchor.bottom + 8 : Math.max(12, anchor.top - box.height - 8)
      setPosition({ left, top })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [open])
  return <span className="setting-help" onMouseEnter={show} onMouseLeave={leave}>
    <button ref={button} type="button" className="setting-help-button" aria-label={`${label}说明`} aria-describedby={open ? id : undefined} aria-expanded={open} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={e => { e.preventDefault(); setOpen(true) }} onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); setOpen(false) } }}><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6"><circle cx="12" cy="12" r="9" /><path d="M12 6.5v7M12 16v1" /></svg></button>
    {open && createPortal(<span ref={tooltip} id={id} className="setting-help-tooltip" role="tooltip" style={position} onMouseEnter={show} onMouseLeave={leave}>{children}</span>, button.current?.closest('dialog') || document.body)}
  </span>
}
