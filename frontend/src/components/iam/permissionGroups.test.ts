import { describe, expect, it } from 'vitest'
import menu from '../../permissions.json'
import summaries from '../../communityPages.json'
import type { Permission } from '../../services/iam'
import { changeSelection } from './selection'
import { groupPermissions, moduleCoverage, pageAccess, permissionRows, updateAutomatic } from './permissionGroups'

const item = (code: string, feature: string, ...requires: string[]): Permission =>
  ({ code, name: code, description: '', feature, level: 'O', requires })

describe('permission center grouping', () => {
  it('lists image pages in sidebar order without duplicating the shared monitor grant', () => {
    const pages = groupPermissions([
      item('image.monitor.read', '定时监控'), item('image.build.read', '镜像构建'),
    ])
    expect(pages.map(page => page.paths)).toEqual([
      ['/image-build'], ['/image-build-overview', '/image-build-monitor'],
    ])
    expect(pages[1].label).toBe('Workflow / 日构建镜像、Workflow / 定时监控')
    expect(pages[1].items.map(entry => entry.code)).toEqual(['image.monitor.read'])
    expect(moduleCoverage(pages, new Set(['image.monitor.read'])).get('delivery')?.count).toBe(2)
  })

  it('links every menu and its optional community view to one page, regardless of catalog order', () => {
    const catalog = [
      ...Object.entries(summaries).map(([path, summary]) => item(summary.permission, menu[path as keyof typeof menu])),
      ...Array.from(new Set(Object.values(menu)), code => item(code, code)),
    ]
    const pages = groupPermissions(catalog)
    expect(pages.flatMap(p => p.paths).sort()).toEqual(Object.keys(menu).sort())
    for (const page of pages) {
      for (const path of page.paths) expect(menu[path as keyof typeof menu]).toBe(page.full)
    }
    expect(pages.flatMap(p => p.items.map(entry => entry.code)).sort()).toEqual(catalog.map(p => p.code).sort())
    const full = new Set(catalog.map(p => p.code))
    const coverage = moduleCoverage(pages, full)
    expect([...coverage.values()].reduce((n, entry) => n + entry.count, 0)).toBe(Object.keys(menu).length)
    const page = pages.find(p => p.path === '/ci/workflow-status')!
    expect(pageAccess(page, full)).toBe('完整查看')
    expect(pageAccess(page, new Set(['ci.workflow.summary']))).toBe('社区只读')
    expect(pageAccess(page, new Set())).toBeNull()
  })

  it('keeps new operations visible, separates access from edits and excludes non-grantable entries', () => {
    const pages = groupPermissions([
      item('ci.failure.read', '失败追踪'), item('ci.failure.update_all', '失败追踪'),
      item('ci.failure.analyze_batch', '失败追踪'), item('ci.failure.new_op', '失败追踪'),
      item('custom.feature', '未注册页面'), { ...item('private', '外部系统'), level: 'N' },
    ])
    expect(pages).toHaveLength(2)
    expect(pages[0].label).toBe('CI 运行 / 每日失败追踪')
    expect([...permissionRows(pages[0]).keys()]).toEqual(['页面与数据', '编辑与分派', '执行与调度', '其他权限'])
    expect(pages[1].sectionKey).toBe('other')
    expect(moduleCoverage(pages, new Set(['custom.feature'])).size).toBe(0)
  })

  it('labels only cross-page dependencies as automatic when selecting a complete page', () => {
    const initial = new Set<string>()
    const targets = new Set(['diagnosis.read', 'diagnosis.jobs'])
    const grants = new Set([...targets, 'ci.workflow.read'])
    const automatic = updateAutomatic(initial, initial, initial, grants, targets)
    expect([...automatic]).toEqual(['ci.workflow.read'])
    expect([...updateAutomatic(initial, grants, grants, initial, targets)]).toEqual(['ci.workflow.read'])
  })

  it('tracks linked changes across modules and forgets them when reverted', () => {
    const catalog = [
      item('ci.workflow.read', 'Workflow 状态'), item('diagnosis.read', '定位'),
      item('diagnosis.jobs', '定位', 'diagnosis.read', 'ci.workflow.read'),
    ]
    const original = new Set(['diagnosis.read'])
    const next = new Set(changeSelection(catalog, [...original], 'diagnosis.jobs', true))
    const linked = updateAutomatic(new Set(), original, original, next, new Set(['diagnosis.jobs']))
    expect([...linked]).toEqual(['ci.workflow.read'])
    const back = new Set(changeSelection(catalog, [...next], 'ci.workflow.read', false))
    expect(back).toEqual(original)
    expect(updateAutomatic(linked, original, next, back, new Set(['ci.workflow.read'])).size).toBe(0)
    expect([...updateAutomatic(new Set(), next, next, back, new Set(['ci.workflow.read']))]).toEqual(['diagnosis.jobs'])
  })
})
