import type { Obj } from './types'
import { fmtDate } from './utils.ts'

export function sourceCoverageText(source: Obj) {
  const official = source.query === 'official_registry' || source.range_kind === 'conference_editions'
  const years = Array.isArray(source.edition_years) ? source.edition_years : source.year ? [source.year] : []
  return {
    query: official ? '官方论文集' : source.query,
    range: official ? years.length ? `回查 ${years.join('、')} 届` : '往届论文集 · 不限近期发表日期' : source.window_start ? `${fmtDate(source.window_start)} 至 ${fmtDate(source.window_end)}` : '—',
    progress: official && typeof source.details_checked === 'number' ? `已读取 ${source.details_checked} 篇摘要${source.total_pages ? ` · 论文集 ${source.page_count} / ${source.total_pages}` : ''}` : '',
    message: official && source.status === 'blocked' ? '网站要求人机验证，本轮未能访问；不表示没有相关论文。' :
      official && source.status === 'truncated' ? (source.detail_errors?.length ? '部分论文集或详情未读取成功，已保存进度待重试。' : '本轮尚未读完，已保存进度，下次继续检索。') : source.error || '',
    continuation: source.next_cursor != null ? '下次从保存位置继续，无需手动填写进度。' : '',
  }
}
