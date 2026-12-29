"""Select a comparable Nightly job. Its log still has to prove the tested checkout."""

import json
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.persistence.models import CIJob, CIResult, CIRunInputsCache
from infrastructure.persistence.run_attempts import extract_run_attempt
from tooling.workflow_rules import is_pr_nightly_dispatch

_NIGHTLY_EVENTS = ("schedule", "workflow_dispatch")
_REPOSITORY_URL = re.compile(r"^https://(?:api\.github\.com/repos|github\.com)/([^/]+/[^/]+)/")
_BATCH = 16


def _payload(data: object) -> dict[str, Any]:
    if not isinstance(data, str):
        return {}
    try:
        value = json.loads(data)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _nightly_metadata(
    run: CIResult, job: CIJob, cache: CIRunInputsCache | None, repository: str
) -> dict[str, Any] | None:
    """Reject PR dispatches even when the persisted event is workflow_dispatch."""
    raw, detail = _payload(run.data), _payload(job.data)
    if run.event not in _NIGHTLY_EVENTS or raw.get("event", run.event) != run.event:
        return None
    if any(meta.get("head_branch", run.branch) != run.branch for meta in (raw, detail)):
        return None
    if run.head_sha and detail.get("head_sha") and detail["head_sha"] != run.head_sha:
        return None
    if raw.get("pull_requests") or any(
        re.search(r"\((pr|daily)\)|schedule daily", str(title), re.IGNORECASE)
        for title in (raw.get("name"), raw.get("display_title"), run.workflow_name, job.workflow_name)
    ):
        return None

    # Repository is not a column of CIResult. Don't treat the *current* watch
    # configuration as proof that a historical run belongs to that repository.
    repo = raw.get("repository")
    sources = [repo.get("full_name") if isinstance(repo, dict) else repo, cache.repository if cache else None]
    for url in (raw.get("html_url"), detail.get("html_url"), job.logs_url):
        if match := _REPOSITORY_URL.match(str(url)):
            sources.append(match[1])
    if {str(name).casefold() for name in sources if name} != {repository.casefold()}:
        return None

    steps = detail.get("steps")
    if not steps and isinstance(job.steps_data, str) and job.steps_data:
        try:
            steps = json.loads(job.steps_data)
        except ValueError:
            return None
    steps = [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []
    dispatch = {**raw, "event": run.event}
    if cache and is_pr_nightly_dispatch({"event": run.event, "inputs": cache.inputs_json}):
        return None
    if is_pr_nightly_dispatch(
        dispatch,
        [{"name": job.job_name, "steps": steps, "conclusion": job.conclusion}],
    ):
        return None
    if job.conclusion == "success":
        # An all-skipped test stage can leave a green GitHub job.
        test_steps = [s for s in steps if "run pytest" in str(s.get("name")).lower()]
        if test_steps and not any(s.get("conclusion") == "success" for s in test_steps):
            return None
        attempt, job_attempt = extract_run_attempt(raw), extract_run_attempt(detail)
        if attempt and (job_attempt or 1) != attempt:
            return None
    return raw


async def previous_nightly_success(
    db: AsyncSession, job: CIJob, run: CIResult | None, repository: str
) -> CIJob | None:
    """Find the most recent valid prior job, not the last green workflow."""
    if not run or run.run_id != job.run_id or not run.branch or run.deleted_at is not None:
        return None
    # The run row is refreshed in place on reruns, and may now describe a
    # later attempt than the failed job whose report was requested.
    cutoff = min((t for t in (job.started_at, run.started_at) if t is not None), default=None)
    hardware = job.hardware or run.hardware
    if not cutoff or not hardware:
        return None
    cache = await db.get(CIRunInputsCache, run.run_id)
    failed = _nightly_metadata(run, job, cache, repository)
    if failed is None:
        return None

    # CIResult holds the canonical workflow name; CIJob can contain GitHub's
    # decorated display name. A successful sibling is not evidence for this job.
    query = (
        select(CIJob, CIResult, CIRunInputsCache)
        .join(CIResult, CIResult.run_id == CIJob.run_id)
        .outerjoin(CIRunInputsCache, CIRunInputsCache.run_id == CIJob.run_id)
        .where(
            CIResult.run_id != run.run_id,
            CIResult.deleted_at.is_(None),
            CIResult.branch == run.branch,
            CIResult.workflow_name == run.workflow_name,
            CIResult.event.in_(_NIGHTLY_EVENTS),
            CIJob.job_name == job.job_name,
            func.coalesce(CIJob.hardware, CIResult.hardware) == hardware,
            CIJob.status == "completed",
            CIJob.conclusion == "success",
            CIJob.completed_at < cutoff,
        )
        .order_by(CIJob.completed_at.desc(), CIJob.id.desc())
        .limit(_BATCH)
    )
    offset = 0
    while True:
        rows = (await db.execute(query.offset(offset))).tuples().all()
        for candidate, previous, inputs in rows:
            # MySQL's default collation is case-insensitive; git refs are not.
            if (
                previous.branch != run.branch
                or previous.workflow_name != run.workflow_name
                or candidate.job_name != job.job_name
            ):
                continue
            metadata = _nightly_metadata(previous, candidate, inputs, repository)
            if metadata is None:
                continue
            if any(
                failed.get(key) and metadata.get(key) and failed[key] != metadata[key]
                for key in ("workflow_id", "path")
            ):
                continue
            return candidate
        if len(rows) < _BATCH:
            return None
        offset += len(rows)
