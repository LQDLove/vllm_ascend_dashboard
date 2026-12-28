import { useMemo } from 'react'
import dayjs from 'dayjs'
import { useQuery } from '@tanstack/react-query'
import {
  Alert,
  Button,
  Card,
  Collapse,
  Empty,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { LinkOutlined, ReloadOutlined } from '@ant-design/icons'

import {
  getLineage,
  listArchives,
  type ArchiveRecord,
  type LineageBatch,
  type LineageGroup,
  type LineageSmokeRun,
  type MonitorPublicationImage,
} from '../services/imageBuildMonitor'
import { usePermissions } from '../hooks/usePermissions'

const { Text } = Typography

function fmtTime(value: string | null | undefined) {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '-'
}

function statusColor(status: string | null | undefined) {
  const value = (status || '').toLowerCase()
  if (value === 'success' || value === 'completed') return 'success'
  if (value === 'failure' || value === 'timed_out' || value === 'startup_failure') return 'error'
  if (['in_progress', 'queued', 'waiting', 'requested', 'pending'].includes(value)) return 'processing'
  if (value === 'cancelled' || value === 'skipped') return 'default'
  return 'default'
}

function statusLabel(status: string | null | undefined) {
  const value = (status || '').toLowerCase()
  const labels: Record<string, string> = {
    success: '成功',
    completed: '完成',
    failure: '失败',
    timed_out: '超时',
    startup_failure: '启动失败',
    cancelled: '已取消',
    skipped: '已跳过',
    in_progress: '运行中',
    queued: '排队中',
    waiting: '等待中',
    requested: '请求中',
    pending: '待处理',
  }
  return labels[value] || status || '未执行'
}

function ImageVersionCard({ image }: { image: MonitorPublicationImage }) {
  const commits = Object.entries(image.commits || {}).filter(([, sha]) => !!sha)
  const sources = image.sources || []
  return (
    <Card
      size="small"
      style={{ border: '1px solid var(--border-subtle)', background: 'var(--surface-subtle)' }}
      styles={{ body: { padding: 12 } }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <Space wrap size={6}>
          <Tag color={image.layer.toLowerCase() === 'nightly' ? 'blue' : 'default'}>{image.layer}</Tag>
          <Tag>{image.chip}</Tag>
          <Tag>{image.os}</Tag>
        </Space>
        {image.stable_tag && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            稳定标签 <Text code copyable style={{ fontSize: 12 }}>{image.stable_tag}</Text>
          </Text>
        )}
      </div>
      <div style={{ display: 'grid', gap: 6 }}>
        <div>
          <Text type="secondary" style={{ marginRight: 8 }}>构建标签</Text>
          <Text code copyable>{image.tag}</Text>
        </div>
        <div>
          <Text type="secondary" style={{ marginRight: 8 }}>Digest</Text>
          <Text code copyable>{image.digest}</Text>
        </div>
        {sources.length > 0 ? (
          <div>
            <Text type="secondary" style={{ display: 'block', marginBottom: 4 }}>Docker 拉取命令</Text>
            <div style={{ display: 'grid', gap: 5 }}>
              {sources.map((source) => (
                <div
                  key={`${source.key}-${source.address}`}
                  style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}
                >
                  <Tag
                    color={source.visibility === 'internal' ? 'purple' : 'blue'}
                    style={{ flexShrink: 0, marginInlineEnd: 0 }}
                  >
                    {source.label}
                  </Tag>
                  <Text
                    code
                    copyable
                    style={{ flex: 1, minWidth: 0, fontSize: 12, overflowWrap: 'anywhere' }}
                  >
                    {source.pull_command}
                  </Text>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <Text type="secondary">当前账号无可见的镜像源</Text>
        )}
        {commits.length > 0 && (
          <div>
            <Text type="secondary" style={{ marginRight: 8 }}>源码提交</Text>
            <Space wrap size={6}>
              {commits.map(([arch, sha]) => (
                <Tag key={arch} style={{ fontVariantNumeric: 'tabular-nums' }}>
                  {arch}: {(sha || '').slice(0, 12)}
                </Tag>
              ))}
            </Space>
          </div>
        )}
      </div>
    </Card>
  )
}

export function ImageReferences({ images }: { images: MonitorPublicationImage[] }) {
  if (!images.length) {
    return <Text type="secondary">未获取到镜像发布信息</Text>
  }
  const nightly = images.filter((image) => image.layer.toLowerCase() === 'nightly')
  const base = images.filter((image) => image.layer.toLowerCase() !== 'nightly')
  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      {nightly.map((image) => (
        <ImageVersionCard
          key={`${image.layer}-${image.chip}-${image.os}-${image.tag}`}
          image={image}
        />
      ))}
      {base.length > 0 && (
        <Collapse
          size="small"
          defaultActiveKey={nightly.length ? [] : ['base']}
          items={[
            {
              key: 'base',
              label: `基础镜像（${base.length}）`,
              children: (
                <Space direction="vertical" size={10} style={{ width: '100%' }}>
                  {base.map((image) => (
                    <ImageVersionCard
                      key={`${image.layer}-${image.chip}-${image.os}-${image.tag}`}
                      image={image}
                    />
                  ))}
                </Space>
              ),
            },
          ]}
        />
      )}
    </Space>
  )
}

function smokeRunTooltip(run: LineageSmokeRun) {
  return (
    <div style={{ fontSize: 12, lineHeight: 1.7 }}>
      <div>{run.workflow_name} · {fmtTime(run.created_at)}</div>
      <div>镜像标签：{run.image_tag || '未绑定'}</div>
      <div>镜像 Digest：{run.image_digest || '-'}</div>
      <div>镜像地址：{run.image_ref || '-'}</div>
    </div>
  )
}

function SmokeRunTag({ run }: { run: LineageSmokeRun }) {
  const missingBinding = run.success && run.image_bound === false
  const tag = (
    <Tag
      color={
        run.matched
          ? 'success'
          : missingBinding
            ? 'warning'
            : run.status
              ? statusColor(run.status)
              : 'default'
      }
      style={{ marginInlineEnd: 0 }}
    >
      {run.workflow_name.replace(/^Nightly-/i, '')}
      {run.image_target ? ` · ${run.image_target}` : ''}：
      {missingBinding ? '未绑定镜像' : statusLabel(run.status)}
    </Tag>
  )
  const wrapped = run.url ? (
    <a href={run.url} target="_blank" rel="noopener noreferrer">
      {tag}
    </a>
  ) : (
    tag
  )
  return <Tooltip title={smokeRunTooltip(run)}>{wrapped}</Tooltip>
}

function SmokePairing({ runs }: { runs: LineageSmokeRun[] }) {
  if (!runs.length) {
    return <Text type="secondary">未配置冒烟子目标</Text>
  }
  return (
    <div
      style={{
        display: 'grid',
        gap: 8,
        gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
      }}
    >
      {runs.map((run) => (
        <div
          key={run.target_id}
          style={{
            border: '1px solid var(--border-subtle)',
            borderRadius: 8,
            padding: '10px 12px',
            background: 'var(--surface-subtle)',
            minWidth: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <Space size={6} wrap>
              <Text strong>{run.workflow_name}</Text>
              {run.image_target && <Tag>{run.image_target}</Tag>}
              <SmokeRunTag run={run} />
            </Space>
            {run.url && (
              <Button
                size="small"
                type="link"
                icon={<LinkOutlined />}
                href={run.url}
                target="_blank"
                style={{ padding: 0 }}
              >
                GitHub
              </Button>
            )}
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-tertiary)', marginTop: 4 }}>
            {run.github_run_id ? `#${run.github_run_id} · ${fmtTime(run.created_at)}` : '未发现定时运行'}
          </div>
          {run.image_tag && (
            <div style={{ marginTop: 4, fontSize: 12 }}>
              <Text type="secondary">镜像标签 </Text>
              <Text code copyable style={{ fontSize: 12 }}>{run.image_tag}</Text>
            </div>
          )}
          {run.image_digest && (
            <div style={{ marginTop: 2, fontSize: 12, overflowWrap: 'anywhere' }}>
              <Text type="secondary">Digest </Text>
              <Text code copyable style={{ fontSize: 12 }}>{run.image_digest}</Text>
            </div>
          )}
          {run.image_ref && (
            <div style={{ marginTop: 2, fontSize: 12, overflowWrap: 'anywhere' }}>
              <Text type="secondary">镜像地址 </Text>
              <Text code copyable style={{ fontSize: 12 }}>{run.image_ref}</Text>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

function ArchiveBadge({ archived, allGreen, buildStatus }: {
  archived: boolean
  allGreen: boolean
  buildStatus: string | null | undefined
}) {
  if (archived) return <Tag color="success">已归档</Tag>
  if (allGreen) return <Tag color="processing">全绿待归档</Tag>
  const status = (buildStatus || '').toLowerCase()
  if (status && !['success', 'completed', 'in_progress', 'queued', 'waiting', 'pending'].includes(status)) {
    return <Tag color="error">构建未通过</Tag>
  }
  return <Tag>配套未完成</Tag>
}

interface BatchCardProps {
  batch: LineageBatch
  group: LineageGroup
  archivedAt?: string | null
}

function BatchCard({ batch, group, archivedAt }: BatchCardProps) {
  const publication = batch.publication
  const images = publication?.images || []
  return (
    <Card
      key={`${group.build_target_id}-${batch.build_run.github_run_id}`}
      size="small"
      style={{ marginBottom: 16 }}
      title={
        <Space wrap size={8}>
          <span style={{ fontWeight: 700 }}>{batch.archive_date}</span>
          <Tag>{batch.branch}</Tag>
          <span>{group.workflow_name}</span>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {group.repo_owner}/{group.repo_name}
          </Text>
          <ArchiveBadge
            archived={batch.archived}
            allGreen={batch.all_green}
            buildStatus={batch.build_run.status}
          />
        </Space>
      }
      extra={
        <Space size={8}>
          {batch.build_run.url && (
            <Button
              size="small"
              icon={<LinkOutlined />}
              href={batch.build_run.url}
              target="_blank"
            >
              GitHub Run
            </Button>
          )}
        </Space>
      }
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 14 }}>
        <Space wrap size={6}>
          <Text strong>#{batch.build_run.github_run_id}</Text>
          <Tag color={statusColor(batch.build_run.status)}>{statusLabel(batch.build_run.status)}</Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {fmtTime(batch.build_run.created_at)}
            {batch.build_run.completed_at ? ` → ${fmtTime(batch.build_run.completed_at)}` : ''}
          </Text>
        </Space>
        {batch.build_run.commit_sha && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            commit <Text code copyable style={{ fontSize: 12 }}>{batch.build_run.commit_sha.slice(0, 12)}</Text>
          </Text>
        )}
        {archivedAt && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            归档于 {fmtTime(archivedAt)}
          </Text>
        )}
        {publication?.report_url && (
          <Button
            size="small"
            type="link"
            icon={<LinkOutlined />}
            href={publication.report_url}
            target="_blank"
            style={{ padding: 0 }}
          >
            发布汇总产物
          </Button>
        )}
      </div>

      <div style={{ marginBottom: 8 }}>
        <Text strong>日构建镜像版本</Text>
        {images.length > 0 ? (
          <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
            {images.length} 个镜像，含构建标签、Digest 与可用拉取源
          </Text>
        ) : (
          <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
            {publication?.error || '暂未获取到镜像发布汇总'}
          </Text>
        )}
      </div>
      {images.length > 0 ? (
        <ImageReferences images={images} />
      ) : (
        <Alert
          type="info"
          showIcon
          message="暂未获取到镜像发布汇总"
          description={publication?.error || '该运行没有可用的 build-info 产物'}
          style={{ marginBottom: 12 }}
        />
      )}

      <div style={{ marginTop: 16, marginBottom: 8 }}>
        <Text strong>Nightly 冒烟配套</Text>
        <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
          每个冒烟目标绑定对应芯片的稳定标签与 Digest
        </Text>
      </div>
      <SmokePairing runs={batch.smoke_runs} />
    </Card>
  )
}

function archiveToBatchCard(record: ArchiveRecord): { group: LineageGroup; batch: LineageBatch } {
  const group: LineageGroup = {
    build_target_id: record.build_target_id,
    release_workflow_id: record.build_release_workflow_id,
    repo_owner: record.repo_owner,
    repo_name: record.repo_name,
    workflow_name: record.build_workflow_name,
    workflow_path: '',
    children: [],
    batches: [],
  }
  const batch: LineageBatch = {
    archive_date: record.archive_date || '',
    branch: record.branch,
    build_run: {
      github_run_id: record.build_run_id,
      run_attempt: record.build_run_attempt,
      status: 'success',
      display_title: record.build_workflow_name,
      commit_sha: record.build_commit_sha,
      created_at: null,
      completed_at: null,
      url: record.build_run_url,
    },
    publication: {
      status: 'published',
      source_branch: record.branch,
      report_url: record.report_url,
      images: record.images,
      error: null,
      run_attempt: record.build_run_attempt,
      fetched_at: record.archived_at,
    },
    smoke_runs: record.smoke_summary,
    all_green: true,
    archived: true,
    archive_id: record.id,
  }
  return { group, batch }
}

export default function ImageBuildArchivePanel({
  days,
  mode = 'overview',
}: {
  days: number
  mode?: 'overview' | 'archives'
}) {
  const canInternalRegistry = usePermissions()('image.monitor.registry.internal')
  const lineageQuery = useQuery({
    queryKey: ['image-build-monitor-lineage', days],
    queryFn: () => getLineage(days),
    enabled: mode === 'overview',
  })
  const archivesQuery = useQuery({
    queryKey: ['image-build-monitor-archives'],
    queryFn: () => listArchives({ page: 1, page_size: 50 }),
    enabled: mode === 'archives',
  })

  const overviewItems = useMemo(() => {
    if (mode !== 'overview') return []
    const groups = lineageQuery.data?.items ?? []
    const allDates = groups.flatMap((group) => group.batches.map((batch) => batch.archive_date))
    const latestDate = allDates.sort().at(-1) || ''
    return groups.flatMap((group) =>
      group.batches
        .filter((item) => item.archive_date === latestDate)
        .map((batch) => ({ group, batch })),
    )
  }, [lineageQuery.data?.items, mode])

  const latestDate = overviewItems[0]?.batch.archive_date || ''
  const today = dayjs().format('YYYY-MM-DD')
  const archiveItems = archivesQuery.data?.items ?? []

  if (mode === 'overview') {
    return (
      <div>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message={
            latestDate
              ? `${latestDate === today ? '今日' : '最近'}日构建总览（${latestDate}）`
              : '日构建总览'
          }
          description={`聚合展示镜像构建批次、全部镜像版本与拉取命令、Nightly 冒烟配套结果及归档状态。${canInternalRegistry ? '当前账号可查看内部镜像源。' : '当前账号仅展示公共镜像源。'}`}
        />
        <Card
          size="small"
          title="镜像构建与 Nightly 冒烟配套"
          extra={
            <Button
              size="small"
              icon={<ReloadOutlined />}
              loading={lineageQuery.isRefetching}
              onClick={() => lineageQuery.refetch()}
            >
              刷新
            </Button>
          }
        >
          {lineageQuery.isError && (
            <Alert type="error" showIcon message="日构建总览加载失败" style={{ marginBottom: 12 }} />
          )}
          {lineageQuery.isLoading ? (
            <div style={{ padding: '32px 0', textAlign: 'center' }}><Spin /></div>
          ) : overviewItems.length ? (
            overviewItems.map(({ group, batch }) => (
              <BatchCard key={`${group.build_target_id}-${batch.build_run.github_run_id}`} group={group} batch={batch} />
            ))
          ) : (
            <Empty description="所选时间范围内暂无镜像构建记录" />
          )}
        </Card>
      </div>
    )
  }

  return (
    <div>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="归档规则"
        description={`镜像构建成功并取得 build-info 发布汇总，且所有必选 Nightly 冒烟流程成功并绑定对应镜像版本后，自动生成归档卡片。PR 触发和 presmoke 运行不参与归档。${canInternalRegistry ? '当前账号可查看内部镜像源。' : '当前账号仅展示公共镜像源。'}`}
      />
      <Card
        size="small"
        title="归档版本卡片"
        extra={
          <Button
            size="small"
            icon={<ReloadOutlined />}
            loading={archivesQuery.isRefetching}
            onClick={() => archivesQuery.refetch()}
          >
            刷新
          </Button>
        }
      >
        {archivesQuery.isError && (
          <Alert type="error" showIcon message="归档版本加载失败" style={{ marginBottom: 12 }} />
        )}
        {archivesQuery.isLoading ? (
          <div style={{ padding: '32px 0', textAlign: 'center' }}><Spin /></div>
        ) : archiveItems.length ? (
          archiveItems.map((record) => {
            const { group, batch } = archiveToBatchCard(record)
            return (
              <BatchCard
                key={record.id}
                group={group}
                batch={batch}
                archivedAt={record.archived_at}
              />
            )
          })
        ) : (
          <Empty description="暂无归档版本，等待镜像构建与全部 Nightly 冒烟通过" />
        )}
      </Card>
    </div>
  )
}
