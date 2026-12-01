import { useEffect, useState } from 'react'
import { api } from './api'
import type { Obj, Report } from './types'
import HelpHint from './HelpHint'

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
  const legacyViolation = !details.source_policy_applied && details.limited_source_percent > 50
  const incompleteAnalysis = (report.prompt_runs || []).filter((r: Obj) => ['screen', 'classify'].includes(r.feature) && !['completed','disabled'].includes(r.status))
  return <div className="briefing-selection-note">
    <span>本次推荐 <strong>{details.selected} / {details.target}</strong> 篇</span>
    {details.incomplete_queries > 0 && <span className="muted">部分来源待补检</span>}
    <HelpHint label="推荐数量与来源比例"><span>设定数量是最多展示篇数，不是必须凑满的数量。</span><br /><span>去重资料 {details.deduplicated} 篇，符合时间与相关性条件 {details.eligible} 篇。</span>{(details.reasons || []).map((reason: string, i: number) => <span key={i}><br />{reason}</span>)}{incompleteAnalysis.length > 0 && <span><br />本次部分 AI 摘要分析未完成，相关结果可能来自规则匹配；可在任务记录查看原因。</span>}</HelpHint>
    <span className={legacyViolation ? 'selection-policy-warning' : 'selection-source-share'}>{legacyViolation ? `旧归档未执行比例限制 · ${details.limited_source_percent}%` : `arXiv 与 GitHub ${details.limited_source_selected} 篇 · ${details.limited_source_percent}%`}</span>
  </div>
}
