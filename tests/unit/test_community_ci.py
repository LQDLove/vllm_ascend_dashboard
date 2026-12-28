"""Exercise the community projections with real SQL and HTTP response serialization."""

import json
import os
from datetime import UTC, datetime, time, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ.setdefault("JWT_SECRET", "testing-only-iam-policy-contract-0123456789")

from api.deps import get_current_user
from api.v1.community_ci import router
from infrastructure.db.base import get_db
from infrastructure.persistence.models import (
    CIResult,
    DailyPipelineConfig,
    DailyPipelineTestCase,
    NightlyTestCase,
)
from infrastructure.persistence.models.ci_workflow_watch import CIWorkflowWatchConfig

REPO = "vllm-project/vllm-ascend"
BEIJING = timezone(timedelta(hours=8))


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def collation(connection, _):
        connection.create_collation("utf8mb4_bin", lambda a, b: (a > b) - (a < b))

    for model in (CIResult, DailyPipelineConfig, DailyPipelineTestCase, NightlyTestCase, CIWorkflowWatchConfig):
        model.__table__.create(engine)
    with Session(engine) as session:
        class ReadOnly:
            async def execute(self, statement):
                assert statement.is_select
                return session.execute(statement)

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = ReadOnly
        app.dependency_overrides[get_current_user] = lambda: object()
        with TestClient(app) as http:
            yield http, session
    engine.dispose()


def test_public_workflows_and_report_share_classification_and_exclude_unsafe_sources(client):
    http, session = client
    today = datetime.now(BEIJING).date()
    today_utc = datetime.combine(today, time.min, BEIJING).astimezone(UTC)
    yesterday = today_utc - timedelta(hours=1)

    def run(run_id, conclusion="success", event="schedule", **payload):
        data = {
            "repository": {"full_name": REPO, "private": False},
            "created_at": yesterday.isoformat(),
            "name": "Nightly-A3 (scheduled)",
            "dashboard_evidence": {"renamed_branch": "releases-v0.3", "log": "private"},
            **payload,
        }
        return CIResult(
            run_id=run_id, workflow_name="Nightly-A3", event=event, branch="main",
            started_at=today_utc, hardware="A3", duration_seconds=40,
            status="completed" if conclusion else "queued", conclusion=conclusion,
            data=json.dumps(data),
        )

    deleted = run(16)
    deleted.deleted_at = today_utc
    session.add_all([
        deleted, run(1), run(2, "failure"), run(3, "cancelled"), run(4, None),
        run(5, event="pull_request", pull_requests=[{"number": 9}]),
        run(6, event="workflow_dispatch", name="Nightly-A3 (PR) #12"),
        run(7, event="issue_comment", name="Nightly-A3"),
        run(8, repository={"full_name": "other/repo", "private": False}),
        run(9, repository={"full_name": REPO, "private": True}),
        run(10, repository={}),
        CIResult(run_id=11, workflow_name="bad", data="{", started_at=today_utc),
        run(12, created_at=(today_utc - timedelta(days=8)).isoformat()),
        run(13, created_at=today_utc.isoformat(), dashboard_evidence={}),
        run(14, repository={"full_name": REPO}),
        run(15, repository={"full_name": REPO, "private": "false"}),
    ])
    session.commit()
    workflows = http.get("/ci-workflows").json()
    assert [row["run_id"] for row in workflows] == [13, 12, 7, 6, 5, 4, 3, 2, 1]
    assert workflows[3] == {
        "run_id": 6, "workflow_name": "Nightly-A3", "branch": "releases/v0.3",
        "category": "PR", "pr_number": 12, "hardware": "A3", "status": "completed",
        "conclusion": "success", "started_at": today_utc.isoformat().replace("+00:00", "Z"),
        "duration_seconds": 40,
    }
    assert workflows[4]["pr_number"] == 9
    assert workflows[5]["conclusion"] is None
    report = http.get("/ci-report").json()
    assert len(report) == 3
    assert report[0]["date"] == today.isoformat() and report[0]["branch"] == "main"
    assert report[1]["category"] == "PR" and report[1]["total"] == 3
    assert report[2] == {
        "date": yesterday.astimezone(BEIJING).date().isoformat(), "branch": "releases/v0.3",
        "workflow_name": "Nightly-A3", "category": "scheduled", "total": 4,
        "completed": 3, "success": 1, "failure": 1, "cancelled": 1,
    }


def test_case_catalogs_require_explicit_public_source_and_project_only_safe_fields(client):
    http, session = client
    session.add_all([
        NightlyTestCase(
            job_name="test", source_branch="main", hardware="A3", section="double_node",
            node_size=2, runner_os="private", pl="private", model_fo="private", test_model="private",
        ),
        DailyPipelineTestCase(
            name="test", source_branch="main", hardware="a3", test_type="double_node",
            enabled=True, auto_disabled=True, is_daily=True, tags=["private"], failure_count=3,
        ),
        DailyPipelineTestCase(
            name="other", source_branch="main", hardware="a2", test_type="single_node",
            is_daily=False, is_agent_recommended=True,
        ),
    ])
    session.commit()
    assert http.get("/ci-nightly").json() == http.get("/daily-cases").json() == []
    watch = CIWorkflowWatchConfig(default_repository="other/repo")
    daily = DailyPipelineConfig(config_key="repository", config_value="other/repo")
    session.add_all([watch, daily])
    session.commit()
    assert http.get("/ci-nightly").json() == http.get("/daily-cases").json() == []
    watch.default_repository = daily.config_value = REPO
    session.commit()
    assert http.get("/ci-nightly").json() == [
        {"name": "test", "branch": "main", "hardware": "A3", "section": "double_node", "node_size": 2}
    ]
    assert http.get("/daily-cases").json() == [{
        "name": "test", "branch": "main", "hardware": "A3", "test_type": "double_node",
        "enabled": False, "success_count": 0, "failure_count": 3,
    }]
