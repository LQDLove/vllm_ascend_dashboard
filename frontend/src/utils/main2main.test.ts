import { describe, expect, it } from 'vitest'
import type { UpgradeRecord, UpgradeTrack } from '../services/main2main'
import {
  baselineInterval, commitLag, compareUrl, elapsed, exactDuration, historyDates, historySummary, levels,
  matchUpgrade, pullUrl, recentDates, refUrl, targetUrl, tierCounts, timedUpgrade,
} from './main2main'

const record: UpgradeRecord = {
  kind: 'commit', is_rollback: false, merge_sha: 'd'.repeat(40), pr_number: 28862, author: 'submitter-dev',
  from_ref: 'a2bf3a188a584643c9e5ef558afa33badbae3959',
  to_ref: '15ed2a49b51113cbb94e5f10b1c2ad35ef31a034',
  from_time: '2026-12-26T16:20:11Z', to_time: '2026-12-27T15:38:06Z', merged_at: '2026-12-28T03:33:03Z',
}

const track: UpgradeTrack = {
  ref: record.to_ref, time: record.to_time, merge_sha: record.merge_sha,
  latest_ref: '8cd4b9d1f3ca63b9f33278d9d1c36b20ec389d2e', latest_time: '2026-12-28T14:51:42+08:00',
  behind: 23, checked_at: '2026-12-28T06:54:38Z',
}

