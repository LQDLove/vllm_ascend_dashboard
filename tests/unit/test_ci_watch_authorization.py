"""Exercise CI watch configuration through the route guard and field-level checks."""

import os
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault("JWT_SECRET", "testing-only-ci-watch-permissions-123456789")

from api.deps import get_current_user, get_db
from api.v1 import ci, workflows
from iam import guard
from services import ci_agent_config

WATCH = "/api/v1/ci/workflow-watch-config"
A = {"id": "a", "workflowFile": "a.yaml"}
B = {"id": "b", "workflowFile": "b.yaml"}
C = {"id": "c", "workflowFile": "c.yaml"}


@pytest.fixture
def watch(monkeypatch):
    actor = SimpleNamespace(id=1, username="operator", role="super_admin", is_active=True)

    async def authenticated_user(*args, request):
        request.state.auth_time = int(time.time())
        return actor

    grants = {"ci.config.read", "ci.config.watch"}
    access = {"permissions": grants, "authorization_version": "test"}
    monkeypatch.setattr(guard, "get_current_user", authenticated_user)
    monkeypatch.setattr(guard, "effective_access", AsyncMock(return_value=access))
    config = ci.WorkflowWatchConfigSchema(defaultRepository="owner/repo", rules=[A, B])
    save = AsyncMock(return_value=config)
    fetch = AsyncMock(return_value=("Workflow", []))
    monkeypatch.setattr(ci, "get_watch_config", AsyncMock(return_value=config))
    monkeypatch.setattr(ci, "save_watch_config", save)
    monkeypatch.setattr(ci, "fetch_workflow_yaml_inputs", fetch)

    app = FastAPI()
    app.include_router(ci.router, prefix="/api/v1/ci", dependencies=[Depends(guard.authorize_request)])
    app.include_router(
        workflows.router, prefix="/api/v1/workflows", dependencies=[Depends(guard.authorize_request)]
    )
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: actor
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        yield client, grants, save, fetch


def test_general_settings_can_round_trip_without_rule_access(watch):
    client, grants, save, _ = watch
    payload = client.get(WATCH).json()
    payload["syncIntervalMinutes"] = 5
    grants.remove("ci.config.watch")
    assert client.put(WATCH, json=payload).status_code == 403
    save.assert_not_awaited()
    grants.add("ci.config.watch")
    assert client.put(WATCH, json=payload).status_code == 200
    save.assert_awaited_once()
    assert save.await_args.args[1].syncIntervalMinutes == 5


@pytest.mark.parametrize(("change", "needed"), [
    ({"rules": [A, B, C]}, {"edit"}),
    ({"rules": [B, A]}, {"edit"}),
    ({"rules": [{**A, "enabled": False}, B]}, {"edit"}),
    ({"rules": [{**A, "trackingRules": [{"branchName": "other"}]}, B]}, {"edit"}),
    ({"filterEnabled": True}, {"edit"}),
    ({"rules": [B]}, {"delete"}),
    ({"rules": []}, {"delete"}),
    ({"rules": [B, C]}, {"delete", "edit"}),
    ({"rules": [{**B, "trackFailures": False}]}, {"delete", "edit"}),
])
def test_whole_config_write_checks_each_rule_change(watch, change, needed):
    client, grants, save, _ = watch
    payload = {**client.get(WATCH).json(), **change}
    grants.update({"ci.config.delete", "ci.config.edit"})
    for permission in needed:
        grants.remove(f"ci.config.{permission}")
        assert client.put(WATCH, json=payload).status_code == 403
        grants.add(f"ci.config.{permission}")
    save.assert_not_awaited()
    grants -= {f"ci.config.{p}" for p in {"delete", "edit"} - needed}
    assert client.put(WATCH, json=payload).status_code == 200
    save.assert_awaited_once()


@pytest.mark.parametrize("rule_id", ["a", " a ", " "])
def test_invalid_rule_ids_do_not_reach_storage(watch, rule_id):
    client, grants, save, _ = watch
    grants.update({"ci.config.delete", "ci.config.edit"})
    response = client.put(WATCH, json={"rules": [A, {**B, "id": rule_id}]})
    assert response.status_code == 422
    save.assert_not_awaited()


def test_yaml_lookup_requires_watch_and_edit_before_contacting_github(watch):
    client, grants, _, fetch = watch
    url = WATCH + "/workflow-inputs?workflow_file=a.yaml"
    assert client.get(url).status_code == 403
    grants.add("ci.config.edit")
    grants.remove("ci.config.watch")
    assert client.get(url).status_code == 403
    fetch.assert_not_awaited()
    grants.add("ci.config.watch")
    assert client.get(url).status_code == 200
    fetch.assert_awaited_once_with(None, "owner/repo", "a.yaml", "main")


