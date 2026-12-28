"""Community quality views: stored summaries only, without raw reports or syncs."""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from api.deps import CurrentUser, DbSession
from api.v1.models import _metric_number, _metrics_object
from infrastructure.persistence.models import (
    CodeMetricsSnapshot,
    ModelConfig,
    ModelReport,
    TestSuiteSnapshot,
    UpstreamTestSnapshot,
)

router = APIRouter()


class SuiteRow(BaseModel):
    snapshot_date: str
    suite_name: str
    test_type: str
    hardware: str | None
    card_count: int | None
    total_cases: int | None
    passed_cases: int | None
    failed_cases: int | None
    skipped_cases: int | None
    flaky_cases: int | None
    pass_rate: float | None
    health_score: float | None


class ModelRow(BaseModel):
    model_name: str
    series: str | None
    status: Literal["success", "failure", "running"] | None
    accuracy: float | None
    throughput: float | None
    first_token_latency: float | None
    created_at: datetime | None


class UpstreamRow(BaseModel):
    fetched_at: datetime
    scope: Literal["weekly", "version"]
    version_name: str | None
    total: int | None
    passed: int | None
    failed: int | None
    skipped: int | None
    unknown: int | None


class CodeHealthRow(BaseModel):
    snapshot_date: date
    branch: str
    total_loc: int | None
    total_files: int | None
    total_functions: int | None
    cc_per_method: float | None
    dup_ratio: float | None
    health_score: float | None


@router.get("/tests", response_model=list[SuiteRow])
async def list_suite_snapshots(db: DbSession, _: CurrentUser):
    suite = TestSuiteSnapshot
    stmt = (
        select(
            suite.snapshot_date, suite.suite_name, suite.test_type, suite.hardware,
            suite.card_count, suite.total_cases, suite.passed_cases, suite.failed_cases,
            suite.skipped_cases, suite.flaky_cases, suite.pass_rate, suite.health_score,
        )
        .order_by(suite.snapshot_date.desc(), suite.id.desc())
        .limit(200)
    )
    return [SuiteRow.model_validate(row) for row in (await db.execute(stmt)).mappings()]


@router.get("/models", response_model=list[ModelRow])
async def list_model_results(db: DbSession, _: CurrentUser):
    latest_id = (
        select(ModelReport.id)
        .where(ModelReport.model_config_id == ModelConfig.id)
        .order_by(ModelReport.created_at.desc(), ModelReport.id.desc())
        .limit(1)
        .correlate(ModelConfig)
        .scalar_subquery()
    )
    stmt = (
        select(
            ModelConfig.model_name, ModelConfig.series, ModelReport.created_at,
            ModelReport.pass_fail, ModelReport.metrics_json,
            ModelReport.report_json["metrics"].label("fallback_metrics"),
        )
        .select_from(ModelConfig)
        .outerjoin(ModelReport, ModelReport.id == latest_id)
        .where(ModelConfig.status == "active")
        .order_by(ModelReport.created_at.desc(), ModelConfig.id)
        .limit(200)
    )
    results = []
    for row in await db.execute(stmt):
        metrics = _metrics_object(row.metrics_json) or _metrics_object(row.fallback_metrics)
        results.append(ModelRow(
            model_name=row.model_name,
            series=row.series,
            status={"pass": "success", "fail": "failure", "running": "running"}.get(row.pass_fail),
            accuracy=_metric_number(metrics, "accuracy", "avg_accuracy", "overall_accuracy"),
            throughput=_metric_number(metrics, "throughput", "avg_throughput", "overall_throughput"),
            first_token_latency=_metric_number(metrics, "first_token_latency", "avg_first_token_latency", "ttft"),
            created_at=row.created_at,
        ))
    return results


@router.get("/upstream-tests", response_model=list[UpstreamRow])
async def list_upstream_summaries(db: DbSession, _: CurrentUser):
    snapshot = UpstreamTestSnapshot
    stmt = (
        select(snapshot.fetched_at, snapshot.version_name, snapshot.weekly_summary, snapshot.version_summary)
        .where(snapshot.source_repo == "vllm-ascend/upstream-test", snapshot.status == "success")
        .order_by(snapshot.fetched_at.desc(), snapshot.id.desc())
        .limit(30)
    )
    results = []
    for row in await db.execute(stmt):
        for scope, summary in (("weekly", row.weekly_summary), ("version", row.version_summary)):
            if not isinstance(summary, dict) or not summary:
                continue
            counts = {}
            for key in ("total", "passed", "failed", "skipped", "unknown"):
                value = summary.get(key)
                counts[key] = value if type(value) is int and value >= 0 else None
            results.append(UpstreamRow(
                fetched_at=row.fetched_at,
                scope=scope,
                version_name=row.version_name if scope == "version" else None,
                **counts,
            ))
    return results


@router.get("/code-health", response_model=list[CodeHealthRow])
async def list_code_health(db: DbSession, _: CurrentUser):
    snapshot = CodeMetricsSnapshot
    stmt = (
        select(
            snapshot.snapshot_date, snapshot.branch, snapshot.total_loc, snapshot.total_files,
            snapshot.total_functions, snapshot.cc_per_method, snapshot.dup_ratio, snapshot.health_score,
        )
        .where(
            snapshot.repo.in_(("vllm-ascend", "vllm-project/vllm-ascend")),
            snapshot.collection_status == "complete",
        )
        .order_by(snapshot.snapshot_date.desc(), snapshot.id.desc())
        .limit(90)
    )
    return [CodeHealthRow.model_validate(row) for row in (await db.execute(stmt)).mappings()]
