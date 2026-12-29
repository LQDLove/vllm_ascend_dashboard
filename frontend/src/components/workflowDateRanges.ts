import dayjs, { type Dayjs } from 'dayjs'

export type RelativeDatePreset = 'today' | '7d' | '30d' | 'all'
export type DateFilterMode = 'recent_day' | 'recent_week' | 'recent_month' | 'custom' | 'all'

export type StoredDateRange = {
  start: string | null
  end: string | null
}

export interface WorkflowDateFilterPreferences {
  dateFilterMode?: DateFilterMode
  dateRange?: StoredDateRange | null
}

export const getDateRangeForPreset = (
  preset: RelativeDatePreset,
  baseDate = dayjs(),
): [Dayjs, Dayjs] | null => {
  if (preset === 'today') {
    return [baseDate.startOf('day'), baseDate.endOf('day')]
  }
  if (preset === '7d') {
    return [baseDate.subtract(6, 'day').startOf('day'), baseDate.endOf('day')]
  }
  if (preset === '30d') {
    return [baseDate.subtract(29, 'day').startOf('day'), baseDate.endOf('day')]
  }
  return null
}

export const presetToDateFilterMode = (preset: RelativeDatePreset): DateFilterMode => {
  if (preset === 'today') return 'recent_day'
  if (preset === '7d') return 'recent_week'
  if (preset === '30d') return 'recent_month'
  return 'all'
}

export const dateFilterModeToPreset = (mode: DateFilterMode): RelativeDatePreset | 'custom' => {
  if (mode === 'recent_day') return 'today'
  if (mode === 'recent_week') return '7d'
  if (mode === 'recent_month') return '30d'
  if (mode === 'all') return 'all'
  return 'custom'
}

export const getDateRangeForMode = (
  mode: DateFilterMode,
  baseDate = dayjs(),
): [Dayjs, Dayjs] | null => {
  if (mode === 'recent_day') {
    return getDateRangeForPreset('today', baseDate)
  }
  if (mode === 'recent_week') {
    return getDateRangeForPreset('7d', baseDate)
  }
  if (mode === 'recent_month') {
    return getDateRangeForPreset('30d', baseDate)
  }
  return null
}

export function getInitialDateFilterMode(
  preferences: WorkflowDateFilterPreferences,
  baseDate = dayjs(),
): DateFilterMode {
  if (preferences.dateFilterMode) return preferences.dateFilterMode
  if (preferences.dateRange === null) return 'all'
  // 无偏好时默认显示全部：nightly 运行多归属凌晨/昨日，
  // 默认"只看今天"会让看板看起来没有数据。
  if (!preferences.dateRange?.start && !preferences.dateRange?.end) return 'all'

  const start = preferences.dateRange.start ? dayjs(preferences.dateRange.start) : null
  const end = preferences.dateRange.end ? dayjs(preferences.dateRange.end) : null
  if (start?.isSame(baseDate, 'day') && end?.isSame(baseDate, 'day')) return 'recent_day'
  if (start?.isSame(baseDate.subtract(6, 'day'), 'day') && end?.isSame(baseDate, 'day')) return 'recent_week'
  if (start?.isSame(baseDate.subtract(29, 'day'), 'day') && end?.isSame(baseDate, 'day')) return 'recent_month'
  return 'custom'
}

export function getInitialCustomDateRange(
  preferences: WorkflowDateFilterPreferences,
  mode: DateFilterMode,
): [Dayjs | null, Dayjs | null] | null {
  if (mode !== 'custom' || !preferences.dateRange) return null
  return [
    preferences.dateRange.start ? dayjs(preferences.dateRange.start) : null,
    preferences.dateRange.end ? dayjs(preferences.dateRange.end) : null,
  ]
}
