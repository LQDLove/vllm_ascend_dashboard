import { describe, expect, it } from 'vitest'
import type { Permission } from '../../services/iam'
import { previewChanges } from './previewChanges'

const catalog: Permission[] = ['project.summary', 'project.read', 'project.assign'].map(code => ({
  code, name: code === 'project.assign' ? '指派提交' : code, feature: '项目动态', requires: [], level: 'O', description: '',
}))
const upgrade = { added: ['project.read', 'project.assign'], removed: ['project.summary'] }

describe('permission preview by module', () => {
  it('counts both sides of a switch while keeping actions separate', () => {
    const [section] = previewChanges(catalog, upgrade, 'all', '')
    expect(section).toMatchObject({ added: 2, removed: 1 })
    expect(section.rows).toMatchObject([{
      added: [{ code: 'project.assign' }], removed: [],
      transition: { before: { label: '社区只读' }, after: { label: '完整查看' } },
    }])
  })

  it('preserves context for a filtered downgrade without double counting', () => {
    const change = { removed: ['project.read'], added: ['project.summary'] }
    const [section] = previewChanges(catalog, change, 'removed', ' PROJECT.READ ')
    expect(section).toMatchObject({ added: 0, removed: 1 })
    expect(section.rows[0].transition).toMatchObject({ before: { code: 'project.read' }, after: { code: 'project.summary' } })
    expect(previewChanges(catalog, change, 'added', 'project.read')).toEqual([])
  })

  it('does not infer a switch from single grants or unrelated filtered actions', () => {
    const [page] = previewChanges(catalog, { ...upgrade, added: ['project.assign'] }, 'all', '')
    expect(page.rows[0].transition).toBeUndefined()
    expect(page.rows[0].removed[0].code).toBe('project.summary')
    const [action] = previewChanges(catalog, upgrade, 'all', '指派')
    expect(action.rows[0].transition).toBeUndefined()
    expect(action.added).toBe(1)
  })

  it('keeps unknown codes searchable and never edits the original preview', () => {
    const change = { ...upgrade, removed: ['legacy.unlisted'] }
    const [section] = previewChanges(catalog, change, 'removed', 'legacy')
    expect(section.rows[0].removed).toEqual([{ code: 'legacy.unlisted', label: 'legacy.unlisted' }])
    expect(change).toEqual({ added: ['project.read', 'project.assign'], removed: ['legacy.unlisted'] })
  })
})
