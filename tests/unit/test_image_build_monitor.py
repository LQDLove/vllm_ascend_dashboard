"""Unit tests for image build monitor pure helpers."""
from datetime import UTC, datetime

from image_build_monitor.analysis_service import (
    ImageBuildAnalysisContext,
    build_analysis_prompt,
    parse_image_build_output,
)
from image_build_monitor.dsh_tools import AUDIT_PROCESS
from image_build_monitor.email_template import render_alert_email
from image_build_monitor.registry_sources import (
    BLUE_SWR_REPO,
    GREEN_HARBOR_REPO,
    build_image_sources,
    filter_smoke_binding,
    serialize_image_for_view,
)
from image_build_monitor.service import (
    _as_utc,
    _image_binding_for_target,
    _infer_image_target,
    _infer_target_kind,
    _is_scheduled_smoke_run,
    _local_date,
    _looks_like_presmoke_run,
    _normalize_emails,
    _previous_fire_time,
    _stable_image_tag,
)
from infrastructure.persistence.models import (
    ImageBuildAlert,
    ImageBuildMonitorTarget,
    ReleaseBuildRun,
    ReleaseWorkflow,
)


def test_normalize_emails_handles_list_and_string():
    assert _normalize_emails(["a@x.com", " b@x.com "]) == ["a@x.com", "b@x.com"]
    assert _normalize_emails("a@x.com; b@x.com\nc@x.com") == [
        "a@x.com",
        "b@x.com",
        "c@x.com",
    ]
    assert _normalize_emails(None) == []


def test_as_utc_attaches_utc_for_naive_datetime():
    naive = datetime(2026, 1, 1, 8, 0, 0)
    assert _as_utc(naive) == datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
    assert _as_utc(None) is None


def test_previous_fire_time_returns_utc_time_before_now():
    now = datetime(2026, 11, 16, 4, 30, tzinfo=UTC)
    prev = _previous_fire_time("0 2 * * *", "Asia/Shanghai", now)
    assert prev is not None
    assert prev.tzinfo is not None
    # 2026-11-16 02:00 +08:00 == 2026-11-15 18:00 UTC
    assert prev == datetime(2026, 11, 15, 18, 0, tzinfo=UTC)


def test_previous_fire_time_invalid_cron_returns_none():
    assert _previous_fire_time("not-a-cron", "Asia/Shanghai", datetime.now(UTC)) is None
    assert _previous_fire_time("", "Asia/Shanghai", datetime.now(UTC)) is None


def test_parse_image_build_output_accepts_json_code_block():
    raw = """```json
    {
      "headline": "镜像构建缺少字体依赖导致打包失败",
      "root_cause": "Docker 构建阶段 apt 安装 fonts-noto-cjk 失败，日志报 404 Not Found。",
      "category": "dependency",
      "failed_job": "build-image",
      "failed_step": "Build docker image",
      "error_signal": "E: Unable to locate package fonts-noto-cjk",
      "evidence": ["build-image 日志在 Build docker image 步骤报 404"],
      "suggestions": ["在 Dockerfile 中改用可用的 apt 源并重新触发构建"],
      "confidence": "high"
    }
    ```"""
    result, structured = parse_image_build_output(raw)
    assert structured is True
    assert result.headline == "镜像构建缺少字体依赖导致打包失败"
    assert result.category == "dependency"
    assert result.failed_step == "Build docker image"
    assert result.confidence == "high"


def test_parse_image_build_output_falls_back_to_raw_text():
    result, structured = parse_image_build_output(
        "<think>先看日志</think>\n构建日志显示 runner 磁盘空间不足，写入镜像失败。"
    )
    assert structured is False
    assert "磁盘空间不足" in result.root_cause
    assert result.confidence == "low"
    assert result.category == "unclassified"


def test_build_analysis_prompt_contains_context_and_schema():
    prompt = build_analysis_prompt(
        ImageBuildAnalysisContext(
            repository="vllm-project/vllm-ascend",
            run_id=51810851863,
            attempt=1,
            workflow_name="Nightly Image Build",
            branch="releases/v0.34.0",
            head_sha="4722600b",
            previous_success_sha="386fe0a8",
        )
    )
    assert "51810851863" in prompt
    assert "releases/v0.34.0" in prompt
    assert "get_build_run_context" in prompt
    assert "search_build_job_log" in prompt
    assert "root_cause" in prompt


