import type { Report, Work } from './types'

export function coarseReportHref(proof: Record<string, any>) {
  return ['historical', 'import'].includes(proof.report_kind) ? `#history/${encodeURIComponent(proof.job_id)}` : `#archive?date=${proof.report_date}&revision=${encodeURIComponent('rev_' + String(proof.job_id).replace(/^job_/, ''))}`
}

export function coarseReviewGroups(report: Report) {
  const saved = Array.isArray(report.reviewed_items) ? report.reviewed_items : Array.isArray(report.items) ? report.items : []
  const byId = new Map<string, Work>(saved.map((paper: Work) => [paper.id, paper]))
  const recommended: Work[] = []
  const recommendedIds = new Set<string>()
  for (const item of report.items || []) {
    if (byId.has(item.id) && !recommendedIds.has(item.id)) {
      recommended.push(byId.get(item.id)!)
      recommendedIds.add(item.id)
    }
  }
  const remaining = [...byId.values()].filter(paper => !recommendedIds.has(paper.id))
  return { recommended, remaining, total: recommended.length + remaining.length }
}

export function coarseReviewLabel(paper: Work, recommended: boolean) {
  if (paper.event_type === 'old_discovered') return '补录旧文'
  if (paper.event_type === 'unchanged') return '已收录复查'
  return recommended ? '优先推荐' : '本轮其他粗读'
}
