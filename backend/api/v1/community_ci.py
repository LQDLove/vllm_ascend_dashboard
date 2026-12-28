"""Community CI projections. No sync-on-read, raw payloads, logs or operator metadata."""

import re
from datetime import UTC, date, datetime, time, timedelta, timezone

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import JSON, case, false, func, select, type_coerce

from api.deps import CurrentUser, DbSession
from api.v1.ci import _workflow_run_category
from infrastructure.persistence.models import (
    CIResult,
    DailyPipelineConfig,
    DailyPipelineTestCase,
    NightlyTestCase,
)
from infrastructure.persistence.models.ci_workflow_watch import CIWorkflowWatchConfig
from services.ci_workflow_watch import normalize_hyphen_release_branch

router = APIRouter()
_PUBLIC_REPO = "vllm-project/vllm-ascend"
_BEIJING = timezone(timedelta(hours=8))
_RESULT_LIMIT = 500
_CASE_LIMIT = 2000


class CIReportRow(BaseModel):
    date: date
    branch: str | None
    workflow_name: str
    category: str
    total: int = 0
    completed: int = 0
    success: int = 0
    failure: int = 0
    cancelled: int = 0


class CIWorkflowRow(BaseModel):
    run_id: int
    workflow_name: str
    branch: str | None
    category: str
    pr_number: int | None
    hardware: str | None
    status: str | None
    conclusion: str | None
    started_at: datetime | None
    duration_seconds: int | None


class NightlyCaseRow(BaseModel):
    name: str
    branch: str
    hardware: str
    section: str
    node_size: int


class DailyCaseRow(BaseModel):
    name: str
    branch: str
    hardware: str
    test_type: str
    enabled: bool
    success_count: int
    failure_count: int


# The collector stores a GitHub run in a TEXT column. Query only specific JSON
# scalars; invalid or missing provenance must not fall back to the current repo.
_payload = type_coerce(case((func.json_valid(CIResult.data), CIResult.data), else_="{}"), JSON)


def _public_runs(*columns):
    return select(
        CIResult.workflow_name,
        CIResult.branch,
        CIResult.event,
        CIResult.status,
        CIResult.conclusion,
        CIResult.started_at,
        _payload["dashboard_evidence", "renamed_branch"].as_string().label("alias"),
        _payload["name"].as_string().label("run_name"),
        _payload["pull_requests", 0, "number"].as_integer().label("pr"),
        *columns,
    ).where(
        CIResult.deleted_at.is_(None),
        _payload["repository", "full_name"].as_string() == _PUBLIC_REPO,
        # MySQL's SQLAlchemy as_boolean() maps a missing key to false.
        # Compare JSON directly so a missing flag cannot grant visibility.
        func.json_extract(_payload, "$.repository.private") == false(),
    )


def _category(row) -> tuple[str, int | None]:
    name = (row.run_name or row.workflow_name).lower()
    match = re.search(r"\(pr\)\s*#?(\d+)", name)
    pr = row.pr or (int(match[1]) if match else None)
    if pr or row.event in {"pull_request_target", "issue_comment"}:
        return "PR", pr
    return _workflow_run_category(row, row.run_name or row.workflow_name), None


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


@router.get("/ci-workflows", response_model=list[CIWorkflowRow])
async def community_workflows(db: DbSession, _: CurrentUser):
    """按最近一次开始时间倒序，最多 500 个 Run。"""
    query = (
        _public_runs(CIResult.run_id, CIResult.hardware, CIResult.duration_seconds)
        .order_by(CIResult.started_at.desc(), CIResult.run_id.desc())
        .limit(_RESULT_LIMIT)
    )
    rows = []
    for row in await db.execute(query):
        category, pr = _category(row)
        rows.append(CIWorkflowRow(
            run_id=row.run_id,
            workflow_name=row.workflow_name,
            branch=normalize_hyphen_release_branch(row.alias or row.branch),
            category=category,
            pr_number=pr,
            hardware=row.hardware,
            status=row.status,
            conclusion=row.conclusion,
            started_at=_utc(row.started_at) if row.started_at else None,
            duration_seconds=row.duration_seconds,
        ))
    return rows


@router.get("/ci-report", response_model=list[CIReportRow])
async def community_report(db: DbSession, _: CurrentUser):
    """近 7 天按北京时间首次触发日统计 Run（非 Job），日期倒序，汇总后最多 500 组。"""
    today = datetime.now(_BEIJING).date()
    first = today - timedelta(days=6)
    start = datetime.combine(first, time.min, _BEIJING).astimezone(UTC).replace(tzinfo=None)
    # CIResult.run_id is unique; a retry updates started_at but not GitHub's
    # created_at. Use the indexed timestamp as a prefilter, not as the group key.
    query = _public_runs(_payload["created_at"].as_string().label("triggered")).where(
        (CIResult.started_at >= start)
        | (CIResult.started_at.is_(None) & (CIResult.created_at >= start))
    )
    groups = {}
    for row in await db.execute(query):
        try:
            triggered = datetime.fromisoformat(row.triggered)
        except (TypeError, ValueError):
            triggered = row.started_at
        if triggered is None:
            continue
        day = _utc(triggered).astimezone(_BEIJING).date()
        if not first <= day <= today:
            continue
        branch = normalize_hyphen_release_branch(row.alias or row.branch)
        category = _category(row)[0]
        key = (-day.toordinal(), branch or "", row.workflow_name, category)
        if key not in groups:
            groups[key] = CIReportRow(
                date=day, branch=branch, workflow_name=row.workflow_name, category=category
            )
        group = groups[key]
        group.total += 1
        if row.status == "completed":
            group.completed += 1
            group.success += row.conclusion == "success"
            group.failure += row.conclusion in {"failure", "timed_out"}
            group.cancelled += row.conclusion == "cancelled"
    return [groups[key] for key in sorted(groups)[:_RESULT_LIMIT]]


@router.get("/ci-nightly", response_model=list[NightlyCaseRow])
async def community_nightly(db: DbSession, _: CurrentUser):
    """按分支、硬件和名称升序，最多 2000 个已采集的 Nightly 用例。"""
    source = select(CIWorkflowWatchConfig.id).where(
        CIWorkflowWatchConfig.id == 1,
        CIWorkflowWatchConfig.default_repository == _PUBLIC_REPO,
    )
    case = NightlyTestCase
    query = (
        select(
            case.job_name.label("name"),
            case.source_branch.label("branch"),
            case.hardware,
            case.section,
            case.node_size,
        )
        .where(source.exists())
        .order_by(case.source_branch, case.hardware, case.job_name)
        .limit(_CASE_LIMIT)
    )
    return (await db.execute(query)).mappings().all()


@router.get("/daily-cases", response_model=list[DailyCaseRow])
async def community_daily_cases(db: DbSession, _: CurrentUser):
    """按分支、硬件和名称升序，最多 2000 个正式入选的 Daily 用例（不含临时推荐）。"""
    source = select(DailyPipelineConfig.id).where(
        DailyPipelineConfig.config_key == "repository",
        DailyPipelineConfig.config_value == _PUBLIC_REPO,
    )
    case = DailyPipelineTestCase
    query = (
        select(
            case.name,
            case.source_branch.label("branch"),
            func.upper(case.hardware).label("hardware"),
            case.test_type,
            (case.enabled & ~case.auto_disabled).label("enabled"),
            case.success_count,
            case.failure_count,
        )
        .where(source.exists(), case.is_daily.is_(True))
        .order_by(case.source_branch, case.hardware, case.name)
        .limit(_CASE_LIMIT)
    )
    return (await db.execute(query)).mappings().all()
