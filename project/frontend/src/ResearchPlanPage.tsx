import HelpHint from './HelpHint'
import LoadingState from './LoadingState'
import { useEffect, useRef, useState } from 'react'
import { api, post, put, jobKey } from './api'
import type { Obj } from './types'
import { array, label } from './utils'
import { mergePlanRows, splitKeywords } from './plan-editing'

type Section = 'topics' | 'sources' | 'assistant'
const sections = [
  { id: 'topics', name: '研究主题', hint: '我要关注什么' },
  { id: 'sources', name: '检索来源', hint: '去哪些平台找资料' },
  { id: 'assistant', name: 'AI 帮我设置', hint: '用一段话生成研究方案' },
] as const
function KeywordInput({ value, change, placeholder, label: accessibleLabel }: { value: string[]; change: (value: string[]) => void; placeholder?: string; label?: string }) {
  const canonical = value.join(', ')
  const [text, setText] = useState(canonical)
  const last = useRef(canonical)
  useEffect(() => { if (canonical !== last.current) setText(canonical); last.current = canonical }, [canonical])
  return <input aria-label={accessibleLabel} placeholder={placeholder} value={text} onChange={event => { setText(event.target.value); const parsed = splitKeywords(event.target.value); last.current = parsed.join(', '); change(parsed) }} />
}
const newId = (prefix: string) => `${prefix}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`
export default function ResearchPlanPage() {
  const [section, setSection] = useState<Section>('topics')
  const [plan, setPlan] = useState<Obj | null>(null)
  const [sources, setSources] = useState<Obj[]>([])
  const [topics, setTopics] = useState<Obj[]>([])
  const [topicId, setTopicId] = useState('')
  const [sourceId, setSourceId] = useState('')
  const [addSourceId, setAddSourceId] = useState('')
  const [text, setText] = useState('')
  const [job, setJob] = useState<Obj | null>(null)
  const [proposal, setProposal] = useState<Obj | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const load = async () => { const value = await api('/research-plan'); setPlan(value); setSources(value.sources || []); setTopics(value.topics || []); return value }
  useEffect(() => { load().catch(e => setError(e.message)) }, [])
  useEffect(() => {
    if (!job?.id || !['queued', 'running'].includes(job.status)) return
    const timer = setInterval(() => api(`/jobs/${job.id}`).then(value => {
      setJob(value)
      if (value.checkpoint?.planning_result) setProposal({ ...value.checkpoint.planning_result, base_revision: value.checkpoint.planning_base_revision })
      if (['failed', 'partial', 'cancelled'].includes(value.status) && !value.checkpoint?.planning_result) setError(value.checkpoint?.planning_error || value.error || '草稿没有生成，请检查 API 配置后重试。')
    }).catch(e => setError(e.message)), 1500)
    return () => clearInterval(timer)
  }, [job?.id, job?.status])
  const dirty = Boolean(plan && (JSON.stringify(sources) !== JSON.stringify(plan.sources || []) || JSON.stringify(topics) !== JSON.stringify(plan.topics || [])))
  const mutate = async (action: () => Promise<void>) => { if (busy) return; setBusy(true); setError(''); setNotice(''); try { await action() } catch (e) { setError((e as Error).message) } finally { setBusy(false) } }
  const save = () => mutate(async () => {
    const invalid = topics.find(row => !row.name?.trim() || (!array(row.keywords).length && !(row.arxiv_query?.trim() && row.github_query?.trim())))
    if (invalid) { setSection('topics'); setTopicId(invalid.id); throw new Error('请填写主题名称和至少一个关键词，再保存方案。') }
    const result = await put('/research-plan', { expected_revision: plan?.revision, sources, topics })
    setPlan(result); setSources(result.sources); setTopics(result.topics); setProposal(null); setNotice('方案已保存，后续检索生效。')
  })
  const suggest = () => mutate(async () => {
    const value = await post('/research-plan/suggest', { text: text.trim(), idempotency_key: jobKey() })
    const next = value.job || await api(`/jobs/${value.job_id}`)
    setJob(next); setProposal(next.checkpoint?.planning_result ? { ...next.checkpoint.planning_result, base_revision: next.checkpoint.planning_base_revision } : null)
  })
  const apply = (merge: boolean) => {
    if (!proposal) return
    if (String(proposal.base_revision) !== String(plan?.revision)) { setError('方案版本已变化，请重新生成草稿。'); return }
    setSources(merge ? mergePlanRows(sources, proposal.sources || []) : proposal.sources || [])
    setTopics(merge ? mergePlanRows(topics, proposal.topics || []) : proposal.topics || [])
    setNotice('草稿已放入方案，检查后点击“保存研究方案”生效。'); setProposal(null); setSection('topics')
  }
  const updateSource = (id: string, update: Obj) => { setNotice(''); setSources(rows => rows.map(row => row.id === id ? { ...row, ...update } : row)) }
  const updateTopic = (id: string, update: Obj) => { setNotice(''); setTopics(rows => rows.map(row => row.id === id ? { ...row, ...update } : row)) }
  const topic = topics.find(row => row.id === topicId) || topics[0]
  const source = sources.find(row => row.id === sourceId) || sources[0]
  const venues = array<Obj>(plan?.catalog?.venues)
  const remainingSources = [
    { provider: 'arxiv', name: 'arXiv', venue_id: undefined },
    { provider: 'github', name: 'GitHub', venue_id: undefined },
    ...venues.map(venue => ({ provider: 'conference', name: typeof venue === 'string' ? venue : venue.name || venue.id, venue_id: typeof venue === 'string' ? venue : venue.id })),
  ].filter(option => !sources.some(row => row.provider === option.provider && (row.provider !== 'conference' || row.venue_id === option.venue_id)))
  const optionId = (row: Obj) => `${row.provider}:${row.venue_id || ''}`
  const addSource = () => {
    const next = remainingSources.find(row => optionId(row) === addSourceId) || remainingSources[0]
    if (!next) return
    const row = { id: newId('source'), enabled: true, ...next }
    setSources(rows => [...rows, row]); setSourceId(row.id); setNotice('')
  }
  const addTopic = () => { const row = { id: newId('topic'), name: '', description: '', keywords: [] }; setTopics(rows => [...rows, row]); setTopicId(row.id); setNotice('') }
  return <section className="research-plan-page">
    {error && <p className="error-text" role="alert">{error}</p>}{notice && <p role="status" className="prompt-notice">{notice}</p>}
    {!plan ? !error && <LoadingState>正在读取研究方案…</LoadingState> : <>
      <div className="prompt-workspace plan-workspace">
        <div className="prompt-feature-list" role="tablist" aria-label="研究方案内容">{sections.map(item => <button key={item.id} role="tab" aria-selected={section === item.id} onClick={() => setSection(item.id)}><span className="prompt-feature-title">{item.name}</span><span className="prompt-feature-binding">{item.hint}{item.id === 'topics' && ` · ${topics.length} 个主题`}{item.id === 'sources' && ` · 已启用 ${sources.filter(row => row.enabled).length} 个`}{item.id === 'assistant' && proposal && ' · 草稿待确认'}</span></button>)}</div>
        <section className="prompt-template-panel plan-panel" role="tabpanel" aria-label={sections.find(item => item.id === section)?.name}>
          {section === 'topics' && <>
            <div className="prompt-panel-heading"><div className="section-heading"><h2>我要关注什么</h2><HelpHint label="研究主题">选择一个主题，只编辑它的内容。保存后，下次生成日报和补检过去论文都会按这些主题查找。</HelpHint></div><button className="button small" disabled={busy} onClick={addTopic}>添加主题</button></div>
            <div className="plan-item-buttons" aria-label="选择研究主题">{topics.map(row => <button key={row.id} type="button" aria-pressed={topic?.id === row.id} onClick={() => setTopicId(row.id)}>{row.name || '新主题'}</button>)}</div>
            {topic ? <div className="plan-topic" key={topic.id}>
              <label className="field">主题名称<input aria-label="主题名称" maxLength={100} value={topic.name} onChange={e => updateTopic(topic.id, { name: e.target.value })} placeholder="例如：视频长期记忆" /></label>
              <label className="field">我想重点了解什么<textarea rows={3} maxLength={2000} value={topic.description || ''} onChange={e => updateTopic(topic.id, { description: e.target.value })} placeholder="例如：模型如何记住过去的视频内容，并用于后续对话。" /></label>
              <label className="field">检索关键词<KeywordInput label="检索关键词" value={array<string>(topic.keywords)} placeholder="video memory，streaming dialogue，long-term memory" change={value => updateTopic(topic.id, { keywords: value, arxiv_query: null, github_query: null })} /><span className="field-hint">多个关键词用逗号分隔。修改关键词后，程序会自动重新生成搜索式。</span></label>
              <details className="plan-query-details"><summary>高级：自定义搜索式</summary><p className="small-muted">通常不用修改。填写后会优先使用这里的搜索式；留空则按上面的关键词检索。</p><label className="field">arXiv 搜索式<input aria-label="arXiv 搜索式" value={topic.arxiv_query || ''} onChange={e => updateTopic(topic.id, { arxiv_query: e.target.value })} /></label><label className="field">GitHub 搜索式<input aria-label="GitHub 搜索式" value={topic.github_query || ''} onChange={e => updateTopic(topic.id, { github_query: e.target.value })} /></label></details>
              <button className="text-button danger-link" onClick={() => { setTopics(rows => rows.filter(row => row.id !== topic.id)); setNotice('') }}>删除此主题</button>
            </div> : <div className="plan-empty"><p>还没有研究主题。</p><button className="button" onClick={addTopic}>添加第一个主题</button><button className="text-button" onClick={() => setSection('assistant')}>让 AI 帮我设置</button></div>}
          </>}
          {section === 'sources' && <>
            <div className="section-heading"><h2>去哪些平台找资料</h2><HelpHint label="检索来源">点击来源查看设置，勾选“参与检索”即可使用。停用会保留配置；删除后可重新添加。</HelpHint></div>
            <div className="plan-source-buttons" aria-label="选择检索来源">{sources.map(row => <button key={row.id} type="button" aria-pressed={source?.id === row.id} onClick={() => setSourceId(row.id)}><strong>{row.name}</strong><span className={row.enabled ? 'enabled' : ''}>{row.enabled ? '已启用' : '未启用'}</span></button>)}</div>
            {source && <div className="plan-source-editor plan-source-row" key={source.id}><div className="section-title"><h3>{source.name}</h3><label className="checkbox-line"><input type="checkbox" checked={Boolean(source.enabled)} onChange={e => updateSource(source.id, { enabled: e.target.checked })} />参与检索</label></div><p className="small-muted">{source.provider === 'arxiv' ? '检索相关主题的预印本论文。' : source.provider === 'github' ? '搜索相关研究仓库，也可关注指定仓库的更新。' : `检索 ${source.venue_id} 官方会议论文。`}</p><label className="field">显示名称<input aria-label="来源显示名称" maxLength={100} value={source.name} onChange={e => updateSource(source.id, { name: e.target.value })} /></label>{source.provider === 'github' && <label className="field">特别关注的仓库（可选）<KeywordInput label="特别关注的仓库" value={array<string>(source.watch)} placeholder="owner/repository，多个仓库用逗号分隔" change={value => updateSource(source.id, { watch: value })} /></label>}<button className="text-button danger-link" onClick={() => { setSources(rows => rows.filter(row => row.id !== source.id)); setNotice('') }}>删除此来源</button></div>}
            <div className="plan-add-source">{remainingSources.length > 0 && <select aria-label="待添加来源" value={remainingSources.some(row => optionId(row) === addSourceId) ? addSourceId : optionId(remainingSources[0])} onChange={e => setAddSourceId(e.target.value)}>{remainingSources.map(row => <option key={optionId(row)} value={optionId(row)}>{row.name}</option>)}</select>}<button className="button small" disabled={busy || !remainingSources.length} onClick={addSource}>添加来源</button>{!remainingSources.length && <span className="small-muted">所有支持的来源都已列出。</span>}</div>
          </>}
          {section === 'assistant' && <>
            <div className="section-heading"><h2>用一段话设置研究方案</h2><HelpHint label="AI 设置研究方案">说清楚想关注的方向和平台，AI 会整理成可编辑的主题与来源。生成草稿不会直接改变当前方案，检查后保存才生效。</HelpHint></div>
            <label className="field" htmlFor="plan-request">研究需求<textarea id="plan-request" rows={5} maxLength={4000} value={text} onChange={e => setText(e.target.value)} placeholder="例如：我关注实时音视频对话、长期记忆和主动提醒。保留 arXiv 和 CVPR，暂时关闭 GitHub，并补充中英文检索关键词。" /></label>
            {dirty && <p className="small-muted">当前有未保存修改。AI 参考的是上次保存的方案；如需保留这些修改，请先保存。</p>}
            <button className="button primary" disabled={busy || !text.trim() || ['queued', 'running'].includes(job?.status)} onClick={suggest}>{['queued', 'running'].includes(job?.status) ? 'AI 正在整理…' : 'AI 生成草稿'}</button>
            {job && <p className="small-muted">{label(job.status)} · {job.stage} · <a href="#papers?tab=tasks">查看任务</a></p>}
            {proposal && <section className="plan-proposal"><h3>待确认草稿</h3>{proposal.explanation && <p>{proposal.explanation}</p>}<h4>检索来源</h4><ul>{array<Obj>(proposal.sources).map(row => <li key={row.id}>{row.name} · {row.enabled ? '启用' : '停用'}</li>)}</ul><h4>研究主题</h4><ul>{array<Obj>(proposal.topics).map(row => <li key={row.id}><strong>{row.name}</strong> · {array<string>(row.keywords).join('、')}{row.description && <p>{row.description}</p>}</li>)}</ul><p>合并会保留原有项目；替换会按草稿重新安排。之后仍可编辑，点击“保存研究方案”才生效。</p>{String(proposal.base_revision) !== String(plan?.revision) ? <p className="error-text">方案已更新，请重新生成草稿。</p> : <div className="inline-actions"><button className="button" onClick={() => apply(true)}>合并到方案</button><button className="button" onClick={() => apply(false)}>用草稿替换方案</button></div>}</section>}
          </>}
        </section>
      </div>
      <div className="plan-save-bar"><div><strong>{dirty ? '有未保存修改' : '当前方案已保存'}</strong><span>{topics.length} 个主题 · {sources.filter(row => row.enabled).length} 个来源已启用</span></div><button className="button primary" disabled={busy || !dirty} onClick={save}>{busy ? '正在保存…' : '保存研究方案'}</button></div>
    </>}
  </section>
}
