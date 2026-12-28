import { Button, Flex, Grid, Table, Tag, Tooltip, Typography } from 'antd'
import type { Role } from '../../services/iam'
import { moduleCoverage, type PermissionPage } from './permissionGroups'

interface Props {
  roles: Role[]
  pages: PermissionPage[]
  ownRoles: string[]
  inspect: (role: Role, section?: string) => void
  showMembers: (code: string) => void
  edit: (role: Role, remove?: boolean) => void
}

export default function RoleTable({ roles, pages, ownRoles, inspect, showMembers, edit }: Props) {
  const { lg: wide } = Grid.useBreakpoint()
  const name = (role: Role) => (
    <Flex vertical style={{ overflowWrap: 'anywhere' }}>
      <Typography.Text strong>{role.name}</Typography.Text>
      <Typography.Text type="secondary">{role.code}</Typography.Text>
    </Flex>
  )
  const type = (role: Role) => role.builtin
    ? <Tag>{role.code === 'super_admin' ? '内置 · 固定' : '内置 · 可调整'}</Tag>
    : <Tag color="blue">自定义</Tag>
  const scope = (role: Role) => {
    const coverage = moduleCoverage(pages, new Set(role.permissions))
    return (
      <Flex vertical gap={5} className="iam-scope">
        <Flex wrap gap={6} align="center">
          <strong>{[...coverage.values()].reduce((n, s) => n + s.count, 0)} 个页面</strong>
          {[...coverage].map(([key, section]) => (
            <button type="button" key={key} onClick={() => inspect(role, key)}
              aria-label={role.name + ' · 查看' + section.name + '权限'}>
              {section.name} <b>{section.count}</b>
            </button>
          ))}
        </Flex>
        {!role.builtin && role.description && <Typography.Text type="secondary">{role.description}</Typography.Text>}
      </Flex>
    )
  }
  const permissions = (role: Role) => (
    <Button type="link" size="small" aria-label={'查看' + role.name + '的全部权限'}
      onClick={() => inspect(role)}>{role.permissions.length} 项{!wide && '权限'}</Button>
  )
  const members = (role: Role) => (
    <Button type="link" size="small" aria-label={'查看' + role.name + '的关联成员'}
      onClick={() => showMembers(role.code)}>{role.user_count} {wide ? '人' : '名成员'}</Button>
  )
  const actions = (role: Role) => {
    if (role.builtin) {
      return role.code === 'admin' || role.code === 'user'
        ? <Button type="link" size="small" aria-label={'调整授权 · ' + role.name} onClick={() => edit(role)}>调整授权</Button>
        : <Button type="link" size="small" onClick={() => inspect(role)}>查看权限</Button>
    }
    return (
      <Flex gap={6} wrap>
        <Tooltip title={ownRoles.includes(role.code) ? '不能修改与自己关联的角色' : undefined}>
          <Button size="small" disabled={ownRoles.includes(role.code)} onClick={() => edit(role)}>编辑</Button>
        </Tooltip>
        <Tooltip title={role.user_count ? '请先撤销该角色的所有成员授权' : undefined}>
          <Button size="small" danger disabled={role.user_count > 0} onClick={() => edit(role, true)}>删除</Button>
        </Tooltip>
      </Flex>
    )
  }

  return (
    <Table<Role> size="small" rowKey="code" dataSource={roles} showHeader={!!wide}
      pagination={{ defaultPageSize: 15, hideOnSinglePage: true, showSizeChanger: false }}
      columns={wide ? [
        { title: '角色', width: 150, render: (_, role) => name(role) },
        { title: '类型', width: 116, render: (_, role) => type(role) },
        { title: '授权范围', render: (_, role) => scope(role) },
        { title: '权限项', width: 90, render: (_, role) => permissions(role) },
        { title: '关联成员', width: 96, render: (_, role) => members(role) },
        { title: '操作', width: 132, render: (_, role) => actions(role) },
      ] : [
        { key: 'role', render: (_, role) => (
          <Flex vertical gap={6} style={{ padding: 6 }}>
            <Flex align="center" justify="space-between" gap={8}>{name(role)}{type(role)}</Flex>
            {scope(role)}
            <Flex wrap gap={6} align="center" justify="space-between">
              <Flex wrap>{permissions(role)}{members(role)}</Flex>
              {actions(role)}
            </Flex>
          </Flex>
        ) },
      ]}
    />
  )
}
