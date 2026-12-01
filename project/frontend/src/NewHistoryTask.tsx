import { useRef, useState } from 'react'
import HelpHint from './HelpHint'

export default function NewHistoryTask({ start, disabled }: { start: (days: number) => void; disabled?: boolean }) {
  const [days, setDays] = useState(90)
  const popover = useRef<HTMLDetailsElement>(null)
  return <details className="new-history-task" ref={popover}><summary className="button" aria-label="新建回查">新建回查</summary><form onSubmit={event => { event.preventDefault(); if (disabled) return; popover.current?.removeAttribute('open'); start(days) }}><label className="field">回查天数<span className="history-days-input"><input aria-label="本次回查天数" type="number" min={7} max={365} required value={days} onChange={event => setDays(Number(event.target.value))} /><HelpHint label="历史回查">回查是独立任务，同一天可多次发起。每次分别保存结果，不改变当天日报；顶会按设置中的会议届次检索。</HelpHint></span></label><button className="button primary" disabled={disabled} type="submit">开始回查</button></form></details>
}
