import ConfirmAction from './ConfirmAction'
import LoadingState from './LoadingState'
import { useCallback, useEffect, useState } from 'react'
import { api, post, put } from './api'
import { featureTemplates, isTemplateBound, promptBindingPayload, promptFeatureName, promptFeatures, promptTemplateKey, templateDraftPayload } from './prompt-templates'
import type { PromptCatalog, PromptDraft, PromptFeature, PromptTemplate } from './prompt-templates'

type Editor = { kind: 'new' | 'edit'; draft: PromptDraft; original?: PromptTemplate }
type Confirmation = { kind: 'bind'; template: PromptTemplate; enabled: boolean } | { kind: 'delete'; template: PromptTemplate }

export default function PromptTemplatesPage({ mode = 'coarse' }: { mode?: 'coarse' | 'reading' }) {
  const [catalog, setCatalog] = useState<PromptCatalog | null>(null)
  const [feature, setFeature] = useState<PromptFeature>(mode === 'reading' ? 'deep_read' : 'screen')
  const features = promptFeatures.filter(item => mode === 'reading' ? item.id === 'deep_read' : item.id !== 'deep_read')
  const [selectedKey, setSelectedKey] = useState('')
  const [editor, setEditor] = useState<Editor | null>(null)
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null)
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const load = useCallback(async () => { const value = await api<PromptCatalog>('/prompt-templates'); setCatalog(value); return value }, [])
  useEffect(() => { load().catch(e => setError(e.message)) }, [load])
  const options = catalog ? featureTemplates(catalog, feature) : []
  const binding = catalog?.bindings[feature]
  const selected = options.find(template => promptTemplateKey(template) === selectedKey)
    || options.find(template => template.id === binding?.template_id && String(template.version) === String(binding.version)) || options[0]
  const enabled = enabledDraft ?? Boolean(binding?.enabled)
  const sameBinding = Boolean(selected && binding?.template_id === selected.id && String(binding.version) === String(selected.version) && Boolean(binding.enabled) === enabled)
  const enabledCount = features.filter(item => catalog?.bindings[item.id]?.enabled).length
  const operation = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const chooseFeature = (value: PromptFeature) => { setFeature(value); setSelectedKey(''); setEnabledDraft(null); setConfirmation(null); setError(''); setNotice('') }
  const startNew = (copy?: PromptTemplate) => {
    setEditor({ kind: 'new', draft: { name: copy ? `${copy.name} 副本`.slice(0, 60) : '', body: copy?.body || '', description: copy?.description } })
    setConfirmation(null); setNotice(''); setError('')
  }
  const save = () => operation(async () => {
    if (!editor) return
    const payload = templateDraftPayload(editor.draft)
    const value = editor.kind === 'new'
      ? await post<PromptTemplate>('/prompt-templates', { ...payload, feature })
      : await put<PromptTemplate>(`/prompt-templates/${encodeURIComponent(editor.original!.id)}`, { ...payload, expected_version: editor.original!.version })
    await load(); setSelectedKey(promptTemplateKey(value)); setEditor(null); setNotice('草稿已保存，接入需另行确认。')
  })
  const confirm = () => operation(async () => {
    if (!confirmation) return
    if (confirmation.kind === 'delete') {
      await api(`/prompt-templates/${encodeURIComponent(confirmation.template.id)}`, { method: 'DELETE' })
      await load(); setSelectedKey(''); setConfirmation(null); setNotice('模板已删除。')
    } else {
      await put(`/prompt-templates/bindings/${feature}`, promptBindingPayload(feature, confirmation.template, confirmation.enabled))
      await load(); setSelectedKey(promptTemplateKey(confirmation.template)); setEnabledDraft(null); setConfirmation(null); setNotice('绑定已更新。')
    }
  })
  return <section className="prompt-templates-page">
    <section className="analysis-summary"><div><h2>{mode === 'reading' ? '你在论文库选择精读时，才使用这个提示词' : '每日粗读：把新找到的论文整理成摘要汇报'}</h2><p>{mode === 'reading' ? '分析论文正文中的方法、实验、局限和研究启发。每日汇报不会调用它。' : '依次筛选相关论文、整理论文分类、解释证据和撰写粗读摘要。不会自动读取全文或生成译文和演示稿。'}</p><p className="small-muted">解读 PDF、译文和演示稿的内容与排版，在“文档模板”修改。</p></div>{catalog && mode === 'coarse' && <div className="analysis-enable-all"><span>{enabledCount} / 4 步骤已启用</span><button className="button primary" disabled={busy || Boolean(editor) || enabledCount === 4} onClick={() => operation(async () => { await put('/prompt-templates/enable-all', { confirmed: true }); await load(); setEnabledDraft(null); setNotice('粗读步骤已启用。精读仍只在你主动选择论文后运行。') })}>{enabledCount === 4 ? '全部已启用' : '全部启用（推荐）'}</button></div>}</section>
    {error && <div className="banner error" role="alert">{error}<button onClick={() => { setError(''); load().catch(e => setError(e.message)) }}>重新读取</button></div>}
    {notice && <p className="prompt-notice" role="status">{notice}</p>}
    {!catalog ? !error && <LoadingState>正在读取模板…</LoadingState> : <div className="prompt-workspace">
      <div className="prompt-feature-list" role="tablist" aria-label="提示词功能">{features.map((item, index) => {
        const current = catalog.bindings[item.id]
        return <button key={item.id} role="tab" aria-selected={feature === item.id} disabled={Boolean(editor) || busy} onClick={() => chooseFeature(item.id)}><span className="prompt-feature-title">{index + 1}. {item.name}<span className={`prompt-feature-state ${current?.enabled ? 'enabled' : ''}`}>{current?.enabled ? '已启用' : '未启用'}</span></span><span className="prompt-feature-binding">{item.output}</span></button>
      })}</div>
      <section className="prompt-template-panel" aria-label="模板内容">
        <div className="prompt-panel-heading"><h2>{promptFeatureName(feature)}</h2><button className="text-button" disabled={busy || Boolean(editor)} onClick={() => operation(async () => { await load() })}>刷新</button></div>
        <dl className="analysis-step-context"><div><dt>什么时候用</dt><dd>{promptFeatures.find(item => item.id === feature)?.when}</dd></div><div><dt>在哪里看到结果</dt><dd>{promptFeatures.find(item => item.id === feature)?.output}</dd></div></dl><p className="small-muted">{promptFeatures.find(item => item.id === feature)?.description}</p>
        <p className="prompt-current-binding">当前绑定：{binding?.template_id ? `${binding.name || binding.template_id} · v${binding.version}` : '无'} · {binding?.enabled ? '已启用' : '未启用'}</p>
        {!editor && <><label className="field" htmlFor="prompt-template-select">模板<select id="prompt-template-select" value={selected ? promptTemplateKey(selected) : ''} disabled={busy} onChange={e => { setSelectedKey(e.target.value); setConfirmation(null); setNotice('') }}>{options.map(template => <option key={promptTemplateKey(template)} value={promptTemplateKey(template)}>{template.name} · v{template.version}{template.historical ? '（已绑定旧版）' : template.builtin ? '（内置）' : ''}</option>)}</select></label><div className="prompt-template-actions"><button className="button small" disabled={busy} onClick={() => startNew()}>自建模板</button>{selected && <button className="button small" disabled={busy} onClick={() => startNew(selected)}>复制模板</button>}{selected && !selected.builtin && !selected.historical && <><button className="button small" disabled={busy} onClick={() => { setEditor({ kind: 'edit', original: selected, draft: { name: selected.name, body: selected.body, description: selected.description } }); setConfirmation(null); setNotice('') }}>编辑草稿</button><button className="text-button danger-link" disabled={busy || isTemplateBound(catalog, selected.id)} title={isTemplateBound(catalog, selected.id) ? '已绑定模板不可删除' : ''} onClick={() => setConfirmation({ kind: 'delete', template: selected })}>删除模板</button></>}</div></>}
        <form className="prompt-editor" onSubmit={e => { e.preventDefault(); save() }}>
          {editor && <label className="field" htmlFor="prompt-template-name">模板名称<input id="prompt-template-name" maxLength={60} required value={editor.draft.name} disabled={busy} onChange={e => setEditor(current => current && ({ ...current, draft: { ...current.draft, name: e.target.value } }))} /></label>}
          <label className="field" htmlFor="prompt-template-body"><span className="prompt-body-label">模板内容<span>{editor ? `${editor.draft.body.length} / 12000` : selected?.historical ? '固定旧版 · 只读' : selected?.builtin ? '内置只读' : '只读预览'}</span></span><textarea id="prompt-template-body" className="prompt-body" rows={14} maxLength={12000} required={Boolean(editor)} readOnly={!editor} disabled={busy} value={editor ? editor.draft.body : selected?.body || ''} onChange={e => setEditor(current => current && ({ ...current, draft: { ...current.draft, body: e.target.value } }))} /></label>
          {editor && <div className="inline-actions"><button type="submit" className="button primary" disabled={busy}>保存草稿</button><button type="button" className="button" disabled={busy} onClick={() => setEditor(null)}>取消编辑</button></div>}
        </form>
        {!editor && selected && <div className="prompt-binding-actions"><label className="checkbox-line"><input id="prompt-feature-enabled" type="checkbox" checked={enabled} disabled={busy} onChange={e => { setEnabledDraft(e.target.checked); setConfirmation(null) }} />启用此功能</label><button className="button primary" disabled={busy || sameBinding} onClick={() => setConfirmation({ kind: 'bind', template: selected, enabled })}>{sameBinding ? '当前已绑定' : '确认接入'}</button></div>}
        {confirmation && <ConfirmAction title={confirmation.kind === 'delete' ? '确认删除此模板？' : '确认接入此版本？'} busy={busy} onCancel={() => setConfirmation(null)} onConfirm={confirm} tone={confirmation.kind === 'delete' ? 'danger' : 'primary'} confirmLabel={confirmation.kind === 'delete' ? '确认删除' : '确认接入并保存'}><p>{confirmation.template.name} · v{confirmation.template.version}{confirmation.kind === 'bind' && ` · ${promptFeatureName(feature)} · ${confirmation.enabled ? '启用' : '停用'}`}</p>{confirmation.kind === 'bind' && confirmation.enabled && <p className="small-muted">运行时占用任务模型预算。</p>}{error && <p className="error-text" role="alert">{error}</p>}</ConfirmAction>}
        <p className="page-footnote"><a href="#papers?tab=tasks">查看实际执行记录</a> · <a href="#help">使用手册</a></p>
      </section>
    </div>}
  </section>
}
