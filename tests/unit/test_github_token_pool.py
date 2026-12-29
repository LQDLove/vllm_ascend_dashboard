"""Unit tests for GitHub token-pool selection and credential loading."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from infrastructure.clients.github_client import GitHubClient
from infrastructure.core.github_credentials import global_github_credentials


def test_credential_pool_is_loaded_and_deduplicated(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN_POOL", "token-a, token-b, token-a")
    credentials = global_github_credentials()
    assert len(credentials) == 2
    assert all(bool(item) for item in credentials)


def test_pool_rotates_away_from_exhausted_token():
    client = object.__new__(GitHubClient)
    now = datetime.now(UTC)
    client._rr_index = 0
    client._states = [
        SimpleNamespace(
            remaining=0, reset=now + timedelta(minutes=30), disabled=False,
        ),
        SimpleNamespace(
            remaining=5000, reset=None, disabled=False,
        ),
    ]
    selected = asyncio.run(client._pick_state())
    assert selected is client._states[1]


def test_pool_skips_disabled_token():
    client = object.__new__(GitHubClient)
    client._rr_index = 0
    client._states = [
        SimpleNamespace(remaining=5000, reset=None, disabled=True),
        SimpleNamespace(remaining=5000, reset=None, disabled=False),
    ]
    selected = asyncio.run(client._pick_state())
    assert selected is client._states[1]
