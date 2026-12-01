import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, post } from './api'
import ConfirmAction from './ConfirmAction'

type Action = 'restart' | 'quit'
type Control = { available: boolean; token?: string; instance?: string }

export default function DesktopControls({ activeTask, onPending }: { activeTask: boolean; onPending: (action: Action) => void }) {
  const [control, setControl] = useState<Control | null>(null)
  const [action, setAction] = useState<Action | null>(null)
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<Action | null>(null)
  const [phase, setPhase] = useState<'waiting' | 'stopped' | 'timeout'>('waiting')
  const [error, setError] = useState('')
  useEffect(() => {
    if (pending) return
    let live = true
    const refresh = () => api<Control>('/desktop-control').then(value => { if (live) setControl(value) }).catch(() => {})
    refresh()
    const timer = setInterval(refresh, 5000)
    return () => { live = false; clearInterval(timer) }
  }, [pending])
  useEffect(() => {
    if (!pending || phase !== 'waiting') return
    const start = Date.now()
    let cancelled = false
    let misses = 0
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const instance = await api<{ instance: string }>('/desktop-instance', undefined, 2000)
        if (cancelled) return
        misses = 0
        if (pending === 'restart' && instance.instance !== control?.instance) { window.location.reload(); return }
      } catch {
        if (cancelled) return
        misses += 1
        if (pending === 'quit' && misses >= 2) { setPhase('stopped'); window.close(); return }
      }
      if (cancelled) return
      if (Date.now() - start > 60000) { setPhase('timeout'); return }
      timer = setTimeout(poll, 700)
    }
    timer = setTimeout(poll, 700)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [pending, phase, control?.instance])
  const submit = async () => {
    if (!action || busy) return
    setBusy(true); setError('')
    try {
      // Reconnecting to an externally restarted launcher must not reuse its old token.
      const current = await api<Control>('/desktop-control', undefined, 5000)
      if (!current.available) throw new Error('当前服务未由桌面程序启动，请双击 ResearchHub.exe 打开后再操作。')
      setControl(current)
      await post('/desktop-control', { action, token: current.token, confirmed: true })
      setPending(action); setPhase('waiting'); setAction(null); onPending(action)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  if (!control?.available) return null
  return <>
    <div className="desktop-controls" aria-label="程序控制">
      <button className="utility-icon" aria-label="重启程序" disabled={activeTask || busy || Boolean(pending)} title={activeTask ? '重启程序：请先完成或取消当前任务' : '重启程序'} onClick={() => { setError(''); setAction('restart') }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 7v5h-5M20 12a8 8 0 1 0-2 5" /></svg></button>
      <button className="utility-icon" aria-label="退出程序" disabled={activeTask || busy || Boolean(pending)} title={activeTask ? '退出程序：请先完成或取消当前任务' : '退出程序'} onClick={() => { setError(''); setAction('quit') }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v9M6.4 5.8a8 8 0 1 0 11.2 0" /></svg></button>
    </div>
    {action && <ConfirmAction title={action === 'restart' ? '重启程序？' : '退出程序？'} busy={busy} onCancel={() => setAction(null)} onConfirm={submit} confirmLabel={action === 'restart' ? '确认重启' : '确认退出'}>
      <p>{action === 'restart' ? '重启后此页面会自动重新连接，论文、设置和笔记保留。' : '退出会停止本地后台服务，论文、设置和笔记保留。下次双击 ResearchHub.exe 即可打开。'}</p>
      {error && <p role="alert" className="error-text">{error}</p>}
    </ConfirmAction>}
    {pending && createPortal(<div className="desktop-state" role="status"><section>
      <h1>{phase === 'stopped' ? '程序已退出' : phase === 'timeout' ? '暂时未能重新连接' : pending === 'restart' ? '正在重启程序…' : '正在退出程序…'}</h1>
      <p>{phase === 'stopped' ? '后台服务已停止。若浏览器阻止自动关页，请手动关闭此标签页。' : phase === 'timeout' ? '请双击当前文件夹中的 ResearchHub.exe，再重新连接。' : pending === 'restart' ? '此页面会自动恢复，无需再打开其他窗口。' : '正在停止后台服务。'}</p>
      <p className="small-muted">论文、设置和笔记保存在本机。</p>
      {phase === 'timeout' && <button className="button" onClick={() => { setPhase('waiting') }}>重新连接</button>}
    </section></div>, document.body)}
  </>
}
