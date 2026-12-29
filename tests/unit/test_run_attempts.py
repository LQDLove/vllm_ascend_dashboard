from datetime import datetime

from infrastructure.persistence.run_attempts import (
    extract_run_attempt,
    filter_current_run_attempt,
    is_current_run_attempt,
    resolve_effective_jobs_by_run,
    resolve_effective_run_jobs,
)


def test_extract_run_attempt_accepts_stored_json():
    assert extract_run_attempt('{"run_attempt": 2}') == 2
    assert extract_run_attempt('{"run_attempt": "3"}') == 3
    assert extract_run_attempt("not-json") is None


def test_unknown_attempt_is_kept_for_legacy_rows():
    assert is_current_run_attempt('{"run_attempt": 1}', 2) is False
    assert is_current_run_attempt('{"run_attempt": 2}', 2) is True
    assert is_current_run_attempt('{"job_id": 123}', 2) is True
    assert is_current_run_attempt('{"run_attempt": 1}', None) is True


def test_filter_current_attempt_removes_superseded_jobs():
    jobs = [
        {"data": '{"run_attempt": 1}', "name": "old"},
        {"data": '{"run_attempt": 2}', "name": "current"},
        {"data": '{"run_attempt": 2}', "name": "current-2"},
    ]
    assert [job["name"] for job in filter_current_run_attempt(jobs, 2)] == [
        "current",
        "current-2",
    ]


def test_filter_falls_back_when_attempt_is_not_persisted():
    jobs = [{"data": "{}", "name": "legacy"}]
    assert filter_current_run_attempt(jobs, 2) == jobs


def test_resolve_effective_run_jobs_attempt1_baseline_only_success_overwrites():
    t1 = datetime(2026, 12, 29, 1, 0, 0)
    t2 = datetime(2026, 12, 29, 2, 0, 0)
    t3 = datetime(2026, 12, 29, 3, 0, 0)

    def _job(jid: int, name: str, attempt: int, conclusion: str | None, *, status: str = "completed", ts: datetime = t1):
        return {
            "job_id": jid,
            "run_id": 9001,
            "job_name": name,
            "status": status,
            "conclusion": conclusion,
            "completed_at": ts if status == "completed" else None,
            "started_at": ts,
            "data": f'{{"run_attempt": {attempt}}}',
        }

    jobs = [
        # Pass -> Cancel (re-run all & cancel): Attempt 1 success MUST remain
        _job(101, "pass_then_cancel", 1, "success", ts=t1),
        _job(201, "pass_then_cancel", 2, "cancelled", ts=t2),
        # Pass -> Failure: Attempt 1 success MUST remain
        _job(102, "pass_then_fail", 1, "success", ts=t1),
        _job(202, "pass_then_fail", 2, "failure", ts=t2),
        # Failure -> Success -> Cancel: Success overwrites failure and survives later cancel
        _job(103, "fail_then_pass_then_cancel", 1, "failure", ts=t1),
        _job(203, "fail_then_pass_then_cancel", 2, "success", ts=t2),
        _job(303, "fail_then_pass_then_cancel", 3, "cancelled", ts=t3),
        # Failure -> Cancel: Attempt 1 failure baseline MUST remain
        _job(104, "fail_then_cancel", 1, "failure", ts=t1),
        _job(204, "fail_then_cancel", 2, "cancelled", ts=t2),
        # Failure -> Failure: Attempt 1 failure baseline MUST remain
        _job(105, "fail_then_fail", 1, "failure", ts=t1),
        _job(205, "fail_then_fail", 2, "failure", ts=t2),
        # Cancelled (6h timeout) -> Cancelled (1m): Attempt 1 baseline MUST remain
        _job(106, "cancel_then_cancel", 1, "cancelled", ts=t1),
        _job(206, "cancel_then_cancel", 2, "cancelled", ts=t2),
        # Cancelled -> Failure: Attempt 1 baseline MUST remain
        _job(107, "cancel_then_fail", 1, "cancelled", ts=t1),
        _job(207, "cancel_then_fail", 2, "failure", ts=t2),
        # Cancelled -> Success: Success overwrites cancelled
        _job(108, "cancel_then_pass", 1, "cancelled", ts=t1),
        _job(208, "cancel_then_pass", 2, "success", ts=t2),
        # Skipped (upstream build failed) -> Failure -> Cancel: first executed attempt (Attempt 2) is baseline
        _job(109, "skip_then_fail_then_cancel", 1, "skipped", ts=t1),
        _job(209, "skip_then_fail_then_cancel", 2, "failure", ts=t2),
        _job(309, "skip_then_fail_then_cancel", 3, "cancelled", ts=t3),
        # Failure -> In-progress rerun
        _job(110, "fail_then_running", 1, "failure", ts=t1),
        _job(210, "fail_then_running", 2, None, status="in_progress", ts=t2),
    ]

    completed_view = {j["job_name"]: (j["job_id"], j["conclusion"]) for j in resolve_effective_run_jobs(jobs)}
    assert completed_view == {
        "pass_then_cancel": (101, "success"),
        "pass_then_fail": (102, "success"),
        "fail_then_pass_then_cancel": (203, "success"),
        "fail_then_cancel": (104, "failure"),
        "fail_then_fail": (105, "failure"),
        "cancel_then_cancel": (106, "cancelled"),
        "cancel_then_fail": (107, "cancelled"),
        "cancel_then_pass": (208, "success"),
        "skip_then_fail_then_cancel": (209, "failure"),
        "fail_then_running": (110, "failure"),
    }

    # Live view surfaces actively running rerun for failed jobs, while keeping baseline successes
    live_view = {
        j["job_name"]: (j["job_id"], j["status"], j["conclusion"])
        for j in resolve_effective_run_jobs(jobs, prefer_in_progress=True)
    }
    assert live_view["fail_then_running"] == (210, "in_progress", None)
    assert live_view["pass_then_cancel"] == (101, "completed", "success")

    # Multi-run helper skips grouping for single-attempt runs and applies live status selectively
    by_run = resolve_effective_jobs_by_run(
        jobs,
        attempt_by_run={9001: 3},
        run_status_by_id={9001: "completed"},
    )
    assert {j["job_name"]: j["job_id"] for j in by_run} == {
        name: jid for name, (jid, _) in completed_view.items()
    }
