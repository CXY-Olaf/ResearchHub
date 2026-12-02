import type { Taxonomy, Work } from './types'
import { array, fmtDate, label, safeUrl } from './utils'
import HelpHint from './HelpHint'
import { coarseReportHref } from './coarse-review'

const axes = [['domain', '领域'], ['task', '任务'], ['method', '方法']] as const
const names: Record<string, string> = { uploaded: '我上传的', arxiv: 'arXiv', github: 'GitHub' }

export default function CoarsePaperCard({ paper, taxonomy, onTag, introduction = '', briefing = false }: { paper: Work; taxonomy: Taxonomy; onTag?: (axis: string, id: string) => void; introduction?: string; briefing?: boolean }) {
  const overview = introduction || (typeof paper.ai_suggestions?.screen?.overview === 'string' ? paper.ai_suggestions.screen.overview : '')
  const abstract = typeof paper.abstract === 'string' ? paper.abstract.replace(/\s+/g, ' ').trim() : ''
  const authors = array<any>(paper.authors).map(a => typeof a === 'string' ? a : a?.name).filter(Boolean)
  const tagged = axes.some(([axis]) => array(paper.tags?.[axis]).length)
  const aiTags = Boolean(paper.ai_suggestions?.classify)
  const deep = ['fulltext_read', 'fulltext_partial', 'code_checked', 'reproduced'].includes(paper.reading_level)
  const source = safeUrl(paper.url)
  const code = safeUrl(paper.code_url || paper.repositories?.[0]?.url)
  return <article className="paper-row coarse-card-content">
    <div className="paper-meta"><span>{names[paper.source] || paper.source || '来源待补充'}{paper.venue && paper.venue !== paper.source ? ` · ${paper.venue}` : ''}</span><span>{paper.published ? `发表于 ${fmtDate(paper.published)}` : '发表时间待补充'}</span>{!briefing && <span className={`coarse-stage ${deep ? 'has-reading' : ''}`}>{deep ? '已有正文精读' : overview ? '已有 AI 粗读' : '摘要资料'}</span>}</div>
    <h3><a href={`#paper/${encodeURIComponent(paper.id)}`}>{paper.title_zh || paper.title}</a></h3>
    {paper.title_zh && paper.title_zh !== paper.title && <p className="original-paper-title">{paper.title}</p>}
    <div className="coarse-basic-info"><span>{authors.length ? authors.slice(0, 3).join('、') + (authors.length > 3 ? ' 等' : '') : '作者待补充'}</span>{paper.version && <span>原文 v{String(paper.version).replace(/^v/, '')}</span>}{paper.venue_status && !['unknown', 'arxiv_preprint', 'preprint'].includes(paper.venue_status) && <span>{label(paper.venue_status)}</span>}</div>
    <div className="coarse-introduction"><span>{overview ? '论文介绍' : '原文摘要'}</span><p>{overview || (abstract ? briefing ? abstract : abstract.slice(0, 260) + (abstract.length > 260 ? '…' : '') : '暂未取得摘要，可进入详情查看原文与来源。')}</p></div>
    {tagged ? <div className="coarse-tag-groups" aria-label="粗读标签">{axes.map(([axis, title]) => {
      const tags = array<string>(paper.tags?.[axis]); if (!tags.length) return null
      return <div key={axis}><span>{title}</span><div>{tags.slice(0, 3).map(id => { const name = taxonomy[axis].find(tag => tag.id === id)?.name || id; return briefing ? <span className={`paper-label paper-label-${axis}`} key={id}>{name}</span> : <button className={`paper-label paper-label-${axis}`} title={`按${title}“${name}”筛选`} aria-label={`筛选${title}：${name}`} key={id} onClick={() => onTag?.(axis, id)}>{name}</button> })}{tags.length > 3 && <a href={`#paper/${encodeURIComponent(paper.id)}`} className="extra-labels">+{tags.length - 3}</a>}</div></div>
    })}{!briefing && <small>{aiTags ? 'AI 根据摘要给出的候选标签' : '根据标题与摘要匹配的候选标签'}，可在论文详情修正。</small>}</div> : !briefing && <p className="small-muted">分类待补充；粗读会整理领域、任务和方法标签。</p>}
    {!briefing && paper.relevance?.reason && <p className="coarse-relevance"><span>相关性</span>{String(paper.relevance.reason)}</p>}
    {!briefing && <div className="paper-source-links">{source && <a href={source} target="_blank" rel="noopener noreferrer">论文来源 ↗</a>}{code && <a href={code} target="_blank" rel="noopener noreferrer">代码仓库 ↗</a>}{paper.uploaded_pdf_sha256 && paper.metadata_lookup?.status !== 'matched' && <HelpHint label="来源补全">{paper.metadata_lookup?.errors?.length ? '部分来源访问失败，缺失的信息可通过更多操作中的“补全来源”重试。' : '尚未找到与这篇论文匹配的公开记录；未能确认的年份与会议保持待补全。'}</HelpHint>}</div>}
    {!briefing && paper.coarse_review?.report_date && <a className="small-muted" href={coarseReportHref(paper.coarse_review)}>来自 {paper.coarse_review.report_date} {paper.coarse_review.report_kind === 'import' ? '上传论文' : paper.coarse_review.report_kind === 'historical' ? '历史回查' : '每日'}粗读汇报 ↗</a>}
  </article>
}
