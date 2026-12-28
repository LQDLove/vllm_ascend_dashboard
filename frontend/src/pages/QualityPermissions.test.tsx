import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it } from 'vitest'
import CodeMetricsBoard from './CodeMetricsBoard'
import ModelBoardConfig from './ModelBoardConfig'
import ModelDetail from './ModelDetail'
import UpstreamTest from './UpstreamTest'
import UpstreamFeatureReview from './upstream-test/FeatureReview'

function renderPage(path: string, permissions: string[], upstreamAvailable = false) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['current-user'], { is_active: true, permissions })
  client.setQueryData(['model', 7], { id: 7, model_name: 'SampleModel', updated_at: '2026-03-01T00:00:00Z' })
  client.setQueryData(['admin-models', 'board', false, { search: '' }], [
    { id: 7, model_name: 'BoardModel', status: 'active', updated_at: '2026-03-01T00:00:00Z' },
  ])
  client.setQueryData(['startup-commands', 7], { main: { standard: { A3: 'sample command' } } })
  client.setQueryData(['code-metrics-overview', 30], {
    has_data: true, metrics: { total_files: 257, total_functions: 464, total_loc: 982 },
  })
  client.setQueryData(['upstream-test', 'overview'], { available: upstreamAvailable })
  try {
    return renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/models/:id" element={<ModelDetail />} />
            <Route path="/admin/model-board-config" element={<ModelBoardConfig />} />
            <Route path="/code-metrics" element={<CodeMetricsBoard />} />
            <Route path="/upstream-test" element={<UpstreamTest />} />
            <Route path="/upstream-test/feature-review" element={<UpstreamFeatureReview />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  } finally {
    client.clear()
  }
}

it('keeps the model visible but hides cached startup commands without independent access', () => {
  const readOnly = renderPage('/models/7', ['model.read'])
  expect(readOnly).toContain('SampleModel')
  expect(readOnly).not.toContain('启动命令')
  expect(renderPage('/models/7', ['model.read', 'model.commands'])).toContain('vLLM 启动命令')
})

it('allows board configuration search independently of model reports and editing', () => {
  const path = '/admin/model-board-config'
  const readOnly = renderPage(path, ['config.model.read'])
  expect(readOnly).toContain('搜索模型名称')
  expect(readOnly).toContain('BoardModel')
  expect(readOnly).not.toContain('报告管理')
  expect(readOnly).not.toContain('创建模型')
  expect(readOnly).not.toContain('编辑')
  expect(readOnly).not.toContain('删除')
  const editor = renderPage(path, ['config.model.read', 'model.read', 'model.edit'])
  expect(editor).toContain('报告管理')
  expect(editor).toContain('创建模型')
  expect(editor).toContain('编辑')
  expect(editor).not.toContain('删除')
})

it('keeps aggregate code metrics visible and checks detail, sync and export separately', () => {
  const readOnly = renderPage('/code-metrics', ['code.read'])
  expect(readOnly).toContain('文件总数')
  expect(readOnly).toContain('257')
  expect(readOnly).not.toContain('点击查看文件列表')
  expect(readOnly).not.toContain('点击查看函数列表')
  expect(readOnly).not.toContain('手动采集')
  expect(readOnly).not.toContain('导出 CSV')
  const details = renderPage('/code-metrics', ['code.read', 'code.detail'])
  expect(details).toContain('点击查看文件列表')
  expect(details).toContain('点击查看函数列表')
  expect(details).not.toContain('手动采集')
  expect(details).not.toContain('导出 CSV')
  expect(renderPage('/code-metrics', ['code.read', 'code.sync'])).toContain('手动采集')
  expect(renderPage('/code-metrics', ['code.read', 'code.export'])).toContain('导出 CSV')
})

it.each([true, false])('checks sync on the upstream overview (available: %s)', (available) => {
  expect(renderPage('/upstream-test', ['upstream.read'], available)).not.toContain('立即同步')
  expect(renderPage('/upstream-test', ['upstream.read', 'upstream.sync'], available)).toContain('立即同步')
})

it('requires feature review access even on direct navigation', () => {
  const path = '/upstream-test/feature-review'
  expect(renderPage(path, ['upstream.read', 'upstream.sync'])).not.toContain('请输入特性')
  expect(renderPage(path, ['upstream.read', 'upstream.review'])).toContain('请输入特性')
})
