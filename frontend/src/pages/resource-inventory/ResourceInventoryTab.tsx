import { useEffect, useState, type ReactNode } from 'react'
import {
  Alert,
  Button,
  Descriptions,
  Drawer,
  Empty,
  Input,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { LoadingState, RefreshProgress } from '../../components/LoadingFeedback'
import {
  ClusterInventoryCluster,
  ClusterInventoryLive,
  ClusterInventoryMatrixColumn,
  ClusterInventoryMatrixRow,
  ClusterInventoryResponse,
  ClusterInventoryRoute,
  getClusterInventory,
  getClusterInventoryRoutes,
} from '../../services/resourceDashboard'

const { Text } = Typography

const FAMILY_ORDER = ['A2', 'A3', 'A5', '310P'] as const
const DOC_CLUSTER_URL = 'https://ascend-gha-runners.github.io/docs/Cluster/'
const DOC_RESOURCES_URL = 'https://ascend-gha-runners.github.io/docs/cluster-resources/'
const DOC_SOURCE_URL = 'https://github.com/ascend-gha-runners/docs'

const formatCount = (value: number) => new Intl.NumberFormat('zh-CN').format(value)

const KPI_ITEMS = [
  { key: 'clusters', label: '物理集群' },
  { key: 'nodes', label: 'NPU 节点' },
  { key: 'cards', label: 'NPU 物理卡' },
  { key: 'dies', label: 'NPU die' },
  { key: 'models', label: '机型' },
  { key: 'projects', label: '联邦仓库' },
  { key: 'runners', label: '联邦标签' },
] as const

const InventorySection = ({
  title,
  extra,
  flush = false,
  busy = false,
  children,
}: {
  title: string
  extra?: ReactNode
  flush?: boolean
  busy?: boolean
  children: ReactNode
}) => (
  <section
    className={`ws-section-card${flush ? ' ws-section-card--flush' : ''}`}
    aria-label={title}
    aria-busy={busy || undefined}
    style={busy ? { position: 'relative' } : undefined}
  >
    {busy && <RefreshProgress />}
    <div className="ws-section-header">
      <div className="ws-section-header__copy">
        <h3 className="ws-section-title">{title}</h3>
      </div>
      {extra && <div className="ws-section-actions">{extra}</div>}
    </div>
    <div className="ws-section-body">{children}</div>
  </section>
)

const MatrixCell = ({
  nodes,
  cards,
  dies,
  showDie,
  karmadaMember,
}: {
  nodes: number
  cards: number
  dies: number
  showDie: boolean
  karmadaMember: boolean
}) => {
  if (!nodes && !cards) {
    return <Text type="secondary">–</Text>
  }
  const muted = !karmadaMember
  return (
    <Tooltip
      title={
        muted
          ? '未参与 Karmada 联邦或未被联邦选择器命中'
          : `机器 ${nodes} 台 / NPU ${cards} 卡 / ${dies} die`
      }
    >
      <span style={{ color: muted ? 'var(--text-tertiary)' : undefined, fontVariantNumeric: 'tabular-nums' }}>
        <strong>{formatCount(nodes)}</strong> / {formatCount(cards)}
        {(showDie || dies > cards) && (
          <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary)' }}>
            ({formatCount(dies)} die)
          </span>
        )}
      </span>
    </Tooltip>
  )
}

const LiveClusterBadge = ({ live }: { live: ClusterInventoryLive }) => {
  const color = live.utilization >= 90 ? 'red' : live.utilization >= 70 ? 'orange' : 'green'
  return (
    <Tooltip
      title={`资源池 ${live.cluster_name} · 实时 NPU ${live.npu_used.toFixed(0)} / ${live.npu_total.toFixed(0)} 卡 · 执行中 Pod ${live.executing_pods_count} · ${live.collected_at || '时间未知'}`}
    >
      <Text style={{ fontSize: 12, fontVariantNumeric: 'tabular-nums' }} type="secondary">
        <Tag bordered={false} color={color} style={{ marginInlineEnd: 4 }}>{live.utilization.toFixed(1)}%</Tag>
        空闲 {live.npu_available.toFixed(0)} 卡
      </Text>
    </Tooltip>
  )
}

