import { useState } from 'react'
import { Alert, Button, Empty, Input, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import {
  getRunnerPools,
  type RunnerRepositoryPool,
  type RunnerScaleSetSummary,
} from '../../services/runnerMonitoring'
import { formatTime, RunnerLink } from './shared'

const { Text } = Typography
const tabularCell = () => ({ style: { fontVariantNumeric: 'tabular-nums' } })

const ScaleSetTable = ({ scaleSets }: { scaleSets: RunnerScaleSetSummary[] }) => {
  const columns: ColumnsType<RunnerScaleSetSummary> = [
    {
      title: '集群 / 命名空间',
      key: 'placement',
      width: 220,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Text strong>{record.cluster_name}</Text>
          <Text type="secondary">{record.namespace || '-'}</Text>
        </Space>
      ),
    },
    {
      title: 'Scale Set / Runs-on 标签',
      key: 'labels',
      width: 360,
      render: (_, record) => (
        <Space direction="vertical" size={2}>
          <Text>{record.pool_name}</Text>
          <Space wrap size={2}>
            {record.labels.slice(0, 3).map(label => <Tag key={label}>{label}</Tag>)}
            {record.labels.length > 3 && (
              <Tooltip title={record.labels.join('\n')}>
                <Tag>+{record.labels.length - 3}</Tag>
              </Tooltip>
            )}
            {record.labels.length === 0 && <Text type="secondary">未采集到标签</Text>}
          </Space>
        </Space>
      ),
    },
    {
      title: '容量范围',
      key: 'capacity',
      width: 100,
      align: 'right',
      onCell: tabularCell,
      render: (_, record) => `${record.min_runners} - ${record.max_runners}`,
    },
    {
      title: '当前',
      key: 'current',
      width: 120,
      align: 'right',
      onCell: tabularCell,
      render: (_, record) => `${record.active} / ${record.total}`,
    },
    {
      title: '运行 / 空闲 / 等待',
      key: 'states',
      width: 150,
      align: 'right',
      onCell: tabularCell,
      render: (_, record) => `${record.busy} / ${record.idle} / ${record.pending}`,
    },
    {
      title: 'Phase',
      dataIndex: 'phase',
      width: 100,
      render: (value: string | null) => <Tag color={value === 'running' ? 'green' : value === 'outdated' ? 'red' : 'gold'}>{value || '-'}</Tag>,
    },
    {
      title: '忙碌率',
      dataIndex: 'utilization',
      width: 90,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => `${Number(value || 0).toFixed(1)}%`,
    },
  ]
  return (
    <Table<RunnerScaleSetSummary>
      rowKey="pool_id"
      size="small"
      dataSource={scaleSets}
      columns={columns}
      pagination={false}
      scroll={{ x: 1140 }}
    />
  )
}

