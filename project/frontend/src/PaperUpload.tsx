import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api'
import HelpHint from './HelpHint'

export default function PaperUpload({ onClose, onUploaded }: { onClose: () => void; onUploaded: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [done, setDone] = useState<{ name: string; job: string; reused: boolean }[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    dialog.current?.showModal()
    return () => previous?.focus()
  }, [])
  const submit = async () => {
    if (busy || !files.length) return
    setBusy(true); setError('')
    const pending = [...files]
    try {
      for (const file of files) {
        if (!file.name.toLowerCase().endsWith('.pdf')) throw new Error('请选择 PDF 文件。')
        if (file.size > 50 * 1024 * 1024) throw new Error(`${file.name} 超过 50 MB。`)
        const result = await api(`/papers/upload?filename=${encodeURIComponent(file.name)}`, {
          method: 'POST', headers: { 'Content-Type': 'application/pdf' }, body: file,
        }, 120000)
        setDone(current => [...current, { name: file.name, job: result.job_id, reused: result.reused }])
        pending.shift(); setFiles([...pending]); onUploaded()
      }
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return createPortal(<dialog ref={dialog} className="confirm-dialog paper-upload" aria-labelledby="paper-upload-title" onCancel={e => { e.preventDefault(); if (!busy) onClose() }}>
    <h2 id="paper-upload-title">上传论文 <HelpHint label="上传论文">上传后使用当前 API 和粗读模板，按研究范围生成介绍与分类标签。粗读完成后进入“我上传的”，再按需选择精读。支持文字版 PDF，每篇最多 50 MB、300 页。</HelpHint></h2>
    <label className="paper-upload-picker">选择 PDF<input type="file" accept=".pdf,application/pdf" multiple disabled={busy} aria-label="选择论文 PDF" onChange={e => { setFiles(Array.from(e.target.files || [])); setError('') }} /></label>
    {files.length > 0 && <ul className="paper-upload-files">{files.map((file, i) => <li key={`${file.name}-${i}`}><span>{file.name}</span><small>{(file.size / 1024 / 1024).toFixed(1)} MB</small></li>)}</ul>}
    {done.length > 0 && <ul className="paper-upload-files" aria-label="已提交的论文">{done.map((item, i) => <li key={i}><span>{item.name}</span><a href={`#tasks?job=${encodeURIComponent(item.job)}`} onClick={onClose}>{item.reused ? '查看已有任务' : '查看粗读进度'}</a></li>)}</ul>}
    {error && <p role="alert" className="error-text">{error}</p>}
    <div className="dialog-actions"><button className="button" disabled={busy} onClick={onClose}>{done.length ? '完成' : '取消'}</button><button className="button primary" disabled={busy || !files.length} onClick={submit}>{busy ? '上传中…' : '上传并粗读'}</button></div>
  </dialog>, document.body)
}
