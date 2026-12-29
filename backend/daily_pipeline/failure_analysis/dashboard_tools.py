"""Read-only MCP instruments for a dashboard failure, using audited Daily credentials."""

import os
import zipfile
from contextlib import AsyncExitStack
from functools import partial
from itertools import islice
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from daily_pipeline.failure_analysis.agent import AnalysisRequest, parse_actions_link
from daily_pipeline.failure_analysis.attribution import matches_job_conclusion
from daily_pipeline.failure_analysis.daily_tools import (
    ANSI_ESCAPE,
    MAX_EXCERPT_LINES,
    MAX_LINE_LENGTH,
)
from infrastructure.clients.daily_pipeline_collection import (
    CollectionSourceError,
    DailyCollectionClient,
)
from infrastructure.core.github_audit import github_audit_writer
from infrastructure.core.github_credentials import daily_github_credential
from infrastructure.db.base import SessionLocal
from infrastructure.persistence.daily_pipeline_settings import read_settings
from infrastructure.storage.artifact_reader import (
    MAX_ARTIFACT_BYTES,
    ArtifactIndex,
    build_artifact_index,
    filter_and_sort_artifacts,
    read_artifact_text_file,
)
from tooling.regression_evidence import (
    ComparisonCache,
    log_markers,
    read_repository_evidence,
    record_evidence,
    visible_vllm_shas,
)


