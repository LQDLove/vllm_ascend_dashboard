"""Migration: create user_feedbacks and user_feedback_attachments tables."""
from __future__ import annotations

import logging

from sqlalchemy import text

from database.migrations.view_backed_user_permissions import (
    qualified_table_name,
    resolve_view_backed_users_table,
)
from infrastructure.db.base import SessionLocal

logger = logging.getLogger("user_feedbacks_migration")
MIGRATION_VERSION = "20261229_02_user_feedbacks_attachments"

_CHECK_TABLE_SQL = """
    SELECT COUNT(*)
    FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = :table
"""

_TABLE_DDL = """
    CREATE TABLE IF NOT EXISTS user_feedbacks (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        user_id INT DEFAULT NULL,
        username VARCHAR(64) NOT NULL,
        category VARCHAR(32) NOT NULL DEFAULT 'feature',
        title VARCHAR(120) NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        page_path VARCHAR(255) DEFAULT NULL,
        page_title VARCHAR(120) DEFAULT NULL,
        client_info VARCHAR(255) DEFAULT NULL,
        status VARCHAR(24) NOT NULL DEFAULT 'pending',
        admin_reply TEXT DEFAULT NULL,
        replied_by_id INT DEFAULT NULL,
        replied_by_username VARCHAR(64) DEFAULT NULL,
        replied_at TIMESTAMP NULL DEFAULT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        KEY ix_user_feedbacks_user_id (user_id),
        KEY ix_user_feedbacks_username (username),
        KEY ix_user_feedbacks_category (category),
        KEY ix_user_feedbacks_status (status),
        KEY ix_user_feedbacks_created_at (created_at),
        CONSTRAINT fk_user_feedbacks_user FOREIGN KEY (user_id)
            REFERENCES {users_table}(id) ON DELETE SET NULL,
        CONSTRAINT fk_user_feedbacks_replier FOREIGN KEY (replied_by_id)
            REFERENCES {users_table}(id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户意见反馈表'
"""

_ATTACHMENTS_DDL = """
    CREATE TABLE IF NOT EXISTS user_feedback_attachments (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        feedback_id BIGINT NOT NULL,
        filename VARCHAR(255) NOT NULL,
        content_type VARCHAR(64) NOT NULL,
        size_bytes INT NOT NULL,
        data MEDIUMBLOB NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY ix_user_feedback_attachments_feedback_id (feedback_id),
        CONSTRAINT fk_user_feedback_attachments_feedback FOREIGN KEY (feedback_id)
            REFERENCES user_feedbacks(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户意见反馈图片附件表'
"""


async def _table_exists(db, table: str) -> bool:
    result = await db.execute(text(_CHECK_TABLE_SQL), {"table": table})
    return int(result.scalar_one()) > 0


async def ensure_user_feedbacks(db, *, view_only: bool = False) -> dict[str, int]:
    created: dict[str, int] = {}
    if not await _table_exists(db, "user_feedbacks"):
        target = await resolve_view_backed_users_table(db)
        if not (view_only and target is None):
            users_table = qualified_table_name(*(target or (None, "users")))
            await db.execute(text(_TABLE_DDL.format(users_table=users_table)))
            logger.info("Created user_feedbacks")
            created["user_feedbacks"] = 1

    if await _table_exists(db, "user_feedbacks") and not await _table_exists(
        db, "user_feedback_attachments"
    ):
        await db.execute(text(_ATTACHMENTS_DDL))
        logger.info("Created user_feedback_attachments")
        created["user_feedback_attachments"] = 1

    return created


async def run() -> dict[str, int]:
    async with SessionLocal() as db:
        created = await ensure_user_feedbacks(db)
        if created:
            await db.commit()
    return created