const buildMatrixColumns = (
  columns: ClusterInventoryMatrixColumn[],
  onSelectCluster: (cluster: string) => void,
): ColumnsType<ClusterInventoryMatrixRow> => {
  const families = FAMILY_ORDER.filter(family => columns.some(column => column.family === family))
  return [
    {
      title: '集群',
      key: 'cluster',
      fixed: 'left',
      width: 210,
      render: (_, row) => (
        <Space direction="vertical" size={0}>
          <Button
            type="link"
            size="small"
            style={{ paddingInline: 0, height: 'auto', fontWeight: 600 }}
            onClick={() => onSelectCluster(row.cluster_name)}
          >
            {row.cluster_name}
          </Button>
          <Text type="secondary">{row.region || '未知地域'}</Text>
          {row.live && <LiveClusterBadge live={row.live} />}
        </Space>
      ),
    },
    ...families.map(family => ({
      title: family,
      key: family,
      children: columns
        .filter(column => column.family === family)
        .map(column => ({
          title: column.label,
          key: column.key,
          width: 118,
          align: 'center' as const,
          render: (_: unknown, row: ClusterInventoryMatrixRow) => {
            const cell = row.cells[column.key]
            return (
              <MatrixCell
                nodes={cell?.nodes || 0}
                cards={cell?.cards || 0}
                dies={cell?.dies || 0}
                showDie={Boolean(cell?.show_die)}
                karmadaMember={Boolean(cell?.karmada_member)}
              />
            )
          },
        })),
    })),
    {
      title: '合计',
      key: 'total',
      width: 140,
      align: 'center',
      render: (_, row) => (
        <Text strong style={{ fontVariantNumeric: 'tabular-nums' }}>
          {formatCount(row.total_nodes)} / {formatCount(row.total_cards)}
          {row.total_dies > row.total_cards && (
            <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary)' }}>
              ({formatCount(row.total_dies)} die)
            </span>
          )}
        </Text>
      ),
    },
  ]
}

const InventoryMatrix = ({
  inventory,
  onSelectCluster,
}: {
  inventory: ClusterInventoryResponse
  onSelectCluster: (cluster: string) => void
}) => {
  const matrix = inventory.matrix
  const columns = buildMatrixColumns(matrix.columns, onSelectCluster)
  const summaryCellCount = matrix.columns.length + 2
  return (
    <InventorySection
      title="集群 × 芯片资源矩阵"
      extra={<Text type="secondary" style={{ fontSize: 12 }}>机器台数 / 物理卡数 / die 数 · 灰色表示未参与联邦</Text>}
      flush
    >
      <div className="ws-table-scroll" tabIndex={0} role="region" aria-label="集群与芯片资源矩阵">
        <Table<ClusterInventoryMatrixRow>
          className="workspace-table"
          rowKey="cluster_name"
          size="small"
          bordered
          pagination={false}
          scroll={{ x: 1220 }}
          dataSource={matrix.rows}
          columns={columns}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无集群资源矩阵数据" style={{ padding: '24px 0' }} /> }}
          summary={() => (
            <Table.Summary.Row style={{ background: 'var(--surface-subtle)' }}>
              <Table.Summary.Cell index={0}>
                <Text strong>合计</Text>
              </Table.Summary.Cell>
              {matrix.columns.map((column, index) => {
                const cell = matrix.totals.cells[column.key]
                return (
                  <Table.Summary.Cell index={index + 1} key={column.key} align="center">
                    <Text strong style={{ fontVariantNumeric: 'tabular-nums' }}>
                      {formatCount(cell?.nodes || 0)} / {formatCount(cell?.cards || 0)}
                      {(cell?.show_die || (cell?.dies || 0) > (cell?.cards || 0)) && (
                        <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary)' }}>
                          ({formatCount(cell?.dies || 0)} die)
                        </span>
                      )}
                    </Text>
                  </Table.Summary.Cell>
                )
              })}
              <Table.Summary.Cell index={summaryCellCount - 1} align="center">
                <Text strong style={{ fontVariantNumeric: 'tabular-nums' }}>
                  {formatCount(matrix.totals.total_nodes)} / {formatCount(matrix.totals.total_cards)}
                  <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary)' }}>
                    ({formatCount(matrix.totals.total_dies)} die)
                  </span>
                </Text>
              </Table.Summary.Cell>
            </Table.Summary.Row>
          )}
        />
      </div>
    </InventorySection>
  )
}

