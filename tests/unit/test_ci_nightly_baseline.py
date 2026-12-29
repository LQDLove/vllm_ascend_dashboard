"""Nightly DSH must compare the exact job, not any recent green row."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from failure_analysis import failure_analysis
from failure_analysis.ci_baseline_repository import previous_nightly_success
from infrastructure.persistence.models import CIJob, CIResult, CIRunInputsCache

REPO = "org/project"
NOW = datetime(2026, 12, 29, 3)


@pytest.fixture
def history():
    engine = create_engine("sqlite://")
    for model in (CIJob, CIResult, CIRunInputsCache):
        model.__table__.create(engine)
    with Session(engine) as session:
        db = SimpleNamespace(get=AsyncMock(wraps=session.get), execute=AsyncMock(wraps=session.execute))

        def add(number, *, failed=False, attempt=1, event="workflow_dispatch"):
            start = NOW - timedelta(hours=100 - number)
            run = CIResult(
                run_id=number, started_at=start, workflow_name="Nightly-A3-560T", event=event,
                branch="main", hardware="A3-560T", conclusion="failure",
                data=json.dumps({"repository": {"full_name": REPO}, "workflow_id": 11, "run_attempt": attempt}),
            )
            job = CIJob(
                run_id=number, job_id=number * 10 + attempt, workflow_name="Nightly-A3-560T (scheduled)",
                job_name="single-node (main, DeepSeek-V4-Flash-DSpark-BF16-A3, linux)",
                started_at=start + timedelta(minutes=2), completed_at=start + timedelta(minutes=15),
                hardware=run.hardware, status="completed", conclusion="failure" if failed else "success",
                data=json.dumps({"run_attempt": attempt}),
            )
            session.add_all([job, run])
            return job, run

        yield db, add, session
    engine.dispose()


@pytest.mark.asyncio
async def test_context_uses_matching_job_even_if_a_sibling_failed(history, monkeypatch):
    db, add, _ = history
    good, _ = add(21, attempt=2)
    good.steps_data = json.dumps([{"name": "Checkout PR code", "conclusion": "skipped"}])
    bad, run = add(100, failed=True, attempt=3)
    # Look past more than one page of recent PR-only dispatches.
    for i in range(25, 45):
        pr, _ = add(i)
        pr.steps_data = json.dumps([{"name": "Checkout PR code", "conclusion": "success"}])
    monkeypatch.setattr(
        failure_analysis, "get_watch_config", AsyncMock(return_value=SimpleNamespace(defaultRepository=REPO))
    )
    service = failure_analysis.FailureAnalysisService()
    context = await service._build_ci_analysis_context(bad, run, db)
    assert context.success_job_id == good.job_id
    assert context.success_run_id == good.run_id
    assert context.success_attempt == 2 and context.failure_attempt == 3
    assert context.success_url == f"https://github.com/{REPO}/actions/runs/21/job/{good.job_id}"


@pytest.mark.asyncio
async def test_selects_last_good_even_for_legacy_schedule(history):
    db, add, _ = history
    add(10)
    good, prev = add(90, event="schedule")
    prev.data = good.data = None
    good.logs_url = f"https://api.github.com/repos/{REPO}/actions/jobs/{good.job_id}/logs"
    bad, run = add(100, failed=True)
    assert await previous_nightly_success(db, bad, run, REPO) is good


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target, field, value",
    [
        ("run", "event", "issue_comment"),
        ("run", "event", "pull_request"),
        ("run", "event", "push"),
        ("run", "branch", "releases/v0.34.0"),
        ("run", "workflow_name", "Nightly-A3"),
        ("run", "deleted_at", NOW),
        ("run", "data", {"name": "Nightly-A3-560T (PR) 1234"}),
        ("run", "data", {"display_title": "Nightly-A3-560T (Daily)"}),
        ("run", "data", {"inputs": {"request_id": "nightly-pr-12"}}),
        ("run", "data", {"repository": {"full_name": "org/unrelated"}}),
        ("run", "data", {"workflow_id": 99}),
        ("run", "data", {"run_attempt": 2}),
        ("job", "hardware", "A3"),
        ("job", "job_name", "single-node (releases-v0.34.0, DeepSeek-V4-Flash-DSpark-BF16-A3, linux)"),
        ("job", "data", {"run_attempt": 2}),
        ("job", "data", {"head_branch": "other"}),
        ("job", "steps_data", [{"name": "Run Pytest (YAML-driven)", "conclusion": "skipped"}]),
        ("job", "conclusion", "skipped"),
        ("job", "completed_at", NOW + timedelta(minutes=1)),
        ("job", "completed_at", None),
    ],
)
async def test_rejects_false_positives(history, target, field, value):
    db, add, _ = history
    candidate, previous = add(98)
    bad, run = add(100, failed=True)
    obj = candidate if target == "job" else previous
    if field == "data":
        value = json.dumps({**json.loads(obj.data), **value})
    elif field == "steps_data":
        value = json.dumps(value)
    setattr(obj, field, value)
    assert await previous_nightly_success(db, bad, run, REPO) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("cached_run", [98, 100])
async def test_rejects_pr_inputs_on_either_side(history, cached_run):
    db, add, session = history
    add(98)
    bad, run = add(100, failed=True)
    session.add(CIRunInputsCache(run_id=cached_run, repository=REPO, inputs_json={"vllm_ascend_ref": "pr-1"}))
    assert await previous_nightly_success(db, bad, run, REPO) is None


@pytest.mark.asyncio
async def test_later_rerun_does_not_shift_the_original_failure_cutoff(history):
    db, add, _ = history
    good, _ = add(78)
    bad, run = add(80, failed=True)
    add(95)
    run.started_at = NOW
    run.data = json.dumps({**json.loads(run.data), "run_attempt": 2})
    assert await previous_nightly_success(db, bad, run, REPO) is good


@pytest.mark.asyncio
async def test_no_baseline_for_same_run_or_missing_branch(history):
    db, add, session = history
    bad, run = add(100, failed=True, attempt=2)
    session.add(CIJob(
        run_id=run.run_id, job_id=1001, workflow_name=run.workflow_name, job_name=bad.job_name,
        hardware=bad.hardware, status="completed", conclusion="success", completed_at=NOW - timedelta(hours=1),
        data=json.dumps({"run_attempt": 1}),
    ))
    assert await previous_nightly_success(db, bad, run, REPO) is None
    add(98)
    run.branch = None
    assert await previous_nightly_success(db, bad, run, REPO) is None
    assert await previous_nightly_success(db, bad, None, REPO) is None
