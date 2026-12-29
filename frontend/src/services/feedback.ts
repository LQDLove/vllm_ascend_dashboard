import api from './api'

export type FeedbackCategory = 'feature' | 'bug' | 'ux' | 'other'
export type FeedbackStatus = 'pending' | 'in_progress' | 'adopted' | 'resolved' | 'closed'

export interface FeedbackAttachmentMeta {
  id: number
  filename: string
  content_type: string
  size_bytes: number
  created_at: string | null
}

export interface FeedbackItem {
  id: number
  user_id: number | null
  username: string
  category: FeedbackCategory
  title: string
  content: string
  page_path: string | null
  page_title: string | null
  client_info: string | null
  status: FeedbackStatus
  admin_reply: string | null
  replied_by_id: number | null
  replied_by_username: string | null
  replied_at: string | null
  created_at: string | null
  updated_at: string | null
  attachments?: FeedbackAttachmentMeta[]
}

export interface FeedbackStatusCounts {
  total: number
  pending: number
  in_progress: number
  adopted: number
  resolved: number
  closed: number
}

export interface FeedbackListResponse {
  items: FeedbackItem[]
  total: number
  page: number
  page_size: number
  status_counts: FeedbackStatusCounts
}

export interface FeedbackCreatePayload {
  category: FeedbackCategory
  content: string
  page_path?: string | null
  page_title?: string | null
  client_info?: string | null
  images?: File[]
}

export interface FeedbackUpdatePayload {
  status?: FeedbackStatus
  admin_reply?: string | null
}

export interface AdminFeedbackQueryParams {
  status?: FeedbackStatus
  category?: FeedbackCategory
  search?: string
  page?: number
  page_size?: number
}

export interface MyFeedbackQueryParams {
  status?: FeedbackStatus
  page?: number
  page_size?: number
}

export const MAX_FEEDBACK_IMAGES = 4
export const MAX_FEEDBACK_IMAGE_BYTES = 5 * 1024 * 1024
export const ALLOWED_FEEDBACK_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
])

export async function createFeedback(payload: FeedbackCreatePayload): Promise<FeedbackItem> {
  const formData = new FormData()
  formData.append('category', payload.category)
  formData.append('content', payload.content)
  if (payload.page_path) formData.append('page_path', payload.page_path)
  if (payload.page_title) formData.append('page_title', payload.page_title)
  if (payload.client_info) formData.append('client_info', payload.client_info)
  for (const file of payload.images ?? []) {
    formData.append('images', file)
  }
  const response = await api.post<FeedbackItem>('/feedback', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return response.data
}

export async function getMyFeedbacks(params: MyFeedbackQueryParams = {}): Promise<FeedbackListResponse> {
  const response = await api.get<FeedbackListResponse>('/feedback/mine', { params })
  return response.data
}

export async function getAdminFeedbacks(params: AdminFeedbackQueryParams = {}): Promise<FeedbackListResponse> {
  const response = await api.get<FeedbackListResponse>('/feedback', { params })
  return response.data
}

export async function updateAdminFeedback(
  feedbackId: number,
  payload: FeedbackUpdatePayload,
): Promise<FeedbackItem> {
  const response = await api.patch<FeedbackItem>(`/feedback/${feedbackId}`, payload)
  return response.data
}

export async function deleteAdminFeedback(feedbackId: number): Promise<{ deleted: boolean; id: number }> {
  const response = await api.delete<{ deleted: boolean; id: number }>(`/feedback/${feedbackId}`)
  return response.data
}

export async function fetchFeedbackAttachmentBlob(attachmentId: number): Promise<Blob> {
  const response = await api.get<Blob>(`/feedback/attachments/${attachmentId}`, {
    responseType: 'blob',
  })
  return response.data
}
