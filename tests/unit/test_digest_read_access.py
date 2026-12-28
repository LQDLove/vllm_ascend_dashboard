"""Report readers get counters, never mail configuration, draft text or raw errors."""

import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

os.environ.setdefault("JWT_SECRET", "local-iam-digest-test-fixture-only")

from api.v1 import daily_report as reports


def test_digest_summary_and_privileged_data_are_separate(monkeypatch):
    app = FastAPI()
    grants = {"digest.read"}

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        request.state.grants = frozenset(grants)
        return await call_next(request)

    app.include_router(reports.router)
    for dep in (reports.get_current_active_admin_user, reports.get_current_user, reports.get_db):
        app.dependency_overrides[dep] = lambda: object()
    item = SimpleNamespace(
        id=1, created_at=datetime.now(), report_date="2026-01-01", status="draft", sent_at=None,
        subject="日报", recipients="private@example.org", error_message="private-error",
        ci_summary={"total_runs": 2, "details": "private-ci"}, model_summary={"pass_count": 5},
        github_summary={"pr_count": 3, "ai_summary_snippet": "private-snippet"},
        performance_summary={"_report_snapshot": "never-visible"}, ai_report_content="private-draft",
    )
    service = SimpleNamespace(
        get_report_history=AsyncMock(return_value=([item], 1)), get_latest_report=AsyncMock(return_value=item),
    )
    monkeypatch.setattr(reports, "DailyReportService", lambda db: service)
    monkeypatch.setattr(reports, "_read_config", AsyncMock(return_value={
        "report_recipients": "private@example.org, , user@example.org", "report_enabled": True,
    }))
    smtp = AsyncMock(return_value={"smtp_username": "private-user"})
    monkeypatch.setattr(reports, "get_smtp_config", smtp)
    with TestClient(app) as client:
        config = client.get("/daily-report/config").json()
        assert config["recipient_count"] == 2 and config["report_enabled"]
        assert "private" not in str(config)
        smtp.assert_not_awaited()
        for path in ("latest", "history"):
            body = client.get(f"/daily-report/{path}").json()
            assert "private" not in str(body) and "never-visible" not in str(body)
            record = body["items"][0] if path == "history" else body
            assert record["ci_summary"] == {"total_runs": 2}
            assert record["github_summary"] == {"pr_count": 3}
            assert record["model_summary"] == {"pass_count": 5}
        grants.add("digest.preview")
        assert client.get("/daily-report/latest").json()["ai_report_content"] == "private-draft"
        history = client.get("/daily-report/history").json()["items"][0]
        assert history["recipients"] == "1 人" and "never-visible" not in str(history)
        grants.add("digest.edit")
        assert client.get("/daily-report/config").json()["smtp_username"] == "private-user"
        assert client.get("/daily-report/history").json()["items"][0]["recipients"] == item.recipients
