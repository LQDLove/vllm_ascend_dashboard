"""Read vLLM baseline changes along the first parent of the Ascend branch."""

import ast
import io
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from infrastructure.clients.github_http import github_git_environment

PINS = {
    "commit": ".github/vllm-main-verified.commit",
    "tag": ".github/vllm-release-tag.commit",
}
_LEGACY = "docs/source/conf.py"
VALID_REF = {
    "commit": re.compile(r"[0-9a-fA-F]{7,40}"),
    "tag": re.compile(r"v?\d+\.\d+\.\d+(?:[.-]?(?:rc|alpha|beta|a|b|post|dev)\d+)?"),
}
_PR = re.compile(r"^Merge pull request #(\d+)\b|\(#(\d+)\)$")


def subject_pr(subject: str) -> int | None:
    match = _PR.search(subject)
    return int(match[1] or match[2]) if match else None


@dataclass(frozen=True)
class BaselineChange:
    kind: str
    sha: str
    before: str
    after: str
    pr_number: int | None


def _legacy_pins(source: str) -> dict[str, str]:
    # Read only literal values. Never import or run a historical conf.py.
    pins = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values, strict=True):
            if not isinstance(key, ast.Constant) or not isinstance(value, ast.Constant):
                continue
            if key.value in ("main_vllm_commit", "main_vllm_tag") and isinstance(value.value, str):
                pins[key.value.removeprefix("main_vllm_")] = value.value.strip()
    return pins


def _git(
    repo: Path, *args: str, data: bytes | None = None, allow_lazy_fetch: bool = False
) -> bytes:
    env = github_git_environment()
    if not allow_lazy_fetch:
        env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        input=data,
        capture_output=True,
        check=True,
        timeout=600 if allow_lazy_fetch else 90,
        env=env,
    ).stdout


def _batch(
    repo: Path, ids: list[str], allow_lazy_fetch: bool = False
) -> Iterator[tuple[str, str | None, bytes]]:
    raw = _git(
        repo,
        "cat-file",
        "--batch",
        data="".join(f"{oid}\n" for oid in ids).encode(),
        allow_lazy_fetch=allow_lazy_fetch,
    )
    stream = io.BytesIO(raw)
    for oid in ids:
        header = stream.readline().split()
        if header[-1] in (b"missing", b"ambiguous"):
            yield oid, None, b""
            continue
        yield oid, header[0].decode(), stream.read(int(header[-1]))
        stream.read(1)  # cat-file appends a newline after each blob.


def _blobs(repo: Path, ids: list[str], allow_lazy_fetch: bool) -> dict[str, str]:
    contents = {}
    for oid, sha, content in _batch(repo, ids, allow_lazy_fetch):
        if not sha:
            raise RuntimeError(f"Missing baseline blob {oid} in local mirror")
        contents[oid] = content.decode("utf-8-sig")
    return contents


def local_commits(repo: Path, refs: set[str]) -> dict[str, dict[str, str]]:
    """Resolve existing objects in one offline read, peeling annotated tags to commits."""
    revisions = {}
    for ref in refs:
        if VALID_REF["tag"].fullmatch(ref):
            revisions[f"refs/tags/{ref}^{{commit}}"] = ref
        elif VALID_REF["commit"].fullmatch(ref):
            revisions[f"{ref}^{{commit}}"] = ref
    result = {}
    for revision, sha, content in _batch(repo, list(revisions)):
        if sha:
            subject = content.partition(b"\n\n")[2].strip().partition(b"\n")[0]
            result[revisions[revision]] = {"sha": sha, "title": subject.decode(errors="replace")}
    return result


def scan_history(
    repo: Path, ref: str = "main", allow_lazy_fetch: bool = False
) -> list[BaselineChange]:
    """Return oldest changes first. Only the collector may opt into partial clone fetches."""
    log = _git(
        repo,
        "log",
        "--first-parent",
        "--reverse",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        "--no-color",
        "--format=%x00%H %s",
        "--end-of-options",
        ref,
        "--",
        *PINS.values(),
        _LEGACY,
    )
    # Git's raw diff contains the changed blob IDs even in a blobless mirror.
    commits: list[tuple[str, str, dict[str, str | None]]] = []
    for entry in log.decode(errors="replace").split("\0")[1:]:
        title, *lines = entry.splitlines()
        sha, _, subject = title.partition(" ")
        files: dict[str, str | None] = {}
        for line in lines:
            if line.startswith(":"):
                meta, path = line.split("\t", 1)
                oid = meta.split()[3]
                files[path] = oid if oid.strip("0") else None
        commits.append((sha, subject, files))
    ids = dict.fromkeys(oid for _, _, files in commits for oid in files.values() if oid)
    blobs = _blobs(repo, list(ids), allow_lazy_fetch)

    changes = []
    legacy: dict[str, str] = {}
    anchors: dict[str, str] = {}
    previous: dict[str, str] = {}
    for sha, subject, files in commits:
        if _LEGACY in files:
            legacy_oid = files[_LEGACY]
            legacy = _legacy_pins(blobs[legacy_oid]) if legacy_oid else {}
        for kind, path in PINS.items():
            if path in files:
                anchor_oid = files[path]
                if anchor_oid:
                    anchors[kind] = blobs[anchor_oid].strip()
                else:
                    anchors.pop(kind, None)
        current = legacy | anchors
        for kind, pattern in VALID_REF.items():
            before, after = previous.get(kind, ""), current.get(kind, "")
            if before != after and pattern.fullmatch(before) and pattern.fullmatch(after):
                changes.append(BaselineChange(kind, sha, before, after, subject_pr(subject)))
        previous = current
    return changes
