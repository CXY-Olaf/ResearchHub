import ConfirmAction from './ConfirmAction'
import LoadingState from './LoadingState'
import HelpHint from './HelpHint'
import { useEffect, useState } from 'react'
import { api, jobKey, post, put } from './api'
import type { Obj } from './types'
import { array, fmtDate, label } from './utils'
import DocumentResults from './DocumentResults'

export const documentKinds = [ { id: 'explanation', name: '论文解读PDF' }, { id: 'translation', name: '论文译文PDF' }, { id: 'slides', name: '论文汇报演示PDF' } ]
const documentGuides: Record<string, { purpose: string; edit: string; example: string }> = {
  explanation: { purpose: '阅读方法、实验和局限的中文解读文档。', edit: '编辑解读章节、分析深度、重点问题与研究启发。', example: '例如：按问题、方法数据流、关键公式、实验对比、局限、可复现实验建议组织；着重解释长期记忆机制。' },
  translation: { purpose: '按正文顺序逐段翻译的中文译文，可开启中英对照。', edit: '编辑翻译风格、术语约定、数字与符号保留要求。', example: '例如：采用学术中文；streaming 统一译为“流式”；专有模型名称保留英文，完整保留限定条件。' },
  slides: { purpose: '适合组会讲解的论文汇报幻灯片，可下载为演示 PDF。', edit: '编辑讲述顺序、每页信息密度、方法重点与讲者备注。', example: '例如：面向组会讲解，按研究问题、机制、实验、局限组织；每页少量要点，补充讲解写入讲者备注。' },
}
const kindName = (id: string) => documentKinds.find(kind => kind.id === id)?.name || id
const key = (template: Obj) => `${template.id || template.template_id}@${template.version}`

