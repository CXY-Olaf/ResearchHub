import { test } from 'node:test'
import assert from 'node:assert/strict'
import { featureTemplates, isTemplateBound, promptBindingPayload, promptTemplateKey, templateDraftPayload } from '../../frontend/src/prompt-templates.ts'
import { api } from '../../frontend/src/api.ts'

const template = { id: 'tpl_fixture', name: 'Fixture', feature: 'deep_read', builtin: false, version: 2, body: 'New draft body', content_hash: 'new' }
const catalog = { templates: [template, { ...template, id: 'builtin_screen', feature: 'screen', builtin: true }], bindings: { deep_read: { feature: 'deep_read', template_id: template.id, name: 'Pinned fixture', version: 1, body: 'Pinned body', content_hash: 'old', enabled: true } } }

test('功能模板不跨轴，最新草稿与已绑定旧版分别可查看', () => {
  const choices = featureTemplates(catalog, 'deep_read')
  assert.equal(choices.length, 2)
  assert.equal(choices.every(item => item.feature === 'deep_read'), true)
  assert.equal(choices.find(item => item.version === 1).body, 'Pinned body')
  assert.equal(choices.find(item => item.version === 1).historical, true)
  assert.equal(choices.find(item => item.version === 2).body, 'New draft body')
  assert.notEqual(promptTemplateKey(choices[0]), promptTemplateKey(choices[1]))
  assert.equal(catalog.bindings.deep_read.version, 1)
})

test('未启用但仍绑定的模板同样不可删除', () => {
  const disabled = { ...catalog, bindings: { deep_read: { ...catalog.bindings.deep_read, enabled: false } } }
  assert.equal(isTemplateBound(disabled, template.id), true)
  assert.equal(isTemplateBound(disabled, 'tpl_unbound'), false)
})

test('保存草稿保留内容格式，约束名称与正文长度', () => {
  assert.deepEqual(templateDraftPayload({ name: ' Draft ', body: '\n  evidence first\n' }), { name: 'Draft', body: '\n  evidence first\n' })
  assert.throws(() => templateDraftPayload({ name: ' ', body: 'Body' }), /名称/)
  assert.throws(() => templateDraftPayload({ name: 'a'.repeat(61), body: 'Body' }), /名称/)
  assert.throws(() => templateDraftPayload({ name: 'Draft', body: 'b'.repeat(12001) }), /内容/)
})

test('明确接入请求固定版本并保留启停意图，拒绝跨功能绑定', () => {
  assert.deepEqual(promptBindingPayload('deep_read', template, false), { template_id: 'tpl_fixture', version: 2, enabled: false, confirmed: true })
  assert.throws(() => promptBindingPayload('screen', template, true), /不匹配/)
})

test('删除成功的204响应可正常完成后再刷新目录', async () => {
  const previous = globalThis.fetch
  globalThis.fetch = async () => new Response(null, { status: 204 })
  try { assert.equal(await api('/prompt-templates/tpl_fixture', { method: 'DELETE' }), undefined) }
  finally { globalThis.fetch = previous }
})
