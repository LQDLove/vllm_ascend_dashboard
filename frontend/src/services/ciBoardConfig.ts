import api from './api'

export interface Workflow {
  id: number
  workflow_name: string
  workflow_file: string
  hardware: string
  event?: string | null
  actor?: string | null
  description?: string | null
  enabled: boolean
  display_order: number
  stats_start_hour?: number | null
  stats_end_hour?: number | null
  materialize_name_regex?: string | null
  auto_failure_analysis_enabled: boolean
  last_sync_at?: string | null
}

export const listWorkflows = async () => (await api.get<Workflow[]>('/workflows')).data
export const createWorkflow = (data: Partial<Workflow>) => api.post('/workflows', data)
export const updateWorkflow = (id: number, data: Partial<Workflow>) => api.put(`/workflows/${id}`, data)
export const deleteWorkflow = (id: number) => api.delete(`/workflows/${id}`)
