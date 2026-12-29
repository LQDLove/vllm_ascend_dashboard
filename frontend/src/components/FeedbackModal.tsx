import { useCallback, useEffect, useMemo, useRef, useState, type ClipboardEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  App,
  Button,
  Empty,
  Form,
  Image,
  Input,
  Modal,
  Pagination,
  Radio,
  Segmented,
  Space,
  Spin,
  Tag,
  Typography,
  Upload,
} from 'antd'
import {
  BulbOutlined,
  BugOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloseCircleFilled,
  CompassOutlined,
  DesktopOutlined,
  EllipsisOutlined,
  LinkOutlined,
  MessageOutlined,
  MinusCircleOutlined,
  PictureOutlined,
  PlusOutlined,
  SendOutlined,
  SlidersOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import {
  ALLOWED_FEEDBACK_IMAGE_TYPES,
  MAX_FEEDBACK_IMAGES,
  MAX_FEEDBACK_IMAGE_BYTES,
  createFeedback,
  getMyFeedbacks,
  type FeedbackCategory,
  type FeedbackCreatePayload,
  type FeedbackItem,
  type FeedbackStatus,
} from '../services/feedback'
import {
  FEEDBACK_CATEGORIES,
  FEEDBACK_CATEGORY_MAP,
  FEEDBACK_STATUS_MAP,
  collectClientInfo,
  formatCurrentPagePath,
} from '../utils/feedbackMeta'
import { responseErrorText } from '../utils/requestError'
import { formatTimezone } from '../utils/timezone'
import FeedbackAttachmentGallery from './FeedbackAttachmentGallery'
import './Modal.css'
import './FeedbackModal.css'

const { Text, Paragraph } = Typography

interface FeedbackFormValues {
  category: FeedbackCategory
  content: string
}

interface PendingImage {
  uid: string
  file: File
  previewUrl: string
}

interface FeedbackModalProps {
  open: boolean
  onClose: () => void
  currentPath: string
  currentSearch: string
  currentPageTitle: string
  canManageFeedback: boolean
  onOpenAdminPage: () => void
}

type ModalTabKey = 'submit' | 'mine'
type MineStatusFilter = 'all' | FeedbackStatus

function CategoryIcon({ category }: { category: FeedbackCategory }) {
  switch (category) {
    case 'feature':
      return <BulbOutlined aria-hidden />
    case 'bug':
      return <BugOutlined aria-hidden />
    case 'ux':
      return <SlidersOutlined aria-hidden />
    default:
      return <EllipsisOutlined aria-hidden />
  }
}

function StatusBadge({ status }: { status: FeedbackStatus }) {
  const meta = FEEDBACK_STATUS_MAP[status] ?? FEEDBACK_STATUS_MAP.pending
  const icon =
    status === 'pending' ? (
      <ClockCircleOutlined aria-hidden />
    ) : status === 'in_progress' ? (
      <SyncOutlined aria-hidden />
    ) : status === 'adopted' ? (
      <BulbOutlined aria-hidden />
    ) : status === 'resolved' ? (
      <CheckCircleOutlined aria-hidden />
    ) : (
      <MinusCircleOutlined aria-hidden />
    )

  return (
    <Tag color={meta.color} icon={icon} className="fb-status-tag">
      {meta.label}
    </Tag>
  )
}

function FeedbackModal({
  open,
  onClose,
  currentPath,
  currentSearch,
  currentPageTitle,
  canManageFeedback,
  onOpenAdminPage,
}: FeedbackModalProps) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<FeedbackFormValues>()
  const [activeTab, setActiveTab] = useState<ModalTabKey>('submit')
  const [statusFilter, setStatusFilter] = useState<MineStatusFilter>('all')
  const [page, setPage] = useState(1)
  const [pendingImages, setPendingImages] = useState<PendingImage[]>([])
  const pendingImagesRef = useRef<PendingImage[]>([])
  pendingImagesRef.current = pendingImages

  const pagePath = useMemo(
    () => formatCurrentPagePath(currentPath, currentSearch),
    [currentPath, currentSearch],
  )
  const clientInfo = useMemo(() => (open ? collectClientInfo() : ''), [open])

  const clearPendingImages = useCallback(() => {
    for (const img of pendingImagesRef.current) {
      URL.revokeObjectURL(img.previewUrl)
    }
    setPendingImages([])
  }, [])

  useEffect(() => {
    if (!open) return
    setActiveTab('submit')
    setStatusFilter('all')
    setPage(1)
    return () => {
      for (const img of pendingImagesRef.current) {
        URL.revokeObjectURL(img.previewUrl)
      }
      pendingImagesRef.current = []
    }
  }, [open])

  const addImageFiles = useCallback(
    (incoming: File[]) => {
      if (!incoming.length) return
      const current = pendingImagesRef.current
      const remaining = MAX_FEEDBACK_IMAGES - current.length
      if (remaining <= 0) {
        message.warning(`最多可上传 ${MAX_FEEDBACK_IMAGES} 张图片`)
        return
      }

      const accepted: PendingImage[] = []
      for (const file of incoming) {
        if (accepted.length >= remaining) {
          message.warning(`最多可上传 ${MAX_FEEDBACK_IMAGES} 张图片，超出部分已忽略`)
          break
        }
        if (!ALLOWED_FEEDBACK_IMAGE_TYPES.has(file.type)) {
          message.warning(`不支持的图片格式（${file.name || '粘贴图片'}），仅支持 PNG/JPG/GIF/WebP`)
          continue
        }
        if (file.size > MAX_FEEDBACK_IMAGE_BYTES) {
          message.warning(`图片 ${file.name || ''} 超过 5 MB 限制`)
          continue
        }
        accepted.push({
          uid: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          file,
          previewUrl: URL.createObjectURL(file),
        })
      }

      if (accepted.length > 0) {
        setPendingImages((prev) => [...prev, ...accepted])
      }
    },
    [message],
  )

  const handleRemoveImage = useCallback((uid: string) => {
    setPendingImages((prev) => {
      const target = prev.find((item) => item.uid === uid)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((item) => item.uid !== uid)
    })
  }, [])

  const handlePaste = useCallback(
    (event: ClipboardEvent<HTMLTextAreaElement>) => {
      const items = event.clipboardData?.items
      if (!items) return
      const files: File[] = []
      for (let i = 0; i < items.length; i += 1) {
        const item = items[i]
        if (item.kind === 'file' && item.type.startsWith('image/')) {
          const file = item.getAsFile()
          if (file) files.push(file)
        }
      }
      if (files.length > 0) {
        event.preventDefault()
        addImageFiles(files)
      }
    },
    [addImageFiles],
  )

  const myFeedbackQuery = useQuery({
    queryKey: ['my-feedbacks', statusFilter, page],
    queryFn: () =>
      getMyFeedbacks({
        status: statusFilter === 'all' ? undefined : statusFilter,
        page,
        page_size: 10,
      }),
    enabled: open && activeTab === 'mine',
    staleTime: 15_000,
  })

  const submitMutation = useMutation({
    mutationFn: (payload: FeedbackCreatePayload) => createFeedback(payload),
    onSuccess: () => {
      message.success('意见反馈已提交，感谢您的建议')
      form.resetFields()
      clearPendingImages()
      void queryClient.invalidateQueries({ queryKey: ['my-feedbacks'] })
      void queryClient.invalidateQueries({ queryKey: ['admin-feedbacks'] })
      setStatusFilter('all')
      setPage(1)
      setActiveTab('mine')
    },
    onError: (error) => {
      message.error(responseErrorText(error) || '提交失败，请稍后重试')
    },
  })

  const handleFinish = useCallback(
    (values: FeedbackFormValues) => {
      submitMutation.mutate({
        category: values.category,
        content: values.content.trim(),
        page_path: pagePath,
        page_title: currentPageTitle || undefined,
        client_info: clientInfo || undefined,
        images: pendingImagesRef.current.map((item) => item.file),
      })
    },
    [clientInfo, currentPageTitle, pagePath, submitMutation],
  )

  const handleJumpAdmin = useCallback(() => {
    onClose()
    onOpenAdminPage()
  }, [onClose, onOpenAdminPage])

  const statusCounts = myFeedbackQuery.data?.status_counts
  const myItems: FeedbackItem[] = myFeedbackQuery.data?.items ?? []

  const mineFilterOptions = useMemo(
    () => [
      { label: `全部${statusCounts ? ` (${statusCounts.total})` : ''}`, value: 'all' },
      { label: `待处理${statusCounts?.pending ? ` (${statusCounts.pending})` : ''}`, value: 'pending' },
      { label: `处理中${statusCounts?.in_progress ? ` (${statusCounts.in_progress})` : ''}`, value: 'in_progress' },
      { label: `已采纳${statusCounts?.adopted ? ` (${statusCounts.adopted})` : ''}`, value: 'adopted' },
      { label: `已解决${statusCounts?.resolved ? ` (${statusCounts.resolved})` : ''}`, value: 'resolved' },
      { label: `已关闭${statusCounts?.closed ? ` (${statusCounts.closed})` : ''}`, value: 'closed' },
    ],
    [statusCounts],
  )

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={620}
      destroyOnHidden
      className="feedback-modal"
      title={
        <div className="fb-modal-header">
          <span className="fb-modal-title">
            <MessageOutlined aria-hidden />
            <span>意见反馈</span>
          </span>
          <Segmented
            size="small"
            value={activeTab}
            onChange={(value) => setActiveTab(value as ModalTabKey)}
            options={[
              { label: '提交反馈', value: 'submit' },
              { label: '我的反馈', value: 'mine' },
            ]}
          />
        </div>
      }
    >
      {activeTab === 'submit' ? (
        <Form<FeedbackFormValues>
          form={form}
          layout="vertical"
          clearOnDestroy
          requiredMark="optional"
          validateTrigger={['onBlur', 'onSubmit']}
          initialValues={{ category: 'feature', content: '' }}
          onFinish={handleFinish}
          className="fb-submit-form"
        >
          <Form.Item
            name="category"
            label="反馈类型"
            rules={[{ required: true, message: '请选择反馈类型' }]}
          >
            <Radio.Group optionType="button" buttonStyle="solid" className="fb-category-group">
              {FEEDBACK_CATEGORIES.map((cat) => (
                <Radio.Button key={cat.value} value={cat.value}>
                  <Space size={6}>
                    <CategoryIcon category={cat.value} />
                    <span>{cat.label}</span>
                  </Space>
                </Radio.Button>
              ))}
            </Radio.Group>
          </Form.Item>

          <Form.Item
            name="content"
            label="问题描述"
            rules={[
              { required: true, whitespace: true, message: '请描述您遇到的问题或建议（至少 5 个字）' },
              { min: 5, message: '问题描述至少 5 个字' },
              { max: 4000, message: '问题描述不超过 4000 个字' },
            ]}
          >
            <Input.TextArea
              rows={5}
              maxLength={4000}
              showCount
              autoFocus
              onPaste={handlePaste}
              placeholder="直接描述遇到的问题、复现步骤或优化建议，支持 Ctrl+V 直接粘贴截图…"
              className="fb-textarea"
            />
          </Form.Item>

          <div className="fb-upload-section">
            <div className="fb-upload-label-row">
              <span className="fb-upload-label">
                <PictureOutlined aria-hidden />
                <span>附图（可选，最多 {MAX_FEEDBACK_IMAGES} 张，单张 ≤ 5 MB）</span>
              </span>
              <span className="fb-upload-hint">支持点击选择或 Ctrl+V 粘贴截图</span>
            </div>

            <div className="fb-upload-grid">
              <Image.PreviewGroup>
                {pendingImages.map((img) => (
                  <div key={img.uid} className="fb-upload-tile">
                    <Image
                      src={img.previewUrl}
                      alt={img.file.name || '待上传截图'}
                      width={76}
                      height={76}
                      className="fb-attach-thumb"
                    />
                    <button
                      type="button"
                      className="fb-upload-remove"
                      onClick={() => handleRemoveImage(img.uid)}
                      aria-label={`移除图片 ${img.file.name || ''}`}
                    >
                      <CloseCircleFilled />
                    </button>
                  </div>
                ))}
              </Image.PreviewGroup>

              {pendingImages.length < MAX_FEEDBACK_IMAGES && (
                <Upload
                  accept="image/png,image/jpeg,image/gif,image/webp"
                  multiple
                  showUploadList={false}
                  beforeUpload={(file) => {
                    addImageFiles([file])
                    return false
                  }}
                >
                  <button type="button" className="fb-upload-trigger" aria-label="添加图片">
                    <PlusOutlined aria-hidden />
                    <span>添加图片</span>
                  </button>
                </Upload>
              )}
            </div>
          </div>

          <div className="fb-context-box" aria-label="自动附带的页面上下文">
            <div className="fb-context-row">
              <CompassOutlined aria-hidden />
              <span className="fb-context-label">当前页面</span>
              <span className="fb-context-value" title={`${currentPageTitle} (${pagePath})`}>
                {currentPageTitle ? `${currentPageTitle} · ` : ''}
                <code>{pagePath}</code>
              </span>
            </div>
            {clientInfo && (
              <div className="fb-context-row">
                <DesktopOutlined aria-hidden />
                <span className="fb-context-label">运行环境</span>
                <span className="fb-context-value">{clientInfo}</span>
              </div>
            )}
          </div>

          <div className="fb-form-footer">
            <div>
              {canManageFeedback && (
                <Button type="link" size="small" icon={<LinkOutlined />} onClick={handleJumpAdmin} className="fb-admin-link">
                  进入反馈管理台
                </Button>
              )}
            </div>
            <Space>
              <Button onClick={onClose}>取消</Button>
              <Button
                type="primary"
                htmlType="submit"
                icon={<SendOutlined />}
                loading={submitMutation.isPending}
              >
                提交反馈
              </Button>
            </Space>
          </div>
        </Form>
      ) : (
        <div className="fb-mine-panel">
          <div className="fb-mine-toolbar">
            <Segmented
              size="small"
              value={statusFilter}
              onChange={(value) => {
                setStatusFilter(value as MineStatusFilter)
                setPage(1)
              }}
              options={mineFilterOptions}
              className="fb-mine-filter"
            />
          </div>

          {myFeedbackQuery.isLoading ? (
            <div className="fb-mine-loading">
              <Spin />
            </div>
          ) : myItems.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={statusFilter === 'all' ? '您还没有提交过意见反馈' : '该状态下暂无反馈记录'}
            >
              <Button type="primary" size="small" onClick={() => setActiveTab('submit')}>
                立即提交一条
              </Button>
            </Empty>
          ) : (
            <div className="fb-mine-list">
              {myItems.map((item) => {
                const catMeta = FEEDBACK_CATEGORY_MAP[item.category] ?? FEEDBACK_CATEGORY_MAP.other
                return (
                  <article key={item.id} className="fb-mine-item">
                    <div className="fb-mine-item-head">
                      <Space size={6} wrap>
                        <Tag color={catMeta.color} className="fb-cat-tag">
                          {catMeta.label}
                        </Tag>
                        <StatusBadge status={item.status} />
                      </Space>
                      <Text type="secondary" className="fb-mine-item-time">
                        {item.created_at ? formatTimezone(item.created_at, 'YYYY-MM-DD HH:mm') : '-'}
                      </Text>
                    </div>

                    <Paragraph className="fb-mine-item-content" ellipsis={{ rows: 4, expandable: true, symbol: '展开' }}>
                      {item.content}
                    </Paragraph>

                    {(item.attachments ?? []).length > 0 && (
                      <FeedbackAttachmentGallery attachments={item.attachments ?? []} thumbSize={64} />
                    )}

                    {item.page_path && (
                      <div className="fb-mine-item-meta">
                        <CompassOutlined aria-hidden />
                        <span>{item.page_title ? `${item.page_title} · ` : ''}</span>
                        <code>{item.page_path}</code>
                      </div>
                    )}

                    {item.admin_reply && (
                      <div className="fb-reply-callout">
                        <div className="fb-reply-callout-head">
                          <span className="fb-reply-author">
                            管理员回复{item.replied_by_username ? ` · ${item.replied_by_username}` : ''}
                          </span>
                          {item.replied_at && (
                            <span className="fb-reply-time">
                              {formatTimezone(item.replied_at, 'YYYY-MM-DD HH:mm')}
                            </span>
                          )}
                        </div>
                        <div className="fb-reply-body">{item.admin_reply}</div>
                      </div>
                    )}
                  </article>
                )
              })}

              {(myFeedbackQuery.data?.total ?? 0) > 10 && (
                <div className="fb-mine-pagination">
                  <Pagination
                    size="small"
                    current={page}
                    pageSize={10}
                    total={myFeedbackQuery.data?.total ?? 0}
                    onChange={(nextPage) => setPage(nextPage)}
                    showSizeChanger={false}
                  />
                </div>
              )}
            </div>
          )}

          {canManageFeedback && (
            <div className="fb-mine-footer">
              <Button type="link" size="small" icon={<LinkOutlined />} onClick={handleJumpAdmin} className="fb-admin-link">
                前往管理中心查看全部反馈
              </Button>
            </div>
          )}
        </div>
      )}
    </Modal>
  )
}

export default FeedbackModal
