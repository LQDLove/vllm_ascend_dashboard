"""Bounded, session-scoped regression evidence shared by read-only MCP tools."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

FetchJson = Callable[[str, dict[str, int]], Awaitable[Any]]
ComparisonCache = dict[tuple[str, int], tuple[dict[str, Any], list[dict[str, str]]]]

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


def _patterns(project: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    return (
        re.compile(
            rf"^(?:vllm-project/)?{project}[ _-]+(?:git[ _-]+)?"
            r"(?:commit(?:[ _-]+(?:hash|sha))?|sha|revision)\s*[:=]\s*([a-f0-9]{7,40})\s*$",
            re.IGNORECASE,
        ),
        re.compile(rf"{project}\s+git information:?", re.IGNORECASE),
    )


VLLM_PATTERNS = _patterns("vllm")
ASCEND_PATTERNS = _patterns(r"vllm[ _-]ascend")


def record_evidence(destination: str | None, operation: str, **fields: Any) -> None:
    """Private session receipts for attribution checks. Never record raw logs or diffs."""
    if not destination:
        return
    try:
        with open(destination, "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"operation": operation, **fields}, ensure_ascii=False) + "\n")
    except OSError:
        # A missing receipt cannot support attribution. Do not expose the path to the model.
        logger.warning("Unable to record analysis evidence receipt")


def visible_vllm_shas(rows: list[dict[str, Any]], *, ascend: bool = False) -> list[str]:
    """Bind a bare commit hash only to matching, contiguous Git metadata in the returned log window."""
    revision, header = ASCEND_PATTERNS if ascend else VLLM_PATTERNS
    shas: set[str] = set()
    in_block = False
    previous = -1
    for row in rows:
        number = row["line"]
        if number != previous + 1:
            in_block = False  # Search hits can skip the other repository's header.
        previous = number
        text = re.sub(r"^(?:\d{4}-\d{2}-\d{2}T\S+Z\s+)?(?:##\[group\])?", "", row["text"]).strip()
        if in_block and re.fullmatch(r"Branch:\s*\S+", text, re.I):
            continue
        match = revision.match(text)
        if in_block and not match:
            match = re.fullmatch(r"Commit hash:\s*([a-f0-9]{7,40})", text, re.I)
        if match:
            shas.add(match[1].lower())
        in_block = bool(header.fullmatch(text))
    return sorted(shas)


def log_markers(rows: list[dict[str, Any]]) -> dict[str, bool]:
    lines = [row["text"] for row in rows if row["text"].strip()]
    return {"has_lines": bool(lines), "passed": any(PASS_MARKER.search(line) for line in lines)}


async def _load_comparison(
    fetch_json: FetchJson, endpoint: str, page: int, max_pages: int, fetch_errors: tuple[type[Exception], ...],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Fetch a bounded snapshot. Only a contiguous range from page 1 can be complete."""
    commits: list[dict[str, str]] = []
    seen: set[str] = set()
    total: int | None = None
    status = ""
    reason = ""
    next_page: int | None = page
    for current in range(page, max_pages + 1 if page == 1 else page + 1):
        try:
            data = await fetch_json(endpoint, {"page": current, "per_page": COMPARE_PAGE_SIZE})
        except fetch_errors:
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
    metadata: dict[str, Any], commits: list[dict[str, str]], offset: int,
    chunk_size: int, record: Callable[..., None], **identity: Any,
) -> dict[str, Any]:
    # Preserve the original JSON text contract. Split between commits so that an
    # unread suffix never counts as observed evidence for a PR in that suffix.
    parts = [json.dumps(metadata)[:-1] + ', "commits": [']
    position = len(parts[0])
    stop = offset + chunk_size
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
    record(
        "compare", **identity, **metadata, offset=offset, next_offset=next_offset,
        shas=seen, pr_numbers=sorted(numbers),
    )
    return {**metadata, "text": text[offset:stop], "next_offset": next_offset}


def _visible_patches(rows: list[dict[str, Any]], offset: int, chunk_size: int) -> list[str]:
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
            if start < offset + chunk_size and end > offset:
                files.append(row["filename"])
        position += len(encoded) + 2  # ', ' between rows.
        if position >= offset + chunk_size:
            break
    return files


async def read_repository_evidence(
    *,
    operation: str,
    ref: str,
    base: str,
    path: str,
    page: int,
    offset: int,
    repository: str,
    prefix: str,
    fetch_json: FetchJson,
    fetch_content: Callable[[str, str], Awaitable[str | None]],
    fetch_errors: tuple[type[Exception], ...],
    compare_cache: ComparisonCache,
    record: Callable[..., None],
    max_pages: int = MAX_COMPARE_PAGES,
    chunk_size: int = REPOSITORY_CHUNK_SIZE,
) -> dict[str, Any]:
    """Use only the caller's scoped, audited client. Credit just the visible response window."""
    params = {"page": page, "per_page": COMPARE_PAGE_SIZE}
    if operation == "pr_files":
        if not re.fullmatch(r"[1-9][0-9]{0,11}", ref):
            raise ValueError("Expected a numeric PR number")
        raw = await fetch_json(f"{prefix}/pulls/{ref}/files", params)
        data = json.dumps(raw, ensure_ascii=False)
        files = _visible_patches(raw, offset, chunk_size)
        record(operation, repository=repository, ref=ref, has_patch=bool(files), files=files)
    else:
        if not re.fullmatch(r"[a-fA-F0-9]{7,40}", ref):
            raise ValueError("Expected a commit SHA")
        if operation == "compare":
            if not re.fullmatch(r"[a-fA-F0-9]{7,40}", base):
                raise ValueError("Expected a base commit SHA")
            endpoint = f"{prefix}/compare/{base}...{ref}"
            key = (endpoint, page)
            if key not in compare_cache:
                snapshot = await _load_comparison(fetch_json, endpoint, page, max_pages, fetch_errors)
                if len(compare_cache) >= MAX_COMPARE_CACHE:
                    compare_cache.pop(next(iter(compare_cache)))
                compare_cache[key] = snapshot
            return _comparison_window(
                *compare_cache[key], offset, chunk_size, record,
                repository=repository, base=base, ref=ref, page=page,
            )
        if operation == "file":
            if not path or any(part in ("", ".", "..") for part in path.split("/")):
                raise ValueError("Expected a repository-relative file path")
            data = await fetch_content(path, ref) or ""
            record(
                operation, repository=repository, ref=ref, path=path,
                has_content=bool(data[offset : offset + chunk_size].strip()),
            )
        elif operation == "associated_prs":
            raw_prs = await fetch_json(f"{prefix}/commits/{ref}/pulls", params)
            data = json.dumps([
                {"number": p.get("number"), "title": p.get("title"), "url": p.get("html_url")}
                for p in raw_prs
            ], ensure_ascii=False)
        elif operation == "commit":
            data = json.dumps(await fetch_json(f"{prefix}/commits/{ref}", params), ensure_ascii=False)
        else:
            raise ValueError("Unknown repository operation")

    text = data[offset : offset + chunk_size]
    if operation == "associated_prs":
        # A title may itself mention a different PR. Only consume the numeric JSON field.
        numbers = [int(n) for n in re.findall(r'"number": ([1-9]\d{0,11}),', text)]
        record(operation, repository=repository, ref=ref, pr_numbers=numbers)
    return {
        "text": text,
        "next_offset": offset + chunk_size if len(data) > offset + chunk_size else None,
    }
