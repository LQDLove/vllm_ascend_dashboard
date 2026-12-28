"""Live ARC runner collection and normalization.

An ARC runner is represented by three Kubernetes objects that must be joined to
answer the questions an operator actually asks:

* ``EphemeralRunner`` carries the GitHub job assignment and runner phase.
* ``Pod`` (same namespace/name) carries the scheduled node, scheduling
  conditions and container state.
* ``AutoscalingRunnerSet`` carries the logical pool, repository, labels and
  min/max capacity.

The collector keeps the Kubernetes-facing code isolated from aggregation and
API code so the field mapping can be tested without a cluster.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from kubernetes_asyncio.client.exceptions import ApiException

from infrastructure.clients.kubernetes_client import (
    KubernetesClientFactory,
    list_all_autoscaling_runner_sets,
    list_all_ephemeral_runners,
    list_ephemeral_runners,
    list_pods,
)
from infrastructure.persistence.models import KubernetesClusterConfig
from resource_dashboard.service import parse_job_workflow_ref

logger = logging.getLogger(__name__)

ARC_GROUP = "actions.github.com"
RUNNER_LABEL_SELECTOR = "actions-ephemeral-runner=true"
_RUNNER_FINAL_PHASES = {"succeeded", "failed", "outdated"}
_RUNNER_FAILED_PHASES = {"failed", "outdated"}
_NAMESPACE_SEPARATOR = ","


class RunnerCollectionError(RuntimeError):
    """A cluster could not be collected, with an operator-readable message."""

    def __init__(self, message: str, *, code: str = "collection_error") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return str(value)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _get(source: Any, key: str, default: Any = None) -> Any:
    if isinstance(source, dict):
        return source.get(key, default)
    return getattr(source, key, default)


def _metadata(obj: Any) -> dict[str, Any]:
    metadata = _get(obj, "metadata", {}) or {}
    return {
        "name": _get(metadata, "name"),
        "namespace": _get(metadata, "namespace"),
        "labels": dict(_get(metadata, "labels", {}) or {}),
        "annotations": dict(_get(metadata, "annotations", {}) or {}),
        "creationTimestamp": _get(metadata, "creation_timestamp") or _get(metadata, "creationTimestamp"),
    }


def _configured_namespaces(cluster: KubernetesClusterConfig) -> list[str]:
    values = [
        item.strip()
        for item in (cluster.namespaces or "").split(_NAMESPACE_SEPARATOR)
        if item.strip()
    ]
    return list(dict.fromkeys(values))


def _api_exception_message(exc: ApiException) -> str:
    status = getattr(exc, "status", None)
    reason = str(getattr(exc, "reason", "") or "").strip()
    if status == 401:
        return "Kubernetes 鉴权失败（401），请检查 kubeconfig 凭据是否过期"
    if status == 403:
        return "Kubernetes 权限不足（403），无法读取 ARC 资源"
    if status == 404:
        return "目标资源不存在（404）"
    if status and status >= 500:
        return f"Kubernetes API 返回 {status}{('：' + reason) if reason else ''}"
    if reason:
        return f"Kubernetes API 错误（{status or '未知状态'}）：{reason}"
    return f"Kubernetes API 错误（{status or '未知状态'}）"


def describe_collection_error(exc: BaseException) -> tuple[str, str]:
    """Return a human-readable message and a stable machine code."""

    if isinstance(exc, RunnerCollectionError):
        return exc.message, exc.code
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return "Kubernetes API 响应超时", "timeout"
    if isinstance(exc, ApiException):
        code = f"http_{getattr(exc, 'status', 'unknown')}"
        return _api_exception_message(exc), code
    if type(exc).__name__ == "InvalidToken":
        return (
            "Kubeconfig 凭据无法解密，请检查 KUBECONFIG_ENCRYPTION_KEY 与 JWT_SECRET 是否一致",
            "kubeconfig_decrypt",
        )
    text = str(exc).strip()
    if "timed out" in text.lower() or "timeout" in text.lower():
        return "Kubernetes API 响应超时", "timeout"
    if "connection" in text.lower() or "connect" in text.lower():
        return f"无法连接 Kubernetes API：{text or type(exc).__name__}", "connection"
    return text or type(exc).__name__, "collection_error"


def _is_not_found(exc: BaseException) -> bool:
    if isinstance(exc, ApiException):
        return getattr(exc, "status", None) == 404
    text = str(exc).lower()
    return "404" in text and ("not found" in text or "could not find" in text)


def _is_forbidden(exc: BaseException) -> bool:
    if isinstance(exc, ApiException):
        return getattr(exc, "status", None) == 403
    return "forbidden" in str(exc).lower()


async def _list_runners(api_client: Any, cluster: KubernetesClusterConfig) -> list[dict[str, Any]]:
    """List runners cluster-wide, falling back to configured namespaces on 403."""

    try:
        return list(await list_all_ephemeral_runners(api_client))
    except Exception as exc:
        if _is_not_found(exc):
            logger.info("Cluster %s does not have the ARC EphemeralRunner CRD", cluster.name)
            return []
        if not _is_forbidden(exc):
            raise
        namespaces = _configured_namespaces(cluster)
        if not namespaces:
            raise
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        last_error: Exception | None = None
        for namespace in namespaces:
            try:
                runners = await list_ephemeral_runners(api_client, namespace)
            except Exception as namespace_exc:
                last_error = namespace_exc
                if _is_not_found(namespace_exc):
                    continue
                continue
            for runner in runners:
                key = f"{namespace}/{(runner.get('metadata') or {}).get('name') or ''}"
                if key not in seen:
                    seen.add(key)
                    items.append(runner)
        if not items and last_error is not None and not _is_not_found(last_error):
            raise last_error
        return items


async def _list_runner_sets(
    api_client: Any, cluster: KubernetesClusterConfig
) -> list[dict[str, Any]]:
    """List AutoscalingRunnerSet objects; absence is not a collection failure."""

    try:
        return list(await list_all_autoscaling_runner_sets(api_client))
    except Exception as exc:
        if _is_not_found(exc):
            return []
        if not _is_forbidden(exc):
            raise
        namespaces = _configured_namespaces(cluster)
        if not namespaces:
            raise
        from infrastructure.clients.kubernetes_client import list_namespaced_autoscaling_runner_sets

        items: list[dict[str, Any]] = []
        last_error: Exception | None = None
        for namespace in namespaces:
            try:
                items.extend(await list_namespaced_autoscaling_runner_sets(api_client, namespace))
            except Exception as namespace_exc:
                last_error = namespace_exc
                if _is_not_found(namespace_exc):
                    continue
                continue
        if not items and last_error is not None and not _is_not_found(last_error):
            raise last_error
        return items


async def _list_runner_pods(
    api_client: Any,
    cluster: KubernetesClusterConfig,
    runner_names: dict[tuple[str, str], str],
) -> list[Any]:
    """List runner Pods, using configured/observed namespaces as a fallback."""

    if not runner_names:
        return []
    try:
        pods = list(await list_pods(api_client, None, RUNNER_LABEL_SELECTOR))
        if pods:
            return pods
    except Exception as exc:
        if not _is_forbidden(exc):
            raise

    namespaces = list(
        dict.fromkeys(
            _configured_namespaces(cluster)
            + [namespace for namespace, _ in runner_names if namespace]
        )
    )
    if not namespaces:
        return []
    pods = []
    last_error: Exception | None = None
    for namespace in namespaces:
        try:
            pods.extend(await list_pods(api_client, [namespace], RUNNER_LABEL_SELECTOR))
        except Exception as exc:
            last_error = exc
    # Older ARC versions did not always set the selector label. Do a bounded
    # name match inside runner namespaces before giving up on node information.
    if not pods and runner_names:
        for namespace in namespaces:
            try:
                namespace_pods = await list_pods(api_client, [namespace], None)
            except Exception as exc:
                last_error = exc
                continue
            for pod in namespace_pods:
                pod_meta = _metadata(pod)
                if (pod_meta.get("namespace"), pod_meta.get("name")) in runner_names:
                    pods.append(pod)
    if not pods and last_error is not None:
        raise last_error
    return pods


def _pod_info(pod: Any | None) -> dict[str, Any]:
    if pod is None:
        return {}
    metadata = _metadata(pod)
    status = _get(pod, "status", {}) or {}
    spec = _get(pod, "spec", {}) or {}
    conditions = list(_get(status, "conditions", []) or [])
    scheduled_reason = None
    scheduled_message = None
    scheduled_at = None
    ready = False
    for condition in conditions:
        condition_type = str(_get(condition, "type") or "")
        condition_status = str(_get(condition, "status") or "")
        if condition_type == "PodScheduled":
            if condition_status == "True":
                scheduled_at = _iso(_get(condition, "last_transition_time") or _get(condition, "lastTransitionTime"))
            else:
                scheduled_reason = _get(condition, "reason")
                scheduled_message = _get(condition, "message")
        if condition_type == "Ready" and condition_status == "True":
            ready = True
    waiting_reasons: list[str] = []
    for container_status in _get(status, "container_statuses", None) or _get(status, "containerStatuses", None) or []:
        state = _get(container_status, "state", {}) or {}
        waiting = _get(state, "waiting", None)
        if waiting is not None:
            reason = _get(waiting, "reason")
            if reason:
                waiting_reasons.append(str(reason))
    return {
        "pod_name": metadata.get("name"),
        "pod_phase": _get(status, "phase"),
        "pod_reason": _get(status, "reason"),
        "pod_message": _get(status, "message"),
        "pod_ip": _get(status, "pod_ip") or _get(status, "podIP"),
        "host_ip": _get(status, "host_ip") or _get(status, "hostIP"),
        "pod_started_at": _iso(_get(status, "start_time") or _get(status, "startTime")),
        "pod_created_at": _iso(metadata.get("creationTimestamp")),
        "node_name": _get(spec, "node_name") or _get(spec, "nodeName"),
        "node_selector": dict(_get(spec, "node_selector", {}) or _get(spec, "nodeSelector", {}) or {}),
        "scheduling_reason": scheduled_reason,
        "scheduling_message": scheduled_message,
        "scheduled_at": scheduled_at,
        "pod_ready": ready,
        "container_waiting_reasons": waiting_reasons,
        "pod_found": True,
    }


def _labels_from_pool(pool: dict[str, Any] | None) -> list[str]:
    if not pool:
        return []
    labels = pool.get("labels") or []
    if isinstance(labels, str):
        return [labels]
    return [str(label) for label in labels if label]


def _repository_from_url(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(str(url))
    path = parsed.path.strip("/").removesuffix(".git")
    parts = [part for part in path.split("/") if part]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return None


def _repository_from_labels(labels: dict[str, Any], url: str | None) -> str | None:
    organization = labels.get("actions.github.com/organization")
    repository = labels.get("actions.github.com/repository")
    if organization and repository:
        return f"{organization}/{repository}"
    return _repository_from_url(url)


def _scale_set_key(metadata: dict[str, Any], spec: dict[str, Any]) -> str:
    return str(metadata.get("namespace") or "_") + "/" + str(metadata.get("name") or "unknown")


def build_runner_pools(
    cluster_name: str,
    runner_sets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    pools: list[dict[str, Any]] = []
    for runner_set in runner_sets:
        metadata = _metadata(runner_set)
        spec = dict(_get(runner_set, "spec", {}) or {})
        status = dict(_get(runner_set, "status", {}) or {})
        namespace = metadata.get("namespace")
        name = str(metadata.get("name") or "unknown")
        runner_scale_set_name = spec.get("runnerScaleSetName") or name
        labels = spec.get("runnerScaleSetLabels") or []
        if isinstance(labels, str):
            labels = [labels]
        labels = [str(label) for label in labels if label]
        pools.append(
            {
                "pool_id": f"{cluster_name}/{namespace or '_'}/{name}",
                "pool_name": str(runner_scale_set_name),
                "scale_set_name": name,
                "runner_scale_set_name": str(runner_scale_set_name),
                "cluster_name": cluster_name,
                "namespace": namespace,
                "repository": _repository_from_labels(
                    metadata.get("labels") or {},
                    spec.get("githubConfigUrl"),
                ),
                "runner_group": spec.get("runnerGroup"),
                "github_config_url": spec.get("githubConfigUrl"),
                "min_runners": _as_int(spec.get("minRunners")) or 0,
                "max_runners": _as_int(spec.get("maxRunners")) or 0,
                "labels": labels,
                "phase": str(status.get("phase") or "").lower() or "unknown",
            }
        )
    pools.sort(key=lambda item: (item["cluster_name"], str(item["namespace"] or ""), item["scale_set_name"]))
    return pools


def _match_pool(
    runner_metadata: dict[str, Any],
    runner_status: dict[str, Any],
    pools_by_name: dict[str, list[dict[str, Any]]],
    pools_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    labels = runner_metadata.get("labels") or {}
    annotations = runner_metadata.get("annotations") or {}
    namespace = runner_metadata.get("namespace")
    candidates = [
        labels.get("actions.github.com/scale-set-name"),
        annotations.get("actions.github.com/scale-set-name"),
        annotations.get("actions.github.com/runner-scale-set-name"),
        runner_status.get("runnerScaleSetName"),
        runner_status.get("scaleSetName"),
        _get(runner_status, "runnerScaleSetName"),
    ]
    for candidate in candidates:
        if not candidate:
            continue
        candidate = str(candidate)
        for pool in pools_by_name.get(candidate, []):
            if not namespace or not pool.get("namespace") or pool["namespace"] == namespace:
                return pool
        for pool in pools_by_id.values():
            if candidate in (pool.get("scale_set_name"), pool.get("runner_scale_set_name"), pool.get("pool_name")):
                if not namespace or not pool.get("namespace") or pool["namespace"] == namespace:
                    return pool
    return None


def _runner_phase(status: dict[str, Any]) -> str:
    return str(status.get("phase") or "").strip().lower()


def _runner_has_job(status: dict[str, Any]) -> bool:
    return bool(
        status.get("jobWorkflowRef")
        or status.get("jobId")
        or status.get("jobID")
        or status.get("jobRequestId")
    )


def _runner_status(
    phase: str,
    pod_phase: str,
    has_job: bool,
    pod_found: bool,
    created_at: datetime | None,
    now: datetime,
) -> tuple[str, str]:
    """Map ARC phase + Pod phase to an operator-facing status.

    Returns ``(status, queue_state)``. Pending is a first-class state: it means
    the runner exists but is still waiting for a node or for the runner
    controller, which is different from a healthy idle runner.
    """

    if phase in _RUNNER_FINAL_PHASES:
        if phase in _RUNNER_FAILED_PHASES:
            return "offline", "failed"
        return "completed", "completed"
    if pod_phase == "Failed":
        return "offline", "failed"
    if pod_phase == "Succeeded":
        return "completed", "completed"
    if pod_phase == "Pending":
        return "pending", "waiting_pod"
    if pod_phase == "Running":
        return ("busy", "running") if has_job else ("idle", "idle")
    if phase == "running":
        return ("busy", "running") if has_job else ("idle", "idle")
    if phase == "pending":
        return "pending", "waiting_runner"
    if has_job:
        return "busy", "running"
    if pod_found:
        return "idle", "idle"
    if created_at is not None:
        age = (now - created_at).total_seconds()
        if age < 120:
            return "pending", "waiting_pod"
    if phase == "unknown" or not phase:
        return "unknown", "unknown"
    return "offline", "failed"


def _job_from_status(
    status: dict[str, Any],
    repository: str | None,
    started_at: str | None,
) -> dict[str, Any] | None:
    job_ref = status.get("jobWorkflowRef")
    job_info = parse_job_workflow_ref(job_ref) or {}
    job_id = _as_int(status.get("jobId") or status.get("jobID") or status.get("job_id"))
    run_id = _as_int(
        status.get("workflowRunId")
        or status.get("workflowRunID")
        or status.get("runID")
        or status.get("runId")
    )
    job_name = status.get("jobDisplayName") or status.get("jobName")
    if not (job_ref or job_id or job_name):
        return None
    job_repository = status.get("jobRepositoryName") or job_info.get("repository") or repository
    job_url = None
    run_url = None
    if job_repository and run_id:
        run_url = f"https://github.com/{job_repository}/actions/runs/{run_id}"
        if job_id:
            job_url = f"{run_url}/job/{job_id}"
    return {
        "job_id": job_id,
        "run_id": run_id,
        "repository": job_repository,
        "workflow_name": job_info.get("workflow_path"),
        "job_name": job_name,
        "job_url": job_url,
        "run_url": run_url,
        "started_at": _iso(status.get("startedAt") or status.get("jobStartedAt")) or started_at,
    }


def build_runner_instances(
    cluster_name: str,
    runners: list[dict[str, Any]],
    pods: list[Any],
    pools: list[dict[str, Any]],
    *,
    observed_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Normalize CRDs into runner instances with node, queue and job fields."""

    now = observed_at or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    pool_by_id = {str(pool["pool_id"]): pool for pool in pools}
    pools_by_name: dict[str, list[dict[str, Any]]] = {}
    for pool in pools:
        for key in ("scale_set_name", "runner_scale_set_name", "pool_name"):
            value = str(pool.get(key) or "")
            if value:
                pools_by_name.setdefault(value, []).append(pool)

    pods_by_key: dict[tuple[str, str], Any] = {}
    for pod in pods:
        metadata = _metadata(pod)
        namespace = metadata.get("namespace")
        name = metadata.get("name")
        if namespace and name:
            pods_by_key[(str(namespace), str(name))] = pod

    instances: list[dict[str, Any]] = []
    for runner in runners:
        metadata = _metadata(runner)
        status = dict(_get(runner, "status", {}) or {})
        name = str(metadata.get("name") or "unknown")
        namespace = metadata.get("namespace")
        matched_pool = _match_pool(metadata, status, pools_by_name, pool_by_id)
        if matched_pool is not None:
            pool_name = str(matched_pool.get("pool_name") or matched_pool.get("scale_set_name") or "unknown")
            pool_id = str(matched_pool.get("pool_id"))
            repository = matched_pool.get("repository")
        else:
            labels = metadata.get("labels") or {}
            pool_name = str(
                labels.get("actions.github.com/scale-set-name")
                or labels.get("actions.github.com/runner-scale-set-name")
                or "未标注资源池"
            )
            pool_id = f"{cluster_name}/{namespace or '_'}/{pool_name}"
            repository = None

        pod = pods_by_key.get((str(namespace or ""), name))
        pod_info = _pod_info(pod)
        pod_phase = str(pod_info.get("pod_phase") or "")
        phase = _runner_phase(status)
        has_job = _runner_has_job(status)
        created_raw = metadata.get("creationTimestamp")
        created_at = created_raw if isinstance(created_raw, datetime) else None
        if created_at is not None and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        status_value, queue_state = _runner_status(
            phase,
            pod_phase,
            has_job,
            bool(pod_info.get("pod_found")),
            created_at,
            now,
        )

        job_repository = status.get("jobRepositoryName") or repository
        current_job = _job_from_status(
            status,
            job_repository,
            pod_info.get("pod_started_at"),
        )
        if current_job and current_job.get("repository"):
            repository = current_job["repository"]

        pending_seconds = None
        if status_value == "pending" and created_at is not None:
            pending_seconds = max(int((now - created_at).total_seconds()), 0)

        runner_labels = _labels_from_pool(matched_pool)
        if not runner_labels:
            status_labels = status.get("labels")
            if isinstance(status_labels, list):
                runner_labels = [str(label) for label in status_labels if label]

        instances.append(
            {
                "runner_id": f"{cluster_name}/{namespace or '_'}/{name}",
                "runner_name": str(status.get("runnerName") or name),
                "runner_resource_name": name,
                "pool_id": pool_id,
                "pool_name": pool_name,
                "scale_set_name": matched_pool.get("scale_set_name") if matched_pool else pool_name,
                "repository": repository,
                "runner_group": matched_pool.get("runner_group") if matched_pool else None,
                "cluster_name": cluster_name,
                "namespace": namespace,
                "status": status_value,
                "queue_state": queue_state,
                "phase": phase or None,
                "ready": bool(status.get("ready")) or bool(pod_info.get("pod_ready")),
                "reason": status.get("reason"),
                "message": status.get("message"),
                "pod_name": pod_info.get("pod_name") or name,
                "pod_phase": pod_info.get("pod_phase"),
                "pod_reason": pod_info.get("pod_reason"),
                "pod_message": pod_info.get("pod_message"),
                "pod_ip": pod_info.get("pod_ip"),
                "host_ip": pod_info.get("host_ip"),
                "node_name": pod_info.get("node_name"),
                "node_selector": pod_info.get("node_selector") or {},
                "scheduling_reason": pod_info.get("scheduling_reason"),
                "scheduling_message": pod_info.get("scheduling_message"),
                "pod_started_at": pod_info.get("pod_started_at"),
                "pod_created_at": pod_info.get("pod_created_at"),
                "scheduled_at": pod_info.get("scheduled_at"),
                "pod_ready": pod_info.get("pod_ready", False),
                "container_waiting_reasons": pod_info.get("container_waiting_reasons") or [],
                "runner_labels": runner_labels,
                "current_job": current_job,
                "pending_seconds": pending_seconds,
                "created_at": _iso(created_raw),
                "observed_at": now.isoformat(),
                "last_seen_at": _iso(pod_info.get("pod_started_at")) or now.isoformat(),
            }
        )
    instances.sort(key=lambda item: (item["cluster_name"], str(item["namespace"] or ""), item["runner_resource_name"]))
    return instances


