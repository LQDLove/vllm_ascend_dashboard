"""Shared GitHub PR link validation for CI attribution and historical reports."""

from __future__ import annotations

import re

PR_URL = re.compile(
    r"https://github\.com/([a-z0-9][a-z0-9-]*/(?!\.{1,2}/)[\w.-]+)/pull/([1-9]\d{0,15})/?",
    re.ASCII | re.IGNORECASE,
)


def github_pr_url(url: object) -> str | None:
    match = PR_URL.fullmatch(url.strip()) if isinstance(url, str) else None
    if not match:
        return None
    return f"https://github.com/{match[1]}/pull/{match[2]}"


def confirmed_pr_url(verdict: object, url: object) -> str | None:
    """Candidate order and confidence never imply confirmation, even for legacy rows."""
    return github_pr_url(url) if verdict == "confirmed" else None


def reported_attribution(verdict: object, url: object) -> tuple[str | None, str | None]:
    """Avoid returning a broken confirmation or a stale culprit on an unconfirmed row."""
    label = verdict.strip() or None if isinstance(verdict, str) else None
    link = confirmed_pr_url(label, url)
    if label == "confirmed" and link is None:
        return "inconclusive", None
    return label, link
