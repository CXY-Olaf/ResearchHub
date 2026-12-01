import { test } from 'node:test'
import assert from 'node:assert/strict'
import { api, post } from '../../frontend/src/api.ts'
import { fmtDate, isActive, safeUrl, splitReportItems } from '../../frontend/src/utils.ts'

test('来源链接拒绝脚本和本地文件协议', () => {
  globalThis.window = { location: { origin: 'http://127.0.0.1:8765' } }
  assert.equal(safeUrl('javascript:alert(1)'), undefined)
  assert.equal(safeUrl('file:///C:/secret'), undefined)
  assert.equal(safeUrl('data:text/html,unsafe'), undefined)
  assert.equal(safeUrl('https://arxiv.org/abs/2501.00001'), 'https://arxiv.org/abs/2501.00001')
})

test('报告日期按上海时区显示且保留日期归属', () => {
  assert.match(fmtDate('2026-11-25'), /2026\/11\/25/)
  assert.match(fmtDate('2026-11-24T16:01:00Z', true), /2026\/11\/25.*00:01:00/)
  assert.equal(isActive({ status: 'running' }), true)
  assert.equal(isActive({ status: 'partial' }), false)
})

test('创建任务通过 POST 发送幂等键并读取服务端任务', async () => {
  const previous = globalThis.fetch
  let request
  globalThis.fetch = async (url, options) => {
    request = { url, options }
    return new Response(JSON.stringify({ job_id: 'persisted-job', reused: true }), { status: 200 })
  }
  try {
    const result = await post('/jobs', { report_date: '2026-11-25', idempotency_key: 'client-retry-1' })
    assert.equal(result.job_id, 'persisted-job')
    assert.equal(request.url, '/api/jobs')
    assert.equal(request.options.method, 'POST')
    assert.equal(JSON.parse(request.options.body).idempotency_key, 'client-retry-1')
  } finally { globalThis.fetch = previous }
})

test('非成功响应显示真实错误而非冒充空结果', async () => {
  const previous = globalThis.fetch
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: 'source rate limit' }), { status: 429 })
  try { await assert.rejects(api('/papers'), /source rate limit/) }
  finally { globalThis.fetch = previous }
})

test('日报保留八篇重点，其余按主要领域归组且每篇详情仍可找到', () => {
  const papers = Array.from({ length: 23 }, (_, i) => ({ id: `classification-fixture-${i}`, title: `Synthetic fixture ${i}`, tags: { domain: i === 22 ? [] : i % 2 ? ['speech_streaming', 'audiovisual_streaming'] : ['video_streaming'] } }))
  const { featured, related } = splitReportItems(papers)
  assert.equal(featured.length, 8)
  assert.equal(related.flatMap(group => group.papers).length, 15)
  assert.equal(related.find(group => group.domainId === null).papers[0].id, 'classification-fixture-22')
  assert.equal(related.some(group => group.domainId === 'audiovisual_streaming'), false)
  const allIds = [...featured, ...related.flatMap(group => group.papers)].map(paper => paper.id).sort()
  assert.deepEqual(allIds, papers.map(paper => paper.id).sort())
  assert.equal(new Set(allIds).size, papers.length)
})

test('日报使用服务端重点数量，同时遵守首页最多八篇并支持零重点', () => {
  const papers = Array.from({ length: 10 }, (_, i) => ({ id: `budget-fixture-${i}`, title: `Synthetic fixture ${i}` }))
  assert.equal(splitReportItems(papers, 3).featured.length, 3)
  assert.equal(splitReportItems(papers, 100).featured.length, 8)
  assert.equal(splitReportItems(papers, 0).featured.length, 0)
  assert.equal(splitReportItems(papers, 0).related[0].papers.length, 10)
  assert.equal(splitReportItems(papers, 'invalid').featured.length, 8)
})
