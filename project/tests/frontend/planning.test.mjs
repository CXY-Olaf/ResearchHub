import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mergePlanRows, splitKeywords } from '../../frontend/src/plan-editing.ts'
import { readPageSize, savePageSize } from '../../frontend/src/library-preferences.ts'

test('合并草稿只替换相同ID且不修改输入，关键词支持中文分隔符', () => {
  const existing = [{ id: 'first', name: 'Existing' }, { id: 'keep', name: 'Keep' }]
  const merged = mergePlanRows(existing, [{ id: 'first', name: 'Draft' }, { id: 'new', name: 'New' }])
  assert.deepEqual(merged.map(row => row.name), ['Draft', 'Keep', 'New'])
  assert.equal(existing[0].name, 'Existing')
  assert.deepEqual(splitKeywords('video，memory, speech\nagent'), ['video', 'memory', 'speech', 'agent'])
})
test('每页数量只接受20/50/100并记忆选择', () => {
  const values = new Map()
  globalThis.localStorage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) }
  assert.equal(readPageSize(), 20)
  savePageSize(50); assert.equal(readPageSize(), 50)
  savePageSize(100); assert.equal(readPageSize(), 100)
  savePageSize(9999); assert.equal(readPageSize(), 100)
})
