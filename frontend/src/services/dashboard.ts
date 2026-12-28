import api from './api'
import type { CIResult } from './ci'
import type { DailyDataResponse } from './dailySummary'

export interface WorkflowLatestResult {
  workflow_name: string
  hardware: string | null
  latest_run: (Pick<CIResult, 'run_id' | 'conclusion' | 'started_at' | 'duration_seconds'> & {
    status: string | null
    github_html_url: string | null
  }) | null
}

export interface ModelLatestResult {
  model_id: number
  model_name: string
  series: string | null
  report_id: number | null
  status: 'success' | 'failure' | 'running' | null
  accuracy: number | null
  throughput: number | null
  first_token_latency: number | null
  created_at: string | null
  github_html_url: string | null
}

export async function getWorkflowLatestResults() {
  return (await api.get<WorkflowLatestResult[]>('/ci/workflows/latest')).data
}

export async function getModelLatestResults() {
  return (await api.get<ModelLatestResult[]>('/models/latest-results')).data
}

export type OverviewActivity = Pick<DailyDataResponse, 'date' | 'counts' | 'has_data'>
export type OverviewStatus = {
  database: { connected: boolean }
  scheduler: { running: boolean; tasks: { ci_sync: { next_sync: string | null } } }
  timestamp: string
}

// 总览授权只请求看板投影，不能借用完整项目、系统状态等接口。
export const overview = {
  pullRequests: async () => (await api.get<{ open_count: number; total: number }>('/community/overview/pull-requests')).data,
  workflows: async () => (await api.get<WorkflowLatestResult[]>('/community/overview/workflows')).data,
  models: async () => (await api.get<ModelLatestResult[]>('/community/overview/models')).data,
  status: async () => (await api.get<OverviewStatus>('/community/overview/status')).data,
  activity: async (project: 'ascend' | 'vllm') =>
    (await api.get<OverviewActivity>(`/community/overview/activity/${project}`)).data,
}
