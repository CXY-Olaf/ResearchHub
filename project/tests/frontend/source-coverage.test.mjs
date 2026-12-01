import { test } from 'node:test'
import assert from 'node:assert/strict'
import { sourceCoverageText } from '../../frontend/src/source-coverage.ts'

test('顶会按届次显示，不显示预印本日期或内部游标', () => {
  const info=sourceCoverageText({query:'official_registry',edition_years:[2026,2025,2024],window_start:'2026-11-30',status:'truncated',next_cursor:{page_offset:3}})
  assert.equal(info.query,'官方论文集')
  assert.equal(info.range,'回查 2026、2025、2024 届')
  assert.ok(info.continuation.includes('继续'))
  assert.ok(!JSON.stringify(info).includes('page_offset'))
  assert.ok(!JSON.stringify(info).includes('2026-11-30'))
})

test('旧顶会记录同样不把日期当筛选窗口，访问受阻说明原因', () => {
  const info=sourceCoverageText({query:'official_registry',status:'blocked',error:'PermissionError: challenge',window_start:'2026-11-30'})
  assert.ok(info.range.includes('不限近期'))
  assert.ok(info.message.includes('人机验证'))
  assert.ok(!info.message.includes('PermissionError'))
})
