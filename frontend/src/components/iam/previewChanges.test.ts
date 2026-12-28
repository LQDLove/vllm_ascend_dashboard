import { describe, expect, it } from 'vitest'
import type { Permission } from '../../services/iam'
import { previewChanges } from './previewChanges'

// The summary/full pair must belong to a page that still exists in permissions.json and
// communityPages.json; the former /project page was removed.
const catalog: Permission[] = ['ci.nightly.summary', 'ci.nightly.read', 'ci.nightly.assign'].map(code => ({
  code, name: code === 'ci.nightly.assign' ? '维护FO与PL' : code, feature: 'CI / Nightly 用例', requires: [], level: 'O', description: '',
}))
const upgrade = { added: ['ci.nightly.read', 'ci.nightly.assign'], removed: ['ci.nightly.summary'] }

describe('permission preview by module', () => {
  it('counts both sides of a switch while keeping actions separate', () => {
    const [section] = previewChanges(catalog, upgrade, 'all', '')
    expect(section).toMatchObject({ added: 2, removed: 1 })
    expect(section.rows).toMatchObject([{
      added: [{ code: 'ci.nightly.assign' }], removed: [],
      transition: { before: { label: '社区只读' }, after: { label: '完整查看' } },
    }])
  })

  it('preserves context for a filtered downgrade without double counting', () => {
    const change = { removed: ['ci.nightly.read'], added: ['ci.nightly.summary'] }
    const [section] = previewChanges(catalog, change, 'removed', ' CI.NIGHTLY.READ ')
    expect(section).toMatchObject({ added: 0, removed: 1 })
    expect(section.rows[0].transition).toMatchObject({ before: { code: 'ci.nightly.read' }, after: { code: 'ci.nightly.summary' } })
    expect(previewChanges(catalog, change, 'added', 'ci.nightly.read')).toEqual([])
  })

  it('does not infer a switch from single grants or unrelated filtered actions', () => {
    const [page] = previewChanges(catalog, { ...upgrade, added: ['ci.nightly.assign'] }, 'all', '')
    expect(page.rows[0].transition).toBeUndefined()
    expect(page.rows[0].removed[0].code).toBe('ci.nightly.summary')
    const [action] = previewChanges(catalog, upgrade, 'all', '维护')
    expect(action.rows[0].transition).toBeUndefined()
    expect(action.added).toBe(1)
  })

  it('keeps unknown codes searchable and never edits the original preview', () => {
    const change = { ...upgrade, removed: ['legacy.unlisted'] }
    const [section] = previewChanges(catalog, change, 'removed', 'legacy')
    expect(section.rows[0].removed).toEqual([{ code: 'legacy.unlisted', label: 'legacy.unlisted' }])
    expect(change).toEqual({ added: ['ci.nightly.read', 'ci.nightly.assign'], removed: ['legacy.unlisted'] })
  })
})
