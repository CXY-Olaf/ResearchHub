import { useEffect, useState } from 'react'
import { api, post } from './api'
import type { Obj } from './types'
import HelpHint from './HelpHint'
import ReadingSelection from './ReadingSelection'

export default function ReadingWork({ query, onCount, onUpdated }: { query: string; onCount: (count: number) => void; onUpdated: () => void }) {
  const [data, setData] = useState<Obj>({ readings: [], items: [] })
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [selection, setSelection] = useState<string | null>(null)
  useEffect(() => {
    let live = true, pending = false
    const load = async () => {
      if (pending) return
      pending = true
      try { const value = await api('/documents'); if (live) { setData(value); setError('') } }
      catch (e) { if (live) setError((e as Error).message) }
      finally { pending = false }
    }
    load(); const timer = setInterval(load, 4000)
    return () => { live = false; clearInterval(timer) }
  }, [revision])
  const rows = (data.readings || []).filter((reading: Obj) => {
    if (query && !reading.paper_title.toLowerCase().includes(query.toLowerCase())) return false
    if (reading.status !== 'completed') return true
    const kinds = reading.document_kinds || []
    if (kinds.length && kinds.every((kind: string) => (reading.generated_kinds || []).includes(kind))) return false
    return !kinds.length || !kinds.every((kind: string) => (data.items || []).some((item: Obj) => item.paper_id === reading.paper_id && item.kind === kind && item.downloads?.pdf))
  })
  useEffect(() => onCount(rows.length), [rows.length, onCount])
  const retry = async (reading: Obj, document?: Obj) => {
    setBusy(reading.paper_id); setError('')
    try {
      if (document?.job_id) await post(`/jobs/${document.job_id}/retry`)
      else await post('/reading-queue', { paper_ids: [reading.paper_id], document_kinds: reading.document_kinds || ['explanation', 'translation', 'slides'], retry: true })
      setRevision(value => value + 1); onUpdated()
    } catch (e) { setError((e as Error).message) } finally { setBusy('') }
  }
  if (!rows.length && !error) return null
  return <section className="reading-work" aria-label="精读与文档进度">
    {error && <p className="error-text" role="alert">{error}</p>}
    <div className="today-task-list">{rows.map((reading: Obj) => {
      const documents = (data.items || []).filter((item: Obj) => item.paper_id === reading.paper_id)
      const failedDoc = documents.find((item: Obj) => ['failed', 'partial', 'cancelled'].includes(item.job_status || item.status) && !item.downloads?.pdf)
      const failedRead = ['failed', 'partial', 'cancelled', 'pending'].includes(reading.status)
      const processing = ['queued', 'running'].includes(reading.status) || documents.some((item: Obj) => ['queued', 'running'].includes(item.job_status || item.status))
      const text = failedRead ? '精读未完成' : failedDoc ? '文档生成失败' : reading.status === 'queued' ? '等待精读' : reading.status === 'running' ? '正在精读' : processing ? '正在生成文档' : '精读完成 · 尚无文件'
      const message = reading.error || failedDoc?.error || (!(reading.document_kinds || []).length ? '本次未选择文档输出，可点击“生成文档”补充选择。' : '')
      const job = failedDoc?.job_id || reading.job_id
      return <article className="today-task-row" key={reading.paper_id} data-reading-paper={reading.paper_id}>
        <div className="today-task-name"><strong><a href={`#paper/${reading.paper_id}`}>{reading.paper_title}</a></strong><div className="task-row-meta"><span>{text}</span>{message && <HelpHint label={failedRead || failedDoc ? '未完成原因' : '文档说明'}>{message}</HelpHint>}</div></div>
        <div className="task-record-actions">{failedRead ? <button className="button primary small" disabled={Boolean(busy)} onClick={() => retry(reading)}>{busy === reading.paper_id ? '提交中…' : '重试精读'}</button> : failedDoc ? <button className="button primary small" disabled={Boolean(busy)} onClick={() => retry(reading, failedDoc)}>重试生成</button> : !processing && <button className="button primary small" onClick={() => setSelection(reading.paper_id)}>生成文档</button>}{job && <a className="button small" href={`#tasks?job=${encodeURIComponent(job)}`}>查看进度</a>}</div>
      </article>
    })}</div>
    {selection && <ReadingSelection ids={[selection]} onClose={() => setSelection(null)} onSaved={() => { setSelection(null); setRevision(value => value + 1); onUpdated() }} />}
  </section>
}
