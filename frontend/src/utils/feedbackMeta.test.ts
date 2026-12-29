import { describe, expect, it } from 'vitest'
import {
  FEEDBACK_CATEGORIES,
  FEEDBACK_CATEGORY_MAP,
  FEEDBACK_STATUSES,
  FEEDBACK_STATUS_MAP,
  detectBrowserSummary,
  formatCurrentPagePath,
} from './feedbackMeta'

describe('feedbackMeta helpers', () => {
  it('exposes complete category and status metadata maps', () => {
    expect(FEEDBACK_CATEGORIES.map((c) => c.value)).toEqual(['feature', 'bug', 'ux', 'other'])
    for (const c of FEEDBACK_CATEGORIES) {
      expect(FEEDBACK_CATEGORY_MAP[c.value]).toEqual(c)
    }

    expect(FEEDBACK_STATUSES.map((s) => s.value)).toEqual([
      'pending',
      'in_progress',
      'adopted',
      'resolved',
      'closed',
    ])
    for (const s of FEEDBACK_STATUSES) {
      expect(FEEDBACK_STATUS_MAP[s.value]).toEqual(s)
    }
  })

  it('detects common browsers and operating systems concisely', () => {
    expect(
      detectBrowserSummary(
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0',
      ),
    ).toBe('Edge 131 · Windows')

    expect(
      detectBrowserSummary(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/132.0.0.0 Safari/537.36',
      ),
    ).toBe('Chrome 132 · macOS')

    expect(
      detectBrowserSummary(
        'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0',
      ),
    ).toBe('Firefox 133 · Linux')
  })

  it('formats and bounds the current page path', () => {
    expect(formatCurrentPagePath('/ci/workflow-status', '?branch=main')).toBe('/ci/workflow-status?branch=main')
    expect(formatCurrentPagePath('', '')).toBe('/')
    expect(formatCurrentPagePath(`/${'a'.repeat(300)}`, '')).toHaveLength(255)
  })
})
