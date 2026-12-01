import { test } from 'node:test'
import assert from 'node:assert/strict'
import { coarseReviewGroups, coarseReviewLabel } from '../../frontend/src/coarse-review.ts'

test('完整粗读保留旧文和复查，推荐数不截断全集', () => {
  const papers = Array.from({ length: 100 }, (_, i) => ({ id: `paper-${i}`, title: `Paper ${i}`, event_type: i < 23 ? 'new_paper' : 'old_discovered' }))
  const report = { report_date: '2026-12-01', revision_id: 'fixture', items: papers.slice(0, 23), reviewed_items: papers }
  const frozen = JSON.stringify(report)
  const groups = coarseReviewGroups(report)
  assert.equal(groups.total, 100)
  assert.equal(groups.recommended.length, 23)
  assert.equal(groups.remaining.length, 77)
  assert.equal(groups.remaining.at(-1).id, 'paper-99')
  assert.equal(JSON.stringify(report), frozen)
  assert.equal(coarseReviewLabel(papers[99], false), '补录旧文')
  assert.equal(coarseReviewLabel({ id: 'old', title: 'Old', event_type: 'unchanged' }, false), '已收录复查')
})

test('空推荐仍显示粗读全集，旧归档只使用固定原列表', () => {
  const paper = { id: 'background', title: 'Background', event_type: 'old_discovered' }
  const report = { report_date: '2026-12-01', revision_id: 'fixture', items: [], reviewed_items: [paper] }
  assert.deepEqual(coarseReviewGroups(report).remaining, [paper])
  assert.equal(coarseReviewGroups(report).total, 1)
  assert.equal(coarseReviewGroups({ ...report, items: [paper], reviewed_items: [] }).total, 0)
  assert.equal(coarseReviewGroups({ report_date: report.report_date, revision_id: 'legacy', items: [paper] }).total, 1)
})
