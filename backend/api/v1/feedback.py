"""用户意见反馈 API 路由（支持文字描述与安全图片附件）"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import PurePath
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import desc, func, or_, select

from api.deps import CurrentAdminUser, CurrentUser, DbSession
from iam.guard import can_execute
from infrastructure.persistence.models import UserFeedback, UserFeedbackAttachment

router = APIRouter()

FeedbackCategory = Literal["feature", "bug", "ux", "other"]
FeedbackStatus = Literal["pending", "in_progress", "adopted", "resolved", "closed"]

VALID_CATEGORIES = ("feature", "bug", "ux", "other")
VALID_STATUSES = ("pending", "in_progress", "adopted", "resolved", "closed")

MAX_ATTACHMENTS_PER_FEEDBACK = 4
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB per image

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+")


def _clean_optional_text(value: str | None, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _derive_summary_title(content: str, explicit_title: str | None = None) -> str:
    if explicit_title and explicit_title.strip():
        return explicit_title.strip()[:120]
    for line in content.splitlines():
        line_clean = " ".join(line.split())
        if line_clean:
            return line_clean[:80]
    return content[:80]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _detect_image_mime(raw: bytes) -> str | None:
    """Sniff binary magic bytes; strictly allow PNG, JPEG, GIF, and WebP (never SVG)."""
    if len(raw) >= 8 and raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw) >= 3 and raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 6 and raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _sanitize_filename(raw_name: str | None, mime: str, index: int) -> str:
    ext_map = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/gif": ".gif",
        "image/webp": ".webp",
    }
    fallback_ext = ext_map.get(mime, ".png")
    base = PurePath(raw_name or "").name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return f"screenshot_{index + 1}{fallback_ext}"
    if "." not in cleaned:
        cleaned = f"{cleaned}{fallback_ext}"
    return cleaned[:120]


class FeedbackAttachmentMeta(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime | None = None


class FeedbackUpdateRequest(BaseModel):
    status: FeedbackStatus | None = Field(default=None, description="处理状态")
    admin_reply: str | None = Field(default=None, max_length=4000, description="管理员回复")

    @field_validator("admin_reply", mode="before")
    @classmethod
    def _normalize_reply(cls, v: object) -> str | None:
        if v is None:
            return None
        if isinstance(v, str):
            trimmed = v.strip()
            return trimmed if trimmed else None
        return None


class FeedbackItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None = None
    username: str
    category: str
    title: str
    content: str
    page_path: str | None = None
    page_title: str | None = None
    client_info: str | None = None
    status: str
    admin_reply: str | None = None
    replied_by_id: int | None = None
    replied_by_username: str | None = None
    replied_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    attachments: list[FeedbackAttachmentMeta] = Field(default_factory=list)


class FeedbackStatusCounts(BaseModel):
    total: int = 0
    pending: int = 0
    in_progress: int = 0
    adopted: int = 0
    resolved: int = 0
    closed: int = 0


class FeedbackListResponse(BaseModel):
    items: list[FeedbackItemResponse]
    total: int
    page: int
    page_size: int
    status_counts: FeedbackStatusCounts


class FeedbackDeleteResponse(BaseModel):
    deleted: bool
    id: int


async def _query_status_counts(
    db: DbSession,
    *,
    user_id: int | None = None,
) -> FeedbackStatusCounts:
    stmt = select(UserFeedback.status, func.count(UserFeedback.id)).group_by(UserFeedback.status)
    if user_id is not None:
        stmt = stmt.where(UserFeedback.user_id == user_id)
    rows = (await db.execute(stmt)).all()
    counts = dict.fromkeys(VALID_STATUSES, 0)
    total = 0
    for row_status, count in rows:
        n = int(count or 0)
        total += n
        if row_status in counts:
            counts[row_status] = n
    return FeedbackStatusCounts(total=total, **counts)


async def _load_attachments_map(
    db: DbSession,
    feedback_ids: list[int],
) -> dict[int, list[FeedbackAttachmentMeta]]:
    if not feedback_ids:
        return {}
    stmt = (
        select(
            UserFeedbackAttachment.id,
            UserFeedbackAttachment.feedback_id,
            UserFeedbackAttachment.filename,
            UserFeedbackAttachment.content_type,
            UserFeedbackAttachment.size_bytes,
            UserFeedbackAttachment.created_at,
        )
        .where(UserFeedbackAttachment.feedback_id.in_(feedback_ids))
        .order_by(UserFeedbackAttachment.id)
    )
    rows = (await db.execute(stmt)).all()
    grouped: dict[int, list[FeedbackAttachmentMeta]] = {}
    for row in rows:
        grouped.setdefault(int(row.feedback_id), []).append(
            FeedbackAttachmentMeta(
                id=int(row.id),
                filename=row.filename,
                content_type=row.content_type,
                size_bytes=int(row.size_bytes),
                created_at=row.created_at,
            )
        )
    return grouped


def _serialize_item(
    row: UserFeedback,
    attachments: list[FeedbackAttachmentMeta],
) -> FeedbackItemResponse:
    return FeedbackItemResponse(
        id=int(row.id),
        user_id=row.user_id,
        username=row.username,
        category=row.category,
        title=row.title,
        content=row.content,
        page_path=row.page_path,
        page_title=row.page_title,
        client_info=row.client_info,
        status=row.status,
        admin_reply=row.admin_reply,
        replied_by_id=row.replied_by_id,
        replied_by_username=row.replied_by_username,
        replied_at=row.replied_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        attachments=attachments,
    )


@router.post("", response_model=FeedbackItemResponse, status_code=status.HTTP_201_CREATED)
async def create_feedback(
    current_user: CurrentUser,
    db: DbSession,
    category: FeedbackCategory = Form(default="feature"),
    content: str = Form(...),
    title: str | None = Form(default=None),
    page_path: str | None = Form(default=None),
    page_title: str | None = Form(default=None),
    client_info: str | None = Form(default=None),
    images: list[UploadFile] | None = File(default=None),
):
    """提交一条用户意见反馈（支持直接文字描述 + 可选最多 4 张图片附件）"""
    cleaned_content = content.strip()
    if len(cleaned_content) < 5 or len(cleaned_content) > 4000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="问题描述长度需在 5 到 4000 个字符之间",
        )

    files = [f for f in (images or []) if f is not None and (f.filename or f.size)]
    if len(files) > MAX_ATTACHMENTS_PER_FEEDBACK:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"最多支持上传 {MAX_ATTACHMENTS_PER_FEEDBACK} 张图片",
        )

    parsed_files: list[tuple[str, str, int, bytes]] = []
    for idx, upload in enumerate(files):
        raw = await upload.read(MAX_ATTACHMENT_BYTES + 1)
        if len(raw) == 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="上传的图片文件为空",
            )
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="单张图片大小不能超过 5 MB",
            )
        mime = _detect_image_mime(raw)
        if mime is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="仅支持 PNG、JPG、GIF、WebP 格式的图片",
            )
        filename = _sanitize_filename(upload.filename, mime, idx)
        parsed_files.append((filename, mime, len(raw), raw))

    record = UserFeedback(
        user_id=current_user.id,
        username=current_user.username,
        category=category,
        title=_derive_summary_title(cleaned_content, title),
        content=cleaned_content,
        page_path=_clean_optional_text(page_path, 255),
        page_title=_clean_optional_text(page_title, 120),
        client_info=_clean_optional_text(client_info, 255),
        status="pending",
    )
    db.add(record)
    await db.flush()

    attachment_rows: list[UserFeedbackAttachment] = []
    for filename, mime, size_bytes, raw in parsed_files:
        att = UserFeedbackAttachment(
            feedback_id=record.id,
            filename=filename,
            content_type=mime,
            size_bytes=size_bytes,
            data=raw,
        )
        db.add(att)
        attachment_rows.append(att)

    await db.commit()
    await db.refresh(record)
    for att in attachment_rows:
        await db.refresh(att)

    metas = [
        FeedbackAttachmentMeta(
            id=int(att.id),
            filename=att.filename,
            content_type=att.content_type,
            size_bytes=int(att.size_bytes),
            created_at=att.created_at,
        )
        for att in attachment_rows
    ]
    return _serialize_item(record, metas)


@router.get("/mine", response_model=FeedbackListResponse)
async def list_my_feedbacks(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: FeedbackStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """查询当前登录用户本人提交的反馈记录"""
    base_filters = [UserFeedback.user_id == current_user.id]
    if status_filter is not None:
        base_filters.append(UserFeedback.status == status_filter)

    total_stmt = select(func.count(UserFeedback.id)).where(*base_filters)
    total = int((await db.execute(total_stmt)).scalar_one() or 0)

    items_stmt = (
        select(UserFeedback)
        .where(*base_filters)
        .order_by(desc(UserFeedback.created_at), desc(UserFeedback.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(items_stmt)).scalars().all()
    attachments_map = await _load_attachments_map(db, [int(r.id) for r in rows])
    status_counts = await _query_status_counts(db, user_id=current_user.id)

    return FeedbackListResponse(
        items=[_serialize_item(row, attachments_map.get(int(row.id), [])) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        status_counts=status_counts,
    )


@router.get("/attachments/{attachment_id}")
async def get_feedback_attachment(
    attachment_id: int,
    current_user: CurrentUser,
    db: DbSession,
):
    """读取反馈图片附件（仅提交本人或拥有 feedback.read 权限的管理员可访问）"""
    attachment = await db.get(UserFeedbackAttachment, attachment_id)
    if attachment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="附件不存在")

    feedback = await db.get(UserFeedback, attachment.feedback_id)
    if feedback is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="附件不存在")

    is_owner = feedback.user_id is not None and int(feedback.user_id) == int(current_user.id)
    if not is_owner and not await can_execute(db, current_user, "feedback.read"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权查看该附件")

    return Response(
        content=attachment.data,
        media_type=attachment.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("", response_model=FeedbackListResponse)
async def list_all_feedbacks(
    _admin: CurrentAdminUser,
    db: DbSession,
    status_filter: FeedbackStatus | None = Query(default=None, alias="status"),
    category: FeedbackCategory | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """管理员查询全部用户反馈（支持状态、分类与关键词筛选）"""
    filters = []
    if status_filter is not None:
        filters.append(UserFeedback.status == status_filter)
    if category is not None:
        filters.append(UserFeedback.category == category)
    if search and search.strip():
        pattern = f"%{_escape_like(search.strip())}%"
        filters.append(
            or_(
                UserFeedback.title.ilike(pattern, escape="\\"),
                UserFeedback.content.ilike(pattern, escape="\\"),
                UserFeedback.username.ilike(pattern, escape="\\"),
                UserFeedback.page_path.ilike(pattern, escape="\\"),
                UserFeedback.admin_reply.ilike(pattern, escape="\\"),
            )
        )

    total_stmt = select(func.count(UserFeedback.id))
    items_stmt = select(UserFeedback)
    if filters:
        total_stmt = total_stmt.where(*filters)
        items_stmt = items_stmt.where(*filters)

    total = int((await db.execute(total_stmt)).scalar_one() or 0)
    rows = (
        (
            await db.execute(
                items_stmt.order_by(desc(UserFeedback.created_at), desc(UserFeedback.id))
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    attachments_map = await _load_attachments_map(db, [int(r.id) for r in rows])
    status_counts = await _query_status_counts(db)

    return FeedbackListResponse(
        items=[_serialize_item(row, attachments_map.get(int(row.id), [])) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        status_counts=status_counts,
    )


@router.get("/{feedback_id}", response_model=FeedbackItemResponse)
async def get_feedback_detail(
    feedback_id: int,
    _admin: CurrentAdminUser,
    db: DbSession,
):
    """管理员查看单条反馈详情"""
    record = await db.get(UserFeedback, feedback_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="反馈记录不存在")
    attachments_map = await _load_attachments_map(db, [int(record.id)])
    return _serialize_item(record, attachments_map.get(int(record.id), []))


@router.patch("/{feedback_id}", response_model=FeedbackItemResponse)
async def update_feedback(
    feedback_id: int,
    payload: FeedbackUpdateRequest,
    admin_user: CurrentAdminUser,
    db: DbSession,
):
    """管理员更新反馈状态或回复内容"""
    record = await db.get(UserFeedback, feedback_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="反馈记录不存在")

    fields = payload.model_fields_set
    if not fields:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少提供状态或回复内容",
        )

    if "status" in fields and payload.status is not None:
        record.status = payload.status

    if "admin_reply" in fields:
        if payload.admin_reply is None:
            record.admin_reply = None
            record.replied_by_id = None
            record.replied_by_username = None
            record.replied_at = None
        else:
            record.admin_reply = payload.admin_reply
            record.replied_by_id = admin_user.id
            record.replied_by_username = admin_user.username
            record.replied_at = datetime.now(UTC)

    record.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(record)
    attachments_map = await _load_attachments_map(db, [int(record.id)])
    return _serialize_item(record, attachments_map.get(int(record.id), []))


@router.delete("/{feedback_id}", response_model=FeedbackDeleteResponse)
async def delete_feedback(
    feedback_id: int,
    _admin: CurrentAdminUser,
    db: DbSession,
):
    """管理员删除无效或垃圾反馈"""
    record = await db.get(UserFeedback, feedback_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="反馈记录不存在")
    await db.delete(record)
    await db.commit()
    return FeedbackDeleteResponse(deleted=True, id=feedback_id)
