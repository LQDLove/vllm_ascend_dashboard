"""Add automatic retry configuration and retry event storage."""
from __future__ import annotations

import logging

from sqlalchemy import text

from infrastructure.db.base import SessionLocal, engine
from infrastructure.persistence.models import ImageBuildMonitorRetryEvent

logger = logging.getLogger("image_build_monitor_retry_migration")


async def _column_exists(db, table: str, column: str) -> bool:
    result = await db.execute(
        text(
            """
            SELECT COUNT(*)
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table
              AND COLUMN_NAME = :column
            """
        ),
        {"table": table, "column": column},
    )
    return int(result.scalar_one()) > 0


async def run() -> dict[str, int]:
    created: dict[str, int] = {}
    async with SessionLocal() as db:
        for column, ddl in (
            ("auto_retry_enabled", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("auto_retry_max_attempts", "INT NOT NULL DEFAULT 2"),
            ("auto_retry_delay_minutes", "INT NOT NULL DEFAULT 5"),
        ):
            if not await _column_exists(db, "image_build_monitor_targets", column):
                await db.execute(
                    text(
                        f"ALTER TABLE image_build_monitor_targets "
                        f"ADD COLUMN {column} {ddl}"
                    )
                )
                created[f"image_build_monitor_targets.{column}"] = 1
        await db.commit()
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: ImageBuildMonitorRetryEvent.__table__.create(
                sync, checkfirst=True
            )
        )
    if created:
        logger.info("Image build monitor retry migration applied: %s", created)
    return created
