"""Standalone read-only MCP evidence server for CI/Nightly DSH sessions.

Uses CI's own global GitHub credentials and database tables without importing
or touching any ``daily_pipeline`` modules or settings.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import zipfile
from itertools import islice
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy import select

from infrastructure.clients.github_http import GitHubAsyncClient
from infrastructure.core.config import settings
from infrastructure.core.github_audit import github_audit_writer
from infrastructure.core.github_config import load_github_runtime_config
from infrastructure.core.github_credentials import global_github_credential
from infrastructure.db.base import SessionLocal, engine
from infrastructure.persistence.models import NightlyTestCase
from infrastructure.storage.artifact_reader import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACT_ENTRIES,
    MAX_ARTIFACT_LIST_RETURNED,
    ArtifactIndex,
    build_artifact_index,
    filter_and_sort_artifacts,
    read_artifact_text_file,
)

logger = logging.getLogger(__name__)

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
MAX_EXCERPT_LINES = 80
MAX_LINE_LENGTH = 500
MAX_RUN_JOBS_PAGES = 3
MAX_FAILED_JOBS_RETURNED = 50
COMPARE_PAGE_SIZE = 30  # Keep explicit page=N compatible with the original MCP API.
MAX_COMPARE_PAGES = 10
MAX_COMPARE_CACHE = 4
REPOSITORY_CHUNK_SIZE = 12000
PR_IN_TITLE = re.compile(r"\(#([1-9]\d{0,11})\)\s*$|^Merge pull request #([1-9]\d{0,11})\b")
PASS_MARKER = re.compile(
    r"\b[1-9]\d*\s+(?:tests?\s+)?passed\b|::\S+\s+PASSED\b|\bPASSED\s+\S+::\S+"
    r"|(?:测试用例|测试|用例)(?:全部)?通过(?!率|\s*[:：]?\s*0\b)",
    re.IGNORECASE,
)
VLLM_REVISION = re.compile(
    r"^(?:vllm-project/)?vllm[ _-]+(?:git[ _-]+)?(?:commit(?:[ _-]+(?:hash|sha))?|sha|revision)"
    r"\s*[:=]\s*([a-f0-9]{7,40})\s*$",
    re.IGNORECASE,
)


class CIMcpContext(BaseModel):
    repository: str = ""
    failure_run_id: int | None = None
    failure_job_id: int | None = None
    failure_attempt: int | None = Field(default=None, ge=1)
    failure_url: str = ""
    success_run_id: int | None = None
    success_job_id: int | None = None
    success_attempt: int | None = Field(default=None, ge=1)
    success_url: str = ""
    case_name: str = ""
    branch: str = ""
    hardware: str = ""


def _record_evidence(operation: str, **fields: Any) -> None:
    """Private session receipts for attribution checks. Never record raw logs or diffs."""
    destination = os.environ.get("CI_DSH_EVIDENCE_FILE")
    if not destination:
        return
    try:
        with open(destination, "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"operation": operation, **fields}, ensure_ascii=False) + "\n")
    except OSError:
        # A missing receipt cannot support attribution. Do not expose the path to the model.
        logger.warning("Unable to record CI evidence receipt")


def _visible_vllm_shas(rows: list[dict[str, Any]]) -> list[str]:
    """Bind a bare commit hash only to an immediately adjacent upstream vLLM Git block."""
    shas: set[str] = set()
    upstream = False
    previous = -1
    for row in rows:
        number = row["line"]
        if number != previous + 1:
            upstream = False  # Search hits can skip the vLLM-Ascend header.
        previous = number
        text = re.sub(r"^(?:\d{4}-\d{2}-\d{2}T\S+Z\s+)?(?:##\[group\])?", "", row["text"]).strip()
        if upstream and re.fullmatch(r"Branch:\s*\S+", text, re.I):
            continue
        match = VLLM_REVISION.match(text)
        if upstream and not match:
            match = re.fullmatch(r"Commit hash:\s*([a-f0-9]{7,40})", text, re.I)
        if match:
            shas.add(match[1].lower())
        upstream = bool(re.fullmatch(r"vllm\s+git information:?", text, re.I))
    return sorted(shas)


def _record_log(operation: str, target: str, job_id: int | None, result: dict[str, Any]) -> None:
    rows = result.get("lines", [])
    lines = [row["text"] for row in rows if row["text"].strip()]
    _record_evidence(
        operation, target=target, job_id=job_id,
        has_lines=bool(lines), passed=any(PASS_MARKER.search(line) for line in lines),
        vllm_shas=_visible_vllm_shas(rows),
    )


def _github_headers(*, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "vllm-ascend-ci-dsh",
    }


async def _gh_get_json(
    client: GitHubAsyncClient,
    endpoint: str,
    params: dict[str, Any] | None = None,
) -> Any:
    headers = _github_headers()
    resp = await client.get(endpoint, params=params, headers=headers)
    if resp.status_code == 401 and client._credential:
        async with GitHubAsyncClient(
            audit_source="ci_dsh_mcp",
            credential=global_github_credential(candidate=""),
            timeout=45.0,
        ) as anon_client:
            resp = await anon_client.get(endpoint, params=params, headers=headers)
    resp.raise_for_status()
    return resp.json()


async def _gh_get_text(
    client: GitHubAsyncClient,
    endpoint: str,
    *,
    raw: bool = False,
) -> str | None:
    headers = _github_headers(
        accept="application/vnd.github.raw" if raw else "application/vnd.github+json",
    )
    resp = await client.get(endpoint, headers=headers, follow_redirects=True)
    if resp.status_code == 401 and client._credential:
        async with GitHubAsyncClient(
            audit_source="ci_dsh_mcp",
            credential=global_github_credential(candidate=""),
            timeout=45.0,
        ) as anon_client:
            resp = await anon_client.get(endpoint, headers=headers, follow_redirects=True)
    if resp.status_code in (404, 410):
        return None
    resp.raise_for_status()
    return resp.text


async def _load_comparison(
    client: GitHubAsyncClient, endpoint: str, page: int,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Fetch a bounded snapshot. Only a contiguous range from page 1 can be complete."""
    commits: list[dict[str, str]] = []
    seen: set[str] = set()
    total: int | None = None
    status = ""
    reason = ""
    next_page: int | None = page
    for current in range(page, MAX_COMPARE_PAGES + 1 if page == 1 else page + 1):
        try:
            data = await _gh_get_json(
                client, endpoint, params={"page": current, "per_page": COMPARE_PAGE_SIZE},
            )
        except (httpx.HTTPError, ValueError):
            if current == page:
                raise
            reason = "page_fetch_failed"
            break
        if not isinstance(data, dict) or not isinstance(data.get("commits"), list):
            reason = "invalid_page"
            break
        count = data.get("total_commits")
        if current == page:
            status = str(data.get("status") or "")
            total = count if type(count) is int and count >= 0 else None
        elif type(count) is not int or count != total or data.get("status") != status:
            reason = "inconsistent_page"
            break
        batch = data["commits"]
        for item in batch:
            sha = str(item.get("sha") or "").lower() if isinstance(item, dict) else ""
            if not re.fullmatch(r"[a-f0-9]{7,40}", sha) or sha in seen:
                reason = "invalid_or_repeated_commit"
                break
            seen.add(sha)
            commit = item.get("commit")
            message = str(commit.get("message") or "") if isinstance(commit, dict) else ""
            commits.append({"sha": sha, "title": message.partition("\n")[0][:300]})
        if reason:
            break
        if total is None:
            reason = "unknown_total"
            next_page = None
            break
        remaining = total - (current - 1) * COMPARE_PAGE_SIZE
        if len(batch) != min(remaining, COMPARE_PAGE_SIZE):
            reason = "incomplete_page"
            break
        if len(batch) == remaining:
            next_page = None
            break
        next_page = current + 1
    complete = page == 1 and not reason and total == len(commits)
    return {
        "status": status,
        "total_commits": total,
        "fetched_commits": len(commits),
        "complete": complete,
        "has_more": next_page is not None or total is None,
        "next_page": next_page,
        "incomplete_reason": None if complete else reason or ("partial_page" if page > 1 else "page_limit"),
    }, commits


