"""Validate regression evidence shared by Nightly and Daily, without a model or SDK dependency."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NamedTuple

from failure_analysis.pr_links import PR_URL


class Citation(NamedTuple):
    kind: str
    url: str
    detail: str


@dataclass
class Comparison:
    base: str
    head: str
    total: int | None = None
    shas: set[str] = field(default_factory=set)
    numbers: set[int] = field(default_factory=set)
    fully_fetched: bool = False

    @property
    def complete(self) -> bool:
        return self.fully_fetched and self.total == len(self.shas) and self.head in self.shas


class RegressionEvidence:
    def __init__(
        self, *, rows: list[dict[str, Any]], failure: dict[str, str], success: dict[str, str],
        failure_url: str, baseline_requested: bool,
    ) -> None:
        self.rows = rows
        self.failure = failure
        self.success = success
        self.failure_url = failure_url
        self.baseline_requested = baseline_requested
        self.comparisons: dict[str, Comparison] = {}
        for repo, head in self.failure.items():
            if base := self.success.get(repo):
                self.comparisons[repo] = self._comparison(repo, base, head)

    def _comparison(self, repo: str, base: str, head: str) -> Comparison:
        interval = Comparison(base, head)
        for r in self.rows:
            if r.get("operation") != "compare" or r.get("repository") != repo:
                continue
            if r.get("base") != base or r.get("ref") != head or r.get("page") != 1:
                continue
            if r.get("status") != "ahead":
                continue
            interval.total = r.get("total_commits")
            if r.get("complete") and not r.get("has_more"):
                interval.fully_fetched = True
                interval.shas.update(r.get("shas", []))
                interval.numbers.update(r.get("pr_numbers", []))
        return interval

    def check_candidate(
        self, *, url: str, confidence: str, reason: str, caveat: str, evidence: list[Citation],
    ) -> tuple[bool, bool]:
        """Return (supported lead, eligible for confirmation). No verdict is promoted here."""
        match = PR_URL.fullmatch(url.strip())
        if not match or confidence == "low" or not reason.strip():
            return False, False
        repo, ref = match.groups()
        head = self.failure.get(repo)
        if not head:
            return False, False
        interval = self.comparisons.get(repo)
        if interval and not interval.complete:
            return False, False
        if self.baseline_requested and not self.success:
            # A green job we haven't checked isn't a valid comparison or a missing baseline.
            return False, False
        receipts = [r for r in self.rows if r.get("repository") == repo]
        commits = interval.shas if interval else {head}
        in_range = (interval and int(ref) in interval.numbers) or any(
            r.get("operation") == "associated_prs" and r.get("ref") in commits
            and int(ref) in r.get("pr_numbers", []) for r in receipts
        )
        if not in_range:
            return False, False
        findings = [e for e in evidence if e.detail.strip()]
        if not any(e.kind == "log" and e.url == self.failure_url for e in findings):
            return False, False
        paths = {
            path for r in receipts
            if r.get("operation") == "pr_files" and str(r.get("ref")) == ref and r.get("has_patch")
            for path in r.get("files", [])
            if path and any(e.kind == "pr" and e.url == url and path in e.detail for e in findings)
        }
        if not paths:
            return False, False
        code_urls = {
            f"https://github.com/{repo}/blob/{r['ref']}/{r['path']}" for r in receipts
            if r.get("operation") == "file" and r.get("has_content")
            and r.get("ref") == head and r.get("path") in paths
        }
        directly_supported = any(e.kind == "code" and e.url.partition("#")[0] in code_urls for e in findings)
        return True, directly_supported and confidence == "high" and not caveat.strip()