async def _collect_cluster_live(cluster: KubernetesClusterConfig) -> dict[str, Any]:
    factory = KubernetesClientFactory()
    api_client = await factory.create_api_client(cluster)
    warnings: list[str] = []
    try:
        runners = await _list_runners(api_client, cluster)
        runner_names = {
            (str((runner.get("metadata") or {}).get("namespace") or ""), str((runner.get("metadata") or {}).get("name") or "")): str(
                (runner.get("metadata") or {}).get("name") or ""
            )
            for runner in runners
        }

        async def optional(coro):
            try:
                return await coro, None
            except Exception as exc:  # noqa: BLE001 - optional enrichment degrades independently
                return None, exc

        (sets_result, sets_error), (pods_result, pods_error) = await asyncio.gather(
            optional(_list_runner_sets(api_client, cluster)),
            optional(_list_runner_pods(api_client, cluster, runner_names)),
        )
        runner_sets = list(sets_result or []) if sets_error is None else []
        pods = list(pods_result or []) if pods_error is None else []
        if sets_error is not None:
            message, _ = describe_collection_error(sets_error)
            warnings.append(f"无法读取 AutoscalingRunnerSet，资源池与标签信息可能不完整：{message}")
        if pods_error is not None:
            message, _ = describe_collection_error(pods_error)
            warnings.append(f"无法读取 Runner Pod，节点与调度信息可能不完整：{message}")
    finally:
        await api_client.close()

    observed_at = datetime.now(UTC)
    pools = build_runner_pools(cluster.name, runner_sets)
    instances = build_runner_instances(
        cluster.name,
        runners,
        pods,
        pools,
        observed_at=observed_at,
    )
    _attach_pool_counts(pools, instances)
    return {
        "instances": instances,
        "pools": pools,
        "warnings": warnings,
        "captured_at": observed_at.isoformat(),
    }


