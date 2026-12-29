"""Add timestamp-precision window fields to contributor sync cursors."""
from __future__ import annotations

import logging

from sqlalchemy import text

from infrastructure.db.base import SessionLocal

logger = logging.getLogger("contributor_sync_cursor_timestamps_migration")
MIGRATION_VERSION = "20261229_01_contributor_sync_cursor_timestamps"


async def _ensure_column(db, table: str, column: str, definition: str, after: str | None = None) -> bool:
    result = await db.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND COLUMN_NAME = :column"
        ),
        {"table": table, "column": column},
    )
    if int(result.scalar_one()) > 0:
        return False
    after_clause = f" AFTER {after}" if after else ""
    await db.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}{after_clause}"))
    return True


async def run() -> dict[str, int]:
    applied: dict[str, int] = {}
    async with SessionLocal() as db:
        applied["last_window_start_at"] = int(
            await _ensure_column(
                db, "contributor_sync_cursors", "last_window_start_at",
                "TIMESTAMP NULL", after="last_success_at",
            )
        )
        applied["last_window_end_at"] = int(
            await _ensure_column(
                db, "contributor_sync_cursors", "last_window_end_at",
                "TIMESTAMP NULL", after="last_window_start_at",
            )
        )
        try:
            await db.execute(text(
                "UPDATE contributor_sync_cursors "
                "SET last_window_end_at = last_success_at "
                "WHERE last_window_end_at IS NULL AND last_success_at IS NOT NULL"
            ))
            applied["seeded_window_end"] = 1
        except Exception as exc:
            logger.warning("Seed cursor window end skipped: %s", exc)
            applied["seeded_window_end"] = 0

        try:
            await db.execute(
                text(
                    "INSERT INTO migration_history (version) VALUES (:version) "
                    "ON DUPLICATE KEY UPDATE version = VALUES(version)"
                ),
                {"version": MIGRATION_VERSION},
            )
        except Exception as exc:
            logger.error("Failed to record migration version: %s", exc)
        await db.commit()

    logger.info("Applied contributor cursor timestamp migration %s: %s", MIGRATION_VERSION, applied)
    return applied
