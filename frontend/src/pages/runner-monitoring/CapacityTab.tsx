import { Alert, Button, Statistic, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import { getRunnerCapacity, type RunnerCapacityItem } from '../../services/runnerMonitoring'
import { RunnerLink } from './shared'

const { Text } = Typography
const tabularCell = () => ({ style: { fontVariantNumeric: 'tabular-nums' } })

const severityMeta: Record<string, { color: string; label: string }> = {
  critical: { color: 'red', label: '严重' },
  warning: { color: 'orange', label: '警告' },
  info: { color: 'blue', label: '提示' },
  ok: { color: 'green', label: '正常' },
}

export default function CapacityTab({ active }: { active: boolean }) {
  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ['runner-capacity'],
    queryFn: getRunnerCapacity,
    refetchInterval: active ? 60_000 : false,
  })
  const totals = data?.totals || {}
  const items = data?.items || []

  const columns: ColumnsType<RunnerCapacityItem> = [
    {
      title: '仓库',
      dataIndex: 'repository',
      width: 260,
      ellipsis: true,
      render: value => <RunnerLink repository={value} />,
    },
    {
      title: '配置参考',
      dataIndex: 'configured_runners',
      width: 88,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => value || '—',
    },
    { title: '活跃', dataIndex: 'active', width: 70, align: 'right', onCell: tabularCell },
    { title: '运行', dataIndex: 'busy', width: 70, align: 'right', onCell: tabularCell },
    { title: '空闲', dataIndex: 'idle', width: 70, align: 'right', onCell: tabularCell },
    { title: '等待调度', dataIndex: 'pending', width: 88, align: 'right', onCell: tabularCell },
    { title: '排队 Job', dataIndex: 'queued_jobs', width: 88, align: 'right', onCell: tabularCell },
    {
      title: '忙碌率',
      dataIndex: 'utilization',
      width: 90,
      align: 'right',
      onCell: tabularCell,
      render: (value: number) => `${Number(value || 0).toFixed(1)}%`,
    },
    {
      title: '级别',
      dataIndex: 'severity',
      width: 80,
      render: (value: string) => {
        const meta = severityMeta[value] || severityMeta.ok
        return <Tag color={meta.color}>{meta.label}</Tag>
      },
    },
    { title: '建议', dataIndex: 'recommendation', ellipsis: true },
  ]

  return (
    <div className="ws-stack">
      <section className="ws-kpi-band ws-kpi-band--cols-5" aria-label="容量分析统计">
        <Statistic title="仓库总数" loading={isLoading && !data} value={totals.total || 0} />
        <Statistic title="严重" loading={isLoading && !data} value={totals.critical || 0} valueStyle={{ color: 'var(--status-danger)' }} />
        <Statistic title="警告" loading={isLoading && !data} value={totals.warning || 0} valueStyle={{ color: 'var(--status-warning)' }} />
        <Statistic title="提示" loading={isLoading && !data} value={totals.info || 0} />
        <Statistic title="正常" loading={isLoading && !data} value={totals.ok || 0} valueStyle={{ color: 'var(--status-success)' }} />
      </section>
      {error ? (
        <Alert type="error" showIcon message="容量分析加载失败" description={(error as Error).message} />
      ) : (
        <section
          className="ws-section-card ws-section-card--flush"
          style={{ position: 'relative' }}
          aria-label="容量建议列表"
          aria-busy={isFetching}
        >
          {isFetching && !isLoading && <RefreshProgress label="正在刷新容量分析" />}
          <div className="ws-section-header">
            <div className="ws-section-header__copy">
              <h2 className="ws-section-title">容量建议</h2>
            </div>
            <div className="ws-section-actions">
              <Text type="secondary">按仓库关联实时 Runner 与排队 Job</Text>
              <Button icon={<ReloadOutlined />} loading={isFetching} onClick={() => refetch()}>刷新</Button>
            </div>
          </div>
          <div className="ws-section-body">
            {isLoading && !data ? (
              <LoadingState layout="section" label="正在加载容量分析…" />
            ) : (
              <div className="ws-table-scroll" tabIndex={0} role="region" aria-label="容量建议数据表">
                <Table<RunnerCapacityItem>
                  rowKey="repository"
                  size="small"
                  dataSource={items}
                  columns={columns}
                  scroll={items.length > 0 ? { x: 1200 } : undefined}
                  pagination={{ pageSize: 20, showSizeChanger: true, style: { paddingInline: 16, marginBlock: 12 } }}
                  locale={{ emptyText: '暂无容量建议' }}
                />
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  )
}
