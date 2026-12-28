"""Populate local image-build monitor overview/archive demo data.

Development-only and idempotent. It creates a small isolated demo repository
series so real monitoring targets are not modified.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

repository_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repository_root / "backend"))
sys.path.insert(0, str(repository_root))

from database.bootstrap import create_tables_with_latest_schema
from image_build_monitor.registry_sources import BLUE_SWR_REPO
from image_build_monitor.service import _stable_image_tag
from infrastructure.db.base import SessionLocal, engine
from infrastructure.persistence.models import (
    ImageBuildMonitorArchive,
    ImageBuildMonitorPublication,
    ImageBuildMonitorTarget,
    ReleaseBuildRun,
    ReleaseWorkflow,
)

logger = logging.getLogger("seed_image_build_monitor_demo")

DEMO_OWNER = "vllm-project"
DEMO_REPO = "vllm-ascend-demo"
DEFAULT_EMAILS = ["demo-owner@example.com"]
BUILD_PATH = ".github/workflows/schedule_nightly_image_build_with_base.yaml"
SMOKE_SERIES = [
    ("Nightly-310P", ".github/workflows/schedule_nightly_test_310p.yaml", "310p"),
    ("Nightly-A2", ".github/workflows/schedule_nightly_test_a2.yaml", "a2"),
    ("Nightly-A3", ".github/workflows/schedule_nightly_test_a3.yaml", "a3"),
    ("Nightly-A3-560T", ".github/workflows/schedule_nightly_test_a3_560t.yaml", "a3"),
    ("Nightly-A5", ".github/workflows/schedule_nightly_test_a5.yaml", "a5"),
]
CHIPS = [("a2", "A2"), ("a3", "A3"), ("310p", "310P"), ("a5", "A5")]
REPOSITORIES = {
    "ubuntu": [
        BLUE_SWR_REPO,
        "swr.cn-north-12.myhuaweicloud.com/atlas_inference/vllm-ascend",
    ],
    "openeuler": [
        "swr.cn-north-12.myhuaweicloud.com/atlas_inference/vllm-ascend",
    ],
}


async def upsert(db: Any, model: Any, filters: dict[str, Any], values: dict[str, Any]):
    row = (await db.execute(select(model).filter_by(**filters))).scalar_one_or_none()
    if row is None:
        row = model(**filters, **values)
        db.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    await db.flush()
    return row


def _digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode()).hexdigest()


def _demo_images(build_date: datetime) -> list[dict[str, Any]]:
    date_text = build_date.strftime("%Y%m%d")
    run_number = 406
    commit = "86f638ed289d" + "0" * 28
    images: list[dict[str, Any]] = []
    for chip, chip_label in CHIPS:
        for os_key, os_label in (("ubuntu", "Ubuntu"), ("openeuler", "openEuler")):
            suffix = "" if os_key == "ubuntu" else "-openeuler"
            stable_tag = f"nightly-ci-main-{chip}{suffix}"
            unique_tag = f"{stable_tag}-cann9.2.1-{date_text}-r{run_number}"
            images.extend(
                [
                    {
                        "chip": chip_label,
                        "os": os_label,
                        "layer": "Nightly",
                        "repositories": REPOSITORIES[os_key],
                        "tag": unique_tag,
                        "digest": _digest(f"{unique_tag}-{os_key}"),
                        "commits": {"arm64": commit, "amd64": commit},
                    },
                    {
                        "chip": chip_label,
                        "os": os_label,
                        "layer": "Base",
                        "repositories": [BLUE_SWR_REPO if os_key == "ubuntu" else REPOSITORIES[os_key][0]],
                        "tag": f"nightly-main-{chip}{suffix}",
                        "digest": _digest(f"base-{chip}-{os_key}-{date_text}"),
                        "commits": {"arm64": commit, "amd64": commit},
                    },
                ]
            )
    return images


def _smoke_summary(
    child_targets: list[tuple[ImageBuildMonitorTarget, ReleaseWorkflow]],
    build_run_id: int,
    build_date: datetime,
    images: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    nightly_by_chip = {
        str(image["chip"]).lower(): image
        for image in images
        if image["layer"] == "Nightly"
        and str(image["os"]).lower() == "ubuntu"
    }
    summary = []
    for index, (target, wf) in enumerate(child_targets):
        child_run_id = build_run_id * 10 + index
        image = nightly_by_chip.get(str(target.image_target or "").lower())
        if image is None:
            summary.append(
                {
                    "target_id": target.id,
                    "release_workflow_id": wf.id,
                    "workflow_name": wf.workflow_name,
                    "image_target": target.image_target,
                    "required": True,
                    "status": "success",
                    "success": True,
                    "image_bound": False,
                    "matched": False,
                    "github_run_id": child_run_id,
                    "run_attempt": 1,
                    "created_at": (
                        build_date + timedelta(hours=1, minutes=10 + index * 12)
                    ).isoformat() + "Z",
                    "url": f"https://github.com/{DEMO_OWNER}/{DEMO_REPO}/actions/runs/{child_run_id}",
                }
            )
            continue
        stable_tag = _stable_image_tag(image["tag"])
        stable_refs = [
            f"{repository}:{stable_tag}"
            for repository in image["repositories"]
        ]
        summary.append(
            {
                "target_id": target.id,
                "release_workflow_id": wf.id,
                "workflow_name": wf.workflow_name,
                "image_target": target.image_target,
                "required": True,
                "status": "success",
                "success": True,
                "image_bound": True,
                "matched": True,
                "image_tag": stable_tag,
                "image_unique_tag": image["tag"],
                "image_ref": stable_refs[0],
                "image_refs": stable_refs,
                "image_digest": image["digest"],
                "image_chip": image["chip"],
                "image_os": image["os"],
                "image_layer": image["layer"],
                "github_run_id": child_run_id,
                "run_attempt": 1,
                "created_at": (
                    build_date + timedelta(hours=1, minutes=10 + index * 12)
                ).isoformat() + "Z",
                "url": f"https://github.com/{DEMO_OWNER}/{DEMO_REPO}/actions/runs/{child_run_id}",
            }
        )
    return summary


async def seed_demo() -> None:
    if os.environ.get("ENVIRONMENT", "development").lower() == "production":
        raise RuntimeError("seed_image_build_monitor_demo.py is forbidden in production")
    await create_tables_with_latest_schema()
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    local_now = datetime.now(ZoneInfo("Asia/Shanghai"))
    build_local = local_now.replace(hour=1, minute=0, second=0, microsecond=0)
    if build_local >= local_now:
        build_local -= timedelta(days=1)
    build_utc = build_local.astimezone(UTC).replace(tzinfo=None)

    async with SessionLocal() as db:
        async def workflow(name: str, path: str, wf_id: int, wf_type: str) -> ReleaseWorkflow:
            return await upsert(
                db,
                ReleaseWorkflow,
                {
                    "repo_owner": DEMO_OWNER,
                    "repo_name": DEMO_REPO,
                    "workflow_path": path,
                },
                {
                    "workflow_id": wf_id,
                    "workflow_name": name,
                    "workflow_type": wf_type,
                    "enabled": True,
                },
            )

        build_wf = await workflow(
            "Nightly Image Build (with base)",
            BUILD_PATH,
            9100001,
            "nightly_with_base",
        )
        smoke_wfs = [
            await workflow(name, path, 9100002 + index, "image_build")
            for index, (name, path, _) in enumerate(SMOKE_SERIES)
        ]
        build_target = await upsert(
            db,
            ImageBuildMonitorTarget,
            {"release_workflow_id": build_wf.id},
            {
                "enabled": True,
                "target_kind": "build",
                "parent_target_id": None,
                "image_target": None,
                "required_for_archive": True,
                "schedule_cron": "0 22 * * *",
                "timezone": "Asia/Shanghai",
                "grace_minutes": 30,
                "lookback_days": 2,
                "auto_retry_enabled": True,
                "auto_retry_max_attempts": 2,
                "auto_retry_delay_minutes": 5,
                "notify_emails": DEFAULT_EMAILS,
                "last_checked_at": now,
                "last_check_success_at": now,
                "last_check_error": None,
            },
        )
        child_targets: list[tuple[ImageBuildMonitorTarget, ReleaseWorkflow]] = []
        for (_, _, image_target), smoke_wf in zip(SMOKE_SERIES, smoke_wfs, strict=True):
            target = await upsert(
                db,
                ImageBuildMonitorTarget,
                {"release_workflow_id": smoke_wf.id},
                {
                    "enabled": True,
                    "target_kind": "smoke",
                    "parent_target_id": build_target.id,
                    "image_target": image_target,
                    "required_for_archive": True,
                    "schedule_cron": "0 23 * * *",
                    "timezone": "Asia/Shanghai",
                    "grace_minutes": 30,
                    "lookback_days": 2,
                    "notify_emails": DEFAULT_EMAILS,
                    "last_checked_at": now,
                    "last_check_success_at": now,
                    "last_check_error": None,
                },
            )
            child_targets.append((target, smoke_wf))

        commit = "86f638ed289d" + "0" * 28
        for day_offset, run_id in ((0, 990000101), (1, 990000102)):
            batch_local = build_local - timedelta(days=day_offset)
            batch_utc = batch_local.astimezone(UTC).replace(tzinfo=None)
            images = _demo_images(batch_local)
            await upsert(
                db,
                ReleaseBuildRun,
                {"workflow_id": build_wf.id, "github_run_id": run_id},
                {
                    "run_attempt": 1,
                    "status": "success",
                    "event": "workflow_dispatch",
                    "display_title": "Nightly Image Build (with base)",
                    "branch": "main",
                    "commit_sha": commit,
                    "created_at_remote": batch_utc,
                    "started_at_remote": batch_utc + timedelta(minutes=1),
                    "completed_at_remote": batch_utc + timedelta(hours=1, minutes=10),
                    "wall_duration": 4200,
                    "num_jobs": 22,
                    "conclusion_summary": '{"total": 22, "success": 22, "failure": 0}',
                },
            )
            await upsert(
                db,
                ImageBuildMonitorPublication,
                {
                    "target_id": build_target.id,
                    "github_run_id": run_id,
                    "run_attempt": 1,
                },
                {
                    "status": "published",
                    "is_presmoke": False,
                    "source_branch": "main",
                    "report_url": f"https://github.com/{DEMO_OWNER}/{DEMO_REPO}/actions/runs/{run_id}/artifacts",
                    "images": images,
                    "error": None,
                    "fetched_at": now,
                },
            )
            summary = _smoke_summary(child_targets, run_id, batch_utc, images)
            for index, (_, wf) in enumerate(child_targets):
                child_run_id = run_id * 10 + index
                started = batch_utc + timedelta(hours=1, minutes=10 + index * 12)
                await upsert(
                    db,
                    ReleaseBuildRun,
                    {"workflow_id": wf.id, "github_run_id": child_run_id},
                    {
                        "run_attempt": 1,
                        "status": "success",
                        "event": "workflow_dispatch",
                        "display_title": f"{wf.workflow_name} (scheduled)",
                        "branch": "main",
                        "commit_sha": commit,
                        "created_at_remote": started,
                        "started_at_remote": started + timedelta(minutes=1),
                        "completed_at_remote": started + timedelta(hours=1),
                        "wall_duration": 3600,
                        "num_jobs": 8,
                        "conclusion_summary": '{"total": 8, "success": 8, "failure": 0}',
                    },
                )
            await upsert(
                db,
                ImageBuildMonitorArchive,
                {
                    "build_target_id": build_target.id,
                    "build_run_id": run_id,
                },
                {
                    "archive_date": batch_local.date(),
                    "branch": "main",
                    "build_release_workflow_id": build_wf.id,
                    "build_run_attempt": 1,
                    "build_commit_sha": commit,
                    "build_run_url": f"https://github.com/{DEMO_OWNER}/{DEMO_REPO}/actions/runs/{run_id}",
                    "image_tag": next(
                        image["tag"] for image in images if image["layer"] == "Nightly"
                    ),
                    "report_url": f"https://github.com/{DEMO_OWNER}/{DEMO_REPO}/actions/runs/{run_id}/artifacts",
                    "images": images,
                    "smoke_summary": summary,
                    "archived_at": batch_utc + timedelta(hours=4),
                },
            )

        presmoke_run_id = 990000150
        presmoke_time = build_utc + timedelta(hours=5)
        presmoke_images = []
        for image in _demo_images(build_local):
            if image["layer"] != "Nightly":
                continue
            presmoke_image = dict(image)
            presmoke_image["repositories"] = [
                "swr.cn-north-12.myhuaweicloud.com/base_image/ascend-ci/vllm-ascend-presmoke"
            ]
            published = (
                image["chip"].upper() in {"A2", "A3"}
                and image["os"] == "Ubuntu"
            )
            if published:
                presmoke_image["repositories"].append(
                    "swr.cn-north-12.myhuaweicloud.com/atlas_inference/vllm-ascend"
                )
            presmoke_image["presmoke_published"] = published
            presmoke_images.append(presmoke_image)
        await upsert(
            db,
            ReleaseBuildRun,
            {"workflow_id": build_wf.id, "github_run_id": presmoke_run_id},
            {
                "run_attempt": 1,
                "status": "success",
                "event": "workflow_dispatch",
                "display_title": "Nightly Image Build (with base)",
                "branch": "main",
                "commit_sha": commit,
                "created_at_remote": presmoke_time,
                "started_at_remote": presmoke_time,
                "completed_at_remote": presmoke_time + timedelta(hours=1),
                "wall_duration": 3600,
                "num_jobs": 20,
                "conclusion_summary": '{"total": 20, "success": 20, "failure": 0}',
            },
        )
        await upsert(
            db,
            ImageBuildMonitorPublication,
            {
                "target_id": build_target.id,
                "github_run_id": presmoke_run_id,
                "run_attempt": 1,
            },
            {
                "status": "presmoke",
                "is_presmoke": True,
                "source_branch": "main",
                "report_url": None,
                "images": presmoke_images,
                "error": None,
                "fetched_at": now,
            },
        )
        await db.commit()
    logger.info(
        "Image build monitor demo data ready for %s/%s",
        DEMO_OWNER,
        DEMO_REPO,
    )


async def main() -> None:
    try:
        await seed_demo()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
