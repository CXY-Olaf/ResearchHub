import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, post } from './api'

export default function ReadingSelection({ ids, onClose, onSaved }: { ids: string[]; onClose: () => void; onSaved: (result: any) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const touched = useRef(false)
  const [kinds, setKinds] = useState(['explanation', 'translation', 'slides'])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    dialog.current?.showModal()
    let live = true
    api('/settings').then(value => { if (live && !touched.current && value.preferences?.auto_document_outputs === false) setKinds([]) }).catch(() => {})
    return () => { live = false; previous?.focus() }
  }, [])
  const submit = async () => {
    setBusy(true); setError('')
    try { const result = await post('/reading-queue', { paper_ids: ids, document_kinds: kinds, retry: true }); onSaved(result) }
    catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return createPortal(<dialog ref={dialog} className="confirm-dialog reading-selection" aria-labelledby="reading-selection-title" onCancel={e => { e.preventDefault(); if (!busy) onClose() }}>
    <h2 id="reading-selection-title">精读选中的 {ids.length} 篇论文</h2>
    <p className="small-muted">AI 会读取正文，分析方法、实验和局限。任务依次进行，不打断当前汇报。</p>
    <fieldset><legend>精读成功后，需要哪些文件？</legend>{[['explanation', '中文解读 PDF'], ['translation', '论文译文 PDF'], ['slides', '汇报演示稿']].map(([id, name]) => <label className="checkbox-line" key={id}><input type="checkbox" checked={kinds.includes(id)} disabled={busy} onChange={() => { touched.current = true; setKinds(current => current.includes(id) ? current.filter(value => value !== id) : [...current, id]) }} />{name}</label>)}</fieldset>
    <p className="small-muted">{kinds.length ? `精读后最多生成 ${ids.length * kinds.length} 份文件。全文翻译可能较耗时，并使用你的 API。` : '本次只精读，不生成文档。'}<br />提示词和排版可在设置中修改。</p>
    {ids.length > 100 && <p className="error-text">单次最多选择 100 篇，请缩小选择范围。</p>}
    {error && <p className="error-text" role="alert">{error}</p>}
    <div className="inline-actions"><button className="button" disabled={busy} onClick={onClose}>取消</button><button className="button primary" disabled={busy || !ids.length || ids.length > 100} onClick={submit}>{busy ? '提交中…' : '加入精读队列'}</button></div>
  </dialog>, document.body)
}
