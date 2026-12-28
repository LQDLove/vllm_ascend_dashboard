"""Public dashboard counters, independent of access to the PR list."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pr_pipeline.overview_repository import recent_states

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def recent_pr_counts(db: AsyncSession, public_repo: str) -> dict[str, int]:
    # Match the sample used by the community PR view, not the entire PR history.
    owner, repo = public_repo.split("/", 1)
    states = await recent_states(db, owner, repo, limit=200)
    return {"open_count": states.count("open"), "total": len(states)}
