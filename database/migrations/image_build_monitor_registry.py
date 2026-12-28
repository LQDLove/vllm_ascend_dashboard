"""Add presmoke marker to monitor publication cache."""
from __future__ import annotations

import logging

from sqlalchemy import text

from infrastructure.db.base import SessionLocal

logger = logging.getLogger("image_build_monitor_registry_migration")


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
        if not await _column_exists(
            db, "image_build_monitor_publications", "is_presmoke"
        ):
            await db.execute(
                text(
                    "ALTER TABLE image_build_monitor_publications "
                    "ADD COLUMN is_presmoke TINYINT(1) NOT NULL DEFAULT 0"
                )
            )
            await db.commit()
            created["image_build_monitor_publications.is_presmoke"] = 1
            logger.info("Added image_build_monitor_publications.is_presmoke")
    return created
