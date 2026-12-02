import type { Obj, Work } from './types'

export const stateNames: Record<string, string> = {
  queued: '等待处理', running: '运行中', completed: '已完成', partial: '部分完成', failed: '失败',
  cancelled: '已取消', cancel_requested: '正在取消', pending: '待处理', success: '检查成功',
  empty: '检查成功 · 无结果', blocked: '访问受阻', truncated: '结果截断 · 待续',
  unconfigured: '未配置', disabled: '未启用', available: '存在 · 未运行验证', unavailable: '不可用',
  unknown: '尚未核验', promised: '计划开放', metadata_only: '仅元信息', abstract_screened: '摘要速读',
  fulltext_partial: '部分正文', fulltext_read: '全文已读', code_checked: '已核查代码', reproduced: '已运行复现',
  unread: '未读', read: '已读', favorite: '收藏', irrelevant: '不相关', later: '稍后精读',
  preprint: '预印本', arxiv_preprint: 'arXiv 预印本', published: '正式发表', accepted: '官方确认录用',
  author_claimed: '作者自述录用', submitted: '投稿 / 在审', demonstrated: '有实验证据', claimed: '论文声称', absent: '证实不具备',
  new_paper: '新论文', new_version: '论文修订', new_code: '代码开放', new_weights: '权重开放',
  historical_discovery: '旧文新发现', background: '背景补读', venue_confirmed: '录用确认',
  old_discovered: '补录旧论文', unchanged: '本次检查未发现更新', merge_pending: '疑似重复，待核对',
  arxiv_received: 'arXiv 已接收', github_repositories: '已检查仓库', papers: '去重论文', candidates: '原始候选', relevant: '相关候选',
  new_papers: '新增论文', updates: '实质更新', deep_reads: '完成精读', deferred: '待处理', total: '去重资料',
  candidate: '候选判断', abstract_only: '仅摘要证据',
  incremental_new: '本次新增或变化',
}
export const label = (v: unknown): string => typeof v === 'string' ? stateNames[v] || v : v == null ? '—' : String(v)
export const textValue = (v: unknown): string => v == null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)
export const fmtDate = (v?: string | null, full = false): string => {
  if (!v) return '—'
  if (/^\d{4}$/.test(v)) return `${v} 年`
  if (/^\d{4}-\d{2}$/.test(v)) return `${v.slice(0, 4)} 年 ${Number(v.slice(5))} 月`
  const d = new Date(v.length === 10 ? `${v}T00:00:00+08:00` : v)
  if (Number.isNaN(d.getTime())) return v
  return d.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', ...(full ? { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false } : {}) })
}
export const elapsed = (start?: string, end?: string): string => {
  if (!start) return '等待开始'
  const sec = Math.max(0, Math.floor(((end ? new Date(end) : new Date()).getTime() - new Date(start).getTime()) / 1000))
  return sec < 60 ? `${sec} 秒` : `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`
}
export const isActive = (j?: Obj | null): boolean => Boolean(j && ['queued', 'running', 'cancel_requested'].includes(j.status))
export const array = <T = any>(v: unknown): T[] => Array.isArray(v) ? v : []
export const safeUrl = (v?: string): string | undefined => {
  if (!v) return undefined
  try { const u = new URL(v, window.location.origin); return ['http:', 'https:'].includes(u.protocol) ? u.href : undefined } catch { return undefined }
}
export const manualLinkHref = (href?: string): string | undefined => href?.startsWith('#') ? href : safeUrl(href)
export const parseRoute = () => {
  const hash = window.location.hash.slice(1), marker = hash.indexOf('?')
  const path = marker < 0 ? hash : hash.slice(0, marker), query = marker < 0 ? '' : hash.slice(marker + 1)
  const slash = path.indexOf('/')
  let page = (slash < 0 ? path : path.slice(0, slash)) || 'today'
  const id = slash < 0 ? '' : path.slice(slash + 1)
  const params = new URLSearchParams(query)
  if (page === 'papers' && params.get('tab') === 'tasks') { page = 'tasks'; params.delete('tab') }
  if (page === 'archive' && !params.get('date')) { page = 'tasks'; params.set('view', 'finished') }
  if (!['today', 'tasks', 'archive', 'history', 'documents', 'papers', 'paper', 'api', 'settings', 'help'].includes(page)) page = 'today'
  return { page, id, query: params.toString() }
}
export const routeId = (id: string): string => { try { return decodeURIComponent(id) } catch { return id } }

export function splitReportItems(items: Work[], featuredCount?: unknown) {
  const count = typeof featuredCount === 'number' && Number.isInteger(featuredCount)
    ? Math.max(0, Math.min(8, featuredCount)) : 8
  const groups = new Map<string | null, Work[]>()
  for (const paper of items.slice(count)) {
    const domainId = array<string>(paper.tags?.domain)[0] || null
    const papers = groups.get(domainId) || []
    papers.push(paper)
    groups.set(domainId, papers)
  }
  return { featured: items.slice(0, count), related: [...groups].map(([domainId, papers]) => ({ domainId, papers })) }
}