def test_lineage_helpers_infer_build_and_smoke_targets():
    build_wf = ReleaseWorkflow(
        repo_owner="vllm-project",
        repo_name="vllm-ascend",
        workflow_id=1,
        workflow_name="Nightly Image Build (with base)",
        workflow_path=".github/workflows/schedule_nightly_image_build_with_base.yaml",
    )
    smoke_wf = ReleaseWorkflow(
        repo_owner="vllm-project",
        repo_name="vllm-ascend",
        workflow_id=2,
        workflow_name="Nightly-A3-560T",
        workflow_path=".github/workflows/schedule_nightly_test_a3_560t.yaml",
    )
    assert _infer_target_kind(None, build_wf) == "build"
    assert _infer_target_kind(None, smoke_wf) == "smoke"
    assert _infer_image_target(build_wf) is None
    assert _infer_image_target(smoke_wf) == "a3"


def test_scheduled_smoke_run_excludes_pr_and_presmoke():
    run = ReleaseBuildRun(
        workflow_id=1,
        github_run_id=1,
        status="success",
        event="workflow_dispatch",
        display_title="Nightly-A3 (scheduled)",
    )
    assert _is_scheduled_smoke_run(run) is True
    run.display_title = "Nightly-A3 (PR) 123"
    assert _is_scheduled_smoke_run(run) is False
    run.display_title = "Nightly-A3 (scheduled) [presmoke]"
    assert _is_scheduled_smoke_run(run) is False


def test_local_date_uses_target_timezone():
    value = datetime(2026, 12, 27, 17, 30, tzinfo=UTC)
    assert _local_date(value, "Asia/Shanghai").isoformat() == "2026-12-28"
    assert _local_date(value, "UTC").isoformat() == "2026-12-27"


def test_image_binding_resolves_stable_tag_and_digest():
    unique_tag = "nightly-ci-main-a3-cann9.1.0-20261227-r123"
    assert _stable_image_tag(unique_tag) == "nightly-ci-main-a3"
    images = [
        {
            "chip": "A3",
            "os": "openEuler",
            "layer": "Nightly",
            "repositories": ["registry/atlas_inference/vllm-ascend"],
            "tag": unique_tag,
            "digest": "sha256:" + "a" * 64,
        },
        {
            "chip": "A3",
            "os": "Ubuntu",
            "layer": "Nightly",
            "repositories": [
                "registry/base_image/ascend-ci/vllm-ascend",
                "registry/atlas_inference/vllm-ascend",
            ],
            "tag": unique_tag,
            "digest": "sha256:" + "b" * 64,
        },
    ]
    binding = _image_binding_for_target(images, "a3")
    assert binding is not None
    assert binding["image_tag"] == "nightly-ci-main-a3"
    assert binding["image_ref"] == (
        "registry/base_image/ascend-ci/vllm-ascend:nightly-ci-main-a3"
    )
    assert binding["image_digest"] == "sha256:" + "b" * 64


def test_image_sources_filter_internal_registries_and_add_public_mirrors():
    image = {
        "chip": "A3",
        "os": "Ubuntu",
        "layer": "Nightly",
        "tag": "nightly-ci-main-a3-cann9.1.0-20261227-r123",
        "stable_tag": "nightly-ci-main-a3",
        "repositories": [
            BLUE_SWR_REPO,
            "swr.cn-north-12.myhuaweicloud.com/atlas_inference/vllm-ascend",
        ],
        "digest": "sha256:" + "c" * 64,
    }
    public = build_image_sources(image, include_internal=False)
    assert [item["key"] for item in public] == ["quay", "daocloud", "nju"]
    assert all(item["visibility"] == "public" for item in public)
    assert all("swr." not in item["address"] for item in public)
    assert all("harbor." not in item["address"] for item in public)

    internal = build_image_sources(image, include_internal=True)
    by_key = {item["key"]: item for item in internal}
    assert set(by_key) == {
        "blue_swr",
        "green_harbor",
        "atlas_swr",
        "quay",
        "daocloud",
        "nju",
    }
    assert by_key["green_harbor"]["address"] == (
        f"{GREEN_HARBOR_REPO}:{image['tag']}"
    )
    assert by_key["blue_swr"]["pull_command"] == (
        f"docker pull {BLUE_SWR_REPO}:{image['tag']}"
    )

    hidden = serialize_image_for_view(image, include_internal=False)
    assert hidden["repositories"] == []
    smoke = filter_smoke_binding(
        {
            "image_tag": image["stable_tag"],
            "image_ref": f"{BLUE_SWR_REPO}:{image['stable_tag']}",
            "image_refs": [f"{BLUE_SWR_REPO}:{image['stable_tag']}"],
        },
        include_internal=False,
    )
    assert smoke["image_ref"].startswith("quay.io/ascend/vllm-ascend:")


def test_presmoke_detection_requires_isolated_build_artifact():
    assert _looks_like_presmoke_run(
        {"build-info-image-1-nightly-a3-ubuntu", "build-info-source-1-a3-ubuntu"},
        "success",
    )
    assert not _looks_like_presmoke_run(
        {"build-info-image-1-nightly-a3-ubuntu", "build-info-run-1-1"},
        "success",
    )
    assert not _looks_like_presmoke_run({"build-info-image-1-nightly-a3-ubuntu"}, "failure")


