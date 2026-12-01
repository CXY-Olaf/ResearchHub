import { useEffect, useState } from 'react'
import { api } from './api'
import type { Obj, Report } from './types'
import HelpHint from './HelpHint'
import { coarseReviewGroups } from './coarse-review'

export default function ReportSelection({ report }: { report: Report }) {
  const [details, setDetails] = useState<Obj | null>(report.selection || null)
  useEffect(() => {
    let live = true
    if (report.selection) { setDetails(report.selection); return }
    setDetails(null)
    api(`/reports/${report.report_date}/selection?revision=${encodeURIComponent(report.revision_id)}`).then(value => { if (live) setDetails(value) }).catch(() => {})
    return () => { live = false }
  }, [report.revision_id, report.selection, report.report_date])
  if (!details) return null
  if (report.report_kind === 'historical') return <div className="briefing-selection-note"><span>本次回查完成粗读 <strong>{report.reviewed_count ?? report.reviewed_items?.length ?? 0}</strong> 篇</span>{details.pending_review_count > 0 && <span>待完成 {details.pending_review_count} 篇</span>}{details.incomplete_queries > 0 && <span>部分来源尚未查完</span>}</div>
  const legacyViolation = !details.source_policy_applied && details.limited_source_percent > 50
  const reviewed = coarseReviewGroups(report)
  const incompleteAnalysis = (report.prompt_runs || []).filter((r: Obj) => ['screen', 'classify'].includes(r.feature) && !['completed','disabled'].includes(r.status))
  return <div className="briefing-selection-note">
    <span>完整粗读 <strong>{reviewed.total}</strong> 篇</span><span>优先推荐 <strong>{details.selected} / {details.target}</strong> 篇</span>
    {details.pending_review_count > 0 && <span className="muted">待粗读 {details.pending_review_count} 篇 · 未入库</span>}
    {!details.pending_review_count && !reviewed.total && incompleteAnalysis.length > 0 && <span className="selection-policy-warning">AI 粗读未完成</span>}
    {details.incomplete_queries > 0 && <span className="muted">部分来源待补检</span>}
    <HelpHint label="粗读范围与优先推荐"><span>日期和来源比例用于优先推荐。只有完成中文介绍与标签分类的论文才会自动入库；推荐为 0 不会隐藏已经完成的粗读。</span><br /><span>符合近期推荐条件 {details.eligible} 篇。</span>{(details.reasons || []).map((reason: string, i: number) => <span key={i}><br />{reason}</span>)}{incompleteAnalysis.length > 0 && <span><br />本次部分 AI 粗读未完成，相关候选未自动入库；可在任务记录查看原因。</span>}</HelpHint>
    <span className={legacyViolation ? 'selection-policy-warning' : 'selection-source-share'}>{legacyViolation ? `旧推荐未执行比例限制 · ${details.limited_source_percent}%` : `优先推荐中 arXiv 与 GitHub ${details.limited_source_selected} 篇 · ${details.limited_source_percent}%`}</span>
  </div>
}
