import LoadingState from './LoadingState'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { api, patch } from './api'
import type { Obj } from './types'
import type { SettingsProps } from './SettingsPage'
import { getThemePreference, setThemePreference, subscribeTheme } from './theme-preferences'
import type { ThemePreference } from './theme-preferences'
import HelpHint from './HelpHint'

const budgetNames: Record<string, string> = {
  report_limit: '每轮粗读篇数',
  overlap_days: '增量重叠窗口（天）', history_days: '历史检索窗口（天）',
  arxiv_page_size: 'arXiv 每页结果数', arxiv_max_pages: 'arXiv 每个查询最多页数',
  max_candidates: '候选论文总数上限', verify_limit: '来源核验篇数上限',
  max_model_calls: '最多调用 AI 几次', max_job_seconds: '任务最长运行时间（秒）',
  github_max_pages: 'GitHub 每个查询最多页数', github_page_size: 'GitHub 每页仓库数',
  conference_year_limit: '每个顶会回查届数', conference_scan_seconds: '每个顶会检索时长（秒）',
}
const hints: Record<string, string> = {
  report_limit: '每轮从候选中最多选择多少篇进行 AI 粗读，可输入 25、50、100 等正整数。完成粗读并保存汇报后才入库；已有粗读会继续保留，精读仍需手动选择。实际数量受相关性、可用资料和 AI 调用预算影响。',
  max_candidates: '一次任务最多收集多少篇候选论文。候选论文进入后续筛选，不等于最终推荐数量。',
  max_model_calls: '每个任务允许调用 AI 的总次数，不是论文篇数。一篇长论文可能需要多次调用，日报摘要会预留一次调用。增加推荐展示数量不会自动增加这项预算。',
  max_job_seconds: '每个任务允许的最长运行时间。用尽时间后保留已完成内容和进度，可稍后继续。',
  overlap_days: '检查新增时向前重查的天数，用于发现迟到收录和更新。已有资料会去重。',
  history_days: 'arXiv 与 GitHub 补检过去多少天的资料。顶会单独按会议届次回查，不受这个天数限制。完成粗读并归档后才入库。',
  conference_year_limit: '从官方目录回查最近几届已公开论文集，默认 3 届。双年会按实际届次计算，允许查到几年前的论文，不套用 arXiv 日期窗口。',
  conference_scan_seconds: '每个会议用于读取官方目录和论文摘要的时长。默认不限制为 3 篇；在此时长内连续检索，未读完的下次接着查。不调用 AI，也不会直接入库。',
  arxiv_page_size: '每次向 arXiv 请求一页时取多少条结果。',
  arxiv_max_pages: '每个主题最多向 arXiv 翻查多少页，尚未完成的来源会保留进度。',
  github_page_size: '每次向 GitHub 请求一页时取多少个研究仓库。',
  github_max_pages: '每个查询最多向 GitHub 翻查多少页。',
  verify_limit: '一次任务最多为多少篇论文进一步检查来源和资源，不是精读数量。',
}

function BudgetInput({ name, range, value, change }: { name: string; range: [number, number | null]; value: number; change: (value: number) => void }) {
  return <label className="field general-setting-row"><span className="general-setting-label"><span>{budgetNames[name]}</span><HelpHint label={budgetNames[name]}>{hints[name]}</HelpHint></span><input aria-label={budgetNames[name]} type="number" required min={range[0]} max={range[1] ?? undefined} step={1} value={value} onChange={e => change(Number(e.target.value))} /></label>
}

