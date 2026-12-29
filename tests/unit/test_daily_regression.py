"""Exercise the whole Daily server gate, including temporary receipt isolation."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from daily_pipeline.failure_analysis import (
    AnalysisError,
    AnalysisRequest,
    DailyFailureAgent,
    HarnessOptions,
)
from daily_pipeline.failure_analysis.agent import TOOL_DIR

REPO = "vllm-project/vllm-ascend"
RUN = f"https://github.com/{REPO}/actions/runs"
FAILURE = f"{RUN}/123/job/456"
SUCCESS = f"{RUN}/100/job/200"
PR = f"https://github.com/{REPO}/pull/55"
PATH = "vllm_ascend/model.py"
GOOD, BAD = "a" * 40, "b" * 40
LOG = {"kind": "log", "url": f"{FAILURE}#step:3:28", "detail": "TypeError: missing argument"}


def receipts():
    rows = []
    for target, run, job, sha in (("failure", 123, 456, BAD), ("success", 100, 200, GOOD)):
        rows.append(
            {
                "operation": "get_ci_job_context",
                "repository": REPO,
                "job_id": job,
                "run_id": run,
                "run_attempt": 2,
                "head_branch": "main",
                "job_name": "test",
                "target": target,
                "conclusion": target,
                "head_sha": "d" * 40,
            }
        )
        rows.append(
            {
                "operation": "search_ci_job_log",
                "target": target,
                "job_id": job,
                "has_lines": True,
                "passed": target == "success",
                "ascend_shas": [sha],
            }
        )
    return rows + [
        {
            "operation": "compare",
            "repository": REPO,
            "base": GOOD,
            "ref": BAD,
            "status": "ahead",
            "complete": True,
            "page": 1,
            "total_commits": 2,
            "shas": ["c" * 40, BAD],
            "pr_numbers": [55],
        },
        {
            "operation": "pr_files",
            "repository": REPO,
            "ref": "55",
            "files": [PATH],
            "has_patch": True,
        },
        {"operation": "file", "repository": REPO, "ref": BAD, "path": PATH, "has_content": True},
    ]


def draft():
    return {
        "summary": "回退 PR #55。",
        "comparisons": [],
        "pr_verdict": "confirmed",
        "culprit_pr_url": PR,
        "missing_information": [],
        "candidate_prs": [
            {
                "url": PR,
                "basis": "diff_match",
                "confidence": "high",
                "detail": "新增必填参数",
                "evidence": [
                    LOG,
                    {"kind": "pr", "url": f"{PR}/files", "detail": f"{PATH} 增加参数"},
                    {
                        "kind": "code",
                        "url": f"https://github.com/{REPO}/blob/{BAD}/{PATH}#L2",
                        "detail": "旧调用没有传参",
                    },
                ],
            }
        ],
    }


def analyze(tmp_path, rows, response, *, baseline=True, classification=False):
    files = []

    @contextmanager
    def runner(options, workspace, request):
        path = Path(options.runtime_env["DAILY_DSH_EVIDENCE_FILE"])
        assert path.read_bytes() == b""
        files.append(path)

        def run(prompt):
            assert "attribution_checked" not in prompt
            with path.open("a", encoding="utf-8") as f:
                for row in rows:
                    print(json.dumps(row), file=f)
            if "/classify-daily-failure" in prompt:
                return json.dumps(
                    {
                        "category": "code",
                        "job_url": FAILURE,
                        "summary": "引入 PR #55。",
                        "evidence": [LOG],
                        "missing_information": [],
                    }
                )
            return json.dumps(response)

        yield run

    options = HarnessOptions(harness_home=tmp_path, patches=(TOOL_DIR / "dashboard.patch.yml",))
    agent = DailyFailureAgent(options, runner_factory=runner)
    task = AnalysisRequest(
        failure_url=FAILURE,
        success_url=SUCCESS if baseline else None,
        branch="main",
        failure_attempt=2,
    )
    try:
        return agent.analyze(task) if classification else agent.locate(task)
    finally:
        assert files and not files[0].exists()


def test_confirmed_requires_unique_observed_regression(tmp_path):
    result = analyze(tmp_path, receipts(), draft(), classification=True)
    assert result.success_url == SUCCESS and result.classification.run_attempt == 2
    assert "#55" not in result.classification.summary
    loc = result.localization
    assert loc.attribution_checked and loc.pr_verdict == "confirmed" and loc.culprit_pr_url == PR
    assert len(loc.comparisons) == 1
    assert loc.comparisons[0].commit_count == 2 and loc.comparisons[0].failed_sha == BAD


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (0, {"head_branch": "releases/v1"}),
        (0, {"run_attempt": 3}),
        (1, {"ascend_shas": []}),
        (1, {"ascend_shas": [BAD, GOOD]}),
        (2, {"job_name": "another"}),
        (2, {"head_branch": "releases/v1"}),
        (2, {"run_id": 333}),
        (3, {"passed": False}),
        (3, {"job_id": 301}),
        (3, {"vllm_shas": [GOOD], "ascend_shas": []}),
        (4, {"total_commits": 40}),
        (4, {"complete": False}),
        (4, {"pr_numbers": []}),
        (5, {"has_patch": False}),
        (5, {"files": ["other.py"]}),
    ],
)
def test_no_candidate_for_unverified_evidence(tmp_path, index, change):
    rows = receipts()
    rows[index].update(change)
    result = analyze(tmp_path, rows, draft())
    assert result.attribution_checked and not result.candidate_prs
    assert (
        result.pr_verdict == "inconclusive"
        and not result.culprit_pr_url
        and "#55" not in result.summary
    )


@pytest.mark.parametrize(("ref", "shard", "matches"), [
    ("abcdef123", "1-2", True), ("main", "1-2", True),
    ("v0.34.0", "1-2", False), ("abcdef123", "2-2", False),
])
def test_timed_out_job_matches_moving_main_but_not_other_shards_or_releases(tmp_path, ref, shard, matches):
    rows = receipts()
    rows[0].update(conclusion="timed_out", job_name="run-all-tests (abcdef456) / cpu-0 card-(part 1-2)")
    rows[2].update(job_name=f"run-all-tests ({ref}) / cpu-0 card-(part {shard})")
    result = analyze(tmp_path, rows, draft(), classification=True)
    assert result.classification.category == "code"
    assert (result.success_url == SUCCESS) is matches
    assert (result.localization.culprit_pr_url == PR) is matches


def test_forward_trace_only_without_baseline(tmp_path):
    rows = receipts()
    rows = (
        rows[:2]
        + rows[5:]
        + [{"operation": "associated_prs", "repository": REPO, "ref": BAD, "pr_numbers": [55]}]
    )
    assert not analyze(tmp_path, rows, draft()).candidate_prs
    assert analyze(tmp_path, rows, draft(), baseline=False).culprit_pr_url == PR


def test_incomplete_causality_is_only_a_lead(tmp_path):
    result = analyze(tmp_path, receipts()[:-1], draft())
    assert result.pr_verdict == "suspected" and not result.culprit_pr_url
    assert len(result.candidate_prs) == 1


def test_multiple_supported_leads_never_promote_the_first(tmp_path):
    rows, response = receipts(), draft()
    for number in (56, 57):
        rows[4]["pr_numbers"].append(number)
        rows.append({**rows[5], "ref": str(number)})
        candidate = json.loads(json.dumps(response["candidate_prs"][0]).replace(PR, f"{PR[:-2]}{number}"))
        response["candidate_prs"].append(candidate)
    result = analyze(tmp_path, rows, response)
    assert result.pr_verdict == "suspected" and not result.culprit_pr_url
    assert len(result.candidate_prs) == 2


@pytest.mark.parametrize("changes", [{"confidence": "medium"}, {"caveat": "需要确认另一个路径"}])
def test_a_single_uncertain_lead_is_not_proof(tmp_path, changes):
    response = draft()
    response["candidate_prs"][0].update(changes)
    result = analyze(tmp_path, receipts(), response)
    assert result.pr_verdict == "suspected" and not result.culprit_pr_url


def test_model_cannot_self_certify(tmp_path):
    with pytest.raises(AnalysisError, match="attribution_checked"):
        analyze(tmp_path, receipts(), {**draft(), "attribution_checked": True})
    result = analyze(tmp_path, [], draft(), classification=True)
    assert result.classification.category == "insufficient_evidence"
    assert not result.success_url and result.localization is None
