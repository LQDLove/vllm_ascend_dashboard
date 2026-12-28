import { Alert, Empty, Statistic, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { useQuery } from '@tanstack/react-query'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import { useChartPalette, chartTooltipStyle } from '../../utils/chartPalette'
import {
  getRunnerOverview,
  getRunnerTrend,
  type RunnerClusterHealth,
  type RunnerGroupSummary,
} from '../../services/runnerMonitoring'
import { CollectionNotice, formatDuration, HealthTag, TimeText } from './shared'

const { Text } = Typography

const tabularCell = () => ({ style: { fontVariantNumeric: 'tabular-nums' } })

const SummaryTable = ({
  title,
  data,
  nameLabel,
  onSelect,
  compact = false,
  showQueued = true,
}: {
  title: string
  data: RunnerGroupSummary[]
  nameLabel: string
  onSelect: (name: string) => void
  compact?: boolean
  showQueued?: boolean
}) => {
  const columns: ColumnsType<RunnerGroupSummary> = [
    { title: nameLabel, dataIndex: 'name', ellipsis: true },
    { title: '活跃', dataIndex: 'active', width: 68, align: 'right', onCell: tabularCell },
    { title: '运行', dataIndex: 'busy', width: 68, align: 'right', onCell: tabularCell },
    { title: '空闲', dataIndex: 'idle', width: 68, align: 'right', onCell: tabularCell },
    { title: '等待', dataIndex: 'pending', width: 68, align: 'right', onCell: tabularCell },
    ...(showQueued
      ? [{ title: '排队', dataIndex: 'queued_jobs' as const, width: 68, align: 'right' as const, onCell: tabularCell }]
      : []),
    {
      title: '忙碌率',
      dataIndex: 'utilization',
      width: 92,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => `${Number(value || 0).toFixed(1)}%`,
    },
  ]
  return (
    <section
      className={`ws-section-card ws-section-card--flush${compact ? ' ws-section-card--compact' : ''}`}
      style={{ height: '100%' }}
      aria-label={title}
    >
      <div className="ws-section-header">
        <div className="ws-section-header__copy">
          <h3 className="ws-section-title">{title}</h3>
        </div>
        <div className="ws-section-actions">
          <Text type="secondary" style={{ fontVariantNumeric: 'tabular-nums' }}>{data.length} 项</Text>
        </div>
      </div>
      <div className="ws-section-body">
        {data.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" style={{ padding: '20px 0' }} />
        ) : (
          <div className="ws-table-scroll" tabIndex={0} role="region" aria-label={title}>
            <Table<RunnerGroupSummary>
              rowKey="name"
              size="small"
              dataSource={data}
              columns={columns}
              pagination={false}
              scroll={{ x: 620 }}
              onRow={record => ({
                onClick: () => onSelect(record.name),
                style: { cursor: 'pointer' },
              })}
            />
          </div>
        )}
      </div>
    </section>
  )
}

const ClusterHealthPanel = ({ health }: { health: RunnerClusterHealth[] }) => {
  const columns: ColumnsType<RunnerClusterHealth> = [
    {
      title: '集群',
      dataIndex: 'cluster_name',
      ellipsis: true,
      render: (name: string) => <Text strong>{name}</Text>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 120,
      render: (status: string) => <HealthTag status={status} />,
    },
    {
      title: 'Runner',
      dataIndex: 'instance_count',
      width: 72,
      align: 'right',
      onCell: tabularCell,
    },
    {
      title: '最近成功',
      dataIndex: 'last_success_at',
      width: 120,
      render: value => <TimeText value={value} relative />,
    },
    {
      title: '耗时',
      dataIndex: 'duration_ms',
      width: 78,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => formatDuration(Math.round((value || 0) / 1000)),
    },
  ]
  return (
    <section
      className="ws-section-card ws-section-card--compact"
      style={{ height: '100%' }}
      aria-label="集群采集状态"
    >
      <div className="ws-section-header">
        <div className="ws-section-header__copy">
          <h2 className="ws-section-title">集群采集状态</h2>
        </div>
        <div className="ws-section-actions">
          <Text type="secondary">
            {health.filter(item => item.status === 'ok').length} / {health.length} 正常
          </Text>
        </div>
      </div>
      <div className="ws-section-body">
        {health.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无集群配置" style={{ padding: '24px 0' }} />
        ) : (
          <div className="ws-table-scroll" tabIndex={0} role="region" aria-label="集群采集状态">
            <Table<RunnerClusterHealth>
              rowKey="cluster_name"
              size="small"
              dataSource={health}
              columns={columns}
              pagination={false}
              scroll={{ x: 500 }}
            />
          </div>
        )}
      </div>
    </section>
  )
}

