import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Permission } from '../../services/iam'
import ChangeSummary from './ChangeSummary'

const catalog: Permission[] = [
  { code: 'ci.failure.read', name: '查看失败追踪', feature: '失败追踪', requires: [], level: 'O', description: '' },
  { code: 'ci.failure.report', name: '查看分析报告', feature: '失败追踪', requires: ['ci.failure.read'], level: 'O', description: '' },
  { code: 'ci.failure.export', name: '导出失败记录', feature: '失败追踪', requires: ['ci.failure.read'], level: 'D', description: '' },
  { code: 'home.read', name: '查看运营总览', feature: '运营总览', requires: [], level: 'O', description: '' },
]

function render(added: string[], removed: string[], automatic: string[] = []) {
  const preview = { added, removed, affected_users: 1, preview_token: 'preview-only' }
  return renderToStaticMarkup(<ChangeSummary preview={preview} catalog={catalog} automatic={new Set(automatic)} />)
}

describe('permission change preview', () => {
  it('groups both directions under one page and labels only the recorded automatic changes', () => {
    const html = render(['ci.failure.report', 'home.read'], ['ci.failure.export'], ['ci.failure.report', 'ci.failure.export'])
    expect(html.match(/每日失败追踪/g)).toHaveLength(1)
    expect(html).toContain('新增 2 项 · 移除 1 项')
    expect(html).toContain('查看分析报告（自动补选）')
    expect(html).toContain('导出失败记录（连带移除）')
    expect(html).toContain('查看运营总览')
    expect(html).not.toContain('查看运营总览（自动补选）')
    expect(html).not.toContain('查看页面')
  })

  it('preserves unknown codes and never infers the origin of a change', () => {
    const html = render(['ci.failure.read', 'ci.failure.report'], ['legacy.unlisted'])
    expect(html).toContain('legacy.unlisted')
    expect(html).not.toContain('自动补选')
    expect(html).not.toContain('连带移除')
  })

  it('distinguishes a metadata-only edit from missing preview data', () => {
    expect(render([], [])).toContain('本次变更未新增或移除权限项')
  })
})
