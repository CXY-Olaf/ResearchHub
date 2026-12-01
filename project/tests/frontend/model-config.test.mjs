import { test } from 'node:test'
import assert from 'node:assert/strict'
import { draftFromConfig, modelConfigPayload } from '../../frontend/src/model-config.ts'
import { put } from '../../frontend/src/api.ts'

const draft = { mode: 'openai_compatible', base_url: 'https://example.com/v1', model: 'configured-model', api_key: '', clear_key: false }

test('留空密钥保存时不会覆盖已保存密钥', () => {
  const payload = modelConfigPayload({ ...draft, api_key: '   ' })
  assert.equal(Object.hasOwn(payload, 'api_key'), false)
  assert.equal(Object.hasOwn(payload, 'clear_key'), false)
  assert.equal(payload.mode, 'openai_compatible')
})

test('只有显式清除才提交删除密钥指令', () => {
  assert.deepEqual(modelConfigPayload({ ...draft, clear_key: true, api_key: 'not-sent' }), {
    mode: 'openai_compatible', base_url: 'https://example.com/v1', model: 'configured-model', clear_key: true,
  })
})

test('重新读取配置时不把响应的任何密钥字段写入表单', () => {
  const config = draftFromConfig({ mode: 'auto', base_url: '', model: '', has_key: true, status: {}, api_key: 'must-not-be-reflected' })
  assert.equal(config.api_key, '')
  assert.equal(config.clear_key, false)
})

test('API 配置通过 PUT 保存，密钥仅出现在明确提交的请求体', async () => {
  const previous = globalThis.fetch
  let request
  globalThis.fetch = async (url, options) => { request = { url, options }; return new Response(JSON.stringify({ mode: 'openai_compatible', has_key: true, status: {} })) }
  try {
    await put('/model-config', modelConfigPayload({ ...draft, api_key: 'test-only-fixture-key' }))
    assert.equal(request.url, '/api/model-config')
    assert.equal(request.options.method, 'PUT')
    assert.equal(JSON.parse(request.options.body).api_key, 'test-only-fixture-key')
    assert.equal(Object.hasOwn(request.options.headers, 'Authorization'), false)
  } finally { globalThis.fetch = previous }
})