const RunnerTrendChart = ({ active }: { active: boolean }) => {
  const palette = useChartPalette()
  const { data, isLoading, isFetching } = useQuery({
    queryKey: ['runner-trend', 24],
    queryFn: () => getRunnerTrend(24),
    refetchInterval: active ? 60_000 : false,
  })
  const points = data?.points || []
  return (
    <section
      className="ws-section-card ws-section-card--compact"
      style={{ position: 'relative', height: '100%' }}
      aria-label="24 小时 Runner 趋势"
      aria-busy={isFetching}
    >
      {isFetching && !isLoading && <RefreshProgress label="正在刷新 Runner 趋势" />}
      <div className="ws-section-header">
        <div className="ws-section-header__copy">
          <h2 className="ws-section-title">24 小时 Runner 趋势</h2>
        </div>
        {points.length > 0 && (
          <div className="ws-section-actions">
            <Text type="secondary" style={{ fontVariantNumeric: 'tabular-nums' }}>
              {points.length} 个采样点
            </Text>
          </div>
        )}
      </div>
      <div className="ws-section-body">
        {isLoading ? (
          <LoadingState label="正在加载 Runner 趋势…" layout="section" />
        ) : points.length === 0 ? (
          <div className="ws-empty-state">
            <Empty description="暂无快照数据，系统每 5 分钟采集一次" />
          </div>
        ) : (
          <div className="ws-chart-stage">
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={points}>
                <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis
                  dataKey="captured_at"
                  tickFormatter={(value: string) => new Date(value).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
                  tick={{ fill: palette.textTertiary }}
                  axisLine={{ stroke: palette.axis }}
                  tickLine={false}
                />
                <YAxis yAxisId="left" allowDecimals={false} tick={{ fill: palette.textTertiary }} axisLine={{ stroke: palette.axis }} tickLine={false} />
                <YAxis yAxisId="right" orientation="right" domain={[0, 100]} unit="%" tick={{ fill: palette.textTertiary }} axisLine={{ stroke: palette.axis }} tickLine={false} />
                <RechartsTooltip
                  contentStyle={chartTooltipStyle(palette)}
                  labelFormatter={(value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })}
                />
                <Legend wrapperStyle={{ color: palette.textSecondary }} />
                <Line yAxisId="left" type="monotone" dataKey="busy" name="运行中" stroke={palette.brand} dot={false} />
                <Line yAxisId="left" type="monotone" dataKey="idle" name="空闲" stroke={palette.success} dot={false} />
                <Line yAxisId="left" type="monotone" dataKey="pending" name="等待调度" stroke={palette.warning} dot={false} />
                <Line yAxisId="left" type="monotone" dataKey="queued_jobs" name="排队 Job" stroke={palette.danger} dot={false} />
                <Line yAxisId="right" type="monotone" dataKey="utilization" name="忙碌率" stroke={palette.series[2]} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </section>
  )
}

export default function OverviewTab({
  active,
  onNavigate,
  onOpenCollection,
}: {
  active: boolean
  onNavigate: (tab: string, params?: Record<string, string>) => void
  onOpenCollection: () => void
}) {
  const { data, isLoading, isFetching, error } = useQuery({
    queryKey: ['runner-overview'],
    queryFn: getRunnerOverview,
    refetchInterval: active ? 20_000 : false,
  })
  const totals = data?.totals || {}

  if (error) {
    return <Alert type="error" showIcon message="Runner 总览加载失败" description={(error as Error).message} />
  }

  return (
    <div className="ws-stack" style={{ position: 'relative' }} aria-busy={isFetching}>
      {isFetching && !isLoading && <RefreshProgress label="正在刷新 Runner 总览" />}

      <section className="ws-kpi-band ws-kpi-band--cols-7" aria-label="Runner 运行总览指标">
        <Statistic title="活跃 Runner" loading={isLoading && !data} value={totals.active || 0} />
        <Statistic title="运行中" loading={isLoading && !data} value={totals.busy || 0} valueStyle={{ color: 'var(--info-text, var(--brand-text, var(--brand-700)))' }} />
        <Statistic title="空闲" loading={isLoading && !data} value={totals.idle || 0} valueStyle={{ color: 'var(--status-success)' }} />
        <Statistic title="等待调度" loading={isLoading && !data} value={totals.pending || 0} valueStyle={{ color: 'var(--status-warning)' }} />
        <Statistic title="排队 Job" loading={isLoading && !data} value={totals.queued_jobs || 0} valueStyle={{ color: totals.queued_jobs ? 'var(--status-warning)' : undefined }} />
        <Statistic title="离线" loading={isLoading && !data} value={totals.offline || 0} valueStyle={{ color: totals.offline ? 'var(--status-danger)' : undefined }} />
        <Statistic title="实时资源池" loading={isLoading && !data} value={totals.pools || 0} />
      </section>

      <CollectionNotice health={data?.cluster_health || []} onOpenCollection={onOpenCollection} />

      <section className="ws-bento-7-5" aria-label="Runner 趋势与采集状态">
        <RunnerTrendChart active={active} />
        <ClusterHealthPanel health={data?.cluster_health || []} />
      </section>

      <section className="ws-bento-2col" aria-label="集群与资源池分布">
        <SummaryTable
          title="按集群分布"
          data={data?.by_cluster || []}
          nameLabel="集群"
          showQueued={false}
          onSelect={name => onNavigate('instances', { cluster: name })}
        />
        <SummaryTable
          title="按资源池分布"
          data={data?.by_pool || []}
          nameLabel="资源池"
          onSelect={name => onNavigate('instances', { label: name })}
        />
      </section>

      <section className="ws-bento-2col" aria-label="忙碌与排队资源池">
        <SummaryTable
          title="最忙资源池"
          data={data?.top_busy_pools || []}
          nameLabel="资源池"
          compact
          onSelect={name => onNavigate('instances', { label: name })}
        />
        <SummaryTable
          title="排队最多资源池"
          data={data?.top_queue_pools || []}
          nameLabel="资源池"
          compact
          onSelect={name => onNavigate('jobs', { pool: name })}
        />
      </section>
    </div>
  )
}
