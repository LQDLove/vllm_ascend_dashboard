"""Data quality metrics for the runner monitoring data sources."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _pct(numerator: int, denominator: int) -> float:
    return round(numerator / denominator * 100, 1) if denominator else 0.0


def evaluate_data_quality(
    instances: list[dict[str, Any]],
    errors: list[dict[str, str]],
    cluster_total: int,
    cluster_health: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    total = len(instances)
    current_jobs: list[dict[str, Any]] = [
        item["current_job"]
        for item in instances
        if isinstance(item.get("current_job"), dict)
    ]
    with_job = len(current_jobs)
    linked = sum(1 for job in current_jobs if job.get("job_url"))
    with_repository = sum(1 for job in current_jobs if job.get("repository"))
    status_known = sum(1 for item in instances if item.get("status") and item["status"] != "unknown")
    pool_named = sum(1 for item in instances if item.get("pool_name"))
    node_named = sum(1 for item in instances if item.get("node_name"))
    repository_named = sum(1 for item in instances if item.get("repository"))
    name_present = sum(1 for item in instances if item.get("runner_name"))
    health = cluster_health or []
    stale_clusters = sum(1 for item in health if item.get("status") == "stale")
    failed_clusters = sum(1 for item in health if item.get("status") == "failed")
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "clusters_total": cluster_total,
        "clusters_ok": sum(1 for item in health if item.get("status") in ("ok", "partial"))
        if health
        else max(cluster_total - len(errors), 0),
        "clusters_failed": len(errors),
        "stale_clusters": stale_clusters,
        "failed_clusters": failed_clusters,
        "runners_total": total,
        "runner_name_rate": _pct(name_present, total),
        "status_known_rate": _pct(status_known, total),
        "pool_name_rate": _pct(pool_named, total),
        "node_name_rate": _pct(node_named, total),
        "repository_rate": _pct(repository_named, total),
        "current_job_rate": _pct(with_job, total),
        "job_link_rate": _pct(linked, with_job),
        "repository_match_rate": _pct(with_repository, with_job),
        "cluster_health": health,
        "errors": errors,
    }
