import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import pages from '../../communityPages.json'
import type { CommunityPage } from '../../utils/routeAccess'
import CommunityBoard from './CommunityBoard'
import { reports, summaryQuery, type SummaryRow } from './data'

function render(page: CommunityPage, row: SummaryRow) {
  const client = new QueryClient()
  client.setQueryData(summaryQuery(page.source).queryKey, [row])
  try {
    return renderToStaticMarkup(
      <QueryClientProvider client={client}><CommunityBoard page={page} /></QueryClientProvider>,
    )
  } finally {
    client.clear()
  }
}

it('only displays the declared summary columns on all community pages', () => {
  for (const page of Object.values(pages)) {
    const field = reports[page.source].fields.find(([, , format]) => !format)!
    const html = render(page, { [field[0]]: 'public-field', internal: 'private-field' })
    expect(html).toContain(page.title)
    expect(html).toContain('public-field')
    expect(html).not.toContain('private-field')
    expect(html).toContain('社区只读')
    expect(html).not.toMatch(/重跑|导出|分配|同步|配置|删除|编辑/)
  }
})

it('links to public GitHub IDs only, never to internal detail pages or server supplied URLs', () => {
  const html = render(pages['/ci/workflow-status'], {
    run_id: 123, pr_number: 45, github_url: 'https://example.org', duration_seconds: 0,
    started_at: '2026-01-01T00:00:00Z', conclusion: 'failure',
  })
  expect(html).toContain('https://github.com/vllm-project/vllm-ascend/actions/runs/123')
  expect(html).toContain('https://github.com/vllm-project/vllm-ascend/pull/45')
  expect(html).toContain('0 秒')
  expect(html).toContain('失败')
  expect(html).toContain('2026-01-01 08:00')
  expect(html).not.toMatch(/example\.org|\/ci\/runs\//)
})

it('distinguishes ratios from percentage points and preserves nulls', () => {
  expect(render(pages['/models'], { accuracy: 0.9512 })).toContain('95.12%')
  expect(render(pages['/code-metrics'], { dup_ratio: 2.31 })).toContain('2.31%')
  expect(render(pages['/test-board'], { pass_rate: null })).not.toContain('0.00%')
})
