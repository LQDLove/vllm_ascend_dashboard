import { useCallback, useEffect, useState } from 'react'
import dayjs from 'dayjs'

const MAX_MIDNIGHT_DELAY_MS = 24 * 60 * 60 * 1000
const FALLBACK_POLL_MS = 60_000

export const getTodayKey = (now = dayjs()): string => now.format('YYYY-MM-DD')

export const msUntilNextMidnight = (now = dayjs()): number => {
  const nextMidnight = now.add(1, 'day').startOf('day')
  const diff = nextMidnight.diff(now) + 250
  return Math.min(MAX_MIDNIGHT_DELAY_MS, Math.max(250, diff))
}

export interface DayRolloverEnvironment {
  setTimeout: typeof globalThis.setTimeout
  clearTimeout: typeof globalThis.clearTimeout
  setInterval: typeof globalThis.setInterval
  clearInterval: typeof globalThis.clearInterval
  addFocusListener?: (cb: () => void) => () => void
  addVisibilityListener?: (cb: () => void) => () => void
}

/**
 * Subscribe to local calendar day transitions across midnight, periodic
 * wakeups, window focus, and tab visibility changes.
 */
export function subscribeDayRollover(
  onCheck: () => void,
  env?: Partial<DayRolloverEnvironment>,
): () => void {
  const scheduleTimeout = env?.setTimeout ?? globalThis.setTimeout.bind(globalThis)
  const cancelTimeout = env?.clearTimeout ?? globalThis.clearTimeout.bind(globalThis)
  const scheduleInterval = env?.setInterval ?? globalThis.setInterval.bind(globalThis)
  const cancelInterval = env?.clearInterval ?? globalThis.clearInterval.bind(globalThis)

  let midnightTimer: ReturnType<typeof setTimeout> | null = null
  const scheduleMidnight = () => {
    midnightTimer = scheduleTimeout(() => {
      onCheck()
      scheduleMidnight()
    }, msUntilNextMidnight())
  }
  scheduleMidnight()

  const fallbackTimer = scheduleInterval(onCheck, FALLBACK_POLL_MS)

  const removeFocus = env?.addFocusListener
    ? env.addFocusListener(onCheck)
    : (() => {
        if (typeof window === 'undefined') return undefined
        window.addEventListener('focus', onCheck)
        return () => window.removeEventListener('focus', onCheck)
      })()

  const removeVisibility = env?.addVisibilityListener
    ? env.addVisibilityListener(onCheck)
    : (() => {
        if (typeof document === 'undefined') return undefined
        const handleVisibilityChange = () => {
          if (document.visibilityState === 'visible') {
            onCheck()
          }
        }
        document.addEventListener('visibilitychange', handleVisibilityChange)
        return () => document.removeEventListener('visibilitychange', handleVisibilityChange)
      })()

  return () => {
    if (midnightTimer !== null) {
      cancelTimeout(midnightTimer)
    }
    cancelInterval(fallbackTimer)
    removeFocus?.()
    removeVisibility?.()
  }
}

/**
 * Tracks the current local calendar day (`YYYY-MM-DD`) and automatically updates
 * across midnight, tab focus/visibility return, and periodic wakeups so relative
 * date presets ("今天" / "近 7 天" / "近 30 天") stay live without manual clicks.
 */
export function useCurrentDay(): {
  currentDay: string
  syncCurrentDay: () => string
} {
  const [currentDay, setCurrentDay] = useState<string>(() => getTodayKey())

  const syncCurrentDay = useCallback(() => {
    const nextDay = getTodayKey()
    setCurrentDay((prev) => (prev === nextDay ? prev : nextDay))
    return nextDay
  }, [])

  useEffect(() => {
    if (typeof window === 'undefined') return undefined
    return subscribeDayRollover(syncCurrentDay)
  }, [syncCurrentDay])

  return { currentDay, syncCurrentDay }
}
