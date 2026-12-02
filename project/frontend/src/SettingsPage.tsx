import type { Obj } from './types'
import PromptTemplatesPage from './PromptTemplatesPage'
import ResearchPlanPage from './ResearchPlanPage'
import { DocumentTemplatesPage } from './DocumentsPanel'
import GeneralSettings from './GeneralSettings'

export type SettingsProps = { version: number; run: (operation: () => Promise<any>, success?: string) => Promise<any>; busy: boolean; createJob: (kind?: string, refreshReport?: boolean) => any }
export default function Settings({ query = '', ...props }: SettingsProps & { query?: string }) {
  const requested = new URLSearchParams(query).get('tab') || 'documents'
  const tab = requested === 'templates' ? 'analysis' : ['general', 'plan', 'documents', 'analysis', 'reading'].includes(requested) ? requested : 'documents'
  return <div className="settings-page"><header className="page-heading"><h1>设置</h1></header><nav className="library-tabs settings-tabs" role="tablist" aria-label="设置内容">{[['general', '常规'], ['plan', '研究方案'], ['documents', '文档模板'], ['analysis', '粗读提示词'], ['reading', '精读提示词']].map(([id, name]) => <a key={id} role="tab" aria-selected={tab === id} href={`#settings?tab=${id}`}>{name}</a>)}</nav><div role="tabpanel">{tab === 'general' ? <GeneralSettings {...props} /> : tab === 'plan' ? <ResearchPlanPage /> : tab === 'analysis' || tab === 'reading' ? <PromptTemplatesPage key={tab} mode={tab === 'reading' ? 'reading' : 'coarse'} /> : <DocumentTemplatesPage />}</div></div>
}
