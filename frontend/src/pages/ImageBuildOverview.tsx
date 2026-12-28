import { useCallback, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button, Select, Space, Tabs, Typography, message } from 'antd'
import { PlayCircleOutlined, ReloadOutlined } from '@ant-design/icons'

import ImageBuildArchivePanel from '../components/ImageBuildArchivePanel'
import { usePermissions } from '../hooks/usePermissions'
import { runCheck } from '../services/imageBuildMonitor'

const DAYS_OPTIONS = [
  { value: 1, label: '近 1 天' },
  { value: 7, label: '近 7 天' },
  { value: 14, label: '近 14 天' },
  { value: 30, label: '近 30 天' },
]

export default function ImageBuildOverview() {
  const queryClient = useQueryClient()
  const can = usePermissions()
  const [days, setDays] = useState(7)
  const [activeTab, setActiveTab] = useState('overview')

  const refreshAll = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['image-build-monitor-lineage'] })
    queryClient.invalidateQueries({ queryKey: ['image-build-monitor-archives'] })
    queryClient.invalidateQueries({ queryKey: ['image-build-monitor-history'] })
    queryClient.invalidateQueries({ queryKey: ['image-build-monitor-publication'] })
  }, [queryClient])

  const checkMutation = useMutation({
    mutationFn: runCheck,
    onSuccess: (res) => {
      if (res.targets === 0) {
        message.warning('当前没有启用的监控目标，请先在「定时监控」中配置目标')
      } else {
        message.success(
          `检测完成：同步 ${res.synced_runs ?? 0} 条 GitHub 运行，新增归档 ${res.archives_created ?? 0} 条`,
        )
      }
      if (res.errors?.length) {
        message.warning(`部分目标同步失败：${res.errors.join('；')}`)
      }
      refreshAll()
    },
    onError: (error: Error) => message.error(`检测失败：${error.message}`),
  })

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>日构建镜像</Typography.Title>
          <Typography.Text type="secondary" style={{ fontSize: 13 }}>
            查看日构建镜像版本、可用镜像源与拉取命令，以及全部冒烟通过后的归档版本
          </Typography.Text>
        </div>
        <Space wrap>
          <Select
            aria-label="日构建查看范围"
            value={days}
            style={{ width: 120 }}
            onChange={setDays}
            options={DAYS_OPTIONS}
          />
          <Button icon={<ReloadOutlined />} onClick={refreshAll}>刷新</Button>
          {can('image.monitor.refresh') && (
            <Button
              icon={<PlayCircleOutlined />}
              loading={checkMutation.isPending}
              onClick={() => checkMutation.mutate()}
            >
              立即检测
            </Button>
          )}
        </Space>
      </div>
      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: 'overview',
            label: '总览',
            children: <ImageBuildArchivePanel days={days} mode="overview" />,
          },
          {
            key: 'archives',
            label: '镜像归档',
            children: <ImageBuildArchivePanel days={days} mode="archives" />,
          },
          {
            key: 'history',
            label: '历史记录',
            children: <ImageBuildArchivePanel days={days} mode="history" />,
          },
        ]}
      />
    </div>
  )
}