def _attach_pool_counts(pools: list[dict[str, Any]], instances: list[dict[str, Any]]) -> None:
    counts: dict[str, dict[str, int]] = {}
    for instance in instances:
        pool_id = str(instance.get("pool_id") or "")
        state = str(instance.get("status") or "unknown")
        bucket = counts.setdefault(pool_id, {})
        bucket[state] = bucket.get(state, 0) + 1
        bucket["total"] = bucket.get("total", 0) + 1
    for pool in pools:
        pool_counts = counts.get(str(pool.get("pool_id")), {})
        for state in ("total", "idle", "busy", "pending", "offline", "completed", "unknown"):
            pool[state] = pool_counts.get(state, 0)
        pool["active"] = pool.get("idle", 0) + pool.get("busy", 0) + pool.get("pending", 0)
        pool["utilization"] = (
            round(pool["busy"] / pool["active"] * 100, 1) if pool.get("active") else 0.0
        )


async def collect_cluster(
    cluster: KubernetesClusterConfig,
    *,
    timeout_seconds: float = 45,
) -> dict[str, Any]:
    """Collect one cluster with a bounded wall-clock time."""

    try:
        return await asyncio.wait_for(_collect_cluster_live(cluster), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise RunnerCollectionError(
            f"Kubernetes API 在 {int(timeout_seconds)} 秒内未完成响应",
            code="timeout",
        ) from exc
    except RunnerCollectionError:
        raise
    except Exception as exc:
        message, code = describe_collection_error(exc)
        raise RunnerCollectionError(message, code=code) from exc
