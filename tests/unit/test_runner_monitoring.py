"""Runner monitoring normalization, stale fallback and alert tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from kubernetes_asyncio.client.exceptions import ApiException

import runner_monitoring.collector as collector
import runner_monitoring.service as runner_service
from runner_monitoring.alerts import evaluate_alerts
from runner_monitoring.collector import (
    RunnerCollectionError,
    build_runner_instances,
    build_runner_pools,
)


def _pod(name: str, phase: str, node: str | None = None, *, scheduled: bool = True, reason: str | None = None):
    conditions = [
        SimpleNamespace(
            type="PodScheduled",
            status="True" if scheduled else "False",
            reason=reason,
            message="0/12 nodes are available: insufficient npu" if not scheduled else None,
            last_transition_time=datetime(2026, 12, 28, 1, 0, tzinfo=UTC),
        )
    ]
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            namespace="arc-runners",
            labels={"actions-ephemeral-runner": "true"},
            annotations={},
            creation_timestamp=datetime(2026, 12, 28, 0, 50, tzinfo=UTC),
        ),
        status=SimpleNamespace(
            phase=phase,
            reason=None,
            message=None,
            pod_ip="10.0.0.8" if node else None,
            host_ip="10.0.1.8" if node else None,
            start_time=datetime(2026, 12, 28, 0, 55, tzinfo=UTC) if phase == "Running" else None,
            conditions=conditions,
            container_statuses=[],
        ),
        spec=SimpleNamespace(node_name=node, node_selector={"kubernetes.io/arch": "arm64"}),
    )


def _runner(name: str, phase: str, *, job: bool = False, labels: dict[str, str] | None = None):
    return {
        "metadata": {
            "name": name,
            "namespace": "arc-runners",
            "creationTimestamp": datetime(2026, 12, 28, 0, 50, tzinfo=UTC),
            "labels": {
                "actions.github.com/scale-set-name": "vllm-ascend-a3",
                "actions.github.com/scale-set-namespace": "arc-runners",
                **(labels or {}),
            },
        },
        "status": {
            "phase": phase,
            "runnerName": f"github-{name}",
            "runnerId": "123",
            "ready": phase == "Running",
            "jobId": 456 if job else None,
            "workflowRunId": 789 if job else None,
            "jobRepositoryName": "vllm-project/vllm-ascend" if job else None,
            "jobWorkflowRef": "vllm-project/vllm-ascend/.github/workflows/nightly-a3.yml@refs/heads/main" if job else None,
            "jobDisplayName": "test-a3" if job else None,
        },
    }


def _scale_set():
    return {
        "metadata": {
            "name": "vllm-ascend-a3",
            "namespace": "arc-runners",
            "labels": {
                "actions.github.com/organization": "vllm-project",
                "actions.github.com/repository": "vllm-ascend",
            },
        },
        "spec": {
            "runnerScaleSetName": "vllm-ascend-a3",
            "runnerScaleSetLabels": ["linux-aarch64-a3-800i-8", "self-hosted"],
            "minRunners": 1,
            "maxRunners": 8,
            "runnerGroup": "Default",
            "githubConfigUrl": "https://github.com/vllm-project/vllm-ascend",
        },
        "status": {"phase": "Running"},
    }


def _instances(runner, pod, *, now: datetime) -> list[dict]:
    pools = build_runner_pools("A3", [_scale_set()])
    return build_runner_instances("A3", [runner], [pod], pools, observed_at=now)


def test_running_runner_joins_node_pool_repository_and_job() -> None:
    now = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    instance = _instances(
        _runner("runner-abc", "Running", job=True),
        _pod("runner-abc", "Running", "node-17"),
        now=now,
    )[0]

    assert instance["status"] == "busy"
    assert instance["node_name"] == "node-17"
    assert instance["pod_phase"] == "Running"
    assert instance["repository"] == "vllm-project/vllm-ascend"
    assert instance["pool_name"] == "vllm-ascend-a3"
    assert instance["runner_labels"] == ["linux-aarch64-a3-800i-8", "self-hosted"]
    assert instance["current_job"]["job_name"] == "test-a3"
    assert instance["current_job"]["job_url"] == (
        "https://github.com/vllm-project/vllm-ascend/actions/runs/789/job/456"
    )


def test_pending_runner_exposes_scheduling_reason_and_wait() -> None:
    now = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    instance = _instances(
        _runner("runner-pending", "Pending"),
        _pod("runner-pending", "Pending", None, scheduled=False, reason="Unschedulable"),
        now=now,
    )[0]

    assert instance["status"] == "pending"
    assert instance["queue_state"] == "waiting_pod"
    assert instance["node_name"] is None
    assert instance["scheduling_reason"] == "Unschedulable"
    assert "insufficient npu" in instance["scheduling_message"]
    assert instance["pending_seconds"] == 600


def test_arc_pending_phase_with_running_pod_is_idle() -> None:
    now = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    instance = _instances(
        _runner("runner-idle", "Pending"),
        _pod("runner-idle", "Running", "node-3"),
        now=now,
    )[0]

    assert instance["status"] == "idle"
    assert instance["queue_state"] == "idle"


def test_succeeded_runner_is_completed_not_offline() -> None:
    now = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    instance = _instances(
        _runner("runner-done", "Succeeded"),
        _pod("runner-done", "Succeeded", "node-3"),
        now=now,
    )[0]

    assert instance["status"] == "completed"
    assert instance["queue_state"] == "completed"


class _FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _FakeScalars(self._rows)


class _FakeDb:
    def __init__(self, rows):
        self.rows = rows
        self.added = []
        self.committed = False

    async def execute(self, _stmt):
        return _FakeResult(self.rows)

    def add(self, row):
        self.added.append(row)
        self.rows.append(row)

    async def commit(self):
        self.committed = True

    async def rollback(self):
        pass


def _cluster(cluster_id: int, name: str = "A2"):
    return SimpleNamespace(
        id=cluster_id,
        name=name,
        updated_at=datetime(2026, 12, 28, tzinfo=UTC),
        namespaces="arc-runners",
    )


def _snapshot_row(cluster_id: int, *, failures: int = 0, last_attempt: datetime | None = None):
    return SimpleNamespace(
        cluster_id=cluster_id,
        cluster_name="A2",
        last_attempt_at=last_attempt,
        last_success_at=datetime(2026, 12, 28, 0, 30, tzinfo=UTC),
        duration_ms=1200,
        consecutive_failures=failures,
        last_error="Kubernetes API 响应超时" if failures else None,
        payload={
            "instances": [{"runner_id": "A2/ns/r1", "status": "busy", "runner_name": "r1"}],
            "pools": [],
        },
    )


@pytest.mark.asyncio
async def test_collection_failure_falls_back_to_last_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    runner_service._CACHE.clear()
    row = _snapshot_row(91001)
    db = _FakeDb([row])

    async def fail(*_args, **_kwargs):
        raise RunnerCollectionError("Kubernetes API 响应超时", code="timeout")

    monkeypatch.setattr(runner_service, "collect_cluster", fail)
    result = await runner_service.RunnerMonitoringService().collect(
        db,
        [_cluster(91001)],
        force=True,
    )

    assert [item["runner_id"] for item in result["instances"]] == ["A2/ns/r1"]
    assert result["clusters"][0]["status"] == "stale"
    assert result["clusters"][0]["stale"] is True
    assert result["clusters"][0]["last_success_at"].startswith("2026-12-28T00:30")
    assert result["errors"][0]["code"] == "timeout"
    assert result["errors"][0]["stale"] is True
    assert row.consecutive_failures == 1
    assert db.committed is True


@pytest.mark.asyncio
async def test_failed_cluster_enters_cooldown_instead_of_retrying_every_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner_service._CACHE.clear()
    now = datetime.now(UTC)
    row = _snapshot_row(91002, failures=1, last_attempt=now - timedelta(seconds=5))
    db = _FakeDb([row])

    async def should_not_run(*_args, **_kwargs):
        raise AssertionError("cooldown cluster must not be collected again immediately")

    monkeypatch.setattr(runner_service, "collect_cluster", should_not_run)
    result = await runner_service.RunnerMonitoringService().collect(
        db,
        [_cluster(91002)],
        force=False,
    )

    assert result["clusters"][0]["status"] == "stale"
    assert result["errors"][0]["code"] == "cooldown"
    assert result["instances"][0]["runner_id"] == "A2/ns/r1"


def test_alerts_use_repository_attribution_and_report_pending_and_stale() -> None:
    now = datetime.now(UTC)
    instances = [
        {
            "runner_id": "A2/ns/r1",
            "runner_name": "r1",
            "cluster_name": "A2",
            "repository": "vllm-project/vllm-ascend",
            "status": "pending",
            "pending_seconds": 900,
        },
        {
            "runner_id": "A2/ns/r2",
            "runner_name": "r2",
            "cluster_name": "A2",
            "repository": "vllm-project/vllm-ascend",
            "status": "busy",
        },
    ]
    queued = [
        {
            "repository": "vllm-project/vllm-ascend",
            "pool": "vllm-ascend-a3",
            "queued_at": (now - timedelta(minutes=12)).isoformat(),
        }
    ]
    health = [
        {
            "cluster_name": "A2",
            "status": "stale",
            "error": "Kubernetes API 响应超时",
            "instance_count": 2,
            "last_success_at": "2026-12-28T00:30:00+00:00",
        }
    ]

    result = evaluate_alerts(instances, [], queued, health)
    rules = {alert["rule"] for alert in result["alerts"]}

    assert "collect_stale" in rules
    assert "runner_pending" in rules
    assert "no_idle_runner" in rules
    assert "queue_backlog" not in rules


class _Resolver:
    def __init__(self, namespaces: list[str]) -> None:
        self.namespaces = namespaces

    async def get(self) -> list[str]:
        return list(self.namespaces)


@pytest.mark.asyncio
async def test_runner_list_timeout_falls_back_to_namespaces(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = {"metadata": {"name": "runner-1", "namespace": "arc-runners"}, "status": {"phase": "Running"}}

    async def cluster_wide(*_args, **_kwargs):
        raise TimeoutError

    async def namespaced(_api_client, namespace):
        return [runner] if namespace == "arc-runners" else []

    monkeypatch.setattr(collector, "list_all_ephemeral_runners", cluster_wide)
    monkeypatch.setattr(collector, "list_ephemeral_runners", namespaced)

    items, warnings = await collector._list_runners(
        object(),
        SimpleNamespace(name="A2", namespaces="vllm-project"),
        _Resolver(["vllm-project", "arc-runners"]),
    )

    assert items == [runner]
    assert any("已按命名空间读取" in warning for warning in warnings)


@pytest.mark.asyncio
async def test_runner_list_403_reports_attempted_namespaces(monkeypatch: pytest.MonkeyPatch) -> None:
    async def forbidden(*_args, **_kwargs):
        raise ApiException(status=403, reason="Forbidden")

    monkeypatch.setattr(collector, "list_all_ephemeral_runners", forbidden)
    monkeypatch.setattr(collector, "list_ephemeral_runners", forbidden)

    with pytest.raises(collector.RunnerCollectionError) as exc_info:
        await collector._list_runners(
            object(),
            SimpleNamespace(name="A5", namespaces="vllm-project"),
            _Resolver(["vllm-project", "arc-runners"]),
        )

    assert exc_info.value.code == "http_403"
    assert "已尝试命名空间：vllm-project, arc-runners" in exc_info.value.message
    assert "EphemeralRunner/AutoscalingRunnerSet" in exc_info.value.message


@pytest.mark.asyncio
async def test_namespace_resolver_discovers_runner_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    namespaces = [
        SimpleNamespace(metadata=SimpleNamespace(name="vllm-project")),
        SimpleNamespace(metadata=SimpleNamespace(name="arc-runners")),
        SimpleNamespace(metadata=SimpleNamespace(name="kube-system")),
    ]

    async def list_namespace(_api_client):
        return namespaces

    monkeypatch.setattr(collector, "list_namespaces", list_namespace)
    resolver = collector._NamespaceResolver(
        object(),
        SimpleNamespace(name="A5", namespaces="vllm-project"),
    )

    discovered = await resolver.get()

    assert "vllm-project" in discovered
    assert "arc-runners" in discovered


@pytest.mark.asyncio
async def test_401_retries_with_kubeconfig_current_context(monkeypatch: pytest.MonkeyPatch) -> None:
    async def collect_live(cluster):
        if cluster.context:
            raise ApiException(status=401, reason="Unauthorized")
        return {"instances": [], "pools": [], "warnings": []}

    monkeypatch.setattr(collector, "_collect_cluster_live", collect_live)
    result = await collector.collect_cluster(
        SimpleNamespace(name="310P", context="expired-context"),
        timeout_seconds=5,
    )

    assert result == {"instances": [], "pools": [], "warnings": []}
