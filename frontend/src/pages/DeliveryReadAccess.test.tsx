import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import WorkflowRuleEditorPage from '../components/WorkflowRuleEditorPage'
import WorkflowStatusConfig from '../components/WorkflowStatusConfig'
import * as ciQueries from '../hooks/useCI'
import { WORKFLOW_WATCH_CONFIG_QUERY_KEY } from '../utils/workflowStatusConfig'
import CIDailyComprehensiveReport from './CIDailyComprehensiveReport'
import ProjectBoardConfig from './ProjectBoardConfig'
import RunnerMonitoring from './RunnerMonitoring'
import WorkflowDetail from './WorkflowDetail'
import { ClusterLink, JobDetailLink } from './runner-monitoring/shared'

function render(page: ReactNode, permissions: string[], path = '/', seed?: (client: QueryClient) => void) {
  const client = new QueryClient({ defaultOptions: { queries: { refetchOnMount: false } } })
  client.setQueryData(['current-user'], { is_active: true, permissions })
  client.setQueryData(WORKFLOW_WATCH_CONFIG_QUERY_KEY, { rules: [] })
  client.setQueryData(['runner-data-quality'], { cluster_health: [] })
  seed?.(client)
  try {
    return renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[path]}>{page}</MemoryRouter>
      </QueryClientProvider>,
    )
  } finally {
    client.clear()
  }
}

it('shows CI settings and rules with page access alone, but not the model or save action', () => {
  const html = render(<WorkflowStatusConfig />, ['ci.config.read'], '/ci/config?tab=agent')
  expect(html).toContain('Workflow 规则')
  expect(html).toContain('采集频率')
  expect(html).not.toContain('分析模型')
  expect(html).not.toContain('type="submit"')
  expect(render(<WorkflowStatusConfig />, ['ci.config.read', 'ci.config.watch'])).toContain('type="submit"')
})

it('requires both watch config and edit permission for the rule editor', () => {
  const page = <WorkflowRuleEditorPage />
  const denied = '无权编辑 Workflow 规则'
  expect(render(page, ['ci.config.read', 'ci.config.watch'])).toContain(denied)
  expect(render(page, ['ci.config.read', 'ci.config.edit'])).toContain(denied)
  expect(render(page, ['ci.config.read', 'ci.config.watch', 'ci.config.edit'])).not.toContain(denied)
})

it('keeps matrix editing and force merge records independent of project settings access', () => {
  const page = <ProjectBoardConfig />
  const base = ['config.project.read']
  const html = render(page, base)
  expect(html).toContain('模型支持矩阵')
  expect(html).not.toContain('添加模型')
  expect(html).not.toContain('强行合入记录')
  expect(render(page, [...base, 'project.matrix'])).toContain('添加模型')
  expect(render(page, [...base, 'project.merge_history'])).toContain('强行合入记录')
})

it('keeps Runner collection readable without implicit capture, sample download or topology access', () => {
  const collection = (...permissions: string[]) =>
    render(<RunnerMonitoring />, ['runner.read', ...permissions], '/runners?tab=collection')
  const html = collection()
  expect(html).toContain('采集机制')
  expect(html).not.toContain('立即采集')
  expect(html).not.toContain('导出诊断样例')
  expect(html).not.toContain('资源拓扑')
  expect(collection('runner.capture')).toContain('立即采集')
  expect(collection('runner.sample')).toContain('导出诊断样例')
  expect(collection('resource.read')).toContain('资源拓扑')
})

it('does not link a Runner-only reader to other modules', () => {
  const links = <><ClusterLink cluster="cluster-a" /><JobDetailLink to="/ci/jobs/42">详情</JobDetailLink></>
  expect(render(links, ['runner.read'])).toBe('cluster-a')
  expect(render(links, ['runner.read', 'resource.read'])).toContain('tab=inventory')
  expect(render(links, ['runner.read', 'ci.workflow.read'])).toContain('/ci/jobs/42')
})

it('falls back from a saved Workflow trend without requesting run data for a report-only reader', () => {
  const workflowQuery = vi.spyOn(ciQueries, 'useWorkflowStatusRuns')
  vi.stubGlobal('window', { localStorage: { getItem: (key: string) => key === 'ci-report-trend-mode' ? 'duration' : null } })
  const report = (...permissions: string[]) => render(
    <CIDailyComprehensiveReport />, ['ci.report.read', ...permissions], '/ci/daily-report',
    client => client.setQueryDefaults(['ci-comprehensive-report'], { initialData: {} }),
  )
  try {
    const html = report()
    expect(workflowQuery).toHaveBeenLastCalledWith(expect.anything(), false)
    expect(html).toContain('失败与 CI 归因')
    expect(html).not.toContain('Workflow 运行情况')
    expect(report('ci.workflow.read')).toContain('Workflow 运行情况')
    expect(workflowQuery).toHaveBeenLastCalledWith(expect.anything(), true)
  } finally {
    workflowQuery.mockRestore()
    vi.unstubAllGlobals()
  }
})

it('does not display cached owners, failure reports or log shortcuts on read-only workflow details', () => {
  const detail = (...permissions: string[]) => render(
    <Routes><Route path="/ci/runs/:runId" element={<WorkflowDetail />} /></Routes>,
    ['ci.workflow.read', ...permissions], '/ci/runs/23?historyJobId=42', client => {
      const job = { workflow_name: 'Nightly', job_name: 'Example', job_id: 42, run_id: 23, status: 'completed', conclusion: 'failure' }
      client.setQueryData(['ci-run-detail', 23], { workflow_name: 'Nightly', run_id: 23, status: 'completed' })
      client.setQueryData(['ci-jobs', 23], [job])
      client.setQueryData(['inline-job-history', 'Nightly', 'Example'], [job])
      client.setQueryData(['job-owners', undefined], [{ ...job, owner: 'cached-owner', display_name: 'cached-alias' }])
      client.setQueryData(['failure-analysis-list', { days_back: 30, workflow_name: 'Nightly' }], {
        items: [{ job_id: 42, analysis_status: 'completed', root_cause_summary: 'cached-report' }],
      })
    },
  )
  const html = detail()
  expect(html).toContain('Job 运行历史')
  expect(html).not.toContain('cached-')
  expect(html).not.toContain('日志根因摘要')
  const allowed = detail('config.ci.read', 'ci.failure.report', 'ci.workflow.log')
  expect(allowed).toContain('cached-owner')
  expect(allowed).toContain('cached-alias')
  expect(allowed).toContain('cached-report')
  expect(allowed).toContain('日志根因摘要')
})