export default function GeneralSettings({ version, run, busy, createJob }: SettingsProps) {
  const theme = useSyncExternalStore(subscribeTheme, getThemePreference, () => 'light')
  const [settings, setSettings] = useState<Obj | null>(null)
  const [preferences, setPreferences] = useState<Obj>({ report_limit: 23 })
  const [error, setError] = useState('')
  useEffect(() => { let live = true; api('/settings').then(value => { if (live) { setSettings(value); setPreferences({ report_limit: 23, ...value.preferences }); setError('') } }).catch(e => { if (live) setError(e.message) }); return () => { live = false } }, [version])
  const ranges = settings?.ranges || {}
  const change = (key: string, value: number) => setPreferences(current => ({ ...current, [key]: value }))
  const input = (key: string) => ranges[key] && <BudgetInput key={key} name={key} range={ranges[key]} value={preferences[key] ?? ranges[key][0]} change={value => change(key, value)} />
  const backfill = async () => { const value = await run(() => patch('/settings', { preferences: { history_days: preferences.history_days || 90 } })); if (value) createJob('historical') }
  return <div className="quiet-settings general-settings">
    <section className="general-settings-card"><h2>界面外观</h2><label className="general-setting-row" htmlFor="theme-preference"><span className="general-setting-label"><span>页面主题</span><HelpHint label="页面主题">选择后立即生效，无需点击保存。跟随系统会随电脑的浅色、深色设置切换。</HelpHint></span><select aria-label="页面主题" id="theme-preference" value={theme} onChange={e => setThemePreference(e.target.value as ThemePreference)}><option value="light">浅色</option><option value="dark">深色</option><option value="system">跟随系统</option></select></label></section>
    {error && <p role="alert" className="error-text">{error}</p>}
    {settings ? <><form onSubmit={e => { e.preventDefault(); run(() => patch('/settings', { preferences: Object.fromEntries(Object.entries(preferences).filter(([key]) => (ranges[key] && budgetNames[key]) || key === 'auto_document_outputs')) }), '常规设置已保存，下次生成日报使用。') }}>
      <section className="general-settings-card"><h2>每日汇报<HelpHint label="每日汇报">今日汇报和历史归档整理摘要、简介与标签。收集到的论文保存在论文库，由你按需选择正文精读。</HelpHint></h2>{input('report_limit')}<div className="general-setting-row"><span className="general-setting-label"><span>arXiv 与 GitHub 合计占比</span><HelpHint label="来源比例">最多占最终推荐论文的 50%。已在官方论文集核验的同一篇论文只计一次，不会因附带 arXiv 或 GitHub 链接而重复计算；仅填写会议名称不能视为已核验。其他来源不足时保留缺额，并在汇报中说明。</HelpHint></span><span>≤ 50%</span></div></section>
      <section className="general-settings-card"><h2>精读后的文档<HelpHint label="精读后的文档">只影响你主动选择精读时的默认勾选。提交前仍可调整或全部取消；精读成功后才生成所选文件，每日汇报不会自动精读。</HelpHint></h2><label className="general-document-choice"><input type="checkbox" checked={preferences.auto_document_outputs ?? true} onChange={e => setPreferences(current => ({ ...current, auto_document_outputs: e.target.checked }))} /><span>默认勾选解读 PDF、译文 PDF 和汇报演示稿</span></label></section>
      <details className="general-settings-card general-settings-advanced"><summary>运行预算</summary>{input('max_model_calls')}{input('max_job_seconds')}</details>
      <section className="general-settings-card"><h2>顶会论文<HelpHint label="顶会论文">按官方会议届次回查往届资料，与近期预印本检索分别设置。仅完成粗读并保存汇报的论文进入论文库。</HelpHint></h2>{input('conference_year_limit')}{input('conference_scan_seconds')}</section>
      <details className="general-settings-card general-settings-advanced"><summary>arXiv、GitHub 与其他检索预算</summary>{Object.keys(preferences).filter(key => ranges[key] && budgetNames[key] && !['deep_read_limit', 'report_limit', 'max_model_calls', 'max_job_seconds', 'history_days', 'conference_year_limit', 'conference_scan_seconds'].includes(key)).map(input)}</details>
      <div className="general-save-row"><button className="button primary" disabled={busy} type="submit">保存常规设置</button></div>
    </form><details className="general-settings-card general-history"><summary>补检过去论文</summary>{input('history_days')}<button className="button" disabled={busy} onClick={backfill}>补检过去 {preferences.history_days || 90} 天论文</button></details></> : !error && <LoadingState>正在读取设置…</LoadingState>}
  </div>
}
