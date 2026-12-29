import dayjs from 'dayjs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getTodayKey, msUntilNextMidnight, subscribeDayRollover } from './useCurrentDay'

describe('useCurrentDay rollover helpers', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('computes milliseconds until next local midnight with a small safety buffer', () => {
    const now = dayjs('2026-12-29T23:59:50')
    expect(msUntilNextMidnight(now)).toBe(10_250)
  })

  it('triggers rollover right after local midnight and cleans up listeners on unsubscribe', () => {
    vi.setSystemTime(new Date(2026, 11, 29, 23, 59, 50))
    let currentDay = getTodayKey()
    expect(currentDay).toBe('2026-12-29')

    let triggerFocus: (() => void) | undefined
    let triggerVisible: (() => void) | undefined
    const removeFocus = vi.fn()
    const removeVisibility = vi.fn()

    const unsubscribe = subscribeDayRollover(
      () => {
        const nextDay = getTodayKey()
        if (nextDay !== currentDay) {
          currentDay = nextDay
        }
      },
      {
        addFocusListener: (cb) => {
          triggerFocus = cb
          return removeFocus
        },
        addVisibilityListener: (cb) => {
          triggerVisible = cb
          return removeVisibility
        },
      },
    )

    vi.advanceTimersByTime(11_000)
    expect(currentDay).toBe('2026-12-30')

    // Simulate returning to a background tab the next morning
    vi.setSystemTime(new Date(2026, 11, 31, 8, 30, 0))
    triggerVisible?.()
    expect(currentDay).toBe('2026-12-31')

    // Simulate window focus after another day passes
    vi.setSystemTime(new Date(2027, 0, 1, 9, 0, 0))
    triggerFocus?.()
    expect(currentDay).toBe('2027-01-01')

    unsubscribe()
    expect(removeFocus).toHaveBeenCalledTimes(1)
    expect(removeVisibility).toHaveBeenCalledTimes(1)
  })
})
