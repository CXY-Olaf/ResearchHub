import LoadingState from './LoadingState'
import { useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api } from './api'
import { ModelDiagnostics } from './ModelConfigPage'
import { manualLinkHref, parseRoute } from './utils'

export default function HelpPage() {
  const [manual, setManual] = useState<{ title: string; markdown: string } | null>(null)
  const [manualError, setManualError] = useState('')
  const [sourceState, setSourceState] = useState<Record<string, any> | null>(null)
  const [error, setError] = useState('')
  const [chapter, setChapter] = useState(() => new URLSearchParams(parseRoute().query).get('chapter') || '')
  useEffect(() => {
    const change = () => setChapter(new URLSearchParams(parseRoute().query).get('chapter') || '')
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  useEffect(() => { let live = true; api('/manual').then(value => { if (live) setManual(value) }).catch(e => { if (live) setManualError(e.message) }); return () => { live = false } }, [])
  const inspect = async () => { try { setSourceState(await api('/sources')); setError('') } catch (e) { setError((e as Error).message) } }
  let body = manual?.markdown || ''
  const heading = body.match(/^#\s+([^\r\n]+)(?:\r?\n|$)/)
  if (heading && heading[1].trim() === manual?.title) body = body.slice(heading[0].length)
  const headings = [...body.matchAll(/^##[ \t]+([^\r\n]+)\r?$/gm)]
  const chapters = headings.map((match, index) => ({ title: match[1].trim(), markdown: body.slice(match.index, headings[index + 1]?.index) }))
  const selected = chapters.find(item => item.title === chapter) || chapters[0]
  return <div className="help-page">
    <header className="page-heading"><h1>{manual?.title || '使用手册'}</h1></header>
    {manualError && <p className="error-text" role="alert">{manualError}</p>}
    {!manual && !manualError && <LoadingState>正在读取手册…</LoadingState>}
    {chapters.length > 0 && <nav className="help-chapters" aria-label="手册章节">{chapters.map(item => <button key={item.title} className="button" aria-pressed={selected.title === item.title} aria-controls="help-chapter" onClick={() => { setChapter(item.title); window.location.hash = `help?chapter=${encodeURIComponent(item.title)}` }}>{item.title}</button>)}</nav>}
    <article id="help-chapter" className="help-guide markdown"><ReactMarkdown skipHtml remarkPlugins={[remarkGfm]} components={{ a: ({ children, href }) => { const url = manualLinkHref(href); return href?.startsWith('#') ? <a href={url}>{children}</a> : <a href={url} target="_blank" rel="noopener noreferrer">{children}</a> } }}>{selected?.markdown || body}</ReactMarkdown></article>
    <details className="help-diagnostics"><summary>诊断与测试</summary><ModelDiagnostics /><section className="source-diagnostics"><h3>来源诊断</h3><button className="button" onClick={inspect}>读取来源诊断</button>{error && <p role="alert" className="error-text">{error}</p>}{sourceState && <pre>{JSON.stringify(sourceState, null, 2)}</pre>}</section></details>
  </div>
}
