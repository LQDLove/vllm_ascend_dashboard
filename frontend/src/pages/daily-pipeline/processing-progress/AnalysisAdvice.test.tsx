import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Advice, DailyPrCandidate } from '../../../services/dailyAnalysis'
import { dailyPrDetails } from '../shared/dailyPrAttribution'
import { DailyPrVerdict, LocalizationFinding } from './AnalysisAdvice'

const repository = 'vllm-project/vllm-ascend'
const url = (id: number) => `https://github.com/${repository}/pull/${id}`
const candidate = (id: number): DailyPrCandidate => ({
  url: url(id), detail: `改动 ${id}`, confidence: 'medium', caveat: '需验证触发条件',
  evidence: [
    { kind: 'log', url: `https://github.com/${repository}/actions/runs/1/job/2`, detail: '内存不足' },
    { kind: 'pr', url: url(id) + '/files', detail: `差异 ${id}` },
  ],
})
const report = (changes: Partial<NonNullable<Advice['localization']>> = {}): Advice => ({
  localization: {
    summary: '内存申请异常', missing_information: ['复现条件'], candidate_prs: [candidate(1), candidate(2)],
    attribution_checked: true, pr_verdict: 'confirmed', culprit_pr_url: url(2) + '/', ...changes,
  },
})

describe('Daily PR attribution in evaluation and analysis', () => {
  it('links only the checked culprit and its evidence, irrespective of candidate order', () => {
    const data = report()
    for (const view of [<DailyPrVerdict data={data} />, <LocalizationFinding data={data} />]) {
      const html = renderToStaticMarkup(view)
      expect(html).toContain('已确认')
      expect(html).toContain(`href="${url(2)}"`)
      expect(html).not.toContain(url(1))
      expect(html).not.toContain('排查线索')
    }
    expect(dailyPrDetails(data)).toEqual({
      confirmedDetail: '改动 2', confirmedEvidence: candidate(2).evidence, leads: [],
    })
  })

  it.each([
    { attribution_checked: false }, { attribution_checked: undefined }, { pr_verdict: undefined },
    { pr_verdict: 'suspected' }, { pr_verdict: 'inconclusive' }, { pr_verdict: 'not_applicable' },
    { culprit_pr_url: null }, { culprit_pr_url: url(2) + '/files' }, { culprit_pr_url: 'https://example.org/pull/2' },
  ] as const)('never uses the first candidate to fill a verdict: %o', changes => {
    const data = report(changes)
    for (const view of [<DailyPrVerdict data={data} />, <LocalizationFinding data={data} />]) {
      const html = renderToStaticMarkup(view)
      expect(html).not.toContain('已确认')
      expect(html).not.toContain('/pull/')
    }
  })

  it('keeps checked, distinct and supported leads collapsed, with a maximum of two', () => {
    const data = report({ pr_verdict: 'suspected', candidate_prs: [
      { ...candidate(1), confidence: 'low' }, { ...candidate(2), evidence: [] },
      candidate(3), candidate(3), candidate(4), candidate(5),
    ] })
    const html = renderToStaticMarkup(<LocalizationFinding data={data} />)
    expect(html).toContain('排查线索（未证实，2 条）')
    expect(html).toContain('aria-expanded="false"')
    expect(dailyPrDetails(data).leads).toMatchObject([
      { url: url(3), reason: '改动 3', caveat: '需验证触发条件' }, { url: url(4) },
    ])
    expect(dailyPrDetails(report({ pr_verdict: 'not_applicable' })).leads).toEqual([])
  })

  it('preserves historical context without treating unchecked candidates or unknown counts as verified', () => {
    const comparison = { repository, failed_sha: 'abcdef123', successful_sha: '123456789' }
    const data = report({ attribution_checked: undefined, pr_verdict: undefined, culprit_pr_url: undefined,
      comparisons: [{ ...comparison, commit_count: null }] })
    const html = renderToStaticMarkup(<LocalizationFinding data={data} />)
    expect(html).toContain('未核验')
    expect(html).toContain('复现条件')
    expect(html).toContain('内存申请异常')
    expect(html).not.toContain('排查线索')
    expect(html).not.toContain('个提交')
    const counted = report({ comparisons: [{ ...comparison, commit_count: 16 }] })
    expect(renderToStaticMarkup(<LocalizationFinding data={counted} />)).toContain('相差 16 个提交')
  })
})
