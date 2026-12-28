"""Capture and query aggregated runner health snapshots."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.persistence.models import (
    CINpuJobFact,
    KubernetesClusterConfig,
    RunnerHealthSnapshot,
)
from runner_monitoring.jobs import list_job_feed
from runner_monitoring.service import RunnerMonitoringService


async def capture_snapshot(db: AsyncSession, *, force: bool = False) -> dict[str, Any]:
    """Collect live runner state and persist one aggregate row per repository."""

    stmt = (
        select(KubernetesClusterConfig)
        .where(KubernetesClusterConfig.enabled.is_(True))
        .order_by(
            KubernetesClusterConfig.display_order.asc(),
            KubernetesClusterConfig.name.asc(),
        )
    )
    clusters = list((await db.execute(stmt)).scalars().all())
    live = await RunnerMonitoringService().collect(db, clusters, force=force)

    # The fact table is preferred because it carries repository; fall back to
    # active CI jobs for repositories whose facts have not been collected yet.
    queued_jobs = await list_job_feed(db, status="queued", limit=1000)
    queued_by_repository = Counter(
        str(job.repository) for job in queued_jobs if job.repository
    )
    if not queued_by_repository:
        fact_repositories = (
            await db.execute(
                select(CINpuJobFact.repository)
                .where(CINpuJobFact.status == "queued")
                .limit(1000)
            )
        ).scalars().all()
        queued_by_repository = Counter(
            str(repository) for repository in fact_repositories if repository
        )

    states: dict[str, Counter[str]] = defaultdict(Counter)
    for instance in live["instances"]:
        repository = str(instance.get("repository") or "")
        if not repository:
            continue
        states[repository][str(instance.get("status") or "unknown")] += 1

    captured_at = datetime.now(UTC)
    repositories = sorted(set(states) | set(queued_by_repository))
    for repository in repositories:
        state = states.get(repository, Counter())
        total = sum(state.values())
        active = state.get("idle", 0) + state.get("busy", 0) + state.get("pending", 0)
        busy = state.get("busy", 0)
        row = RunnerHealthSnapshot(
            captured_at=captured_at,
            repository=repository,
            live_total=total,
            idle=state.get("idle", 0),
            busy=busy,
            pending=state.get("pending", 0),
            offline=state.get("offline", 0),
            completed=state.get("completed", 0),
            unknown=state.get("unknown", 0),
            queued_jobs=queued_by_repository.get(repository, 0),
            utilization=round(busy / active * 100, 1) if active else 0.0,
        )
        db.add(row)
    await db.commit()
    return {
        "captured_at": captured_at.isoformat(),
        "repositories": len(repositories),
        "errors": live["errors"],
        "clusters": live["clusters"],
    }


async def query_trend(
    db: AsyncSession,
    *,
    hours: int = 24,
    repository: str | None = None,
) -> dict[str, Any]:
    """Return per-timestamp runner trend points, aggregated across repositories."""

    since = datetime.now(UTC) - timedelta(hours=hours)
    stmt = select(RunnerHealthSnapshot).where(RunnerHealthSnapshot.captured_at >= since)
    if repository:
        stmt = stmt.where(RunnerHealthSnapshot.repository.ilike(f"%{repository}%"))
    stmt = stmt.order_by(RunnerHealthSnapshot.captured_at.asc())
    rows = list((await db.execute(stmt)).scalars().all())

    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        captured_at = row.captured_at if row.captured_at.tzinfo else row.captured_at.replace(tzinfo=UTC)
        key = captured_at.replace(second=0, microsecond=0).isoformat()
        bucket = buckets.setdefault(
            key,
            {
                "captured_at": key,
                "live_total": 0,
                "idle": 0,
                "busy": 0,
                "pending": 0,
                "offline": 0,
                "completed": 0,
                "unknown": 0,
                "queued_jobs": 0,
            },
        )
        bucket["live_total"] += row.live_total
        bucket["idle"] += row.idle
        bucket["busy"] += row.busy
        bucket["pending"] += int(getattr(row, "pending", 0) or 0)
        bucket["offline"] += row.offline
        bucket["completed"] += int(getattr(row, "completed", 0) or 0)
        bucket["unknown"] += row.unknown
        bucket["queued_jobs"] += row.queued_jobs

    points = []
    for bucket in sorted(buckets.values(), key=lambda item: item["captured_at"]):
        active = bucket["idle"] + bucket["busy"] + bucket["pending"]
        bucket["utilization"] = round(bucket["busy"] / active * 100, 1) if active else 0.0
        points.append(bucket)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "hours": hours,
        "repository": repository,
        "points": points,
    }
