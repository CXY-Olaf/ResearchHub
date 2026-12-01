import type { Obj, Report, Taxonomy, Work } from './types'
import { array, label, safeUrl } from './utils'
import CoarsePaperCard from './CoarsePaperCard'
import ReportSelection from './ReportSelection'
import EmptyState from './EmptyState'

export default function ReportView({ report, taxonomy }: { report: Report; taxonomy: Taxonomy }) {
  const papers = array<Work>(report.items)
  const introductions = new Map(array<Obj>(report.ai_summary?.items).map(item => [item.paper_id, item.text]))
  const coverage = array<Obj>(report.coverage)
  const topics = new Map(array<Obj>(report.research_plan?.topics).map(topic => [topic.id, topic.name]))
  const sourceMessage = (item: Obj) => ({ truncated: '已达到本次检索页数或数量上限，仍有资料待检索。', blocked: '来源访问受限，本次未能完整检索。', failed: '来源请求或解析失败，可稍后补检。', not_configured: '来源尚未配置。' } as Record<string, string>)[item.status] || (item.error ? '这项来源检查未完成，可在任务记录查看详情。' : '')
  const missing = coverage.filter(item => !['success', 'empty'].includes(item.status)).length
  return <section className="briefing-body" aria-label="粗读汇报正文">
    <ReportSelection report={report} />
    {papers.length ? <div className="briefing-papers"><h2 className="sr-only">推荐论文</h2>{papers.map((paper, index) => <section className="briefing-paper" key={paper.id}>
      <span className="briefing-paper-number">{String(index + 1).padStart(2, '0')}</span>
      <CoarsePaperCard paper={paper} taxonomy={taxonomy} introduction={introductions.get(paper.id)} briefing />
      <div className="briefing-paper-links"><a href={`#paper/${encodeURIComponent(paper.id)}`}>查看论文 <span aria-hidden="true">↗</span></a>{safeUrl(paper.url) && <a href={safeUrl(paper.url)} target="_blank" rel="noopener noreferrer">阅读原文</a>}</div>
    </section>)}</div> : <EmptyState title="本次没有符合推荐条件的论文" description="已收集的资料仍保存在论文库中。" action={<a className="button small" href="#papers">浏览论文库</a>} />}
    {coverage.length > 0 && <details className="briefing-sources"><summary>检索范围与来源{missing > 0 && <span>有 {missing} 项未检索完整</span>}</summary><p className="small-muted">以下是本次实际检索范围；未完成的来源可能影响收集结果的完整性。</p><ul>{coverage.map((item, i) => <li key={i}><strong>{item.source || '资料来源'}</strong><span>{topics.get(item.query) || (item.query === 'official_registry' ? '官方论文集' : item.query || '')}</span><span>{label(item.status)}{typeof item.count === 'number' ? ` · ${item.count} 条` : ''}</span>{sourceMessage(item) && <small>{sourceMessage(item)}</small>}</li>)}</ul></details>}
  </section>
}
