import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseRoute, routeId } from '../../frontend/src/utils.ts'
import { currentDocumentWork } from '../../frontend/src/document-work.ts'

test('legacy task links and malformed IDs never open a paper list or crash', () => {
  globalThis.window = { location: { hash: '#papers?tab=tasks&job=job-1' } }
  assert.deepEqual(parseRoute(), { page: 'tasks', id: '', query: 'job=job-1' })
  window.location.hash = '#does-not-exist'
  assert.equal(parseRoute().page, 'today')
  window.location.hash = '#archive'
  assert.deepEqual(parseRoute(), { page: 'tasks', id: '', query: 'view=finished' })
  assert.equal(routeId('%E0%A4%A'), '%E0%A4%A')
  window.location.hash = '#papers?q=memory%3Fagent'
  assert.equal(new URLSearchParams(parseRoute().query).get('q'), 'memory?agent')
})

test('current output attempt overrides stale failures and stays visible until all PDFs exist', () => {
  const reading = { paper_id: 'p', status: 'completed', document_kinds: ['translation', 'slides'] }
  const old = { paper_id: 'p', kind: 'translation', status: 'failed', created_at: '2026-01-01' }
  const active = { ...old, status: 'running', created_at: '2026-01-02' }
  const slides = { paper_id: 'p', kind: 'slides', status: 'completed', downloads: { pdf: '/slides.pdf' } }
  let state = currentDocumentWork(reading, [old, active, slides])
  assert.equal(state.processing, true); assert.equal(state.failed, undefined); assert.equal(state.complete, false)
  state = currentDocumentWork(reading, [old, { ...active, status: 'completed', downloads: { pdf: '/translation.pdf' } }, slides])
  assert.equal(state.complete, true); assert.equal(state.failed, undefined)
})
