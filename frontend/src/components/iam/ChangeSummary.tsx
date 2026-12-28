import { useRef, useState } from 'react'
import { Button, Input, Segmented, Typography } from 'antd'
import { ArrowRightOutlined, DownOutlined, RightOutlined, SearchOutlined } from '@ant-design/icons'
import type { Permission, Preview } from '../../services/iam'
import { previewChanges, type Direction } from './previewChanges'
import './ChangeSummary.css'

interface Props {
  preview: Preview
  catalog: Permission[]
  automatic: ReadonlySet<string>
}

export default function ChangeSummary({ preview, catalog, automatic }: Props) {
  const [direction, setDirection] = useState<Direction>('all')
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState<string[]>([])
  const list = useRef<HTMLDivElement>(null)
  const added = preview.added.length
  const removed = preview.removed.length
  if (!added && !removed) {
    return <Typography.Text type="secondary">本次变更未新增或移除权限项。</Typography.Text>
  }

  const sections = previewChanges(catalog, preview, direction, query)
  function filter(next: Direction, text: string) {
    const root = list.current
    const drawer = root?.closest('.ant-drawer-body')
    if (root && drawer && root.getBoundingClientRect().top < drawer.getBoundingClientRect().top) {
      root.scrollIntoView({ block: 'start', behavior: 'instant' })
    }
    setDirection(next)
    setQuery(text)
    setCollapsed([])
  }
  function describe(item: { code: string; label: string }, plus: boolean) {
    if (!automatic.has(item.code)) return item.label
    return item.label + (plus ? '（自动补选）' : '（连带移除）')
  }
  return (
    <div ref={list} className="iam-diff">
      <div className="iam-diff-tools">
        <Segmented<Direction> value={direction} aria-label={`新增 ${added} 项 · 移除 ${removed} 项`}
          onChange={value => filter(value, query)}
          options={[
            { value: 'all', label: `全部 ${added + removed}` },
            { value: 'added', label: `新增 ${added}`, disabled: !added },
            { value: 'removed', label: `移除 ${removed}`, disabled: !removed },
          ]} />
        <Input allowClear prefix={<SearchOutlined />} value={query}
          aria-label="搜索页面、操作或权限编码" placeholder="搜索页面、操作或权限编码"
          onChange={event => filter(direction, event.target.value)} />
      </div>
      {!sections.length && (
        <div className="iam-diff-empty" role="status">
          没有匹配的权限变更
          <Button type="link" onClick={() => filter('all', '')}>
            重置筛选
          </Button>
        </div>
      )}
      {sections.map(section => {
        const closed = collapsed.includes(section.key)
        return (
          <section key={section.key} className="iam-diff-section">
            <button type="button" aria-expanded={!closed}
              onClick={() => setCollapsed(closed ? collapsed.filter(key => key !== section.key) : [...collapsed, section.key])}>
              {closed ? <RightOutlined /> : <DownOutlined />}
              <strong>{section.label}</strong>
              {section.added > 0 && <span className="iam-diff-plus">{`新增 ${section.added}`}</span>}
              {section.removed > 0 && <span className="iam-diff-minus">{`移除 ${section.removed}`}</span>}
            </button>
            {!closed && section.rows.map(row => (
              <div className="iam-diff-row" key={row.path}>
                <span className="iam-diff-page">{row.label}</span>
                <div className="iam-diff-items">
                  {row.transition && (
                    <div className="iam-diff-transition">
                      <span>{describe(row.transition.before, false)}</span>
                      <ArrowRightOutlined aria-label="调整为" />
                      <strong>{describe(row.transition.after, true)}</strong>
                    </div>
                  )}
                  {(['added', 'removed'] as const).map(kind => row[kind].length > 0 && (
                    <div key={kind} className="iam-diff-line">
                      <span className={kind === 'added' ? 'iam-diff-plus' : 'iam-diff-minus'}>
                        {kind === 'added' ? '新增' : '移除'}
                      </span>
                      <span>{row[kind].map(item => describe(item, kind === 'added')).join('、')}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </section>
        )
      })}
    </div>
  )
}
