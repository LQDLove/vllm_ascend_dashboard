"""Exercise homepage projections through HTTP, using only local fixtures."""

import json
import os
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ.setdefault("JWT_SECRET", "testing-only-iam-policy-contract-0123456789")

from api.deps import get_current_user
from api.v1 import community_overview as overview
from infrastructure.db.base import get_db
from infrastructure.persistence.models import (
    CIResult,
    ModelConfig,
    ModelReport,
    SchedulerHeartbeat,
    WorkflowConfig,
)

REPO = "vllm-project/vllm-ascend"


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    try:
        for model in (CIResult, WorkflowConfig, ModelConfig, ModelReport, SchedulerHeartbeat):
            model.__table__.create(engine)
        with Session(engine) as session:
            class ReadOnly:
                async def get(self, model, pk):
                    return session.get(model, pk)

                async def execute(self, statement):
                    assert statement.is_select
                    return session.execute(statement)

            app = FastAPI()
            app.include_router(overview.router)
            app.dependency_overrides[get_db] = ReadOnly
            app.dependency_overrides[get_current_user] = lambda: object()
            with TestClient(app) as http:
                yield http, session
    finally:
        engine.dispose()


def _run(number, repo=REPO, private=False):
    return CIResult(
        workflow_name="A", run_id=number, started_at=datetime(2026, 12, 1, 12),
        status="in_progress", duration_seconds=0,
        data=json.dumps({"repository": {"full_name": repo, "private": private}, "log": "internal"}),
    )


def test_workflows_scope_before_latest_and_keep_empty_cards(client):
    http, session = client
    deleted = _run(7)
    deleted.deleted_at = datetime(2026, 12, 2)
    session.add_all([
        WorkflowConfig(workflow_name="A", workflow_file="a.yml", hardware="A3", display_order=2),
        WorkflowConfig(workflow_name="B", workflow_file="b.yml", hardware="A5", display_order=1),
        WorkflowConfig(workflow_name="C", workflow_file="c.yml", hardware="A2", enabled=False),
        _run(1), _run(2), _run(3, private=True), _run(4, repo="other/repo"), deleted,
        CIResult(workflow_name="A", run_id=5, data="{"),
        CIResult(workflow_name="B", run_id=6, data="{}"),
    ])
    session.commit()
    assert http.get("/overview/workflows").json() == [
        {"workflow_name": "B", "hardware": "A5", "latest_run": None},
        {"workflow_name": "A", "hardware": "A3", "latest_run": {
            "run_id": 2, "started_at": "2026-12-01T12:00:00", "status": "in_progress",
            "conclusion": None, "duration_seconds": 0,
            "github_html_url": f"https://github.com/{REPO}/actions/runs/2",
        }},
    ]


def test_active_models_preserve_metrics_without_internal_details_or_unverified_links(client):
    http, session = client
    now = datetime(2026, 12, 1)
    session.add_all([
        ModelConfig(id=1, model_name="A", config_yaml="internal"),
        ModelConfig(id=2, model_name="B"),
        ModelConfig(id=3, model_name="C"),
        ModelConfig(id=4, model_name="D", status="inactive"),
        _run(1), _run(2, private=True),
        ModelReport(id=1, model_config_id=1, created_at=now, pass_fail="fail", report_json={}),
        ModelReport(
            id=2, model_config_id=1, created_at=now, pass_fail="pass", workflow_run_id=1,
            report_json={"metrics": {"accuracy": 0, "avg_throughput": 12}, "raw": "internal"},
        ),
        ModelReport(id=3, model_config_id=2, workflow_run_id=2, pass_fail="fail", report_json={}),
    ])
    session.commit()
    first, second, empty = http.get("/overview/models").json()
    assert first == {
        "model_id": 1, "model_name": "A", "series": None, "report_id": 2, "status": "success",
        "accuracy": 0, "throughput": 12, "first_token_latency": None,
        "created_at": "2026-12-01T00:00:00",
        "github_html_url": f"https://github.com/{REPO}/actions/runs/1",
    }
    assert second["status"] == "failure" and second["github_html_url"] is None
    assert empty["model_name"] == "C" and empty["report_id"] is None and empty["status"] is None
    session.query(CIResult).filter_by(run_id=1).one().deleted_at = now
    session.commit()
    assert http.get("/overview/models").json()[0]["github_html_url"] is None


@pytest.mark.parametrize("age, running", [(None, False), (15, True), (120, False)])
def test_status_returns_only_dashboard_health_fields(client, age, running):
    http, session = client
    timestamp = "2026-12-01T16:00:00Z"
    if age is not None:
        session.add(SchedulerHeartbeat(id=1, running=True, updated_at=datetime.now(UTC) - timedelta(seconds=age), jobs={
            "ci_data_sync": {"next_run": timestamp, "name": "internal"},
            "daily_summary_task": {"next_run": timestamp},
        }))
        session.commit()
    result = http.get("/overview/status").json()
    assert datetime.fromisoformat(result.pop("timestamp")).tzinfo is not None
    assert result == {
        "database": {"connected": True},
        "scheduler": {"running": running, "tasks": {
            "ci_sync": {"next_sync": timestamp if running else None},
        }},
    }


def test_activity_is_yesterday_only_for_both_public_projects(client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(overview, "_today_shanghai", lambda: date(2027, 1, 1))
    load = AsyncMock(side_effect=[
        {"counts": {"prs": 1, "commits": 2, "issues": 0, "internal": 3}, "pull_requests": ["private"]},
        None,
        {"pull_requests": [], "commits": ["private"], "issues": []},
    ])
    monkeypatch.setattr(overview, "DailyDataFileStore", lambda: SimpleNamespace(load_daily_data=load))
    assert http.get("/overview/activity/other").status_code == 422
    load.assert_not_awaited()
    assert http.get("/overview/activity/ascend?date=2026-01-01").json() == {
        "date": "2026-12-31", "has_data": True, "counts": {"prs": 1, "issues": 0, "commits": 2},
    }
    load.assert_awaited_once_with("ascend", date(2026, 12, 31))
    assert http.get("/overview/activity/vllm").json() == {
        "date": "2026-12-31", "has_data": False, "counts": {"prs": 0, "issues": 0, "commits": 0},
    }
    load.assert_awaited_with("vllm", date(2026, 12, 31))
    assert http.get("/overview/activity/vllm").json() == {
        "date": "2026-12-31", "has_data": True, "counts": {"prs": 0, "issues": 0, "commits": 1},
    }
