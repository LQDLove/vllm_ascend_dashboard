"""Unit tests for GraphQL batch PR detail query construction."""
from __future__ import annotations

from infrastructure.clients.github_client import (
    _graphql_pr_details,
    _graphql_pr_query,
)


def test_graphql_pr_query_builds_aliases_and_variables():
    query, variables = _graphql_pr_query([101, 202], include_reviews=True)
    assert "p0: pullRequest(number: $n0)" in query
    assert "p1: pullRequest(number: $n1)" in query
    assert "reviews(first: 100)" in query
    assert variables["n0"] == 101
    assert variables["n1"] == 202


def test_graphql_pr_details_maps_rest_compatible_fields():
    node = {
        "number": 7,
        "title": "fix",
        "body": "body",
        "url": "https://example.invalid/pr/7",
        "state": "MERGED",
        "createdAt": "2026-12-01T00:00:00Z",
        "updatedAt": "2026-12-02T00:00:00Z",
        "mergedAt": "2026-12-02T00:00:00Z",
        "merged": True,
        "additions": 10,
        "deletions": 2,
        "changedFiles": 1,
        "author": {"login": "alice", "databaseId": 1, "avatarUrl": "avatar", "name": "Alice"},
        "reviews": {"nodes": [{"databaseId": 5, "state": "APPROVED", "submittedAt": "2026-12-01T01:00:00Z", "author": {"login": "bob"}}]},
        "commits": {"nodes": [{"commit": {"oid": "abc", "message": "msg", "committedDate": "2026-12-01T02:00:00Z", "author": {"name": "Alice", "email": "a@example.invalid", "date": "2026-12-01T02:00:00Z"}}, "author": {"login": "alice", "databaseId": 1, "avatarUrl": "avatar", "name": "Alice"}}]},
        "files": {"nodes": [{"path": "src/a.py", "additions": 10, "deletions": 2}]},
    }
    pr, reviews, commits, files = _graphql_pr_details(node, include_reviews=True)
    assert pr["state"] == "merged"
    assert pr["user"]["login"] == "alice"
    assert reviews[0]["id"] == 5
    assert commits[0]["sha"] == "abc"
    assert commits[0]["author"]["login"] == "alice"
    assert files[0]["filename"] == "src/a.py"
