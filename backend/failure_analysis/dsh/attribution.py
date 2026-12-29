"""Check Nightly attribution against tool receipts, not the model's own assertions."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from failure_analysis.regression import Citation, RegressionEvidence

if TYPE_CHECKING:
    from failure_analysis.dsh.analyzer import CICandidatePRItem
    from failure_analysis.dsh.runtime import CIAnalysisContext

SHA = re.compile(r"[a-f0-9]{7,40}")
UPSTREAM = "vllm-project/vllm"


class Attribution(RegressionEvidence):
    def __init__(self, context: CIAnalysisContext):
        self.context = context
        super().__init__(
            rows=context.receipts,
            failure=self._versions("failure", context.failure_job_id),
            success=self._versions("success", context.success_job_id),
            failure_url=context.failure_url,
            baseline_requested=bool(context.success_job_id),
        )

    def _versions(self, target: str, job_id: int | None) -> dict[str, str]:
        if not job_id:
            return {}
        entries = [r for r in self.context.receipts if r.get("job_id") == job_id and r.get("target") == target]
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

    def check(self, item: CICandidatePRItem) -> tuple[bool, bool]:
        return self.check_candidate(
            url=item.url, confidence=item.confidence, reason=item.reason, caveat=item.caveat,
            evidence=[Citation(e.kind, e.url, e.detail) for e in item.evidence],
        )
