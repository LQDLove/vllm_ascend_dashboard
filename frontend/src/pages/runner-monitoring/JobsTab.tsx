import { useState } from 'react'
import { Alert, Button, Empty, Input, Select, Space, Statistic, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import {
  listRunnerJobFeed,
  type RunnerJob,
  type RunnerJobFilters,
} from '../../services/runnerMonitoring'
import { formatDuration, formatTime, JobStatusTag, RunnerLink, TimeText } from './shared'

const { Text } = Typography

const SingleLineText = ({
  text,
  strong = false,
  secondary = false,
}: {
  text: string
  strong?: boolean
  secondary?: boolean
}) => (
  <Tooltip title={text}>
    <Text
      strong={strong}
      type={secondary ? 'secondary' : undefined}
      style={{
        display: 'block',
        maxWidth: '100%',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
      }}
    >
      {text}
    </Text>
  </Tooltip>
)

const statusOptions = [
  { value: 'queued', label: '排队中' },
  { value: 'in_progress', label: '运行中' },
  { value: 'completed', label: '已完成' },
  { value: 'all', label: '全部活跃状态' },
]

export default function JobsTab({
  active,
  initialFilters,
}: {
  active: boolean
  initialFilters: RunnerJobFilters
}) {
  const [filters, setFilters] = useState<RunnerJobFilters>({
    status: initialFilters.status || 'queued',
    repository: initialFilters.repository,
    pool: initialFilters.pool,
    limit: 200,
  })
  const [repoInput, setRepoInput] = useState(initialFilters.repository || '')
  const [poolInput, setPoolInput] = useState(initialFilters.pool || '')

  const { data = [], isLoading, isFetching, isPlaceholderData, error, refetch } = useQuery({
    queryKey: ['runner-jobs-feed', filters],
    queryFn: () => listRunnerJobFeed(filters),
    refetchInterval: active && filters.status !== 'completed' ? 20_000 : false,
    placeholderData: keepPreviousData,
  })
  const queuedCount = data.filter(job => job.status === 'queued' || job.status === 'waiting' || job.status === 'pending').length
  const runningCount = data.filter(job => job.status === 'in_progress').length

  const updateFilter = (key: keyof RunnerJobFilters, value?: string) => {
    setFilters(prev => ({ ...prev, [key]: value || undefined }))
  }

  const columns: ColumnsType<RunnerJob> = [
    {
      title: '仓库 / Job',
      key: 'job',
      width: 360,
      render: (_, record) => (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0, width: '100%' }}>
          <RunnerLink repository={record.repository} />
          <SingleLineText text={record.job_name || record.workflow_name || '-'} strong />
          {record.workflow_name && record.workflow_name !== record.job_name && (
            <SingleLineText text={record.workflow_name} secondary />
          )}
          {record.hardware && <Tag bordered={false}>{record.hardware}</Tag>}
        </div>
      ),
    },
    {
      title: 'Runs-on 标签',
      dataIndex: 'runner_labels',
      width: 250,
      render: (labels: string[]) => (
        <Space wrap size={2}>
          {(labels || []).slice(0, 4).map(label => <Tag key={label}>{label}</Tag>)}
          {(labels || []).length > 4 && (
            <Tooltip title={(labels || []).join('\n')}>
              <Tag>+{(labels || []).length - 4}</Tag>
            </Tooltip>
          )}
          {!(labels || []).length && <Text type="secondary">-</Text>}
        </Space>
      ),
    },
    {
      title: '可路由到',
      key: 'targets',
      width: 210,
      render: (_, record) => (
        <Space direction="vertical" size={2}>
          <Space wrap size={2}>
            {(record.target_clusters || []).map(cluster => <Tag key={cluster} color="blue">{cluster}</Tag>)}
            {!(record.target_clusters || []).length && <Text type="secondary">未匹配到台账路由</Text>}
          </Space>
          {(record.chip_types || []).length > 0 && (
            <Text type="secondary">{(record.chip_types || []).join(' / ')}</Text>
          )}
        </Space>
      ),
    },
    {
      title: '资源池',
      dataIndex: 'pool',
      width: 190,
      ellipsis: true,
      render: (value: string | null) => value || '-',
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (value: string | null) => <JobStatusTag status={value} />,
    },
    {
      title: '等待 / 开始时间',
      key: 'waiting',
      width: 160,
      render: (_, record) => {
        if (record.status === 'queued' || record.status === 'waiting' || record.status === 'pending') {
          return (
            <Text style={{ color: 'var(--status-warning)', fontVariantNumeric: 'tabular-nums' }}>
              已等待 {formatDuration(record.waiting_seconds)}
            </Text>
          )
        }
        return (
          <Space direction="vertical" size={0}>
            <TimeText value={record.started_at} relative />
            {record.duration_seconds !== null && record.duration_seconds !== undefined && (
              <Text type="secondary" style={{ fontVariantNumeric: 'tabular-nums' }}>
                耗时 {formatDuration(record.duration_seconds)}
              </Text>
            )}
          </Space>
        )
      },
    },
    {
      title: '操作',
      width: 140,
      fixed: 'right',
      render: (_, record) => (
        <Space size={8}>
          {record.detail_url && <Link to={record.detail_url}>看板详情</Link>}
          {record.job_url && <a href={record.job_url} target="_blank" rel="noreferrer">GitHub</a>}
        </Space>
      ),
    },
  ]

  return (
    <div className="ws-stack">
      <section className="ws-kpi-band ws-kpi-band--cols-3" aria-label="队列概况">
        <Statistic title="当前列表排队" loading={isLoading && !data.length} value={queuedCount} valueStyle={{ color: queuedCount ? 'var(--status-warning)' : undefined }} />
        <Statistic title="当前列表运行中" loading={isLoading && !data.length} value={runningCount} />
        <Statistic title="最近刷新" loading={isLoading && !data.length} value={formatTime(new Date().toISOString())} valueStyle={{ fontSize: 14 }} />
      </section>

      <section className="ws-command-bar ws-command-bar--subtle" aria-label="队列与任务筛选">
        <div className="ws-command-bar__start">
          <Select
            style={{ width: 150 }}
            value={filters.status}
            onChange={value => updateFilter('status', value)}
            options={statusOptions}
          />
          <Input.Search
            allowClear
            placeholder="仓库"
            style={{ width: 230 }}
            value={repoInput}
            onChange={event => {
              setRepoInput(event.target.value)
              if (!event.target.value.trim()) updateFilter('repository')
            }}
            onSearch={value => {
              setRepoInput(value.trim())
              updateFilter('repository', value.trim())
            }}
          />
          <Input.Search
            allowClear
            placeholder="资源池"
            style={{ width: 190 }}
            value={poolInput}
            onChange={event => {
              setPoolInput(event.target.value)
              if (!event.target.value.trim()) updateFilter('pool')
            }}
            onSearch={value => {
              setPoolInput(value.trim())
              updateFilter('pool', value.trim())
            }}
          />
          {(filters.status !== 'queued' || filters.repository || filters.pool) && (
            <Button
              onClick={() => {
                setRepoInput('')
                setPoolInput('')
                setFilters({ status: 'queued', limit: 200 })
              }}
            >
              重置筛选
            </Button>
          )}
        </div>
        <div className="ws-command-bar__end">
          <Text type="secondary">当前返回 {data.length} 条</Text>
          <Button icon={<ReloadOutlined />} loading={isFetching} onClick={() => refetch()}>刷新</Button>
        </div>
      </section>

      <section
        className="ws-section-card ws-section-card--flush"
        style={{ position: 'relative' }}
        aria-label="队列与任务列表"
        aria-busy={isFetching}
      >
        {isFetching && !isLoading && <RefreshProgress label="正在刷新任务队列" />}
        <div className="ws-section-header">
          <div className="ws-section-header__copy">
            <h2 className="ws-section-title">队列与任务</h2>
          </div>
          <div className="ws-section-actions">
            <Text type="secondary">等待时间按任务进入 GitHub 队列的时刻计算</Text>
          </div>
        </div>
        <div className="ws-section-body">
          {error ? (
            <div style={{ padding: 16 }}>
              <Alert type="error" showIcon message="任务数据加载失败" description={(error as Error).message} />
            </div>
          ) : isLoading && data.length === 0 ? (
            <LoadingState layout="section" label="正在加载任务队列…" />
          ) : (
            <div className={`ws-table-scroll${isPlaceholderData ? ' ws-stale' : ''}`} tabIndex={0} role="region" aria-label="队列与任务数据表">
              <Table<RunnerJob>
                rowKey="job_id"
                size="small"
                dataSource={data}
                columns={columns}
                scroll={data.length > 0 ? { x: 1380 } : undefined}
                pagination={{ pageSize: 20, showSizeChanger: true, style: { paddingInline: 16, marginBlock: 12 } }}
                locale={{
                  emptyText: (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={filters.status === 'queued' ? '当前没有排队的 NPU Job' : '当前筛选条件下没有任务'}
                    />
                  ),
                }}
              />
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
