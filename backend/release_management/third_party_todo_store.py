"""三方件治理总览待办忽略记录：存于运行时配置，支持到期自动恢复。"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.persistence.models import ProjectDashboardConfig

logger = logging.getLogger(__name__)
CONFIG_KEY = "release_third_party_todo_dismissals"
MAX_ITEMS = 500


def _load_items(row: ProjectDashboardConfig | None) -> list[dict[str, Any]]:
    if row is None or not isinstance(row.config_value, list):
        return []
    return [item for item in row.config_value if isinstance(item, dict)]


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def is_active(item: dict[str, Any], now: datetime | None = None) -> bool:
    moment = now or datetime.now(UTC)
    expires_at = _parse_time(item.get("expires_at"))
    return expires_at is None or expires_at >= moment


async def list_active_dismissals(db: AsyncSession) -> list[dict[str, Any]]:
    row = (await db.execute(
        select(ProjectDashboardConfig).where(
            ProjectDashboardConfig.config_key == CONFIG_KEY
        )
    )).scalar_one_or_none()
    now = datetime.now(UTC)
    return [
        item for item in _load_items(row)
        if item.get("key") and is_active(item, now)
    ]


async def dismiss_todo(
    db: AsyncSession,
    *,
    key: str,
    dismissed_by: str | None = None,
    ttl_days: int = 7,
    item_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = key.strip()
    if not key:
        raise ValueError("待办标识不能为空")
    row = (await db.execute(
        select(ProjectDashboardConfig).where(
            ProjectDashboardConfig.config_key == CONFIG_KEY
        )
    )).scalar_one_or_none()
    now = datetime.now(UTC)
    items = [
        item for item in _load_items(row)
        if item.get("key") and is_active(item, now)
    ]
    expires_at = now + timedelta(days=max(1, int(ttl_days or 7)))
    item = {
        "id": uuid.uuid4().hex,
        "key": key,
        "dismissed_by": dismissed_by or "system",
        "dismissed_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
    }
    if isinstance(item_snapshot, dict):
        item["item"] = {
            key_name: item_snapshot.get(key_name)
            for key_name in (
                "type",
                "severity",
                "title",
                "description",
                "target",
                "component",
                "run_id",
            )
        }
    items = [existing for existing in items if existing.get("key") != key]
    items.insert(0, item)
    items = items[:MAX_ITEMS]
    if row is None:
        db.add(ProjectDashboardConfig(
            config_key=CONFIG_KEY,
            config_value=items,
            description="三方件治理总览待办忽略记录",
        ))
    else:
        row.config_value = items
    await db.commit()
    return item


async def restore_todo(db: AsyncSession, *, key: str) -> bool:
    key = key.strip()
    if not key:
        raise ValueError("待办标识不能为空")
    row = (await db.execute(
        select(ProjectDashboardConfig).where(
            ProjectDashboardConfig.config_key == CONFIG_KEY
        )
    )).scalar_one_or_none()
    items = _load_items(row)
    remaining = [item for item in items if item.get("key") != key]
    if len(remaining) == len(items):
        return False
    if row is not None:
        row.config_value = remaining
        await db.commit()
    return True
