"""Exercise the audited Daily MCP closures without stdio, SQL or network access."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from daily_pipeline.failure_analysis import dashboard_tools
from infrastructure.clients.daily_pipeline_collection import CollectionSourceError

REPO = "vllm-project/vllm-ascend"
UPSTREAM = "vllm-project/vllm"
JOB = {
    "id": 101, "run_id": 10, "run_attempt": 2, "name": "A3 / model test",
    "head_branch": "main", "head_sha": "d" * 40, "conclusion": "success",
}


@pytest_asyncio.fixture
async def daily_tools(monkeypatch, tmp_path):
    tools, clients = {}, {}
    credential = object()

    def register(*, annotations):
        assert annotations.readOnlyHint and not annotations.destructiveHint

        def capture(fn):
            tools[fn.__name__] = fn
            return fn

        return capture

    def client(repo, token, *, audit_source):
        assert token is credential and audit_source == "daily_failure_analysis"
        clients[repo] = SimpleNamespace(
            prefix=f"/repos/{repo}", json=AsyncMock(), job_logs=AsyncMock(), content=AsyncMock(),
        )
        return nullcontext(clients[repo])

    server = SimpleNamespace(tool=register, run_stdio_async=AsyncMock())
    monkeypatch.setattr(dashboard_tools, "FastMCP", lambda _: server)
    monkeypatch.setattr(dashboard_tools, "DailyCollectionClient", client)
    monkeypatch.setattr(dashboard_tools, "SessionLocal", nullcontext)
    monkeypatch.setattr(dashboard_tools, "read_settings", AsyncMock(return_value={}))
    monkeypatch.setattr(dashboard_tools, "daily_github_credential", lambda _: credential)
    monkeypatch.setattr(dashboard_tools, "github_audit_writer", lambda _: nullcontext())
    monkeypatch.setenv("DAILY_FAILURE_ANALYSIS_REQUEST", json.dumps({
        "failure_url": f"https://github.com/{REPO}/actions/runs/20/job/201",
        "success_url": f"https://github.com/{REPO}/actions/runs/10/job/101",
        "branch": "main", "success_attempt": 2,
    }))
    monkeypatch.setenv("DAILY_DSH_EVIDENCE_FILE", str(tmp_path / "daily.jsonl"))
    monkeypatch.setenv("CI_DSH_EVIDENCE_FILE", str(tmp_path / "ci.jsonl"))
    await dashboard_tools.serve()
    assert set(clients) == {REPO, UPSTREAM}
    return tools, clients


def _receipts(tmp_path):
    assert not (tmp_path / "ci.jsonl").exists()
    return [json.loads(line) for line in (tmp_path / "daily.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.mark.asyncio
async def test_job_identity_must_match_before_recording_or_downloading(daily_tools, tmp_path):
    tools, clients = daily_tools
    source = clients[REPO]
    mismatches = [{"id": 102}, {"run_id": 11}, {"run_attempt": 1}, {"run_attempt": None}, {"conclusion": "failure"}]
    source.json.side_effect = [JOB | patch for patch in mismatches]
    for _ in mismatches:
        result = await tools["search_daily_job_log"]("success")
        assert result["job"] is None and result["missing"]
    source.job_logs.assert_not_awaited()
    assert not list(tmp_path.glob("*.jsonl"))


@pytest.mark.asyncio
@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure", "stale", "action_required"])
async def test_preserve_actual_attempt_and_do_not_infer_checkout_from_workflow_head(daily_tools, tmp_path, conclusion):
    tools, clients = daily_tools
    source = clients[REPO]
    source.json.return_value = JOB | {"id": 201, "run_id": 20, "run_attempt": 3, "conclusion": conclusion}
    source.job_logs.return_value = f"HEAD: {JOB['head_sha']}\n0 passed, 1 failed"
    result = await tools["search_daily_job_log"]()
    context, receipt = _receipts(tmp_path)
    assert result["job_url"].endswith("/runs/20/job/201")
    assert context["run_attempt"] == 3 and context["target"] == "failure"
    assert context["conclusion"] == conclusion
    assert context["head_sha"] == JOB["head_sha"]
    assert receipt["job_id"] == 201 and not receipt["passed"]
    assert not receipt["ascend_shas"] and not receipt["vllm_shas"]


@pytest.mark.asyncio
async def test_only_visible_contiguous_job_metadata_identifies_each_checkout(daily_tools, tmp_path):
    tools, clients = daily_tools
    source = clients[REPO]
    source.json.return_value = JOB
    prefix = "2026-12-28T11:00:01.000Z "
    source.job_logs.return_value = "\n".join(prefix + line for line in [
        "Commit hash: 0000000", "##[group]vLLM Git information", "Branch: HEAD",
        "Commit hash: " + "A" * 40, "##[group]vLLM-Ascend Git information", "Branch: main",
        "Commit hash: " + "B" * 40, "0 passed, 2 skipped", "test_file.py::case PASSED",
    ])
    search = tools["search_daily_job_log"]
    await search("success", query="Commit hash")
    await search("success", limit=8)
    await search("success", start_line=9)
    source.json.assert_awaited_once_with(f"/repos/{REPO}/actions/jobs/101")
    source.job_logs.assert_awaited_once_with(101)
    context, partial, full, tail = _receipts(tmp_path)
    assert context == {
        "operation": "get_ci_job_context", "target": "success", "repository": REPO,
        "job_name": JOB["name"], "job_id": 101, "run_id": 10, "run_attempt": 2,
        "head_branch": "main", "head_sha": "d" * 40, "conclusion": "success",
    }
    assert not partial["ascend_shas"] and not partial["vllm_shas"]
    assert full == {
        "operation": "search_ci_job_log", "target": "success", "job_id": 101, "has_lines": True,
        "passed": False, "vllm_shas": ["a" * 40], "ascend_shas": ["b" * 40],
    }
    assert tail["passed"] and not tail["ascend_shas"] and "test_file.py" not in str(tail)


def _page(page, total):
    start = (page - 1) * 30
    return {
        "status": "ahead", "total_commits": total,
        "commits": [
            {"sha": f"{i:040x}", "commit": {"message": f"Change {'x' * 180} (#{i})"}}
            for i in range(start + 1, min(start + 30, total) + 1)
        ],
    }


@pytest.mark.asyncio
async def test_daily_compare_paging_and_repository_isolation(daily_tools, tmp_path):
    tools, clients = daily_tools
    read = tools["read_repository"]
    clients[REPO].json.side_effect = [_page(page, 61) for page in (1, 2, 3)]
    clients[UPSTREAM].json.side_effect = [_page(1, 61), CollectionSourceError("offline")]
    first = await read("compare", "bbbbbbb", base="aaaaaaa")
    assert first["complete"] and first["total_commits"] == 61 and first["next_offset"]
    assert 61 not in _receipts(tmp_path)[0]["pr_numbers"]
    last = await read("compare", "bbbbbbb", base="aaaaaaa", offset=first["next_offset"])
    assert last["next_offset"] is None
    assert len(json.loads(first["text"] + last["text"])["commits"]) == 61
    assert [n for receipt in _receipts(tmp_path) for n in receipt["pr_numbers"]] == list(range(1, 62))
    assert [c.args for c in clients[REPO].json.await_args_list] == [
        (f"/repos/{REPO}/compare/aaaaaaa...bbbbbbb", {"page": page, "per_page": 30}) for page in (1, 2, 3)
    ]
    incomplete = await read("compare", "bbbbbbb", base="aaaaaaa", repo=UPSTREAM)
    assert not incomplete["complete"] and incomplete["incomplete_reason"] == "page_fetch_failed"
    assert _receipts(tmp_path)[-1]["repository"] == UPSTREAM
    with pytest.raises(ValueError, match="outside"):
        await read("compare", "bbbbbbb", base="aaaaaaa", repo="other/repo")


@pytest.mark.asyncio
async def test_daily_pr_and_file_receipts_require_visible_data(daily_tools, tmp_path):
    tools, clients = daily_tools
    read = tools["read_repository"]
    clients[UPSTREAM].json.side_effect = [
        [{"number": 42, "title": "Reverts #666"}],
        [{"filename": "name_only.py"}, {"filename": "test.py", "patch": "@@ private diff"}],
    ]
    clients[UPSTREAM].content.return_value = "private code"
    await read("associated_prs", "aaaaaaa", repo=UPSTREAM)
    await read("pr_files", "42", repo=UPSTREAM)
    await read("file", "aaaaaaa", path="test.py", repo=UPSTREAM)
    await read("file", "bbbbbbb", path="test.py", repo=UPSTREAM, offset=12)
    with pytest.raises(ValueError, match="relative"):
        await read("file", "bbbbbbb", path="../test.py", repo=UPSTREAM)
    receipts = _receipts(tmp_path)
    link, diff, code, empty = receipts
    assert link["pr_numbers"] == [42]
    assert diff["has_patch"] and diff["files"] == ["test.py"]
    assert code["has_content"] and code["path"] == "test.py" and not empty["has_content"]
    assert all(row["repository"] == UPSTREAM for row in receipts)
    assert "private" not in str(receipts)
