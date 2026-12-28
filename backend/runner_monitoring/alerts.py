"""Live runner anomaly detection used by the runner monitoring alerts view."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

_QUEUE_BACKLOG_THRESHOLD = 5
_PENDING_THRESHOLD = 5
_MAX_NAMES = 5


def _alert(
    rule: str,
    severity: str,
    title: str,
    detail: str,
    *,
    repository: str | None = None,
    cluster_name: str | None = None,
    pool: str | None = None,
    count: int = 0,
    action_url: str | None = None,
    last_success_at: str | None = None,
) -> dict[str, Any]:
    return {
        "id": f"{rule}:{cluster_name or repository or pool or 'global'}",
        "rule": rule,
        "severity": severity,
        "title": title,
        "detail": detail,
        "repository": repository,
        "cluster_name": cluster_name,
        "pool": pool,
        "count": count,
        "action_url": action_url,
        "last_success_at": last_success_at,
    }


def _wait_minutes(now: datetime, oldest: Any) -> int | None:
    if not oldest:
        return None
    try:
        queued_at = datetime.fromisoformat(str(oldest).replace("Z", "+00:00"))
    except ValueError:
        return None
    if queued_at.tzinfo is None:
        queued_at = queued_at.replace(tzinfo=UTC)
    return max(int((now - queued_at).total_seconds() // 60), 0)


def evaluate_alerts(
    instances: list[dict[str, Any]],
    errors: list[dict[str, str]],
    queued_jobs: list[dict[str, Any]],
    cluster_health: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate live runner, collection and queue facts into one alert list."""

    now = datetime.now(UTC)
    alerts: list[dict[str, Any]] = []
    health = cluster_health or []

    if health:
        for cluster in health:
            cluster_name = str(cluster.get("cluster_name") or "未知集群")
            status = str(cluster.get("status") or "")
            if status == "failed":
                alerts.append(
                    _alert(
                        "collect_failed",
                        "critical",
                        f"集群 {cluster_name} 采集失败",
                        f"{cluster.get('error') or '未知错误'}；当前没有可用的历史快照",
                        cluster_name=cluster_name,
                        action_url="/runners?tab=collection",
                        last_success_at=cluster.get("last_success_at"),
                    )
                )
            elif status == "stale":
                alerts.append(
                    _alert(
                        "collect_stale",
                        "warning",
                        f"集群 {cluster_name} 暂未更新，显示最近快照",
                        f"{cluster.get('error') or '采集失败'}；保留 {cluster.get('instance_count', 0)} 个 Runner 的最近成功数据",
                        cluster_name=cluster_name,
                        count=int(cluster.get("instance_count") or 0),
                        action_url="/runners?tab=collection",
                        last_success_at=cluster.get("last_success_at"),
                    )
                )
            elif status == "partial" and cluster.get("warnings"):
                alerts.append(
                    _alert(
                        "collect_partial",
                        "info",
                        f"集群 {cluster_name} 部分字段采集不完整",
                        "；".join(str(item) for item in cluster.get("warnings") or []),
                        cluster_name=cluster_name,
                        action_url="/runners?tab=collection",
                    )
                )
    else:
        for error in errors:
            alerts.append(
                _alert(
                    "collect_failed",
                    "warning",
                    f"集群 {error.get('cluster_name')} 采集失败",
                    error.get("error") or "未知错误",
                    cluster_name=error.get("cluster_name"),
                    action_url="/runners?tab=collection",
                )
            )

    offline_by_cluster: dict[str, list[str]] = defaultdict(list)
    pending_by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for instance in instances:
        cluster_name = str(instance.get("cluster_name") or "未知集群")
        if instance.get("status") == "offline":
            offline_by_cluster[cluster_name].append(str(instance.get("runner_name") or "unknown"))
        elif instance.get("status") == "pending":
            pending_by_cluster[cluster_name].append(instance)

    for cluster_name, names in offline_by_cluster.items():
        alerts.append(
            _alert(
                "runner_offline",
                "critical",
                f"{cluster_name} 有 {len(names)} 个 Runner 离线",
                "、".join(names[:_MAX_NAMES]) + (" 等" if len(names) > _MAX_NAMES else ""),
                cluster_name=cluster_name,
                count=len(names),
                action_url="/runners?tab=instances&status=offline",
            )
        )

    for cluster_name, pending in pending_by_cluster.items():
        longest = max((int(item.get("pending_seconds") or 0) for item in pending), default=0)
        if len(pending) < _PENDING_THRESHOLD and longest < 300:
            continue
        names = [
            str(item.get("runner_name") or item.get("runner_resource_name") or "unknown")
            for item in pending
        ]
        detail = "、".join(names[:_MAX_NAMES]) + (" 等" if len(names) > _MAX_NAMES else "")
        detail += f"；最长等待 {int(longest // 60)} 分钟" if longest >= 60 else f"；已等待 {longest} 秒"
        alerts.append(
            _alert(
                "runner_pending",
                "warning",
                f"{cluster_name} 有 {len(pending)} 个 Runner 等待调度",
                detail,
                cluster_name=cluster_name,
                count=len(pending),
                action_url="/runners?tab=instances&status=pending",
            )
        )

    repository_state: dict[str, Counter[str]] = defaultdict(Counter)
    for instance in instances:
        repository = str(instance.get("repository") or "")
        if not repository:
            continue
        state = str(instance.get("status") or "unknown")
        if state in ("idle", "busy", "pending"):
            repository_state[repository][state] += 1

    queued_by_repository: Counter[str] = Counter()
    queued_by_pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for job in queued_jobs:
        repository = str(job.get("repository") or "")
        if repository:
            queued_by_repository[repository] += 1
        pool = str(job.get("pool") or "未标注资源池")
        queued_by_pool[pool].append(job)

    for repository, count in queued_by_repository.items():
        repository_counts = repository_state.get(repository, Counter())
        total = sum(repository_counts.values())
        idle = repository_counts.get("idle", 0)
        if total == 0:
            alerts.append(
                _alert(
                    "no_runner_available",
                    "critical",
                    f"{repository} 没有可用 Runner",
                    f"当前排队 {count} 个 Job，未采集到该仓库的在线 Runner",
                    repository=repository,
                    count=count,
                    action_url=f"/runners?tab=instances&repository={quote(repository, safe='')}",
                )
            )
        elif idle == 0 and count > 0:
            pending = repository_counts.get("pending", 0)
            alerts.append(
                _alert(
                    "no_idle_runner",
                    "critical",
                    f"{repository} 无空闲 Runner",
                    f"当前排队 {count} 个 Job，活跃 Runner {total} 个（忙碌 {repository_counts.get('busy', 0)}、等待调度 {pending}），空闲 0 个",
                    repository=repository,
                    count=count,
                    action_url=f"/runners?tab=instances&repository={quote(repository, safe='')}",
                )
            )
        elif count >= _QUEUE_BACKLOG_THRESHOLD:
            alerts.append(
                _alert(
                    "queue_backlog",
                    "warning",
                    f"{repository} 队列积压",
                    f"当前排队 {count} 个 Job，空闲 Runner {idle} 个",
                    repository=repository,
                    count=count,
                    action_url=f"/runners?tab=jobs&repository={quote(repository, safe='')}",
                )
            )

    for pool, jobs in queued_by_pool.items():
        if len(jobs) < _QUEUE_BACKLOG_THRESHOLD:
            continue
        queued_times = [str(job["queued_at"]) for job in jobs if job.get("queued_at")]
        oldest = min(queued_times) if queued_times else None
        minutes = _wait_minutes(now, oldest)
        oldest_text = f"，最长等待 {minutes} 分钟" if minutes is not None else ""
        alerts.append(
            _alert(
                "pool_queue_backlog",
                "warning",
                f"资源池 {pool} 队列积压",
                f"排队 {len(jobs)} 个 Job{oldest_text}",
                pool=pool,
                count=len(jobs),
                action_url=f"/runners?tab=jobs&pool={quote(pool, safe='')}",
            )
        )

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda item: (severity_order.get(item["severity"], 9), item["rule"]))
    return {
        "generated_at": now.isoformat(),
        "totals": {
            "total": len(alerts),
            "critical": sum(1 for item in alerts if item["severity"] == "critical"),
            "warning": sum(1 for item in alerts if item["severity"] == "warning"),
            "info": sum(1 for item in alerts if item["severity"] == "info"),
        },
        "alerts": alerts,
    }
