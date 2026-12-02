import { useState } from 'react'
import { post, jobKey } from './api'
import { fmtDate, label } from './utils'
import type { Obj } from './types'

const names: Record<string, string> = { explanation: '论文解读 PDF', translation: '论文译文 PDF', slides: '论文汇报演示稿' }
const download = (href: unknown) => typeof href === 'string' && /^\/api\/documents\/[A-Za-z0-9_-]+\/download\?/.test(href) ? href : undefined

export default function DocumentResults({ items, onChanged, compact = false }: { items: Obj[]; onChanged?: () => void; compact?: boolean }) {
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState('')
  const action = async (item: Obj, operation: 'folder' | 'retry' | 'cancel') => {
    setBusy(item.id); setError(''); setMessage('')
    try {
      if (operation === 'folder') { const result = await post(`/documents/${item.id}/open-folder`); setMessage(`文件夹：${result.path}`) }
      else if (operation === 'cancel') await post(`/document-queue/${item.queue_id}/cancel`)
      else await post(`/papers/${item.paper_id}/documents/queue`, { kind: item.kind, idempotency_key: jobKey() })
      onChanged?.()
    } catch (e) { setError((e as Error).message) } finally { setBusy('') }
  }
  return <div className="document-results">{error && <p className="error-text" role="alert">{error}</p>}{message && <p className="small-muted output-path" role="status">{message}</p>}{items.map(item => <article className="document-result" key={item.id}>
    <div className="section-title"><strong>{names[item.kind] || item.kind}</strong><span className={`badge badge-${item.job_status === 'running' ? 'running' : item.status}`}>{item.job_status === 'running' ? '生成中' : item.status === 'queued' ? '已排队' : label(item.status)}{item.partial ? ' · 部分内容' : ''}</span></div>
    {!compact && item.paper_title && <p><a href={`#paper/${encodeURIComponent(item.paper_id)}`}>{item.paper_title}</a></p>}
    <p className="small-muted">{fmtDate(item.created_at, true)}{item.coverage && ` · 已处理 ${item.coverage.completed_chunks ?? 0}/${item.coverage.total_chunks ?? '—'} 段`}</p>
    {item.status === 'queued' && <p className="small-muted">等待当前任务结束后依次生成，已有汇报会保留。</p>}
    {item.error && <p className="error-text">{item.error}</p>}
    <div className="inline-actions">
      {download(item.downloads?.pdf) && <a className="button primary small" href={download(item.downloads.pdf)} download>下载{item.kind === 'slides' ? '演示稿 PDF' : 'PDF'}</a>}
      {Object.keys(item.downloads || {}).length > 0 && <button className="button small" disabled={Boolean(busy)} onClick={() => action(item, 'folder')}>打开所在文件夹</button>}
      {item.paper_id && ['failed', 'cancelled', 'partial'].includes(item.job_status || item.status) && <button className="button small" disabled={Boolean(busy)} onClick={() => action(item, 'retry')}>重试生成</button>}
      {item.queue_id && ['queued', undefined, null].includes(item.job_status) && <button className="text-button" disabled={Boolean(busy)} onClick={() => action(item, 'cancel')}>停止</button>}
    </div>
    {(download(item.downloads?.tex) || download(item.downloads?.source) || (item.job_id && !item.job_purged)) && <details className="document-more"><summary>源码与记录</summary><div className="inline-actions">{download(item.downloads?.tex) && <a href={download(item.downloads.tex)} download>下载可编辑 .tex</a>}{download(item.downloads?.source) && <a href={download(item.downloads.source)} download>下载完整源码包</a>}{item.job_id && !item.job_purged && <a href={`#papers?tab=tasks&job=${encodeURIComponent(item.job_id)}`}>查看任务记录</a>}</div></details>}
    {!Object.keys(item.downloads || {}).length && !['queued', 'running'].includes(item.job_status || item.status) && <p className="small-muted">尚无可下载文件，请查看上方原因后重试。</p>}
  </article>)}</div>
}