def _comparison_window(
    metadata: dict[str, Any], commits: list[dict[str, str]], offset: int, **identity: Any,
) -> dict[str, Any]:
    # Preserve the original JSON text contract. Split between commits so that an
    # unread suffix never counts as observed evidence for a PR in that suffix.
    parts = [json.dumps(metadata)[:-1] + ', "commits": [']
    position = len(parts[0])
    stop = offset + REPOSITORY_CHUNK_SIZE
    seen: list[str] = []
    numbers: set[int] = set()
    for idx, item in enumerate(commits):
        part = (", " if idx else "") + json.dumps(item, ensure_ascii=False)
        end = position + len(part)
        if offset < position < stop < end:
            stop = position
        if offset <= position and end <= stop:
            seen.append(item["sha"])
            if match := PR_IN_TITLE.search(item["title"]):
                numbers.add(int(match[1] or match[2]))
        parts.append(part)
        position = end
    text = "".join(parts) + "]}"
    next_offset = stop if stop < len(text) else None
    _record_evidence(
        "compare", **identity, **metadata, offset=offset, next_offset=next_offset,
        shas=seen, pr_numbers=sorted(numbers),
    )
    return {**metadata, "text": text[offset:stop], "next_offset": next_offset}


def _visible_patches(rows: list[dict[str, Any]], offset: int) -> list[str]:
    """Only credit patch text intersecting this JSON window, not file metadata."""
    position = 1  # Opening '[' in json.dumps(rows, ensure_ascii=False).
    files: list[str] = []
    for row in rows:
        encoded = json.dumps(row, ensure_ascii=False)
        patch = row.get("patch")
        if isinstance(patch, str) and patch.strip() and row.get("filename"):
            needle = '"patch": "'
            start = position + encoded.index(needle) + len(needle)
            end = start + len(json.dumps(patch, ensure_ascii=False)) - 2
            if start < offset + REPOSITORY_CHUNK_SIZE and end > offset:
                files.append(row["filename"])
        position += len(encoded) + 2  # ', ' between rows.
        if position >= offset + REPOSITORY_CHUNK_SIZE:
            break
    return files