export default function PoolsTab({
  active,
  onNavigate,
}: {
  active: boolean
  onNavigate: (tab: string, params?: Record<string, string>) => void
}) {
  const [keyword, setKeyword] = useState('')
  const { data, isLoading, isFetching, isPlaceholderData, error, refetch } = useQuery({
    queryKey: ['runner-pools'],
    queryFn: getRunnerPools,
    refetchInterval: active ? 30_000 : false,
    placeholderData: keepPreviousData,
  })
  const pools = (data?.pools || []).filter(pool => {
    if (!keyword) return true
    const needle = keyword.toLowerCase()
    return (
      pool.repository.toLowerCase().includes(needle)
      || pool.target_clusters.some(cluster => cluster.toLowerCase().includes(needle))
      || pool.chip_types.some(chip => chip.toLowerCase().includes(needle))
      || pool.scale_sets.some(scaleSet => scaleSet.pool_name.toLowerCase().includes(needle))
    )
  })
  const columns: ColumnsType<RunnerRepositoryPool> = [
    {
      title: '仓库',
      dataIndex: 'repository',
      width: 250,
      ellipsis: true,
      render: (repository: string, record) => (
        <Space direction="vertical" size={0}>
          <RunnerLink repository={repository} />
          <Text type="secondary">
            {record.scale_sets.length} 个实时 Scale Set
            {record.routes ? ` · ${record.routes} 条台账路由` : ''}
          </Text>
        </Space>
      ),
    },
    {
      title: '配置范围',
      key: 'configured',
      width: 120,
      align: 'right',
      onCell: tabularCell,
      render: (_, record) => (
        <Tooltip title="来自实时 AutoscalingRunnerSet 的 minRunners / maxRunners；未发现实时 Scale Set 时显示 0 - 0">
          <span>
            {record.scale_sets.length ? `${record.configured_min} - ${record.configured_runners}` : '—'}
          </span>
        </Tooltip>
      ),
    },
    { title: '活跃', dataIndex: 'active', width: 72, align: 'right', onCell: tabularCell },
    { title: '运行', dataIndex: 'busy', width: 72, align: 'right', onCell: tabularCell },
    { title: '空闲', dataIndex: 'idle', width: 72, align: 'right', onCell: tabularCell },
    { title: '等待', dataIndex: 'pending', width: 72, align: 'right', onCell: tabularCell },
    {
      title: '排队 Job',
      dataIndex: 'queued_jobs',
      width: 86,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => value ? <Text style={{ color: 'var(--status-warning)' }}>{value}</Text> : 0,
    },
    {
      title: '忙碌率',
      dataIndex: 'utilization',
      width: 90,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => `${Number(value || 0).toFixed(1)}%`,
    },
    {
      title: '目标集群',
      dataIndex: 'target_clusters',
      width: 260,
      render: (clusters: string[]) => (
        <Space wrap size={2}>
          {(clusters || []).map(cluster => <Tag key={cluster} color="blue">{cluster}</Tag>)}
          {!(clusters || []).length && <Text type="secondary">-</Text>}
        </Space>
      ),
    },
    {
      title: '芯片',
      dataIndex: 'chip_types',
      width: 160,
      render: (chips: string[]) => (
        <Space wrap size={2}>
          {(chips || []).map(chip => <Tag key={chip}>{chip}</Tag>)}
          {!(chips || []).length && <Text type="secondary">-</Text>}
        </Space>
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      fixed: 'right',
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => onNavigate('instances', { repository: record.repository })}>
          查看实例
        </Button>
      ),
    },
  ]

  return (
    <div className="ws-stack">
      {data?.errors && data.errors.length > 0 && (
        <Alert
          type="info"
          showIcon
          message={`${data.errors.length} 个集群本次未实时更新`}
          description="页面保留最近一次成功采集的数据；实时状态与最近成功时间请在「采集状态」中查看。"
        />
      )}

      <section className="ws-command-bar ws-command-bar--subtle" aria-label="仓库资源池筛选">
        <div className="ws-command-bar__start">
          <Input.Search
            allowClear
            placeholder="按仓库、集群、芯片或 Scale Set 过滤"
            style={{ width: 340 }}
            value={keyword}
            onChange={event => setKeyword(event.target.value)}
            onSearch={value => setKeyword(value.trim())}
          />
          {keyword && <Button onClick={() => setKeyword('')}>重置筛选</Button>}
        </div>
        <div className="ws-command-bar__end">
          <Text type="secondary">共 {pools.length} 个仓库资源池</Text>
          <span className="ws-command-bar__divider" aria-hidden="true" />
          <Button icon={<ReloadOutlined />} loading={isFetching} onClick={() => refetch()}>刷新</Button>
        </div>
      </section>

      <section
        className="ws-section-card ws-section-card--flush"
        style={{ position: 'relative' }}
        aria-label="仓库资源池列表"
        aria-busy={isFetching}
      >
        {isFetching && !isLoading && <RefreshProgress label="正在刷新仓库资源池" />}
        <div className="ws-section-header">
          <div className="ws-section-header__copy">
            <h2 className="ws-section-title">仓库资源池</h2>
          </div>
          <div className="ws-section-actions">
            {data?.generated_at && <Text type="secondary">采集于 {formatTime(data.generated_at)}</Text>}
          </div>
        </div>
        <div className="ws-section-body">
          {error ? (
            <div style={{ padding: 16 }}>
              <Alert type="error" showIcon message="资源池加载失败" description={(error as Error).message} />
            </div>
          ) : isLoading && !data ? (
            <LoadingState layout="section" label="正在加载仓库资源池…" />
          ) : (
            <div className={`ws-table-scroll${isPlaceholderData ? ' ws-stale' : ''}`} tabIndex={0} role="region" aria-label="仓库资源池数据表">
              <Table<RunnerRepositoryPool>
                rowKey="repository"
                size="small"
                dataSource={pools}
                columns={columns}
                scroll={pools.length > 0 ? { x: 1450 } : undefined}
                expandable={{
                  expandRowByClick: false,
                  expandedRowRender: record => record.scale_sets.length
                    ? <ScaleSetTable scaleSets={record.scale_sets} />
                    : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该仓库在台账中存在路由，但未发现实时 AutoscalingRunnerSet" />,
                  rowExpandable: record => record.routes > 0 || record.scale_sets.length > 0,
                }}
                pagination={{ pageSize: 20, showSizeChanger: true, style: { paddingInline: 16, marginBlock: 12 } }}
                locale={{ emptyText: '暂无匹配的资源池' }}
                onRow={record => ({
                  onClick: event => {
                    if ((event.target as HTMLElement).closest('a,button')) return
                    onNavigate('instances', { repository: record.repository })
                  },
                  style: { cursor: 'pointer' },
                })}
              />
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
