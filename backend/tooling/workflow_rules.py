"""Optional workflow-run selection rules for CI collection."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


def hour_in_window(local_hour: int, start_hour: int, end_hour: int) -> bool:
    """Check a Beijing-time hour against an end-exclusive, possibly overnight window."""
    if not 0 <= start_hour <= 23 or not 0 <= end_hour <= 23:
        logger.warning("Ignoring invalid workflow time window: %s-%s", start_hour, end_hour)
        return True
    if start_hour > end_hour:
        return local_hour >= start_hour or local_hour < end_hour
    if start_hour < end_hour:
        return start_hour <= local_hour < end_hour
    return True


@lru_cache(maxsize=256)
def compile_name_regex(pattern: str) -> re.Pattern[str] | None:
    """Invalid configured expressions fail closed rather than collecting every run."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        logger.error("Invalid workflow name regex %r: %s", pattern, exc)
        return None


def matches_workflow_policy(
    started_at: datetime | None,
    raw_name: str,
    start_hour: int | None,
    end_hour: int | None,
    name_regex: str | None,
    event: str | None = None,
) -> bool:
    """Apply optional time and raw GitHub name conditions before persistence.

    Manually dispatched runs are always kept regardless of the configured
    statistics window / name pattern: ad-hoc validation is intentional and
    must not be silently dropped just because it starts outside the Nightly
    window or has a different display name. The window still applies to
    scheduled/push runs to keep the statistics clean.
    """
    if event == "workflow_dispatch":
        return True

    # Nightly workflows are schedule-triggered. They may sit in the queue and
    # start after the configured window, or be re-run much later; those runs
    # still belong to the Nightly statistics and must not be dropped. The
    # window remains useful for filtering push/pull_request runs that happen
    # to use the same workflow file.
    if event != "schedule" and start_hour is not None and end_hour is not None:
        if started_at is None:
            return False
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=UTC)
        if not hour_in_window(started_at.astimezone(BEIJING_TZ).hour, start_hour, end_hour):
            return False

    if name_regex and name_regex.strip():
        matcher = compile_name_regex(name_regex.strip())
        if matcher is None or matcher.search(raw_name) is None:
            return False
    return True


def is_pr_nightly_dispatch(
    run: dict[str, Any],
    jobs: list[dict[str, Any]] | None = None,
) -> bool:
    """Identify a Nightly run dispatched by ``/nightly pr``."""
    if run.get("event") != "workflow_dispatch":
        return False

    input_sources: list[dict[str, Any]] = []
    for key in ("inputs", "workflow_dispatch_inputs", "dispatch_inputs"):
        value = run.get(key)
        if isinstance(value, dict):
            input_sources.append(value)
    workflow_dispatch = run.get("workflow_dispatch")
    if isinstance(workflow_dispatch, dict) and isinstance(workflow_dispatch.get("inputs"), dict):
        input_sources.append(workflow_dispatch["inputs"])

    for inputs in input_sources:
        if str(inputs.get("vllm_ascend_ref") or "").strip():
            return True
        if str(inputs.get("request_id") or "").strip():
            return True

    # The shared Nightly workflow exposes these conditional steps only when
    # ``vllm_ascend_ref``/``request_id`` is set by ``/nightly pr``.  The
    # workflow-run response does not include dispatch inputs, so inspect
    # the jobs response as a second source of truth.  Keep this list in
    # sync with the PR-only steps in the reusable Nightly workflows; a
    # successful or cancelled PR-only step is evidence that the run is a
    # PR run, while a skipped or not-yet-started step is present in normal
    # Nightly runs too.
    pr_only_step_markers = (
        "checkout pr code",
        "uninstall vlm vllm-ascend and remove code (if pr test)",
        "uninstall vllm and remove code (if pr test)",
        "checkout vllm-project/vllm-ascend repo",
        "move code to /vllm-workspace",
        "install vllm-project/vllm-ascend",
    )
    # Only inspect jobs that represent an actual test case. Aggregate
    # setup/build jobs can contain the same conditional step names or be
    # skipped for reasons unrelated to ``/nightly pr``.
    test_job_markers = ("single-node", "double-node", "multi-node")
    for job in jobs or []:
        job_name = str(job.get("name") or "").strip().casefold()
        if not any(marker in job_name for marker in test_job_markers):
            continue
        if job.get("conclusion") == "skipped":
            continue

        for step in job.get("steps") or []:
            name = str(step.get("name") or "").strip().casefold()
            if (
                any(name == marker or name.startswith(f"{marker} ") for marker in pr_only_step_markers)
                and step.get("conclusion") not in (None, "skipped")
            ):
                return True

    return False
