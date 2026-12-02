import type { Obj } from './types'

export function currentDocumentWork(reading: Obj, items: Obj[]) {
  const latest = new Map<string, Obj>()
  for (const item of items.filter(item => item.paper_id === reading.paper_id)) {
    const previous = latest.get(item.kind)
    if (!previous || (item.created_at || '') > (previous.created_at || '')) latest.set(item.kind, item)
  }
  const documents = [...latest.values()]
  const processing = ['queued', 'running'].includes(reading.status) || documents.some(item => ['queued', 'running'].includes(item.job_status || item.status))
  const failed = documents.find(item => ['failed', 'partial', 'cancelled'].includes(item.job_status || item.status) && !item.downloads?.pdf)
  const requested = reading.document_kinds || []
  const complete = reading.status === 'completed' && requested.length > 0 && requested.every((kind: string) => documents.some(item => item.kind === kind && item.downloads?.pdf && !item.partial))
  return { documents, processing, failed, complete }
}
