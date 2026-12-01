export const promptFeatures = [
  { id: 'screen', name: '筛选相关论文', when: '找到候选论文并去重后', output: '日报选题、论文相关性说明', description: 'AI 依据摘要判断与研究主题的关系，给出相关性评分。这里可以修改优先关注和排除条件。' },
  { id: 'classify', name: '整理论文分类', when: '完成相关性筛选后', output: '论文库标签、日报归组', description: 'AI 按研究领域、任务和方法整理标签。这里可以修改分类依据，人工修改的标签仍会保留。' },
  { id: 'verify', name: '解释证据与疑点', when: '检查来源与资源信息后', output: '论文详情的证据说明与待核验点', description: 'AI 解释摘要及已收集证据中的主张和疑点。网址、代码、权重是否真实可用仍由来源检查确认。' },
  { id: 'deep_read', name: '正文重点精读', when: '用户在论文库主动选择精读后', output: '论文详情的全文精读、精读与文档进度', description: '读取正文并分析机制、实验和局限。每日粗读不会使用此模板；下载文档的具体内容与排版请修改“文档模板”。' },
  { id: 'synthesize', name: '撰写日报摘要', when: '写入当天日报之前', output: '日报推荐要点与摘要说明', description: 'AI 将当天收录资料整理为中文要点，并保留摘要引文。这里可以修改比较角度和重点提示。' },
] as const
export type PromptFeature = typeof promptFeatures[number]['id']
export type PromptTemplate = { id: string; name: string; feature: string; builtin: boolean; version: number | string; body: string; content_hash: string; description?: string; historical?: boolean }
export type PromptBinding = { feature: string; template_id: string; version: number | string; name: string; body: string; content_hash: string; enabled: boolean }
export type PromptCatalog = { templates: PromptTemplate[]; bindings: Record<string, PromptBinding>; features?: { id: string; name: string }[]; call_budget?: number }
export type PromptDraft = { name: string; body: string; description?: string }
export const promptTemplateKey = (template: Pick<PromptTemplate, 'id' | 'version'>) => `${template.id}@${template.version}`
export const promptFeatureName = (feature: string) => promptFeatures.find(item => item.id === feature)?.name || feature

export function featureTemplates(catalog: PromptCatalog, feature: string): PromptTemplate[] {
  const templates = catalog.templates.filter(template => template.feature === feature)
  const binding = catalog.bindings[feature]
  if (binding?.template_id && !templates.some(template => template.id === binding.template_id && String(template.version) === String(binding.version))) {
    const latest = templates.find(template => template.id === binding.template_id)
    return [...templates, { id: binding.template_id, name: binding.name || latest?.name || binding.template_id, feature, builtin: latest?.builtin || false, version: binding.version, body: binding.body || '', content_hash: binding.content_hash, historical: true }]
  }
  return templates
}

export const isTemplateBound = (catalog: PromptCatalog, id: string) => Object.values(catalog.bindings).some(binding => binding?.template_id === id)

export function templateDraftPayload(draft: PromptDraft) {
  const name = draft.name.trim()
  if (!name || name.length > 60) throw new Error('模板名称需为 1–60 个字符。')
  if (!draft.body.trim() || draft.body.length > 12000) throw new Error('模板内容需为 1–12000 个字符。')
  return { name, body: draft.body, ...(draft.description ? { description: draft.description } : {}) }
}

export function promptBindingPayload(feature: string, template: PromptTemplate, enabled: boolean) {
  if (template.feature !== feature) throw new Error('模板与功能不匹配。')
  return { template_id: template.id, version: template.version, enabled, confirmed: true }
}
