"""Use the real Daily SQL and a local run tree; no GitHub or live database."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from daily_pipeline.failure_analysis import worker
from daily_pipeline.failure_analysis.baseline_repository import previous_daily_success
from infrastructure.persistence.models import DailyPipelineCollectionNode as Node
from infrastructure.persistence.models import DailyPipelineCollectionRun as Run
from infrastructure.persistence.models import DailyPipelineFailure as Failure


@pytest.fixture
def store():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.connection.driver_connection.create_collation(
            "utf8mb4_bin", lambda a, b: (a > b) - (a < b)
        )
        for model in (Run, Node, Failure):
            model.__table__.create(connection)
    with Session(engine) as session:
        yield session, SimpleNamespace(
            execute=AsyncMock(side_effect=session.execute), scalar=AsyncMock(side_effect=session.scalar)
        )
    engine.dispose()


def _case(session, key, *, result="success", child=True):
    start = datetime(2026, 1, 1) + timedelta(hours=key)
    run = Run(
        run_id=key, repository="team/project", source_branch="main", workflow="daily.yml",
        # The target job may have passed even if a sibling failed.
        result="failure", started_at=start, finished_at=start + timedelta(minutes=30),
    )
    job = Node(
        id=key, run_id=key, source_id=1000 + key, source_run_id=100 + key if child else key,
        node_type="test_job", result=result, hardware="A3-560T", name="case-A",
        case_type="Daily" if child else "E2E",
        execution_started_at=start + timedelta(minutes=5), failed_at=start + timedelta(minutes=15),
    )
    if child:
        job.parent_id = 100 + key
        session.add(Node(
            id=job.parent_id, run_id=key, source_id=job.source_run_id, node_type="workflow_run",
            name="nightly-560t.yml", result="failure",
        ))
    session.add_all([job, run])
    return job, run


@pytest.mark.asyncio
async def test_inputs_use_exact_child_jobs_even_on_partial_rerun(store, monkeypatch):
    session, db = store
    _case(session, 1)
    good, _ = _case(session, 2)
    stale, _ = _case(session, 3)
    stale.is_current = False
    bad, run = _case(session, 4, result="failure")
    run.source_branch = "refs/heads/main"
    run.started_at += timedelta(hours=3)  # Later rerun of a different job.
    _case(session, 5)
    session.add(Failure(id=1, node_id=bad.id, discovered_at=bad.failed_at))
    monkeypatch.setattr(worker, "model_config", AsyncMock(return_value={"key": "fixture"}))
    turn = SimpleNamespace(kind="analysis", failure_id=1)
    _, request, _ = await worker.inputs(db, turn)
    assert request.branch == "main"
    assert request.failure_url == "https://github.com/team/project/actions/runs/104/job/1004"
    assert request.success_url == "https://github.com/team/project/actions/runs/102/job/1002"
    assert request.failure_attempt is None and request.success_attempt is None
    assert request.case_name == good.name


@pytest.mark.asyncio
async def test_previous_success_excludes_mismatched_or_incomplete_jobs(store):
    session, db = store
    bad, run = _case(session, 20, result="failure")
    _case(session, 1)[1].source_branch = "Main"
    _case(session, 2)[1].repository = "another/project"
    _case(session, 3)[1].workflow = "Daily.yml"
    _case(session, 4)[0].hardware = "A3"
    _case(session, 5)[0].name = "case-a"
    _case(session, 6)[0].case_type = "E2E"
    _case(session, 7)[1].deleted_at = run.started_at
    _case(session, 8, result="skipped")
    _case(session, 9)[0].failed_at = run.started_at + timedelta(minutes=1)
    _case(session, 10)[0].source_id = None
    _case(session, 11)[0].vllm_version = "main"
    _case(session, 12)[0].source_run_id = 12
    other, _ = _case(session, 13)
    session.flush()
    session.get(Node, other.parent_id).name = "other.yml"
    assert await previous_daily_success(db, bad, run) is None

    good, _ = _case(session, 14)
    assert await previous_daily_success(db, bad, run) is good
    run.source_branch = None
    assert await previous_daily_success(db, bad, run) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("version", "expected"), [("main", 2), ("release", 1)])
async def test_selected_tests_compare_moving_main_but_not_different_releases(store, version, expected):
    session, db = store
    first, _ = _case(session, 1, child=False)
    second, _ = _case(session, 2, child=False)
    bad, run = _case(session, 3, child=False, result="failure")
    for job in (first, second, bad):
        job.vllm_version = version
        job.vllm_ref = ("a" * 40 if version == "main" else "v0.30.0")
    second.vllm_ref = "b" * 40 if version == "main" else "v0.31.0"
    baseline = await previous_daily_success(db, bad, run)
    assert baseline.id == expected
