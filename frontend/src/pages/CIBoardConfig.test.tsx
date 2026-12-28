import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { TabsProps } from 'antd'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'
import CIBoardConfig from './CIBoardConfig'

// Render both tab bodies server-side; Ant normally mounts Job settings on the first click.
vi.mock('antd', async importOriginal => ({
  ...await importOriginal<typeof import('antd')>(),
  Tabs: ({ items }: TabsProps) => <>{items?.map(item => <div key={item.key}>{item.children}</div>)}</>,
}))

function render(...permissions: string[]) {
  const client = new QueryClient()
  client.setQueryData(['current-user'], { is_active: true, permissions })
  client.setQueryData(['ci-workflows'], ['Run-page-only', 'Not-a-configuration'])
  client.setQueryData(['ci-workflows', 'board-config'], [{
    id: 1, workflow_name: 'Nightly-A3', workflow_file: 'example.yaml',
    hardware: 'A3', auto_failure_analysis_enabled: true, enabled: true,
  }])
  const job = { workflow_name: 'Nightly-A3', job_name: 'Job-A' }
  client.setQueryData(['available-jobs', undefined], [job])
  client.setQueryData(['job-owners', undefined], [{ ...job, id: 1, owner: 'JobOwner' }])
  client.setQueryData(['hidden-jobs-list'], [])
  try {
    return renderToStaticMarkup(
      <QueryClientProvider client={client}><CIBoardConfig /></QueryClientProvider>,
    )
  } finally {
    client.clear()
  }
}

it('shows both configuration tables and local filtering with just the page grant', () => {
  const html = render('config.ci.read')
  for (const label of ['Nightly-A3', 'example.yaml', '已启用', 'Job-A', 'JobOwner', '筛选隐藏的 Job']) {
    expect(html).toContain(label)
  }
  expect(html).not.toMatch(/Run-page-only|创建 Workflow|编辑|删除|>配置<|显示 Job-A|启用 Nightly-A3|Nightly-A3 自动失败分析/)
})

it('does not mount cached board data with only CI runtime permissions', () => {
  expect(render('ci.config.read', 'ci.config.edit', 'ci.config.delete')).toBe('')
})

it('separates Job ownership, visibility and Workflow actions', () => {
  const html = render('config.ci.read', 'config.ci.edit', 'config.ci.delete', 'ci.config.read', 'ci.config.edit')
  expect(html).toContain('显示 Job-A')
  expect(html).toContain('>配置<')
  expect(html).not.toMatch(/创建 Workflow|编辑|删除|启用 Nightly-A3/)
})

it('does not grant Workflow edits with delete or automatic analysis permissions', () => {
  const html = render('config.ci.read', 'config.ci.workflow_delete', 'ci.config.read', 'ci.config.auto_analysis')
  expect(html).toContain('删除')
  expect(html).not.toMatch(/创建 Workflow|编辑|启用 Nightly-A3|Nightly-A3 自动失败分析|显示 Job-A/)
})

it('checks automatic analysis separately from other Workflow settings', () => {
  const edit = ['config.ci.read', 'config.ci.workflow_edit']
  const html = render(...edit)
  expect(html).toContain('创建 Workflow')
  expect(html).toContain('启用 Nightly-A3')
  expect(html).toContain('编辑')
  expect(html).not.toMatch(/删除|Nightly-A3 自动失败分析|显示 Job-A/)
  expect(render(...edit, 'ci.config.read', 'ci.config.auto_analysis')).toContain('Nightly-A3 自动失败分析')
})
