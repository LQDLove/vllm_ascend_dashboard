import { describe, expect, it } from 'vitest'
import type { AuditEntry, Permission } from '../../services/iam'
import { auditCategory, auditChanges } from './auditChanges'
import { expiryLabel } from './selection'

const catalog = new Map<string, Permission>([
  ['ci.failure.update', {
    code: 'ci.failure.update', name: '编辑记录', feature: '每日失败追踪', level: 'O',
    description: '', requires: ['ci.failure.read'],
  }],
  ['ci.failure.report', {
    code: 'ci.failure.report', name: '查看报告', feature: '每日失败追踪', level: 'D',
    description: '', requires: ['ci.failure.read'],
  }],
])

function changes(before: AuditEntry['before'], after: AuditEntry['after'], action = 'user.grants') {
  return auditChanges({
    id: 1, actor_id: 3, action, target: 'user:6',
    reason: '调整职责', created_at: '2026-01-01T12:00:00Z', before, after,
  }, catalog)
}

describe('authorization audit display', () => {
  it.each([
    ['role.create', '角色变更'], ['role.update', '角色变更'], ['role.delete', '角色变更'],
    ['user.grants', '成员授权'], ['iam.user.status', '账号管理'], ['iam.user.import', '账号管理'],
    ['share.create', '报告分享'], ['share.revoke', '报告分享'], ['daily.config.credential', '凭据管理'],
    ['legacy.action', '其他'],
  ])('categorizes %s', (action, category) => {
    expect(auditCategory(action)).toBe(category)
  })

  it('groups additions and removals together, retains retired codes and hides unchanged grants', () => {
    const { details, groups } = changes(
      { permissions: ['ci.failure.read', 'ci.failure.update', 'retired.read'], version: 4 },
      { permissions: ['ci.failure.read', 'ci.failure.report'], version: 5 },
    )
    expect(details).toEqual([])
    expect([...groups]).toEqual([
      ['每日失败追踪', { added: ['查看报告（ci.failure.report）'], removed: ['编辑记录（ci.failure.update）'] }],
      ['未收录权限', { added: [], removed: ['retired.read'] }],
    ])
  })

  it('shows creation and deletion when one role snapshot is empty', () => {
    const role = { name: '测试人员', permissions: ['ci.failure.report'] }
    expect(changes({}, role).groups.get('每日失败追踪')?.added).toEqual(['查看报告（ci.failure.report）'])
    expect(changes(role, {}).groups.get('每日失败追踪')?.removed).toEqual(['查看报告（ci.failure.report）'])
    expect(changes(role, {}).details).toEqual(['名称：测试人员 → —'])
  })

  it('distinguishes absent, permanent and expiring assignments even if effective rights are unchanged', () => {
    const before = {
      role: 'user', roles: ['user', 'qa'], actions_permission: false, permissions: ['home.read'],
      role_expirations: { qa: null, old: '2025-12-31T20:00:00Z' }, authorization_version: 'old',
    }
    const { details, groups } = changes(before, {
      ...before, roles: ['user', 'qa', 'review'], actions_permission: true,
      role_expirations: { qa: '2026-01-20T16:30:00Z', review: null }, authorization_version: 'next',
    })
    expect(groups.size).toBe(0)
    expect(details).toEqual([
      '角色：user、qa → user、qa、review', 'Actions 专项：否 → 是',
      'qa 有效期（本地）：永久 → ' + expiryLabel('2026-01-20T16:30:00Z'),
      'old 有效期（本地）：' + expiryLabel('2025-12-31T20:00:00Z') + ' → 未分配',
      'review 有效期（本地）：未分配 → 永久',
    ])
  })

  it('displays zero counts and disabled status without leaking unlisted fields', () => {
    expect(changes({}, { created: 0, updated: 2 }).details).toEqual(['新增人数：— → 0', '更新人数：— → 2'])
    expect(changes({ is_active: true }, { is_active: false }).details).toEqual(['账号启用：是 → 否'])
    expect(changes({}, { fields: ['email', 'phone'], email: 'private@example.test' }).details)
      .toEqual(['更新字段：— → email、phone'])
    expect(changes({}, {}).details).toEqual([])
  })

  it('restricts report sharing to the download flag and local expiry time', () => {
    const expires_at = '2026-01-01T22:00:00.123456+00:00'
    const snapshot = { allow_download: false, expires_at, share_token: 'hidden', name: 'private report' }
    expect(changes({}, snapshot, 'share.create').details)
      .toEqual(['允许下载：否', '到期时间（本地）：' + expiryLabel(expires_at)])
    expect(changes({}, {}, 'share.revoke').details).toEqual(['已撤销该报告的全部分享链接'])
  })

  it('only shows a boolean replacement flag for credentials, never a snapshot or a raw value', () => {
    const snapshot = { name: 'private', permissions: ['legacy'], description: 'private detail' }
    const result = changes(snapshot, { replaced: true }, 'daily.config.credential')
    expect(result.details).toEqual(['已更换凭据：是'])
    expect(result.groups.size).toBe(0)
    expect(changes({}, { replaced: 'private' }, 'daily.config.credential').details).toEqual([])
  })
})