def test_presmoke_image_only_exposes_isolated_and_atlas_sources():
    image = {
        "chip": "A3",
        "os": "Ubuntu",
        "layer": "Nightly",
        "tag": "nightly-ci-main-a3-cann9.1.0-20261227-r123",
        "repositories": [
            "swr.cn-north-12.myhuaweicloud.com/base_image/ascend-ci/vllm-ascend-presmoke",
            "swr.cn-north-12.myhuaweicloud.com/atlas_inference/vllm-ascend",
        ],
        "digest": "sha256:" + "d" * 64,
        "presmoke_published": True,
    }
    sources = build_image_sources(image, include_internal=True)
    assert {item["key"] for item in sources} == {"presmoke_swr", "atlas_swr"}
    assert all("quay.io" not in item["address"] for item in sources)


def _email_context():
    wf = ReleaseWorkflow(
        repo_owner="vllm-project",
        repo_name="vllm-ascend",
        workflow_id=1,
        workflow_name="Nightly Image Build (with base)",
        workflow_path=".github/workflows/schedule_nightly_image_build_with_base.yaml",
    )
    target = ImageBuildMonitorTarget(
        release_workflow_id=1,
        timezone="Asia/Shanghai",
        schedule_cron="0 2 * * *",
        grace_minutes=30,
        stuck_threshold_minutes=180,
    )
    return wf, target


def test_image_build_mcp_audit_process_fits_column():
    assert len(AUDIT_PROCESS) <= 16


def test_alert_email_missing_has_clear_time_and_links():
    wf, target = _email_context()
    expected = datetime(2026, 12, 28, 23, 0, tzinfo=UTC)
    alert = ImageBuildAlert(
        alert_type="missing",
        title="定时 Workflow 未启动",
        message="期望触发时间已超过容忍窗口，未发现 event=schedule 的运行记录。",
        run_url=None,
        details={
            "schedule_cron": "0 2 * * *",
            "expected_fire_at": expected.isoformat(),
            "grace_minutes": 30,
        },
    )
    html = render_alert_email(
        target,
        wf,
        [
            {
                "alert": alert,
                "run": None,
                "summary": {},
                "error_text": alert.message,
                "sort_dt": expected,
                "started_at": expected,
            }
        ],
        {"failure": 0, "missing": 1, "stuck": 0},
        {},
        "20:00-08:00 (Asia/Shanghai)",
    )
    assert "2026-12-29 07:00" in html
    assert "0 2 * * *" in html
    assert "30 分钟" in html
    assert (
        "https://github.com/vllm-project/vllm-ascend/actions/workflows/"
        "schedule_nightly_image_build_with_base.yaml"
    ) in html
    assert "查看 Workflow 调度页" in html
    assert "查看 Actions 运行历史" in html
    assert "分支：-" not in html


def test_alert_email_failure_includes_job_links_and_summary():
    wf, target = _email_context()
    run_url = "https://github.com/vllm-project/vllm-ascend/actions/runs/45732960642"
    job_url = f"{run_url}/job/111111111"
    commit_sha = "3f9a2c7b1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a"
    alert = ImageBuildAlert(
        alert_type="failure",
        title="Workflow 执行失败",
        message="run #45732960642 执行失败",
        run_url=run_url,
        branch="main",
        event="workflow_dispatch",
        github_run_id=45732960642,
        details={
            "status": "failure",
            "commit_sha": commit_sha,
            "run_attempt": 2,
            "auto_retry_count": 1,
        },
    )
    html = render_alert_email(
        target,
        wf,
        [
            {
                "alert": alert,
                "run": None,
                "summary": {
                    "total": 40,
                    "success": 31,
                    "failure": 7,
                    "skipped": 0,
                    "other": 2,
                },
                "failed_jobs": [
                    {
                        "name": "a2-openeuler",
                        "status": "failure",
                        "url": job_url,
                        "failed_steps": [{"name": "Build and push", "status": "failure"}],
                    }
                ],
                "error_text": alert.message,
                "sort_dt": datetime(2026, 12, 29, 1, 0, tzinfo=UTC),
                "started_at": datetime(2026, 12, 29, 1, 0, tzinfo=UTC),
            }
        ],
        {"failure": 1, "missing": 0, "stuck": 0},
        {"total": 40, "success": 31, "failure": 7, "skipped": 0, "other": 2},
        "20:00-08:00 (Asia/Shanghai)",
    )
    assert run_url in html
    assert job_url in html
    assert f"https://github.com/vllm-project/vllm-ascend/commit/{commit_sha}" in html
    assert "Build and push" in html
    assert "失败 7" in html
    assert "已自动重试 1 次仍失败" in html
    assert "第 2 次运行（重跑）" in html
