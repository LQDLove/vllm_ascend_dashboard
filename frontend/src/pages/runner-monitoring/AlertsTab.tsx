import { Alert, Button, Empty, Space, Statistic, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import { getRunnerAlerts, type RunnerAlert } from '../../services/runnerMonitoring'
import { TimeText } from './shared'

const { Text } = Typography
const tabularCell = () => ({ style: { fontVariantNumeric: 'tabular-nums' } })

const severityMeta: Record<string, { color: string; label: string }> = {
  critical: { color: 'red', label: '严重' },
  warning: { color: 'orange', label: '警告' },
  info: { color: 'blue', label: '提示' },
}

const scopeText = (record: RunnerAlert) => record.cluster_name || record.repository || record.pool || '-'

export default function AlertsTab({ active }: { active: boolean }) {
  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ['runner-alerts'],
    queryFn: getRunnerAlerts,
    refetchInterval: active ? 30_000 : false,
  })
  const totals = data?.totals || {}
  const alerts = data?.alerts || []

  const columns: ColumnsType<RunnerAlert> = [
    {
      title: '级别',
      dataIndex: 'severity',
      width: 80,
      render: (value: string) => {
        const meta = severityMeta[value] || severityMeta.info
        return <Tag color={meta.color}>{meta.label}</Tag>
      },
    },
    {
      title: '异常',
      dataIndex: 'title',
      width: 270,
      ellipsis: true,
    },
    {
      title: '详情',
      dataIndex: 'detail',
      ellipsis: true,
      render: (value: string, record) => (
        <Space direction="vertical" size={1}>
          <Text>{value}</Text>
          {record.last_success_at && (
            <Text type="secondary">最近成功采集：<TimeText value={record.last_success_at} /></Text>
          )}
        </Space>
      ),
    },
    {
      title: '范围',
      key: 'scope',
      width: 170,
      ellipsis: true,
      render: (_, record) => scopeText(record),
    },
    { title: '数量', dataIndex: 'count', width: 70, align: 'right', onCell: tabularCell },
    {
      title: '操作',
      width: 90,
      render: (_, record) => record.action_url ? <Link to={record.action_url}>查看</Link> : '-',
    },
  ]

  return (
    <div className="ws-stack">
      <section className="ws-kpi-band ws-kpi-band--cols-4" aria-label="异常告警统计">
        <Statistic title="异常总数" loading={isLoading} value={totals.total || 0} />
        <Statistic title="严重" loading={isLoading} value={totals.critical || 0} valueStyle={{ color: 'var(--status-danger)' }} />
        <Statistic title="警告" loading={isLoading} value={totals.warning || 0} valueStyle={{ color: 'var(--status-warning)' }} />
        <Statistic title="提示" loading={isLoading} value={totals.info || 0} />
      </section>
      {error ? (
        <Alert type="error" showIcon message="告警加载失败" description={(error as Error).message} />
      ) : (
        <section
          className="ws-section-card ws-section-card--flush"
          style={{ position: 'relative' }}
          aria-label="实时异常列表"
          aria-busy={isFetching}
        >
          {isFetching && !isLoading && <RefreshProgress label="正在刷新实时异常" />}
          <div className="ws-section-header">
            <div className="ws-section-header__copy">
              <h2 className="ws-section-title">实时异常</h2>
            </div>
            <div className="ws-section-actions">
              <Text type="secondary">共 {alerts.length} 条</Text>
              <Button icon={<ReloadOutlined />} loading={isFetching} onClick={() => refetch()}>刷新</Button>
            </div>
          </div>
          <div className="ws-section-body">
            {isLoading && !data ? (
              <LoadingState layout="section" label="正在加载实时异常…" />
            ) : (
              <div className="ws-table-scroll" tabIndex={0} role="region" aria-label="实时异常数据表">
                <Table<RunnerAlert>
                  rowKey="id"
                  size="small"
                  dataSource={alerts}
                  columns={columns}
                  scroll={alerts.length > 0 ? { x: 1000 } : undefined}
                  pagination={{ pageSize: 20, showSizeChanger: true, style: { paddingInline: 16, marginBlock: 12 } }}
                  locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前没有异常" /> }}
                />
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  )
}
