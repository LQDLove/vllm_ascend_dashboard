"""Bounded, public PR data for the overview; never select individual PR details."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.persistence.models import PullRequest


async def recent_states(db: AsyncSession, owner: str, repo: str, limit: int) -> list[str]:
    stmt = (
        select(PullRequest.state)
        .where(PullRequest.owner == owner, PullRequest.repo == repo)
        .order_by(PullRequest.updated_at.desc(), PullRequest.pr_number.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())
