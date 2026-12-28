import { useState } from 'react'
import { Checkbox, Empty, Flex, Input, Segmented, Select, Tag, Typography } from 'antd'
import { SearchOutlined } from '@ant-design/icons'
import menuPermissions from '../../permissions.json'
import communityPages from '../../communityPages.json'
import type { Permission } from '../../services/iam'
import { canDelegate, changeSelection } from './selection'

const pages = new Map(Object.entries(menuPermissions).map(([path, code]) => [code, path]))
const summaries = new Set<string>()
for (const [path, { permission }] of Object.entries(communityPages)) {
  pages.set(permission, path)
  summaries.add(permission)
}

interface Props {
  catalog: Permission[]
  baseRole?: string
  value?: string[]
  onChange?: (codes: string[]) => void
  sources?: Map<string, string[]>
  id?: string
}

export default function PermissionList({ catalog, baseRole, value = [], onChange, sources, id }: Props) {
  const [section, setSection] = useState('pages')
  const pagesOnly = !!baseRole && section === 'pages'
  const [search, setSearch] = useState('')
  const [feature, setFeature] = useState<string>()
  const [onlySelected, setOnlySelected] = useState(false)
  const names = new Map(catalog.map((item) => [item.code, item.name]))
  const selected = new Set(value)
  const eligible = catalog.filter((item) => onChange ? canDelegate(item, baseRole) : selected.has(item.code))
  const available = baseRole ? eligible.filter((item) => pages.has(item.code) === pagesOnly) : eligible
  const selectedPages = value.filter((code) => pages.has(code))
  const pageCount = new Set(selectedPages.map((code) => pages.get(code))).size
  const selectedCount = available.filter((item) => selected.has(item.code)).length
  const needle = search.trim().toLowerCase()
  const groups = new Map<string, Permission[]>()
  for (const item of available) {
    if (feature && feature !== item.feature) continue
    if (onlySelected && !selected.has(item.code)) continue
    if (needle && ![item.name, item.code, item.feature].some((text) => text.toLowerCase().includes(needle))) continue
    if (!groups.has(item.feature)) groups.set(item.feature, [])
    groups.get(item.feature)?.push(item)
  }

  return (
    <div className="ws-stack ws-stack--sm">
      {baseRole && (
        <Segmented block aria-label="授权类型" value={section} onChange={(key) => {
          setSection(key)
          setSearch('')
          setFeature(undefined)
          setOnlySelected(false)
        }} options={[
          { value: 'pages', label: `页面（已选 ${pageCount}）` },
          { value: 'actions', label: `操作（已选 ${value.length - selectedPages.length}）` },
        ]} />
      )}
      <Flex wrap gap={8} align="center">
        <Input
          id={id}
          prefix={<SearchOutlined />}
          placeholder={pagesOnly ? '搜索页面名称或编码' : '搜索功能、权限名称或编码'}
          aria-label="搜索权限"
          style={{ flex: '1 1 220px' }}
          allowClear
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {!pagesOnly && <Select
          style={{ flex: '1 1 170px' }}
          allowClear
          showSearch
          aria-label="按功能筛选权限"
          placeholder="全部功能"
          value={feature}
          onChange={setFeature}
          options={Array.from(new Set(available.map((p) => p.feature)), (key) => ({ value: key, label: key }))}
        />}
        {onChange && (
          <Checkbox checked={onlySelected} onChange={(event) => setOnlySelected(event.target.checked)}>
            只看已选（{selectedCount}）
          </Checkbox>
        )}
      </Flex>
      {onChange && (
        <Typography.Text type="secondary">
          {pagesOnly ? '社区只读仅展示摘要。同时拥有完整查看时，以完整页面为准。取消页面会同时移除依赖它的操作。' :
            '勾选操作会补选依赖的页面和权限；取消依赖会同步移除相关操作。'}
        </Typography.Text>
      )}
      <div key={section} style={{ maxHeight: onChange ? '36dvh' : '60dvh', overflow: 'auto', overflowWrap: 'anywhere' }}
        tabIndex={0} aria-label="权限清单" role="region">
        {groups.size === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={available.length ? '没有符合条件的权限' : '暂无业务权限'} />}
        {[...groups].map(([label, entries]) => (
          <section key={label} aria-label={label} style={{ paddingBlock: 8, borderTop: '1px solid var(--border-subtle)' }}>
            {!pagesOnly && <Typography.Text strong>{label}</Typography.Text>}
            {entries.map((item) => {
              const source = sources?.get(item.code)
              const content = (
                <Flex vertical gap={2}>
                  <Flex wrap gap={6} align="center">
                    <span>{pagesOnly ? item.feature : item.name}</span>
                    {pagesOnly && summaries.has(item.code) && <Tag color="blue">社区只读</Tag>}
                    {pagesOnly && (pages.get(item.code) ?? '') in communityPages && !summaries.has(item.code) && <Tag>完整查看</Tag>}
                    {onChange && item.level === 'D' && !summaries.has(item.code) && <Tag color="gold">单独授权</Tag>}
                    {onChange && item.level === 'M' && <Tag color="blue">运维</Tag>}
                    {!pagesOnly && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{item.code}</Typography.Text>}
                  </Flex>
                  <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                    {item.description}
                    {!!item.requires.length && ` · 依赖：${item.requires.map((c) => names.get(c) ?? c).join('、')}`}
                  </Typography.Text>
                  {!!source?.length && <Typography.Text>来源：{source.join('、')}</Typography.Text>}
                </Flex>
              )
              return (
                <div key={item.code} style={{ paddingBlock: pagesOnly ? 0 : 6 }}>
                  {onChange ? (
                    <Checkbox
                      checked={selected.has(item.code)}
                      onChange={(event) => onChange(changeSelection(catalog, value, item.code, event.target.checked, baseRole))}
                    >
                      {content}
                    </Checkbox>
                  ) : content}
                </div>
              )
            })}
          </section>
        ))}
      </div>
    </div>
  )
}
