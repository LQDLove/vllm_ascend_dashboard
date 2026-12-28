"""Runner monitoring aggregation with single-flight collection and stale cache."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.core.config import settings
from infrastructure.persistence.models import (
    KubernetesClusterConfig,
    RunnerCollectionSnapshot,
)
from runner_monitoring.catalog import apply_inventory_attribution, inventory_routes
from runner_monitoring.collector import (
    RunnerCollectionError,
    collect_cluster,
    describe_collection_error,
)

logger = logging.getLogger(__name__)

_STATES = ("idle", "busy", "pending", "offline", "completed", "unknown")
_ACTIVE_STATES = ("idle", "busy", "pending")
_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_COLLECTION_LOCK = asyncio.Lock()


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware else None


def _totals(instances: list[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {"total": len(instances)}
    for state in _STATES:
        totals[state] = sum(1 for item in instances if item.get("status") == state)
    totals["active"] = sum(totals[state] for state in _ACTIVE_STATES)
    return totals


def _group_summaries(
    instances: list[dict[str, Any]],
    key: str,
    *,
    fallback: str = "未知",
) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for instance in instances:
        name = str(instance.get(key) or fallback)
        group = groups.setdefault(
            name,
            {
                "name": name,
                "total": 0,
                "active": 0,
                "idle": 0,
                "busy": 0,
                "pending": 0,
                "offline": 0,
                "completed": 0,
                "unknown": 0,
                "queued_jobs": 0,
                "utilization": 0.0,
            },
        )
        group["total"] += 1
        state = str(instance.get("status") or "unknown")
        if state in _STATES:
            group[state] += 1
        else:
            group["unknown"] += 1
    for group in groups.values():
        group["active"] = group["idle"] + group["busy"] + group["pending"]
        group["utilization"] = (
            round(group["busy"] / group["active"] * 100, 1) if group["active"] else 0.0
        )
    return sorted(groups.values(), key=lambda item: (item["active"], item["total"]), reverse=True)


def _pool_summaries(
    pools: list[dict[str, Any]],
    instances: list[dict[str, Any]],
    queued_jobs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for pool in pools:
        name = str(pool.get("pool_name") or pool.get("scale_set_name") or "未知")
        group = groups.setdefault(
            name,
            {
                "name": name,
                "total": 0,
                "active": 0,
                "idle": 0,
                "busy": 0,
                "pending": 0,
                "offline": 0,
                "completed": 0,
                "unknown": 0,
                "queued_jobs": 0,
                "utilization": 0.0,
            },
        )
        group["total"] += int(pool.get("total") or 0)
        for state in _STATES:
            group[state] += int(pool.get(state) or 0)

    # A runner may not have a matching AutoscalingRunnerSet (for example when
    # the cluster user lacks permission to read that CRD). Keep those pools
    # visible instead of silently dropping runners from the overview.
    represented = {str(pool.get("pool_id")) for pool in pools}
    orphan_instances = [item for item in instances if str(item.get("pool_id")) not in represented]
    for group in _group_summaries(orphan_instances, "pool_name", fallback="未标注资源池"):
        existing = groups.setdefault(
            group["name"],
            {
                "name": group["name"],
                "total": 0,
                "active": 0,
                "idle": 0,
                "busy": 0,
                "pending": 0,
                "offline": 0,
                "completed": 0,
                "unknown": 0,
                "queued_jobs": 0,
                "utilization": 0.0,
            },
        )
        for key in ("total", "idle", "busy", "pending", "offline", "completed", "unknown"):
            existing[key] += int(group.get(key) or 0)

    queued_by_pool: Counter[str] = Counter(
        str(job.get("pool") or "未标注资源池") for job in (queued_jobs or [])
    )
    for pool_name, count in queued_by_pool.items():
        group = groups.setdefault(
            pool_name,
            {
                "name": pool_name,
                "total": 0,
                "active": 0,
                "idle": 0,
                "busy": 0,
                "pending": 0,
                "offline": 0,
                "completed": 0,
                "unknown": 0,
                "queued_jobs": 0,
                "utilization": 0.0,
            },
        )
        group["queued_jobs"] += count
    for group in groups.values():
        group["active"] = group["idle"] + group["busy"] + group["pending"]
        group["utilization"] = (
            round(group["busy"] / group["active"] * 100, 1) if group["active"] else 0.0
        )
    return sorted(
        groups.values(),
        key=lambda item: (item["active"], item["queued_jobs"], item["total"]),
        reverse=True,
    )


def _payload_counts(payload: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        return [], []
    return list(payload.get("instances") or []), list(payload.get("pools") or [])


class RunnerMonitoringService:
    """Collect, cache and aggregate live ARC runner data."""

    def __init__(self) -> None:
        self.timeout_seconds = max(int(settings.RUNNER_COLLECTION_TIMEOUT_SECONDS), 5)
        self.cache_seconds = max(int(settings.RUNNER_COLLECTION_CACHE_SECONDS), 0)
        self.failure_cooldown_seconds = max(
            int(settings.RUNNER_COLLECTION_FAILURE_COOLDOWN_SECONDS), 0
        )

    def _cache_key(self, clusters: list[KubernetesClusterConfig]) -> tuple[Any, ...]:
        return tuple(
            (
                cluster.id,
                cluster.name,
                getattr(cluster, "updated_at", None),
                getattr(cluster, "namespaces", None),
            )
            for cluster in clusters
        )

    async def collect(
        self,
        db: AsyncSession,
        clusters: list[KubernetesClusterConfig],
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        if not clusters:
            return {
                "generated_at": datetime.now(UTC).isoformat(),
                "instances": [],
                "pools": [],
                "errors": [],
                "clusters": [],
            }

        key = self._cache_key(clusters)
        now_monotonic = time.monotonic()
        cached = _CACHE.get(key)
        if not force and cached and now_monotonic < cached[0]:
            return cached[1]

        async with _COLLECTION_LOCK:
            now_monotonic = time.monotonic()
            cached = _CACHE.get(key)
            if not force and cached and now_monotonic < cached[0]:
                return cached[1]
            result = await self._collect_uncached(db, clusters, force=force)
            if self.cache_seconds:
                _CACHE[key] = (time.monotonic() + self.cache_seconds, result)
            return result

    async def _collect_uncached(
        self,
        db: AsyncSession,
        clusters: list[KubernetesClusterConfig],
        *,
        force: bool,
    ) -> dict[str, Any]:
        cluster_ids = [cluster.id for cluster in clusters]
        rows = {
            row.cluster_id: row
            for row in (
                await db.execute(
                    select(RunnerCollectionSnapshot).where(
                        RunnerCollectionSnapshot.cluster_id.in_(cluster_ids)
                    )
                )
            ).scalars().all()
        }
        now = datetime.now(UTC)
        cooling_down = {
            cluster.id
            for cluster in clusters
            if not force
            and (row := rows.get(cluster.id)) is not None
            and row.consecutive_failures > 0
            and row.last_attempt_at is not None
            and _aware(row.last_attempt_at) is not None
            and now - _aware(row.last_attempt_at) < timedelta(seconds=self.failure_cooldown_seconds)
        }

        async def timed(cluster: KubernetesClusterConfig) -> tuple[dict[str, Any], int]:
            started = time.perf_counter()
            try:
                data = await collect_cluster(cluster, timeout_seconds=self.timeout_seconds)
                return data, int((time.perf_counter() - started) * 1000)
            except BaseException:
                raise

        tasks = {
            cluster.id: asyncio.create_task(timed(cluster))
            for cluster in clusters
            if cluster.id not in cooling_down
        }
        outcomes: dict[int, tuple[dict[str, Any] | None, int, BaseException | None]] = {}
        for cluster_id, task in tasks.items():
            try:
                data, duration_ms = await task
                outcomes[cluster_id] = (data, duration_ms, None)
            except Exception as exc:  # noqa: BLE001 - each cluster must degrade independently
                outcomes[cluster_id] = (None, 0, exc)

        instances: list[dict[str, Any]] = []
        pools: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        health: list[dict[str, Any]] = []
        for cluster in clusters:
            row = rows.get(cluster.id)
            if cluster.id in cooling_down:
                stale_instances, stale_pools = _payload_counts(row.payload if row else None)
                instances.extend(stale_instances)
                pools.extend(stale_pools)
                has_snapshot = bool(row and row.last_success_at is not None)
                message = (
                    row.last_error
                    if row and row.last_error
                    else "最近一次采集失败，处于失败退避窗口"
                )
                health.append(
                    {
                        "cluster_name": cluster.name,
                        "status": "stale" if has_snapshot else "failed",
                        "live": False,
                        "stale": has_snapshot,
                        "instance_count": len(stale_instances),
                        "pool_count": len(stale_pools),
                        "last_attempt_at": _iso(row.last_attempt_at) if row else None,
                        "last_success_at": _iso(row.last_success_at) if row else None,
                        "duration_ms": int(row.duration_ms or 0) if row else 0,
                        "consecutive_failures": int(row.consecutive_failures or 0) if row else 0,
                        "error": message,
                        "warnings": [],
                    }
                )
                errors.append(
                    {
                        "cluster_name": cluster.name,
                        "error": message,
                        "code": "cooldown",
                        "stale": has_snapshot,
                        "last_success_at": _iso(row.last_success_at) if row else None,
                    }
                )
                continue

            data, duration_ms, exc = outcomes.get(cluster.id, (None, 0, RuntimeError("未执行采集")))
            if exc is None and data is not None:
                apply_inventory_attribution(data["instances"], data["pools"])
                warnings = list(data.get("warnings") or [])
                status_value = "partial" if warnings else "ok"
                if row is None:
                    row = RunnerCollectionSnapshot(cluster_id=cluster.id, cluster_name=cluster.name)
                    db.add(row)
                    rows[cluster.id] = row
                row.cluster_name = cluster.name
                row.last_attempt_at = now
                row.last_success_at = now
                row.duration_ms = duration_ms
                row.consecutive_failures = 0
                row.last_error = None
                row.payload = {
                    "instances": data["instances"],
                    "pools": data["pools"],
                }
                instances.extend(data["instances"])
                pools.extend(data["pools"])
                health.append(
                    {
                        "cluster_name": cluster.name,
                        "status": status_value,
                        "live": True,
                        "stale": False,
                        "instance_count": len(data["instances"]),
                        "pool_count": len(data["pools"]),
                        "last_attempt_at": _iso(now),
                        "last_success_at": _iso(now),
                        "duration_ms": duration_ms,
                        "consecutive_failures": 0,
                        "error": None,
                        "warnings": warnings,
                    }
                )
                continue

            if isinstance(exc, RunnerCollectionError):
                message, code = exc.message, exc.code
            else:
                message, code = describe_collection_error(exc or RuntimeError("采集失败"))
            logger.warning("Runner collection failed for %s: %s", cluster.name, message)
            if row is None:
                row = RunnerCollectionSnapshot(cluster_id=cluster.id, cluster_name=cluster.name)
                db.add(row)
                rows[cluster.id] = row
            stale_instances, stale_pools = _payload_counts(row.payload)
            row.cluster_name = cluster.name
            row.last_attempt_at = now
            row.duration_ms = duration_ms
            row.consecutive_failures = int(row.consecutive_failures or 0) + 1
            row.last_error = message
            if row.last_success_at is not None:
                instances.extend(stale_instances)
                pools.extend(stale_pools)
                health.append(
                    {
                        "cluster_name": cluster.name,
                        "status": "stale",
                        "live": False,
                        "stale": True,
                        "instance_count": len(stale_instances),
                        "pool_count": len(stale_pools),
                        "last_attempt_at": _iso(now),
                        "last_success_at": _iso(row.last_success_at),
                        "duration_ms": duration_ms,
                        "consecutive_failures": row.consecutive_failures,
                        "error": message,
                        "warnings": [],
                    }
                )
                errors.append(
                    {
                        "cluster_name": cluster.name,
                        "error": message,
                        "code": code,
                        "stale": True,
                        "last_success_at": _iso(row.last_success_at),
                    }
                )
            else:
                health.append(
                    {
                        "cluster_name": cluster.name,
                        "status": "failed",
                        "live": False,
                        "stale": False,
                        "instance_count": 0,
                        "pool_count": 0,
                        "last_attempt_at": _iso(now),
                        "last_success_at": _iso(row.last_success_at),
                        "duration_ms": duration_ms,
                        "consecutive_failures": row.consecutive_failures,
                        "error": message,
                        "warnings": [],
                    }
                )
                errors.append(
                    {
                        "cluster_name": cluster.name,
                        "error": message,
                        "code": code,
                        "stale": False,
                        "last_success_at": _iso(row.last_success_at),
                    }
                )

        try:
            await db.commit()
        except Exception as exc:  # pragma: no cover - infrastructure failure path
            await db.rollback()
            logger.warning("Failed to persist runner collection snapshots: %s", exc)

        return {
            "generated_at": now.isoformat(),
            "instances": instances,
            "pools": pools,
            "errors": errors,
            "clusters": health,
        }

    async def list_instances(
        self,
        db: AsyncSession,
        clusters: list[KubernetesClusterConfig],
        *,
        status: str | None = None,
        cluster_name: str | None = None,
        repository: str | None = None,
        label: str | None = None,
        q: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        result = await self.collect(db, clusters, force=force)
        instances = list(result["instances"])
        if status:
            instances = [item for item in instances if item.get("status") == status]
        if cluster_name:
            needle = cluster_name.lower()
            instances = [
                item for item in instances if needle in str(item.get("cluster_name") or "").lower()
            ]
        if repository:
            needle = repository.lower()
            instances = [
                item for item in instances if needle in str(item.get("repository") or "").lower()
            ]
        if label:
            needle = label.lower()
            instances = [
                item
                for item in instances
                if any(needle in str(value).lower() for value in item.get("runner_labels") or [])
                or needle in str(item.get("pool_name") or "").lower()
            ]
        if q:
            needle = q.lower()

            def matches(item: dict[str, Any]) -> bool:
                job = item.get("current_job") or {}
                haystack = " ".join(
                    str(value or "")
                    for value in (
                        item.get("runner_name"),
                        item.get("runner_resource_name"),
                        item.get("node_name"),
                        item.get("namespace"),
                        item.get("pool_name"),
                        item.get("repository"),
                        job.get("job_name"),
                        job.get("repository"),
                        job.get("workflow_name"),
                    )
                ).lower()
                return needle in haystack

            instances = [item for item in instances if matches(item)]
        return {
            "generated_at": result["generated_at"],
            "instances": instances,
            "totals": _totals(instances),
            "errors": result["errors"],
            "cluster_health": result["clusters"],
        }

    async def overview(
        self,
        db: AsyncSession,
        clusters: list[KubernetesClusterConfig],
        *,
        queued_jobs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        result = await self.collect(db, clusters)
        instances = result["instances"]
        totals = _totals(instances)
        totals["pools"] = len(result["pools"])
        totals["queued_jobs"] = len(queued_jobs or [])
        totals["clusters"] = len(result["clusters"])
        totals["clusters_stale"] = sum(
            1 for item in result["clusters"] if item.get("status") in ("stale", "failed")
        )
        by_pool = _pool_summaries(result["pools"], instances, queued_jobs)
        return {
            "generated_at": result["generated_at"],
            "totals": totals,
            "by_cluster": _group_summaries(instances, "cluster_name"),
            "by_pool": by_pool,
            "top_busy_pools": sorted(
                (item for item in by_pool if item["active"] > 0),
                key=lambda item: (item["utilization"], item["busy"]),
                reverse=True,
            )[:5],
            "top_queue_pools": sorted(
                (item for item in by_pool if item["queued_jobs"] > 0),
                key=lambda item: item["queued_jobs"],
                reverse=True,
            )[:5],
            "errors": result["errors"],
            "cluster_health": result["clusters"],
        }

    async def repository_pools(
        self,
        db: AsyncSession,
        clusters: list[KubernetesClusterConfig],
        *,
        queued_jobs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        result = await self.collect(db, clusters)
        pools_by_repository: dict[str, dict[str, Any]] = {}

        for route in inventory_routes():
            repository = str(route.get("repository") or "")
            if not repository:
                continue
            pool = pools_by_repository.setdefault(repository, self._empty_repository_pool(repository))
            pool["routes"] += 1
            pool["target_clusters"].update(str(item) for item in route.get("target_clusters") or [])
            pool["chip_types"].update(str(item) for item in route.get("chip_types") or [])

        for live_pool in result["pools"]:
            repository = str(live_pool.get("repository") or "未归属仓库")
            pool = pools_by_repository.setdefault(repository, self._empty_repository_pool(repository))
            pool["scale_sets"].append(
                {
                    "pool_id": live_pool["pool_id"],
                    "pool_name": live_pool.get("pool_name") or live_pool.get("scale_set_name") or "未知",
                    "scale_set_name": live_pool.get("scale_set_name"),
                    "cluster_name": live_pool["cluster_name"],
                    "namespace": live_pool.get("namespace"),
                    "phase": live_pool.get("phase"),
                    "repository": live_pool.get("repository"),
                    "runner_group": live_pool.get("runner_group"),
                    "labels": list(live_pool.get("labels") or []),
                    "min_runners": int(live_pool.get("min_runners") or 0),
                    "max_runners": int(live_pool.get("max_runners") or 0),
                    "total": int(live_pool.get("total") or 0),
                    "active": int(live_pool.get("active") or 0),
                    "idle": int(live_pool.get("idle") or 0),
                    "busy": int(live_pool.get("busy") or 0),
                    "pending": int(live_pool.get("pending") or 0),
                    "offline": int(live_pool.get("offline") or 0),
                    "completed": int(live_pool.get("completed") or 0),
                    "unknown": int(live_pool.get("unknown") or 0),
                    "utilization": float(live_pool.get("utilization") or 0),
                }
            )
            for state in ("total", "idle", "busy", "pending", "offline", "completed", "unknown"):
                pool[f"live_{state}" if state == "total" else state] += int(live_pool.get(state) or 0)
            pool["configured_runners"] = sum(
                int(item.get("max_runners") or 0)
                for item in pool["scale_sets"]
            )
            pool["configured_min"] = sum(
                int(item.get("min_runners") or 0) for item in pool["scale_sets"]
            )
            if live_pool.get("repository") is None:
                pool["target_clusters"].update(inventory_clusters_for_repository(repository))

        # Orphan runners (no ARS permission / stale object) still belong in a
        # repository bucket if their repository is known.
        represented = {str(item["pool_id"]) for item in result["pools"]}
        for instance in result["instances"]:
            repository = str(instance.get("repository") or "")
            if not repository or str(instance.get("pool_id")) in represented:
                continue
            pool = pools_by_repository.setdefault(repository, self._empty_repository_pool(repository))
            pool["live_total"] += 1
            state = str(instance.get("status") or "unknown")
            if state in _STATES:
                pool[state] += 1
            else:
                pool["unknown"] += 1

        for job in queued_jobs or []:
            repository = str(job.get("repository") or "")
            if not repository:
                continue
            pool = pools_by_repository.setdefault(repository, self._empty_repository_pool(repository))
            pool["queued_jobs"] += 1

        rows: list[dict[str, Any]] = []
        for pool in pools_by_repository.values():
            pool["target_clusters"] = sorted(pool["target_clusters"])
            pool["chip_types"] = sorted(pool["chip_types"])
            pool["active"] = pool["idle"] + pool["busy"] + pool["pending"]
            pool["utilization"] = (
                round(pool["busy"] / pool["active"] * 100, 1) if pool["active"] else 0.0
            )
            pool["scale_sets"].sort(
                key=lambda item: (item["cluster_name"], str(item.get("namespace") or ""), item["pool_name"])
            )
            rows.append(pool)
        rows.sort(key=lambda item: (item["active"], item["live_total"], item["queued_jobs"]), reverse=True)
        return {
            "generated_at": result["generated_at"],
            "pools": rows,
            "errors": result["errors"],
        }

    @staticmethod
    def _empty_repository_pool(repository: str) -> dict[str, Any]:
        return {
            "repository": repository,
            "routes": 0,
            "configured_runners": 0,
            "configured_min": 0,
            "target_clusters": set(),
            "chip_types": set(),
            "live_total": 0,
            "idle": 0,
            "busy": 0,
            "pending": 0,
            "offline": 0,
            "completed": 0,
            "unknown": 0,
            "queued_jobs": 0,
            "active": 0,
            "utilization": 0.0,
            "scale_sets": [],
        }


def inventory_clusters_for_repository(repository: str) -> set[str]:
    clusters: set[str] = set()
    for route in inventory_routes():
        if str(route.get("repository") or "") == repository:
            clusters.update(str(item) for item in route.get("target_clusters") or [])
    return clusters
