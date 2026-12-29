"""Verify per-job Daily checkouts; a wrapper workflow's head is not the tested revision."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from failure_analysis.regression import RegressionEvidence

if TYPE_CHECKING:
    from daily_pipeline.failure_analysis.agent import ActionsLink


def matches_job_conclusion(target: str, conclusion: object) -> bool:
    """Match the collector's explicit terminal failures; unknown results are not evidence."""
    if target == "failure":
        return conclusion in ("failure", "timed_out", "action_required", "stale", "startup_failure")
    return target == "success" and conclusion == "success"


def _job_identity(name: str) -> str:
    # The selected-tests matrix includes the moving main SHA. Preserve the
    # complete partition (including shard) and never normalize a release tag.
    return re.sub(r"^run-all-tests \([0-9a-f]{7,64}\) / ", "run-all-tests (main) / ", name)


@dataclass(frozen=True)
class JobProof:
    name: str
    branch: str
    attempt: int
    versions: dict[str, str]


def _read_receipts(path: Path) -> list[dict[str, Any]]:
    try:
        with path.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        return rows if all(isinstance(row, dict) for row in rows) else []
    except (OSError, ValueError):
        return []


def _verified_job(
    rows: list[dict[str, Any]], link: ActionsLink, target: str, attempt: int | None,
) -> JobProof | None:
    if not link.job_id:
        return None
    entries = [r for r in rows if r.get("job_id") == int(link.job_id) and r.get("target") == target]
    job = next((r for r in entries if r.get("operation") == "get_ci_job_context"), None)
    if (
        not job or job.get("repository") != link.repository or job.get("run_id") != int(link.run_id)
        or not matches_job_conclusion(target, job.get("conclusion")) or not job.get("run_attempt")
        or (attempt is not None and job["run_attempt"] != attempt)
    ):
        return None
    logs = [r for r in entries if r.get("operation") == "search_ci_job_log" and r.get("has_lines")]
    if not logs or (target == "success" and not any(r.get("passed") for r in logs)):
        return None

    versions: dict[str, str] = {}
    for repo, field in (("vllm-project/vllm-ascend", "ascend_shas"), ("vllm-project/vllm", "vllm_shas")):
        shas = {sha for row in logs for sha in row.get(field, [])}
        if len(shas) == 1 and re.fullmatch("[0-9a-f]{40}", sha := shas.pop()):
            versions[repo] = sha
    return JobProof(_job_identity(job.get("job_name") or ""), job.get("head_branch") or "", job["run_attempt"], versions)


class DailyEvidence(RegressionEvidence):
    def __init__(
        self, path: Path, *, failure_url: str, failure: ActionsLink, success: ActionsLink | None,
        branch: str | None, failure_attempt: int | None, success_attempt: int | None,
    ):
        rows = _read_receipts(path)
        job = _verified_job(rows, failure, "failure", failure_attempt)
        self.job = job
        self.missing: list[str] = []
        bad: dict[str, str] = {}
        good: dict[str, str] = {}
        if not job:
            self.missing.append("未核实失败 Job、执行批次和日志")
        elif not job.branch or (branch and job.branch != branch):
            self.missing.append("失败 Job 的分支缺失或与采集分支不符，不能跨分支归因")
        else:
            bad = job.versions
            if not bad:
                self.missing.append("未从失败日志确认实际测试的仓库版本，不能用工作流提交代替")
            if success:
                baseline = _verified_job(rows, success, "success", success_attempt)
                if (
                    baseline and job.name and baseline.name == job.name and baseline.branch == job.branch
                    and failure.repository == success.repository and failure.run_id != success.run_id
                ):
                    good = baseline.versions
                if not good:
                    self.missing.append("未从同分支、同用例的成功日志核实通过记录及版本，不能据此归因")
            else:
                self.missing.append("没有可比的成功 Job，仅从失败版本正向排查")
        super().__init__(
            rows=rows, failure=bad, success=good, failure_url=failure_url,
            baseline_requested=success is not None,
        )
        if success:
            for repo in bad.keys() - good.keys():
                self.missing.append(f"{repo} 缺少成功版本，不能确认提交区间")
        for repo, interval in self.comparisons.items():
            if interval.base != interval.head and not interval.complete:
                self.missing.append(f"{repo} 未完整核对成功与失败版本间的提交，不能据此归因")
