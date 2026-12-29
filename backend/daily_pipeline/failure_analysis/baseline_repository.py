"""Find a prior successful execution of the same Daily test, not just a green run."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from infrastructure.persistence.models import DailyPipelineCollectionNode as Node
from infrastructure.persistence.models import DailyPipelineCollectionRun as Run
from infrastructure.persistence.models import DailyPipelineFailure as Failure


async def failure_target(db: AsyncSession, failure_id: int) -> tuple[Node, Run]:
    row = await db.execute(
        select(Node, Run)
        .select_from(Failure)
        .join(Node, Node.id == Failure.node_id)
        .join(Run, Run.run_id == Node.run_id)
        .where(Failure.id == failure_id)
    )
    return row.tuples().one()


async def previous_daily_success(db: AsyncSession, node: Node, run: Run) -> Node | None:
    branch = (run.source_branch or "").removeprefix("refs/heads/")
    if (
        not branch or not run.repository or not run.workflow or run.deleted_at is not None
        or not node.hardware or not node.case_type or not node.execution_started_at
        or node.node_type != "test_job" or not node.name or not node.source_id
    ):
        return None

    # A partial rerun can change the root's start time but keep older jobs.
    cutoff = min(run.started_at or node.execution_started_at, node.execution_started_at)
    # The collector stores GitHub completed_at in failed_at even for successes.
    completed = func.coalesce(Node.failed_at, Run.finished_at)
    query = (
        select(Node)
        .join(Run, Run.run_id == Node.run_id)
        .where(
            Run.run_id != run.run_id,
            Run.deleted_at.is_(None),
            Run.repository == run.repository,
            # Git refs and workflow file names are case sensitive, unlike MySQL defaults.
            Run.source_branch.collate("utf8mb4_bin").in_((branch, f"refs/heads/{branch}")),
            Run.workflow.collate("utf8mb4_bin") == run.workflow,
            Node.is_current.is_(True),
            Node.node_type == "test_job",
            Node.result == "success",
            Node.source_id > 0,
            Node.source_id != node.source_id,
            Node.name == node.name,
            Node.hardware == node.hardware,
            Node.case_type == node.case_type,
            Node.vllm_version == node.vllm_version,
            Node.execution_started_at < cutoff,
            completed < cutoff,
        )
        .order_by(completed.desc(), Node.execution_started_at.desc(), Node.source_id.desc())
        .limit(1)
    )
    # Main tracks moving vLLM SHAs; the generic "release" label hides distinct tags.
    if node.vllm_version != "main":
        if node.vllm_version == "release" and node.vllm_ref in (None, "", "release"):
            return None
        query = query.where(Node.vllm_ref.collate("utf8mb4_bin") == node.vllm_ref)

    # Daily dispatches Nightly children. Compare their actual workflow files as well
    # as the wrapper; the exact GitHub job, not the wrapper, determines the attempt.
    if node.source_run_id and node.source_run_id != run.run_id:
        workflow = await db.scalar(select(Node.name).where(
            Node.run_id == run.run_id,
            Node.node_type == "workflow_run",
            Node.source_id == node.source_run_id,
        ))
        if not workflow:
            return None
        child = aliased(Node)
        query = query.join(child, child.run_id == Node.run_id).where(
            child.node_type == "workflow_run",
            child.is_current.is_(True),
            child.source_id == Node.source_run_id,
            child.name == workflow,
            Node.source_run_id != node.source_run_id,
        )
    else:
        query = query.where(func.coalesce(Node.source_run_id, Node.run_id) == Node.run_id)
    return await db.scalar(query)
