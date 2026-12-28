"""Read-only community summaries for the public vLLM Ascend repository."""

import asyncio
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import AfterValidator, BaseModel
from sqlalchemy import case, func, select

from api.deps import CurrentUser, DbSession
from infrastructure.clients.github_http import GITHUB_API_URL, GitHubAsyncClient
from infrastructure.core.github_credentials import global_github_credential
from infrastructure.persistence.models import PullRequest

router = APIRouter()

_OWNER = "vllm-project"
_REPO = "vllm-ascend"
_PUBLIC_REPO = f"{_OWNER}/{_REPO}"
_PUBLIC_PRS = (PullRequest.owner == _OWNER, PullRequest.repo == _REPO)
_PR_FIELDS = (PullRequest.pr_number, PullRequest.title, PullRequest.author, PullRequest.base_branch)


def _public_login(value: str | None) -> str | None:
    # Never substitute an email or a display name for a GitHub login.
    return value if value and re.fullmatch(r"[a-zA-Z0-9-]+(?:\[bot\])?", value) else None


PublicLogin = Annotated[str | None, AfterValidator(_public_login)]


class ProjectRow(BaseModel):
    pr_number: int
    title: str
    author: PublicLogin
    base_branch: str | None
    merged_at: datetime


class PullRequestRow(BaseModel):
    pr_number: int
    title: str
    author: PublicLogin
    base_branch: str | None
    state: str
    is_draft: bool | None
    pipeline_stage: str | None
    ci_status: str | None
    updated_at: datetime | None


class ContributorRow(BaseModel):
    author: str
    pr_count: int
    merged_count: int
    open_count: int


class IssueRow(BaseModel):
    number: int
    title: str
    author: PublicLogin
    state: Literal["open", "closed"]
    comments: int
    updated_at: datetime | None


@router.get("/project", response_model=list[ProjectRow])
async def project(db: DbSession, _: CurrentUser):
    stmt = (
        select(*_PR_FIELDS, PullRequest.merged_at)
        .where(*_PUBLIC_PRS, PullRequest.state == "merged", PullRequest.merged_at.is_not(None))
        .order_by(PullRequest.merged_at.desc(), PullRequest.pr_number.desc())
        .limit(100)
    )
    return [ProjectRow.model_validate(row) for row in (await db.execute(stmt)).mappings()]


@router.get("/pull-requests", response_model=list[PullRequestRow])
async def pull_requests(db: DbSession, _: CurrentUser):
    stmt = (
        select(
            *_PR_FIELDS, PullRequest.state, PullRequest.is_draft,
            PullRequest.pipeline_stage, PullRequest.ci_status, PullRequest.updated_at,
        )
        .where(*_PUBLIC_PRS)
        .order_by(PullRequest.updated_at.desc(), PullRequest.pr_number.desc())
        .limit(200)
    )
    return [PullRequestRow.model_validate(row) for row in (await db.execute(stmt)).mappings()]


@router.get("/contributors", response_model=list[ContributorRow])
async def contributors(db: DbSession, _: CurrentUser):
    """Count PRs created in the last 30 days, grouped by public login."""
    count = func.count().label("pr_count")
    stmt = (
        select(
            PullRequest.author, count,
            func.sum(case((PullRequest.state == "merged", 1), else_=0)).label("merged_count"),
            func.sum(case((PullRequest.state == "open", 1), else_=0)).label("open_count"),
        )
        .where(*_PUBLIC_PRS, PullRequest.created_at >= datetime.now(UTC) - timedelta(days=30))
        .group_by(PullRequest.author)
        .order_by(count.desc(), PullRequest.author)
        .limit(100)
    )
    return [
        ContributorRow.model_validate(row)
        for row in (await db.execute(stmt)).mappings() if _public_login(row["author"])
    ]


_issue_lock = asyncio.Lock()
_issue_cache: tuple[float, list[IssueRow] | None] | None = None
_ISSUE_LIMIT = 100
_RETRY_SECONDS = 60


async def _fetch_issues() -> list[IssueRow]:
    # An explicit empty candidate disables credential lookup, including global settings.
    async with GitHubAsyncClient(
        audit_source="community_project", credential=global_github_credential(candidate=""),
        trust_env=False, follow_redirects=False, timeout=8,
    ) as client:
        response = await client.get("/search/issues", params={
            "q": f"repo:{_PUBLIC_REPO} is:issue", "sort": "updated", "order": "desc", "per_page": _ISSUE_LIMIT,
        })
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict) or data.get("incomplete_results") or not isinstance(data.get("items"), list):
        raise ValueError("Invalid GitHub search response")
    rows = []
    for item in data["items"][:_ISSUE_LIMIT]:
        if not isinstance(item, dict) or "pull_request" in item:
            continue
        number = item.get("number")
        if (
            type(number) is not int or number <= 0
            or item.get("repository_url") != f"{GITHUB_API_URL}/repos/{_PUBLIC_REPO}"
            or item.get("html_url") != f"https://github.com/{_PUBLIC_REPO}/issues/{number}"
        ):
            continue
        user = item.get("user")
        rows.append(IssueRow(
            number=number, title=item.get("title"), author=user.get("login") if isinstance(user, dict) else None,
            state=item.get("state"), comments=item.get("comments"), updated_at=item.get("updated_at"),
        ))
    return rows


@router.get("/issues", response_model=list[IssueRow])
async def issues(_: CurrentUser) -> list[IssueRow]:
    """Coalesce concurrent requests and also back off on upstream failures."""
    global _issue_cache
    async with _issue_lock:
        if _issue_cache is None or time.monotonic() >= _issue_cache[0]:
            try:
                rows = await _fetch_issues()
            except (httpx.HTTPError, ValueError):
                _issue_cache = (time.monotonic() + _RETRY_SECONDS, None)
            else:
                _issue_cache = (time.monotonic() + 300, rows)
        if _issue_cache[1] is None:
            raise HTTPException(
                status_code=503, detail="公开 Issue 暂时不可用，请稍后重试",
                headers={"Retry-After": str(_RETRY_SECONDS)},
            )
        return _issue_cache[1]
