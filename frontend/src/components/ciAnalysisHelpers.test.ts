import { describe, expect, it } from 'vitest'
import {
  confirmedPrLink,
  derivePRDetails,
  derivePRSummary,
  isUnlocatedCodeIssue,
  type StructuredCandidatePR,
} from './ciAnalysisHelpers'

const url = 'https://github.com/vllm-project/vllm-ascend/pull/27832'
const evidence = [{ kind: 'log', url: '', detail: 'Failure at model_runner.py:85' }]
const candidate: StructuredCandidatePR = { url, confidence: 'high', reason: 'Changed the failing path', evidence }
const classification = { category: 'code', summary: 'Regression', culprit_pr_url: url }
const checked = { attribution_checked: true, candidate_prs: [candidate] }

describe('CI PR attribution', () => {
  it.each(['inconclusive', 'suspected', 'not_applicable', 'unknown', undefined])(
    'never promotes an explicit URL or a leading candidate for verdict %s',
    verdict => {
      const result = derivePRSummary({ ...classification, pr_verdict: verdict }, checked)
      expect(confirmedPrLink(verdict, url)).toBeNull()
      expect(result).toMatchObject({ prUrl: '', prNumber: null })
      expect(result?.verdict).not.toBe('confirmed')
      expect(JSON.stringify(result)).not.toContain('bisect')
    },
  )

  it.each(['', 'javascript:alert(1)', url + '/files', url + 'oops', url.replace('27832', '0'),
    url.replace('github.com', 'github.com.invalid'), url.replace('vllm-ascend', '..')])(
    'requires a valid explicit GitHub PR URL, never a fallback for "%s"',
    invalid => {
      const result = derivePRSummary({ ...classification, pr_verdict: 'confirmed', culprit_pr_url: invalid }, checked)
      expect(result).toMatchObject({ verdict: 'inconclusive', prUrl: '', prNumber: null })
    },
  )

  it('keeps only the evidence for the explicitly confirmed PR, even when it is not first', () => {
    const result = derivePRSummary({ ...classification, pr_verdict: 'confirmed', culprit_pr_url: url + '/' })
    expect(result).toMatchObject({ verdict: 'confirmed', prUrl: url, prNumber: '27832' })
    const other = { ...candidate, url: url + '1', evidence: [{ ...evidence[0], detail: 'unrelated' }] }
    expect(derivePRDetails(result, { ...checked, candidate_prs: [other, candidate] })).toEqual({
      leads: [], confirmedEvidence: evidence,
    })
  })

  it('hides unchecked legacy candidates and inapplicable PRs', () => {
    const legacy = { candidate_prs: [candidate] }
    const result = derivePRSummary({ category: 'code', summary: 'Fixed in #27832' }, legacy)
    expect(result?.verdict).toBe('inconclusive')
    expect(derivePRDetails(result, legacy).leads).toEqual([])
    expect(derivePRDetails(derivePRSummary({ ...classification, pr_verdict: 'not_applicable' }), checked).leads).toEqual([])
  })

  it('shows only distinct, checked and evidenced leads, up to two', () => {
    const result = derivePRSummary({ ...classification, pr_verdict: 'suspected' })
    const candidates = [
      { ...candidate, url: 'https://example.com/test' },
      { ...candidate, url: url + '1', confidence: 'low' },
      { ...candidate, url: url + '2', evidence: [] },
      { ...candidate, url: url + '3', evidence: [{ ...evidence[0], detail: ' ' }] },
      { ...candidate, url: url + '4', reason: '' },
      candidate,
      { ...candidate, url: url.toUpperCase() + '/' },
      { ...candidate, url: url + '5', confidence: 'medium' },
      { ...candidate, url: url + '6' },
    ]
    const details = derivePRDetails(result, { ...checked, candidate_prs: candidates })
    expect(details.leads.map(pr => pr.url)).toEqual([url, url + '5'])
    expect(details.confirmedEvidence).toEqual([])
  })

  it('uses distinct labels for suspected and confirmed PRs', () => {
    const suspected = { ...classification, pr_verdict: 'suspected' }
    expect(derivePRSummary(suspected)).toMatchObject({ label: '未证实', prUrl: '' })
    expect(derivePRSummary({ ...classification, pr_verdict: 'confirmed' })).toMatchObject({
      label: '已确认', prUrl: url,
    })
  })

  it('rates code attribution by confirmation, not candidate count', () => {
    const row = {
      problem_category: '代码问题', secondary_categories: [], candidate_prs: [candidate],
      pr_verdict: 'suspected', culprit_pr_url: url,
    }
    expect(isUnlocatedCodeIssue(row)).toBe(true)
    expect(isUnlocatedCodeIssue({ ...row, problem_category: 'environment', secondary_categories: ['code'] })).toBe(true)
    expect(isUnlocatedCodeIssue({ ...row, problem_category: 'environment' })).toBe(false)
    const confirmed = { ...row, pr_verdict: 'confirmed', candidate_prs: [] }
    expect(isUnlocatedCodeIssue(confirmed)).toBe(false)
    expect(isUnlocatedCodeIssue({ ...confirmed, outcome: 'unlocated' })).toBe(true)
  })
})
