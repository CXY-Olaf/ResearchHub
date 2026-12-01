import LoadingState from './LoadingState'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, post, put } from './api'
import { draftFromConfig, modeNames, modelConfigPayload } from './model-config'
import type { ModelConfig, ModelDraft } from './model-config'
import ConfirmAction from './ConfirmAction'

const initialDraft: ModelDraft = { mode: 'auto', base_url: '', model: '', api_key: '', clear_key: false }

export function ModelDiagnostics() {
  const [config, setConfig] = useState<ModelConfig | null>(null)
  const [error, setError] = useState('')
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)
  const inFlight = useRef(false)
  useEffect(() => { api<ModelConfig>('/model-config').then(setConfig).catch(e => setError(e.message)) }, [])
  const test = async () => {
    if (inFlight.current) return
    inFlight.current = true; setTesting(true); setResult(null)
    try { setResult(await post('/model-config/test', {}, 45000)) }
    catch (e) { setResult({ ok: false, message: (e as Error).message }) }
    finally { inFlight.current = false; setTesting(false) }
  }
  return <section className="model-diagnostics">
    <h3>模型连接测试</h3>
    {error && <p className="error-text" role="alert">{error}</p>}
    <p>当前配置：{config?.model || modeNames[config?.mode || 'disabled']}。<a href="#api">前往 API 接口管理</a></p>
    <p>点击下方按钮会使用已保存的配置发送一次小型模型请求，可能产生少量费用。</p>
    <button className="button" disabled={testing || !config} onClick={test}>{testing ? '正在发送测试请求…' : '发送一次测试请求'}</button>
    {result && <div className={`model-test-result ${result.ok ? 'ok' : 'failed'}`} role="status"><strong>{result.ok ? '接口测试成功' : '接口尚未通过测试'}</strong><p>{result.message}</p></div>}
    {config?.status?.reason && <p className="small-muted">{config.status.reason}</p>}
  </section>
}