async def _gh_download_artifact_zip(
    client: GitHubAsyncClient,
    repository: str,
    artifact_id: int,
    has_credential: bool,
) -> tuple[bytes | None, str | None]:
    """Download a GitHub Actions artifact zip safely without leaking Authorization across redirects."""
    if not has_credential:
        return None, "GitHub Token 未配置，无法下载 Artifact 压缩包"
    endpoint = f"/repos/{repository}/actions/artifacts/{artifact_id}/zip"
    headers = _github_headers()
    resp = await client.get(endpoint, headers=headers, follow_redirects=False)
    if resp.status_code in (404, 410):
        return None, "GitHub Artifact 不存在或已过期"
    if resp.status_code in (401, 403):
        return None, "GitHub Token 无权访问该 Artifact"

    download_url: str | None = None
    download_headers: dict[str, str] = {"User-Agent": "vllm-ascend-ci-dsh"}
    if resp.status_code in (301, 302, 303, 307, 308):
        location = resp.headers.get("location")
        if not location:
            return None, "GitHub 未返回有效的 Artifact 下载重定向地址"
        download_url = location
    elif resp.is_success:
        content = resp.content
        if len(content) > MAX_ARTIFACT_BYTES:
            return None, f"Artifact 体积超过 {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 上限，已跳过下载"
        return content, None
    else:
        resp.raise_for_status()

    buf = bytearray()
    async with httpx.AsyncClient(timeout=45.0) as blob_client:
        async with blob_client.stream("GET", download_url or "", headers=download_headers, follow_redirects=True) as stream_resp:
            if stream_resp.status_code in (404, 410):
                return None, "GitHub Artifact 下载链接已失效"
            stream_resp.raise_for_status()
            declared_length = stream_resp.headers.get("content-length")
            if declared_length and declared_length.isdigit() and int(declared_length) > MAX_ARTIFACT_BYTES:
                return None, f"Artifact 体积超过 {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 上限，已跳过下载"
            async for chunk in stream_resp.aiter_bytes(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > MAX_ARTIFACT_BYTES:
                    return None, f"Artifact 体积超过 {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 上限，已中止下载"
    return bytes(buf), None


def _slice_text_lines(
    lines: list[str],
    *,
    query: str = "",
    start_line: int = 1,
    limit: int = 60,
    from_end: bool = False,
) -> dict[str, Any]:
    needle = query.casefold()
    if from_end and not needle:
        tail_start = max(1, len(lines) - limit + 1)
        slice_lines = lines[tail_start - 1 :]
        return {
            "line_count": len(lines),
            "start_line": tail_start,
            "next_line": None,
            "lines": [
                {"line": tail_start + idx, "text": text[:MAX_LINE_LENGTH]}
                for idx, text in enumerate(slice_lines)
            ],
        }
    hits = list(
        islice(
            (
                (idx, line)
                for idx, line in enumerate(islice(lines, start_line - 1, None), start_line)
                if needle in line.casefold()
            ),
            limit + 1,
        )
    )
    return {
        "line_count": len(lines),
        "next_line": hits[-1][0] if len(hits) > limit else None,
        "lines": [{"line": idx, "text": text[:MAX_LINE_LENGTH]} for idx, text in hits[:limit]],
    }


async def serve() -> None:
    raw_ctx = os.environ.get("CI_DSH_CONTEXT_JSON", "{}")
    ctx = CIMcpContext.model_validate_json(raw_ctx)
    try:
        await _serve_with_context(ctx)
    finally:
        await engine.dispose()


async def _serve_with_context(ctx: CIMcpContext) -> None:
    try:
        await load_github_runtime_config()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to load shared GitHub runtime config for ci_dsh_mcp: %s",
            type(exc).__name__,
        )
    repository = (ctx.repository or f"{settings.GITHUB_OWNER}/{settings.GITHUB_REPO}").strip()
    allowed_repos = {repository, "vllm-project/vllm"}
    cred = global_github_credential(prefer_environment=True)
    has_credential = bool(cred)

    log_cache: dict[str, tuple[str, list[str]]] = {}
    compare_cache: dict[tuple[str, int], tuple[dict[str, Any], list[dict[str, str]]]] = {}
    run_jobs_cache: dict[str, dict[str, Any]] = {}
    run_artifacts_cache: dict[str, list[dict[str, Any]]] = {}
    allowed_artifacts: dict[int, dict[str, Any]] = {}
    artifact_zip_cache: dict[int, tuple[bytes, ArtifactIndex]] = {}
    server = FastMCP("CI Nightly failure evidence")
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

    async with (
        github_audit_writer("ci_dsh_mcp"),
        GitHubAsyncClient(
            audit_source="ci_dsh_mcp",
            credential=cred,
            timeout=45.0,
        ) as client,
    ):

        async def _load_run_artifacts(target: Literal["failure", "success"]) -> tuple[int | None, list[dict[str, Any]]]:
            run_id = ctx.failure_run_id if target == "failure" else ctx.success_run_id
            if not run_id:
                return None, []
            if target in run_artifacts_cache:
                return run_id, run_artifacts_cache[target]

            collected: list[dict[str, Any]] = []
            for page in range(1, MAX_RUN_JOBS_PAGES + 1):
                payload = await _gh_get_json(
                    client,
                    f"/repos/{repository}/actions/runs/{run_id}/artifacts",
                    params={"per_page": 100, "page": page},
                )
                batch = payload.get("artifacts") or []
                for item in batch:
                    artifact_id = int(item["id"])
                    meta = {
                        "id": artifact_id,
                        "name": str(item.get("name") or ""),
                        "size_bytes": int(item.get("size_in_bytes") or 0),
                        "expired": bool(item.get("expired")),
                        "run_id": run_id,
                        "target": target,
                    }
                    collected.append(meta)
                    allowed_artifacts[artifact_id] = meta
                total_count = int(payload.get("total_count") or len(collected))
                if len(batch) < 100 or len(collected) >= total_count:
                    break
            run_artifacts_cache[target] = collected
            return run_id, collected

        @server.tool(annotations=readonly)
        async def get_ci_job_context(target: Literal["failure", "success"] = "failure") -> dict[str, Any]:
            """Read metadata and step statuses for the failed CI Job or its baseline successful Job."""
            job_id = ctx.failure_job_id if target == "failure" else ctx.success_job_id
            url = ctx.failure_url if target == "failure" else ctx.success_url
            if not job_id:
                return {"job": None, "missing": f"No {target} Job ID available"}
            job = await _gh_get_json(
                client,
                f"/repos/{repository}/actions/jobs/{job_id}",
            )
            run_id = ctx.failure_run_id if target == "failure" else ctx.success_run_id
            attempt = ctx.failure_attempt if target == "failure" else ctx.success_attempt
            if (
                job.get("id") != job_id
                or (run_id is not None and job.get("run_id") != run_id)
                or (attempt is not None and job.get("run_attempt") != attempt)
                or (ctx.branch and job.get("head_branch") and job["head_branch"] != ctx.branch)
            ):
                return {"job": None, "missing": "Job does not match the requested run, attempt or branch"}
            _record_evidence(
                "get_ci_job_context", target=target, job_id=job_id, repository=repository,
                head_sha=job.get("head_sha"), head_branch=job.get("head_branch"),
                conclusion=job.get("conclusion"), run_id=job.get("run_id"),
                run_attempt=job.get("run_attempt"),
            )
            return {
                "repository": repository,
                "case_name": ctx.case_name,
                "branch": job.get("head_branch"),
                "hardware": ctx.hardware,
                "has_success_baseline": bool(ctx.success_job_id),
                "job": {
                    key: job.get(key)
                    for key in ("id", "run_id", "name", "run_attempt", "head_branch", "status", "conclusion", "labels", "steps")
                }
                | {"url": url or job.get("html_url", ""), "head_sha": job.get("head_sha")},
            }

        @server.tool(annotations=readonly)
        async def search_ci_job_log(
            target: Literal["failure", "success"] = "failure",
            query: Annotated[str, Field(max_length=200)] = "",
            start_line: Annotated[int, Field(ge=1)] = 1,
            limit: Annotated[int, Field(ge=1, le=MAX_EXCERPT_LINES)] = 40,
            from_end: bool = False,
        ) -> dict[str, Any]:
            """Search for a substring, read line slices, or read the tail (from_end=True) of the Job log."""
            job_id = ctx.failure_job_id if target == "failure" else ctx.success_job_id
            if target not in log_cache:
                url = ctx.failure_url if target == "failure" else ctx.success_url
                if not job_id:
                    return {"missing": f"No {target} Job ID available"}
                raw_log = await _gh_get_text(
                    client,
                    f"/repos/{repository}/actions/jobs/{job_id}/logs",
                )
                if raw_log is None:
                    return {"missing": "GitHub Job log unavailable or expired"}
                log_cache[target] = (url, ANSI_ESCAPE_RE.sub("", raw_log).splitlines())

            url, lines = log_cache[target]
            result = {"job_url": url} | _slice_text_lines(
                lines,
                query=query,
                start_line=start_line,
                limit=limit,
                from_end=from_end,
            )
            _record_log("search_ci_job_log", target, job_id, result)
            return result

        @server.tool(annotations=readonly)
        async def list_ci_run_jobs(target: Literal["failure", "success"] = "failure") -> dict[str, Any]:
            """List sibling job pass/fail summary for the failure or baseline workflow run."""
            run_id = ctx.failure_run_id if target == "failure" else ctx.success_run_id
            current_job_id = ctx.failure_job_id if target == "failure" else ctx.success_job_id
            if not run_id:
                return {"missing": f"No {target} Run ID available"}
            if target in run_jobs_cache:
                return run_jobs_cache[target]

            jobs: list[dict[str, Any]] = []
            total_count = 0
            attempt = ctx.failure_attempt if target == "failure" else ctx.success_attempt
            run_path = f"/repos/{repository}/actions/runs/{run_id}"
            if attempt:
                run_path += f"/attempts/{attempt}"
            for page in range(1, MAX_RUN_JOBS_PAGES + 1):
                payload = await _gh_get_json(
                    client,
                    f"{run_path}/jobs",
                    params={"per_page": 100, "page": page},
                )
                batch = payload.get("jobs") or []
                total_count = int(payload.get("total_count") or (len(jobs) + len(batch)))
                jobs.extend(batch)
                if len(batch) < 100 or len(jobs) >= total_count:
                    break

            counts = {
                "success": 0,
                "failure": 0,
                "cancelled": 0,
                "skipped": 0,
                "in_progress": 0,
                "other": 0,
            }
            failed_jobs: list[dict[str, Any]] = []
            for item in jobs:
                status_val = str(item.get("status") or "").lower()
                conclusion = str(item.get("conclusion") or "").lower()
                if status_val != "completed":
                    counts["in_progress"] += 1
                elif conclusion in ("success", "failure", "cancelled", "skipped"):
                    counts[conclusion] += 1
                else:
                    counts["other"] += 1

                if conclusion in ("failure", "cancelled", "timed_out"):
                    failed_step = ""
                    for step in item.get("steps") or []:
                        if str(step.get("conclusion") or "").lower() in ("failure", "cancelled", "timed_out"):
                            failed_step = str(step.get("name") or "")
                            break
                    failed_jobs.append(
                        {
                            "job_id": item.get("id"),
                            "name": item.get("name"),
                            "conclusion": conclusion,
                            "failed_step": failed_step,
                            "is_current_job": item.get("id") == current_job_id,
                            "url": item.get("html_url", ""),
                        }
                    )

            result = {
                "run_id": run_id,
                "run_url": f"https://github.com/{repository}/actions/runs/{run_id}",
                "target": target,
                "total_jobs": total_count,
                "inspected_jobs": len(jobs),
                "counts": counts,
                "failed_jobs": failed_jobs[:MAX_FAILED_JOBS_RETURNED],
                "failed_jobs_truncated": len(failed_jobs) > MAX_FAILED_JOBS_RETURNED,
            }
            run_jobs_cache[target] = result
            return result

        @server.tool(annotations=readonly)
        async def list_ci_run_artifacts(
            target: Literal["failure", "success"] = "failure",
            name_filter: Annotated[str, Field(max_length=200)] = "",
        ) -> dict[str, Any]:
            """List available GitHub Actions artifacts for the failure or baseline run, prioritizing case matches."""
            run_id, artifacts = await _load_run_artifacts(target)
            if not run_id:
                return {"missing": f"No {target} Run ID available"}

            return {
                "run_id": run_id,
                "run_url": f"https://github.com/{repository}/actions/runs/{run_id}",
                "target": target,
            } | filter_and_sort_artifacts(
                artifacts,
                case_name=ctx.case_name,
                name_filter=name_filter,
                max_returned=MAX_ARTIFACT_LIST_RETURNED,
            )

        @server.tool(annotations=readonly)
        async def read_ci_artifact(
            artifact_id: Annotated[int, Field(ge=1)],
            file_path: Annotated[str, Field(max_length=500)] = "",
            query: Annotated[str, Field(max_length=200)] = "",
            start_line: Annotated[int, Field(ge=1)] = 1,
            limit: Annotated[int, Field(ge=1, le=MAX_EXCERPT_LINES)] = 60,
            from_end: bool = False,
        ) -> dict[str, Any]:
            """Inspect entries (file_path='') or read/search a text file inside an allowed CI run artifact zip (auto-expands nested .tar.gz/.tgz/.zip)."""
            if artifact_id not in allowed_artifacts:
                await _load_run_artifacts("failure")
                if ctx.success_run_id:
                    await _load_run_artifacts("success")
            meta = allowed_artifacts.get(artifact_id)
            if not meta:
                raise ValueError("Artifact ID is outside the allowed CI failure/success runs")
            if meta.get("expired"):
                return {"missing": f"Artifact {meta['name']} ({artifact_id}) 已过期"}
            size_bytes = int(meta.get("size_bytes") or 0)
            if size_bytes > MAX_ARTIFACT_BYTES:
                return {
                    "missing": (
                        f"Artifact {meta['name']} 体积 {size_bytes / (1024 * 1024):.1f} MB "
                        f"超过 {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 安全上限"
                    )
                }

            cached = artifact_zip_cache.get(artifact_id)
            if cached is None:
                zip_bytes, err = await _gh_download_artifact_zip(client, repository, artifact_id, has_credential)
                if err or zip_bytes is None:
                    return {"missing": err or "无法下载 Artifact"}
                try:
                    index = build_artifact_index(zip_bytes)
                except zipfile.BadZipFile:
                    return {"missing": f"Artifact {meta['name']} 不是有效的 ZIP 压缩包"}
                cached = (zip_bytes, index)
                artifact_zip_cache[artifact_id] = cached

            zip_bytes, index = cached
            run_id = meta["run_id"]
            run_url = f"https://github.com/{repository}/actions/runs/{run_id}"
            base = {
                "artifact_id": artifact_id,
                "artifact_name": meta["name"],
                "run_id": run_id,
                "run_url": run_url,
                "target": meta["target"],
            }
            result = base | read_artifact_text_file(
                zip_bytes,
                index,
                file_path,
                query=query,
                start_line=start_line,
                limit=limit,
                from_end=from_end,
                max_line_length=MAX_LINE_LENGTH,
                max_entries=MAX_ARTIFACT_ENTRIES,
            )

            if result.get("lines"):
                target = meta["target"]
                job_id = ctx.failure_job_id if target == "failure" else ctx.success_job_id
                _record_log("read_ci_artifact", target, job_id, result)
            return result

        @server.tool(annotations=readonly)
        async def get_nightly_case_config() -> dict[str, Any]:
            """Read matching Nightly test case configuration from nightly_test_cases."""
            if not ctx.case_name:
                return {"cases": [], "note": "No case name specified"}
            async with SessionLocal() as db:
                stmt = select(NightlyTestCase).where(NightlyTestCase.job_name == ctx.case_name)
                if ctx.branch:
                    stmt = stmt.where(NightlyTestCase.source_branch == ctx.branch)
                rows = (await db.execute(stmt)).scalars().all()
            return {
                "cases": [
                    {
                        "branch": row.source_branch,
                        "hardware": row.hardware,
                        "section": row.section,
                        "node_size": row.node_size,
                        "job_name": row.job_name,
                        "test_model": row.test_model,
                        "runner_os": row.runner_os,
                        "model_fo": row.model_fo,
                    }
                    for row in rows
                ]
            }

        @server.tool(annotations=readonly)
        async def read_ci_repository(
            operation: Literal["compare", "commit", "associated_prs", "pr_files", "file"],
            ref: str,
            base: str = "",
            path: str = "",
            repo: str = "",
            page: Annotated[int, Field(ge=1, le=100)] = 1,
            offset: Annotated[int, Field(ge=0)] = 0,
        ) -> dict[str, Any]:
            """Read commit details, compare base...ref, PRs, changed files, or a file at a SHA.

            Compare page 1 auto-fetches up to 300 commits. Use total_commits for the
            range size and complete for fetch coverage. Read next_offset until null
            for all fetched text; next_page refers only to additional GitHub pages.
            """
            target_repo = (repo or repository).strip()
            if target_repo not in allowed_repos:
                raise ValueError("Repository outside allowed CI investigation scope")

            base_api = f"/repos/{target_repo}"
            if operation == "pr_files":
                if not re.fullmatch(r"[1-9][0-9]{0,11}", ref):
                    raise ValueError("Expected a numeric PR number")
                raw = await _gh_get_json(
                    client,
                    f"{base_api}/pulls/{ref}/files",
                    params={"page": page, "per_page": 30},
                )
                data = json.dumps(raw, ensure_ascii=False)
                files = _visible_patches(raw, offset)
                _record_evidence(
                    operation, repository=target_repo, ref=ref, has_patch=bool(files), files=files,
                )
            elif operation == "file":
                if not re.fullmatch(r"[a-fA-F0-9]{7,40}", ref):
                    raise ValueError("Expected a commit SHA")
                if not path or any(part in ("", ".", "..") for part in path.split("/")):
                    raise ValueError("Expected a repository-relative file path")
                content = await _gh_get_text(
                    client,
                    f"{base_api}/contents/{quote(path, safe='/')}?ref={quote(ref, safe='')}",
                    raw=True,
                )
                data = content or ""
                _record_evidence(
                    operation, repository=target_repo, ref=ref, path=path,
                    has_content=bool(data[offset : offset + REPOSITORY_CHUNK_SIZE].strip()),
                )
            else:
                if not re.fullmatch(r"[a-fA-F0-9]{7,40}", ref):
                    raise ValueError("Expected a commit SHA")
                if operation == "compare":
                    if not re.fullmatch(r"[a-fA-F0-9]{7,40}", base):
                        raise ValueError("Expected a base commit SHA")
                    endpoint = f"{base_api}/compare/{base}...{ref}"
                    key = (endpoint, page)
                    if key not in compare_cache:
                        snapshot = await _load_comparison(client, endpoint, page)
                        if len(compare_cache) >= MAX_COMPARE_CACHE:
                            compare_cache.pop(next(iter(compare_cache)))
                        compare_cache[key] = snapshot
                    return _comparison_window(
                        *compare_cache[key], offset,
                        repository=target_repo, base=base, ref=ref, page=page,
                    )
                elif operation == "associated_prs":
                    raw_prs = await _gh_get_json(
                        client,
                        f"{base_api}/commits/{ref}/pulls",
                        params={"page": page, "per_page": 30},
                    )
                    raw = [
                        {"number": p.get("number"), "title": p.get("title"), "url": p.get("html_url")}
                        for p in raw_prs
                    ]
                else:
                    raw = await _gh_get_json(client, f"{base_api}/commits/{ref}")
                data = json.dumps(raw, ensure_ascii=False)

            text = data[offset : offset + REPOSITORY_CHUNK_SIZE]
            if operation == "associated_prs":
                # A title may itself mention a different PR. Only consume the numeric JSON field.
                numbers = [int(n) for n in re.findall(r'"number": ([1-9]\d{0,11}),', text)]
                _record_evidence(operation, repository=target_repo, ref=ref, pr_numbers=numbers)
            return {
                "text": text,
                "next_offset": offset + REPOSITORY_CHUNK_SIZE if len(data) > offset + REPOSITORY_CHUNK_SIZE else None,
            }

        await server.run_stdio_async()


if __name__ == "__main__":
    asyncio.run(serve())