async def serve():
    request = AnalysisRequest.model_validate_json(os.environ["DAILY_FAILURE_ANALYSIS_REQUEST"])
    repository = parse_actions_link(request.failure_url).repository
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(github_audit_writer("daily_analysis"))
        async with SessionLocal() as db:
            credential = daily_github_credential(await read_settings(db, "github_token"))
        clients = {
            repo: await stack.enter_async_context(
                DailyCollectionClient(repo, credential, audit_source="daily_failure_analysis")
            )
            for repo in {repository, "vllm-project/vllm"}
        }
        client = clients[repository]
        record = partial(record_evidence, os.environ.get("DAILY_DSH_EVIDENCE_FILE"))
        compare_cache: ComparisonCache = {}
        log_cache: dict[str, tuple[int, str, list[str]]] = {}
        run_artifacts_cache: dict[str, tuple[int, list[dict]]] = {}
        allowed_artifacts: dict[int, dict] = {}
        artifact_zip_cache: dict[int, tuple[bytes, ArtifactIndex]] = {}
        server = FastMCP("Daily failure evidence")
        readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

        async def _load_run_artifacts(target: Literal["failure", "success"]) -> tuple[int | None, list[dict]]:
            url = request.failure_url if target == "failure" else request.success_url
            if not url:
                return None, []
            link = parse_actions_link(url)
            if link.repository != repository:
                return None, []
            run_id = int(link.run_id)
            if target in run_artifacts_cache:
                return run_artifacts_cache[target]
            raw_items = await client.artifacts(run_id)
            collected: list[dict] = []
            for item in raw_items:
                artifact_id = int(item["id"])
                meta = {
                    "id": artifact_id,
                    "name": str(item.get("name") or ""),
                    "size_bytes": int(item.get("size_in_bytes") or 0),
                    "expired": bool(item.get("expired", False)),
                    "run_id": run_id,
                    "target": target,
                }
                collected.append(meta)
                allowed_artifacts[artifact_id] = meta
            run_artifacts_cache[target] = (run_id, collected)
            return run_id, collected

        @server.tool(annotations=readonly)
        async def get_daily_job_context(target: Literal["failure", "success"] = "failure") -> dict:
            """Read the exact failed Job or comparable successful Job and its workflow steps."""
            url = request.failure_url if target == "failure" else request.success_url
            if not url:
                return {"job": None, "missing": "No comparable successful Job"}
            link = parse_actions_link(url)
            if not link.job_id or link.repository != repository:
                return {"job": None, "missing": "Expected an exact Job in the tracked repository"}
            job = await client.json(f"{client.prefix}/actions/jobs/{link.job_id}")
            attempt = request.failure_attempt if target == "failure" else request.success_attempt
            if (
                not isinstance(job, dict)
                or type(job.get("id")) is not int or job["id"] != int(link.job_id)
                or type(job.get("run_id")) is not int or job["run_id"] != int(link.run_id)
                or type(job.get("run_attempt")) is not int
                or job["run_attempt"] < 1
                or (attempt is not None and job["run_attempt"] != attempt)
                or not matches_job_conclusion(target, job.get("conclusion"))
            ):
                return {"job": None, "missing": "Job does not match the requested run, attempt or conclusion"}
            # Workflow metadata identifies the Job. Only log evidence can show the version checked out by Daily.
            record(
                "get_ci_job_context", target=target, repository=repository,
                job_id=job["id"], run_id=job["run_id"], run_attempt=job["run_attempt"],
                job_name=job.get("name"), head_branch=job.get("head_branch"),
                head_sha=job.get("head_sha"), conclusion=job["conclusion"],
            )
            return {
                "job": {
                    key: job.get(key)
                    for key in ("id", "name", "run_id", "run_attempt", "head_branch", "conclusion", "labels", "steps")
                }
                | {"url": url, "workflow_head_sha": job.get("head_sha")}
            }

        @server.tool(annotations=readonly)
        async def search_daily_job_log(
            target: Literal["failure", "success"] = "failure",
            query: Annotated[str, Field(max_length=200)] = "",
            start_line: Annotated[int, Field(ge=1)] = 1,
            limit: Annotated[int, Field(ge=1, le=MAX_EXCERPT_LINES)] = 12,
        ) -> dict:
            """Search for a literal string or read lines from the complete recorded Job log."""
            if target not in log_cache:
                context: dict = await get_daily_job_context(target)
                if context["job"] is None:
                    return context
                job = context["job"]
                log = await client.job_logs(job["id"])
                if log is None:
                    return {"missing": "GitHub Job log unavailable"}
                log_cache[target] = job["id"], job["url"], ANSI_ESCAPE.sub("", log).splitlines()
            job_id, url, lines = log_cache[target]
            needle = query.casefold()
            hits = list(
                islice(
                    (
                        (i, line)
                        for i, line in enumerate(islice(lines, start_line - 1, None), start_line)
                        if needle in line.casefold()
                    ),
                    limit + 1,
                )
            )
            rows = [{"line": i, "text": line[:MAX_LINE_LENGTH]} for i, line in hits[:limit]]
            record(
                "search_ci_job_log", target=target, job_id=job_id, **log_markers(rows),
                vllm_shas=visible_vllm_shas(rows), ascend_shas=visible_vllm_shas(rows, ascend=True),
            )
            return {
                "job_url": url,
                "line_count": len(lines),
                "next_line": hits[-1][0] if len(hits) > limit else None,
                "lines": rows,
            }

        @server.tool(annotations=readonly)
        async def list_daily_run_artifacts(
            target: Literal["failure", "success"] = "failure",
            name_filter: Annotated[str, Field(max_length=200)] = "",
        ) -> dict:
            """List GitHub Actions artifacts for the failed or baseline Run, prioritizing case matches."""
            try:
                run_id, artifacts = await _load_run_artifacts(target)
            except CollectionSourceError as exc:
                return {"missing": str(exc)}
            if run_id is None:
                return {"missing": f"No {target} Run available"}
            return {
                "run_id": run_id,
                "run_url": f"https://github.com/{repository}/actions/runs/{run_id}",
                "target": target,
            } | filter_and_sort_artifacts(
                artifacts,
                case_name=request.case_name or "",
                name_filter=name_filter,
            )

        @server.tool(annotations=readonly)
        async def read_daily_artifact(
            artifact_id: Annotated[int, Field(ge=1)],
            file_path: Annotated[str, Field(max_length=500)] = "",
            query: Annotated[str, Field(max_length=200)] = "",
            start_line: Annotated[int, Field(ge=1)] = 1,
            limit: Annotated[int, Field(ge=1, le=60)] = 40,
            from_end: bool = False,
        ) -> dict:
            """List files (file_path='') or read/search a text log inside a Run artifact zip (auto-expands nested .tar.gz/.tgz/.zip)."""
            if artifact_id not in allowed_artifacts:
                try:
                    await _load_run_artifacts("failure")
                    if request.success_url:
                        await _load_run_artifacts("success")
                except CollectionSourceError as exc:
                    return {"missing": str(exc)}
            meta = allowed_artifacts.get(artifact_id)
            if not meta:
                raise ValueError("Artifact ID is outside the allowed Daily failure/success runs")
            if meta["expired"]:
                return {"missing": f"Artifact {meta['name']} ({artifact_id}) 已过期"}
            if meta["size_bytes"] > MAX_ARTIFACT_BYTES:
                return {
                    "missing": (
                        f"Artifact {meta['name']} 体积 {meta['size_bytes'] / (1024 * 1024):.1f} MB "
                        f"超过 {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 安全上限"
                    )
                }

            cached = artifact_zip_cache.get(artifact_id)
            if cached is None:
                try:
                    zip_bytes = await client.download(
                        f"{client.prefix}/actions/artifacts/{artifact_id}/zip"
                    )
                except CollectionSourceError as exc:
                    return {"missing": str(exc)}
                if zip_bytes is None:
                    return {"missing": f"Artifact {meta['name']} ({artifact_id}) 不存在或已过期"}
                if len(zip_bytes) > MAX_ARTIFACT_BYTES:
                    return {
                        "missing": (
                            f"Artifact {meta['name']} 体积超过 "
                            f"{MAX_ARTIFACT_BYTES // (1024 * 1024)} MB 安全上限"
                        )
                    }
                try:
                    index = build_artifact_index(zip_bytes)
                except zipfile.BadZipFile:
                    return {"missing": f"Artifact {meta['name']} 不是有效的 ZIP 压缩包"}
                cached = (zip_bytes, index)
                artifact_zip_cache[artifact_id] = cached

            zip_bytes, index = cached
            run_id = meta["run_id"]
            base = {
                "artifact_id": artifact_id,
                "artifact_name": meta["name"],
                "run_id": run_id,
                "run_url": f"https://github.com/{repository}/actions/runs/{run_id}",
                "target": meta["target"],
            }
            result = read_artifact_text_file(
                zip_bytes,
                index,
                file_path,
                query=query,
                start_line=start_line,
                limit=limit,
                from_end=from_end,
                max_line_length=MAX_LINE_LENGTH,
            )
            return base | result

        @server.tool(annotations=readonly)
        async def read_repository(
            operation: Literal["compare", "commit", "associated_prs", "pr_files", "file"],
            ref: str,
            base: str = "",
            path: str = "",
            repo: str = "",
            page: Annotated[int, Field(ge=1, le=100)] = 1,
            offset: Annotated[int, Field(ge=0)] = 0,
        ) -> dict:
            """Read commit details, compare base...ref, associated PRs, PR files (ref=number), or a file at a SHA.

            Compare page 1 auto-fetches up to 300 commits. Use total_commits for the range
            size, complete for fetch coverage, and next_offset until null for all fetched text.
            """
            source = clients.get(repo or repository)
            if source is None:
                raise ValueError("Repository outside this investigation")
            return await read_repository_evidence(
                operation=operation, ref=ref, base=base, path=path, page=page, offset=offset,
                repository=repo or repository, prefix=source.prefix, fetch_json=source.json,
                fetch_content=source.content, fetch_errors=(CollectionSourceError, ValueError),
                compare_cache=compare_cache, record=record,
            )

        await server.run_stdio_async()


if __name__ == "__main__":
    import asyncio

    asyncio.run(serve())
