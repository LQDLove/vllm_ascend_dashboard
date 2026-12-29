"""Unit tests for CI DSH MCP evidence server GitHub credential & audit bootstrap."""

from __future__ import annotations

import io
import json
import tarfile
import zipfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from failure_analysis.dsh import mcp_tools
from infrastructure.core.config import settings
from infrastructure.core.github_audit import require_github_audit


@pytest.mark.asyncio
async def test_ci_dsh_mcp_serve_loads_shared_runtime_token_and_starts_audit_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CI_DSH_CONTEXT_JSON",
        json.dumps(
            {
                "repository": "vllm-project/vllm-ascend",
                "failure_run_id": 51005739615,
                "failure_job_id": 157470407362,
            }
        ),
    )
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "")

    observed: dict[str, object] = {}

    async def _fake_load_runtime_config() -> bool:
        settings.GITHUB_TOKEN = "test-shared-db-token"
        return True

    class _FakeGitHubClient:
        def __init__(self, *, audit_source: str, credential, timeout: float):
            observed["audit_source"] = audit_source
            observed["has_credential"] = bool(credential)
            observed["credential_source"] = credential.source
            observed["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class _FakeFastMCP:
        def __init__(self, _name: str):
            pass

        def tool(self, **_kwargs):
            def _decorator(fn):
                return fn

            return _decorator

        async def run_stdio_async(self) -> None:
            writer = require_github_audit()
            observed["audit_process"] = writer.process

    disposed = False

    async def _fake_dispose() -> None:
        nonlocal disposed
        disposed = True

    monkeypatch.setattr(mcp_tools, "load_github_runtime_config", _fake_load_runtime_config)
    monkeypatch.setattr(mcp_tools, "GitHubAsyncClient", _FakeGitHubClient)
    monkeypatch.setattr(mcp_tools, "FastMCP", _FakeFastMCP)
    monkeypatch.setattr(mcp_tools, "engine", SimpleNamespace(dispose=_fake_dispose))

    await mcp_tools.serve()

    assert observed["audit_source"] == "ci_dsh_mcp"
    assert observed["has_credential"] is True
    assert observed["credential_source"] == "global"
    assert observed["audit_process"] == "ci_dsh_mcp"
    assert disposed is True


@pytest.mark.asyncio
async def test_ci_dsh_mcp_serve_disposes_engine_when_runtime_config_load_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CI_DSH_CONTEXT_JSON", "{}")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "")

    async def _boom() -> bool:
        raise RuntimeError("db temporarily unavailable")

    class _FakeGitHubClient:
        def __init__(self, *, audit_source: str, credential, timeout: float):
            self.credential = credential

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    ran_stdio = False

    class _FakeFastMCP:
        def __init__(self, _name: str):
            pass

        def tool(self, **_kwargs):
            return lambda fn: fn

        async def run_stdio_async(self) -> None:
            nonlocal ran_stdio
            ran_stdio = True

    disposed = False

    async def _fake_dispose() -> None:
        nonlocal disposed
        disposed = True

    monkeypatch.setattr(mcp_tools, "load_github_runtime_config", _boom)
    monkeypatch.setattr(mcp_tools, "GitHubAsyncClient", _FakeGitHubClient)
    monkeypatch.setattr(mcp_tools, "FastMCP", _FakeFastMCP)
    monkeypatch.setattr(mcp_tools, "engine", SimpleNamespace(dispose=_fake_dispose))

    await mcp_tools.serve()

    assert ran_stdio is True
    assert disposed is True


@pytest.mark.asyncio
async def test_gh_download_artifact_zip_handles_missing_and_forbidden_token() -> None:
    class _ForbiddenClient:
        async def get(self, _endpoint: str, **_kwargs):
            return SimpleNamespace(status_code=403, headers={}, is_success=False)

    data, err = await mcp_tools._gh_download_artifact_zip(
        _ForbiddenClient(),  # type: ignore[arg-type]
        "vllm-project/vllm-ascend",
        17528557080,
        has_credential=False,
    )
    assert data is None
    assert err == "GitHub Token 未配置，无法下载 Artifact 压缩包"

    data, err = await mcp_tools._gh_download_artifact_zip(
        _ForbiddenClient(),  # type: ignore[arg-type]
        "vllm-project/vllm-ascend",
        17528557080,
        has_credential=True,
    )
    assert data is None
    assert err == "GitHub Token 无权访问该 Artifact"


@pytest.mark.asyncio
async def test_ci_dsh_mcp_read_ci_artifact_expands_nested_tar_gz(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("CI_DSH_EVIDENCE_FILE", str(tmp_path / "receipts.jsonl"))
    inner_buf = io.BytesIO()
    with tarfile.open(fileobj=inner_buf, mode="w:gz") as inner_tf:
        payload = b"boot\nERROR: rank 0 failed with ACL_ERROR_RT_MEMORY_ALLOCATION\n"
        info = tarfile.TarInfo(name="node-0/rank-0.log")
        info.size = len(payload)
        inner_tf.addfile(info, io.BytesIO(payload))

    outer_buf = io.BytesIO()
    with tarfile.open(fileobj=outer_buf, mode="w:gz") as outer_tf:
        inner_bytes = inner_buf.getvalue()
        info = tarfile.TarInfo(name="collected-logs/node0/external-dp/node_0_external_dp_logs.tar.gz")
        info.size = len(inner_bytes)
        outer_tf.addfile(info, io.BytesIO(inner_bytes))

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ascend-logs.tar.gz", outer_buf.getvalue())
    zip_bytes = zip_buf.getvalue()

    monkeypatch.setenv(
        "CI_DSH_CONTEXT_JSON",
        json.dumps(
            {
                "repository": "vllm-project/vllm-ascend",
                "failure_run_id": 51243028603,
                "failure_job_id": 158285021261,
                "case_name": "DeepSeek-V4.1-Flash-A5-PD",
            }
        ),
    )
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "test-token")

    async def _fake_load_runtime_config() -> bool:
        return True

    async def _fake_gh_get_json(_client, endpoint: str, params=None):
        assert endpoint == "/repos/vllm-project/vllm-ascend/actions/runs/51243028603/artifacts"
        return {
            "total_count": 1,
            "artifacts": [
                {
                    "id": 17627440219,
                    "name": "main-DeepSeek-V4.1-Flash-A5-PD-ascend-logs",
                    "size_in_bytes": len(zip_bytes),
                    "expired": False,
                }
            ],
        }

    async def _fake_download(_client, _repo: str, artifact_id: int, _has_cred: bool):
        assert artifact_id == 17627440219
        return zip_bytes, None

    registered: dict[str, object] = {}

    class _FakeGitHubClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _FakeFastMCP:
        def __init__(self, _name: str):
            pass

        def tool(self, **_kwargs):
            def _decorator(fn):
                registered[fn.__name__] = fn
                return fn

            return _decorator

        async def run_stdio_async(self) -> None:
            list_tool = registered["list_ci_run_artifacts"]
            read_tool = registered["read_ci_artifact"]

            listed = await list_tool(target="failure")
            assert listed["artifacts"][0]["matches_case"] is True

            entries = await read_tool(artifact_id=17627440219, file_path="")
            assert entries["files"][0]["path"].endswith("!node-0/rank-0.log")

            rank0 = await read_tool(artifact_id=17627440219, file_path="rank-0.log", query="ACL_ERROR")
            assert rank0["lines"] == [
                {"line": 2, "text": "ERROR: rank 0 failed with ACL_ERROR_RT_MEMORY_ALLOCATION"}
            ]

    async def _fake_dispose() -> None:
        pass

    monkeypatch.setattr(mcp_tools, "load_github_runtime_config", _fake_load_runtime_config)
    monkeypatch.setattr(mcp_tools, "_gh_get_json", _fake_gh_get_json)
    monkeypatch.setattr(mcp_tools, "_gh_download_artifact_zip", _fake_download)
    monkeypatch.setattr(mcp_tools, "GitHubAsyncClient", _FakeGitHubClient)
    monkeypatch.setattr(mcp_tools, "FastMCP", _FakeFastMCP)
    monkeypatch.setattr(mcp_tools, "engine", SimpleNamespace(dispose=_fake_dispose))

    await mcp_tools.serve()
    assert "read_ci_artifact" in registered
    assert _receipts(tmp_path) == [{
        "operation": "read_ci_artifact", "target": "failure", "job_id": 158285021261,
        "has_lines": True, "passed": False, "vllm_shas": [],
    }]


@pytest_asyncio.fixture
async def ci_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Register the actual tool closures without opening stdio, SQL or GitHub connections."""
    tools = {}

    def register(**kwargs):
        def capture(fn):
            tools[fn.__name__] = fn
            return fn
        return capture

    server = SimpleNamespace(tool=register, run_stdio_async=AsyncMock())
    monkeypatch.setattr(mcp_tools, "FastMCP", lambda _: server)
    monkeypatch.setattr(mcp_tools, "global_github_credential", lambda **kwargs: None)
    monkeypatch.setattr(mcp_tools, "load_github_runtime_config", AsyncMock())
    monkeypatch.setattr(mcp_tools, "github_audit_writer", lambda _: nullcontext())
    monkeypatch.setattr(mcp_tools, "GitHubAsyncClient", lambda **kwargs: nullcontext())
    monkeypatch.setenv("CI_DSH_EVIDENCE_FILE", str(tmp_path / "receipts.jsonl"))
    await mcp_tools._serve_with_context(mcp_tools.CIMcpContext(
        repository="owner/repo", branch="main",
        failure_job_id=201, failure_run_id=20, failure_attempt=2,
        success_job_id=101, success_run_id=10, success_attempt=1,
    ))
    return tools


def _receipts(tmp_path: Path) -> list[dict]:
    return [json.loads(line) for line in (tmp_path / "receipts.jsonl").read_text(encoding="utf-8").splitlines()]


def _compare_page(page: int, total: int):
    start = (page - 1) * 30
    return {
        "status": "ahead", "total_commits": total,
        "commits": [
            {"sha": f"{idx:040x}", "commit": {"message": f"fix (#{idx})\nnot a title (#999)"}}
            for idx in range(start + 1, min(start + 30, total) + 1)
        ],
    }


@pytest.mark.asyncio
async def test_compare_fetches_entire_range_once_and_only_credits_visible_chunks(
    ci_tools, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    calls = []

    async def fetch(_client, endpoint, params):
        calls.append((endpoint, params))
        return _compare_page(params["page"], 61)

    monkeypatch.setattr(mcp_tools, "_gh_get_json", fetch)
    monkeypatch.setattr(mcp_tools, "REPOSITORY_CHUNK_SIZE", 1400)
    read = ci_tools["read_ci_repository"]
    chunks = []
    offset = 0
    while offset is not None:
        result = await read("compare", "bbbbbbb", base="aaaaaaa", offset=offset)
        assert result["complete"] and not result["has_more"]
        assert result["total_commits"] == result["fetched_commits"] == 61
        assert result["next_page"] is None
        chunks.append(result["text"])
        offset = result["next_offset"]
        record = _receipts(tmp_path)[-1]
        assert record["next_offset"] == offset
        assert all(sha in chunks[-1] for sha in record["shas"])
        assert all(f"(#{num})" in chunks[-1] for num in record["pr_numbers"])
    assert len(chunks) > 1
    assert len(json.loads("".join(chunks))["commits"]) == 61
    assert [num for record in _receipts(tmp_path) for num in record["pr_numbers"]] == list(range(1, 62))
    assert calls == [
        ("/repos/owner/repo/compare/aaaaaaa...bbbbbbb", {"page": page, "per_page": 30})
        for page in (1, 2, 3)
    ]
    with pytest.raises(ValueError, match="outside allowed"):
        await read("compare", "bbbbbbb", base="aaaaaaa", repo="foreign/repo")
    assert len(calls) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("issue,reason", [
    ("missing", "incomplete_page"), ("duplicate", "invalid_or_repeated_commit"),
    ("timeout", "page_fetch_failed"), ("changed", "inconsistent_page"),
    ("unknown", "unknown_total"), ("capped", "page_limit"),
])
async def test_compare_partial_range_is_not_complete(ci_tools, monkeypatch, issue, reason) -> None:
    async def fetch(_client, endpoint, params):
        page = params["page"]
        data = _compare_page(page, 31)
        if issue == "unknown":
            del data["total_commits"]
        if page == 2:
            if issue == "timeout":
                raise httpx.ReadTimeout("partial")
            if issue == "changed":
                data["total_commits"] = 32
            if issue == "missing":
                data["commits"] = []
            if issue == "duplicate":
                data["commits"][0]["sha"] = f"{1:040x}"
        return data

    if issue == "capped":
        monkeypatch.setattr(mcp_tools, "MAX_COMPARE_PAGES", 1)
    monkeypatch.setattr(mcp_tools, "_gh_get_json", fetch)
    read = ci_tools["read_ci_repository"]
    result = await read("compare", "bbbbbbb", base="aaaaaaa")
    assert not result["complete"] and result["has_more"]
    assert result["incomplete_reason"] == reason
    assert result["fetched_commits"] == 30
    assert result["total_commits"] == (None if issue == "unknown" else 31)
    if issue == "capped":
        assert result["next_page"] == 2
        tail = await read("compare", "bbbbbbb", base="aaaaaaa", page=2)
        assert not tail["complete"] and not tail["has_more"] and tail["fetched_commits"] == 1


@pytest.mark.asyncio
async def test_repository_receipts_require_a_visible_diff_not_only_a_filename(
    ci_tools, monkeypatch, tmp_path: Path,
) -> None:
    fetch = AsyncMock(side_effect=[
        [{"filename": "image.png"}, {"filename": "code.py", "patch": "@@ hidden diff"}],
        [{"filename": "binary"}, {"filename": "code.py", "patch": "@@ hidden diff"}],
        [{"number": 42, "title": "hidden title"}],
    ])
    monkeypatch.setattr(mcp_tools, "_gh_get_json", fetch)
    read = ci_tools["read_ci_repository"]
    result = await read("pr_files", "42")
    await read("pr_files", "42", offset=len(result["text"]))
    await read("associated_prs", "aaaaaaa")
    diff, empty, link = _receipts(tmp_path)
    assert diff["has_patch"] and diff["files"] == ["code.py"] and diff["ref"] == "42"
    assert not empty["has_patch"] and not empty["files"]
    assert link["pr_numbers"] == [42] and link["ref"] == "aaaaaaa"
    assert "hidden" not in str([diff, empty, link])


@pytest.mark.asyncio
async def test_file_receipts_are_scoped_to_repository_ref_and_visible_content(
    ci_tools, monkeypatch, tmp_path,
) -> None:
    fetch = AsyncMock(side_effect=["private code", None, "abc"])
    monkeypatch.setattr(mcp_tools, "_gh_get_text", fetch)
    read = ci_tools["read_ci_repository"]
    await read("file", "aaaaaaa", path="ci/file.py")
    await read("file", "bbbbbbb", path="ci/file.py", repo="vllm-project/vllm")
    await read("file", "ccccccc", path="ci/file.py", offset=3)
    first, missing, past_end = _receipts(tmp_path)
    assert first == {
        "operation": "file", "repository": "owner/repo", "ref": "aaaaaaa",
        "path": "ci/file.py", "has_content": True,
    }
    assert missing["repository"] == "vllm-project/vllm"
    assert not missing["has_content"] and not past_end["has_content"]


@pytest.mark.asyncio
async def test_success_receipt_requires_actual_visible_pass_marker(ci_tools, monkeypatch, tmp_path):
    fetch = AsyncMock(return_value="0 passed, 2 skipped\ntest_file.py::case PASSED\n3 passed in 0.1s")
    monkeypatch.setattr(mcp_tools, "_gh_get_text", fetch)
    search = ci_tools["search_ci_job_log"]
    for query in ("skipped", "test_file", "in 0.1s", "not found"):
        await search("success", query=query)
    fetch.assert_awaited_once()
    records = _receipts(tmp_path)
    assert [record["passed"] for record in records] == [False, True, True, False]
    assert records[0]["job_id"] == 101 and records[0]["target"] == "success"
    assert not records[-1]["has_lines"] and "test_file" not in str(records)


@pytest.mark.asyncio
async def test_log_receipt_uses_only_visible_explicit_upstream_vllm_shas(ci_tools, monkeypatch, tmp_path):
    prefix = "2026-12-28T11:00:01.000Z "
    lines = [
        "Commit hash: 12345678", "##[group]vLLM Git information", "Branch: HEAD",
        "Commit hash: " + "A" * 40, "vLLM-Ascend Git information", "Commit hash: bbbbbbbb",
        "vllm_ascend_commit: cccccccc", "VLLM_GIT_SHA=dddddddd", "vllm revision: EEeeeeee",
        "vllm git sha: ff123456", "vllm-project/vllm-ascend commit hash: abcd1234",
    ]
    monkeypatch.setattr(mcp_tools, "_gh_get_text", AsyncMock(return_value="\n".join(prefix + x for x in lines)))
    search = ci_tools["search_ci_job_log"]
    await search("success")
    await search("success", query="Commit hash")
    complete, partial = _receipts(tmp_path)
    assert complete["vllm_shas"] == ["a" * 40, "dddddddd", "eeeeeeee", "ff123456"]
    assert not partial["vllm_shas"]
    assert not mcp_tools._visible_vllm_shas([
        {"line": 1, "text": "vLLM Git information"},
        {"line": 4, "text": "Commit hash: bbbbbbbb"},
    ])


@pytest.mark.asyncio
async def test_job_context_rejects_wrong_branch_and_attempt_and_scopes_siblings(ci_tools, monkeypatch, tmp_path):
    job = {"id": 101, "run_id": 10, "run_attempt": 1, "head_branch": "main",
           "head_sha": "a" * 40, "conclusion": "success"}
    fetch = AsyncMock(side_effect=[
        {**job, "head_branch": "release"}, {**job, "run_attempt": 2}, job, {"jobs": []},
    ])
    monkeypatch.setattr(mcp_tools, "_gh_get_json", fetch)
    context = ci_tools["get_ci_job_context"]
    assert (await context("success"))["job"] is None
    assert (await context("success"))["job"] is None
    assert (await context("success"))["branch"] == "main"
    assert [item["head_branch"] for item in _receipts(tmp_path)] == ["main"]
    await ci_tools["list_ci_run_jobs"]("failure")
    assert fetch.await_args.args[1] == "/repos/owner/repo/actions/runs/20/attempts/2/jobs"
