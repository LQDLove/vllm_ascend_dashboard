import dayjs from 'dayjs'
import type { AuditEntry, Permission } from '../../services/iam'

export function auditCategory(action: string) {
  if (action.startsWith('role.')) return '角色变更'
  if (action === 'user.grants') return '成员授权'
  if (action.startsWith('iam.user.')) return '账号管理'
  if (action === 'share.create' || action === 'share.revoke') return '报告分享'
  if (action === 'daily.config.credential') return '凭据管理'
  return '其他'
}

export function auditTime(value: string) {
  const date = dayjs(value)
  return date.isValid() ? date.format('YYYY-MM-DD HH:mm:ss') : '—'
}

const fields = {
  name: '名称', description: '说明', role: '基础角色', roles: '角色', actions_permission: 'Actions 专项',
  is_active: '账号启用', created: '新增人数', updated: '更新人数', fields: '更新字段',
}

function describe(value: unknown) {
  if (typeof value === 'boolean') return value ? '是' : '否'
  return (Array.isArray(value) ? value.join('、') : String(value ?? '')) || '—'
}

function deadlines(value: unknown) {
  const dates = new Map<string, string>()
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    for (const [role, end] of Object.entries(value)) {
      if (end === null) dates.set(role, '永久')
      else if (typeof end === 'string') dates.set(role, auditTime(end))
    }
  }
  return dates
}

// Render and search the same, allowlisted differences, not the entire grant snapshots.
export function auditChanges({ action, before, after }: AuditEntry, catalog: Map<string, Permission>) {
  const details: string[] = []
  const groups = new Map<string, { added: string[]; removed: string[] }>()
  // Never pass share or credential snapshots through the more general grant renderer.
  if (action === 'daily.config.credential') {
    if (typeof after.replaced === 'boolean') details.push('已更换凭据：' + describe(after.replaced))
    return { details, groups }
  }
  if (action === 'share.create') {
    if (typeof after.allow_download === 'boolean') details.push('允许下载：' + describe(after.allow_download))
    if (typeof after.expires_at === 'string') details.push('到期时间（本地）：' + auditTime(after.expires_at))
    return { details, groups }
  }
  if (action === 'share.revoke') {
    details.push('已撤销该报告的全部分享链接')
    return { details, groups }
  }
  for (const [field, label] of Object.entries(fields)) {
    const from = describe(before[field])
    const to = describe(after[field])
    if (from !== to) details.push(`${label}：${from} → ${to}`)
  }
  const from = deadlines(before.role_expirations)
  const to = deadlines(after.role_expirations)
  for (const role of new Set([...from.keys(), ...to.keys()])) {
    if (from.get(role) !== to.get(role)) {
      details.push(`${role} 有效期（本地）：${from.get(role) ?? '未分配'} → ${to.get(role) ?? '未分配'}`)
    }
  }
  const previous = new Set<string>(Array.isArray(before.permissions) ? before.permissions : [])
  const next = new Set<string>(Array.isArray(after.permissions) ? after.permissions : [])
  for (const code of new Set([...previous, ...next])) {
    if (previous.has(code) === next.has(code)) continue
    const permission = catalog.get(code)
    const feature = permission?.feature ?? '未收录权限'
    const group = groups.get(feature) ?? { added: [], removed: [] }
    const changes = next.has(code) ? group.added : group.removed
    changes.push(permission ? `${permission.name}（${code}）` : code)
    groups.set(feature, group)
  }
  return { details, groups }
}
