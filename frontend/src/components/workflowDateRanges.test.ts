import dayjs from 'dayjs'
import { describe, expect, it } from 'vitest'

import {
  dateFilterModeToPreset,
  getDateRangeForMode,
  getDateRangeForPreset,
  getInitialDateFilterMode,
  presetToDateFilterMode,
} from './workflowDateRanges'
import { buildPresetRange, detectPresetFromRange } from './ciReportHelpers'

describe('workflowDateRanges dynamic presets', () => {
  it('recomputes today, 7d, and 30d ranges relative to the current day across midnight', () => {
    const dec29 = dayjs('2026-12-29')
    const dec30 = dayjs('2026-12-30')

    const todayBefore = getDateRangeForPreset('today', dec29)
    const todayAfter = getDateRangeForPreset('today', dec30)
    expect(todayBefore?.[0].format('YYYY-MM-DD')).toBe('2026-12-29')
    expect(todayBefore?.[1].format('YYYY-MM-DD')).toBe('2026-12-29')
    expect(todayAfter?.[0].format('YYYY-MM-DD')).toBe('2026-12-30')
    expect(todayAfter?.[1].format('YYYY-MM-DD')).toBe('2026-12-30')

    const weekAfter = getDateRangeForPreset('7d', dec30)
    expect(weekAfter?.[0].format('YYYY-MM-DD')).toBe('2026-12-24')
    expect(weekAfter?.[1].format('YYYY-MM-DD')).toBe('2026-12-30')

    const monthAfter = getDateRangeForPreset('30d', dec30)
    expect(monthAfter?.[0].format('YYYY-MM-DD')).toBe('2026-12-01')
    expect(monthAfter?.[1].format('YYYY-MM-DD')).toBe('2026-12-30')

    expect(getDateRangeForPreset('all', dec30)).toBeNull()
  })

  it('round-trips CIDatePreset and DateFilterMode including recent_month (30d)', () => {
    expect(presetToDateFilterMode('today')).toBe('recent_day')
    expect(presetToDateFilterMode('7d')).toBe('recent_week')
    expect(presetToDateFilterMode('30d')).toBe('recent_month')
    expect(presetToDateFilterMode('all')).toBe('all')

    expect(dateFilterModeToPreset('recent_day')).toBe('today')
    expect(dateFilterModeToPreset('recent_week')).toBe('7d')
    expect(dateFilterModeToPreset('recent_month')).toBe('30d')
    expect(dateFilterModeToPreset('all')).toBe('all')
    expect(dateFilterModeToPreset('custom')).toBe('custom')

    const range = getDateRangeForMode('recent_month', dayjs('2026-12-30'))
    expect(range?.[0].format('YYYY-MM-DD')).toBe('2026-12-01')
    expect(range?.[1].format('YYYY-MM-DD')).toBe('2026-12-30')
  })

  it('infers recent_month from legacy stored 30-day date ranges', () => {
    const base = dayjs('2026-12-30')
    expect(
      getInitialDateFilterMode(
        { dateRange: { start: '2026-12-01', end: '2026-12-30' } },
        base,
      ),
    ).toBe('recent_month')
    expect(
      getInitialDateFilterMode({ dateFilterMode: 'recent_month', dateRange: null }, base),
    ).toBe('recent_month')
  })

  it('advances comprehensive report preset ranges with explicit baseDate', () => {
    const dec30 = dayjs('2026-12-30')
    const builtToday = buildPresetRange('today', dec30)
    expect(builtToday.start).toBe('2026-12-30 00:00:00')
    expect(builtToday.end).toBe('2026-12-30 23:59:59')
    expect(detectPresetFromRange(builtToday.range, false, dec30)).toBe('today')

    const built30d = buildPresetRange('30d', dec30)
    expect(built30d.start).toBe('2026-12-01 00:00:00')
    expect(built30d.end).toBe('2026-12-30 23:59:59')
    expect(detectPresetFromRange(built30d.range, false, dec30)).toBe('30d')
  })
})
