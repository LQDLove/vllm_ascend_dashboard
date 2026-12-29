"""Check Nightly attribution against tool receipts, not the model's own assertions."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from failure_analysis.pr_links import PR_URL

if TYPE_CHECKING:
    from failure_analysis.dsh.analyzer import CICandidatePRItem
    from failure_analysis.dsh.runtime import CIAnalysisContext

SHA = re.compile(r"[a-f0-9]{7,40}")
UPSTREAM = "vllm-project/vllm"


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


class Attribution:
    def __init__(self, context: CIAnalysisContext):
        self.context = context
        self.rows = context.receipts
        self.failure = self._versions("failure", context.failure_job_id)
        self.success = self._versions("success", context.success_job_id)
        self.comparisons: dict[str, Comparison] = {}
        for repo, head in self.failure.items():
            if base := self.success.get(repo):
                self.comparisons[repo] = self._comparison(repo, base, head)

    def _versions(self, target: str, job_id: int | None) -> dict[str, str]:
        if not job_id:
            return {}
        entries = [r for r in self.rows if r.get("job_id") == job_id and r.get("target") == target]
        logs = [r for r in entries if r.get("operation") == "search_ci_job_log" and r.get("has_lines")]
        if not logs or (target == "success" and not any(r.get("passed") for r in logs)):
            return {}
        versions: dict[str, str] = {}
        for r in entries:
            if r.get("operation") != "get_ci_job_context" or r.get("repository") != self.context.repository:
                continue
            if not self.context.branch or r.get("head_branch") != self.context.branch:
                continue
            if target == "success" and r.get("conclusion") != "success":
                continue
            sha = r.get("head_sha") or ""
            if SHA.fullmatch(sha):
                versions[self.context.repository] = sha
        upstream = {sha for log in logs for sha in log.get("vllm_shas", []) if SHA.fullmatch(sha)}
        if versions and len(upstream) == 1 and self.context.repository != UPSTREAM:
            versions[UPSTREAM] = upstream.pop()
        return versions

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

    def check(self, item: CICandidatePRItem) -> tuple[bool, bool]:
        """Return (supported lead, eligible for confirmation). No verdict is promoted here."""
        match = PR_URL.fullmatch(item.url.strip())
        if not match or item.confidence == "low" or not item.reason.strip():
            return False, False
        repo, ref = match.groups()
        head = self.failure.get(repo)
        if not head:
            return False, False
        interval = self.comparisons.get(repo)
        if interval and not interval.complete:
            return False, False
        if self.context.success_job_id and not self.success:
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
        findings = [e for e in item.evidence if e.detail.strip()]
        if not any(e.kind == "log" and e.url == self.context.failure_url for e in findings):
            return False, False
        paths = {
            path for r in receipts
            if r.get("operation") == "pr_files" and str(r.get("ref")) == ref and r.get("has_patch")
            for path in r.get("files", [])
            if path and any(e.kind == "pr" and e.url == item.url and path in e.detail for e in findings)
        }
        if not paths:
            return False, False
        code_urls = {
            f"https://github.com/{repo}/blob/{r['ref']}/{r['path']}" for r in receipts
            if r.get("operation") == "file" and r.get("has_content")
            and r.get("ref") == head and r.get("path") in paths
        }
        directly_supported = any(e.kind == "code" and e.url.partition("#")[0] in code_urls for e in findings)
        return True, directly_supported and item.confidence == "high" and not item.caveat.strip()
