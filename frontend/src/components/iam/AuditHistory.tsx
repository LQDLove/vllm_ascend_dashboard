import { useMemo, useState } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { Alert, Button, Empty, Flex, Input, Select, Table, Typography } from 'antd'
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { AUDIT_LIMIT, getAudit, type Member, type Permission } from '../../services/iam'
import { responseErrorText } from '../../utils/requestError'
import { LoadingState } from '../LoadingFeedback'
import { auditCategory, auditChanges, auditTime } from './auditChanges'

const labels: Record<string, string> = {
  'role.create': '创建角色',
  'role.update': '修改角色',
  'role.delete': '删除角色',
  'user.grants': '调整成员授权',
  'iam.user.status': '调整账号状态',
  'iam.user.create': '创建成员',
  'iam.user.delete': '删除成员',
  'iam.user.import': '导入成员',
  'iam.user.edit': '编辑资料',
  'iam.user.reset': '重置密码',
  'iam.user.sessions': '强制退出所有设备',
  'share.create': '创建报告分享',
  'share.revoke': '撤销报告分享',
  'daily.config.credential': '更换 Daily 凭据',
}

function Changes({ details, groups }: ReturnType<typeof auditChanges>) {
  if (!details.length && !groups.size) return <Typography.Text type="secondary">未记录字段差异</Typography.Text>
  return (
    <Flex vertical gap={8} style={{ overflowWrap: 'anywhere' }}>
      {details.map((line) => <div key={line}>{line}</div>)}
      {[...groups].map(([feature, { added, removed }]) => (
        <div key={feature}>
          <Typography.Text strong>{feature}</Typography.Text>
          {!!added.length && <div>新增权限：{added.join('、')}</div>}
          {!!removed.length && <div>移除权限：{removed.join('、')}</div>}
        </div>
      ))}
    </Flex>
  )
}

export default function AuditHistory({ members, catalog }: { members: Member[]; catalog: Permission[] }) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState<string>()
  const query = useInfiniteQuery({
    queryKey: ['iam', 'audit'],
    queryFn: ({ pageParam }) => getAudit(pageParam),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (items) => items.length < AUDIT_LIMIT ? undefined : items[items.length - 1].id,
  })
  const rows = useMemo(() => {
    const users = new Map(members.map((m) => [m.id, m.username]))
    const name = (id: number | null) => id === null ? '系统' : users.get(id) ?? `#${id}`
    const permissions = new Map(catalog.map((p) => [p.code, p]))
    return (query.data?.pages.flat() ?? []).map((entry) => {
      const actor = name(entry.actor_id)
      const target = /^(user:)?\d+$/.test(entry.target) ? name(Number(entry.target.replace('user:', ''))) : entry.target
      const changes = auditChanges(entry, permissions)
      const searchable = [
        actor, entry.target, target, entry.action, labels[entry.action], entry.reason, ...changes.details,
        ...[...changes.groups].flatMap(([feature, group]) => [feature, ...group.added, ...group.removed]),
      ].join(' ').toLowerCase()
      return { ...entry, actor, target, changes, searchable }
    })
  }, [members, catalog, query.data])
  if (query.isPending) return <LoadingState label="正在加载变更记录" />
  const needle = search.trim().toLowerCase()
  const items = rows.filter(row => (!category || auditCategory(row.action) === category) && row.searchable.includes(needle))
  return (
    <section className="ws-section-card ws-section-card--flush">
      <div className="ws-section-header">
        <Flex wrap gap={8} style={{ maxWidth: '100%' }}>
          <Input prefix={<SearchOutlined />} placeholder="搜索操作人、权限名称或编码" aria-label="搜索已加载的变更记录"
            allowClear style={{ width: 274, maxWidth: '100%' }} value={search} onChange={(e) => setSearch(e.target.value)} />
          <Select allowClear placeholder="全部类别" aria-label="变更类别" style={{ width: 132 }}
            value={category} onChange={setCategory}
            options={['角色变更', '成员授权', '账号管理', '报告分享', '凭据管理', '其他'].map(value => ({ value, label: value }))} />
        </Flex>
        <div className="ws-section-actions">
          <Typography.Text type="secondary" role="status">已加载 {rows.length} 条{(needle || category) && ` · 匹配 ${items.length} 条`}</Typography.Text>
          <Button disabled={query.isFetching} icon={<ReloadOutlined spin={query.isFetching} />}
            onClick={() => void query.refetch()}>刷新</Button>
        </div>
      </div>
      {query.isError && <Alert type="error" showIcon message={responseErrorText(query.error) || '变更记录读取失败，请重试'} />}
      {query.data && (
        <div className="ws-section-body">
          <Table
            rowKey="id" dataSource={items} size="small" pagination={false} scroll={{ x: 760 }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={needle || category ? '已加载的记录中暂无匹配项' : '暂无变更记录'} /> }}
            expandable={{ expandedRowRender: (entry) => <Changes {...entry.changes} /> }}
            columns={[
              { title: '变更时间（本地）', width: 178, render: (_, row) => auditTime(row.created_at) },
              { title: '操作人', width: 132, dataIndex: 'actor' },
              { title: '操作', width: 142, render: (_, row) => labels[row.action] ?? row.action },
              { title: '目标', width: 148, dataIndex: 'target' },
              { title: '变更原因', dataIndex: 'reason' },
            ]}
          />
          {query.hasNextPage && <Flex justify="center" style={{ padding: 12 }}>
            <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>加载更早记录</Button>
          </Flex>}
        </div>
      )}
    </section>
  )
}
