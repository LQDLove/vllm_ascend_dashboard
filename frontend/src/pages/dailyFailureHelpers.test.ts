import { describe, expect, it } from 'vitest'
import type { DailyFailureJob } from '../services/ci'
import communityPages from '../communityPages.json'
import { canVisit, firstAllowedPage, permissionCheck } from '../utils/routeAccess'
import { canEditDailyFailure, changedFailureFields } from './dailyFailureHelpers'

const member = { username: 'alice', role: 'user' }
const own = ['ci.failure.read', 'ci.failure.update']
const defaults = [...own, 'ci.failure.update_all', 'daily.overview.read', 'home.read', 'main2main.read',
  ...Object.values(communityPages).map(page => page.permission).filter(code => code !== 'ci.report.summary')]

describe('community failure tracking', () => {
  it('lands on the overview without granting access to CI or Daily details', () => {
    const can = permissionCheck(defaults)
    expect(firstAllowedPage(can)).toBe('/')
    expect(firstAllowedPage(can, '/ci')).toBe('/ci/nightly-cases')
    expect(canVisit('/ci/daily-report', can)).toBe(false)
    expect(canVisit('/ci/daily-report', permissionCheck([...defaults, 'ci.report.summary']))).toBe(true)
    expect(canVisit('/daily-pipeline/overview', can)).toBe(true)
    expect(canVisit('/daily-pipeline/collection/runs/1', can)).toBe(false)
    expect(canVisit('/ci/runs/1', can)).toBe(false)
  })

  it.each(['alice', 'bob', null])('checks single-row scope for owner %s', owner => {
    const row = { owner }
    expect(canEditDailyFailure(permissionCheck(defaults), member, row)).toBe(true)
    expect(canEditDailyFailure(permissionCheck(own), member, row)).toBe(owner === 'alice')
    expect(canEditDailyFailure(permissionCheck(['ci.failure.read', 'ci.failure.update_all']), member, row)).toBe(false)
    expect(canEditDailyFailure(permissionCheck(defaults), undefined, row)).toBe(false)
  })

  it('keeps admin editing separate from assignment and does not bypass missing update rights', () => {
    const admin = { ...member, role: 'admin' }
    expect(canEditDailyFailure(permissionCheck(own), admin, { owner: null })).toBe(true)
    expect(canEditDailyFailure(permissionCheck(['ci.failure.read']), admin, { owner: null })).toBe(false)
  })

  it('only patches changed values, including explicit clears, without overwriting other editors', () => {
    const job = {
      processing_status: '处理中', problem_category: '代码问题，环境问题', related_pr: '123',
      notes: 'old', processing_time: '2026-01-02T08:00:00+08:00', owner: 'bob',
    } as DailyFailureJob
    expect(changedFailureFields(job, {
      processing_status: '处理中', problem_category: '代码问题,环境问题', related_pr: null,
      notes: 'new', processing_time: '2026-01-02T00:00:00.000Z', is_ci_issue: false, closure_time: null,
    })).toEqual({ notes: 'new', related_pr: null, is_ci_issue: false })
  })
})
