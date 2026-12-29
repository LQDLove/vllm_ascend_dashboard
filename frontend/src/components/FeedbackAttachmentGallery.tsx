import { memo, useEffect, useState } from 'react'
import { Image, Spin } from 'antd'
import { PictureOutlined } from '@ant-design/icons'
import {
  fetchFeedbackAttachmentBlob,
  type FeedbackAttachmentMeta,
} from '../services/feedback'

interface FeedbackAttachmentGalleryProps {
  attachments: FeedbackAttachmentMeta[]
  thumbSize?: number
}

function AttachmentThumb({
  attachment,
  thumbSize,
}: {
  attachment: FeedbackAttachmentMeta
  thumbSize: number
}) {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    let objectUrl: string | null = null
    setUrl(null)
    setFailed(false)

    void fetchFeedbackAttachmentBlob(attachment.id)
      .then((blob) => {
        if (!active) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch(() => {
        if (active) setFailed(true)
      })

    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [attachment.id])

  if (failed) {
    return (
      <div
        className="fb-attach-placeholder"
        style={{ width: thumbSize, height: thumbSize }}
        title={`加载失败：${attachment.filename}`}
      >
        <PictureOutlined aria-hidden />
      </div>
    )
  }

  if (!url) {
    return (
      <div
        className="fb-attach-placeholder"
        style={{ width: thumbSize, height: thumbSize }}
        aria-label="加载图片中"
      >
        <Spin size="small" />
      </div>
    )
  }

  return (
    <Image
      src={url}
      alt={attachment.filename}
      width={thumbSize}
      height={thumbSize}
      className="fb-attach-thumb"
    />
  )
}

const FeedbackAttachmentGallery = memo(function FeedbackAttachmentGallery({
  attachments,
  thumbSize = 72,
}: FeedbackAttachmentGalleryProps) {
  const safeAttachments = Array.isArray(attachments) ? attachments : []
  if (!safeAttachments.length) return null

  return (
    <div className="fb-attach-gallery" aria-label={`附图（共 ${safeAttachments.length} 张）`}>
      <Image.PreviewGroup>
        {safeAttachments.map((att) => (
          <AttachmentThumb key={att.id} attachment={att} thumbSize={thumbSize} />
        ))}
      </Image.PreviewGroup>
    </div>
  )
})

export default FeedbackAttachmentGallery
