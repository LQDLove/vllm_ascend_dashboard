import { Flex, Tag, Typography } from 'antd'
import type { Permission, Preview } from '../../services/iam'
import { groupPermissions, permissionLabel } from './permissionGroups'

interface Props {
  preview: Preview
  catalog: Permission[]
  automatic: ReadonlySet<string>
}

export default function ChangeSummary({ preview, catalog, automatic }: Props) {
  const added = new Set(preview.added)
  const removed = new Set(preview.removed)
  if (!added.size && !removed.size) {
    return <Typography.Text type="secondary">本次变更未新增或移除权限项。</Typography.Text>
  }

  // The preview is authoritative. Keep codes absent from this version of the catalog visible.
  const labels = new Map<string, string>()
  const groups = groupPermissions(catalog).map(page => {
    const changes: Pick<Preview, 'added' | 'removed'> = { added: [], removed: [] }
    for (const item of page.items) {
      labels.set(item.code, permissionLabel(page, item))
      if (added.delete(item.code)) changes.added.push(item.code)
      if (removed.delete(item.code)) changes.removed.push(item.code)
    }
    return { label: page.label, path: page.path, ...changes }
  })
  groups.push({ label: '未收录权限', path: 'unknown', added: [...added], removed: [...removed] })

  return (
    <Flex vertical gap={12} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
      <Typography.Text strong>新增 {preview.added.length} 项 · 移除 {preview.removed.length} 项</Typography.Text>
      {groups.filter(group => group.added.length || group.removed.length).map(group => (
        <Flex key={group.path} vertical gap={6} style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 12 }}>
          <Typography.Text strong>{group.label}</Typography.Text>
          {(['added', 'removed'] as const).map(key => group[key].length > 0 && (
            <Flex key={key} align="flex-start" gap={8}>
              <Tag color={key === 'added' ? 'blue' : 'red'} style={{ margin: 0, flexShrink: 0 }}>
                {key === 'added' ? '新增' : '移除'}
              </Tag>
              <span style={{ minWidth: 0 }}>
                {group[key].map(code => {
                  const label = labels.get(code) ?? code
                  return automatic.has(code) ? label + (key === 'added' ? '（自动补选）' : '（连带移除）') : label
                }).join('、')}
              </span>
            </Flex>
          ))}
        </Flex>
      ))}
    </Flex>
  )
}