export function DocumentTemplatesPage() {
  const [catalog, setCatalog] = useState<Obj | null>(null)
  const [kind, setKind] = useState('explanation')
  const [selectedKey, setSelectedKey] = useState('')
  const [editor, setEditor] = useState<Obj | null>(null)
  const [confirm, setConfirm] = useState<'bind' | 'delete' | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const load = async () => { const value = await api('/document-templates'); setCatalog(value); return value }
  useEffect(() => { load().catch(e => setError(e.message)) }, [])
  const binding = catalog?.bindings?.[kind]
  const options = array<Obj>(catalog?.templates).filter(template => template.kind === kind)
  if (binding && !options.some(template => key(template) === key(binding))) options.push({ ...binding, id: binding.id || binding.template_id, historical: true })
  const selected = options.find(template => key(template) === selectedKey) || options.find(template => key(template) === key(binding || {})) || options[0]
  const bound = (id: string) => Object.values(catalog?.bindings || {}).some((value: any) => (value.id || value.template_id) === id)
  const mutate = async (operation: () => Promise<void>) => { if (busy) return; setBusy(true); setError(''); setNotice(''); try { await operation() } catch (e) { setError((e as Error).message) } finally { setBusy(false) } }
  const start = (copy?: Obj, use = false) => { setEditor({ use, name: copy ? `${copy.name} 副本`.slice(0, 60) : '', prompt: copy?.prompt || '', layout: { font_size: 11, accent: 'blue', aspect_ratio: '169', show_outline: true, ...copy?.layout } }); setConfirm(null) }
  const save = () => mutate(async () => {
    if (!editor) return
    const payload = { name: editor.name.trim(), prompt: editor.prompt, layout: editor.layout }
    const result = editor.original ? await put(`/document-templates/${encodeURIComponent(editor.original.id)}`, { ...payload, expected_version: editor.original.version }) : await post('/document-templates', { ...payload, kind })
    setSelectedKey(key(result)); setEditor(null)
    if (editor.use) {
      try { await put(`/document-templates/bindings/${kind}`, { template_id: result.id, version: result.version, confirmed: true }) }
      catch (e) { await load(); throw new Error(`模板草稿已保存，但未能用于后续文档：${(e as Error).message}`) }
    }
    await load(); setNotice(editor.use ? '模板已保存，后续文档使用此版本。' : '模板已保存，确认接入后使用。')
  })
  const apply = () => mutate(async () => {
    if (!selected) return
    if (confirm === 'delete') { await api(`/document-templates/${encodeURIComponent(selected.id)}`, { method: 'DELETE' }); setSelectedKey('') }
    else { await put(`/document-templates/bindings/${kind}`, { template_id: selected.id, version: selected.version, confirmed: true }) }
    await load(); setConfirm(null); setNotice('已保存。')
  })
  const layout = editor?.layout || selected?.layout || {}
  const setLayout = (update: Obj) => setEditor((current: Obj | null) => current && ({ ...current, layout: { ...current.layout, ...update } }))
  return <section className="document-templates-page">{error && <p className="error-text" role="alert">{error}</p>}{notice && <p role="status" className="prompt-notice">{notice}</p>}{!catalog ? !error && <LoadingState>正在读取模板…</LoadingState> : <div className="prompt-workspace"><div className="prompt-feature-list" role="tablist" aria-label="文档用途">{documentKinds.map(item => <button role="tab" aria-selected={kind === item.id} key={item.id} disabled={Boolean(editor) || busy} onClick={() => { setKind(item.id); setSelectedKey(''); setConfirm(null); setNotice('') }}><span className="prompt-feature-title">{item.name}</span><span className="prompt-feature-binding">{catalog.bindings?.[item.id]?.name || '未绑定'}</span></button>)}</div><section className="prompt-template-panel">
    <div className="prompt-panel-heading"><div className="section-heading"><h2>{kindName(kind)}</h2><HelpHint label={kindName(kind)}><strong>用途：</strong>{documentGuides[kind].purpose}<br /><strong>可以修改：</strong>{documentGuides[kind].edit}<br />{documentGuides[kind].example}<br />使用位置：在论文库选择精读时勾选文档，也可在文档页补充生成。保存并应用后，后续文件使用新样式。</HelpHint></div></div>{catalog.engine_status && <details className="document-engine-check"><summary>文件生成检查</summary><p className="small-muted">{catalog.engine_status.message}</p><p className="small-muted">PDF 使用 XeLaTeX 排版，演示稿使用 Beamer。首次使用需要本机生成环境可用。</p></details>}
    {!editor && <><label className="field">当前查看模板<select aria-label="文档模板" value={selected ? key(selected) : ''} onChange={e => { setSelectedKey(e.target.value); setConfirm(null) }}>{options.map(template => <option key={key(template)} value={key(template)}>{template.name} · v{template.version}{template.builtin ? '（内置）' : ''}{template.historical ? '（固定旧版）' : ''}</option>)}</select></label><div className="prompt-template-actions">{selected && <button className="button primary" disabled={busy} onClick={() => selected.builtin || selected.historical ? start(selected, true) : setEditor({ ...selected, layout: { ...selected.layout }, original: selected, use: true })}>编辑当前模板</button>}<button className="button small" onClick={() => start()}>自建模板</button><button className="button small" disabled={!selected} onClick={() => start(selected)}>复制模板</button>{selected && !selected.builtin && !selected.historical && <><button className="button small" onClick={() => setEditor({ ...selected, layout: { ...selected.layout }, original: selected })}>编辑模板</button><button className="text-button danger-link" disabled={bound(selected.id)} onClick={() => setConfirm('delete')}>删除模板</button></>}</div></>}
    <form onSubmit={e => { e.preventDefault(); save() }}>{editor && <label className="field">模板名称<input aria-label="文档模板名称" required maxLength={60} value={editor.name} onChange={e => setEditor(current => current && ({ ...current, name: e.target.value }))} /></label>}<label className="field">生成这份文档的提示词<textarea aria-label="文档内容要求" className="prompt-body" rows={10} required maxLength={12000} readOnly={!editor} value={editor?.prompt ?? selected?.prompt ?? ''} placeholder={kind === 'explanation' ? '解读结构、机制深度、实验与阅读缺口…' : kind === 'translation' ? '翻译范围、术语与符号保留要求…' : '汇报结构、目标页数、重点与讲解深度…'} onChange={e => setEditor(current => current && ({ ...current, prompt: e.target.value }))} /></label>
    <details className="document-appearance"><summary>外观排版</summary><div className="advanced-budget-grid"><label className="field">字号<select disabled={!editor} value={layout.font_size || 11} onChange={e => setLayout({ font_size: Number(e.target.value) })}>{[10, 11, 12].map(value => <option key={value} value={value}>{value} pt</option>)}</select></label><label className="field">强调色<select disabled={!editor} value={layout.accent || 'blue'} onChange={e => setLayout({ accent: e.target.value })}><option value="blue">蓝色</option><option value="green">绿色</option><option value="slate">灰色</option></select></label>{kind === 'slides' && <label className="field">演示比例<select disabled={!editor} value={layout.aspect_ratio || '169'} onChange={e => setLayout({ aspect_ratio: e.target.value })}><option value="169">16:9</option><option value="43">4:3</option></select></label>}{kind === 'translation' && <label className="checkbox-line"><input type="checkbox" disabled={!editor} checked={Boolean(layout.bilingual)} onChange={e => setLayout({ bilingual: e.target.checked })} />原文与译文对照</label>}<label className="checkbox-line"><input type="checkbox" disabled={!editor} checked={Boolean(layout.show_outline)} onChange={e => setLayout({ show_outline: e.target.checked })} />显示提纲</label></div></details>
    {editor && <div className="inline-actions"><button className="button primary" disabled={busy}>{editor.use ? '保存并用于后续文档' : '保存模板草稿'}</button><button type="button" className="button" onClick={() => setEditor(null)}>取消编辑</button></div>}</form>
    {!editor && selected && <button className="button primary" disabled={busy || key(selected) === key(binding || {})} onClick={() => setConfirm('bind')}>{key(selected) === key(binding || {}) ? '当前已绑定' : '确认接入'}</button>}
    {confirm && selected && <ConfirmAction title={confirm === 'delete' ? '确认删除模板？' : '确认将此版本用于后续文档？'} busy={busy} onCancel={() => setConfirm(null)} onConfirm={apply} tone={confirm === 'delete' ? 'danger' : 'primary'} confirmLabel="确认保存"><p>{selected.name} · v{selected.version}</p>{error && <p className="error-text" role="alert">{error}</p>}</ConfirmAction>}
    </section></div>}</section>
}

export function PaperDocuments({ paperId }: { paperId: string }) {
  return <section className="detail-section paper-documents"><div className="section-title"><h2>精读进度与文件</h2><a className="button small" href={`#documents?paper=${encodeURIComponent(paperId)}`}>查看精读与文件</a></div><p className="small-muted">先选择正文精读，再按需生成中文解读、论文译文和汇报演示稿。已有文件、下载和所在文件夹集中在文档页。</p></section>
}
