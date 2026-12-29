import type { FeedbackCategory, FeedbackStatus } from '../services/feedback'

export interface FeedbackOptionMeta<T extends string> {
  value: T
  label: string
  color: string
  description: string
}

export const FEEDBACK_CATEGORIES: ReadonlyArray<FeedbackOptionMeta<FeedbackCategory>> = [
  {
    value: 'feature',
    label: '功能建议',
    color: 'blue',
    description: '新需求、流程优化或能力扩展',
  },
  {
    value: 'bug',
    label: '问题缺陷',
    color: 'error',
    description: '页面报错、数据异常或功能不可用',
  },
  {
    value: 'ux',
    label: '体验优化',
    color: 'purple',
    description: '交互卡顿、布局排版或易用性建议',
  },
  {
    value: 'other',
    label: '其他',
    color: 'default',
    description: '文档、权限或其他补充意见',
  },
]

export const FEEDBACK_STATUSES: ReadonlyArray<FeedbackOptionMeta<FeedbackStatus>> = [
  { value: 'pending', label: '待处理', color: 'warning', description: '已收到，等待管理员确认' },
  { value: 'in_progress', label: '处理中', color: 'processing', description: '正在排查或开发中' },
  { value: 'adopted', label: '已采纳', color: 'cyan', description: '已纳入后续规划' },
  { value: 'resolved', label: '已解决', color: 'success', description: '已完成修复或上线' },
  { value: 'closed', label: '已关闭', color: 'default', description: '已归档或暂不处理' },
]

export const FEEDBACK_CATEGORY_MAP: Record<FeedbackCategory, FeedbackOptionMeta<FeedbackCategory>> = {
  feature: FEEDBACK_CATEGORIES[0],
  bug: FEEDBACK_CATEGORIES[1],
  ux: FEEDBACK_CATEGORIES[2],
  other: FEEDBACK_CATEGORIES[3],
}

export const FEEDBACK_STATUS_MAP: Record<FeedbackStatus, FeedbackOptionMeta<FeedbackStatus>> = {
  pending: FEEDBACK_STATUSES[0],
  in_progress: FEEDBACK_STATUSES[1],
  adopted: FEEDBACK_STATUSES[2],
  resolved: FEEDBACK_STATUSES[3],
  closed: FEEDBACK_STATUSES[4],
}

export function detectBrowserSummary(userAgent: string): string {
  const ua = userAgent || ''
  let browser = 'Browser'
  const edgeMatch = ua.match(/Edg\/(\d+)/)
  const chromeMatch = ua.match(/Chrome\/(\d+)/)
  const firefoxMatch = ua.match(/Firefox\/(\d+)/)
  const safariMatch = ua.match(/Version\/(\d+).*Safari/)

  if (edgeMatch) browser = `Edge ${edgeMatch[1]}`
  else if (chromeMatch) browser = `Chrome ${chromeMatch[1]}`
  else if (firefoxMatch) browser = `Firefox ${firefoxMatch[1]}`
  else if (safariMatch) browser = `Safari ${safariMatch[1]}`

  let os = 'Unknown OS'
  if (/Windows NT/i.test(ua)) os = 'Windows'
  else if (/Mac OS X|Macintosh/i.test(ua)) os = 'macOS'
  else if (/Linux/i.test(ua)) os = 'Linux'

  return `${browser} · ${os}`
}

export function collectClientInfo(): string {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') {
    return ''
  }
  const summary = detectBrowserSummary(navigator.userAgent)
  const viewport = `${window.innerWidth}×${window.innerHeight}`
  return `${summary} · ${viewport}`.slice(0, 255)
}

export function formatCurrentPagePath(pathname: string, search: string): string {
  const raw = `${pathname || '/'}${search || ''}`.trim()
  return raw.slice(0, 255)
}
