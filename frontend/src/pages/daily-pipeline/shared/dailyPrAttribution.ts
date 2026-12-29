import { confirmedPrLink, derivePRDetails, derivePRSummary } from '../../../components/ciAnalysisHelpers'
import type { Advice } from '../../../services/dailyAnalysis'

export function dailyPrSummary(data: Advice) {
  const loc = data.localization
  if (!loc) return null
  // Daily stores the verdict on localization, not classification. Old turns weren't checked.
  const checked = loc.attribution_checked === true
  const summary = derivePRSummary({
    category: data.classification?.category ?? '',
    summary: loc.summary,
    pr_verdict: checked ? loc.pr_verdict ?? 'inconclusive' : 'inconclusive',
    culprit_pr_url: checked ? loc.culprit_pr_url ?? undefined : undefined,
  })
  return summary && !checked ? { ...summary, label: '未核验' } : summary
}

export function dailyPrDetails(data: Advice) {
  const loc = data.localization
  const summary = dailyPrSummary(data)
  const candidates = Array.isArray(loc?.candidate_prs) ? loc.candidate_prs : []
  const confirmed = summary?.verdict === 'confirmed' && candidates.find(pr =>
    confirmedPrLink(summary.verdict, pr?.url)?.url.toLowerCase() === summary.prUrl.toLowerCase(),
  )
  const details = derivePRDetails(summary, {
    attribution_checked: loc?.attribution_checked,
    candidate_prs: candidates.map(pr => ({ ...pr, reason: pr?.detail, caveat: pr?.caveat ?? undefined })),
  })
  return { ...details, confirmedDetail: confirmed ? confirmed.detail : undefined }
}
