import type { Obj, Report, Taxonomy } from './types'
import { array, label, safeUrl } from './utils'
import CoarsePaperCard from './CoarsePaperCard'
import ReportSelection from './ReportSelection'
import EmptyState from './EmptyState'
import { coarseReviewGroups, coarseReviewLabel } from './coarse-review'

export default function ReportView({ report, taxonomy }: { report: Report; taxonomy: Taxonomy }) {
  const reviewed = coarseReviewGroups(report)
  const groups = report.report_kind === 'historical' ? [{ id: 'history', title: '本次回查粗读', papers: [...reviewed.recommended, ...reviewed.remaining], offset: 0 }].filter(group => group.papers.length) : [
    { id: 'recommended', title: '优先推荐', papers: reviewed.recommended, offset: 0 },
    { id: 'remaining', title: reviewed.recommended.length ? '本轮其他粗读' : '本轮粗读', papers: reviewed.remaining, offset: reviewed.recommended.length },
  ].filter(group => group.papers.length)
  const introductions = new Map(array<Obj>(report.ai_summary?.items).map(item => [item.paper_id, item.text]))
  const coverage = array<Obj>(report.coverage)
  const topics = new Map(array<Obj>(report.research_plan?.topics).map(topic => [topic.id, topic.name]))
  const sourceMessage = (item: Obj) => ({ truncated: '已达到本次检索页数或数量上限，仍有资料待检索。', blocked: '来源访问受限，本次未能完整检索。', failed: '来源请求或解析失败，可稍后补检。', not_configured: '来源尚未配置。' } as Record<string, string>)[item.status] || (item.error ? '这项来源检查未完成，可在任务记录查看详情。' : '')
  const missing = coverage.filter(item => !['success', 'empty'].includes(item.status)).length
  const failedReview = array<Obj>(report.prompt_runs).some(run => ['screen', 'classify'].includes(run.feature) && !['completed', 'disabled'].includes(run.status))
  return <section className="briefing-body" aria-label="粗读汇报正文">
    <ReportSelection report={report} />
    {reviewed.total ? <div className="briefing-papers">{groups.map(group => <section className="coarse-review-section" key={group.id} aria-label={group.title}><h2 className="coarse-review-heading">{group.title}<span>{group.papers.length} 篇</span></h2>{group.papers.map((paper, index) => <section className="briefing-paper" key={paper.id}>
      <span className="briefing-paper-number"><span>{String(group.offset + index + 1).padStart(2, '0')}</span><span className="coarse-review-label">{report.report_kind === 'historical' ? '回查粗读' : coarseReviewLabel(paper, group.id === 'recommended')}</span></span>
      <CoarsePaperCard paper={paper} taxonomy={taxonomy} introduction={introductions.get(paper.id)} briefing />
      <div className="briefing-paper-links"><a href={`#paper/${encodeURIComponent(paper.id)}`}>查看论文 <span aria-hidden="true">↗</span></a>{safeUrl(paper.url) && <a href={safeUrl(paper.url)} target="_blank" rel="noopener noreferrer">阅读原文</a>}</div>
    </section>)}</section>)}</div> : <EmptyState title="本次没有完成粗读的论文" description={report.selection?.pending_review_count ? `已检索到的 ${report.selection.pending_review_count} 篇候选尚未完成 AI 粗读，未放入论文库。请在任务记录查看失败或预算不足的原因，修复后检查今日新增可继续处理。` : failedReview ? '检索已结束，但 AI 粗读未成功。未分析的候选不会自动入库；请在任务记录查看原因，修复后检查今日新增可继续处理。' : '本次没有符合条件且完成粗读的论文。推荐不足的原因可在上方说明中查看。'} />}
    {coverage.length > 0 && <details className="briefing-sources"><summary>检索范围与来源{missing > 0 && <span>有 {missing} 项未检索完整</span>}</summary><p className="small-muted">以下是本次实际检索范围；未完成的来源可能影响收集结果的完整性。</p><ul>{coverage.map((item, i) => <li key={i}><strong>{item.source || '资料来源'}</strong><span>{topics.get(item.query) || (item.query === 'official_registry' ? '官方论文集' : item.query || '')}</span><span>{label(item.status)}{typeof item.count === 'number' ? ` · ${item.count} 条` : ''}</span>{sourceMessage(item) && <small>{sourceMessage(item)}</small>}</li>)}</ul></details>}
  </section>
}