export default function ModelConfigPage({ version, run, busy }: { version: number; run: (operation: () => Promise<any>, success?: string) => Promise<any>; busy: boolean }) {
  const [saved, setSaved] = useState<ModelConfig | null>(null)
  const [draft, setDraft] = useState<ModelDraft>(initialDraft)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const load = useCallback(async () => {
    try { const value = await api<ModelConfig>('/model-config'); setSaved(value); setDraft(draftFromConfig(value)); setError('') }
    catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load, version])
  const update = (fields: Partial<ModelDraft>) => setDraft(current => ({ ...current, ...fields }))
  const save = async () => {
    const result = await run(() => put('/model-config', modelConfigPayload(draft)), '接口配置已保存。')
    if (result) { setDraft(current => ({ ...current, api_key: '', clear_key: false })); setEditing(false); await load() }
  }
  const remove = async () => {
    setDeleteError('')
    const result = await run(async () => { try { return await api('/model-config', { method: 'DELETE' }) } catch (e) { setDeleteError((e as Error).message); throw e } }, '当前接口已删除，已切换为仅资料汇报。')
    if (result) { setConfirmDelete(false); setEditing(false); await load() }
  }
  const hasCurrent = Boolean(saved && (saved.base_url || saved.model || saved.has_key || saved.mode === 'codex_cli'))
  return <>
    <header className="page-heading"><h1>API 接口</h1></header>
    {error && <div className="banner error" role="alert">{error}<button onClick={load}>重新读取</button></div>}
    {loading ? <LoadingState>正在读取接口配置…</LoadingState> : saved && <div className="api-manager">
      <section className="current-interface" aria-label="当前接口">
        <div className="current-interface-heading"><div><span className="subtle-label">当前接口</span><h2>{saved.model || (saved.config_error ? '已保存配置暂时无法读取' : hasCurrent ? modeNames[saved.mode] : '尚未配置模型')}</h2></div><span className="interface-state">{saved.config_error ? '已保存 · 暂不可用' : hasCurrent ? '已保存' : '未配置'}</span></div>
        {saved.config_error && <div className="banner error" role="alert"><div><strong>原配置没有被删除。</strong><p>{saved.config_error}</p><p>接口地址、模型和加密密钥会继续保留。可在原 Windows 用户环境中打开；若仍无法读取，在“编辑接口”中重新输入密钥后保存。</p></div><button onClick={load}>重新读取</button></div>}
        <dl className="interface-summary"><div><dt>执行方式</dt><dd>{modeNames[saved.mode]}</dd></div>{saved.base_url && <div><dt>接口地址</dt><dd>{saved.base_url}</dd></div>}<div><dt>密钥</dt><dd className="saved-key-status">{saved.has_key ? saved.key_accessible === false ? '密钥仍已保存 · 当前无法解密' : '密钥已保存 · 不显示内容' : '未保存密钥'}</dd></div></dl>
        <div className="interface-actions"><button className="button" onClick={() => { if (!hasCurrent) setDraft(current => ({ ...current, mode: 'openai_compatible' })); setEditing(true); setConfirmDelete(false) }}>{hasCurrent ? '编辑接口' : '添加接口'}</button>{hasCurrent && <button className="text-button danger-link" onClick={() => setConfirmDelete(true)}>删除当前接口</button>}</div>
      </section>
      {confirmDelete && <ConfirmAction title="确认删除当前接口？" busy={busy} onCancel={() => { setConfirmDelete(false); setDeleteError('') }} onConfirm={remove} confirmLabel="确认删除接口"><p>将清除接口地址、模型名称和已保存密钥，并切换为仅资料汇报。论文、笔记和历史日报会保留。</p>{deleteError && <p role="alert" className="error-text">{deleteError}</p>}</ConfirmAction>}
      <details className="interface-editor" open={editing} onToggle={e => setEditing(e.currentTarget.open)}><summary>编辑连接配置</summary><form className="model-config-surface" onSubmit={e => { e.preventDefault(); save() }}>
        <label className="field" htmlFor="model-mode">执行方式<select id="model-mode" value={draft.mode} onChange={e => update({ mode: e.target.value as ModelDraft['mode'] })}>{Object.entries(modeNames).map(([mode, name]) => <option key={mode} value={mode}>{name}</option>)}</select></label>
        <label className="field" htmlFor="model-base-url">接口地址<input id="model-base-url" type="url" inputMode="url" value={draft.base_url} onChange={e => update({ base_url: e.target.value })} placeholder="https://api.example.com/v1" autoComplete="off" spellCheck={false} /></label>
        <label className="field" htmlFor="model-name">模型名称<input id="model-name" value={draft.model} onChange={e => update({ model: e.target.value })} placeholder="服务商提供的模型 ID" autoComplete="off" spellCheck={false} /></label>
        <label className="field" htmlFor="model-api-key">API 密钥 <span className="key-state">{saved.has_key ? '已保存' : '未保存'}</span><input id="model-api-key" type="password" value={draft.api_key} disabled={draft.clear_key} onChange={e => update({ api_key: e.target.value, clear_key: false })} placeholder={saved.has_key ? '已保存密钥 · 留空保留原密钥' : '本地免密接口可留空'} autoComplete="new-password" spellCheck={false} /></label>
        {saved.has_key && <label className="checkbox-line clear-key"><input type="checkbox" checked={draft.clear_key} onChange={e => update({ clear_key: e.target.checked, api_key: e.target.checked ? '' : draft.api_key })} />保存时删除已保存的密钥</label>}
        <div className="interface-editor-actions"><button className="button primary" disabled={busy} type="submit">{busy ? '正在保存…' : '保存并生效'}</button><button className="button" type="button" onClick={() => { setDraft(draftFromConfig(saved)); setEditing(false) }}>取消编辑</button></div>
      </form></details>
    </div>}
  </>
}
