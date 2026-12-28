"""Read-only projections for the homepage, independent of full module access."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, NonNegativeInt

from api.deps import CurrentUser, DbSession
from api.v1.ci import _latest_workflow_results
from api.v1.community_ci import _PUBLIC_REPO, _public_runs
from api.v1.models import _latest_model_results
from api.v1.system_config import heartbeat_is_live
from contracts.schemas import ModelLatestResult, WorkflowLatestResult
from infrastructure.persistence.models import CIResult, ModelReport, SchedulerHeartbeat
from infrastructure.storage.daily_data_file_store import DailyDataFileStore
from pr_pipeline.overview_service import recent_pr_counts
from reporting.daily_report import _today_shanghai

router = APIRouter(prefix="/overview")


class OverviewPullRequests(BaseModel):
    open_count: NonNegativeInt
    total: NonNegativeInt


@router.get("/pull-requests", response_model=OverviewPullRequests)
async def overview_pull_requests(db: DbSession, _: CurrentUser):
    return await recent_pr_counts(db, _PUBLIC_REPO)


@router.get("/workflows", response_model=list[WorkflowLatestResult])
async def overview_workflows(db: DbSession, _: CurrentUser):
    # Scope the subquery before selecting the latest run, without a global row limit.
    return await _latest_workflow_results(
        db,
        run_ids=_public_runs().with_only_columns(CIResult.id),
        run_url=lambda run_id: f"https://github.com/{_PUBLIC_REPO}/actions/runs/{run_id}",
    )


@router.get("/models", response_model=list[ModelLatestResult])
async def overview_models(db: DbSession, _: CurrentUser):
    # Missing provenance hides only the GitHub link, not the model's public metrics.
    public_run_id = (
        _public_runs().with_only_columns(CIResult.run_id)
        .where(CIResult.run_id == ModelReport.workflow_run_id)
        .correlate(ModelReport)
        .scalar_subquery()
    )
    return await _latest_model_results(
        db, repository=_PUBLIC_REPO, linked_run_id=public_run_id, active_only=True,
    )


class DatabaseHealth(BaseModel):
    connected: bool


class SyncSchedule(BaseModel):
    next_sync: datetime | None


class OverviewTasks(BaseModel):
    ci_sync: SyncSchedule


class SchedulerHealth(BaseModel):
    running: bool
    tasks: OverviewTasks


class OverviewStatus(BaseModel):
    database: DatabaseHealth
    scheduler: SchedulerHealth
    timestamp: datetime


@router.get("/status", response_model=OverviewStatus)
async def overview_status(db: DbSession, _: CurrentUser):
    # Reuse the request's connection. No collector nodes, credentials or other jobs are needed.
    heartbeat = await db.get(SchedulerHeartbeat, 1)
    now = datetime.now(UTC)
    running = heartbeat is not None and heartbeat_is_live(heartbeat.running, heartbeat.updated_at, now)
    jobs = (heartbeat.jobs or {}) if running else {}
    return {
        "database": {"connected": True},
        "scheduler": {
            "running": running,
            "tasks": {"ci_sync": {"next_sync": jobs.get("ci_data_sync", {}).get("next_run")}},
        },
        "timestamp": now,
    }


class ActivityCounts(BaseModel):
    prs: NonNegativeInt
    issues: NonNegativeInt
    commits: NonNegativeInt


class OverviewActivity(BaseModel):
    date: date
    has_data: bool
    counts: ActivityCounts


@router.get("/activity/{project}", response_model=OverviewActivity)
async def overview_activity(project: Literal["ascend", "vllm"], _: CurrentUser):
    yesterday = _today_shanghai() - timedelta(days=1)
    data = await DailyDataFileStore().load_daily_data(project, yesterday) or {}
    stored = data.get("counts") or {}
    counts = ActivityCounts(
        prs=stored.get("prs", len(data.get("pull_requests", []))),
        issues=stored.get("issues", len(data.get("issues", []))),
        commits=stored.get("commits", len(data.get("commits", []))),
    )
    return OverviewActivity(
        date=yesterday, has_data=bool(counts.prs or counts.issues or counts.commits), counts=counts,
    )
