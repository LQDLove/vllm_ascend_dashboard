import type { UpgradeKind, UpgradeRecord, UpgradeTrack } from '../services/main2main'
import { formatTimezone } from './timezone'

const upstream = 'https://github.com/vllm-project/vllm'
export const dayMs = 86_400_000
// Each boundary is exclusive. A merge exactly 24 hours later is already 1Day.
export const guideDays = [1, 2, 4] as const
export const levels = ['0Day', '1Day', '3Day', '3Day+'] as const
export type TimedUpgrade = UpgradeRecord & { to_time: string; lagMs: number; tier: number }

export const pullUrl = (row: UpgradeRecord) =>
  `https://github.com/vllm-project/vllm-ascend/pull/${row.pr_number}`

export const targetUrl = (row: UpgradeRecord) =>
  `${upstream}/commit/${encodeURIComponent(row.upstream_sha || row.to_ref)}`

export const refUrl = (kind: UpgradeKind, value: string, time: string | null) => {
  const path = kind === 'commit' ? 'commit' : time ? 'releases/tag' : 'tree'
  return `${upstream}/${path}/${encodeURIComponent(value)}`
}

export const compareUrl = (from: string, to: string) =>
  `${upstream}/compare/${encodeURIComponent(from)}...${encodeURIComponent(to)}`

function formatDuration(diff: number) {
  if (diff < 60000) return '< 1 分钟'
  const minutes = Math.round(diff / 60000)
  const days = Math.floor(minutes / 1440)
  const hours = Math.floor(minutes / 60) % 24
  return [days && `${days} 天`, hours && `${hours} 小时`, minutes % 60 && `${minutes % 60} 分`]
    .filter(Boolean).join(' ')
}

export function exactDuration(ms: number) {
  const s = Math.floor(ms / 1000)
  const values = [Math.floor(s / 86400), Math.floor(s / 3600) % 24, Math.floor(s / 60) % 60, s % 60]
  return values.map((value, i) => value && value + ['天', '小时', '分', '秒'][i]).filter(Boolean).join(' ') || '0秒'
}

function durationMs(row: UpgradeRecord) {
  return !row.is_rollback && row.to_time ? Date.parse(row.merged_at) - Date.parse(row.to_time) : NaN
}

export function elapsed(row: UpgradeRecord) {
  const ms = durationMs(row)
  if (!Number.isFinite(ms)) return '—'
  if (ms < 0) return '提前合入'
  // Rounding 23:59:59 to one day would contradict the 0Day badge.
  const rounded = Math.round(ms / 60000) * 60000
  if (guideDays.some(days => ms < days * dayMs && rounded >= days * dayMs)) return exactDuration(ms)
  return formatDuration(ms)
}

export function baselineInterval(row: UpgradeRecord) {
  if (row.is_rollback || !row.from_time || !row.to_time) return '—'
  const ms = Date.parse(row.to_time) - Date.parse(row.from_time)
  return Number.isFinite(ms) && ms >= 0 ? formatDuration(ms) : '—'
}

export function timedUpgrade(row: UpgradeRecord): TimedUpgrade | null {
  const lagMs = durationMs(row)
  if (!row.to_time || !Number.isFinite(lagMs) || lagMs < 0) return null
  const tier = guideDays.filter(days => lagMs >= days * dayMs).length
  return { ...row, to_time: row.to_time, lagMs, tier }
}

export function tierCounts(rows: TimedUpgrade[]) {
  const counts = levels.map(() => 0)
  for (const row of rows) counts[row.tier]++
  return counts
}

export function recentDates(syncedAt: string, days: number) {
  const end = Date.parse(syncedAt)
  return [end - (days - 1) * dayMs, end].map(t => formatTimezone(t, 'YYYY-MM-DD'))
}

export function historyDates(syncedAt: string, rows: UpgradeRecord[]) {
  // Use the same range for both tabs, including rollbacks and untimed upgrades.
  const sync = Date.parse(syncedAt)
  const times = rows.map(row => Date.parse(row.merged_at))
  return [Math.min(sync, ...times), Math.max(sync, ...times)].map(t => formatTimezone(t, 'YYYY-MM-DD'))
}

export function commitLag(track: UpgradeTrack) {
  if (track.behind == null || track.behind <= 0 || !track.time) return null
  const diff = Date.parse(track.latest_time) - Date.parse(track.time)
  return Number.isFinite(diff) && diff >= 0 ? formatDuration(diff) : null
}

export function historySummary(rows: UpgradeRecord[]) {
  const rollbacks = rows.filter(row => row.is_rollback).length
  const upgrades = rows.length - rollbacks
  return rollbacks ? `${upgrades} 次升级 · ${rollbacks} 次回退` : `${upgrades} 次升级`
}

export function matchUpgrade(row: UpgradeRecord, query: string, dates: string[]) {
  const term = query.trim().toLowerCase()
  if (/^#\d+$/.test(term)) {
    if (row.pr_number !== Number(term.slice(1))) return false
  } else if (term && ![row.pr_number, row.from_ref, row.to_ref, row.author, row.upstream_pr_number, row.upstream_sha]
    .some(value => value != null && String(value).toLowerCase().includes(term))) return false
  if (!dates.length) return true
  const date = formatTimezone(row.merged_at, 'YYYY-MM-DD')
  return date >= dates[0] && date <= dates[1]
}