const ClusterDetailTable = ({
  inventory,
  onSelectCluster,
}: {
  inventory: ClusterInventoryResponse
  onSelectCluster: (cluster: string) => void
}) => {
  const rows = inventory.clusters.flatMap(cluster =>
    cluster.models.map(model => ({
      key: `${cluster.cluster_name}-${model.model}-${model.architecture}`,
      cluster_name: cluster.cluster_name,
      region: cluster.region,
      ...model,
    })),
  )
  return (
    <InventorySection title="集群与机型明细" flush>
      <div className="ws-table-scroll" tabIndex={0} role="region" aria-label="集群与机型明细">
        <Table
          className="workspace-table"
          rowKey="key"
          size="small"
          pagination={{ pageSize: 10, showSizeChanger: true }}
          scroll={{ x: 1060 }}
          dataSource={rows}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无集群机型明细" style={{ padding: '24px 0' }} /> }}
          columns={[
            {
              title: '集群',
              dataIndex: 'cluster_name',
              width: 170,
              render: (value: string) => (
                <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => onSelectCluster(value)}>
                  {value}
                </Button>
              ),
            },
            { title: '地域', dataIndex: 'region', width: 110 },
            { title: '机型', dataIndex: 'model', width: 230 },
            { title: '架构', dataIndex: 'architecture', width: 80 },
            { title: '机器数', dataIndex: 'nodes', width: 90, align: 'right' },
            { title: '单机卡数', dataIndex: 'cards_per_node', width: 90, align: 'right' },
            { title: '物理卡数', dataIndex: 'cards', width: 90, align: 'right' },
            { title: 'die 数', dataIndex: 'dies', width: 90, align: 'right' },
            {
              title: '联邦',
              dataIndex: 'karmada_member',
              width: 80,
              render: (value: boolean) => value ? <Tag bordered={false} color="green">是</Tag> : <Tag bordered={false}>否</Tag>,
            },
          ]}
        />
      </div>
    </InventorySection>
  )
}