@pytest.mark.parametrize("enabled", [True, False])
def test_model_update_cannot_change_automatic_analysis_without_permission(
    watch, monkeypatch, enabled,
):
    client, grants, _, _ = watch
    grants.update({"ci.config.model_view", "ci.config.model_manage"})
    config = ci_agent_config.CIAgentConfigResponse(automatic=enabled)
    save = AsyncMock(return_value=config)
    monkeypatch.setattr(ci_agent_config, "get_ci_agent_config", AsyncMock(return_value=config))
    monkeypatch.setattr(ci_agent_config, "save_ci_agent_config", save)
    url = "/api/v1/ci/agent-config"
    assert client.put(url, json={"automatic": not enabled}).status_code == 403
    save.assert_not_awaited()
    for payload in [{"model": "other"}, {"model": "other", "automatic": enabled}]:
        assert client.put(url, json=payload).status_code == 200
        assert save.await_args.args[1].automatic is enabled
    grants.add("ci.config.auto_analysis")
    assert client.put(url, json={"automatic": not enabled}).status_code == 200
    assert save.await_args.args[1].automatic is not enabled


WORKFLOWS = "/api/v1/workflows"
WORKFLOW_DATA = {"workflow_name": "Nightly-A3", "workflow_file": "nightly.yml", "hardware": "A3"}


@pytest.fixture
def board(watch):
    client, grants, _, _ = watch
    grants.clear()
    now = datetime.now(UTC)
    record = SimpleNamespace(
        **WORKFLOW_DATA, id=1, created_at=now, updated_at=now, auto_failure_analysis_enabled=True,
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [record]
    result.scalar_one_or_none.return_value = record
    db = SimpleNamespace(
        execute=AsyncMock(return_value=result), commit=AsyncMock(), refresh=AsyncMock(),
        add=MagicMock(), delete=AsyncMock(),
    )
    client.app.dependency_overrides[get_db] = lambda: db
    return client, grants, db


def test_board_access_is_separate_from_watch_settings_and_job_edits(board):
    client, grants, db = board
    item = f"{WORKFLOWS}/1"
    grants.update({"ci.config.read", "ci.config.edit", "ci.config.delete"})
    assert client.get(WORKFLOWS).status_code == 403
    grants.clear()
    grants.add("config.ci.read")
    assert client.get(WORKFLOWS).json()[0]["workflow_name"] == "Nightly-A3"
    assert client.get(item).json()["workflow_name"] == "Nightly-A3"
    assert client.get(WATCH).status_code == 403
    grants.update({"config.ci.edit", "config.ci.delete", "ci.config.read", "ci.config.edit", "ci.config.delete"})
    assert client.post(WORKFLOWS, json=WORKFLOW_DATA).status_code == 403
    assert client.put(item, json={"enabled": False}).status_code == 403
    assert client.post(f"{item}/toggle").status_code == 403
    assert client.delete(item).status_code == 403
    db.commit.assert_not_awaited()
    grants.add("config.ci.workflow_delete")
    assert client.delete(item).status_code == 200
    db.delete.assert_awaited_once()


def test_workflow_editor_may_not_change_automatic_analysis(board):
    client, grants, db = board
    item = f"{WORKFLOWS}/1"
    grants.update({"config.ci.read", "config.ci.workflow_edit"})
    assert client.delete(item).status_code == 403
    assert client.put(item, json={"auto_failure_analysis_enabled": False}).status_code == 403
    assert client.put(item, json={"auto_failure_analysis_enabled": None}).status_code == 422
    db.commit.assert_not_awaited()
    assert client.put(item, json={"description": "edited"}).json()["auto_failure_analysis_enabled"]
    assert client.put(item, json={"auto_failure_analysis_enabled": True}).status_code == 200
    grants.update({"ci.config.read", "ci.config.auto_analysis"})
    reply = client.put(item, json={"auto_failure_analysis_enabled": False})
    assert reply.json()["auto_failure_analysis_enabled"] is False


def test_creating_a_workflow_does_not_implicitly_enable_automatic_analysis(board):
    client, grants, db = board
    grants.update({"config.ci.read", "config.ci.workflow_edit"})
    db.execute.return_value.scalar_one_or_none.return_value = None

    async def set_generated_fields(record):
        record.id = 1
        record.created_at = datetime.now(UTC)

    db.refresh.side_effect = set_generated_fields
    enabled = {**WORKFLOW_DATA, "auto_failure_analysis_enabled": True}
    assert client.post(WORKFLOWS, json=enabled).status_code == 403
    db.add.assert_not_called()
    for body in [WORKFLOW_DATA, {**WORKFLOW_DATA, "auto_failure_analysis_enabled": False}]:
        assert client.post(WORKFLOWS, json=body).json()["auto_failure_analysis_enabled"] is False
    grants.update({"ci.config.read", "ci.config.auto_analysis"})
    assert client.post(WORKFLOWS, json=enabled).json()["auto_failure_analysis_enabled"] is True