describe('Main2Main 升级', () => {
  it('links to full upstream refs and the correct compare direction', () => {
    const root = 'https://github.com/vllm-project/vllm'
    expect(refUrl('commit', record.to_ref, record.to_time)).toBe(`${root}/commit/${record.to_ref}`)
    expect(refUrl('tag', 'v0.36.0', record.to_time)).toBe(`${root}/releases/tag/v0.36.0`)
    expect(refUrl('tag', 'v0.36.0rc1', null)).toBe(`${root}/tree/v0.36.0rc1`)
    expect(compareUrl(record.from_ref, record.to_ref))
      .toBe(`${root}/compare/${record.from_ref}...${record.to_ref}`)
  })

  it('uses the target timestamp and never fabricates a duration', () => {
    expect(elapsed(record)).toBe('11 小时 55 分')
    expect(elapsed({ ...record, to_time: null })).toBe('—')
    expect(elapsed({ ...record, merged_at: record.from_time! })).toBe('提前合入')
    expect(elapsed({ ...record, merged_at: '2026-12-27T13:55:35Z', to_time: '2026-12-25T10:21:27Z' }))
      .toBe('2 天 3 小时 34 分')
  })

  it('measures lag between the two upstream commits, independently of merge and check times', () => {
    expect(commitLag(track)).toBe('15 小时 14 分')
    expect(commitLag({ ...track, latest_time: '2026-12-27T15:38:31Z' })).toBe('< 1 分钟')
    expect(commitLag({ ...track, latest_time: '2026-12-30T16:38:06Z' })).toBe('3 天 1 小时')
  })

  it('does not report a false time lag for synced, divergent, missing or reversed data', () => {
    expect(commitLag({ ...track, behind: 0 })).toBeNull()
    expect(commitLag({ ...track, behind: null })).toBeNull()
    expect(commitLag({ ...track, time: null })).toBeNull()
    expect(commitLag({ ...track, latest_time: 'invalid' })).toBeNull()
    expect(commitLag({ ...track, latest_time: record.from_time! })).toBeNull()
  })

  it('keeps a rollback searchable but excludes it from upgrade counts and durations', () => {
    const rollback: UpgradeRecord = {
      ...record, kind: 'tag', is_rollback: true, pr_number: 16949, from_ref: 'v0.29.0', to_ref: 'v0.28.0',
      to_time: '2026-08-26T09:46:30Z', merged_at: '2026-09-20T04:54:16Z',
    }
    const upgrade = { ...rollback, is_rollback: false, pr_number: 17004, from_ref: 'v0.28.0', to_ref: 'v0.29.0' }
    const rows = [upgrade, rollback]
    expect(elapsed(rollback)).toBe('—')
    expect(historySummary(rows)).toBe('1 次升级 · 1 次回退')
    expect(historySummary(rows.filter(row => matchUpgrade(row, '#16949', [])))).toBe('0 次升级 · 1 次回退')
    expect(historySummary([upgrade])).toBe('1 次升级')
  })

  it('filters by PR, author or either ref and includes the entire Beijing date', () => {
    const row = { ...record, merged_at: '2026-12-27T16:00:00Z' }
    for (const query of ['#28862', 'submitter', 'a2BF', '15ed']) {
      expect(matchUpgrade(row, query, ['2026-12-28', '2026-12-28'])).toBe(true)
    }
    expect(matchUpgrade(row, '', ['2026-12-27', '2026-12-27'])).toBe(false)
    expect(matchUpgrade(row, 'unknown', [])).toBe(false)
  })

  it('keeps #PR exact even when a SHA or the upstream PR contains that number', () => {
    const row = { ...record, from_ref: '8983abc', upstream_pr_number: 8983 }
    expect(matchUpgrade(row, '#8983', [])).toBe(false)
    expect(matchUpgrade(row, '#2886', [])).toBe(false)
    expect(matchUpgrade(row, '8983', [])).toBe(true)
    expect(matchUpgrade(row, ' #28862 ', [])).toBe(true)
  })

  it('distinguishes the baseline interval from the PR duration and supports a missing start', () => {
    expect(baselineInterval(record)).toBe('23 小时 18 分')
    const noStart = { ...record, from_time: null }
    expect(baselineInterval(noStart)).toBe('—')
    expect(exactDuration(timedUpgrade(noStart)!.lagMs)).toBe('11小时 54分 57秒')
    expect(baselineInterval({ ...record, from_time: record.merged_at })).toBe('—')
  })

  it('applies exclusive 24/48/96h limits to actual elapsed time before any rounding', () => {
    const samples = [0, 86400 - 1, 86400, 172800 - 1, 172800, 345600 - 1, 345600, 8 * 86400]
    const rows = samples.map(seconds => timedUpgrade({
      ...record, merged_at: new Date(Date.parse(record.to_time!) + seconds * 1000).toISOString(),
    })!)
    expect(rows.map(row => levels[row.tier])).toEqual([
      '0Day', '0Day', '1Day', '1Day', '3Day', '3Day', '3Day+', '3Day+',
    ])
    expect(tierCounts(rows)).toEqual([2, 2, 2, 2])
    expect(tierCounts([])).toEqual([0, 0, 0, 0])
    expect(rows.slice(1, 7).map(elapsed)).toEqual([
      '23小时 59分 59秒', '1 天', '1天 23小时 59分 59秒', '2 天', '3天 23小时 59分 59秒', '4 天',
    ])
  })

  it('keeps rollbacks, missing dates and early merges out of chart samples', () => {
    expect(timedUpgrade({ ...record, is_rollback: true })).toBeNull()
    expect(timedUpgrade({ ...record, to_time: null })).toBeNull()
    expect(timedUpgrade({ ...record, to_time: 'invalid' })).toBeNull()
    expect(timedUpgrade({ ...record, merged_at: record.from_time! })).toBeNull()
  })

  it('uses the snapshot date in Beijing for the inclusive preset range', () => {
    expect(recentDates('2026-12-27T16:00:01Z', 30)).toEqual(['2026-11-29', '2026-12-28'])
    expect(recentDates('2026-12-31T16:00:00Z', 7)).toEqual(['2026-12-26', '2027-01-01'])
  })

  it('carries the entire history across upgrade types into the custom range', () => {
    const tag: UpgradeRecord = { ...record, kind: 'tag', to_time: null, merged_at: '2026-04-06T16:00:00Z' }
    const sync = '2026-12-28T07:50:10Z'
    expect(historyDates(sync, [tag, record])).toEqual(['2026-04-07', '2026-12-28'])
    expect(historyDates(sync, [])).toEqual(['2026-12-28', '2026-12-28'])
  })

  it('links chart points to the upstream commit and the matching Ascend PR', () => {
    const tag: UpgradeRecord = { ...record, kind: 'tag', to_ref: 'v0.36.0', upstream_sha: 'f'.repeat(40) }
    expect(targetUrl(tag)).toBe(`https://github.com/vllm-project/vllm/commit/${tag.upstream_sha}`)
    expect(targetUrl(record)).toBe(`https://github.com/vllm-project/vllm/commit/${record.to_ref}`)
    expect(pullUrl(record)).toBe('https://github.com/vllm-project/vllm-ascend/pull/28862')
  })
})