const RepositoryRoutes = ({
  repositories,
  onSelectCluster,
}: {
  repositories: string[]
  onSelectCluster: (cluster: string) => void
}) => {
  const [query, setQuery] = useState('')
  const { data, isLoading, isFetching, isPlaceholderData, error } = useQuery({
    queryKey: ['cluster-inventory-routes', query],
    queryFn: () => getClusterInventoryRoutes(query || undefined),
    staleTime: 5 * 60 * 1000,
    placeholderData: keepPreviousData,
  })

  const routeLabels = (route: ClusterInventoryRoute) =>
    [...new Set([...(route.labels || []), ...(route.aliases || [])])]

  return (
    <InventorySection
      title="仓库 → 集群 / 资源路由"
      extra={<Text type="secondary" style={{ fontSize: 12 }}>支持仓库子串查询，例如 vllm、verl 或完整 org/repo</Text>}
      busy={isFetching && !isLoading}
    >
      <Space direction="vertical" style={{ width: '100%' }} size={16}>
        <Input.Search
          allowClear
          placeholder="输入 GitHub 仓库，例如 vllm-project/vllm-ascend"
          onSearch={value => setQuery(value.trim())}
          style={{ maxWidth: 520 }}
        />
        {repositories.length > 0 && (
          <Space wrap size={6}>
            <Text type="secondary">快速选择：</Text>
            {repositories.slice(0, 16).map(repository => (
              <Tag
                bordered={false}
                color={query === repository ? 'blue' : undefined}
                key={repository}
                style={{ cursor: 'pointer', marginInlineEnd: 0 }}
                onClick={() => setQuery(repository)}
              >
                {repository}
              </Tag>
            ))}
          </Space>
        )}
        {error ? (
          <Alert type="error" showIcon message="仓库路由查询失败" description={(error as Error).message} />
        ) : isLoading && !data ? (
          <LoadingState layout="section" label="正在查询仓库路由" />
        ) : (
          <div className={`ws-table-scroll${isPlaceholderData ? ' ws-stale' : ''}`} tabIndex={0} role="region" aria-label="仓库资源路由">
            <Table<ClusterInventoryRoute>
              className="workspace-table"
              rowKey={record => `${record.repository}-${record.federation || ''}-${record.label}-${record.tag || ''}`}
              size="small"
              dataSource={data?.routes || []}
              pagination={{ pageSize: 10, showSizeChanger: true }}
              scroll={{ x: 1320 }}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无匹配的仓库路由" style={{ padding: '24px 0' }} /> }}
              columns={[
                {
                  title: '仓库',
                  dataIndex: 'repository',
                  width: 220,
                  render: (repository: string) => (
                    <Space direction="vertical" size={0}>
                      <a href={`https://github.com/${repository}`} target="_blank" rel="noreferrer">{repository}</a>
                      <Link to={`/runners?tab=instances&repository=${encodeURIComponent(repository)}`} style={{ fontSize: 12 }}>
                        查看 Runner 实例
                      </Link>
                    </Space>
                  ),
                },
                {
                  title: '资源池 / Runs-on 标签',
                  key: 'label',
                  width: 320,
                  render: (_, record) => {
                    const allLabels = routeLabels(record)
                    return (
                      <Space direction="vertical" size={2}>
                        <Space wrap size={4}>
                          <Tag color="blue">{record.tag || record.label}</Tag>
                          {record.federation && <Tag>联邦 {record.federation}</Tag>}
                        </Space>
                        <Tooltip title={<span style={{ whiteSpace: 'pre-line' }}>{allLabels.join('\n')}</span>}>
                          <Text code style={{ fontSize: 12 }}>{record.label}</Text>
                        </Tooltip>
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          {(record.labels || []).length} 个主标签 · {(record.aliases || []).length} 个兼容别名
                        </Text>
                      </Space>
                    )
                  },
                },
                {
                  title: '芯片',
                  dataIndex: 'chip_types',
                  width: 170,
                  render: (chips: string[], record) => (
                    <Space wrap size={4}>
                      {(chips || []).map(chip => (
                        <Tag
                          bordered={false}
                          color={(record.missing_chips || []).includes(chip) ? 'orange' : undefined}
                          key={chip}
                          style={{ marginInlineEnd: 0 }}
                        >
                          {chip}{(record.missing_chips || []).includes(chip) ? '（成员无此芯片）' : ''}
                        </Tag>
                      ))}
                      {record.family_label && <Text type="secondary" style={{ fontSize: 12 }}>{record.family_label}</Text>}
                    </Space>
                  ),
                },
                {
                  title: '目标集群（台 / 卡 / die）',
                  key: 'targets',
                  width: 340,
                  render: (_, record) => (
                    <Space wrap size={4}>
                      {(record.targets || []).length > 0 ? (record.targets || []).map(target => (
                        <Tooltip
                          key={target.cluster}
                          title={`${target.cluster}：${target.machines} 台 / ${target.physical_cards} 卡 / ${target.dies} die`}
                        >
                          <Tag
                            color="blue"
                            style={{ cursor: 'pointer', marginInlineEnd: 0 }}
                            onClick={() => onSelectCluster(target.cluster)}
                          >
                            {target.cluster} · {target.machines} / {target.physical_cards}
                            {target.show_die || target.dies > target.physical_cards ? ` / ${target.dies} die` : ''}
                          </Tag>
                        </Tooltip>
                      )) : (record.target_clusters || []).map(cluster => (
                        <Tag color="blue" key={cluster} style={{ cursor: 'pointer' }} onClick={() => onSelectCluster(cluster)}>
                          {cluster}
                        </Tag>
                      ))}
                      {!(record.targets || []).length && !(record.target_clusters || []).length && <Text type="secondary">-</Text>}
                    </Space>
                  ),
                },
                {
                  title: '可用资源',
                  key: 'available',
                  width: 160,
                  align: 'right',
                  render: (_, record) => (
                    <Space direction="vertical" size={0} style={{ alignItems: 'flex-end' }}>
                      <Text strong style={{ fontVariantNumeric: 'tabular-nums' }}>
                        {formatCount(record.available_nodes)} 台 / {formatCount(record.available_cards)} 卡
                      </Text>
                      {record.available_dies > record.available_cards && (
                        <Text type="secondary" style={{ fontSize: 12 }}>{formatCount(record.available_dies)} die</Text>
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </div>
        )}
      </Space>
    </InventorySection>
  )
}

const ClusterDrawer = ({
  cluster,
  onClose,
}: {
  cluster: ClusterInventoryCluster | null
  onClose: () => void
}) => (
  <Drawer
    open={Boolean(cluster)}
    onClose={onClose}
    width={720}
    title={cluster ? `集群 · ${cluster.cluster_name}` : '集群详情'}
  >
    {cluster && (
      <Space direction="vertical" size="large" style={{ width: '100%' }}>
        <Descriptions column={2} size="small" bordered>
          <Descriptions.Item label="集群名称">{cluster.cluster_name}</Descriptions.Item>
          <Descriptions.Item label="地域">{cluster.region || '未知地域'}</Descriptions.Item>
          <Descriptions.Item label="台账别名" span={2}>{cluster.alias || '-'}</Descriptions.Item>
          <Descriptions.Item label="实时 NPU">
            {cluster.live ? `${cluster.live.npu_used.toFixed(0)} / ${cluster.live.npu_total.toFixed(0)} 卡` : '暂无匹配的实时快照'}
          </Descriptions.Item>
          <Descriptions.Item label="实时利用率">
            {cluster.live ? `${cluster.live.utilization.toFixed(1)}%` : '-'}
          </Descriptions.Item>
          <Descriptions.Item label="匹配方式">{cluster.live?.matched_by || '-'}</Descriptions.Item>
          <Descriptions.Item label="采集时间">{cluster.live?.collected_at || '-'}</Descriptions.Item>
        </Descriptions>
        <Space wrap>
          <Link
            to={`/runners?tab=instances&cluster=${encodeURIComponent(cluster.cluster_name)}`}
            onClick={onClose}
          >
            <Button type="primary">查看该集群 Runner</Button>
          </Link>
          <Link to={`/runners?tab=collection`} onClick={onClose}>
            <Button>查看采集状态</Button>
          </Link>
        </Space>
        <Table
          rowKey={record => `${record.model}-${record.chip_variant}`}
          size="small"
          pagination={false}
          dataSource={cluster.models}
          scroll={{ x: 640 }}
          columns={[
            { title: '机型', dataIndex: 'model', width: 190 },
            { title: '芯片族', dataIndex: 'chip_family', width: 80 },
            { title: '架构', dataIndex: 'architecture', width: 80 },
            { title: '机器数', dataIndex: 'nodes', width: 80, align: 'right' },
            { title: '卡 / 台', dataIndex: 'cards_per_node', width: 80, align: 'right' },
            { title: '物理卡', dataIndex: 'cards', width: 80, align: 'right' },
            { title: 'die', dataIndex: 'dies', width: 80, align: 'right' },
            {
              title: '联邦',
              dataIndex: 'karmada_member',
              width: 70,
              render: (value: boolean) => value ? <Tag color="green">是</Tag> : <Tag>否</Tag>,
            },
          ]}
        />
      </Space>
    )}
  </Drawer>
)

export default function ResourceInventoryTab({ focusCluster }: { focusCluster?: string | null }) {
  const [selectedCluster, setSelectedCluster] = useState<string | null>(focusCluster || null)
  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ['cluster-inventory'],
    queryFn: getClusterInventory,
    staleTime: 5 * 60 * 1000,
  })

  useEffect(() => {
    setSelectedCluster(focusCluster || null)
  }, [focusCluster])

  if (isLoading && !data) {
    return (
      <section className="ws-section-card" aria-busy="true" style={{ minBlockSize: 320 }}>
        <LoadingState layout="section" label="正在加载资源拓扑" />
      </section>
    )
  }

  if (error || !data) {
    return (
      <Alert
        type="error"
        showIcon
        message="资源台账加载失败"
        description={(error as Error | null)?.message || '暂无盘点数据'}
        action={<Button size="small" onClick={() => refetch()}>重试</Button>}
      />
    )
  }

  const stats = data.stats
  const selected = selectedCluster
    ? data.clusters.find(cluster => cluster.cluster_name === selectedCluster) || null
    : null

  return (
    <div className="ws-stack" style={{ position: 'relative' }} aria-busy={isFetching || undefined}>
      {isFetching && <RefreshProgress label="正在刷新资源拓扑" />}

      <div className="ws-page-meta" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
        <Space wrap size={16}>
          <span>上游生成：{data.generated_at || '未知'}</span>
          <span>物理盘点：{data.physical_inventory_at || '未知'}</span>
          <span>
            已匹配实时集群：{data.clusters.filter(cluster => cluster.live).length} / {data.stats.clusters}
          </span>
        </Space>
        <Space wrap size={8}>
          <Button size="small" href={DOC_CLUSTER_URL} target="_blank" rel="noreferrer">Cluster Map 文档</Button>
          <Button size="small" href={DOC_RESOURCES_URL} target="_blank" rel="noreferrer">Cluster Resources 文档</Button>
          <Button size="small" href={DOC_SOURCE_URL} target="_blank" rel="noreferrer">台账源码</Button>
          <Button size="small" onClick={() => refetch()}>刷新</Button>
        </Space>
      </div>

      <section className="ws-kpi-band ws-kpi-band--cols-7" aria-label="资源拓扑汇总">
        {KPI_ITEMS.map(item => (
          <div className="ws-kpi-item" key={item.key}>
            <span className="ws-kpi-label">{item.label}</span>
            <span className="ws-kpi-value">{formatCount(stats[item.key])}</span>
          </div>
        ))}
      </section>

      <InventoryMatrix inventory={data} onSelectCluster={setSelectedCluster} />
      <ClusterDetailTable inventory={data} onSelectCluster={setSelectedCluster} />
      <RepositoryRoutes repositories={data.repositories} onSelectCluster={setSelectedCluster} />

      <ClusterDrawer cluster={selected} onClose={() => setSelectedCluster(null)} />
    </div>
  )
}
