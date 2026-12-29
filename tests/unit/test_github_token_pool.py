"""Unit tests for GitHub token-pool selection and credential loading."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from infrastructure.clients.github_client import GitHubClient
from infrastructure.core.github_config import _mask_token, _new_pool_entry
from infrastructure.core.github_credentials import (
    global_github_configured,
    global_github_credentials,
    set_global_github_token_pool,
)


def test_runtime_token_pool_is_injected_from_system_config():
    set_global_github_token_pool(["token-a", "token-b"])
    try:
        credentials = global_github_credentials()
        assert len(credentials) == 2
        assert all(bool(item) for item in credentials)
    finally:
        set_global_github_token_pool([], initialized=False)


def test_token_entry_does_not_store_plaintext_and_mask_hides_secret():
    token = "token-example-123456"
    entry = _new_pool_entry(token, "manual")
    assert token not in str(entry)
    assert entry["token_encrypted"] != token
    assert _mask_token(token) == "toke…3456"


def test_initialized_empty_pool_does_not_fall_back_to_single_token():
    set_global_github_token_pool([], initialized=True)
    try:
        assert global_github_credentials() == []
        assert global_github_configured() is False
    finally:
        set_global_github_token_pool([], initialized=False)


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
